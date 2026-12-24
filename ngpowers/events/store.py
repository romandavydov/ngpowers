#!/usr/bin/env python3
"""
event_store.py - Persistence repository, Priority Queue with P0 budget reserve (P1),
Rollback-Aware deployment tracking (P3), Recommendation feedback loop (P5),
Crash-Recovery runtime state / Transactional Outbox, and Retention GC for ngpowers-events.
"""

import json
import math
import os
import shutil
import subprocess
import sys
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from ngpowers.core.config import bootstrap_framework_paths, ensure_within_root, get_events_config, get_project_root
from ngpowers.core.state_db import StateDB, resolve_db_path

bootstrap_framework_paths()

SEVERITY_WEIGHTS: Dict[str, float] = {
    "fatal": 100.0,
    "critical": 90.0,
    "high": 60.0,
    "error": 50.0,
    "medium": 30.0,
    "warn": 15.0,
    "warning": 15.0,
    "low": 10.0,
    "info": 5.0,
}

TIER_WEIGHTS: Dict[str, float] = {
    "tier0_critical": 2.5,
    "tier1_high": 1.8,
    "tier2_standard": 1.0,
    "tier3_low": 0.6,
}

P0_SEVERITIES = frozenset({"fatal", "critical"})

VALID_GROUP_STATUSES = frozenset({
    "NEW",
    "TRIAGING",
    "AWAITING_REVIEW",
    "IN_PROGRESS",
    "FIX_MERGED_PENDING_DEPLOY",
    "DEPLOYED_MONITORING",
    "DEPLOYED_AWAITING_NATURAL_TRAFFIC",
    "RESOLVED",
    "REGRESSION",
    "REGRESSION_OR_OVERDEDUP",
    "FIX_ROLLED_BACK",
    "FLAPPING",
    "CORRELATED_UPSTREAM_DEPLOY",
    "OUTAGE_META_INCIDENT",
    "LINK_DUPLICATE",
    "IGNORED",
    "WONTFIX",
})

VALID_DEDUP_RULE_STATUSES = frozenset({
    "ACTIVE",
    "SHADOW",
    "SUSPECT",
    "ROLLED_BACK",
    "REJECTED",
})


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def fmt_dt(dt: Optional[datetime] = None) -> str:
    return (dt or utc_now()).strftime("%Y-%m-%d %H:%M:%S")


def parse_dt(ts_str: Optional[str]) -> Optional[datetime]:
    if not ts_str:
        return None
    raw = str(ts_str).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(raw[:19], fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def compute_priority_score(
    severity: str,
    service_tier: str = "tier2_standard",
    occurrence_count: int = 1,
    is_spike: bool = False,
) -> float:
    """Deterministic priority formula (P1): severity * service_tier * (1 + log10(count)) * spike_bonus."""
    sev_w = SEVERITY_WEIGHTS.get((severity or "error").strip().lower(), 30.0)
    tier_w = TIER_WEIGHTS.get((service_tier or "tier2_standard").strip().lower(), 1.0)
    count_factor = 1.0 + math.log10(max(1, int(occurrence_count)))
    spike_factor = 1.5 if is_spike else 1.0
    return round(sev_w * tier_w * count_factor * spike_factor, 2)


def _safe_json_loads(raw: Any, default: Any) -> Any:
    if raw is None or raw == "":
        return default
    if not isinstance(raw, str):
        return raw
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return default


class EventStore:
    """Typed repository for ngpowers-events state stored inside .ngpowers/state.db."""

    def __init__(self, project_root: Optional[str] = None, db_path: Optional[str] = None):
        self.project_root = os.path.abspath(project_root or get_project_root())
        self.db_path = resolve_db_path(db_path, project_root=self.project_root)
        self.db = StateDB(self.db_path)

    # ------------------------------------------------------------------
    # Service catalog / Priority helpers
    # ------------------------------------------------------------------
    def get_service_tier(self, service_id: str) -> str:
        if not service_id:
            return "tier2_standard"
        row = self.db.run_query(
            "SELECT tier, criticality FROM service_catalog WHERE service_id = ?;",
            (service_id,),
            fetch_all=False,
        )
        if not row:
            return "tier2_standard"
        tier = (row[0] or "").strip().lower()
        if tier in TIER_WEIGHTS:
            return tier
        crit = (row[1] or "").strip().lower()
        if crit in ("critical", "business_critical"):
            return "tier0_critical"
        if crit == "high":
            return "tier1_high"
        return "tier2_standard"

    def get_service_upstream_deps(self, service_id: str) -> List[str]:
        if not service_id:
            return []
        row = self.db.run_query(
            "SELECT upstream_deps_json FROM service_catalog WHERE service_id = ?;",
            (service_id,),
            fetch_all=False,
        )
        deps = _safe_json_loads(row[0], []) if row else []
        return [str(d).strip() for d in deps if str(d).strip()]

    # ------------------------------------------------------------------
    # Priority Budget Ledger with P0 Reserve (P1)
    # ------------------------------------------------------------------
    def get_budget_status(
        self,
        now_utc: Optional[datetime] = None,
        events_cfg: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        cfg = events_cfg if events_cfg is not None else get_events_config(self.project_root)
        budgets = ((cfg.get("daemon") or {}).get("budgets") or {}) if isinstance(cfg, dict) else {}
        daily_limit = float(budgets.get("max_daily_cost_usd", 5.0))
        p0_reserve_pct = float(budgets.get("p0_reserve_pct", 0.30))
        max_runs_hour = int(budgets.get("max_llm_runs_per_hour", 10))

        now = now_utc or utc_now()
        day_start = fmt_dt(now.replace(hour=0, minute=0, second=0, microsecond=0))
        hour_ago = fmt_dt(now - timedelta(hours=1))

        rows_day = self.db.run_query(
            "SELECT bucket, COALESCE(SUM(cost_usd), 0.0), COUNT(*) "
            "FROM event_budget_ledger WHERE recorded_at >= ? GROUP BY bucket;",
            (day_start,),
        ) or []
        general_spent = 0.0
        p0_spent = 0.0
        runs_today = 0
        for bucket, cost_sum, cnt in rows_day:
            runs_today += int(cnt or 0)
            if str(bucket).lower() == "p0_reserved":
                p0_spent += float(cost_sum or 0.0)
            else:
                general_spent += float(cost_sum or 0.0)

        row_hr = self.db.run_query(
            "SELECT COUNT(*) FROM event_budget_ledger WHERE recorded_at >= ?;",
            (hour_ago,),
            fetch_all=False,
        )
        runs_last_hour = int(row_hr[0]) if row_hr else 0

        total_spent = round(general_spent + p0_spent, 6)
        general_limit = round(daily_limit * (1.0 - p0_reserve_pct), 6)
        p0_reserve_usd = round(daily_limit * p0_reserve_pct, 6)

        return {
            "daily_limit_usd": daily_limit,
            "p0_reserve_pct": p0_reserve_pct,
            "p0_reserve_usd": p0_reserve_usd,
            "general_limit_usd": general_limit,
            "total_spent_usd": total_spent,
            "general_spent_usd": round(general_spent, 6),
            "p0_spent_usd": round(p0_spent, 6),
            "general_remaining_usd": round(max(0.0, min(general_limit - general_spent, daily_limit - total_spent)), 6),
            "p0_remaining_usd": round(max(0.0, daily_limit - total_spent), 6),
            "runs_today": runs_today,
            "runs_last_hour": runs_last_hour,
            "max_llm_runs_per_hour": max_runs_hour,
        }

    def check_budget_for_severity(
        self,
        severity: str,
        estimated_cost_usd: float = 0.05,
        now_utc: Optional[datetime] = None,
        events_cfg: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Enforces P1 budget isolation:
        - Normal/low/error events may only consume the non-reserved share `(1 - p0_reserve_pct)`.
        - Critical/fatal (P0) events may consume the full daily budget including the P0 reserve.
        """
        st = self.get_budget_status(now_utc=now_utc, events_cfg=events_cfg)
        is_p0 = (severity or "").strip().lower() in P0_SEVERITIES
        est = max(0.0, float(estimated_cost_usd))

        if not is_p0 and st["runs_last_hour"] >= st["max_llm_runs_per_hour"]:
            return {
                "allowed": False,
                "bucket": "general",
                "reason": f"Hourly LLM run limit reached ({st['runs_last_hour']}/{st['max_llm_runs_per_hour']}).",
                "status": st,
            }

        # P0 gets a small emergency headroom of +50% on hourly runs (minimum +2) so outages are never starved
        p0_hourly_cap = max(st["max_llm_runs_per_hour"] + 2, int(math.ceil(st["max_llm_runs_per_hour"] * 1.5)))
        if is_p0 and st["runs_last_hour"] >= p0_hourly_cap:
            return {
                "allowed": False,
                "bucket": "p0_reserved",
                "reason": f"Emergency P0 hourly LLM run cap reached ({st['runs_last_hour']}/{p0_hourly_cap}).",
                "status": st,
            }

        if is_p0:
            if st["total_spent_usd"] + est > st["daily_limit_usd"] + 1e-9:
                return {
                    "allowed": False,
                    "bucket": "p0_reserved",
                    "reason": (
                        f"Daily total budget exhausted (${st['total_spent_usd']:.4f} / ${st['daily_limit_usd']:.2f})."
                    ),
                    "status": st,
                }
            bucket = "p0_reserved" if st["general_spent_usd"] + est > st["general_limit_usd"] else "general"
            return {"allowed": True, "bucket": bucket, "reason": "ok", "status": st}

        if st["general_spent_usd"] + est > st["general_limit_usd"] + 1e-9 or st["total_spent_usd"] + est > st["daily_limit_usd"] + 1e-9:
            return {
                "allowed": False,
                "bucket": "general",
                "reason": (
                    f"Non-P0 general budget exhausted (${st['general_spent_usd']:.4f} / ${st['general_limit_usd']:.2f}); "
                    f"remaining ${st['p0_remaining_usd']:.2f} is reserved for P0/CRITICAL incidents."
                ),
                "status": st,
            }
        return {"allowed": True, "bucket": "general", "reason": "ok", "status": st}

    def record_budget_usage(
        self,
        severity: str,
        cost_usd: float,
        token_input: int = 0,
        token_output: int = 0,
        inbox_id: str = "",
        rule_id: str = "",
        bucket: Optional[str] = None,
        now_utc: Optional[datetime] = None,
    ) -> None:
        eff_bucket = bucket or ("p0_reserved" if (severity or "").strip().lower() in P0_SEVERITIES else "general")
        self.db.run_query(
            """
            INSERT INTO event_budget_ledger (bucket, severity, inbox_id, rule_id, token_input, token_output, cost_usd, recorded_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                eff_bucket,
                (severity or "error").strip().lower(),
                inbox_id,
                rule_id,
                int(token_input),
                int(token_output),
                float(cost_usd),
                fmt_dt(now_utc),
            ),
            commit=True,
        )

    # ------------------------------------------------------------------
    # Watermarks
    # ------------------------------------------------------------------
    def get_watermark(self, source_id: str) -> Optional[Dict[str, Any]]:
        row = self.db.run_query(
            """
            SELECT source_id, connector_type, cursor_json, last_poll_at, last_event_at,
                   avg_interval_sec, consecutive_errors, last_error, status, updated_at
            FROM event_watermarks WHERE source_id = ?;
            """,
            (source_id,),
            fetch_all=False,
        )
        if not row:
            return None
        return {
            "source_id": row[0],
            "connector_type": row[1],
            "cursor": _safe_json_loads(row[2], {}),
            "last_poll_at": row[3],
            "last_event_at": row[4],
            "avg_interval_sec": float(row[5] or 0.0),
            "consecutive_errors": int(row[6] or 0),
            "last_error": row[7] or "",
            "status": row[8] or "ok",
            "updated_at": row[9],
        }

    def upsert_watermark(
        self,
        source_id: str,
        connector_type: str,
        cursor_obj: Optional[Dict[str, Any]] = None,
        last_event_at: Optional[str] = None,
        avg_interval_sec: Optional[float] = None,
        consecutive_errors: int = 0,
        last_error: str = "",
        status: str = "ok",
        now_utc: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        existing = self.get_watermark(source_id)
        now_s = fmt_dt(now_utc)
        eff_cursor = cursor_obj if cursor_obj is not None else (existing["cursor"] if existing else {})
        eff_last_evt = last_event_at if last_event_at is not None else (existing["last_event_at"] if existing else None)
        eff_avg = float(avg_interval_sec) if avg_interval_sec is not None else (existing["avg_interval_sec"] if existing else 0.0)
        self.db.run_query(
            """
            INSERT INTO event_watermarks (
                source_id, connector_type, cursor_json, last_poll_at, last_event_at,
                avg_interval_sec, consecutive_errors, last_error, status, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_id) DO UPDATE SET
                connector_type = excluded.connector_type,
                cursor_json = excluded.cursor_json,
                last_poll_at = excluded.last_poll_at,
                last_event_at = excluded.last_event_at,
                avg_interval_sec = excluded.avg_interval_sec,
                consecutive_errors = excluded.consecutive_errors,
                last_error = excluded.last_error,
                status = excluded.status,
                updated_at = excluded.updated_at;
            """,
            (
                source_id,
                connector_type,
                json.dumps(eff_cursor, ensure_ascii=False),
                now_s,
                eff_last_evt,
                eff_avg,
                int(consecutive_errors),
                last_error,
                status,
                now_s,
            ),
            commit=True,
        )
        return self.get_watermark(source_id) or {}

    def list_watermarks(self) -> List[Dict[str, Any]]:
        rows = self.db.run_query(
            """
            SELECT source_id, connector_type, cursor_json, last_poll_at, last_event_at,
                   avg_interval_sec, consecutive_errors, last_error, status, updated_at
            FROM event_watermarks ORDER BY source_id ASC;
            """
        ) or []
        return [
            {
                "source_id": r[0],
                "connector_type": r[1],
                "cursor": _safe_json_loads(r[2], {}),
                "last_poll_at": r[3],
                "last_event_at": r[4],
                "avg_interval_sec": float(r[5] or 0.0),
                "consecutive_errors": int(r[6] or 0),
                "last_error": r[7] or "",
                "status": r[8] or "ok",
                "updated_at": r[9],
            }
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Domain Events (Idempotent Insert)
    # ------------------------------------------------------------------
    def insert_domain_event(self, event: Dict[str, Any]) -> Tuple[str, bool]:
        """Insert a normalized NGEvent idempotently by idempotency_key. Returns (event_id, created)."""
        idem = str(event.get("idempotency_key") or "").strip()
        if not idem:
            raise ValueError("idempotency_key is required for domain events.")
        existing = self.db.run_query(
            "SELECT event_id FROM domain_events WHERE idempotency_key = ?;",
            (idem,),
            fetch_all=False,
        )
        if existing:
            return str(existing[0]), False

        event_id = str(event.get("event_id") or f"EVT-{uuid.uuid4().hex[:10].upper()}")
        payload = event.get("payload_redacted") if "payload_redacted" in event else event.get("payload", {})
        self.db.run_query(
            """
            INSERT INTO domain_events (
                event_id, idempotency_key, source_id, service_id, event_type, trust_level,
                severity, release_sha, strict_fp, coarse_fp, group_id, correlation_id,
                causation_id, chain_depth, actor, payload_redacted_json, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                event_id,
                idem,
                str(event.get("source_id", "")),
                str(event.get("service_id", "")),
                str(event.get("event_type", "ops.error")),
                str(event.get("trust_level", "semi_trusted")),
                str(event.get("severity", "error")).lower(),
                str(event.get("release_sha", "")),
                str(event.get("strict_fp", "")),
                str(event.get("coarse_fp", "")),
                str(event.get("group_id", "")),
                str(event.get("correlation_id", "")),
                str(event.get("causation_id", "")),
                int(event.get("chain_depth", 0)),
                str(event.get("actor", "external")),
                json.dumps(payload, ensure_ascii=False),
                str(event.get("created_at") or fmt_dt()),
            ),
            commit=True,
        )
        return event_id, True

    # ------------------------------------------------------------------
    # Error Groups & Priority Queue
    # ------------------------------------------------------------------
    def _row_to_group(self, r: Tuple[Any, ...]) -> Dict[str, Any]:
        return {
            "group_id": r[0],
            "service_id": r[1] or "",
            "strict_fp": r[2],
            "coarse_fp": r[3] or "",
            "title": r[4] or "",
            "status": r[5] or "NEW",
            "severity": r[6] or "error",
            "priority_score": float(r[7] or 0.0),
            "occurrence_count": int(r[8] or 0),
            "suppressed_pending_deploy_count": int(r[9] or 0),
            "attempts_count": int(r[10] or 0),
            "first_seen_at": r[11],
            "last_seen_at": r[12],
            "cooldown_until": r[13],
            "linked_task_id": r[14] or "",
            "parent_group_id": r[15] or "",
            "fix_commit_sha": r[16] or "",
            "fix_merged_at": r[17],
            "prod_deployed_at": r[18],
            "reservoir_samples": _safe_json_loads(r[19], []),
            "entropy_score": float(r[20] or 0.0),
            "ema_rate_per_hour": float(r[21] or 0.0),
            "flap_count": int(r[22] or 0),
            "last_status_change_at": r[23],
            "updated_at": r[24],
        }

    _GROUP_SELECT = (
        "SELECT group_id, service_id, strict_fp, coarse_fp, title, status, severity, "
        "priority_score, occurrence_count, suppressed_pending_deploy_count, attempts_count, "
        "first_seen_at, last_seen_at, cooldown_until, linked_task_id, parent_group_id, "
        "fix_commit_sha, fix_merged_at, prod_deployed_at, reservoir_samples_json, "
        "entropy_score, ema_rate_per_hour, flap_count, last_status_change_at, updated_at "
        "FROM error_groups"
    )

    def get_error_group(self, group_id: str) -> Optional[Dict[str, Any]]:
        row = self.db.run_query(f"{self._GROUP_SELECT} WHERE group_id = ?;", (group_id,), fetch_all=False)
        return self._row_to_group(row) if row else None

    def get_error_group_by_fp(self, strict_fp: str) -> Optional[Dict[str, Any]]:
        row = self.db.run_query(f"{self._GROUP_SELECT} WHERE strict_fp = ?;", (strict_fp,), fetch_all=False)
        return self._row_to_group(row) if row else None

    def upsert_error_group(
        self,
        strict_fp: str,
        service_id: str = "",
        coarse_fp: str = "",
        title: str = "",
        severity: str = "error",
        status: str = "NEW",
        occurrence_delta: int = 1,
        suppressed_delta: int = 0,
        reservoir_samples: Optional[List[Dict[str, Any]]] = None,
        cooldown_until: Optional[str] = None,
        is_spike: bool = False,
        now_utc: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        now_s = fmt_dt(now_utc)
        existing = self.get_error_group_by_fp(strict_fp)
        tier = self.get_service_tier(service_id or (existing["service_id"] if existing else ""))

        if existing:
            new_occ = existing["occurrence_count"] + max(0, int(occurrence_delta))
            new_sup = existing["suppressed_pending_deploy_count"] + max(0, int(suppressed_delta))
            eff_sev = severity if SEVERITY_WEIGHTS.get(severity.lower(), 0) > SEVERITY_WEIGHTS.get(existing["severity"].lower(), 0) else existing["severity"]
            score = compute_priority_score(eff_sev, tier, new_occ, is_spike=is_spike)
            samples = reservoir_samples if reservoir_samples is not None else existing["reservoir_samples"]
            cd = cooldown_until if cooldown_until is not None else existing["cooldown_until"]
            self.db.run_query(
                """
                UPDATE error_groups
                SET severity = ?, priority_score = ?, occurrence_count = ?,
                    suppressed_pending_deploy_count = ?, last_seen_at = ?,
                    cooldown_until = ?, reservoir_samples_json = ?, updated_at = ?
                WHERE group_id = ?;
                """,
                (
                    eff_sev.lower(),
                    score,
                    new_occ,
                    new_sup,
                    now_s,
                    cd,
                    json.dumps(samples, ensure_ascii=False),
                    now_s,
                    existing["group_id"],
                ),
                commit=True,
            )
            return self.get_error_group(existing["group_id"]) or existing

        group_id = f"GRP-{uuid.uuid4().hex[:8].upper()}"
        occ = max(1, int(occurrence_delta))
        score = compute_priority_score(severity, tier, occ, is_spike=is_spike)
        self.db.run_query(
            """
            INSERT INTO error_groups (
                group_id, service_id, strict_fp, coarse_fp, title, status, severity,
                priority_score, occurrence_count, suppressed_pending_deploy_count,
                first_seen_at, last_seen_at, cooldown_until, reservoir_samples_json,
                last_status_change_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                group_id,
                service_id,
                strict_fp,
                coarse_fp,
                (title or "")[:240],
                status,
                (severity or "error").lower(),
                score,
                occ,
                max(0, int(suppressed_delta)),
                now_s,
                now_s,
                cooldown_until,
                json.dumps(reservoir_samples or [], ensure_ascii=False),
                now_s,
                now_s,
            ),
            commit=True,
        )
        return self.get_error_group(group_id) or {}

    def update_group_status(
        self,
        group_id: str,
        new_status: str,
        *,
        linked_task_id: Optional[str] = None,
        parent_group_id: Optional[str] = None,
        fix_commit_sha: Optional[str] = None,
        fix_merged_at: Optional[str] = None,
        prod_deployed_at: Optional[str] = None,
        increment_flap: bool = False,
        now_utc: Optional[datetime] = None,
    ) -> Optional[Dict[str, Any]]:
        if new_status not in VALID_GROUP_STATUSES:
            raise ValueError(f"Invalid error_group status: {new_status!r}")
        existing = self.get_error_group(group_id)
        if not existing:
            return None
        now_s = fmt_dt(now_utc)
        flaps = existing["flap_count"] + (1 if increment_flap else 0)
        self.db.run_query(
            """
            UPDATE error_groups
            SET status = ?,
                linked_task_id = ?,
                parent_group_id = ?,
                fix_commit_sha = ?,
                fix_merged_at = ?,
                prod_deployed_at = ?,
                flap_count = ?,
                last_status_change_at = ?,
                updated_at = ?
            WHERE group_id = ?;
            """,
            (
                new_status,
                linked_task_id if linked_task_id is not None else existing["linked_task_id"],
                parent_group_id if parent_group_id is not None else existing["parent_group_id"],
                fix_commit_sha if fix_commit_sha is not None else existing["fix_commit_sha"],
                fix_merged_at if fix_merged_at is not None else existing["fix_merged_at"],
                prod_deployed_at if prod_deployed_at is not None else existing["prod_deployed_at"],
                flaps,
                now_s,
                now_s,
                group_id,
            ),
            commit=True,
        )
        return self.get_error_group(group_id)

    def list_priority_backlog(
        self,
        statuses: Optional[List[str]] = None,
        service_id: str = "",
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            clauses.append(f"status IN ({placeholders})")
            params.extend(statuses)
        if service_id:
            clauses.append("service_id = ?")
            params.append(service_id)
        where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, int(limit)))
        rows = self.db.run_query(
            f"{self._GROUP_SELECT}{where_sql} ORDER BY priority_score DESC, last_seen_at DESC LIMIT ?;",
            tuple(params),
        ) or []
        return [self._row_to_group(r) for r in rows]

    # ------------------------------------------------------------------
    # Agent Proposals & Human Feedback Loop (P5)
    # ------------------------------------------------------------------
    def create_proposal(
        self,
        target_type: str,
        target_id: str,
        recommended_action: str,
        recommended_value: str = "",
        confidence: float = 0.7,
        rationale: str = "",
        evidence: Optional[List[str]] = None,
        blast_radius: Optional[Dict[str, Any]] = None,
        companion_rule_id: str = "",
    ) -> Dict[str, Any]:
        prop_id = f"PROP-{uuid.uuid4().hex[:8].upper()}"
        self.db.run_query(
            """
            INSERT INTO agent_proposals (
                proposal_id, target_type, target_id, recommended_action, recommended_value,
                confidence, rationale, evidence_json, blast_radius_json, companion_rule_id, status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING');
            """,
            (
                prop_id,
                target_type,
                target_id,
                recommended_action,
                recommended_value,
                max(0.0, min(1.0, float(confidence))),
                rationale,
                json.dumps(evidence or [], ensure_ascii=False),
                json.dumps(blast_radius or {}, ensure_ascii=False),
                companion_rule_id,
            ),
            commit=True,
        )
        return self.get_proposal(prop_id) or {}

    def get_proposal(self, proposal_id: str) -> Optional[Dict[str, Any]]:
        row = self.db.run_query(
            """
            SELECT proposal_id, target_type, target_id, recommended_action, recommended_value,
                   confidence, rationale, evidence_json, blast_radius_json, companion_rule_id,
                   status, decided_by, decided_value, decided_reason, created_at, decided_at
            FROM agent_proposals WHERE proposal_id = ?;
            """,
            (proposal_id,),
            fetch_all=False,
        )
        if not row:
            return None
        return {
            "proposal_id": row[0],
            "target_type": row[1],
            "target_id": row[2],
            "recommended_action": row[3],
            "recommended_value": row[4] or "",
            "confidence": float(row[5] or 0.0),
            "rationale": row[6] or "",
            "evidence": _safe_json_loads(row[7], []),
            "blast_radius": _safe_json_loads(row[8], {}),
            "companion_rule_id": row[9] or "",
            "status": row[10],
            "decided_by": row[11] or "",
            "decided_value": row[12] or "",
            "decided_reason": row[13] or "",
            "created_at": row[14],
            "decided_at": row[15],
        }

    def list_proposals(self, status: str = "PENDING", limit: int = 50) -> List[Dict[str, Any]]:
        if status and status.upper() != "ALL":
            rows = self.db.run_query(
                """
                SELECT proposal_id FROM agent_proposals WHERE status = ?
                ORDER BY created_at DESC LIMIT ?;
                """,
                (status.upper(), max(1, int(limit))),
            ) or []
        else:
            rows = self.db.run_query(
                "SELECT proposal_id FROM agent_proposals ORDER BY created_at DESC LIMIT ?;",
                (max(1, int(limit)),),
            ) or []
        out: List[Dict[str, Any]] = []
        for (pid,) in rows:
            item = self.get_proposal(pid)
            if item:
                out.append(item)
        return out

    def decide_proposal(
        self,
        proposal_id: str,
        decision: str,
        decided_by: str = "human",
        override_value: str = "",
        reason: str = "",
        service_id: str = "",
        rule_override: str = "",
    ) -> Dict[str, Any]:
        """
        Applies human decision (APPROVED | OVERRIDDEN | REJECTED), updates companion dedup_rule /
        target error_group where applicable, and records feedback in proposal_feedback (P5).
        """
        norm = decision.strip().upper()
        if norm not in ("APPROVED", "OVERRIDDEN", "REJECTED"):
            raise ValueError(f"Invalid proposal decision: {decision!r}")
        prop = self.get_proposal(proposal_id)
        if not prop:
            raise ValueError(f"Proposal '{proposal_id}' not found.")
        if str(prop.get("status") or "").upper() != "PENDING":
            raise ValueError(f"Proposal '{proposal_id}' was already decided (status={prop['status']}).")

        comp_rule = prop.get("companion_rule_id") or (prop["target_id"] if prop["target_type"] == "dedup_rule" else "")
        ov_rule = ""
        if norm == "OVERRIDDEN":
            ov_clean = override_value.strip()
            if not ov_clean:
                raise ValueError("Non-empty override_value is required for OVERRIDDEN decision.")
            ov_tok = ov_clean.split()[0]
            if prop["target_type"] == "dedup_rule":
                ov_rule = ov_tok.upper()
                if ov_rule not in VALID_DEDUP_RULE_STATUSES:
                    raise ValueError(
                        f"Invalid dedup_rule override status '{ov_tok}'. "
                        f"Allowed: {', '.join(sorted(VALID_DEDUP_RULE_STATUSES))}."
                    )
            elif prop["target_type"] == "error_group":
                if ov_tok not in VALID_GROUP_STATUSES:
                    raise ValueError(
                        f"Invalid error_group override status '{ov_tok}'. "
                        f"Allowed: {', '.join(sorted(VALID_GROUP_STATUSES))}."
                    )
            elif comp_rule and ov_tok.upper() in VALID_DEDUP_RULE_STATUSES:
                ov_rule = ov_tok.upper()

            if rule_override.strip():
                if not comp_rule:
                    raise ValueError("Cannot apply rule_override: proposal has no companion dedup rule.")
                ov_rule = rule_override.strip().split()[0].upper()
                if ov_rule not in VALID_DEDUP_RULE_STATUSES:
                    raise ValueError(
                        f"Invalid dedup_rule override status '{rule_override.strip()}'. "
                        f"Allowed: {', '.join(sorted(VALID_DEDUP_RULE_STATUSES))}."
                    )

        now_s = fmt_dt()
        eff_val = override_value.strip() if norm == "OVERRIDDEN" else (prop["recommended_value"] if norm == "APPROVED" else "")
        self.db.run_query(
            """
            UPDATE agent_proposals
            SET status = ?, decided_by = ?, decided_value = ?, decided_reason = ?, decided_at = ?
            WHERE proposal_id = ?;
            """,
            (norm, decided_by, eff_val, reason, now_s, proposal_id),
            commit=True,
        )

        # Apply side effects on companion dedup_rule or error_group
        if comp_rule:
            if norm == "APPROVED" and prop["recommended_action"] == "rollback_dedup_rule":
                self.db.run_query(
                    "UPDATE dedup_rules SET status = 'ROLLED_BACK', rolled_back_reason = ?, updated_at = ? WHERE rule_id = ?;",
                    (reason or prop["rationale"], now_s, comp_rule),
                    commit=True,
                )
            elif norm == "APPROVED":
                self.db.run_query(
                    "UPDATE dedup_rules SET status = 'ACTIVE', updated_at = ? WHERE rule_id = ?;",
                    (now_s, comp_rule),
                    commit=True,
                )
            elif norm == "REJECTED":
                self.db.run_query(
                    "UPDATE dedup_rules SET status = 'REJECTED', rolled_back_reason = ?, updated_at = ? WHERE rule_id = ?;",
                    (reason or "Rejected by human reviewer", now_s, comp_rule),
                    commit=True,
                )
            elif norm == "OVERRIDDEN" and ov_rule:
                if ov_rule in ("ACTIVE", "SHADOW", "SUSPECT"):
                    self.db.run_query(
                        "UPDATE dedup_rules SET status = ?, updated_at = ? WHERE rule_id = ?;",
                        (ov_rule, now_s, comp_rule),
                        commit=True,
                    )
                else:
                    self.db.run_query(
                        "UPDATE dedup_rules SET status = ?, rolled_back_reason = ?, updated_at = ? WHERE rule_id = ?;",
                        (ov_rule, reason or f"Overridden to {ov_rule}", now_s, comp_rule),
                        commit=True,
                    )

        eff_service = service_id
        if prop["target_type"] == "error_group":
            grp = self.get_error_group(prop["target_id"])
            if grp:
                eff_service = eff_service or grp["service_id"]
                if norm in ("APPROVED", "OVERRIDDEN"):
                    target_status = eff_val.split()[0] if eff_val else ""
                    if target_status in VALID_GROUP_STATUSES:
                        self.update_group_status(grp["group_id"], target_status)
                elif norm == "REJECTED" and grp["status"] == "AWAITING_REVIEW":
                    self.update_group_status(grp["group_id"], "NEW")

        # Record feedback loop entry (P5)
        self.db.run_query(
            """
            INSERT INTO proposal_feedback (
                proposal_id, target_type, recommended_action, decision,
                human_override, reason, service_id, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                proposal_id,
                prop["target_type"],
                prop["recommended_action"],
                norm,
                override_value if norm == "OVERRIDDEN" else "",
                reason,
                eff_service,
                now_s,
            ),
            commit=True,
        )
        return self.get_proposal(proposal_id) or prop

    def get_recent_proposal_feedback(self, service_id: str = "", limit: int = 10) -> List[Dict[str, Any]]:
        if service_id:
            rows = self.db.run_query(
                """
                SELECT proposal_id, target_type, recommended_action, decision,
                       human_override, reason, service_id, created_at
                FROM proposal_feedback
                WHERE service_id = ? OR service_id = ''
                ORDER BY id DESC LIMIT ?;
                """,
                (service_id, max(1, int(limit))),
            ) or []
        else:
            rows = self.db.run_query(
                """
                SELECT proposal_id, target_type, recommended_action, decision,
                       human_override, reason, service_id, created_at
                FROM proposal_feedback ORDER BY id DESC LIMIT ?;
                """,
                (max(1, int(limit)),),
            ) or []
        return [
            {
                "proposal_id": r[0],
                "target_type": r[1],
                "recommended_action": r[2],
                "decision": r[3],
                "human_override": r[4] or "",
                "reason": r[5] or "",
                "service_id": r[6] or "",
                "created_at": r[7],
            }
            for r in rows
        ]

    def get_proposal_precision_stats(self) -> Dict[str, Any]:
        rows = self.db.run_query(
            "SELECT decision, COUNT(*) FROM proposal_feedback GROUP BY decision;"
        ) or []
        counts = {str(d).upper(): int(c) for d, c in rows}
        total = sum(counts.values())
        approved = counts.get("APPROVED", 0)
        overridden = counts.get("OVERRIDDEN", 0)
        rejected = counts.get("REJECTED", 0)
        precision_pct = round((approved / total) * 100.0, 1) if total > 0 else None
        return {
            "total_reviewed": total,
            "approved": approved,
            "overridden": overridden,
            "rejected": rejected,
            "accepted_pct": precision_pct,
        }

    # ------------------------------------------------------------------
    # Deployments & Rollback Tracking (P3)
    # ------------------------------------------------------------------
    def record_deployment_event(
        self,
        service_id: str,
        environment: str = "prod",
        commit_sha: str = "",
        release_version: str = "",
        task_id: str = "",
        status: str = "succeeded",
        rollback_reason: str = "",
        now_utc: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        from ngpowers.ops.deployments_repo import record_deployment_unified

        now_s = fmt_dt(now_utc)
        rec = record_deployment_unified(
            service_id,
            environment=environment,
            commit_sha=commit_sha,
            release_version=release_version,
            task_id=task_id,
            status=status,
            rollback_reason=rollback_reason,
            deployed_at=now_s,
            emit_audit=False,
            project_root=self.project_root,
            db_path=self.db_path,
        )
        return {
            "deployment_id": rec["deployment_id"],
            "service_id": service_id,
            "environment": rec["environment"],
            "commit_sha": rec["commit_sha"],
            "release_version": rec["release_version"],
            "status": rec["status"],
            "deployed_at": rec["deployed_at"],
            "rolled_back_at": rec["rolled_back_at"],
            "rollback_reason": rec["rollback_reason"],
        }

    def get_latest_deployment(self, service_id: str, environment: str = "prod") -> Optional[Dict[str, Any]]:
        row = self.db.run_query(
            """
            SELECT deployment_id, task_id, service_id, environment, status,
                   deployed_at, commit_sha, release_version, rolled_back_at, rollback_reason
            FROM deployments
            WHERE service_id = ? AND environment = ?
            ORDER BY deployed_at DESC, rowid DESC LIMIT 1;
            """,
            (service_id, environment.strip().lower()),
            fetch_all=False,
        )
        if not row:
            return None
        return {
            "deployment_id": row[0],
            "task_id": row[1] or "",
            "service_id": row[2],
            "environment": row[3],
            "status": row[4],
            "deployed_at": row[5],
            "commit_sha": row[6] or "",
            "release_version": row[7] or "",
            "rolled_back_at": row[8],
            "rollback_reason": row[9] or "",
        }

    def is_commit_rolled_back(self, service_id: str, commit_sha: str, environment: str = "prod") -> bool:
        if not commit_sha:
            return False
        from ngpowers.ops.deployments_repo import commits_match

        rows = self.db.run_query(
            """
            SELECT commit_sha FROM deployments
            WHERE service_id = ? AND environment = ? AND status = 'rolled_back' AND commit_sha != '';
            """,
            (service_id, environment.strip().lower()),
            fetch_all=True,
        ) or []
        return any(commits_match(str(r[0] or ""), commit_sha) for r in rows)

    # ------------------------------------------------------------------
    # Daemon Runtime State & Transactional Outbox (Crash Recovery)
    # ------------------------------------------------------------------
    def get_daemon_state(self) -> Dict[str, Any]:
        row = self.db.run_query(
            """
            SELECT desired_state, instance_uuid, pid, process_create_time, os_boot_id,
                   heartbeat_at, started_at, stopped_reason, last_backup_at, updated_at
            FROM daemon_runtime_state WHERE singleton_id = 1;
            """,
            fetch_all=False,
        )
        if not row:
            return {
                "desired_state": "STOPPED",
                "instance_uuid": "",
                "pid": 0,
                "process_create_time": 0.0,
                "os_boot_id": "",
                "heartbeat_at": None,
                "started_at": None,
                "stopped_reason": "",
                "last_backup_at": None,
                "updated_at": None,
            }
        return {
            "desired_state": row[0],
            "instance_uuid": row[1] or "",
            "pid": int(row[2] or 0),
            "process_create_time": float(row[3] or 0.0),
            "os_boot_id": row[4] or "",
            "heartbeat_at": row[5],
            "started_at": row[6],
            "stopped_reason": row[7] or "",
            "last_backup_at": row[8],
            "updated_at": row[9],
        }

    def update_daemon_state(
        self,
        *,
        desired_state: Optional[str] = None,
        instance_uuid: Optional[str] = None,
        pid: Optional[int] = None,
        process_create_time: Optional[float] = None,
        os_boot_id: Optional[str] = None,
        heartbeat_at: Optional[str] = None,
        started_at: Optional[str] = None,
        stopped_reason: Optional[str] = None,
        last_backup_at: Optional[str] = None,
        now_utc: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        cur = self.get_daemon_state()
        now_s = fmt_dt(now_utc)
        self.db.run_query(
            """
            INSERT INTO daemon_runtime_state (
                singleton_id, desired_state, instance_uuid, pid, process_create_time,
                os_boot_id, heartbeat_at, started_at, stopped_reason, last_backup_at, updated_at
            )
            VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(singleton_id) DO UPDATE SET
                desired_state = excluded.desired_state,
                instance_uuid = excluded.instance_uuid,
                pid = excluded.pid,
                process_create_time = excluded.process_create_time,
                os_boot_id = excluded.os_boot_id,
                heartbeat_at = excluded.heartbeat_at,
                started_at = excluded.started_at,
                stopped_reason = excluded.stopped_reason,
                last_backup_at = excluded.last_backup_at,
                updated_at = excluded.updated_at;
            """,
            (
                desired_state if desired_state is not None else cur["desired_state"],
                instance_uuid if instance_uuid is not None else cur["instance_uuid"],
                int(pid) if pid is not None else cur["pid"],
                float(process_create_time) if process_create_time is not None else cur["process_create_time"],
                os_boot_id if os_boot_id is not None else cur["os_boot_id"],
                heartbeat_at if heartbeat_at is not None else cur["heartbeat_at"],
                started_at if started_at is not None else cur["started_at"],
                stopped_reason if stopped_reason is not None else cur["stopped_reason"],
                last_backup_at if last_backup_at is not None else cur["last_backup_at"],
                now_s,
            ),
            commit=True,
        )
        return self.get_daemon_state()

    def create_outbox_intent(
        self,
        intent_type: str,
        *,
        inbox_id: str = "",
        group_id: str = "",
        strict_fp: str = "",
        payload: Optional[Dict[str, Any]] = None,
    ) -> str:
        intent_id = f"OUT-{uuid.uuid4().hex[:8].upper()}"
        now_s = fmt_dt()
        self.db.run_query(
            """
            INSERT INTO outbox_intents (
                intent_id, inbox_id, group_id, strict_fp, intent_type,
                external_ref, payload_json, status, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, '', ?, 'PENDING', ?, ?);
            """,
            (intent_id, inbox_id, group_id, strict_fp, intent_type, json.dumps(payload or {}, ensure_ascii=False), now_s, now_s),
            commit=True,
        )
        return intent_id

    def update_outbox_intent(self, intent_id: str, status: str, external_ref: str = "") -> None:
        self.db.run_query(
            """
            UPDATE outbox_intents
            SET status = ?, external_ref = CASE WHEN ? != '' THEN ? ELSE external_ref END, updated_at = ?
            WHERE intent_id = ?;
            """,
            (status, external_ref, external_ref, fmt_dt(), intent_id),
            commit=True,
        )

    def list_pending_outbox_intents(self) -> List[Dict[str, Any]]:
        rows = self.db.run_query(
            """
            SELECT intent_id, inbox_id, group_id, strict_fp, intent_type,
                   external_ref, payload_json, status, created_at, updated_at
            FROM outbox_intents WHERE status IN ('PENDING', 'INTERRUPTED')
            ORDER BY created_at ASC;
            """
        ) or []
        return [
            {
                "intent_id": r[0],
                "inbox_id": r[1] or "",
                "group_id": r[2] or "",
                "strict_fp": r[3] or "",
                "intent_type": r[4],
                "external_ref": r[5] or "",
                "payload": _safe_json_loads(r[6], {}),
                "status": r[7],
                "created_at": r[8],
                "updated_at": r[9],
            }
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Event Inbox
    # ------------------------------------------------------------------
    def create_inbox_entry(
        self,
        group_id: str,
        rule_id: str,
        action_tier: str,
        *,
        executor_used: str = "deterministic",
        shadow_simulated: bool = False,
        worktree_path: str = "",
        brief_path: str = "",
        status: str = "QUEUED",
        owner_instance_uuid: str = "",
    ) -> str:
        inbox_id = f"INB-{uuid.uuid4().hex[:8].upper()}"
        self.db.run_query(
            """
            INSERT INTO event_inbox (
                inbox_id, group_id, rule_id, action_tier, executor_used, shadow_simulated,
                worktree_path, brief_path, status, owner_instance_uuid, started_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                inbox_id,
                group_id,
                rule_id,
                action_tier,
                executor_used,
                1 if shadow_simulated else 0,
                worktree_path,
                brief_path,
                status,
                owner_instance_uuid,
                fmt_dt(),
            ),
            commit=True,
        )
        return inbox_id

    def update_inbox_entry(
        self,
        inbox_id: str,
        *,
        status: Optional[str] = None,
        worktree_path: Optional[str] = None,
        brief_path: Optional[str] = None,
        pr_url: Optional[str] = None,
        token_input: Optional[int] = None,
        token_output: Optional[int] = None,
        cost_usd: Optional[float] = None,
        error_summary: Optional[str] = None,
        increment_crash_retries: bool = False,
        mark_finished: bool = False,
    ) -> None:
        sets: List[str] = []
        params: List[Any] = []
        if status is not None:
            sets.append("status = ?")
            params.append(status)
        if worktree_path is not None:
            sets.append("worktree_path = ?")
            params.append(worktree_path)
        if brief_path is not None:
            sets.append("brief_path = ?")
            params.append(brief_path)
        if pr_url is not None:
            sets.append("pr_url = ?")
            params.append(pr_url)
        if token_input is not None:
            sets.append("token_input = ?")
            params.append(int(token_input))
        if token_output is not None:
            sets.append("token_output = ?")
            params.append(int(token_output))
        if cost_usd is not None:
            sets.append("cost_usd = ?")
            params.append(float(cost_usd))
        if error_summary is not None:
            sets.append("error_summary = ?")
            params.append(error_summary[:500])
        if increment_crash_retries:
            sets.append("crash_retries = crash_retries + 1")
        if mark_finished:
            sets.append("finished_at = ?")
            params.append(fmt_dt())
        if not sets:
            return
        params.append(inbox_id)
        self.db.run_query(f"UPDATE event_inbox SET {', '.join(sets)} WHERE inbox_id = ?;", tuple(params), commit=True)

    # ------------------------------------------------------------------
    # Retention GC
    # ------------------------------------------------------------------
    def run_retention_gc(
        self,
        raw_payload_ttl_days: int = 14,
        worktree_ttl_hours: int = 48,
        now_utc: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Prunes raw payloads older than TTL while keeping aggregates, and cleans expired evt-* worktrees."""
        now = now_utc or utc_now()
        payload_cutoff = fmt_dt(now - timedelta(days=max(1, int(raw_payload_ttl_days))))
        wt_cutoff = fmt_dt(now - timedelta(hours=max(1, int(worktree_ttl_hours))))

        old_evts = self.db.run_query(
            "SELECT COUNT(*) FROM domain_events WHERE created_at < ? AND payload_redacted_json != '{}';",
            (payload_cutoff,),
            fetch_all=False,
        )
        pruned_payloads = int(old_evts[0]) if old_evts else 0
        if pruned_payloads > 0:
            self.db.run_query(
                "UPDATE domain_events SET payload_redacted_json = '{}' WHERE created_at < ?;",
                (payload_cutoff,),
                commit=True,
            )

        # Clean finished event worktrees strictly under .ngpowers/workspaces/evt-*
        ws_root = os.path.join(self.project_root, ".ngpowers", "workspaces")
        rows_wt = self.db.run_query(
            """
            SELECT inbox_id, worktree_path FROM event_inbox
            WHERE worktree_path != '' AND status IN ('DONE', 'FAILED', 'CANCELLED', 'RESOLVED')
              AND finished_at IS NOT NULL AND finished_at < ?;
            """,
            (wt_cutoff,),
        ) or []
        cleaned_worktrees: List[str] = []
        for inbox_id, wt_path in rows_wt:
            if not wt_path or not os.path.isdir(wt_path):
                continue
            try:
                safe_wt = ensure_within_root(ws_root, wt_path, "event_worktree_gc")
            except ValueError:
                continue
            if not os.path.basename(safe_wt).startswith("evt-"):
                continue
            try:
                subprocess.run(
                    ["git", "worktree", "remove", "--force", safe_wt],
                    cwd=self.project_root,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=20,
                )
            except Exception:
                pass
            if os.path.isdir(safe_wt):
                shutil.rmtree(safe_wt, ignore_errors=True)
            cleaned_worktrees.append(safe_wt)
            self.update_inbox_entry(inbox_id, worktree_path="")

        return {
            "pruned_raw_payloads": pruned_payloads,
            "cleaned_worktrees": cleaned_worktrees,
        }

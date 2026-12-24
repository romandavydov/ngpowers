#!/usr/bin/env python3
"""
event_doctor.py - Episodic Event & Deduplication Health Auditor (`ngpowers events doctor`).

Performs 6 core anti-over-dedup / anti-blindness checks plus Release-Visibility Auto-Audit:
1. Post-Deploy Zombie Check (fix deployed in prod, yet suppressed errors keep arriving).
2. Stale Pending-Deploy Audit (fix merged > N hours ago, never deployed while errors are suppressed).
3. Bucket Entropy & Over-Dedup Audit (detects heterogeneous stacktraces/exceptions merged into one bucket,
   marks suspect dedup_rules, and creates human-approved rollback / bucket-split proposals).
4. Silent Volume / Blast-Radius Spike Check (wakes up cooled-down groups on >= 10x rate jump).
5. Flapping Detector (freezes groups oscillating OPEN <-> RESOLVED >= N times in 24h).
6. Connector Dead-Man's Switch (alerts on auth failures, consecutive poll errors, or silent blindness;
   respects startup_grace_sec after reboot).
7. Release-Visibility Auto-Audit (checks if project services/libs publish commit_sha/version in logs or
   health endpoints; if missing, marks timestamp_fallback and creates a PDLC Intent-Lite proposal).
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from ngpowers.events.store import EventStore, compute_priority_score, fmt_dt, parse_dt, utc_now
from ngpowers.core.config import (
    AGENT_ENV_DIRS,
    bootstrap_framework_paths,
    get_events_config,
    get_project_root,
    load_config,
    resolve_component_paths,
)

bootstrap_framework_paths()

_RE_AUTH_ERROR = re.compile(r"(?:401|403|unauthori[sz]ed|forbidden|invalid\s+token|auth(?:entication)?\s+fail|expired)", re.IGNORECASE)
_RE_VERSION_IN_LOGS = re.compile(
    r"(?:commit_sha|git_sha|git_commit|build_sha|release_sha|app_version|build_version|BUILD_COMMIT|ldflags.*version|service\.version)",
    re.IGNORECASE,
)
_RE_VERSION_ENDPOINT = re.compile(
    r"""(?:["'`]/(?:version|healthz?|readyz?|livez?|info|actuator/health|actuator/info)["'`])""",
    re.IGNORECASE,
)
_SCAN_SKIP_DIRS = frozenset({
    ".git", "node_modules", "vendor", "target", "dist", "build", ".venv",
    "bin", "obj", "__pycache__", ".pytest_cache", "tests", "test", "docs",
}) | set(AGENT_ENV_DIRS)
_CODE_EXTS = frozenset({".py", ".go", ".rs", ".cs", ".ts", ".tsx", ".js", ".jsx", ".java", ".kt", ".yml", ".yaml", ".toml", ".mk"})


class EventDoctor:
    """Runs episodic health audits on error_groups, dedup_rules, connectors, and release provenance."""

    def __init__(self, project_root: Optional[str] = None, db_path: Optional[str] = None):
        self.project_root = os.path.abspath(project_root or get_project_root())
        self.store = EventStore(project_root=self.project_root, db_path=db_path)

    def _has_open_proposal(self, target_type: str, target_id: str, recommended_action: str) -> bool:
        row = self.store.db.run_query(
            """
            SELECT 1 FROM agent_proposals
            WHERE target_type = ? AND target_id = ? AND recommended_action = ? AND status = 'PENDING'
            LIMIT 1;
            """,
            (target_type, target_id, recommended_action),
            fetch_all=False,
        )
        return row is not None

    # ------------------------------------------------------------------
    # Check 1: Post-Deploy Zombie Check
    # ------------------------------------------------------------------
    def check_post_deploy_zombies(self, now_utc: datetime, grace_minutes: int = 10, *, read_only: bool = False) -> List[Dict[str, Any]]:
        findings: List[Dict[str, Any]] = []
        rows = self.store.list_priority_backlog(
            statuses=["FIX_MERGED_PENDING_DEPLOY", "DEPLOYED_MONITORING", "DEPLOYED_AWAITING_NATURAL_TRAFFIC", "RESOLVED"],
            limit=200,
        )
        for grp in rows:
            svc = grp["service_id"]
            fix_sha = grp["fix_commit_sha"]
            fix_merged_dt = parse_dt(grp["fix_merged_at"])
            last_seen_dt = parse_dt(grp["last_seen_at"])
            if not last_seen_dt:
                continue

            # Resolve actual prod deployment from deployments table or group.prod_deployed_at
            dep = self.store.get_latest_deployment(svc, "prod") if svc else None
            if fix_sha and self.store.is_commit_rolled_back(svc, fix_sha, "prod"):
                # Rollback already happened (P3) - not a zombie; ensure group reflects FIX_ROLLED_BACK
                if not read_only and grp["status"] != "FIX_ROLLED_BACK":
                    self.store.update_group_status(grp["group_id"], "FIX_ROLLED_BACK", now_utc=now_utc)
                continue

            prod_dep_dt = parse_dt(grp["prod_deployed_at"])
            if dep and dep["status"] == "succeeded":
                from ngpowers.ops.deployments_repo import commits_match

                dep_dt = parse_dt(dep["deployed_at"])
                if (fix_sha and commits_match(dep["commit_sha"], fix_sha)) or (fix_merged_dt and dep_dt and dep_dt >= fix_merged_dt):
                    prod_dep_dt = dep_dt

            if prod_dep_dt is None:
                continue

            grace_end = prod_dep_dt + timedelta(minutes=max(0, int(grace_minutes)))
            if last_seen_dt > grace_end:
                # Errors keep arriving AFTER fix was deployed in prod + grace period!
                before_samples = [
                    s for s in grp["reservoir_samples"]
                    if (parse_dt(s.get("ts")) or prod_dep_dt) <= prod_dep_dt
                ]
                after_samples = [
                    s for s in grp["reservoir_samples"]
                    if (parse_dt(s.get("ts")) or prod_dep_dt) > grace_end
                ]
                if not read_only:
                    self.store.update_group_status(
                        grp["group_id"],
                        "REGRESSION_OR_OVERDEDUP",
                        prod_deployed_at=fmt_dt(prod_dep_dt),
                        increment_flap=True,
                        now_utc=now_utc,
                    )
                    # Reset cooldown so backlog surfaces immediately
                    self.store.db.run_query(
                        "UPDATE error_groups SET cooldown_until = NULL WHERE group_id = ?;",
                        (grp["group_id"],),
                        commit=True,
                    )
                    if not self._has_open_proposal("error_group", grp["group_id"], "investigate_post_deploy_zombie"):
                        self.store.create_proposal(
                            target_type="error_group",
                            target_id=grp["group_id"],
                            recommended_action="investigate_post_deploy_zombie",
                            recommended_value="REGRESSION_OR_OVERDEDUP",
                            confidence=0.95,
                            rationale=(
                                f"Fix ({fix_sha or 'merged'}) was deployed to prod at {fmt_dt(prod_dep_dt)}, "
                                f"yet errors continued at {fmt_dt(last_seen_dt)} (past {grace_minutes}m grace window). "
                                "Either the fix failed (REGRESSION) or an overly broad dedup rule is swallowing a new bug."
                            ),
                            evidence=[
                                f"Service: {svc}",
                                f"Samples before deploy: {len(before_samples)}, after grace: {len(after_samples)}",
                                f"Latest sample: {(after_samples[-1].get('message', '') if after_samples else grp['title'])[:200]}",
                            ],
                        )
                findings.append({
                    "check": "post_deploy_zombie",
                    "severity": "critical",
                    "group_id": grp["group_id"],
                    "service_id": svc,
                    "fix_commit_sha": fix_sha,
                    "prod_deployed_at": fmt_dt(prod_dep_dt),
                    "last_seen_at": fmt_dt(last_seen_dt),
                    "before_sample_count": len(before_samples),
                    "after_sample_count": len(after_samples),
                })
        return findings

    # ------------------------------------------------------------------
    # Check 2: Stale Pending-Deploy Audit
    # ------------------------------------------------------------------
    def check_stale_pending_deploys(self, now_utc: datetime, stale_hours: int = 24, *, read_only: bool = False) -> List[Dict[str, Any]]:
        findings: List[Dict[str, Any]] = []
        cutoff = now_utc - timedelta(hours=max(1, int(stale_hours)))
        rows = self.store.list_priority_backlog(statuses=["FIX_MERGED_PENDING_DEPLOY"], limit=200)
        for grp in rows:
            merged_dt = parse_dt(grp["fix_merged_at"]) or parse_dt(grp["last_status_change_at"])
            if merged_dt and merged_dt < cutoff and grp["suppressed_pending_deploy_count"] > 0:
                age_hrs = round((now_utc - merged_dt).total_seconds() / 3600.0, 1)
                if not read_only and not self._has_open_proposal("error_group", grp["group_id"], "escalate_stale_pending_deploy"):
                    self.store.create_proposal(
                        target_type="error_group",
                        target_id=grp["group_id"],
                        recommended_action="escalate_stale_pending_deploy",
                        recommended_value="IN_PROGRESS",
                        confidence=0.90,
                        rationale=(
                            f"Fix {grp['fix_commit_sha'] or grp['linked_task_id']} has been waiting for prod deploy "
                            f"for {age_hrs}h while {grp['suppressed_pending_deploy_count']} errors were suppressed."
                        ),
                        evidence=[f"Merged at: {fmt_dt(merged_dt)}", f"Suppressed count: {grp['suppressed_pending_deploy_count']}"],
                    )
                findings.append({
                    "check": "stale_pending_deploy",
                    "severity": "high",
                    "group_id": grp["group_id"],
                    "service_id": grp["service_id"],
                    "age_hours": age_hrs,
                    "suppressed_count": grp["suppressed_pending_deploy_count"],
                })
        return findings

    # ------------------------------------------------------------------
    # Check 3: Bucket Entropy & Over-Dedup Audit
    # ------------------------------------------------------------------
    def check_bucket_entropy(self, now_utc: datetime, split_threshold: int = 3, *, read_only: bool = False) -> List[Dict[str, Any]]:
        findings: List[Dict[str, Any]] = []
        rows = self.store.list_priority_backlog(
            statuses=["NEW", "TRIAGING", "AWAITING_REVIEW", "IN_PROGRESS", "FIX_MERGED_PENDING_DEPLOY", "REGRESSION_OR_OVERDEDUP"],
            limit=200,
        )
        active_rules = self.store.db.run_query(
            "SELECT rule_id, name, pattern_spec_json FROM dedup_rules WHERE status = 'ACTIVE';"
        ) or []

        for grp in rows:
            samples = grp["reservoir_samples"] or []
            if len(samples) < 2:
                continue
            unique_sigs: Set[str] = set()
            for s in samples:
                err_t = str(s.get("error_type") or "GenericError")
                top_f = str(s.get("top_frame") or (s.get("frames")[0] if s.get("frames") else ""))
                sig = f"{err_t}|{top_f}" if top_f else f"{err_t}|{str(s.get('message', ''))[:40]}"
                unique_sigs.add(sig)

            entropy = float(len(unique_sigs))
            if not read_only:
                self.store.db.run_query(
                    "UPDATE error_groups SET entropy_score = ?, updated_at = ? WHERE group_id = ?;",
                    (entropy, fmt_dt(now_utc), grp["group_id"]),
                    commit=True,
                )
            if len(unique_sigs) >= int(split_threshold):
                # Identify any active dedup_rules matching samples inside this over-broad bucket
                suspect_rule_ids: List[str] = []
                for rid, rname, spec_raw in active_rules:
                    try:
                        pat = (json.loads(spec_raw or "{}")).get("pattern", "")
                    except Exception:
                        pat = ""
                    if not pat:
                        continue
                    try:
                        if any(re.search(pat, str(s.get("message", ""))) for s in samples):
                            suspect_rule_ids.append(rid)
                            if not read_only:
                                self.store.db.run_query(
                                    "UPDATE dedup_rules SET status = 'SUSPECT', updated_at = ? WHERE rule_id = ?;",
                                    (fmt_dt(now_utc), rid),
                                    commit=True,
                                )
                    except re.error:
                        continue

                if not read_only:
                    if suspect_rule_ids:
                        for srid in suspect_rule_ids:
                            if not self._has_open_proposal("dedup_rule", srid, "rollback_dedup_rule"):
                                self.store.create_proposal(
                                    target_type="dedup_rule",
                                    target_id=srid,
                                    recommended_action="rollback_dedup_rule",
                                    recommended_value="ROLLED_BACK",
                                    confidence=0.88,
                                    rationale=(
                                        f"Over-deduplication detected in {grp['group_id']}: {len(unique_sigs)} distinct "
                                        f"exception/stack signatures collapsed into one bucket. Recommend rolling back rule {srid} and splitting bucket."
                                    ),
                                    evidence=sorted(unique_sigs)[:8],
                                    companion_rule_id=srid,
                                )
                    elif not self._has_open_proposal("error_group", grp["group_id"], "split_error_group"):
                        self.store.create_proposal(
                            target_type="error_group",
                            target_id=grp["group_id"],
                            recommended_action="split_error_group",
                            recommended_value="NEW",
                            confidence=0.85,
                            rationale=(
                                f"Bucket entropy exceeded threshold ({len(unique_sigs)} >= {split_threshold} distinct signatures) "
                                "inside a single deduplicated group."
                            ),
                            evidence=sorted(unique_sigs)[:8],
                        )

                findings.append({
                    "check": "bucket_entropy_overdedup",
                    "severity": "high",
                    "group_id": grp["group_id"],
                    "service_id": grp["service_id"],
                    "unique_signatures": len(unique_sigs),
                    "signatures_preview": sorted(unique_sigs)[:6],
                    "suspect_rule_ids": suspect_rule_ids,
                })
        return findings

    # ------------------------------------------------------------------
    # Check 4: Silent Volume / Blast-Radius Spike
    # ------------------------------------------------------------------
    def check_silent_volume_spikes(self, now_utc: datetime, spike_multiplier: float = 10.0, *, read_only: bool = False) -> List[Dict[str, Any]]:
        findings: List[Dict[str, Any]] = []
        hour_ago = fmt_dt(now_utc - timedelta(hours=1))
        rows = self.store.list_priority_backlog(
            statuses=["NEW", "AWAITING_REVIEW", "IGNORED", "TRIAGING"],
            limit=200,
        )
        for grp in rows:
            ema = float(grp["ema_rate_per_hour"] or 0.0)
            if ema <= 0.0:
                continue
            # Count coalesced occurrences recorded in domain_events over the last hour
            ev_rows = self.store.db.run_query(
                "SELECT payload_redacted_json FROM domain_events WHERE group_id = ? AND created_at >= ?;",
                (grp["group_id"], hour_ago),
            ) or []
            recent_count = 0
            for (p_raw,) in ev_rows:
                try:
                    p = json.loads(p_raw or "{}")
                    recent_count += int(p.get("coalesced_count", 1))
                except Exception:
                    recent_count += 1
            if recent_count >= (ema * float(spike_multiplier)):
                if not read_only:
                    tier = self.store.get_service_tier(grp["service_id"])
                    boosted = compute_priority_score(grp["severity"], tier, grp["occurrence_count"], is_spike=True)
                    self.store.db.run_query(
                        "UPDATE error_groups SET cooldown_until = NULL, priority_score = ?, updated_at = ? WHERE group_id = ?;",
                        (boosted, fmt_dt(now_utc), grp["group_id"]),
                        commit=True,
                    )
                findings.append({
                    "check": "silent_volume_spike",
                    "severity": "high",
                    "group_id": grp["group_id"],
                    "service_id": grp["service_id"],
                    "recent_hour_count": recent_count,
                    "ema_rate_per_hour": ema,
                    "multiplier": round(recent_count / max(0.01, ema), 2),
                })
        return findings

    # ------------------------------------------------------------------
    # Check 5: Flapping Detector
    # ------------------------------------------------------------------
    def check_flapping_groups(self, now_utc: datetime, flap_threshold: int = 3, *, read_only: bool = False) -> List[Dict[str, Any]]:
        findings: List[Dict[str, Any]] = []
        day_ago = now_utc - timedelta(hours=24)
        rows = self.store.list_priority_backlog(
            statuses=["NEW", "REGRESSION", "DEPLOYED_MONITORING", "RESOLVED", "IN_PROGRESS"],
            limit=200,
        )
        for grp in rows:
            last_chg = parse_dt(grp["last_status_change_at"])
            if grp["flap_count"] >= int(flap_threshold) and (last_chg is None or last_chg >= day_ago):
                if not read_only:
                    self.store.update_group_status(grp["group_id"], "FLAPPING", now_utc=now_utc)
                    if not self._has_open_proposal("error_group", grp["group_id"], "stabilize_flapping_signal"):
                        self.store.create_proposal(
                            target_type="error_group",
                            target_id=grp["group_id"],
                            recommended_action="stabilize_flapping_signal",
                            recommended_value="FLAPPING",
                            confidence=0.90,
                            rationale=(
                                f"Group {grp['group_id']} oscillated {grp['flap_count']} times within 24h. "
                                "Frozen in FLAPPING to stop repetitive auto-fixes; recommend root stabilization."
                            ),
                            evidence=[f"flap_count={grp['flap_count']}", f"service={grp['service_id']}"],
                        )
                findings.append({
                    "check": "flapping_detected",
                    "severity": "medium",
                    "group_id": grp["group_id"],
                    "service_id": grp["service_id"],
                    "flap_count": grp["flap_count"],
                })
        return findings

    # ------------------------------------------------------------------
    # Check 6: Connector Dead-Man's Switch
    # ------------------------------------------------------------------
    def check_connector_health(
        self,
        now_utc: datetime,
        *,
        startup_grace_active: bool = False,
        read_only: bool = False,
    ) -> List[Dict[str, Any]]:
        if startup_grace_active:
            return []
        findings: List[Dict[str, Any]] = []
        for wm in self.store.list_watermarks():
            src_id = wm["source_id"]
            if wm["consecutive_errors"] >= 3:
                is_auth = bool(_RE_AUTH_ERROR.search(wm["last_error"]))
                issue_code = "AUTH_EXPIRED" if is_auth else "CONNECTOR_DEGRADED"
                if not read_only:
                    self.store.db.run_query(
                        "UPDATE event_watermarks SET status = ?, updated_at = ? WHERE source_id = ?;",
                        (issue_code.lower(), fmt_dt(now_utc), src_id),
                        commit=True,
                    )
                findings.append({
                    "check": "connector_dead_man_switch",
                    "issue": issue_code,
                    "severity": "high",
                    "source_id": src_id,
                    "consecutive_errors": wm["consecutive_errors"],
                    "last_error": wm["last_error"][:200],
                })
                continue

            avg_sec = float(wm["avg_interval_sec"] or 0.0)
            last_evt_dt = parse_dt(wm["last_event_at"])
            if avg_sec > 0 and last_evt_dt is not None:
                silence_sec = (now_utc - last_evt_dt).total_seconds()
                threshold_sec = max(3600.0, avg_sec * 2.5)
                if silence_sec > threshold_sec:
                    if not read_only:
                        self.store.db.run_query(
                            "UPDATE event_watermarks SET status = 'silent_anomaly', updated_at = ? WHERE source_id = ?;",
                            (fmt_dt(now_utc), src_id),
                            commit=True,
                        )
                    findings.append({
                        "check": "connector_dead_man_switch",
                        "issue": "CONNECTOR_SILENT_ANOMALY",
                        "severity": "medium",
                        "source_id": src_id,
                        "silence_seconds": round(silence_sec, 1),
                        "expected_avg_interval_sec": avg_sec,
                    })
        return findings

    # ------------------------------------------------------------------
    # Check 7: Release-Visibility Auto-Audit (User Decision #1)
    # ------------------------------------------------------------------
    def audit_release_visibility(self, create_proposals: bool = True) -> List[Dict[str, Any]]:
        """
        Scans project components/services to verify whether they publish version/commit_sha
        in structured logs or passive /health|/version endpoints.
        If missing, flags `timestamp_fallback` and proposes a PDLC Intent-Lite task.
        """
        cfg = load_config(self.project_root)
        comps_resolved = resolve_component_paths(self.project_root)
        targets: List[Tuple[str, str, str]] = []
        if comps_resolved:
            for c in comps_resolved:
                targets.append((c["name"], c["abs_path"], c.get("language", "unknown")))
        else:
            proj_name = str((cfg.get("project") or {}).get("name") or os.path.basename(self.project_root))
            proj_lang = str((cfg.get("project") or {}).get("primary_language") or "unknown")
            targets.append((proj_name, self.project_root, proj_lang))

        results: List[Dict[str, Any]] = []
        for comp_name, comp_dir, lang in targets:
            if not os.path.isdir(comp_dir):
                continue
            has_log_ver = False
            has_endpoint_ver = False
            files_scanned = 0

            for dirpath, dirnames, filenames in os.walk(comp_dir):
                dirnames[:] = [d for d in sorted(dirnames) if d not in _SCAN_SKIP_DIRS]
                rel_depth = os.path.relpath(dirpath, comp_dir).count(os.sep) if dirpath != comp_dir else 0
                if rel_depth > 4:
                    dirnames[:] = []
                    continue
                for fn in sorted(filenames):
                    ext = os.path.splitext(fn)[1].lower()
                    if ext not in _CODE_EXTS:
                        continue
                    abs_f = os.path.join(dirpath, fn)
                    files_scanned += 1
                    if files_scanned > 200:
                        break
                    try:
                        with open(abs_f, "r", encoding="utf-8", errors="ignore") as f:
                            txt = f.read(16384)
                    except OSError:
                        continue
                    if not has_log_ver and _RE_VERSION_IN_LOGS.search(txt):
                        has_log_ver = True
                    if not has_endpoint_ver and _RE_VERSION_ENDPOINT.search(txt):
                        has_endpoint_ver = True
                    if has_log_ver and has_endpoint_ver:
                        break
                if has_log_ver and has_endpoint_ver or files_scanned > 200:
                    break

            tracking_mode = "exact_sha" if (has_log_ver or has_endpoint_ver) else "timestamp_fallback"
            proposal_id = ""
            if tracking_mode == "timestamp_fallback" and create_proposals:
                if not self._has_open_proposal("observability_gap", comp_name, "create_pdlc_task"):
                    prop = self.store.create_proposal(
                        target_type="observability_gap",
                        target_id=comp_name,
                        recommended_action="create_pdlc_task",
                        recommended_value=f"Intent-Lite: Publish commit_sha/version in '{comp_name}' ({lang}) logs and /healthz endpoint",
                        confidence=0.92,
                        rationale=(
                            f"Component '{comp_name}' does not appear to publish build version/commit_sha in logs or a /version|/health endpoint. "
                            "Event Doctor falls back to timestamp_fallback mode with lower post-deploy precision. "
                            "Recommend adding lightweight build-version metadata via PDLC."
                        ),
                        evidence=[
                            f"Scanned {files_scanned} source file(s) in {comp_dir}",
                            f"has_log_version={has_log_ver}, has_health_version_endpoint={has_endpoint_ver}",
                        ],
                    )
                    proposal_id = prop["proposal_id"]

            results.append({
                "component": comp_name,
                "language": lang,
                "release_tracking_mode": tracking_mode,
                "has_log_version": has_log_ver,
                "has_version_endpoint": has_endpoint_ver,
                "files_scanned": files_scanned,
                "proposal_id": proposal_id,
            })
        return results

    # ------------------------------------------------------------------
    # Full Doctor Run
    # ------------------------------------------------------------------
    def run_all(
        self,
        *,
        now_utc: Optional[datetime] = None,
        events_cfg: Optional[Dict[str, Any]] = None,
        startup_grace_active: bool = False,
        include_release_visibility: bool = True,
        read_only: bool = False,
    ) -> Dict[str, Any]:
        now = now_utc or utc_now()
        cfg = events_cfg if events_cfg is not None else get_events_config(self.project_root)
        doc_cfg = ((cfg.get("dedup") or {}).get("doctor") or {}) if isinstance(cfg, dict) else {}

        zombies = self.check_post_deploy_zombies(now, grace_minutes=int(doc_cfg.get("post_deploy_grace_minutes", 10)), read_only=read_only)
        stale = self.check_stale_pending_deploys(now, stale_hours=int(doc_cfg.get("stale_pending_deploy_hours", 24)), read_only=read_only)
        entropy = self.check_bucket_entropy(now, split_threshold=int(doc_cfg.get("entropy_split_threshold", 3)), read_only=read_only)
        spikes = self.check_silent_volume_spikes(now, spike_multiplier=float(doc_cfg.get("volume_spike_multiplier", 10.0)), read_only=read_only)
        flaps = self.check_flapping_groups(now, flap_threshold=int(doc_cfg.get("flap_threshold_24h", 3)), read_only=read_only)
        connectors = self.check_connector_health(now, startup_grace_active=startup_grace_active, read_only=read_only)
        release_vis = self.audit_release_visibility(create_proposals=not read_only) if include_release_visibility else []

        all_findings = zombies + stale + entropy + spikes + flaps + connectors
        missing_ver = [r for r in release_vis if r["release_tracking_mode"] != "exact_sha"]
        status = "HEALTHY"
        if any(f.get("severity") == "critical" for f in all_findings):
            status = "CRITICAL"
        elif all_findings or missing_ver:
            status = "ATTENTION_NEEDED"

        return {
            "status": status,
            "read_only": bool(read_only),
            "checked_at": fmt_dt(now),
            "findings_count": len(all_findings),
            "findings": all_findings,
            "checks": {
                "post_deploy_zombies": zombies,
                "stale_pending_deploys": stale,
                "bucket_entropy_overdedup": entropy,
                "silent_volume_spikes": spikes,
                "flapping_groups": flaps,
                "connector_health": connectors,
            },
            "release_visibility": release_vis,
            "pending_proposals_count": len(self.store.list_proposals(status="PENDING", limit=200)),
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Episodic Event & Deduplication Doctor")
    parser.add_argument("--dir", dest="project_root", default=None, help="Target project root")
    parser.add_argument("--skip-release-audit", action="store_true", help="Skip source code release-visibility scan")
    parser.add_argument("--dry-run", "--read-only", dest="read_only", action="store_true", help="Inspect health without mutating state.db or creating proposals")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    doctor = EventDoctor(project_root=args.project_root)
    report = doctor.run_all(include_release_visibility=not args.skip_release_audit, read_only=args.read_only)

    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(f"[Event Doctor] Status: {report['status']} | Findings: {report['findings_count']} | Pending Proposals: {report['pending_proposals_count']}")
        for f in report["findings"]:
            print(f"  - [{f.get('severity', 'info').upper()}] {f.get('check')}: {json.dumps(f, ensure_ascii=False)}")
        for rv in report["release_visibility"]:
            print(f"  - [Release Visibility] {rv['component']}: {rv['release_tracking_mode']} (proposal={rv['proposal_id'] or 'none'})")


if __name__ == "__main__":
    main()

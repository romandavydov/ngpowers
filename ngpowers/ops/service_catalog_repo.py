#!/usr/bin/env python3
"""
service_catalog_repo.py - Service Catalog persistence, passport YAML sync,
document-reference validation, and metadata helpers for AI-PSLC.
"""

from __future__ import annotations

import json
import os
from collections import deque
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

import yaml

from ngpowers.core.config import (
    ensure_within_root,
    get_project_root,
    validate_safe_identifier,
)
from ngpowers.core.policy_engine import append_audit_event
from ngpowers.core.state_db import StateDB, resolve_db_path

LIFECYCLE_STAGES = ("incubating", "ready", "active", "degraded", "deprecated", "decommissioned")
SERVICE_TIERS = ("tier0_critical", "tier1_high", "tier2_standard", "tier3_internal")

ALLOWED_STAGE_TRANSITIONS: Dict[str, Set[str]] = {
    "incubating": {"ready", "active", "decommissioned"},
    "ready": {"active", "incubating", "deprecated"},
    "active": {"degraded", "deprecated"},
    "degraded": {"active", "deprecated"},
    "deprecated": {"active", "decommissioned"},
    "decommissioned": set(),
}

SEVERITY_BUDGET_MINUTES: Dict[str, float] = {
    "sev1": 60.0,
    "critical": 60.0,
    "sev2": 25.0,
    "high": 25.0,
    "sev3": 10.0,
    "medium": 10.0,
    "sev4": 2.0,
    "low": 2.0,
}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _load_service_row(db: StateDB, service_id: str) -> Optional[Dict[str, Any]]:
    row = db.run_query(
        """
        SELECT service_id, owner, criticality, slo_json, protected_processes_json,
               runbook_refs_json, rollback_plan_ref, lifecycle_stage, tier,
               upstream_deps_json, downstream_consumers_json, error_budget_policy_json,
               observability_json, dr_json, orr_status, orr_score, orr_checked_at,
               sunset_plan_ref, updated_at
        FROM service_catalog WHERE service_id = ?;
        """,
        (service_id,),
        fetch_all=False,
    )
    if not row:
        return None
    return {
        "service_id": row[0],
        "owner": row[1] or "",
        "criticality": row[2] or "medium",
        "slo": json.loads(row[3] or "{}"),
        "protected_processes": json.loads(row[4] or "[]"),
        "runbook_refs": json.loads(row[5] or "[]"),
        "rollback_plan_ref": row[6] or "",
        "lifecycle_stage": row[7] or "incubating",
        "tier": row[8] or "tier2_standard",
        "upstream_deps": json.loads(row[9] or "[]"),
        "downstream_consumers": json.loads(row[10] or "[]"),
        "error_budget_policy": json.loads(row[11] or "{}"),
        "observability": json.loads(row[12] or "{}"),
        "dr": json.loads(row[13] or "{}"),
        "orr_status": row[14] or "pending",
        "orr_score": int(row[15] or 0),
        "orr_checked_at": row[16] or "",
        "sunset_plan_ref": row[17] or "",
        "updated_at": row[18] or "",
    }


def validate_doc_ref(
    ref: str,
    project_root: str,
    label: str,
    require_file_exists: bool = True,
) -> Tuple[bool, Optional[str]]:
    """Validate a rollback/sunset document reference stays inside project_root and exists when required."""
    ref_clean = str(ref or "").strip()
    if not ref_clean:
        return False, f"Missing {label}."
    if ref_clean.lower().startswith(("http://", "https://")):
        return True, None
    low = ref_clean.lower()
    is_fs_path = (
        os.path.isabs(ref_clean)
        or ".." in ref_clean.replace("\\", "/").split("/")
        or low.endswith((".md", ".yml", ".yaml", ".txt", ".rst"))
    )
    if is_fs_path:
        try:
            resolved = ensure_within_root(project_root, ref_clean, label)
        except ValueError:
            return False, f"Invalid {label} (path outside project root): '{ref_clean}'."
        if require_file_exists and low.endswith((".md", ".yml", ".yaml")) and not os.path.isfile(resolved):
            return False, f"{label} file does not exist on disk: '{ref_clean}'."
    return True, None


_validate_doc_ref = validate_doc_ref


def load_passport_min_bus_factor(project_root: str, service_id: str) -> Optional[int]:
    """Read optional min_bus_factor from a service passport matched by service_id (fast path by filename)."""
    svc_dir = os.path.join(project_root, ".ngpowers", "services")
    if not os.path.isdir(svc_dir):
        return None

    def _parse_file(fpath: str, default_sid: str = "") -> Tuple[bool, Optional[int]]:
        try:
            with open(fpath, "r", encoding="utf-8") as pf:
                pdata = yaml.safe_load(pf) or {}
            if not isinstance(pdata, dict):
                return False, None
            sid = str(pdata.get("service_id") or default_sid).strip()
            if sid != service_id:
                return False, None
            raw_bf = pdata.get("min_bus_factor")
            if raw_bf is None:
                return True, None
            return True, int(raw_bf)
        except Exception:
            return False, None

    checked: Set[str] = set()
    for ext in (".yml", ".yaml"):
        cand_p = os.path.join(svc_dir, f"{service_id}{ext}")
        if os.path.isfile(cand_p):
            checked.add(os.path.abspath(cand_p))
            matched, val = _parse_file(cand_p, default_sid=service_id)
            if matched:
                return val

    for fname in sorted(os.listdir(svc_dir)):
        if not fname.endswith((".yml", ".yaml")):
            continue
        fpath = os.path.join(svc_dir, fname)
        if os.path.abspath(fpath) in checked or not os.path.isfile(fpath):
            continue
        matched, val = _parse_file(fpath)
        if matched:
            return val
    return None


_load_passport_min_bus_factor = load_passport_min_bus_factor


def upsert_service(
    service_id: str,
    owner: Optional[str] = None,
    tier: str = "tier2_standard",
    criticality: str = "medium",
    lifecycle_stage: str = "incubating",
    slo: Optional[Dict[str, Any]] = None,
    error_budget_policy: Optional[Dict[str, Any]] = None,
    upstream_deps: Optional[List[str]] = None,
    downstream_consumers: Optional[List[str]] = None,
    protected_processes: Optional[List[str]] = None,
    runbook_refs: Optional[List[str]] = None,
    rollback_plan_ref: Optional[str] = None,
    observability: Optional[Dict[str, Any]] = None,
    dr: Optional[Dict[str, Any]] = None,
    sunset_plan_ref: Optional[str] = None,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Register or update a service passport in state.db service_catalog.
    Passing None for owner, rollback_plan_ref, or sunset_plan_ref preserves the
    existing value; passing explicit "" clears it.
    """
    service_id = validate_safe_identifier(service_id, "service_id")
    if lifecycle_stage not in LIFECYCLE_STAGES:
        raise ValueError(f"Invalid lifecycle_stage '{lifecycle_stage}'. Must be one of {LIFECYCLE_STAGES}")
    if tier not in SERVICE_TIERS:
        raise ValueError(f"Invalid tier '{tier}'. Must be one of {SERVICE_TIERS}")

    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))

    slo_obj = slo if slo is not None else {"availability_pct": 99.9, "latency_p99_ms": 250, "error_rate_pct": 0.1}
    eb_obj = error_budget_policy if error_budget_policy is not None else {
        "window_days": 30,
        "slo_availability_pct": float(slo_obj.get("availability_pct", 99.9)),
        "burn_freeze_threshold_pct": 100.0,
    }

    existing = _load_service_row(db, service_id)
    eff_owner = (existing["owner"] if existing else "") if owner is None else str(owner)
    eff_rollback = (existing["rollback_plan_ref"] if existing else "") if rollback_plan_ref is None else str(rollback_plan_ref)
    eff_sunset = (existing["sunset_plan_ref"] if existing else "") if sunset_plan_ref is None else str(sunset_plan_ref)
    incoming_snapshot = {
        "owner": eff_owner,
        "criticality": criticality,
        "slo": slo_obj,
        "protected_processes": protected_processes or [],
        "runbook_refs": runbook_refs or [],
        "rollback_plan_ref": eff_rollback,
        "lifecycle_stage": lifecycle_stage,
        "tier": tier,
        "upstream_deps": upstream_deps or [],
        "downstream_consumers": downstream_consumers or [],
        "error_budget_policy": eb_obj,
        "observability": observability or {},
        "dr": dr or {},
        "sunset_plan_ref": eff_sunset,
    }
    if existing is not None and all(existing.get(k) == v for k, v in incoming_snapshot.items()):
        return existing

    db.run_query(
        """
        INSERT INTO service_catalog (
            service_id, owner, criticality, slo_json, protected_processes_json,
            runbook_refs_json, rollback_plan_ref, lifecycle_stage, tier,
            upstream_deps_json, downstream_consumers_json, error_budget_policy_json,
            observability_json, dr_json, sunset_plan_ref, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(service_id) DO UPDATE SET
            owner = excluded.owner,
            criticality = excluded.criticality,
            slo_json = excluded.slo_json,
            protected_processes_json = excluded.protected_processes_json,
            runbook_refs_json = excluded.runbook_refs_json,
            rollback_plan_ref = excluded.rollback_plan_ref,
            lifecycle_stage = excluded.lifecycle_stage,
            tier = excluded.tier,
            upstream_deps_json = excluded.upstream_deps_json,
            downstream_consumers_json = excluded.downstream_consumers_json,
            error_budget_policy_json = excluded.error_budget_policy_json,
            observability_json = excluded.observability_json,
            dr_json = excluded.dr_json,
            sunset_plan_ref = excluded.sunset_plan_ref,
            updated_at = CURRENT_TIMESTAMP;
        """,
        (
            service_id,
            eff_owner,
            criticality,
            json.dumps(slo_obj),
            json.dumps(protected_processes or []),
            json.dumps(runbook_refs or []),
            eff_rollback,
            lifecycle_stage,
            tier,
            json.dumps(upstream_deps or []),
            json.dumps(downstream_consumers or []),
            json.dumps(eb_obj),
            json.dumps(observability or {}),
            json.dumps(dr or {}),
            eff_sunset,
        ),
        commit=True,
    )
    append_audit_event("service_upserted", {"service_id": service_id, "tier": tier, "lifecycle_stage": lifecycle_stage}, project_root=root)
    return _load_service_row(db, service_id) or {"service_id": service_id}


def sync_service_passport(
    passport_file: str,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Load a Git-versioned YAML Service Passport into service_catalog."""
    root = os.path.abspath(project_root or get_project_root())
    full = passport_file if os.path.isabs(passport_file) else os.path.join(root, passport_file)
    if not os.path.isfile(full):
        return {"status": "error", "message": f"Passport file not found: {passport_file}"}

    with open(full, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}

    svc_id = str(data.get("service_id", "")).strip()
    if not svc_id:
        return {"status": "error", "message": "Passport YAML missing required 'service_id'."}

    deps = data.get("dependencies") or {}
    rec = upsert_service(
        service_id=svc_id,
        owner=str(data.get("owner") or "") if "owner" in data else None,
        tier=str(data.get("tier", "tier2_standard")),
        criticality=str(data.get("criticality", "medium")),
        lifecycle_stage=str(data.get("lifecycle_stage", "incubating")),
        slo=data.get("slo") or {},
        error_budget_policy=data.get("error_budget_policy") or {},
        upstream_deps=list(deps.get("upstream") or []),
        downstream_consumers=list(deps.get("downstream_consumers") or []),
        protected_processes=list(data.get("protected_processes") or []),
        runbook_refs=list(data.get("runbook_refs") or []),
        rollback_plan_ref=str(data.get("rollback_plan_ref") or "") if "rollback_plan_ref" in data else None,
        observability=data.get("observability") or {},
        dr=data.get("disaster_recovery") or {},
        sunset_plan_ref=str(data.get("sunset_plan_ref") or "") if "sunset_plan_ref" in data else None,
        project_root=root,
        db_path=db_path,
    )
    return {"status": "synced", "passport_file": full, "service": rec}


def sync_all_service_passports(
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Sync all Git-as-Code YAML passports under .ngpowers/services/*.yml into service_catalog."""
    root = os.path.abspath(project_root or get_project_root())
    svc_dir = os.path.join(root, ".ngpowers", "services")
    synced: List[str] = []
    errors: List[Dict[str, str]] = []
    if os.path.isdir(svc_dir):
        for fn in sorted(os.listdir(svc_dir)):
            if not fn.endswith((".yml", ".yaml")):
                continue
            fpath = os.path.join(svc_dir, fn)
            res = sync_service_passport(fpath, project_root=root, db_path=db_path)
            if res.get("status") == "synced":
                synced.append(res["service"]["service_id"])
            else:
                errors.append({"file": fn, "message": res.get("message", "sync error")})
    return {"status": "synced" if not errors else "partial", "synced_count": len(synced), "services": synced, "errors": errors}


def list_services(
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Return all registered services ordered by service_id."""
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))
    rows = db.run_query(
        "SELECT service_id, owner, tier, lifecycle_stage, orr_status, orr_score FROM service_catalog ORDER BY service_id;",
        fetch_all=True,
    ) or []
    return {
        "services": [
            {
                "service_id": r[0],
                "owner": r[1],
                "tier": r[2],
                "lifecycle_stage": r[3],
                "orr_status": r[4],
                "orr_score": r[5],
            }
            for r in rows
        ]
    }


def build_dependency_graph(
    service_id: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Build service dependency topology and compute transitive blast radius for downstream consumers."""
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))
    rows = db.run_query(
        "SELECT service_id, tier, lifecycle_stage, upstream_deps_json, downstream_consumers_json FROM service_catalog;",
        fetch_all=True,
    ) or []

    nodes: Dict[str, Dict[str, Any]] = {}
    downstream_adj: Dict[str, Set[str]] = {}
    upstream_adj: Dict[str, Set[str]] = {}
    for sid, tier, stage, up_raw, down_raw in rows:
        ups = list(json.loads(up_raw or "[]"))
        downs = list(json.loads(down_raw or "[]"))
        nodes[sid] = {"service_id": sid, "tier": tier, "lifecycle_stage": stage, "upstream": ups, "downstream": downs}
        upstream_adj.setdefault(sid, set()).update(ups)
        downstream_adj.setdefault(sid, set()).update(downs)
        # Bidirectional inference: if B depends on A (upstream), then B is downstream of A
        for u in ups:
            downstream_adj.setdefault(u, set()).add(sid)
        for d in downs:
            upstream_adj.setdefault(d, set()).add(sid)

    def _bfs(start: str, adj: Dict[str, Set[str]]) -> List[str]:
        visited: Set[str] = set()
        q = deque(sorted(adj.get(start, set())))
        while q:
            cur = q.popleft()
            if cur == start or cur in visited:
                continue
            visited.add(cur)
            for nxt in sorted(adj.get(cur, set())):
                if nxt not in visited and nxt != start:
                    q.append(nxt)
        return sorted(visited)

    if service_id:
        direct_down = sorted(downstream_adj.get(service_id, set()))
        trans_down = _bfs(service_id, downstream_adj)
        trans_up = _bfs(service_id, upstream_adj)
        return {
            "service_id": service_id,
            "direct_upstream": sorted(upstream_adj.get(service_id, set())),
            "transitive_upstream": trans_up,
            "direct_downstream": direct_down,
            "transitive_downstream_blast_radius": trans_down,
            "blast_radius_count": len(trans_down),
        }

    return {
        "service_count": len(nodes),
        "services": [
            {
                "service_id": sid,
                "tier": meta["tier"],
                "lifecycle_stage": meta["lifecycle_stage"],
                "upstream": sorted(upstream_adj.get(sid, set())),
                "downstream": sorted(downstream_adj.get(sid, set())),
                "blast_radius_count": len(_bfs(sid, downstream_adj)),
            }
            for sid, meta in sorted(nodes.items())
        ],
    }


def transition_stage(
    service_id: str,
    target_stage: str,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Validate and persist a lifecycle FSM stage transition."""
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))
    svc = _load_service_row(db, service_id)
    if not svc:
        return {"status": "error", "message": f"Service '{service_id}' not found."}
    curr = svc["lifecycle_stage"]
    if target_stage not in LIFECYCLE_STAGES:
        return {"status": "error", "message": f"Invalid target_stage: {target_stage}"}
    if target_stage == curr:
        return {"status": "unchanged", "service_id": service_id, "lifecycle_stage": curr}
    if target_stage not in ALLOWED_STAGE_TRANSITIONS.get(curr, set()):
        return {"status": "error", "message": f"Transition {curr} -> {target_stage} is not allowed."}
    if target_stage == "active" and svc["orr_status"] != "passed":
        return {"status": "error", "message": f"Cannot activate '{service_id}' before ORR passes (orr_status={svc['orr_status']})."}
    db.run_query(
        "UPDATE service_catalog SET lifecycle_stage = ?, updated_at = CURRENT_TIMESTAMP WHERE service_id = ?;",
        (target_stage, service_id),
        commit=True,
    )
    append_audit_event("service_stage_transition", {"service_id": service_id, "from": curr, "to": target_stage}, project_root=root)
    return {"status": "transitioned", "service_id": service_id, "from": curr, "to": target_stage}

#!/usr/bin/env python3
"""
service_lifecycle.py - Day 0 & Day N Service Lifecycle Manager for AI-PSLC v2.0.
Manages Git-as-Code Service Passports, Operational Readiness Review (ORR) gates,
transitive dependency / blast-radius graphs, SLO Error Budget burn calculation,
and safe Day N deprecation & decommissioning (sunset) gates.
"""

import argparse
import json
import os
import sys
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set
import yaml

_script_dir = os.path.dirname(os.path.realpath(__file__))
if _script_dir not in sys.path:
    sys.path.insert(0, _script_dir)

from knowledge_mesh import archive_service_nodes
from load_config import (
    bootstrap_framework_paths,
    get_project_root,
    get_pslc_config,
    load_config,
    load_profile,
    validate_safe_identifier,
)
from metrics_exporter import compute_metrics
from policy_engine import append_audit_event
from runbook_engine import _find_runbook_file
from state_db import StateDB, resolve_db_path

bootstrap_framework_paths()

LIFECYCLE_STAGES = ("incubating", "ready", "active", "degraded", "deprecated", "decommissioned")
SERVICE_TIERS = ("tier0_critical", "tier1_high", "tier2_standard", "tier3_internal")

ALLOWED_STAGE_TRANSITIONS = {
    "incubating": {"ready", "active", "decommissioned"},
    "ready": {"active", "incubating", "deprecated"},
    "active": {"degraded", "deprecated"},
    "degraded": {"active", "deprecated"},
    "deprecated": {"active", "decommissioned"},
    "decommissioned": set(),
}

SEVERITY_BUDGET_MINUTES = {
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


def _parse_dt(ts_str: Optional[str]) -> Optional[datetime]:
    if not ts_str:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(ts_str[:19], fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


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


def upsert_service(
    service_id: str,
    owner: str = "",
    tier: str = "tier2_standard",
    criticality: str = "medium",
    lifecycle_stage: str = "incubating",
    slo: Optional[Dict[str, Any]] = None,
    error_budget_policy: Optional[Dict[str, Any]] = None,
    upstream_deps: Optional[List[str]] = None,
    downstream_consumers: Optional[List[str]] = None,
    protected_processes: Optional[List[str]] = None,
    runbook_refs: Optional[List[str]] = None,
    rollback_plan_ref: str = "",
    observability: Optional[Dict[str, Any]] = None,
    dr: Optional[Dict[str, Any]] = None,
    sunset_plan_ref: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Registers or updates a service passport in state.db service_catalog."""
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
    eff_owner = owner if owner != "" else (existing["owner"] if existing else "")
    eff_rollback = rollback_plan_ref if rollback_plan_ref != "" else (existing["rollback_plan_ref"] if existing else "")
    eff_sunset = sunset_plan_ref if sunset_plan_ref != "" else (existing["sunset_plan_ref"] if existing else "")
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
            owner = CASE WHEN excluded.owner != '' THEN excluded.owner ELSE service_catalog.owner END,
            criticality = excluded.criticality,
            slo_json = excluded.slo_json,
            protected_processes_json = excluded.protected_processes_json,
            runbook_refs_json = excluded.runbook_refs_json,
            rollback_plan_ref = CASE WHEN excluded.rollback_plan_ref != '' THEN excluded.rollback_plan_ref ELSE service_catalog.rollback_plan_ref END,
            lifecycle_stage = excluded.lifecycle_stage,
            tier = excluded.tier,
            upstream_deps_json = excluded.upstream_deps_json,
            downstream_consumers_json = excluded.downstream_consumers_json,
            error_budget_policy_json = excluded.error_budget_policy_json,
            observability_json = excluded.observability_json,
            dr_json = excluded.dr_json,
            sunset_plan_ref = CASE WHEN excluded.sunset_plan_ref != '' THEN excluded.sunset_plan_ref ELSE service_catalog.sunset_plan_ref END,
            updated_at = CURRENT_TIMESTAMP;
        """,
        (
            service_id,
            owner,
            criticality,
            json.dumps(slo_obj),
            json.dumps(protected_processes or []),
            json.dumps(runbook_refs or []),
            rollback_plan_ref,
            lifecycle_stage,
            tier,
            json.dumps(upstream_deps or []),
            json.dumps(downstream_consumers or []),
            json.dumps(eb_obj),
            json.dumps(observability or {}),
            json.dumps(dr or {}),
            sunset_plan_ref,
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
    """Loads a Git-versioned YAML Service Passport into service_catalog."""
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
        owner=str(data.get("owner", "")),
        tier=str(data.get("tier", "tier2_standard")),
        criticality=str(data.get("criticality", "medium")),
        lifecycle_stage=str(data.get("lifecycle_stage", "incubating")),
        slo=data.get("slo") or {},
        error_budget_policy=data.get("error_budget_policy") or {},
        upstream_deps=list(deps.get("upstream") or []),
        downstream_consumers=list(deps.get("downstream_consumers") or []),
        protected_processes=list(data.get("protected_processes") or []),
        runbook_refs=list(data.get("runbook_refs") or []),
        rollback_plan_ref=str(data.get("rollback_plan_ref", "")),
        observability=data.get("observability") or {},
        dr=data.get("disaster_recovery") or {},
        sunset_plan_ref=str(data.get("sunset_plan_ref", "")),
        project_root=root,
        db_path=db_path,
    )
    return {"status": "synced", "passport_file": full, "service": rec}


def sync_all_service_passports(
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Syncs all Git-as-Code YAML passports under .ngpowers/services/*.yml into service_catalog."""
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


def _resolve_min_bus_factor(project_root: str, is_high_tier: bool, passport_min_bf: Optional[int] = None) -> tuple:
    """Resolves effective minimum bus_factor considering org_mode, config.yml -> pslc.orr, and optional passport override."""
    prof = load_profile(project_root)
    cfg = load_config(project_root)
    gov_org = str((cfg.get("governance") or {}).get("org_mode", "")).strip().lower() if isinstance(cfg.get("governance"), dict) else ""
    prof_path = os.path.join(project_root, ".ngpowers", "profile.yml")
    if os.path.isfile(prof_path) and prof.get("org_mode"):
        org_mode = str(prof.get("org_mode")).strip().lower()
    elif gov_org:
        org_mode = gov_org
    else:
        org_mode = str(prof.get("org_mode", "small_team")).strip().lower()
    pslc_cfg = get_pslc_config(project_root)
    orr_cfg = pslc_cfg.get("orr") if isinstance(pslc_cfg.get("orr"), dict) else {}

    if passport_min_bf is not None:
        return max(1, int(passport_min_bf)), org_mode
    cfg_min = orr_cfg.get("min_bus_factor")
    if cfg_min is not None:
        return max(1, int(cfg_min)), org_mode
    if org_mode == "solo":
        return 1, org_mode
    return (2 if is_high_tier else 1), org_mode


def evaluate_orr(
    service_id: str,
    strict: bool = False,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Day 0 Operational Readiness Review (ORR) deterministic gate.
    Evaluates 7 concrete readiness criteria adapted to org_mode and pslc.runtime.mode,
    scores 0-100, persists orr_status/orr_score, and automatically promotes an incubating
    service to 'ready' on pass.
    """
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    db = StateDB(resolved_db)

    svc = _load_service_row(db, service_id)
    if not svc:
        return {"status": "error", "passed": False, "message": f"Service '{service_id}' not found in service_catalog."}

    pslc_cfg = get_pslc_config(root)
    runtime_cfg = pslc_cfg.get("runtime") if isinstance(pslc_cfg.get("runtime"), dict) else {}
    orr_cfg = pslc_cfg.get("orr") if isinstance(pslc_cfg.get("orr"), dict) else {}
    runtime_mode = str(runtime_cfg.get("mode", "")).strip().lower()
    is_artifact_or_local = runtime_mode in ("release_artifact", "local_dev")
    is_cluster_or_server = runtime_mode in ("kubernetes", "docker_compose", "docker_swarm", "systemd")
    require_custom_rbs = bool(orr_cfg.get("require_custom_runbooks_for_high_tier", False))

    is_high_tier = svc["tier"] in ("tier0_critical", "tier1_high")
    checks: List[Dict[str, Any]] = []
    blocking_gaps: List[str] = []
    warnings: List[str] = []

    # Optional per-passport min_bus_factor stored inside dr/observability or YAML passport
    passport_min_bf = None
    for ext in (".yml", ".yaml"):
        cand_p = os.path.join(root, ".ngpowers", "services", f"{service_id}{ext}")
        if os.path.isfile(cand_p):
            try:
                with open(cand_p, "r", encoding="utf-8") as pf:
                    pdata = yaml.safe_load(pf) or {}
                if isinstance(pdata, dict) and pdata.get("min_bus_factor") is not None:
                    passport_min_bf = int(pdata["min_bus_factor"])
            except Exception:
                pass
            break

    # 1. Ownership & Bus-Factor (15 pts)
    owner_ok = bool(svc["owner"].strip())
    min_bf, org_mode = _resolve_min_bus_factor(root, is_high_tier, passport_min_bf=passport_min_bf)
    bf_ok = True
    bf_val = 0
    try:
        met = compute_metrics(project_root=root, db_path=resolved_db)
        bf_map = met.get("competency", {}).get("bus_factor_by_component", {})
        if service_id in bf_map:
            bf_val = int(bf_map[service_id])
            if is_high_tier and bf_val < min_bf and not (org_mode == "solo" and bf_val <= 1):
                bf_ok = False
    except Exception:
        pass
    c1_pass = owner_ok and (bf_ok or not strict)
    c1_entry: Dict[str, Any] = {
        "criterion": "ownership_and_bus_factor",
        "weight": 15,
        "passed": c1_pass,
        "owner": svc["owner"],
        "bus_factor": bf_val,
        "min_bus_factor": min_bf,
        "org_mode": org_mode,
    }
    if org_mode == "solo" and owner_ok:
        c1_entry["note"] = "Single maintainer accepted under org_mode=solo."
    checks.append(c1_entry)
    if not owner_ok:
        blocking_gaps.append("Missing accountable service owner.")
    elif not bf_ok:
        msg = f"High-tier service '{service_id}' has bus_factor={bf_val} (< {min_bf})."
        (blocking_gaps if strict else warnings).append(msg)

    # 2. SLO & Error Budget Policy (15 pts)
    slo = svc["slo"]
    eb = svc["error_budget_policy"]
    c2_pass = bool(slo and ("availability_pct" in slo or "error_rate_pct" in slo or "latency_p99_ms" in slo)) and bool(eb.get("window_days"))
    checks.append({"criterion": "slo_and_error_budget", "weight": 15, "passed": c2_pass})
    if not c2_pass:
        blocking_gaps.append("Missing SLO targets or error_budget_policy.window_days.")

    # 3. Rollback Plan & DR (RPO/RTO) (20 pts)
    rb_ref = svc["rollback_plan_ref"].strip()
    rb_exists_ok = bool(rb_ref)
    if rb_ref and (rb_ref.endswith(".md") or rb_ref.endswith(".yml") or rb_ref.endswith(".yaml")):
        cand_path = rb_ref if os.path.isabs(rb_ref) else os.path.join(root, rb_ref)
        if not os.path.isfile(cand_path):
            rb_exists_ok = False
            blocking_gaps.append(f"Rollback plan file does not exist on disk: '{rb_ref}'.")
    elif not rb_ref:
        blocking_gaps.append("Missing rollback_plan_ref.")

    dr = svc["dr"]
    dr_ok = True
    if is_high_tier and not is_artifact_or_local and not (dr.get("rpo_minutes") is not None and dr.get("rto_minutes") is not None):
        dr_ok = False
        blocking_gaps.append(f"High-tier service '{service_id}' requires disaster_recovery rpo_minutes and rto_minutes.")
    c3_pass = rb_exists_ok and dr_ok
    checks.append({"criterion": "rollback_and_dr", "weight": 20, "passed": c3_pass})

    # 4. Protected Processes & Dependencies (10 pts)
    if is_artifact_or_local:
        c4_pass = len(svc["protected_processes"]) > 0 or len(svc["upstream_deps"]) > 0 or rb_exists_ok
    else:
        c4_pass = len(svc["protected_processes"]) > 0 or len(svc["upstream_deps"]) > 0
    checks.append({"criterion": "dependencies_and_protected_processes", "weight": 10, "passed": c4_pass})
    if not c4_pass:
        (blocking_gaps if (is_high_tier or strict) else warnings).append(
            "No upstream_deps or protected_processes declared in service passport."
        )

    # 5. Executable Approved Runbooks (15 pts)
    rb_refs = svc["runbook_refs"]
    missing_rbs = []
    unapproved_rbs = []
    base_only_rbs = []
    custom_rbs_count = 0
    for ref in rb_refs:
        fpath = _find_runbook_file(ref, root)
        if not fpath:
            missing_rbs.append(ref)
        else:
            try:
                with open(fpath, "r", encoding="utf-8") as f:
                    rb_doc = yaml.safe_load(f) or {}
                if str(rb_doc.get("status", "APPROVED")).upper() != "APPROVED":
                    unapproved_rbs.append(ref)
                rb_tier = str(rb_doc.get("tier", "base")).lower()
                if rb_tier == "base":
                    base_only_rbs.append(ref)
                else:
                    custom_rbs_count += 1
            except Exception:
                missing_rbs.append(ref)

    stub_only_gap = (
        is_high_tier
        and is_cluster_or_server
        and len(rb_refs) > 0
        and custom_rbs_count == 0
        and len(base_only_rbs) == len(rb_refs)
    )
    c5_pass = len(rb_refs) > 0 and not missing_rbs and not unapproved_rbs and not (stub_only_gap and strict and require_custom_rbs)
    checks.append({
        "criterion": "approved_runbooks",
        "weight": 15,
        "passed": c5_pass,
        "missing": missing_rbs,
        "unapproved": unapproved_rbs,
        "custom_runbooks_count": custom_rbs_count,
        "stub_only": stub_only_gap,
    })
    if not rb_refs:
        blocking_gaps.append("No executable runbook_refs linked to service.")
    if missing_rbs:
        blocking_gaps.append(f"Referenced runbook(s) not found: {', '.join(missing_rbs)}.")
    if unapproved_rbs:
        blocking_gaps.append(f"Referenced runbook(s) not APPROVED: {', '.join(unapproved_rbs)}.")
    if stub_only_gap:
        stub_msg = (
            f"High-tier service '{service_id}' only links abstract base-* stub runbooks under runtime '{runtime_mode}'; "
            "create runtime-specific custom runbooks via 'ngpowers pslc onboard'."
        )
        (blocking_gaps if (strict and require_custom_rbs) else warnings).append(stub_msg)

    # 6. Observability Contract (15 pts)
    obs = svc["observability"]
    if is_artifact_or_local:
        c6_pass = bool(obs.get("health_endpoint") or obs.get("verify_cmd") or obs.get("release_verify_cmd"))
    else:
        c6_pass = bool(obs.get("health_endpoint")) and bool(obs.get("alerts_ref") or obs.get("dashboard_ref"))
    checks.append({"criterion": "observability_contract", "weight": 15, "passed": c6_pass})
    if not c6_pass:
        if is_artifact_or_local:
            blocking_gaps.append("Observability contract incomplete (requires verify_cmd, release_verify_cmd, or health_endpoint).")
        else:
            blocking_gaps.append("Observability contract incomplete (requires health_endpoint and alerts_ref/dashboard_ref).")

    # 7. Zero Unmitigated Critical Ops Debt (10 pts)
    open_crit_probs = db.run_query(
        "SELECT COUNT(*) FROM problems WHERE service_id = ? AND status IN ('open', 'investigating');",
        (service_id,),
        fetch_all=False,
    )
    open_crit_inc = db.run_query(
        "SELECT COUNT(*) FROM incidents WHERE service_id = ? AND status NOT IN ('closed', 'resolved') AND LOWER(severity) IN ('sev1', 'critical');",
        (service_id,),
        fetch_all=False,
    )
    crit_debt_cnt = (int(open_crit_probs[0]) if open_crit_probs else 0) + (int(open_crit_inc[0]) if open_crit_inc else 0)
    c7_pass = crit_debt_cnt == 0
    checks.append({"criterion": "zero_critical_ops_debt", "weight": 10, "passed": c7_pass, "open_critical_items": crit_debt_cnt})
    if not c7_pass:
        blocking_gaps.append(f"Service has {crit_debt_cnt} unresolved critical incident(s)/problem(s).")

    score = sum(c["weight"] for c in checks if c["passed"])
    passed = len(blocking_gaps) == 0 and score >= (85 if strict else 70)
    orr_status = "passed" if passed else "failed"
    next_stage = "ready" if (passed and svc["lifecycle_stage"] == "incubating") else svc["lifecycle_stage"]

    db.run_query(
        """
        UPDATE service_catalog
        SET orr_status = ?, orr_score = ?, orr_checked_at = CURRENT_TIMESTAMP,
            lifecycle_stage = ?, updated_at = CURRENT_TIMESTAMP
        WHERE service_id = ?;
        """,
        (orr_status, score, next_stage, service_id),
        commit=True,
    )

    result = {
        "service_id": service_id,
        "tier": svc["tier"],
        "lifecycle_stage": next_stage,
        "orr_status": orr_status,
        "orr_score": score,
        "passed": passed,
        "blocking_gaps": blocking_gaps,
        "warnings": warnings,
        "checks": checks,
    }
    append_audit_event("service_orr_evaluated", {"service_id": service_id, "orr_status": orr_status, "orr_score": score}, project_root=root)
    return result


def build_dependency_graph(
    service_id: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Builds service dependency topology and computes transitive blast radius for downstream consumers."""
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


def compute_slo_error_budget(
    service_id: str,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Calculates SLO Error Budget consumption over the configured window from incidents & failed/degraded deploys."""
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))

    svc = _load_service_row(db, service_id)
    if not svc:
        return {"status": "error", "message": f"Service '{service_id}' not found."}

    eb = svc["error_budget_policy"] or {}
    window_days = max(1, int(eb.get("window_days", 30)))
    slo_avail = float(eb.get("slo_availability_pct", svc["slo"].get("availability_pct", 99.9)))
    freeze_threshold = float(eb.get("burn_freeze_threshold_pct", 100.0))

    total_window_minutes = window_days * 24.0 * 60.0
    allowed_downtime_minutes = max(1.0, round(total_window_minutes * (100.0 - slo_avail) / 100.0, 2))
    cutoff = _utc_now() - timedelta(days=window_days)

    inc_rows = db.run_query(
        "SELECT incident_id, severity, created_at, mitigated_at, resolved_at FROM incidents WHERE service_id = ?;",
        (service_id,),
        fetch_all=True,
    ) or []

    burned_minutes = 0.0
    counted_incidents = 0
    for inc_id, sev, created_at, mitigated_at, resolved_at in inc_rows:
        c_dt = _parse_dt(created_at)
        if c_dt and c_dt < cutoff:
            continue
        counted_incidents += 1
        end_dt = _parse_dt(mitigated_at or resolved_at)
        if c_dt and end_dt and end_dt > c_dt:
            burned_minutes += max(1.0, (end_dt - c_dt).total_seconds() / 60.0)
        else:
            burned_minutes += SEVERITY_BUDGET_MINUTES.get(str(sev or "medium").lower(), 10.0)

    dep_rows = db.run_query(
        "SELECT status, deployed_at FROM deployments WHERE service_id = ?;",
        (service_id,),
        fetch_all=True,
    ) or []
    failed_deploys = 0
    for st, dep_at in dep_rows:
        d_dt = _parse_dt(dep_at)
        if d_dt and d_dt < cutoff:
            continue
        if str(st or "").lower() in ("failed", "rolled_back", "degraded"):
            failed_deploys += 1
            burned_minutes += 5.0

    burned_minutes = round(burned_minutes, 2)
    burn_pct = round((burned_minutes / allowed_downtime_minutes) * 100.0, 1)
    remaining_pct = round(max(0.0, 100.0 - burn_pct), 1)
    budget_exhausted = burn_pct >= freeze_threshold

    return {
        "service_id": service_id,
        "window_days": window_days,
        "slo_availability_pct": slo_avail,
        "allowed_downtime_minutes": allowed_downtime_minutes,
        "burned_minutes": burned_minutes,
        "burn_pct": burn_pct,
        "remaining_budget_pct": remaining_pct,
        "budget_exhausted": budget_exhausted,
        "recommended_action": "RELEASE_FREEZE_RELIABILITY_SPRINT" if budget_exhausted else "NORMAL_DELIVERY",
        "incidents_in_window": counted_incidents,
        "failed_deploys_in_window": failed_deploys,
    }


def transition_stage(
    service_id: str,
    target_stage: str,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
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


def deprecate_service(
    service_id: str,
    sunset_plan_ref: str,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Day N Deprecation: marks service deprecated and lists every downstream consumer needing migration."""
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    db = StateDB(resolved_db)
    svc = _load_service_row(db, service_id)
    if not svc:
        return {"status": "error", "message": f"Service '{service_id}' not found."}
    if not sunset_plan_ref.strip():
        return {"status": "error", "message": "Non-empty sunset_plan_ref is required to deprecate a service."}

    db.run_query(
        "UPDATE service_catalog SET lifecycle_stage = 'deprecated', sunset_plan_ref = ?, updated_at = CURRENT_TIMESTAMP WHERE service_id = ?;",
        (sunset_plan_ref.strip(), service_id),
        commit=True,
    )
    graph = build_dependency_graph(service_id, project_root=root, db_path=resolved_db)
    consumers = graph.get("transitive_downstream_blast_radius", [])
    append_audit_event(
        "service_deprecated",
        {"service_id": service_id, "sunset_plan_ref": sunset_plan_ref.strip(), "consumers_to_migrate": consumers},
        project_root=root,
    )
    return {
        "status": "deprecated",
        "service_id": service_id,
        "sunset_plan_ref": sunset_plan_ref.strip(),
        "consumers_to_migrate": consumers,
    }


def decommission_service(
    service_id: str,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Day N Sunset Gate: blocks decommissioning if active consumers, open incidents/problems, or missing sunset plan remain."""
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    db = StateDB(resolved_db)
    svc = _load_service_row(db, service_id)
    if not svc:
        return {"status": "error", "message": f"Service '{service_id}' not found."}

    blockers: List[str] = []
    if svc["lifecycle_stage"] not in ("deprecated", "incubating"):
        blockers.append(f"Service must be 'deprecated' before decommissioning (current='{svc['lifecycle_stage']}').")
    if svc["lifecycle_stage"] == "deprecated" and not svc["sunset_plan_ref"].strip():
        blockers.append("Missing sunset_plan_ref.")

    graph = build_dependency_graph(service_id, project_root=root, db_path=resolved_db)
    active_consumers = graph.get("transitive_downstream_blast_radius", [])
    if active_consumers:
        blockers.append(f"Active downstream consumers still depend on '{service_id}': {', '.join(active_consumers)}.")

    open_inc = db.run_query(
        "SELECT COUNT(*) FROM incidents WHERE service_id = ? AND status NOT IN ('closed', 'resolved');",
        (service_id,),
        fetch_all=False,
    )
    if open_inc and int(open_inc[0]) > 0:
        blockers.append(f"{open_inc[0]} open incident(s) still active for '{service_id}'.")

    open_prob = db.run_query(
        "SELECT COUNT(*) FROM problems WHERE service_id = ? AND status NOT IN ('resolved', 'closed');",
        (service_id,),
        fetch_all=False,
    )
    if open_prob and int(open_prob[0]) > 0:
        blockers.append(f"{open_prob[0]} open problem(s) still active for '{service_id}'.")

    if blockers:
        return {
            "status": "BLOCKED_DECOMMISSION",
            "service_id": service_id,
            "blockers": blockers,
        }

    db.run_query(
        "UPDATE service_catalog SET lifecycle_stage = 'decommissioned', updated_at = CURRENT_TIMESTAMP WHERE service_id = ?;",
        (service_id,),
        commit=True,
    )
    archived_nodes = archive_service_nodes(service_id, project_root=root, db_path=resolved_db)
    append_audit_event(
        "service_decommissioned",
        {"service_id": service_id, "archived_knowledge_nodes": archived_nodes},
        project_root=root,
    )
    return {
        "status": "decommissioned",
        "service_id": service_id,
        "archived_knowledge_nodes": archived_nodes,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Day 0 & Day N Service Lifecycle Manager")
    parser.add_argument(
        "action",
        choices=["init", "sync", "orr", "graph", "slo-status", "transition", "deprecate", "decommission", "list"],
    )
    parser.add_argument("--service", default="", help="Service ID")
    parser.add_argument("--file", default="", help="Path to YAML service passport (for sync)")
    parser.add_argument("--owner", default="", help="Accountable owner")
    parser.add_argument("--tier", default="tier2_standard", choices=list(SERVICE_TIERS))
    parser.add_argument("--criticality", default="medium")
    parser.add_argument("--stage", default="incubating", choices=list(LIFECYCLE_STAGES))
    parser.add_argument("--rollback", default="", help="Rollback plan ref")
    parser.add_argument("--protected", nargs="*", default=[], help="Protected processes")
    parser.add_argument("--runbooks", nargs="*", default=[], help="Linked runbook IDs")
    parser.add_argument("--upstream", nargs="*", default=[], help="Upstream dependencies")
    parser.add_argument("--downstream", nargs="*", default=[], help="Downstream consumers")
    parser.add_argument("--health-endpoint", default="", help="Healthcheck endpoint")
    parser.add_argument("--alerts-ref", default="", help="Alerting config reference")
    parser.add_argument("--sunset-plan", default="", help="Day N sunset plan reference")
    parser.add_argument("--strict", action="store_true", help="Strict ORR gate")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    if args.action == "list":
        db = StateDB(resolve_db_path(project_root=get_project_root()))
        rows = db.run_query(
            "SELECT service_id, owner, tier, lifecycle_stage, orr_status, orr_score FROM service_catalog ORDER BY service_id;",
            fetch_all=True,
        ) or []
        res: Dict[str, Any] = {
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
    elif args.action == "sync":
        if args.file:
            res = sync_service_passport(args.file)
        else:
            res = sync_all_service_passports()
    elif args.action == "init":
        if not args.service:
            parser.error("init requires --service")
        obs = {}
        if args.health_endpoint:
            obs["health_endpoint"] = args.health_endpoint
        if args.alerts_ref:
            obs["alerts_ref"] = args.alerts_ref
        res = upsert_service(
            service_id=args.service,
            owner=args.owner,
            tier=args.tier,
            criticality=args.criticality,
            lifecycle_stage=args.stage,
            upstream_deps=args.upstream,
            downstream_consumers=args.downstream,
            protected_processes=args.protected,
            runbook_refs=args.runbooks,
            rollback_plan_ref=args.rollback,
            observability=obs,
        )
    elif args.action == "orr":
        if not args.service:
            parser.error("orr requires --service")
        res = evaluate_orr(args.service, strict=args.strict)
    elif args.action == "graph":
        res = build_dependency_graph(args.service)
    elif args.action == "slo-status":
        if not args.service:
            parser.error("slo-status requires --service")
        res = compute_slo_error_budget(args.service)
    elif args.action == "transition":
        if not args.service:
            parser.error("transition requires --service and --stage")
        res = transition_stage(args.service, args.stage)
    elif args.action == "deprecate":
        if not args.service:
            parser.error("deprecate requires --service and --sunset-plan")
        res = deprecate_service(args.service, args.sunset_plan)
    else:
        if not args.service:
            parser.error("decommission requires --service")
        res = decommission_service(args.service)

    print(json.dumps(res, indent=2, ensure_ascii=False))
    if isinstance(res, dict) and (
        res.get("status") in ("error", "BLOCKED_DECOMMISSION") or res.get("passed") is False
    ):
        sys.exit(1)


if __name__ == "__main__":
    main()

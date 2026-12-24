#!/usr/bin/env python3
"""
service_governance.py - Operational Readiness Review (ORR), dependency
blast-radius graph, SLO error budget calculation, and Day N sunset gates.
"""

from __future__ import annotations

import os
from datetime import timedelta
from typing import Any, Dict, List, Optional, Tuple

import yaml

from ngpowers.core.config import (
    get_project_root,
    get_pslc_config,
    load_config,
    load_profile,
    resolve_runtime_mode,
)
from ngpowers.core.policy_engine import append_audit_event
from ngpowers.core.state_db import StateDB, resolve_db_path
from ngpowers.core.utils import parse_iso_dt as _parse_dt
from ngpowers.ops.knowledge_mesh import archive_service_nodes
from ngpowers.ops.metrics_exporter import compute_metrics
from ngpowers.ops.runbook_engine import _find_runbook_file
from ngpowers.ops.service_catalog_repo import (
    ALLOWED_STAGE_TRANSITIONS,
    SEVERITY_BUDGET_MINUTES,
    _load_service_row,
    _utc_now,
    build_dependency_graph,
    load_passport_min_bus_factor,
    validate_doc_ref,
)


def _resolve_min_bus_factor(
    project_root: str,
    is_high_tier: bool,
    passport_min_bf: Optional[int] = None,
) -> Tuple[int, str]:
    """Resolve effective minimum bus_factor considering org_mode, pslc.orr, and passport override."""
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
    Evaluates 7 concrete readiness criteria adapted to org_mode and prod runtime mode,
    scores 0-100, persists orr_status/orr_score, and promotes incubating -> ready on pass.
    """
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    db = StateDB(resolved_db)

    svc = _load_service_row(db, service_id)
    if not svc:
        return {"status": "error", "passed": False, "message": f"Service '{service_id}' not found in service_catalog."}

    pslc_cfg = get_pslc_config(root)
    orr_cfg = pslc_cfg.get("orr") if isinstance(pslc_cfg.get("orr"), dict) else {}
    runtime_mode = resolve_runtime_mode(root, env="prod")
    is_artifact_or_local = runtime_mode in ("release_artifact", "local_dev")
    is_cluster_or_server = runtime_mode in ("kubernetes", "docker_compose", "docker_swarm", "systemd")
    require_custom_rbs = bool(orr_cfg.get("require_custom_runbooks_for_high_tier", False))

    is_high_tier = svc["tier"] in ("tier0_critical", "tier1_high")
    checks: List[Dict[str, Any]] = []
    blocking_gaps: List[str] = []
    warnings: List[str] = []

    passport_min_bf = load_passport_min_bus_factor(root, service_id)

    # 1. Ownership & Bus-Factor (15 pts)
    owner_ok = bool(svc["owner"].strip())
    min_bf, org_mode = _resolve_min_bus_factor(root, is_high_tier, passport_min_bf=passport_min_bf)
    bf_ok = True
    bf_known = False
    bf_val = 0
    try:
        met = compute_metrics(project_root=root, db_path=resolved_db)
        bf_map = met.get("competency", {}).get("bus_factor_by_component", {})
        if service_id in bf_map:
            bf_known = True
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
        "bus_factor_known": bf_known,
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
    elif is_high_tier and not bf_known and org_mode != "solo" and min_bf > 1:
        warnings.append(
            f"No competency/git bus_factor data found for high-tier service '{service_id}' "
            f"(min_bus_factor={min_bf}); register owners in competency_matrix or components.<id>.path."
        )

    # 2. SLO & Error Budget Policy (15 pts)
    slo = svc["slo"]
    eb = svc["error_budget_policy"]
    c2_pass = bool(slo and ("availability_pct" in slo or "error_rate_pct" in slo or "latency_p99_ms" in slo)) and bool(eb.get("window_days"))
    checks.append({"criterion": "slo_and_error_budget", "weight": 15, "passed": c2_pass})
    if not c2_pass:
        blocking_gaps.append("Missing SLO targets or error_budget_policy.window_days.")

    # 3. Rollback Plan & DR (RPO/RTO) (20 pts)
    rb_ref = svc["rollback_plan_ref"].strip()
    rb_exists_ok, rb_err = validate_doc_ref(rb_ref, root, "rollback_plan_ref", require_file_exists=True)
    if not rb_exists_ok and rb_err:
        blocking_gaps.append(rb_err)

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
    missing_rbs: List[str] = []
    unapproved_rbs: List[str] = []
    base_only_rbs: List[str] = []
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

    # Advisory (non-blocking): flag overdue No-AI drills on high-tier services
    if is_high_tier:
        try:
            from ngpowers.ops.drill_tracker import get_compliance_status

            drill_st = get_compliance_status(service_id=service_id, project_root=root, db_path=resolved_db)
            if drill_st.get("overdue_drill"):
                warnings.append(
                    f"High-tier service '{service_id}' has an overdue No-AI emergency drill; "
                    f"run 'ngpowers drill record --type no_ai_drill --service {service_id} ...'."
                )
        except Exception:
            pass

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


def compute_slo_error_budget(
    service_id: str,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Calculate SLO Error Budget consumption over the rolling window from incidents and deploys."""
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
    for _inc_id, sev, created_at, mitigated_at, resolved_at in inc_rows:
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
    curr = svc["lifecycle_stage"]
    if curr != "deprecated" and "deprecated" not in ALLOWED_STAGE_TRANSITIONS.get(curr, set()):
        return {"status": "error", "message": f"Transition {curr} -> deprecated is not allowed."}
    sp_ok, sp_err = validate_doc_ref(sunset_plan_ref, root, "sunset_plan_ref", require_file_exists=True)
    if not sp_ok:
        return {"status": "error", "message": sp_err or "Invalid sunset_plan_ref."}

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
    """Day N Sunset Gate: blocks decommissioning if active consumers, open incidents/problems, or invalid sunset plan remain."""
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    db = StateDB(resolved_db)
    svc = _load_service_row(db, service_id)
    if not svc:
        return {"status": "error", "message": f"Service '{service_id}' not found."}

    blockers: List[str] = []
    if svc["lifecycle_stage"] not in ("deprecated", "incubating"):
        blockers.append(f"Service must be 'deprecated' before decommissioning (current='{svc['lifecycle_stage']}').")
    if svc["lifecycle_stage"] == "deprecated":
        sp_ok, sp_err = validate_doc_ref(svc["sunset_plan_ref"], root, "sunset_plan_ref", require_file_exists=True)
        if not sp_ok and sp_err:
            blockers.append(sp_err)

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

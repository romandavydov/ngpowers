#!/usr/bin/env python3
"""
metrics_exporter.py - Engineering Telemetry, DORA, SDD Coverage & Bus-Factor Analytics Exporter.
Calculates honest delivery/resilience metrics from state.db + competency_matrix and exports
in JSON, standalone HTML, or standard OTLP JSON (`otel`) format without vendor lock-in.
"""

import argparse
import html as html_lib
import json
import os
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from ngpowers.core.config import (
    bootstrap_framework_paths,
    find_git_root,
    get_components,
    get_framework_version,
    get_observability_config,
    get_project_root,
    get_pslc_config,
    load_config,
    load_profile,
)
from ngpowers.core.state_db import PLANNING_TASK_STATUSES, StateDB, resolve_db_path
from ngpowers.core.utils import parse_iso_dt as _parse_iso_dt

bootstrap_framework_paths()


def record_deployment(
    service_id: str,
    task_id: str = "",
    environment: str = "prod",
    status: str = "succeeded",
    commit_sha: str = "",
    release_version: str = "",
    trigger_type: str = "deploy",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    from ngpowers.ops.deployments_repo import record_deployment_unified

    rec = record_deployment_unified(
        service_id,
        task_id=task_id,
        environment=environment,
        status=status,
        commit_sha=commit_sha,
        release_version=release_version,
        trigger_type=trigger_type,
        emit_audit=False,
        project_root=project_root,
        db_path=db_path,
    )
    return {
        "deployment_id": rec["deployment_id"],
        "task_id": rec["task_id"],
        "service_id": rec["service_id"],
        "environment": rec["environment"],
        "status": rec["status"],
        "trigger_type": rec.get("trigger_type", trigger_type),
    }


def register_competency(
    component: str,
    engineer: str,
    level: str = "primary",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    with StateDB(resolve_db_path(db_path, project_root=root)) as db:
        db.run_query(
            """
            INSERT INTO competency_matrix (component, engineer, competency_level)
            VALUES (?, ?, ?)
            ON CONFLICT(component, engineer) DO UPDATE SET competency_level = excluded.competency_level, updated_at = CURRENT_TIMESTAMP;
            """,
            (component, engineer, level),
            commit=True,
        )
    return {"component": component, "engineer": engineer, "competency_level": level}


def _git_authors_for_path(project_root: str, rel_path: str) -> List[str]:
    proj_abs = os.path.abspath(project_root)
    target_abs = os.path.abspath(rel_path if os.path.isabs(rel_path) else os.path.join(proj_abs, rel_path or "."))
    git_cwd = find_git_root(target_abs, boundary_root=proj_abs)
    if not git_cwd:
        return []
    git_rel = os.path.relpath(target_abs, git_cwd).replace("\\", "/") or "."
    try:
        res = subprocess.run(
            ["git", "log", "--format=%ae", "-n", "50", "--", git_rel],
            cwd=git_cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
        if res.returncode == 0:
            return sorted({ln.strip() for ln in res.stdout.splitlines() if ln.strip()})
    except Exception:
        pass
    return []


def compute_metrics(project_root: Optional[str] = None, db_path: Optional[str] = None) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    with StateDB(resolved_db) as db:
        planning_set = {str(s).lower() for s in PLANNING_TASK_STATUSES}
        all_task_rows = db.run_query(
            "SELECT task_id, status, track, sdd_spec_id, created_at, deployed_at, updated_at FROM tasks;",
            fetch_all=True,
        ) or []
        task_rows = [
            r for r in all_task_rows
            if str(r[1] or "active").strip().lower() not in planning_set
        ]
        planned_tasks = len(all_task_rows) - len(task_rows)

        dep_info = db.run_query("PRAGMA table_info(deployments);", fetch_all=True) or []
        dep_col_idx = {str(r[1]): i for i, r in enumerate(dep_info) if len(r) > 1}
        req_dep_cols = (
            "status",
            "deployed_at",
            "trigger_type",
            "rolled_back_at",
            "rollback_reason",
            "service_id",
            "environment",
        )
        if all(c in dep_col_idx for c in req_dep_cols):
            dep_rows = db.run_query(
                "SELECT status, deployed_at, trigger_type, rolled_back_at, rollback_reason, service_id, environment FROM deployments;",
                fetch_all=True,
            ) or []
        else:
            raw_deps = db.run_query("SELECT * FROM deployments;", fetch_all=True) or []
            dep_rows = [
                (
                    r[dep_col_idx["status"]] if "status" in dep_col_idx else "",
                    r[dep_col_idx["deployed_at"]] if "deployed_at" in dep_col_idx else None,
                    r[dep_col_idx["trigger_type"]] if "trigger_type" in dep_col_idx else "deploy",
                    r[dep_col_idx["rolled_back_at"]] if "rolled_back_at" in dep_col_idx else None,
                    r[dep_col_idx["rollback_reason"]] if "rollback_reason" in dep_col_idx else "",
                    r[dep_col_idx["service_id"]] if "service_id" in dep_col_idx else "",
                    r[dep_col_idx["environment"]] if "environment" in dep_col_idx else "prod",
                )
                for r in raw_deps
            ]

        inc_cols = {str(r[1]) for r in (db.run_query("PRAGMA table_info(incidents);", fetch_all=True) or []) if len(r) > 1}
        if "suspected_passport_id" in inc_cols:
            inc_rows = db.run_query(
                "SELECT created_at, resolved_at, suspected_passport_id FROM incidents;",
                fetch_all=True,
            ) or []
        else:
            raw_incs = db.run_query("SELECT created_at, resolved_at FROM incidents;", fetch_all=True) or []
            inc_rows = [(r[0], r[1], "") for r in raw_incs]
        comp_rows = db.run_query(
            "SELECT component, engineer, competency_level FROM competency_matrix;",
            fetch_all=True,
        ) or []
        acp_rows = db.run_query(
            "SELECT decision, post_verify_status, rollback_status FROM acp_audit_log;",
            fetch_all=True,
        ) or []
        if "mitigated_at" in inc_cols:
            inc_pm_rows = db.run_query(
                "SELECT mitigated_at, closed_at, resolved_at, postmortem_approved_at, problem_id FROM incidents;",
                fetch_all=True,
            ) or []
        else:
            inc_pm_rows = db.run_query(
                "SELECT '', closed_at, resolved_at, postmortem_approved_at, problem_id FROM incidents;",
                fetch_all=True,
            ) or []
        km_rows = db.run_query(
            "SELECT review_sla_days, last_reviewed_at FROM knowledge_mesh_nodes WHERE status = 'active';",
            fetch_all=True,
        ) or []
        svc_orr_rows = db.run_query(
            "SELECT orr_status FROM service_catalog WHERE lifecycle_stage != 'decommissioned';",
            fetch_all=True,
        ) or []
        open_prob_row = db.run_query("SELECT COUNT(*) FROM problems WHERE status != 'resolved';", fetch_all=False)
        open_fb_row = db.run_query("SELECT COUNT(*) FROM ops_feedback_events WHERE status = 'open';", fetch_all=False)
        open_sig_row = db.run_query("SELECT COUNT(*) FROM product_signals WHERE status = 'open';", fetch_all=False)
        sig_rows = db.run_query(
            "SELECT source_type, category FROM product_signals WHERE status = 'open';",
            fetch_all=True,
        ) or []
        bl_rows = db.run_query(
            "SELECT status, quadrant, unvalidated_hypothesis FROM backlog_items;",
            fetch_all=True,
        ) or []
        out_rows = db.run_query("SELECT task_id, verdict FROM outcome_reviews;", fetch_all=True) or []

    total_tasks = len(task_rows)
    completed_tasks = sum(1 for r in task_rows if str(r[1] or "").strip().lower() == "completed")
    sdd_covered = sum(1 for r in task_rows if (r[3] or "").strip() or (r[2] or "full") != "fast_track")
    sdd_ratio = round((sdd_covered / total_tasks) * 100.0, 1) if total_tasks > 0 else 100.0

    lead_hours_list: List[float] = []
    for r in task_rows:
        if r[1] != "completed" and not r[5]:
            continue
        start_dt = _parse_iso_dt(r[4])
        end_dt = _parse_iso_dt(r[5] or r[6])
        if start_dt and end_dt and end_dt >= start_dt:
            lead_hours_list.append((end_dt - start_dt).total_seconds() / 3600.0)
    avg_lead_time_hrs = round(sum(lead_hours_list) / len(lead_hours_list), 2) if lead_hours_list else 0.0

    failed_statuses = ("failed", "rolled_back", "degraded", "timed_out")
    rework_triggers = ("rollback", "hotfix", "remediation")
    active_deploys = [r for r in dep_rows if str(r[0]).lower() != "canceled"]
    non_rollback_deploys = [r for r in active_deploys if str(r[2] or "deploy").lower() != "rollback"]
    total_deploys = len(non_rollback_deploys) if non_rollback_deploys else len(active_deploys)
    failed_deploys = sum(
        1 for r in active_deploys if str(r[0]).lower() in failed_statuses
    )
    rework_deploys = sum(
        1
        for r in active_deploys
        if str(r[2] or "deploy").lower() in rework_triggers
        or str(r[0]).lower() == "rolled_back"
        or bool(str(r[4] or "").strip())
    )
    deployment_rework_rate_pct = (
        round(min(100.0, (rework_deploys / len(active_deploys)) * 100.0), 1)
        if active_deploys else 0.0
    )

    mttr_list: List[float] = []
    fdrt_list: List[float] = []
    for r in inc_rows:
        s_dt = _parse_iso_dt(r[0])
        e_dt = _parse_iso_dt(r[1])
        if s_dt and e_dt and e_dt >= s_dt:
            hrs = (e_dt - s_dt).total_seconds() / 3600.0
            mttr_list.append(hrs)
            if str(r[2] or "").strip():
                fdrt_list.append(hrs)
    avg_mttr_hrs = round(sum(mttr_list) / len(mttr_list), 2) if mttr_list else 0.0

    succeeded_by_target: Dict[tuple[str, str], List[datetime]] = {}
    for r in active_deploys:
        if str(r[0]).lower() == "succeeded":
            s_dt = _parse_iso_dt(r[1])
            if s_dt:
                key = (str(r[5] or ""), str(r[6] or "prod"))
                succeeded_by_target.setdefault(key, []).append(s_dt)
    for dt_list in succeeded_by_target.values():
        dt_list.sort()

    for r in active_deploys:
        if str(r[0]).lower() not in failed_statuses:
            continue
        fail_dt = _parse_iso_dt(r[1])
        if not fail_dt:
            continue
        rb_dt = _parse_iso_dt(r[3]) if r[3] else None
        if rb_dt and rb_dt > fail_dt:
            fdrt_list.append((rb_dt - fail_dt).total_seconds() / 3600.0)
            continue
        key = (str(r[5] or ""), str(r[6] or "prod"))
        for succ_dt in succeeded_by_target.get(key, ()):
            if succ_dt >= fail_dt:
                fdrt_list.append((succ_dt - fail_dt).total_seconds() / 3600.0)
                break
    avg_fdrt_hrs = round(sum(fdrt_list) / len(fdrt_list), 2) if fdrt_list else 0.0

    cfr_numerator = failed_deploys + len(inc_rows)
    cfr_pct = round(min(100.0, (cfr_numerator / total_deploys) * 100.0), 1) if total_deploys > 0 else 0.0

    # Compute deployment frequency per week over span (min 1 week window)
    dep_dts = [d for d in (_parse_iso_dt(r[1]) for r in dep_rows) if d]
    if dep_dts:
        span_days = max(7.0, (max(dep_dts) - min(dep_dts)).total_seconds() / 86400.0)
        deploy_freq_wk = round(total_deploys / (span_days / 7.0), 2)
    else:
        deploy_freq_wk = 0.0

    # Competency Matrix & Bus-Factor / SPOF detection
    comp_map: Dict[str, set] = {}
    for comp, eng, _ in comp_rows:
        comp_map.setdefault(comp, set()).add(eng)

    cfg_components = get_components(root) or {}
    for cname, cdata in cfg_components.items():
        if cname not in comp_map and isinstance(cdata, dict) and cdata.get("path"):
            authors = _git_authors_for_path(root, cdata["path"])
            comp_map[cname] = set(authors)
        else:
            comp_map.setdefault(cname, comp_map.get(cname, set()))

    prof = load_profile(root)
    cfg_data = load_config(root)
    gov_org = str((cfg_data.get("governance") or {}).get("org_mode", "")).strip().lower() if isinstance(cfg_data.get("governance"), dict) else ""
    prof_path = os.path.join(root, ".ngpowers", "profile.yml")
    if os.path.isfile(prof_path) and prof.get("org_mode"):
        org_mode = str(prof.get("org_mode")).strip().lower()
    elif gov_org:
        org_mode = gov_org
    else:
        org_mode = str(prof.get("org_mode", "small_team")).strip().lower()
    pslc_orr = (get_pslc_config(root).get("orr") or {}) if isinstance(get_pslc_config(root).get("orr"), dict) else {}
    cfg_min_bf = pslc_orr.get("min_bus_factor")
    min_bus_factor = max(1, int(cfg_min_bf)) if cfg_min_bf is not None else (1 if org_mode == "solo" else 2)

    bus_factor_by_component: Dict[str, int] = {}
    spof_warnings: List[Dict[str, Any]] = []
    for cname in sorted(comp_map.keys()):
        bf = len(comp_map[cname])
        bus_factor_by_component[cname] = bf
        if bf < min_bus_factor:
            spof_warnings.append({
                "component": cname,
                "bus_factor": bf,
                "owners": sorted(comp_map[cname]),
                "warning": f"Single Point of Failure (SPOF): '{cname}' has bus_factor={bf} (< {min_bus_factor}).",
            })

    # PSLC Operational Metrics
    acp_total = len(acp_rows)
    acp_allow = sum(1 for r in acp_rows if r[0] == "ALLOW")
    acp_hitl = sum(1 for r in acp_rows if r[0] == "REQUIRE_HITL")
    acp_deny = sum(1 for r in acp_rows if r[0] == "DENY")
    verified_rows = [r for r in acp_rows if r[1] in ("verified_ok", "verified_failed")]
    verified_ok = sum(1 for r in verified_rows if r[1] == "verified_ok")
    degraded_actions = sum(1 for r in acp_rows if r[1] == "verified_failed" or (r[2] or "").startswith("rollback_"))

    acp_auto_pct = round((acp_allow / acp_total) * 100.0, 1) if acp_total > 0 else 0.0
    acp_hitl_pct = round((acp_hitl / acp_total) * 100.0, 1) if acp_total > 0 else 0.0
    post_verify_ok_pct = round((verified_ok / len(verified_rows)) * 100.0, 1) if verified_rows else 100.0
    degraded_rate_pct = round((degraded_actions / acp_total) * 100.0, 1) if acp_total > 0 else 0.0

    # Incident-to-postmortem approval time & recurrence rate
    pm_lag_hours: List[float] = []
    recurring_inc_cnt = 0
    for mitigated_at, closed_at, resolved_at, pm_app_at, prob_id in inc_pm_rows:
        if (prob_id or "").strip():
            recurring_inc_cnt += 1
        base_dt = _parse_iso_dt(mitigated_at or closed_at or resolved_at)
        pm_dt = _parse_iso_dt(pm_app_at)
        if base_dt and pm_dt:
            pm_lag_hours.append(max(0.0, (pm_dt - base_dt).total_seconds() / 3600.0))
    avg_inc_to_pm_hrs = round(sum(pm_lag_hours) / len(pm_lag_hours), 2) if pm_lag_hours else 0.0
    inc_recurrence_pct = round((recurring_inc_cnt / len(inc_pm_rows)) * 100.0, 1) if inc_pm_rows else 0.0

    # Knowledge Mesh freshness & Service ORR readiness
    now_utc = datetime.now(timezone.utc)
    stale_km_cnt = 0
    for sla_days, rev_at in km_rows:
        rdt = _parse_iso_dt(rev_at)
        if rdt and ((now_utc - rdt).total_seconds() / 86400.0) > float(sla_days or 30):
            stale_km_cnt += 1
    km_freshness_pct = round(((len(km_rows) - stale_km_cnt) / len(km_rows)) * 100.0, 1) if km_rows else 100.0

    orr_passed_cnt = sum(1 for (st,) in svc_orr_rows if str(st or "").lower() == "passed")
    orr_ready_pct = round((orr_passed_cnt / len(svc_orr_rows)) * 100.0, 1) if svc_orr_rows else 100.0

    drill_info = {"manual_task_pct": 100.0, "overdue_drill": True}
    try:
        from ngpowers.ops.drill_tracker import get_compliance_status
        drill_info = get_compliance_status(project_root=root, db_path=resolved_db)
    except Exception:
        pass

    # Product Owner / Continuous Discovery metrics
    active_bl = [r for r in bl_rows if r[0] not in ("promoted", "pruned", "rejected")]
    quick_wins_cnt = sum(1 for r in active_bl if r[1] == "quick_win")
    unval_bl_cnt = sum(1 for r in active_bl if int(r[2] or 0) == 1)
    evidence_backed_pct = (
        round(((len(active_bl) - unval_bl_cnt) / len(active_bl)) * 100.0, 1)
        if active_bl else 100.0
    )
    out_verified_cnt = sum(1 for _tid, v in out_rows if v == "outcome_verified")
    out_verified_pct = round((out_verified_cnt / len(out_rows)) * 100.0, 1) if out_rows else 100.0
    reviewed_distinct_tasks = len({str(tid) for tid, _v in out_rows if tid})
    outcome_review_cov_pct = (
        round(min(100.0, (reviewed_distinct_tasks / completed_tasks) * 100.0), 1)
        if completed_tasks > 0 else 100.0
    )
    signals_by_source: Dict[str, int] = {}
    signals_by_category: Dict[str, int] = {}
    for src_t, cat_t in sig_rows:
        sk = str(src_t or "unknown")
        ck = str(cat_t or "unknown")
        signals_by_source[sk] = signals_by_source.get(sk, 0) + 1
        signals_by_category[ck] = signals_by_category.get(ck, 0) + 1

    # Observability readiness summary
    obs_cfg = get_observability_config(root) or {}
    configured_connectors: List[str] = []
    has_reliability_connectors = False
    has_product_analytics = False
    try:
        from ngpowers.observability.registry import (
            EXTERNAL_CONNECTORS,
            PRODUCT_ANALYTICS_CONNECTORS,
            RELIABILITY_CONNECTORS,
        )
        for cname, (cfg_key, _fn, _desc) in EXTERNAL_CONNECTORS.items():
            sec = obs_cfg.get(cfg_key)
            if isinstance(sec, dict) and sec.get("enabled"):
                configured_connectors.append(cname)
                if cname in RELIABILITY_CONNECTORS:
                    has_reliability_connectors = True
                if cname in PRODUCT_ANALYTICS_CONNECTORS:
                    has_product_analytics = True
    except Exception:
        pass
    configured_connectors.sort()

    # Context & Harness Health (NGP-11)
    context_health: Dict[str, Any] = {
        "turn0_total_bytes": 0,
        "turn0_estimated_tokens": 0,
        "mcp_mode": "off",
        "mcp_estimated_tool_count": 0,
        "static_agents_count": 0,
        "dead_mcp_tools": [],
        "stale_memory_count": 0,
        "pruning_suggestions": [],
        "audit_passed": True,
    }
    cli_telemetry: Dict[str, Any] = {
        "total_spans": 0,
        "error_spans": 0,
        "error_rate_pct": 0.0,
        "cli_to_mcp_ratio": 0.0,
        "friction_commands": [],
    }
    try:
        from ngpowers.sdlc.context_audit import audit_context, prune_context
        ca = audit_context(root)
        cm = ca.get("metrics") or {}
        prune_rep = prune_context(root, dry_run=True)
        context_health = {
            "turn0_total_bytes": int(cm.get("turn0_total_bytes", 0)),
            "turn0_estimated_tokens": int(cm.get("turn0_estimated_tokens", 0)),
            "mcp_mode": str(cm.get("mcp_mode", "off")),
            "mcp_estimated_tool_count": int(cm.get("mcp_estimated_tool_count", 0)),
            "static_agents_count": int(cm.get("static_agents_count", 0)),
            "dead_mcp_tools": list(cm.get("dead_mcp_tools") or []),
            "stale_memory_count": len(cm.get("stale_memory_entries") or []),
            "pruning_suggestions": [c.get("action", "") for c in (prune_rep.get("candidates") or [])],
            "audit_passed": bool(ca.get("passed", True)),
        }
        cli_telemetry = {
            "total_spans": int(cm.get("cli_telemetry_spans", 0)),
            "error_spans": int(cm.get("cli_error_spans", 0)),
            "error_rate_pct": float(cm.get("cli_error_rate_pct", 0.0)),
            "cli_to_mcp_ratio": float(cm.get("cli_to_mcp_ratio", 0.0)),
            "friction_commands": list(cm.get("cli_friction_commands") or []),
        }
    except Exception:
        pass

    delegation: Dict[str, Any] = {
        "total_handoffs": 0,
        "completed_handoffs": 0,
        "dispatched_open": 0,
        "failed_handoffs": 0,
        "needs_contract_change_count": 0,
        "needs_contract_change_rate": 0.0,
        "inline_override_count": 0,
        "delegation_rate_pct": 100.0,
        "avg_duration_seconds": 0.0,
        "scope_violations_total": 0,
        "handoffs_with_scope_violations": 0,
        "by_role": {},
        "by_stream": {},
    }
    try:
        from ngpowers.sdlc.handoff_dispatcher import compute_dispatch_metrics
        dm = compute_dispatch_metrics(project_root=root, db_path=db_path)
        if isinstance(dm, dict) and dm.get("status") == "success":
            delegation = {
                "total_handoffs": int(dm.get("total_handoffs", 0)),
                "completed_handoffs": int(dm.get("completed_handoffs", 0)),
                "dispatched_open": int(dm.get("dispatched_open", 0)),
                "failed_handoffs": int(dm.get("failed_handoffs", 0)),
                "needs_contract_change_count": int(dm.get("needs_contract_change_count", 0)),
                "needs_contract_change_rate": float(dm.get("needs_contract_change_rate", 0.0)),
                "inline_override_count": int(dm.get("inline_override_count", 0)),
                "delegation_rate_pct": float(dm.get("delegation_rate_pct", 100.0)),
                "avg_duration_seconds": float(dm.get("avg_duration_seconds", 0.0)),
                "scope_violations_total": int(dm.get("scope_violations_total", 0)),
                "handoffs_with_scope_violations": int(dm.get("handoffs_with_scope_violations", 0)),
                "by_role": dict(dm.get("by_role") or {}),
                "by_stream": dict(dm.get("by_stream") or {}),
            }
    except Exception:
        pass

    return {
        "project_root": root,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "dora": {
            "lead_time_hours": avg_lead_time_hrs,
            "deployment_frequency_per_week": deploy_freq_wk,
            "change_failure_rate_pct": cfr_pct,
            "mttr_hours": avg_mttr_hrs,
            "deployment_rework_rate_pct": deployment_rework_rate_pct,
            "failed_deployment_recovery_time_hours": avg_fdrt_hrs,
            "total_deployments": total_deploys,
            "rework_deployments": rework_deploys,
            "total_incidents": len(inc_rows),
            "has_lead_time_data": bool(lead_hours_list),
            "has_deployment_data": bool(active_deploys),
            "has_incident_data": bool(mttr_list),
            "has_failed_deploy_recovery_data": bool(fdrt_list),
        },
        "sdd": {
            "total_tasks": total_tasks,
            "completed_tasks": completed_tasks,
            "planned_tasks": planned_tasks,
            "sdd_task_ratio_pct": sdd_ratio,
            "has_task_data": total_tasks > 0,
        },
        "competency": {
            "org_mode": org_mode,
            "min_bus_factor": min_bus_factor,
            "bus_factor_by_component": bus_factor_by_component,
            "spof_count": len(spof_warnings),
            "spof_warnings": spof_warnings,
        },
        "pslc": {
            "acp_total_actions": acp_total,
            "acp_autonomous_allow_pct": acp_auto_pct,
            "acp_hitl_pct": acp_hitl_pct,
            "acp_deny_attempts": acp_deny,
            "post_verify_success_pct": post_verify_ok_pct,
            "degraded_action_rate_pct": degraded_rate_pct,
            "avg_incident_to_postmortem_hours": avg_inc_to_pm_hrs,
            "incident_recurrence_rate_pct": inc_recurrence_pct,
            "knowledge_freshness_pct": km_freshness_pct,
            "stale_knowledge_count": stale_km_cnt,
            "orr_ready_services_pct": orr_ready_pct,
            "open_problems_count": int(open_prob_row[0]) if open_prob_row else 0,
            "open_ops_feedback_count": int(open_fb_row[0]) if open_fb_row else 0,
            "manual_task_quota_pct": float(drill_info.get("manual_task_pct", 100.0)),
            "no_ai_drill_overdue": bool(drill_info.get("overdue_drill", False)),
            "no_ai_drills_passed": int(drill_info.get("no_ai_drills_passed", 0)),
            "has_drill_task_data": bool(drill_info.get("has_task_data", False)),
        },
        "product": {
            "open_signals_count": int(open_sig_row[0]) if open_sig_row else 0,
            "signals_by_source": signals_by_source,
            "signals_by_category": signals_by_category,
            "active_backlog_count": len(active_bl),
            "quick_wins_count": quick_wins_cnt,
            "unvalidated_backlog_count": unval_bl_cnt,
            "evidence_backed_backlog_pct": evidence_backed_pct,
            "outcome_reviews_count": len(out_rows),
            "outcome_verified_pct": out_verified_pct,
            "outcome_review_coverage_pct": outcome_review_cov_pct,
        },
        "observability": {
            "configured_connectors": configured_connectors,
            "configured_count": len(configured_connectors),
            "has_reliability_connectors": has_reliability_connectors,
            "has_product_analytics": has_product_analytics,
        },
        "context_health": context_health,
        "cli_telemetry": cli_telemetry,
        "delegation": delegation,
    }


def to_otlp_json(metrics: Dict[str, Any]) -> Dict[str, Any]:
    """Converts computed metrics into a vendor-neutral OpenTelemetry OTLP Metrics JSON payload."""
    now_ns = str(int(time.time() * 1_000_000_000))
    dora = metrics["dora"]
    sdd = metrics["sdd"]

    def _gauge(name: str, unit: str, val: float) -> Dict[str, Any]:
        return {
            "name": name,
            "unit": unit,
            "gauge": {
                "dataPoints": [
                    {
                        "timeUnixNano": now_ns,
                        "asDouble": float(val),
                    }
                ]
            },
        }

    pslc = metrics.get("pslc", {})
    deleg = metrics.get("delegation", {})
    cli_t = metrics.get("cli_telemetry", {})
    prod = metrics.get("product", {})
    obs = metrics.get("observability", {})
    metric_points = [
        _gauge("ngpowers.dora.lead_time_hours", "h", dora["lead_time_hours"]),
        _gauge("ngpowers.dora.deployment_frequency_per_week", "{deploy}/wk", dora["deployment_frequency_per_week"]),
        _gauge("ngpowers.dora.change_failure_rate_pct", "%", dora["change_failure_rate_pct"]),
        _gauge("ngpowers.dora.mttr_hours", "h", dora["mttr_hours"]),
        _gauge("ngpowers.dora.deployment_rework_rate_pct", "%", dora.get("deployment_rework_rate_pct", 0.0)),
        _gauge("ngpowers.dora.failed_deployment_recovery_time_hours", "h", dora.get("failed_deployment_recovery_time_hours", 0.0)),
        _gauge("ngpowers.sdd.task_ratio_pct", "%", sdd["sdd_task_ratio_pct"]),
        _gauge("ngpowers.competency.spof_count", "{component}", metrics["competency"]["spof_count"]),
        _gauge("ngpowers.pslc.acp_autonomous_allow_pct", "%", pslc.get("acp_autonomous_allow_pct", 0.0)),
        _gauge("ngpowers.pslc.acp_deny_attempts", "{attempt}", pslc.get("acp_deny_attempts", 0)),
        _gauge("ngpowers.pslc.post_verify_success_pct", "%", pslc.get("post_verify_success_pct", 100.0)),
        _gauge("ngpowers.pslc.degraded_action_rate_pct", "%", pslc.get("degraded_action_rate_pct", 0.0)),
        _gauge("ngpowers.pslc.knowledge_freshness_pct", "%", pslc.get("knowledge_freshness_pct", 100.0)),
        _gauge("ngpowers.pslc.incident_recurrence_rate_pct", "%", pslc.get("incident_recurrence_rate_pct", 0.0)),
        _gauge("ngpowers.pslc.orr_ready_services_pct", "%", pslc.get("orr_ready_services_pct", 100.0)),
        _gauge("ngpowers.pslc.open_problems_count", "{problem}", pslc.get("open_problems_count", 0)),
        _gauge("ngpowers.pslc.manual_task_quota_pct", "%", pslc.get("manual_task_quota_pct", 100.0)),
        _gauge("ngpowers.pslc.no_ai_drill_overdue", "{flag}", 1.0 if pslc.get("no_ai_drill_overdue", False) else 0.0),
        _gauge("ngpowers.delegation.rate_pct", "%", deleg.get("delegation_rate_pct", 100.0)),
        _gauge("ngpowers.delegation.total_handoffs", "{handoff}", deleg.get("total_handoffs", 0)),
        _gauge(
            "ngpowers.delegation.contract_change_rate_pct",
            "%",
            round(float(deleg.get("needs_contract_change_rate", 0.0)) * 100.0, 1),
        ),
        _gauge("ngpowers.delegation.scope_violations_total", "{violation}", deleg.get("scope_violations_total", 0)),
        _gauge("ngpowers.cli.spans_total", "{span}", cli_t.get("total_spans", 0)),
        _gauge("ngpowers.cli.error_rate_pct", "%", cli_t.get("error_rate_pct", 0.0)),
        _gauge("ngpowers.product.evidence_backed_backlog_pct", "%", prod.get("evidence_backed_backlog_pct", 100.0)),
        _gauge("ngpowers.product.outcome_review_coverage_pct", "%", prod.get("outcome_review_coverage_pct", 100.0)),
        _gauge("ngpowers.observability.configured_connectors_count", "{connector}", obs.get("configured_count", 0)),
    ]

    return {
        "resourceMetrics": [
            {
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": "ngpowers-framework"}},
                        {"key": "project.root", "value": {"stringValue": metrics["project_root"]}},
                    ]
                },
                "scopeMetrics": [
                    {
                        "scope": {"name": "ngpowers.metrics_exporter", "version": get_framework_version()},
                        "metrics": metric_points,
                    }
                ],
            }
        ]
    }


def to_html_report(metrics: Dict[str, Any]) -> str:
    d = metrics["dora"]
    s = metrics["sdd"]
    c = metrics["competency"]
    p = metrics.get("pslc", {})
    ch = metrics.get("context_health", {})
    ct = metrics.get("cli_telemetry", {})
    dg = metrics.get("delegation", {})
    pr = metrics.get("product", {})
    ob = metrics.get("observability", {})
    spof_rows = "".join(
        f"<li><strong>{html_lib.escape(w['component'])}</strong>: bus_factor={w['bus_factor']} ({html_lib.escape(w['warning'])})</li>"
        for w in c["spof_warnings"]
    ) or "<li>No SPOF warnings (all tracked components have bus_factor >= 2).</li>"
    prune_rows = "".join(
        f"<li>{html_lib.escape(str(item))}</li>"
        for item in (ch.get("pruning_suggestions") or [])
    ) or "<li>No context pruning suggestions.</li>"
    has_lt = bool(d.get("has_lead_time_data", True))
    has_dep = bool(d.get("has_deployment_data", True))
    has_inc = bool(d.get("has_incident_data", True))
    has_fdrt = bool(d.get("has_failed_deploy_recovery_data", True))
    has_task = bool(s.get("has_task_data", True))
    lt_disp = str(d["lead_time_hours"]) if has_lt else "N/A"
    df_disp = str(d["deployment_frequency_per_week"]) if has_dep else "N/A"
    cfr_disp = f"{d['change_failure_rate_pct']}%" if has_dep else "N/A"
    mttr_disp = str(d["mttr_hours"]) if has_inc else "N/A"
    rework_disp = f"{d.get('deployment_rework_rate_pct', 0.0)}%" if has_dep else "N/A"
    fdrt_disp = str(d.get("failed_deployment_recovery_time_hours", 0.0)) if has_fdrt else "N/A"
    sdd_disp = f"{s['sdd_task_ratio_pct']}%" if has_task else "N/A"
    return (
        "<!DOCTYPE html><html lang='en'><head><meta charset='UTF-8'><title>NGPowers Metrics Report</title>"
        "<style>body{font-family:system-ui,sans-serif;background:#0f172a;color:#f8fafc;padding:24px}"
        ".grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;margin-bottom:16px}"
        ".card{background:#1e293b;padding:14px;border-radius:8px;border:1px solid #334155}"
        ".val{font-size:24px;font-weight:700;color:#38bdf8}</style></head><body>"
        "<h1>NGPowers DORA, SDD, Bus-Factor &amp; AI-PSLC Report</h1>"
        f"<p>Project: <code>{html_lib.escape(metrics['project_root'])}</code> | Generated: {metrics['generated_at']}</p>"
        "<h2>PDLC &amp; DORA</h2><div class='grid'>"
        f"<div class='card'><div>Lead Time (hrs)</div><div class='val'>{lt_disp}</div></div>"
        f"<div class='card'><div>Deploy Freq (/wk)</div><div class='val'>{df_disp}</div></div>"
        f"<div class='card'><div>CFR (%)</div><div class='val'>{cfr_disp}</div></div>"
        f"<div class='card'><div>MTTR (hrs)</div><div class='val'>{mttr_disp}</div></div>"
        f"<div class='card'><div>Deployment Rework Rate (%)</div><div class='val'>{rework_disp}</div></div>"
        f"<div class='card'><div>Failed Deploy Recovery (hrs)</div><div class='val'>{fdrt_disp}</div></div>"
        f"<div class='card'><div>SDD Task Ratio</div><div class='val'>{sdd_disp}</div></div>"
        f"<div class='card'><div>SPOF Components</div><div class='val'>{c['spof_count']}</div></div>"
        "</div><h2>AI-PSLC Operational Health</h2><div class='grid'>"
        f"<div class='card'><div>ACP Autonomy</div><div class='val'>{p.get('acp_autonomous_allow_pct', 0)}%</div></div>"
        f"<div class='card'><div>ACP Denials</div><div class='val'>{p.get('acp_deny_attempts', 0)}</div></div>"
        f"<div class='card'><div>Post-Verify OK</div><div class='val'>{p.get('post_verify_success_pct', 100)}%</div></div>"
        f"<div class='card'><div>Knowledge Freshness</div><div class='val'>{p.get('knowledge_freshness_pct', 100)}%</div></div>"
        f"<div class='card'><div>ORR Ready Services</div><div class='val'>{p.get('orr_ready_services_pct', 100)}%</div></div>"
        f"<div class='card'><div>Incident Recurrence</div><div class='val'>{p.get('incident_recurrence_rate_pct', 0)}%</div></div>"
        f"<div class='card'><div>Manual Task Quota</div><div class='val'>{p.get('manual_task_quota_pct', 100.0)}%</div></div>"
        f"<div class='card'><div>No-AI Drill</div><div class='val'>{'Overdue' if p.get('no_ai_drill_overdue', False) else 'OK'}</div></div>"
        "</div><h2>Context &amp; Harness Health</h2><div class='grid'>"
        f"<div class='card'><div>Turn-0 Overhead</div><div class='val'>{ch.get('turn0_estimated_tokens', 0)} tok</div></div>"
        f"<div class='card'><div>MCP Mode</div><div class='val'>{html_lib.escape(str(ch.get('mcp_mode', 'off')))} ({ch.get('mcp_estimated_tool_count', 0)})</div></div>"
        f"<div class='card'><div>Dead MCP Tools</div><div class='val'>{len(ch.get('dead_mcp_tools') or [])}</div></div>"
        f"<div class='card'><div>Static Agents</div><div class='val'>{ch.get('static_agents_count', 0)}</div></div>"
        f"<div class='card'><div>CLI Spans</div><div class='val'>{ct.get('total_spans', 0)}</div></div>"
        f"<div class='card'><div>CLI Friction Rate</div><div class='val'>{ct.get('error_rate_pct', 0.0)}%</div></div>"
        "</div><h2>Subagent Delegation &amp; ROI</h2><div class='grid'>"
        f"<div class='card'><div>Delegation Rate</div><div class='val'>{dg.get('delegation_rate_pct', 100.0)}%</div></div>"
        f"<div class='card'><div>Total Handoffs</div><div class='val'>{dg.get('total_handoffs', 0)}</div></div>"
        f"<div class='card'><div>Contract Escalations</div><div class='val'>{dg.get('needs_contract_change_count', 0)}</div></div>"
        f"<div class='card'><div>Inline Overrides</div><div class='val'>{dg.get('inline_override_count', 0)}</div></div>"
        f"<div class='card'><div>Avg Duration (s)</div><div class='val'>{dg.get('avg_duration_seconds', 0.0)}</div></div>"
        f"<div class='card'><div>Scope Violations</div><div class='val'>{dg.get('scope_violations_total', 0)}</div></div>"
        "</div><h2>Product Discovery &amp; Observability</h2><div class='grid'>"
        f"<div class='card'><div>Open Signals</div><div class='val'>{pr.get('open_signals_count', 0)}</div></div>"
        f"<div class='card'><div>Evidence-Backed BL</div><div class='val'>{pr.get('evidence_backed_backlog_pct', 100.0)}%</div></div>"
        f"<div class='card'><div>Outcome Coverage</div><div class='val'>{pr.get('outcome_review_coverage_pct', 100.0)}%</div></div>"
        f"<div class='card'><div>Configured Connectors</div><div class='val'>{ob.get('configured_count', 0)}</div></div>"
        "</div><ul>"
        + prune_rows
        + "</ul><h2>Bus-Factor &amp; SPOF Warnings</h2><ul>"
        + spof_rows
        + "</ul></body></html>\n"
    )


def export_metrics(
    fmt: str = "json",
    output_path: Optional[str] = None,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> str:
    metrics = compute_metrics(project_root=project_root, db_path=db_path)
    fmt_low = fmt.lower()
    if fmt_low == "otel":
        rendered = json.dumps(to_otlp_json(metrics), indent=2, ensure_ascii=False)
    elif fmt_low == "html":
        rendered = to_html_report(metrics)
    else:
        rendered = json.dumps(metrics, indent=2, ensure_ascii=False)

    if output_path:
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(rendered)
    return rendered


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers DORA, SDD & Bus-Factor Metrics Exporter")
    parser.add_argument("action", choices=["export", "record-deploy", "add-competency"], default="export", nargs="?")
    parser.add_argument("--format", choices=["json", "html", "otel"], default="json", help="Export format")
    parser.add_argument("--output", default="", help="Optional output file path")
    parser.add_argument("--service", default="core", help="Service/component identifier")
    parser.add_argument("--task", default="", help="Task ID for record-deploy")
    parser.add_argument("--env", default="prod", help="Deployment environment")
    parser.add_argument("--status", default="succeeded", help="Deployment status (succeeded|failed|rolled_back)")
    parser.add_argument(
        "--trigger-type",
        choices=["deploy", "promote", "rollback", "hotfix", "remediation"],
        default="deploy",
        help="Deployment trigger type for record-deploy",
    )
    parser.add_argument("--engineer", default="", help="Engineer identifier for add-competency")
    parser.add_argument("--level", default="primary", help="Competency level")
    parser.add_argument("--project-root", "--root", dest="project_root", default=None, help="Target project root directory")
    parser.add_argument("--db", dest="db", default=None, help="Path to SQLite state.db file")
    parser.add_argument("--json", action="store_true", help="Force JSON output")
    args = parser.parse_args()

    if args.action == "record-deploy":
        res = record_deployment(
            args.service,
            task_id=args.task,
            environment=args.env,
            status=args.status,
            trigger_type=args.trigger_type,
            project_root=args.project_root,
            db_path=args.db,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
    elif args.action == "add-competency":
        if not args.engineer:
            parser.error("add-competency requires --engineer")
        res = register_competency(
            args.service,
            args.engineer,
            level=args.level,
            project_root=args.project_root,
            db_path=args.db,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        fmt = "otel" if args.format == "otel" else ("json" if args.json else args.format)
        rendered = export_metrics(
            fmt=fmt,
            output_path=args.output or None,
            project_root=args.project_root,
            db_path=args.db,
        )
        print(rendered)


if __name__ == "__main__":
    main()

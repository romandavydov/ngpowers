"""Day 1 6-factor change risk scoring and composite pre-deploy gate."""

from __future__ import annotations

import json
import os
import uuid
from typing import Any, Dict, List, Optional

from ngpowers.core.config import get_project_root, normalize_rel_path
from ngpowers.core.policy_engine import append_audit_event
from ngpowers.core.state_db import StateDB, resolve_db_path
from ngpowers.ops.change_risk_git import (
    HIGH_RISK_FILE_PATTERNS,
    TIER_WEIGHTS,
    _detect_git_changed_files_detailed,
    _match_hotspots,
)
from ngpowers.ops.service_lifecycle import build_dependency_graph, compute_slo_error_budget


def assess_change_risk(
    service_id: str,
    changed_files: Optional[List[str]] = None,
    base_ref: str = "",
    target_env: str = "prod",
    task_id: str = "",
    rollback_plan_ref: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Evaluate Day 1 deployment risk (0-100) across 6 deterministic operational factors."""
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    db = StateDB(resolved_db)

    files = [f.replace("\\", "/") for f in (changed_files or [])]
    diff_warnings: List[str] = []
    if not files:
        files, diff_warnings = _detect_git_changed_files_detailed(root, base_ref=base_ref, service_id=service_id)
        if not files and not base_ref and not any("No Git repositories discovered" in w for w in diff_warnings):
            diff_warnings.append(
                "No --base or --files provided and working tree has no uncommitted changes; "
                "Factors 3 (incident hotspots) and 4 (high-risk patterns) scored on 0 files. "
                "Pass --base <target_branch> or --files explicitly."
            )

    svc_row = db.run_query(
        "SELECT tier, criticality, rollback_plan_ref, orr_status, lifecycle_stage, slo_json "
        "FROM service_catalog WHERE service_id = ?;",
        (service_id,),
        fetch_all=False,
    )
    if not svc_row:
        diff_warnings.append(
            f"Service '{service_id}' is not registered in service_catalog; "
            "defaulting to tier='tier2_standard' and skipping SLO/ORR checks."
        )
    tier = (svc_row[0] if svc_row and svc_row[0] else "tier2_standard")
    effective_rb = rollback_plan_ref.strip() or (svc_row[2] if svc_row and svc_row[2] else "")
    orr_status = (svc_row[3] if svc_row and svc_row[3] else "pending")
    stage = (svc_row[4] if svc_row and svc_row[4] else "incubating")

    score = 0
    factors: List[Dict[str, Any]] = []
    post_deploy_checks: List[str] = [
        f"Verify health endpoint and error rate for '{service_id}' in '{target_env}'",
    ]

    # Factor 1: Service Tier / Criticality
    t_pts = TIER_WEIGHTS.get(tier, 5)
    if t_pts > 0:
        score += t_pts
        factors.append({"factor": "service_tier", "points": t_pts, "detail": f"Service tier is '{tier}'."})

    # Factor 2: Downstream Blast Radius
    graph = build_dependency_graph(service_id, project_root=root, db_path=resolved_db)
    blast_list = graph.get("transitive_downstream_blast_radius", [])
    if blast_list:
        b_pts = min(20, len(blast_list) * 5)
        score += b_pts
        factors.append({
            "factor": "downstream_blast_radius",
            "points": b_pts,
            "detail": f"{len(blast_list)} downstream consumer(s) affected: {', '.join(blast_list[:6])}.",
        })
        post_deploy_checks.append(f"Verify contract/SLO health on downstream consumers: {', '.join(blast_list[:4])}")

    # Factor 3: Historical Incident Hotspot Overlap
    fb_rows = db.run_query(
        "SELECT affected_files_json FROM ops_feedback_events WHERE service_id = ?;",
        (service_id,),
        fetch_all=True,
    ) or []
    inc_rows = db.run_query(
        "SELECT affected_files_json FROM incidents WHERE service_id = ?;",
        (service_id,),
        fetch_all=True,
    ) or []
    hotspot_set = set()
    for (raw_json,) in fb_rows + inc_rows:
        for fp in json.loads(raw_json or "[]"):
            hotspot_set.add(normalize_rel_path(fp))
    matched_hotspots = _match_hotspots(files, hotspot_set)
    if matched_hotspots:
        score += 20
        factors.append({
            "factor": "incident_hotspot_overlap",
            "points": 20,
            "detail": f"Change touches historical incident hotspot file(s): {', '.join(matched_hotspots)}.",
        })
        post_deploy_checks.append("Run targeted regression scenarios SCN-OPS-* for touched hotspot files.")

    # Factor 4: High-Risk Change Patterns (DDL/Migrations/IaC/Auth)
    high_risk_hits = [f for f in files if any(pat.search(f) for pat in HIGH_RISK_FILE_PATTERNS)]
    if high_risk_hits:
        score += 15
        factors.append({
            "factor": "high_risk_file_patterns",
            "points": 15,
            "detail": f"High-risk migration/infra/security files modified: {', '.join(high_risk_hits[:6])}.",
        })
        post_deploy_checks.append("Validate DB migration lock safety / infra rollout diff and rollback script.")

    # Factor 5: Open Ops Debt & Error Budget Exhaustion
    open_fb_row = db.run_query(
        "SELECT COUNT(*) FROM ops_feedback_events WHERE service_id = ? AND status = 'open';",
        (service_id,),
        fetch_all=False,
    )
    open_prob_row = db.run_query(
        "SELECT COUNT(*) FROM problems WHERE service_id = ? AND status IN ('open', 'investigating');",
        (service_id,),
        fetch_all=False,
    )
    open_debt = (int(open_fb_row[0]) if open_fb_row else 0) + (int(open_prob_row[0]) if open_prob_row else 0)
    if open_debt > 0:
        debt_pts = min(15, open_debt * 5)
        score += debt_pts
        factors.append({"factor": "open_ops_debt", "points": debt_pts, "detail": f"{open_debt} open ops feedback/problem item(s)."})

    budget_exhausted = False
    slo_budget: Optional[Dict[str, Any]] = None
    if svc_row:
        slo_budget = compute_slo_error_budget(service_id, project_root=root, db_path=resolved_db)
        if slo_budget.get("budget_exhausted"):
            budget_exhausted = True
            score += 25
            factors.append({
                "factor": "error_budget_exhausted",
                "points": 25,
                "detail": f"Error budget burned {slo_budget['burn_pct']}% (>= freeze threshold).",
            })

    # Factor 6: Safety-Net Deficit (Missing Rollback or Failed/Pending ORR)
    if target_env == "prod":
        if not effective_rb:
            score += 20
            factors.append({"factor": "missing_rollback_plan", "points": 20, "detail": "No rollback plan documented for production change."})
        if svc_row and orr_status != "passed":
            score += 15
            factors.append({"factor": "orr_not_passed", "points": 15, "detail": f"Service ORR status is '{orr_status}' (stage='{stage}')."})

    score = min(100, score)
    if score >= 75:
        risk_level = "CRITICAL"
    elif score >= 50:
        risk_level = "HIGH"
    elif score >= 25:
        risk_level = "MEDIUM"
    else:
        risk_level = "LOW"

    if budget_exhausted and target_env == "prod":
        recommended_mode = "RELEASE_FREEZE"
    elif risk_level in ("CRITICAL", "HIGH") or (target_env == "prod" and risk_level == "MEDIUM"):
        recommended_mode = "HITL"
    elif risk_level == "MEDIUM":
        recommended_mode = "HOTL"
    else:
        recommended_mode = "AUTO_ALLOW"

    assessment_id = f"CHG-{uuid.uuid4().hex[:8].upper()}"
    db.run_query(
        """
        INSERT INTO change_assessments (
            assessment_id, service_id, task_id, target_env, risk_score,
            risk_level, recommended_mode, factors_json, changed_files_json, rollback_plan_ref
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            assessment_id,
            service_id,
            task_id,
            target_env,
            score,
            risk_level,
            recommended_mode,
            json.dumps(factors, ensure_ascii=False),
            json.dumps(files, ensure_ascii=False),
            effective_rb,
        ),
        commit=True,
    )

    result = {
        "assessment_id": assessment_id,
        "service_id": service_id,
        "service_registered": bool(svc_row),
        "task_id": task_id,
        "target_env": target_env,
        "risk_score": score,
        "risk_level": risk_level,
        "recommended_mode": recommended_mode,
        "changed_files": files,
        "changed_files_count": len(files),
        "diff_warnings": diff_warnings,
        "blast_radius": blast_list,
        "matched_hotspots": matched_hotspots,
        "rollback_plan_ref": effective_rb,
        "error_budget": slo_budget,
        "factors": factors,
        "required_post_deploy_checks": post_deploy_checks,
    }
    append_audit_event(
        "change_risk_assessed",
        {
            "assessment_id": assessment_id,
            "service_id": service_id,
            "risk_score": score,
            "risk_level": risk_level,
            "recommended_mode": recommended_mode,
        },
        project_root=root,
    )
    return result


def run_pre_deploy_gate(
    services: List[str],
    changed_files: Optional[List[str]] = None,
    base_ref: str = "",
    target_env: str = "prod",
    task_id: str = "",
    rollback_plan_ref: str = "",
    allow_high_risk: bool = False,
    hitl_token: str = "",
    dry_run: bool = False,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Composite Day 1 Pre-Deploy Gate for deploy scripts and CI pipelines.
    Runs bridge warnings + polyrepo-aware 6-factor change assess per service and returns a
    deterministic decision & exit_code (0=allow/dry-run, 2=HITL required, 3=RELEASE_FREEZE).
    """
    from ngpowers.ops.pslc_bridge import get_service_ops_warnings

    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)

    clean_services = [s.strip() for s in services if s and s.strip()]
    if not clean_services:
        return {
            "status": "error",
            "decision": "ERROR",
            "error_code": "validation_failed",
            "exit_code": 1,
            "message": "At least one service is required.",
        }

    assessments: List[Dict[str, Any]] = []
    warnings_by_service: Dict[str, Any] = {}
    highest_score = 0
    has_freeze = False
    has_hitl = False

    for svc in clean_services:
        warn = get_service_ops_warnings(service_id=svc, project_root=root, db_path=resolved_db)
        warnings_by_service[svc] = warn
        res = assess_change_risk(
            service_id=svc,
            changed_files=changed_files,
            base_ref=base_ref,
            target_env=target_env,
            task_id=task_id,
            rollback_plan_ref=rollback_plan_ref,
            project_root=root,
            db_path=resolved_db,
        )
        assessments.append(res)
        highest_score = max(highest_score, int(res.get("risk_score", 0)))
        mode = res.get("recommended_mode", "AUTO_ALLOW")
        if mode == "RELEASE_FREEZE":
            has_freeze = True
        elif mode == "HITL":
            has_hitl = True

    if has_freeze:
        recommended_mode = "RELEASE_FREEZE"
        blocked = not dry_run
        exit_code = 0 if dry_run else 3
        reason = "Error budget exhausted in target environment: hard RELEASE_FREEZE."
    elif has_hitl and hitl_token.strip():
        from ngpowers.core.acp_gate import verify_hitl_token

        target_scope = (
            f"batch:{clean_services[0]}+{len(clean_services) - 1}"
            if len(clean_services) > 1
            else clean_services[0]
        )
        tok_res = verify_hitl_token(
            hitl_token.strip(),
            target_resource=target_scope,
            target_env=target_env,
            consume=not dry_run,
            expected_services=clean_services if len(clean_services) > 1 else None,
            project_root=root,
            db_path=resolved_db,
        )
        if tok_res.get("valid"):
            recommended_mode = "HITL_APPROVED"
            blocked = False
            exit_code = 0
            reason = f"HITL token verified and bound to ({target_scope}, {target_env})."
        else:
            recommended_mode = "HITL"
            blocked = not dry_run
            exit_code = 0 if dry_run else 2
            reason = f"Invalid HITL token: {tok_res.get('message', 'rejected')}."
    elif has_hitl and not allow_high_risk:
        recommended_mode = "HITL"
        blocked = not dry_run
        exit_code = 0 if dry_run else 2
        reason = "HITL approval required; re-run with --hitl-token HITL-... (preferred) or --allow-high-risk after explicit human review."
    elif has_hitl and allow_high_risk:
        recommended_mode = "HITL_OVERRIDDEN"
        blocked = False
        exit_code = 0
        reason = "HITL risk explicitly acknowledged via --allow-high-risk."
    else:
        recommended_mode = "AUTO_ALLOW"
        blocked = False
        exit_code = 0
        reason = "Pre-deploy PSLC risk assessment passed."

    hitl_approved = recommended_mode == "HITL_APPROVED"
    out: Dict[str, Any] = {
        "status": "BLOCKED" if blocked else ("DRY_RUN" if dry_run else "ALLOWED"),
        "blocked": blocked,
        "would_block": has_freeze or (has_hitl and not allow_high_risk and not hitl_approved),
        "exit_code": exit_code,
        "recommended_mode": recommended_mode,
        "reason": reason,
        "highest_risk_score": highest_score,
        "target_env": target_env,
        "dry_run": dry_run,
        "allow_high_risk": allow_high_risk,
        "services": clean_services,
        "ops_warnings": warnings_by_service,
        "assessments": assessments,
    }
    if exit_code in (2, 3):
        out["error_code"] = "gate_blocked"
    return out

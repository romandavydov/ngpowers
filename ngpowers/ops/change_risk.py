#!/usr/bin/env python3
"""
change_risk.py - Day 1 Pre-Deploy Change Risk Assessment & Post-Deploy Verification Gate.
Computes deterministic 6-factor change risk score (service tier, downstream blast radius,
historical incident hotspot overlap, high-risk migration/IaC/auth patterns, ops debt /
error budget exhaustion, and safety-net deficit) and validates post-deploy SLO health.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import uuid
from typing import Any, Dict, List, Optional

from ngpowers.core.config import (
    bootstrap_framework_paths,
    discover_git_repos,
    get_component_scope,
    get_project_root,
    get_target_branch,
    load_config,
    normalize_rel_path,
)
from ngpowers.core.policy_engine import append_audit_event
from ngpowers.ops.service_lifecycle import build_dependency_graph, compute_slo_error_budget
from ngpowers.core.state_db import StateDB, resolve_db_path

bootstrap_framework_paths()

HIGH_RISK_FILE_PATTERNS = (
    re.compile(r"\.sql$", re.IGNORECASE),
    re.compile(r"(^|/)migrations?/", re.IGNORECASE),
    re.compile(r"(dockerfile|docker-compose|compose\.ya?ml|docker-stack|helm|charts/|k8s/|terraform|\.tf$|\.tfvars$|\.service$)", re.IGNORECASE),
    re.compile(r"(auth|security|rbac|acl|payment|billing|ledger)", re.IGNORECASE),
)

TIER_WEIGHTS = {
    "tier0_critical": 25,
    "tier1_high": 15,
    "tier2_standard": 5,
    "tier3_internal": 0,
}


def _git_changed_files_in_repo(repo_dir: str, base_ref: str = "", fallback_branch: str = "") -> tuple:
    """Runs git diff or git status inside a single git repository. Returns (files, warning_msg)."""
    if not os.path.exists(os.path.join(repo_dir, ".git")):
        return [], ""
    try:
        used_base = base_ref
        if used_base:
            cmd = ["git", "diff", "--name-only", f"{used_base}...HEAD"]
            res = subprocess.run(cmd, cwd=repo_dir, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5)
            if res.returncode != 0 and fallback_branch and fallback_branch != used_base:
                used_base = fallback_branch
                res = subprocess.run(
                    ["git", "diff", "--name-only", f"{used_base}...HEAD"],
                    cwd=repo_dir,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=5,
                )
            if res.returncode != 0:
                return [], f"git diff against '{base_ref}' failed in {repo_dir}: {res.stderr.strip()[:120]}"
        else:
            res = subprocess.run(
                ["git", "status", "--porcelain"],
                cwd=repo_dir,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
            )
            if res.returncode != 0:
                return [], ""

        files: List[str] = []
        for ln in res.stdout.splitlines():
            clean = ln.strip()
            if not clean:
                continue
            if not used_base and len(clean) > 3 and clean[2] == " ":
                clean = clean[3:].strip().strip('"')
            files.append(clean.replace("\\", "/"))
        return sorted(set(files)), ""
    except Exception as exc:
        return [], f"git inspection error in {repo_dir}: {exc}"


def _detect_git_changed_files_detailed(
    project_root: str,
    base_ref: str = "",
    service_id: str = "",
) -> tuple:
    """
    Collects changed files across single-repo OR polyrepo workspaces (discover_git_repos + config components).
    Returns (workspace_relative_files, warnings).
    """
    root_abs = os.path.abspath(project_root)
    cfg = load_config(root_abs)
    repos = discover_git_repos(root_abs, cfg)

    if not repos:
        return [], [f"No Git repositories discovered under '{root_abs}'; pass --files explicitly for hotspot/pattern scoring."]

    root_is_git = os.path.exists(os.path.join(root_abs, ".git"))
    selected_repos = repos

    if not root_is_git and service_id:
        scope_rel_paths = [p.replace("\\", "/").strip("/") for p in get_component_scope(service_id, root_abs)]
        scope_abs_paths = [os.path.normcase(os.path.abspath(os.path.join(root_abs, p))) for p in scope_rel_paths]
        matched_repos = []
        for r in repos:
            r_norm = os.path.normcase(os.path.abspath(r["path"]))
            if r.get("component") == service_id:
                matched_repos.append(r)
                continue
            for sa in scope_abs_paths:
                try:
                    common = os.path.commonpath([r_norm, sa])
                    if common in (r_norm, sa):
                        matched_repos.append(r)
                        break
                except ValueError:
                    continue
        if matched_repos:
            selected_repos = matched_repos

    collected: List[str] = []
    warnings: List[str] = []
    root_norm = os.path.normcase(root_abs)

    for r in selected_repos:
        r_path = os.path.abspath(r["path"])
        comp = r.get("component")
        fallback_br = r.get("target_branch") or (get_target_branch(root_abs, component=comp) if comp else "")
        r_files, warn = _git_changed_files_in_repo(r_path, base_ref=base_ref, fallback_branch=fallback_br)
        if warn:
            warnings.append(warn)
        is_same_as_root = os.path.normcase(r_path) == root_norm
        rel_prefix = "" if is_same_as_root else os.path.relpath(r_path, root_abs).replace("\\", "/").strip("/")
        for fp in r_files:
            full_rel = f"{rel_prefix}/{fp}" if rel_prefix else fp
            collected.append(full_rel.replace("\\", "/"))

    return sorted(set(collected)), warnings


def _detect_git_changed_files(project_root: str, base_ref: str = "", service_id: str = "") -> List[str]:
    files, _ = _detect_git_changed_files_detailed(project_root, base_ref=base_ref, service_id=service_id)
    return files


def _match_hotspots(files: List[str], hotspot_set: set) -> List[str]:
    """Matches changed files against historical hotspot paths (both workspace-relative and repo-relative)."""
    if not files or not hotspot_set:
        return []
    matched = []
    for f in files:
        norm = normalize_rel_path(f)
        if norm in hotspot_set:
            matched.append(norm)
            continue
        if "/" in norm and norm.split("/", 1)[1] in hotspot_set:
            matched.append(norm)
            continue
        if any(h.endswith("/" + norm) for h in hotspot_set):
            matched.append(norm)
    return sorted(set(matched))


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
    """Evaluates Day 1 deployment risk (0-100) across 6 deterministic operational factors."""
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    db = StateDB(resolved_db)

    files = [f.replace("\\", "/") for f in (changed_files or [])]
    diff_warnings: List[str] = []
    if not files and base_ref:
        files, diff_warnings = _detect_git_changed_files_detailed(root, base_ref=base_ref, service_id=service_id)

    svc_row = db.run_query(
        "SELECT tier, criticality, rollback_plan_ref, orr_status, lifecycle_stage, slo_json "
        "FROM service_catalog WHERE service_id = ?;",
        (service_id,),
        fetch_all=False,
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
    append_audit_event("change_risk_assessed", {"assessment_id": assessment_id, "service_id": service_id, "risk_score": score, "risk_level": risk_level, "recommended_mode": recommended_mode}, project_root=root)
    return result


def verify_post_deploy(
    service_id: str,
    deployment_id: str = "",
    verify_cmd: str = "",
    log_file: str = "",
    log_text: str = "",
    observed_error_rate_pct: Optional[float] = None,
    observed_p99_ms: Optional[float] = None,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Post-Deploy Verification Gate: validates health command, SLO thresholds, and post-deploy logs."""
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    db = StateDB(resolved_db)

    svc_row = db.run_query("SELECT slo_json, rollback_plan_ref FROM service_catalog WHERE service_id = ?;", (service_id,), fetch_all=False)
    slo = json.loads(svc_row[0] or "{}") if svc_row else {}
    rb_ref = (svc_row[1] or "") if svc_row else ""

    violations: List[str] = []
    cmd_output = ""

    if verify_cmd.strip():
        from ngpowers.events.config import _split_argv

        argv, parse_err = _split_argv(verify_cmd)
        if not parse_err and argv:
            proc = subprocess.run(
                argv,
                shell=False,
                cwd=root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
        else:
            proc = subprocess.run(
                verify_cmd,
                shell=True,
                cwd=root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
        cmd_output = (proc.stdout + "\n" + proc.stderr).strip()[:300]
        if proc.returncode != 0:
            violations.append(f"Health/smoke verify command failed (rc={proc.returncode}).")

    if observed_error_rate_pct is not None and "error_rate_pct" in slo:
        limit = float(slo["error_rate_pct"])
        if float(observed_error_rate_pct) > limit:
            violations.append(f"Observed error_rate_pct={observed_error_rate_pct}% exceeds SLO limit {limit}%.")

    if observed_p99_ms is not None and "latency_p99_ms" in slo:
        limit = float(slo["latency_p99_ms"])
        if float(observed_p99_ms) > limit:
            violations.append(f"Observed latency_p99_ms={observed_p99_ms}ms exceeds SLO limit {limit}ms.")

    raw_logs = log_text
    if log_file:
        if not os.path.isfile(log_file):
            try:
                from ngpowers.core.telemetry_remote import set_last_cli_error_code
                set_last_cli_error_code("file_not_found")
            except Exception:
                pass
            return {
                "service_id": service_id,
                "deployment_id": deployment_id,
                "status": "ERROR",
                "error_code": "file_not_found",
                "passed": False,
                "message": f"Log file not found: {log_file}",
                "violations": [f"Log file not found: {log_file}"],
                "verify_output": cmd_output,
                "triage_digest": None,
                "recommended_rollback": rb_ref,
            }
        with open(log_file, "r", encoding="utf-8", errors="ignore") as f:
            raw_logs = f.read()

    triage_digest = None
    if raw_logs.strip():
        from ngpowers.ops.ops_triage import compress_ops_context
        triage_digest = compress_ops_context(raw_logs, service_id=service_id, project_root=root, db_path=resolved_db)
        if triage_digest.get("error_count", 0) > 0:
            violations.append(f"Post-deploy logs contain {triage_digest['error_count']} error event(s).")

    passed = len(violations) == 0
    if deployment_id:
        db.run_query(
            "UPDATE deployments SET status = ? WHERE deployment_id = ?;",
            ("succeeded" if passed else "degraded", deployment_id),
            commit=True,
        )

    res = {
        "service_id": service_id,
        "deployment_id": deployment_id,
        "status": "HEALTHY" if passed else "DEGRADED",
        "passed": passed,
        "violations": violations,
        "verify_output": cmd_output,
        "triage_digest": triage_digest,
        "recommended_rollback": (
            f"ngpowers runbook exec --id base-release-rollback --service {service_id} --env prod --dry-run --json"
            if not passed
            else ""
        ),
        "rollback_plan_ref": rb_ref,
    }
    append_audit_event("post_deploy_verified", {"service_id": service_id, "deployment_id": deployment_id, "passed": passed}, project_root=root)
    return res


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
        return {"status": "error", "decision": "ERROR", "exit_code": 1, "message": "At least one service is required."}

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

        tok_res = verify_hitl_token(
            hitl_token.strip(),
            target_resource=clean_services[0],
            target_env=target_env,
            consume=not dry_run,
            project_root=root,
            db_path=resolved_db,
        )
        if tok_res.get("valid"):
            recommended_mode = "HITL_APPROVED"
            blocked = False
            exit_code = 0
            reason = f"HITL token verified and bound to ({clean_services[0]}, {target_env})."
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

    return {
        "status": "BLOCKED" if blocked else ("DRY_RUN" if dry_run else "ALLOWED"),
        "blocked": blocked,
        "would_block": has_freeze or (has_hitl and not allow_high_risk),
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


def run_post_deploy_gate(
    service_id: str,
    target_env: str = "prod",
    task_id: str = "",
    commit_sha: str = "",
    changed_files: Optional[List[str]] = None,
    base_ref: str = "",
    verify_cmd: str = "",
    connector_name: str = "",
    log_file: str = "",
    observed_error_rate_pct: Optional[float] = None,
    observed_p99_ms: Optional[float] = None,
    publish_readiness: bool = True,
    emit_verdict_path: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Composite Day 1 Post-Deploy Gate:
    record-deploy -> (optional connector log fetch) -> verify-deploy -> publish-readiness (ChangePassport).
    Marks deployment 'degraded' and returns passed=False if verification fails.
    """
    from ngpowers.core.config import resolve_runtime_mode
    from ngpowers.ops.metrics_exporter import record_deployment
    from ngpowers.ops.pslc_bridge import publish_ops_readiness
    from ngpowers.ops.release_verdict import build_release_verdict

    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)

    dep = record_deployment(
        service_id=service_id,
        task_id=task_id,
        environment=target_env,
        status="succeeded",
        commit_sha=commit_sha,
        project_root=root,
        db_path=resolved_db,
    )

    connector_log_text = ""
    connector_hints: Dict[str, Any] = {}
    if connector_name and not log_file:
        from ngpowers.ops.ops_triage import _collect_connector_context
        connector_log_text, connector_hints = _collect_connector_context(service_id, connector_name, root)

    ver = verify_post_deploy(
        service_id=service_id,
        deployment_id=dep["deployment_id"],
        verify_cmd=verify_cmd,
        log_file=log_file,
        log_text=connector_log_text,
        observed_error_rate_pct=observed_error_rate_pct,
        observed_p99_ms=observed_p99_ms,
        project_root=root,
        db_path=resolved_db,
    )

    readiness_pkg = None
    if ver.get("passed") and publish_readiness:
        files = [f.replace("\\", "/") for f in (changed_files or [])]
        if not files and base_ref:
            files = _detect_git_changed_files(root, base_ref=base_ref, service_id=service_id)
        readiness_pkg = publish_ops_readiness(
            task_id=task_id or dep["deployment_id"],
            service_id=service_id,
            commit_sha=commit_sha,
            changed_files=files,
            project_root=root,
            db_path=resolved_db,
        )

    out: Dict[str, Any] = {
        "service_id": service_id,
        "target_env": target_env,
        "status": ver["status"],
        "passed": ver["passed"],
        "deployment": dep,
        "verification": ver,
        "readiness_package": readiness_pkg,
    }
    if connector_hints:
        out["connector_hints"] = connector_hints
    if emit_verdict_path:
        eff_status = "succeeded" if ver.get("passed") else "failed"
        violations = list(ver.get("violations") or [])
        err_sum = (
            {"stage": "post_deploy", "code": "verify_failed", "top_errors": [str(v)[:200] for v in violations[:3]]}
            if violations
            else None
        )
        verdict = build_release_verdict(
            service=service_id,
            env=target_env,
            provider="manual",
            run_id=dep.get("deployment_id", ""),
            status=eff_status,
            trigger_type="promote",
            commit_sha=commit_sha,
            task_ids=[task_id] if task_id else [],
            rollout_verified=bool(ver.get("passed")),
            verify_method="healthz" if verify_cmd else "passive_smoke",
            runtime_mode=resolve_runtime_mode(root, env=target_env) or None,
            error_summary=err_sum,
        )
        out_path = emit_verdict_path if os.path.isabs(emit_verdict_path) else os.path.join(root, emit_verdict_path)
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as vf:
            json.dump(verdict, vf, indent=2, ensure_ascii=False)
        out["verdict_file"] = out_path
        out["release_verdict"] = verdict
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Day 1 Change Risk Assessment & Post-Deploy Verify")
    parser.add_argument("action", choices=["assess", "verify-deploy", "pre-deploy", "post-deploy"])
    parser.add_argument("--service", default="", help="Target service ID")
    parser.add_argument("--services", nargs="*", default=[], help="Multiple target service IDs (for pre-deploy)")
    parser.add_argument("--base", default="", help="Git base ref for changed files diff")
    parser.add_argument("--files", nargs="*", default=[], help="Explicit list of changed files")
    parser.add_argument("--env", default="prod", help="Target environment (local|stage|prod)")
    parser.add_argument("--task", default="", help="Associated PDLC Task ID")
    parser.add_argument("--commit", default="", help="Release commit SHA for post-deploy readiness")
    parser.add_argument("--rollback", default="", help="Rollback plan reference")
    parser.add_argument("--deployment-id", default="", help="Deployment ID for verify-deploy")
    parser.add_argument("--verify-cmd", default="", help="Health/smoke verification shell command")
    parser.add_argument("--connector", default="", help="Read-only local context connector name for post-deploy log fetch")
    parser.add_argument("--log-file", default="", help="Post-deploy log file")
    parser.add_argument("--observed-error-rate", type=float, default=None, help="Observed error rate (%%)")
    parser.add_argument("--observed-p99-ms", type=float, default=None, help="Observed p99 latency (ms)")
    parser.add_argument("--allow-high-risk", action="store_true", help="Acknowledge HITL risk in pre-deploy gate")
    parser.add_argument("--hitl-token", default="", help="Approved single-use HITL-* token for pre-deploy gate")
    parser.add_argument("--emit-verdict", default="", help="Write ReleaseVerdict v1 JSON artifact on post-deploy")
    parser.add_argument("--dry-run", action="store_true", help="Evaluate pre-deploy risk without blocking exit code")
    parser.add_argument("--no-publish-readiness", action="store_true", help="Skip ChangePassport publish in post-deploy")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    if args.action == "pre-deploy":
        svc_list = list(args.services or [])
        if args.service and args.service not in svc_list:
            svc_list.insert(0, args.service)
        if not svc_list:
            parser.error("pre-deploy requires --service or --services")
        res = run_pre_deploy_gate(
            services=svc_list,
            changed_files=args.files,
            base_ref=args.base,
            target_env=args.env,
            task_id=args.task,
            rollback_plan_ref=args.rollback,
            allow_high_risk=args.allow_high_risk,
            hitl_token=args.hitl_token,
            dry_run=args.dry_run,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        sys.exit(int(res.get("exit_code", 0)))

    if not args.service:
        parser.error(f"{args.action} requires --service")

    if args.action == "assess":
        res = assess_change_risk(
            service_id=args.service,
            changed_files=args.files,
            base_ref=args.base,
            target_env=args.env,
            task_id=args.task,
            rollback_plan_ref=args.rollback,
        )
    elif args.action == "post-deploy":
        res = run_post_deploy_gate(
            service_id=args.service,
            target_env=args.env,
            task_id=args.task,
            commit_sha=args.commit,
            changed_files=args.files,
            base_ref=args.base,
            verify_cmd=args.verify_cmd,
            connector_name=args.connector,
            log_file=args.log_file,
            observed_error_rate_pct=args.observed_error_rate,
            observed_p99_ms=args.observed_p99_ms,
            publish_readiness=not args.no_publish_readiness,
            emit_verdict_path=args.emit_verdict,
        )
    else:
        res = verify_post_deploy(
            service_id=args.service,
            deployment_id=args.deployment_id,
            verify_cmd=args.verify_cmd,
            log_file=args.log_file,
            observed_error_rate_pct=args.observed_error_rate,
            observed_p99_ms=args.observed_p99_ms,
        )

    print(json.dumps(res, indent=2, ensure_ascii=False))
    if res.get("passed") is False or res.get("recommended_mode") == "RELEASE_FREEZE":
        sys.exit(1)


if __name__ == "__main__":
    main()

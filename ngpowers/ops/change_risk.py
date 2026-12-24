#!/usr/bin/env python3
"""
change_risk.py - Thin facade & CLI for Day 1 Change Risk Assessment & Post-Deploy Verification.
Delegates git diff/hotspot helpers to change_risk_git and scoring/pre-deploy gate to change_risk_scoring.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from typing import Any, Dict, List, Optional

from ngpowers.core.config import bootstrap_framework_paths, get_project_root
from ngpowers.core.policy_engine import append_audit_event
from ngpowers.core.state_db import StateDB, resolve_db_path
from ngpowers.ops.change_risk_git import (
    HIGH_RISK_FILE_PATTERNS,
    TIER_WEIGHTS,
    _detect_git_changed_files,
    _detect_git_changed_files_detailed,
    _git_changed_files_in_repo,
    _match_hotspots,
)
from ngpowers.ops.change_risk_scoring import assess_change_risk, run_pre_deploy_gate

bootstrap_framework_paths()

__all__ = [
    "HIGH_RISK_FILE_PATTERNS",
    "TIER_WEIGHTS",
    "_detect_git_changed_files",
    "_detect_git_changed_files_detailed",
    "_git_changed_files_in_repo",
    "_match_hotspots",
    "assess_change_risk",
    "main",
    "run_post_deploy_gate",
    "run_pre_deploy_gate",
    "verify_post_deploy",
]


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
    target_env: str = "prod",
) -> Dict[str, Any]:
    """Post-Deploy Verification Gate: validates health command, SLO thresholds, and post-deploy logs."""
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    db = StateDB(resolved_db)

    svc_row = db.run_query(
        "SELECT slo_json, rollback_plan_ref FROM service_catalog WHERE service_id = ?;",
        (service_id,),
        fetch_all=False,
    )
    slo = json.loads(svc_row[0] or "{}") if svc_row else {}
    rb_ref = (svc_row[1] or "") if svc_row else ""

    violations: List[str] = []
    slo_warnings: List[str] = []
    verify_error_code = ""
    cmd_output = ""

    if verify_cmd.strip():
        from ngpowers.events.config import _split_argv

        argv, parse_err = _split_argv(verify_cmd)
        if not parse_err and argv:
            try:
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
                cmd_output = (proc.stdout + "\n" + proc.stderr).strip()[:300]
                if proc.returncode != 0:
                    verify_error_code = verify_error_code or "verify_failed"
                    violations.append(f"Health/smoke verify command failed (rc={proc.returncode}).")
            except subprocess.TimeoutExpired as exc:
                verify_error_code = "operation_timeout"
                violations.append(f"Health/smoke verify command execution error: {exc}")
            except OSError as exc:
                verify_error_code = verify_error_code or "verify_failed"
                violations.append(f"Health/smoke verify command execution error: {exc}")
        else:
            verify_error_code = "validation_failed"
            violations.append(f"Invalid verify command (shell=False enforced): {parse_err or 'empty argv'}")
            try:
                from ngpowers.core.telemetry_remote import set_last_cli_error_code

                set_last_cli_error_code("validation_failed")
            except Exception:
                pass

    if observed_error_rate_pct is not None:
        if "error_rate_pct" in slo:
            limit = float(slo["error_rate_pct"])
            if float(observed_error_rate_pct) > limit:
                violations.append(f"Observed error_rate_pct={observed_error_rate_pct}% exceeds SLO limit {limit}%.")
        else:
            slo_warnings.append("Service has no slo.error_rate_pct in service_catalog; error rate threshold check skipped.")

    if observed_p99_ms is not None:
        if "latency_p99_ms" in slo:
            limit = float(slo["latency_p99_ms"])
            if float(observed_p99_ms) > limit:
                violations.append(f"Observed latency_p99_ms={observed_p99_ms}ms exceeds SLO limit {limit}ms.")
        else:
            slo_warnings.append("Service has no slo.latency_p99_ms in service_catalog; p99 latency threshold check skipped.")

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

    res: Dict[str, Any] = {
        "service_id": service_id,
        "deployment_id": deployment_id,
        "status": "HEALTHY" if passed else "DEGRADED",
        "passed": passed,
        "violations": violations,
        "warnings": slo_warnings,
        "verify_output": cmd_output,
        "triage_digest": triage_digest,
        "recommended_rollback": (
            f"ngpowers runbook exec --id base-release-rollback --service {service_id} --env {target_env} --dry-run --json"
            if not passed
            else ""
        ),
        "rollback_plan_ref": rb_ref,
    }
    if not passed:
        err_code = verify_error_code or "verify_failed"
        res["error_code"] = err_code
        try:
            from ngpowers.core.telemetry_remote import set_last_cli_error_code

            set_last_cli_error_code(err_code)
        except Exception:
            pass
    append_audit_event("post_deploy_verified", {"service_id": service_id, "deployment_id": deployment_id, "passed": passed}, project_root=root)
    return res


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
        target_env=target_env,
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
        rc = int(res.get("exit_code", 0))
        if rc != 0 and res.get("error_code"):
            try:
                from ngpowers.core.telemetry_remote import set_last_cli_error_code

                set_last_cli_error_code(str(res["error_code"]))
            except Exception:
                pass
        sys.exit(rc)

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
            target_env=args.env,
        )

    print(json.dumps(res, indent=2, ensure_ascii=False))
    if res.get("passed") is False or res.get("recommended_mode") == "RELEASE_FREEZE":
        err_code = str(res.get("error_code") or "")
        if not err_code:
            err_code = "gate_blocked" if res.get("recommended_mode") == "RELEASE_FREEZE" else "verify_failed"
        try:
            from ngpowers.core.telemetry_remote import set_last_cli_error_code

            set_last_cli_error_code(err_code)
        except Exception:
            pass
        sys.exit(1)


if __name__ == "__main__":
    main()

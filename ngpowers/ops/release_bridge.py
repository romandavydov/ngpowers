#!/usr/bin/env python3
"""
release_bridge.py - Thin stable facade & CLI for the CI/CD-agnostic Release Bridge (`ngpowers release`).
Delegates watching/triage to release_watch, single-service actions to release_actions,
and coordinated release-train batches to release_batch.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Callable, Dict, Optional

from ngpowers.core.config import (
    bootstrap_framework_paths,
    get_project_root,
    get_pslc_ci_config,
    get_pslc_config,
    resolve_runtime_mode,
)
from ngpowers.ops.deployments_repo import ingest_release_verdict
from ngpowers.ops.release_actions import _execute_release_action, promote_release, rollback_release
from ngpowers.ops.release_batch import promote_batch_release
from ngpowers.ops.release_providers import (
    ReleaseProvider,
    ReleaseProviderError,
    VALID_BATCH_MODES,
    normalize_provider_name,
    validate_ci_config,
)
from ngpowers.ops.release_verdict import summarize_verdict_for_llm
from ngpowers.ops.release_watch import (
    _consume_hitl_token,
    _is_valid_run_ref,
    _load_provider,
    triage_ci_logs,
    watch_release,
)

bootstrap_framework_paths()

__all__ = [
    "VALID_BATCH_MODES",
    "_consume_hitl_token",
    "_execute_release_action",
    "_is_valid_run_ref",
    "_load_provider",
    "main",
    "promote_batch_release",
    "promote_release",
    "release_doctor",
    "release_ingest_file",
    "release_status",
    "rollback_release",
    "triage_ci_logs",
    "watch_release",
]


def release_status(
    *,
    service: str,
    env: str = "prod",
    run_id: str = "",
    provider_override: str = "",
    project_root: Optional[str] = None,
    provider_factory: Optional[Callable[..., ReleaseProvider]] = None,
) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    provider, _ = _load_provider(provider_override, project_root=root, provider_factory=provider_factory)
    st = provider.get_status(service=service, env=env, run_id=run_id)
    return {
        "provider": st.provider,
        "service": service,
        "env": env,
        "run_id": st.updated_run_id or st.run_id,
        "state": st.state,
        "is_terminal": st.is_terminal,
        "raw_status": st.raw_status,
        "pipeline_url": st.pipeline_url,
        "job_url": st.job_url,
        "ci_approver": st.ci_approver,
        "error_message": st.error_message,
    }


def release_doctor(
    *,
    provider_override: str = "",
    check_remote: bool = False,
    project_root: Optional[str] = None,
    provider_factory: Optional[Callable[..., ReleaseProvider]] = None,
) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    pslc_cfg = get_pslc_config(root) or {}
    ci_cfg = get_pslc_ci_config(root)
    val = validate_ci_config(ci_cfg)
    envs_cfg = pslc_cfg.get("environments") if isinstance(pslc_cfg.get("environments"), dict) else {}
    env_modes = {k: resolve_runtime_mode(root, env=k) for k in sorted(envs_cfg.keys() or ("local", "stage", "prod"))}

    report: Dict[str, Any] = {
        "valid": val["valid"],
        "provider": normalize_provider_name(provider_override or val.get("provider") or ""),
        "batch_mode": str(ci_cfg.get("batch_mode") or "per_service"),
        "batch_service": str(ci_cfg.get("batch_service") or ""),
        "errors": list(val["errors"]),
        "warnings": list(val["warnings"]),
        "environment_runtime_modes": env_modes,
        "credentials": {},
    }
    if val["valid"] and report["provider"]:
        try:
            provider, _ = _load_provider(provider_override, project_root=root, provider_factory=provider_factory)
            resolve_ref_fn = getattr(provider, "resolve_default_ref", None)
            if callable(resolve_ref_fn):
                report["default_ref"] = resolve_ref_fn("")
            report["credentials"] = provider.credential_env_report()
            if check_remote:
                cred_res = provider.check_credentials()
                report["remote_check"] = {
                    "ok": cred_res.ok,
                    "message": cred_res.message,
                    "scopes": list(cred_res.scopes),
                    "warnings": list(cred_res.warnings),
                    "capabilities": dict(getattr(cred_res, "capabilities", None) or {}),
                }
                report["warnings"].extend(cred_res.warnings)
        except ReleaseProviderError as exc:
            report["errors"].append(str(exc))
            report["valid"] = False
    return report


def release_ingest_file(
    file_path: str,
    *,
    source: str = "local_file",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    abs_p = file_path if os.path.isabs(file_path) else os.path.join(root, file_path)
    if not os.path.isfile(abs_p):
        return {"status": "error", "error_code": "file_not_found", "message": f"Verdict file not found: {file_path}"}
    try:
        with open(abs_p, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        return {"status": "error", "error_code": "release_verdict_invalid", "message": f"Failed to parse verdict JSON: {exc}"}
    res = ingest_release_verdict(data, source=source, project_root=root, db_path=db_path)
    if res.get("status") == "ingested":
        res["verdict"] = summarize_verdict_for_llm(res["verdict"])
    return res


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers CI/CD-Agnostic Release Bridge")
    sub = parser.add_subparsers(dest="action", required=True)

    p_doc = sub.add_parser("doctor", help="Validate pslc.ci config, env vars, and runtime modes")
    p_doc.add_argument("--provider", default="", help="Override configured provider")
    p_doc.add_argument("--check-remote", action="store_true", help="Verify scoped token against remote CI API")
    p_doc.add_argument("--json", action="store_true", help="Output JSON")

    p_st = sub.add_parser("status", help="Inspect external CI release status")
    p_st.add_argument("--service", required=True)
    p_st.add_argument("--env", default="prod")
    p_st.add_argument("--run", default="", dest="run_id")
    p_st.add_argument("--provider", default="")
    p_st.add_argument("--json", action="store_true")

    p_pr = sub.add_parser("promote", help="Trigger an immutable artifact promotion in CI")
    p_pr.add_argument("--service", default="", help="Single target service ID")
    p_pr.add_argument("--services", nargs="*", default=[], help="Multiple service IDs for batch release-train promotion")
    p_pr.add_argument("--orchestrator", default="", help="CI orchestrator service key for single_pipeline batch mode")
    p_pr.add_argument(
        "--batch-mode",
        default="",
        choices=["", "per_service", "single_pipeline"],
        help="Override pslc.ci.batch_mode for batch promotion",
    )
    p_pr.add_argument("--env", default="prod")
    p_pr.add_argument("--sha", default="")
    p_pr.add_argument("--digest", default="")
    p_pr.add_argument("--tag", default="", dest="release_tag")
    p_pr.add_argument("--ref", default="")
    p_pr.add_argument("--task", default="")
    p_pr.add_argument("--rollback", default="", help="Rollback plan ref")
    p_pr.add_argument("--base", default="", help="Git base ref for pre-deploy changed-files risk scoring")
    p_pr.add_argument("--files", nargs="*", default=[], help="Explicit changed files for pre-deploy risk scoring")
    p_pr.add_argument("--hitl-token", default="")
    p_pr.add_argument("--provider", default="")
    p_pr.add_argument("--wait", action="store_true")
    p_pr.add_argument("--timeout", type=int, default=None)
    p_pr.add_argument("--json", action="store_true")

    p_wt = sub.add_parser("watch", help="Blockingly poll CI run (0 LLM tokens) and auto-ingest verdict")
    p_wt.add_argument("--service", required=True)
    p_wt.add_argument("--env", default="prod")
    p_wt.add_argument("--run", required=True, dest="run_id")
    p_wt.add_argument("--timeout", type=int, default=None)
    p_wt.add_argument("--provider", default="")
    p_wt.add_argument("--task", default="")
    p_wt.add_argument("--json", action="store_true")

    p_rb = sub.add_parser("rollback", help="Trigger deterministic rollback in CI")
    p_rb.add_argument("--service", required=True)
    p_rb.add_argument("--env", default="prod")
    p_rb.add_argument("--to", default="", dest="to_ref")
    p_rb.add_argument("--ref", default="", help="Git branch/ref override for CI rollback trigger")
    p_rb.add_argument("--task", default="")
    p_rb.add_argument("--hitl-token", default="")
    p_rb.add_argument("--provider", default="")
    p_rb.add_argument("--wait", action="store_true")
    p_rb.add_argument("--timeout", type=int, default=None)
    p_rb.add_argument("--json", action="store_true")

    p_in = sub.add_parser("ingest", help="Validate and ingest a ReleaseVerdict v1 JSON file")
    p_in.add_argument("--file", required=True)
    p_in.add_argument("--source", default="local_file", choices=["local_file", "ci_api"])
    p_in.add_argument("--json", action="store_true")

    args = parser.parse_args()
    try:
        if args.action == "doctor":
            res = release_doctor(provider_override=args.provider, check_remote=args.check_remote)
            rc = 0 if res.get("valid") else 1
        elif args.action == "status":
            res = release_status(service=args.service, env=args.env, run_id=args.run_id, provider_override=args.provider)
            rc = 0
        elif args.action == "promote":
            if args.service and args.services:
                parser.error(
                    "Cannot combine --service and --services. Use --service for single-service promote, "
                    "or --services (with optional --orchestrator / pslc.ci.batch_service) for batch promote."
                )
            if args.services:
                eff_mode = args.batch_mode or ("single_pipeline" if args.orchestrator else "")
                res, rc = promote_batch_release(
                    services=list(args.services),
                    env=args.env,
                    sha=args.sha,
                    digest=args.digest,
                    release_tag=args.release_tag,
                    ref=args.ref,
                    task_id=args.task,
                    rollback_plan=args.rollback,
                    base_ref=args.base,
                    changed_files=args.files,
                    hitl_token=args.hitl_token,
                    provider_override=args.provider,
                    orchestrator=args.orchestrator,
                    batch_mode=eff_mode,
                    wait=args.wait,
                    timeout_sec=args.timeout,
                )
            elif args.service and (args.orchestrator or args.batch_mode == "single_pipeline"):
                res, rc = promote_batch_release(
                    services=[args.service],
                    env=args.env,
                    sha=args.sha,
                    digest=args.digest,
                    release_tag=args.release_tag,
                    ref=args.ref,
                    task_id=args.task,
                    rollback_plan=args.rollback,
                    base_ref=args.base,
                    changed_files=args.files,
                    hitl_token=args.hitl_token,
                    provider_override=args.provider,
                    orchestrator=args.orchestrator,
                    batch_mode="single_pipeline",
                    wait=args.wait,
                    timeout_sec=args.timeout,
                )
            elif args.service:
                res, rc = promote_release(
                    service=args.service,
                    env=args.env,
                    sha=args.sha,
                    digest=args.digest,
                    release_tag=args.release_tag,
                    ref=args.ref,
                    task_id=args.task,
                    rollback_plan=args.rollback,
                    base_ref=args.base,
                    changed_files=args.files,
                    hitl_token=args.hitl_token,
                    provider_override=args.provider,
                    wait=args.wait,
                    timeout_sec=args.timeout,
                )
            else:
                parser.error("promote requires --service or --services")
        elif args.action == "watch":
            res = watch_release(
                service=args.service,
                env=args.env,
                run_id=args.run_id,
                timeout_sec=args.timeout,
                provider_override=args.provider,
                task_id=args.task,
            )
            rc = 0 if res.get("status") == "succeeded" else 1
        elif args.action == "rollback":
            res, rc = rollback_release(
                service=args.service,
                env=args.env,
                to_ref=args.to_ref,
                ref=args.ref,
                task_id=args.task,
                hitl_token=args.hitl_token,
                provider_override=args.provider,
                wait=args.wait,
                timeout_sec=args.timeout,
            )
        else:
            res = release_ingest_file(args.file, source=args.source)
            rc = 0 if res.get("status") == "ingested" else 1
    except ReleaseProviderError as exc:
        res = {"status": "error", "error_code": exc.error_code, "message": str(exc)}
        rc = 1

    if rc != 0 and isinstance(res, dict) and res.get("error_code"):
        try:
            from ngpowers.core.telemetry_remote import set_last_cli_error_code

            set_last_cli_error_code(str(res["error_code"]))
        except Exception:
            pass
    print(json.dumps(res, indent=2, ensure_ascii=False))
    sys.exit(rc)


if __name__ == "__main__":
    main()

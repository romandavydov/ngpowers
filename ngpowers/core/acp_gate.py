#!/usr/bin/env python3
"""
acp_gate.py - Thin stable facade & CLI for Agent Control Plane (ACP).
Delegates pure policy/argv logic to acp_policy and SQLite state operations to acp_store.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from typing import Any, Dict, Optional

from ngpowers.core.acp_policy import (
    AUTONOMY_RANK,
    DEFAULT_ACTION_RISK,
    _AGENT_APPROVER_NAMES,
    _SHELL_OPERATOR_TOKENS,
    _UNQUOTED_SHELL_META_RE,
    _fmt_dt,
    _normalize_kill_scope,
    _parse_verify_argv,
    _required_autonomy,
    _utc_now,
    extract_target_env_from_args,
    is_disallowed_approver,
    is_mutating_script_call,
    parse_safe_argv,
)
from ngpowers.core.acp_store import (
    _log_acp,
    _parse_dt,
    _resolve_service_tier,
    approve_hitl_token,
    evaluate_acp_action,
    get_acp_status,
    is_kill_switch_active,
    record_rollback_status,
    restore_kill_switch,
    revoke_kill_switch,
    verify_hitl_token,
)
from ngpowers.core.config import bootstrap_framework_paths, get_project_root
from ngpowers.core.execution_backend import GuardrailsMiddleware
from ngpowers.core.policy_engine import append_audit_event
from ngpowers.core.state_db import StateDB, resolve_db_path

bootstrap_framework_paths()

__all__ = [
    "AUTONOMY_RANK",
    "DEFAULT_ACTION_RISK",
    "_AGENT_APPROVER_NAMES",
    "_SHELL_OPERATOR_TOKENS",
    "_UNQUOTED_SHELL_META_RE",
    "_fmt_dt",
    "_log_acp",
    "_normalize_kill_scope",
    "_parse_dt",
    "_parse_verify_argv",
    "_required_autonomy",
    "_resolve_service_tier",
    "_utc_now",
    "approve_hitl_token",
    "evaluate_acp_action",
    "extract_target_env_from_args",
    "get_acp_status",
    "is_disallowed_approver",
    "is_kill_switch_active",
    "is_mutating_script_call",
    "main",
    "parse_safe_argv",
    "post_action_verify",
    "record_rollback_status",
    "restore_kill_switch",
    "revoke_kill_switch",
    "verify_hitl_token",
]


def post_action_verify(
    action_id: str,
    verify_cmd: Optional[str] = None,
    passed: Optional[bool] = None,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    output = ""
    ok = passed if passed is not None else True
    if verify_cmd:
        argv, parse_err = _parse_verify_argv(verify_cmd)
        if parse_err or not argv:
            ok = False
            output = (parse_err or "Invalid verify command.")[:400]
        elif os.name == "nt" and argv[0].lower() == "echo" and shutil.which(argv[0]) is None:
            # Windows has no standalone `echo` binary; handle it in-process without invoking cmd.exe.
            ok = True
            output = " ".join(argv[1:])[:400]
        else:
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
                ok = proc.returncode == 0
                output = (proc.stdout + "\n" + proc.stderr).strip()[:400]
            except (OSError, subprocess.TimeoutExpired) as exc:
                ok = False
                output = str(exc)[:400]

    if output:
        output = GuardrailsMiddleware(root).redact_text(output)[:400]

    v_status = "verified_ok" if ok else "verified_failed"
    with StateDB(resolve_db_path(db_path, project_root=root)) as db:
        db.run_query(
            "UPDATE acp_audit_log SET post_verify_status = ? WHERE action_id = ?;",
            (v_status, action_id),
            commit=True,
        )
    res: Dict[str, Any] = {"action_id": action_id, "post_verify_status": v_status, "passed": ok, "output": output}
    append_audit_event("acp_post_verify", res, project_root=root)
    return res


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Agent Control Plane (ACP) Gate")
    parser.add_argument("action", choices=["check", "approve", "verify", "revoke", "restore", "status"])
    parser.add_argument("--actor", default="agent", help="Actor role")
    parser.add_argument("--op", default="read", help="Requested operation (e.g. restart_service, read, migrate)")
    parser.add_argument("--resource", default="service", help="Target resource")
    parser.add_argument("--env", default="local", help="Environment (local|stage|prod)")
    parser.add_argument("--reversibility", choices=["reversible", "irreversible"], default="reversible")
    parser.add_argument("--rollback-plan", default="", help="Documented rollback plan")
    parser.add_argument("--reasoning", default="", help="Short reasoning summary for ACP audit")
    parser.add_argument("--token", default="", help="HITL token for approve")
    parser.add_argument("--approver", default="", help="Approver identity (required for approve/restore)")
    parser.add_argument("--action-id", default="", help="Action ID for verify")
    parser.add_argument("--verify-cmd", default="", help="Command for post-action verification")
    parser.add_argument("--scope", default="global", help="Kill-switch scope")
    parser.add_argument("--reason", default="", help="Reason for kill-switch revoke")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    if args.action == "check":
        res = evaluate_acp_action(
            args.actor,
            args.op,
            args.resource,
            args.env,
            reversibility=args.reversibility,
            rollback_plan=args.rollback_plan,
            reasoning_summary=args.reasoning,
        )
    elif args.action == "approve":
        res = approve_hitl_token(args.token, args.approver, rollback_plan=args.rollback_plan)
    elif args.action == "verify":
        res = post_action_verify(args.action_id, verify_cmd=args.verify_cmd or None)
    elif args.action == "revoke":
        res = revoke_kill_switch(args.scope, args.reason or "Manual emergency revoke", args.approver or "human")
    elif args.action == "restore":
        res = restore_kill_switch(args.scope, restored_by=args.approver)
    else:
        res = get_acp_status()

    print(json.dumps(res, indent=2, ensure_ascii=False))
    if res.get("decision") == "DENY" or res.get("status") == "error" or res.get("passed") is False:
        sys.exit(1)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
runbook_engine.py - Thin stable facade & CLI for Executable YAML Runbook Engine.
Delegates catalog/AST/lifecycle helpers to runbook_store and graph execution to runbook_runner.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from ngpowers.core.config import bootstrap_framework_paths
from ngpowers.ops.runbook_runner import execute_runbook
from ngpowers.ops.runbook_store import (
    _CMP_OPS,
    _check_canary_demotion,
    _eval_ast_node,
    _find_runbook_file,
    _get_protected_processes,
    _is_readonly_runbook,
    _run_shell_cmd,
    approve_dynamic_runbook,
    eval_safe_condition,
    list_runbooks,
    propose_dynamic_runbook,
)

bootstrap_framework_paths()

RUNBOOK_FAILURE_STATUSES = (
    "error",
    "FAILED",
    "BLOCKED_PROTECTED_PROCESS",
    "BLOCKED_CANDIDATE",
    "INVALID_HITL_TOKEN",
    "DENY",
    "INVALID_COMMAND",
    "INVALID_EXPR",
)


def _set_runbook_cli_error(status: str, trace: Any = None) -> None:
    effective = status
    if status == "FAILED" and isinstance(trace, list) and trace:
        last_status = str(trace[-1].get("status", "") or "") if isinstance(trace[-1], dict) else ""
        if last_status in ("DENY", "INVALID_COMMAND", "INVALID_EXPR"):
            effective = last_status
    if effective in ("BLOCKED_PROTECTED_PROCESS", "BLOCKED_CANDIDATE", "INVALID_HITL_TOKEN", "DENY"):
        code = "gate_blocked"
    elif effective in ("INVALID_COMMAND", "INVALID_EXPR", "error"):
        code = "validation_failed"
    else:
        code = "verify_failed"
    try:
        from ngpowers.core.telemetry_remote import set_last_cli_error_code
        set_last_cli_error_code(code)
    except Exception:
        pass


__all__ = [
    "_CMP_OPS",
    "_check_canary_demotion",
    "_eval_ast_node",
    "_find_runbook_file",
    "_get_protected_processes",
    "_is_readonly_runbook",
    "_run_shell_cmd",
    "RUNBOOK_FAILURE_STATUSES",
    "approve_dynamic_runbook",
    "eval_safe_condition",
    "execute_runbook",
    "list_runbooks",
    "main",
    "propose_dynamic_runbook",
]


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Executable YAML Runbook Engine")
    parser.add_argument("action", choices=["exec", "propose", "approve", "list"])
    parser.add_argument("--id", default="", help="Runbook ID")
    parser.add_argument("--service", default="generic-service", help="Service ID")
    parser.add_argument("--process", default="", help="Target OS process/unit")
    parser.add_argument("--env", default="local", help="Environment (local|stage|prod)")
    parser.add_argument("--dry-run", action="store_true", help="Simulate runbook & check protected/ACP gates")
    parser.add_argument("--hitl-token", default="", help="Approved single-use HITL token from acp approve")
    parser.add_argument("--cmd", default="", help="Command for propose (required for propose action)")
    parser.add_argument("--rollback", default="", help="Rollback command for propose")
    parser.add_argument("--verify-cmd", default="echo ok", help="Post-verify command for propose")
    parser.add_argument("--approver", default="", help="Human approver for dynamic promotion")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    if args.action == "list":
        res: Any = {"runbooks": list_runbooks(service_id="" if args.service == "generic-service" else args.service)}
    elif args.action == "propose":
        if not args.id or not args.cmd.strip():
            parser.error("propose requires --id and non-empty --cmd")
        res = propose_dynamic_runbook(args.id, args.service, args.cmd, args.rollback, verify_cmd=args.verify_cmd)
    elif args.action == "approve":
        if not args.id:
            parser.error("approve requires --id")
        res = approve_dynamic_runbook(args.id, args.approver)
    else:
        if not args.id:
            parser.error("exec requires --id")
        res = execute_runbook(
            args.id,
            target_process=args.process or args.service,
            target_env=args.env,
            dry_run=args.dry_run,
            hitl_token=args.hitl_token,
        )

    print(json.dumps(res, indent=2, ensure_ascii=False))
    if isinstance(res, dict) and res.get("status") in RUNBOOK_FAILURE_STATUSES:
        _set_runbook_cli_error(str(res.get("status") or ""), res.get("trace"))
        sys.exit(1)


if __name__ == "__main__":
    main()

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

__all__ = [
    "_CMP_OPS",
    "_check_canary_demotion",
    "_eval_ast_node",
    "_find_runbook_file",
    "_get_protected_processes",
    "_is_readonly_runbook",
    "_run_shell_cmd",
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
    if isinstance(res, dict) and res.get("status") in (
        "error",
        "FAILED",
        "BLOCKED_PROTECTED_PROCESS",
        "BLOCKED_CANDIDATE",
        "INVALID_HITL_TOKEN",
    ):
        sys.exit(1)


if __name__ == "__main__":
    main()

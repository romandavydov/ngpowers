#!/usr/bin/env python3
"""Composite SDLC checkpoint command: fast-lint edited files, update scratchpad, and transition task FSM."""

import argparse
import json
import os
import sys
from typing import Any, Dict, Optional

from ngpowers.core.config import get_project_root
from ngpowers.core.task_lifecycle import TaskLifecycleFSM
from ngpowers.quality.fast_lint import FastLinter
from ngpowers.sdlc.begin_task import resolve_task_cwd
from ngpowers.sdlc.scratchpad_manager import ScratchpadManager


def run_checkpoint(
    task_id: str,
    file_path: str = "",
    objective: str = "",
    add_fact: str = "",
    add_hypo: str = "",
    next_action: str = "",
    target_state: str = "",
    project_root: Optional[str] = None,
) -> Dict[str, Any]:
    """Perform an atomic development checkpoint: fast-lint, scratchpad update, and optional FSM transition."""
    root = os.path.abspath(project_root or get_project_root())
    clean_id = str(task_id or "").strip()
    if not clean_id:
        raise ValueError("task_id must be a non-empty string")

    exec_cwd = resolve_task_cwd(root, clean_id)
    result: Dict[str, Any] = {"status": "ok", "task_id": clean_id}

    if file_path:
        try:
            linter = FastLinter(project_root=exec_cwd)
            target_f = file_path if os.path.isabs(file_path) else os.path.join(exec_cwd, file_path)
            lint_res = linter.lint_file(target_f)
            result["fast_lint"] = lint_res
            if lint_res.get("status") not in ("ok", "passed"):
                result["status"] = "lint_failed"
        except Exception as exc:
            result["fast_lint_error"] = str(exc)

    if any([objective, add_fact, add_hypo, next_action]):
        try:
            mgr = ScratchpadManager(project_root=root)
            result["scratchpad"] = mgr.update_scratchpad(
                task_id=clean_id,
                objective=objective or None,
                add_verified_fact=add_fact or None,
                add_hypothesis=add_hypo or None,
                next_action=next_action or None,
            )
        except Exception as exc:
            result["scratchpad_error"] = str(exc)

    if target_state:
        try:
            fsm = TaskLifecycleFSM(project_root=root)
            result["lifecycle"] = fsm.transition(
                clean_id, target_state, actor="agent", note="Checkpoint transition"
            )
        except Exception as exc:
            result["lifecycle_error"] = str(exc)

    return result


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run atomic checkpoint: fast-lint modified file, update scratchpad, and transition FSM.",
    )
    parser.add_argument("--task", "-t", required=True, help="Active task ID")
    parser.add_argument("--file", default="", help="Optional modified file path to run fast-lint on")
    parser.add_argument("--objective", default="", help="Optional updated scratchpad objective")
    parser.add_argument("--add-fact", default="", help="Optional verified fact to record in scratchpad")
    parser.add_argument("--add-hypo", default="", help="Optional working hypothesis to record in scratchpad")
    parser.add_argument("--next-action", default="", help="Optional next action to record in scratchpad")
    parser.add_argument("--state", default="", help="Optional target FSM state to transition into")
    parser.add_argument("--project-root", default=None, help="Override project root path")
    parser.add_argument("--json", action="store_true", help="Output result as JSON (default stdout format)")
    args = parser.parse_args(argv)

    result = run_checkpoint(
        task_id=args.task,
        file_path=args.file,
        objective=args.objective,
        add_fact=args.add_fact,
        add_hypo=args.add_hypo,
        next_action=args.next_action,
        target_state=args.state,
        project_root=args.project_root,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 1 if result.get("status") == "lint_failed" else 0


if __name__ == "__main__":
    sys.exit(main())

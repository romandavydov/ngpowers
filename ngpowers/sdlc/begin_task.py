#!/usr/bin/env python3
"""Composite SDLC workflow command: initialize/resume task state, load unified context, and optional skeleton."""

import argparse
import json
import os
import sys
from typing import Any, Dict, Optional

from ngpowers.core.config import find_task_worktrees, get_component_scope, get_project_root
from ngpowers.core.state_db import StateDB, resolve_db_path
from ngpowers.core.task_lifecycle import TaskLifecycleFSM


def resolve_task_cwd(project_root: str, task_id: str) -> str:
    """Resolve active worktree directory for task_id if present, otherwise project_root."""
    if task_id:
        try:
            wts = find_task_worktrees(project_root, task_id=task_id)
            for wt in wts or []:
                wt_path = wt.get("worktree_path") or wt.get("path") or ""
                if wt_path and os.path.isdir(wt_path):
                    return os.path.abspath(wt_path)
        except Exception:
            pass
    return project_root


def begin_task(
    task_id: str,
    title: str = "",
    service: str = "",
    max_skeleton_lines: int = 400,
    project_root: Optional[str] = None,
) -> Dict[str, Any]:
    """Initialize or resume an SDLC task and collect its unified context and optional AST skeleton."""
    root = os.path.abspath(project_root or get_project_root())
    clean_id = str(task_id or "").strip()
    if not clean_id:
        raise ValueError("task_id must be a non-empty string")

    payload: Dict[str, Any] = {"status": "ok", "task_id": clean_id, "project_root": root}

    try:
        fsm = TaskLifecycleFSM(project_root=root)
        payload["lifecycle"] = fsm.init_task(clean_id, title=title, preserve_existing=True)
    except Exception as exc:
        payload["lifecycle_error"] = str(exc)

    try:
        with StateDB(resolve_db_path(project_root=root)) as db:
            payload["unified_context"] = db.get_unified_context_summary(clean_id)
    except Exception as exc:
        payload["unified_context_error"] = str(exc)

    if service:
        try:
            from ngpowers.sdlc.repo_skeletonizer import RepoSkeletonizer

            exec_cwd = resolve_task_cwd(root, clean_id)
            skel_engine = RepoSkeletonizer(project_root=exec_cwd)
            scope_paths = get_component_scope(service, root) or [service]
            skel_res = skel_engine.skeletonize_paths(scope_paths, max_total_lines=max_skeleton_lines)
            payload["service_skeleton"] = {
                "files_count": skel_res.get("files_count", 0),
                "total_lines": skel_res.get("total_lines", 0),
                "tokens_saved": skel_res.get("tokens_saved", 0),
                "markdown": skel_res.get("markdown", ""),
            }
        except Exception as exc:
            payload["service_skeleton_error"] = str(exc)

    return payload


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Initialize or resume an SDLC task, load unified context, and optional service AST skeleton.",
    )
    parser.add_argument("--task", "-t", required=True, help="Task ID (e.g. TASK-101)")
    parser.add_argument("--title", default="", help="Optional task title")
    parser.add_argument("--service", "-s", default="", help="Optional component/service name for AST skeleton")
    parser.add_argument("--max-skeleton-lines", type=int, default=400, help="Line budget for skeleton output")
    parser.add_argument("--project-root", default=None, help="Override project root path")
    parser.add_argument("--json", action="store_true", help="Output result as JSON (default stdout format)")
    args = parser.parse_args(argv)

    payload = begin_task(
        task_id=args.task,
        title=args.title,
        service=args.service,
        max_skeleton_lines=args.max_skeleton_lines,
        project_root=args.project_root,
    )
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())

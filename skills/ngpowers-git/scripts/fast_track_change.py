#!/usr/bin/env python3
"""
fast_track_change.py - Fast Track Micro-Change Protocol (Trivial Modifications 5⭐ Standard).
Executes single-line or small changes atomically (spawn -> apply -> verify -> merge -> prune) without requiring full 5-phase PRD ceremony.
"""

import os
import sys
import json
import argparse
import subprocess

def _bootstrap_ngpowers():
    for start in (os.environ.get("FRAMEWORK_ROOT", ""), os.path.realpath(__file__), os.path.abspath(__file__), os.getcwd()):
        if not start:
            continue
        curr = start if os.path.isdir(start) else os.path.dirname(start)
        while curr != os.path.dirname(curr):
            for sub in ("scripts", os.path.join(".ngpowers", "scripts"), os.path.join(".agents", "scripts")):
                cand = os.path.join(curr, sub)
                if os.path.isfile(os.path.join(cand, "load_config.py")):
                    if cand not in sys.path:
                        sys.path.insert(0, cand)
                    from load_config import bootstrap_framework_paths
                    return bootstrap_framework_paths()
            curr = os.path.dirname(curr)

_bootstrap_ngpowers()
from load_config import get_project_root, get_target_branch, format_branch_name
from manage_worktree import spawn_worktree, merge_worktree, run_cmd

def _collect_workspace_changes(workspace_dir, target_branch):
    """Return changed/untracked files inside workspace relative to target branch and working tree."""
    files = set()
    ok_status, status_out, _ = run_cmd(["git", "status", "--porcelain"], cwd=workspace_dir)
    if ok_status:
        for line in status_out.splitlines():
            if len(line) > 3:
                rel = line[3:].strip().strip('"')
                if os.path.basename(rel) != ".ngpowers_task.json":
                    files.add(rel)
    ok_diff, diff_out, _ = run_cmd(["git", "diff", f"{target_branch}...HEAD", "--name-only"], cwd=workspace_dir)
    if ok_diff:
        for line in diff_out.splitlines():
            if line.strip() and os.path.basename(line.strip()) != ".ngpowers_task.json":
                files.add(line.strip())
    return sorted(files)


def _run_lightweight_checks(workspace_dir, changed_files):
    """Run fast syntax/format verification on modified code files before merging."""
    failures = []
    for rel in changed_files:
        full_path = os.path.join(workspace_dir, rel)
        if not os.path.isfile(full_path):
            continue
        if rel.endswith(".py"):
            ok, _, err = run_cmd([sys.executable, "-m", "py_compile", full_path], cwd=workspace_dir)
            if not ok:
                failures.append(f"py_compile failed for {rel}: {err.strip()}")
        elif rel.endswith(".go"):
            ok, out, err = run_cmd(["gofmt", "-l", full_path], cwd=workspace_dir)
            if ok and out.strip():
                failures.append(f"gofmt check failed for {rel}")
    return failures


def _resolve_existing_branch_for_task(project_root, task_id):
    """Resolve an existing worktree branch name by task_id from StateDB or workspace manifests."""
    if not task_id:
        return None
    try:
        from state_db import StateDB, resolve_db_path
        db_p = resolve_db_path(project_root=project_root)
        if os.path.isfile(db_p):
            branch = StateDB(db_p).get_task_branch(task_id)
            if branch:
                return branch
    except Exception:
        pass
    ws_root = os.path.join(project_root, ".ngpowers", "workspaces")
    if os.path.isdir(ws_root):
        prefix = f"{task_id}_"
        for entry in sorted(os.listdir(ws_root)):
            cand = os.path.join(ws_root, entry)
            if not os.path.isdir(cand):
                continue
            if entry == task_id or entry.startswith(prefix):
                return entry
    return None


def _resolve_existing_task_id(workspace_dir, branch_name):
    """Resolves persisted task_id from worktree manifest or FastTrack branch prefix."""
    manifest_p = os.path.join(workspace_dir, ".ngpowers_task.json")
    if os.path.isfile(manifest_p):
        try:
            with open(manifest_p, "r", encoding="utf-8") as mf:
                tid = json.load(mf).get("task_id")
                if tid:
                    return str(tid)
        except (OSError, json.JSONDecodeError):
            pass
    if branch_name and branch_name.startswith("FAST-") and "_" in branch_name:
        return branch_name.split("_", 1)[0]
    return None


def fast_track_change(description, file_path=None, task_id=None, force=False, action="start", branch_name=None, allow_empty=False):
    """Two-phase micro-change protocol: 'start' spawns worktree; 'close' verifies diff & syntax then merges."""
    project_root = get_project_root()
    target_branch = get_target_branch(project_root)

    if action == "close" and not branch_name and task_id:
        branch_name = _resolve_existing_branch_for_task(project_root, task_id)

    if action == "close" and branch_name and not task_id:
        cand_ws = os.path.join(project_root, ".ngpowers", "workspaces", branch_name)
        task_id = _resolve_existing_task_id(cand_ws, branch_name)

    if not task_id:
        import uuid
        task_id = f"FAST-{uuid.uuid4().hex[:6].upper()}"

    desc_clean = (description or "").strip() or task_id
    branch_name = branch_name or format_branch_name(task_id, desc_clean, change_type="feature", project_root=project_root)
    workspace_dir = os.path.join(project_root, ".ngpowers", "workspaces", branch_name)

    if action == "start":
        print(f"[FastTrack] Starting micro-change '{description}' (Task: {task_id})...")
        print(f"[FastTrack] Branch: {branch_name} | Target Merge Branch: {target_branch}")
        spawn_success = spawn_worktree(branch_name, task_id=task_id, title=f"FastTrack: {description}", track="fast_track")
        if not spawn_success:
            return {"status": "error", "message": f"Failed to spawn worktree for branch {branch_name}"}
        if file_path:
            target_abs = os.path.join(workspace_dir, file_path) if not os.path.isabs(file_path) else file_path
            if not os.path.exists(target_abs):
                print(f"[FastTrack] Note: Target file {file_path} does not exist yet in worktree.")
        return {
            "status": "success",
            "action": "start",
            "task_id": task_id,
            "branch": branch_name,
            "workspace_dir": workspace_dir,
            "target_branch": target_branch,
            "message": f"Worktree ready at {workspace_dir}. Apply edits and run fast-track --action close --branch {branch_name} --task {task_id}."
        }

    if not os.path.isdir(workspace_dir):
        return {"status": "error", "message": f"Worktree does not exist: {workspace_dir}. Run --action start first."}

    changed_files = _collect_workspace_changes(workspace_dir, target_branch)
    if not changed_files and not allow_empty:
        return {
            "status": "error",
            "branch": branch_name,
            "message": "No modified or committed files detected in worktree; aborting merge (pass --allow-empty to override)."
        }

    check_failures = _run_lightweight_checks(workspace_dir, changed_files)
    if check_failures:
        return {
            "status": "error",
            "branch": branch_name,
            "changed_files": changed_files,
            "failures": check_failures,
            "message": "Lightweight verification failed; merge aborted."
        }

    # Clean transient bytecode caches and commit pending edits on the worktree branch before merge
    from manage_worktree import commit_pending_worktree_changes
    c_ok, c_err = commit_pending_worktree_changes(workspace_dir, f"fast-track({task_id}): {description}")
    if not c_ok:
        return {"status": "error", "branch": branch_name, "message": f"Failed to commit worktree changes: {c_err}"}

    print(f"[FastTrack] Merging {len(changed_files)} changed file(s) into target branch '{target_branch}'...")
    merge_success = merge_worktree(branch_name, force=force)
    if not merge_success:
        return {"status": "error", "message": f"Merge or teardown failed for branch {branch_name}"}

    return {
        "status": "success",
        "action": "close",
        "task_id": task_id,
        "branch": branch_name,
        "target_branch": target_branch,
        "changed_files": changed_files,
        "message": f"FastTrack micro-change '{description}' verified and merged into '{target_branch}'."
    }


def main():
    parser = argparse.ArgumentParser(description="Fast Track Micro-Change Protocol (two-phase start/close).")
    parser.add_argument("--action", choices=["start", "close"], default="start", help="Lifecycle phase: start (spawn) or close (verify & merge)")
    parser.add_argument("--desc", default="", help="Short description of micro-change (required for --action start)")
    parser.add_argument("--file", default=None, help="Target file being modified")
    parser.add_argument("--task", default=None, help="Optional task ID")
    parser.add_argument("--branch", default=None, help="Existing branch name (for --action close)")
    parser.add_argument("--force", action="store_true", help="Pass --force to merge_worktree only after checks pass")
    parser.add_argument("--allow-empty", action="store_true", help="Allow closing even if no diff detected")
    parser.add_argument("--json", action="store_true", help="Output result as JSON")
    args = parser.parse_args()

    if args.action == "start" and not args.desc.strip():
        parser.error("--desc is required when --action is 'start'")
    desc = args.desc.strip() or args.task or args.branch or "close"

    res = fast_track_change(
        desc,
        args.file,
        args.task,
        force=args.force,
        action=args.action,
        branch_name=args.branch,
        allow_empty=args.allow_empty,
    )
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(res["message"])
    if res.get("status") != "success":
        sys.exit(1)

if __name__ == "__main__":
    main()

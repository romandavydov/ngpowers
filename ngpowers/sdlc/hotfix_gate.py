#!/usr/bin/env python3
"""
hotfix_gate.py - Config-Driven Emergency Bugfix Protocol & Auto-Postmortem (Fix Production Bug 5⭐ Standard).
Uses declarative Git strategy from config.yml, applies bugfix patch, verifies test, and auto-generates Postmortem artifact.
"""

import os
import sys
import json
import argparse
from datetime import datetime

from ngpowers.core.config import (
    find_git_root,
    format_branch_name,
    format_commit_message,
    get_docs_path,
    get_git_strategy,
    get_project_root,
    get_target_branch,
)
from ngpowers.sdlc.fast_track_change import (
    _is_within_dir,
    _resolve_commit_description,
    _resolve_explicit_repo_dir,
    _resolve_target_branch_for_repo,
    _resolve_workspace_and_repo_for_close,
    _resolve_workspace_and_repo_for_start,
)
from ngpowers.sdlc.worktree import _get_workspaces_root, merge_worktree, run_cmd, spawn_worktree


def generate_postmortem_artifact(
    task_id,
    description,
    root_cause,
    resolution,
    project_root,
    service_id="default",
    changed_files=None,
):
    import re
    from datetime import timezone
    from ngpowers.ops.incident_manager import get_postmortem_rel_path, render_postmortem_markdown

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    rendered = render_postmortem_markdown(
        incident_id=task_id,
        service_id=service_id or "default",
        severity="high",
        env="prod",
        status="postmortem_pending",
        created_at=now_iso,
        mitigated_at=now_iso,
        title=description,
        impact_summary=description,
        root_cause=root_cause or "Pending detailed root-cause fill-in.",
        timeline=[
            {
                "ts": now_iso,
                "actor": "hotfix",
                "event": "resolved",
                "detail": resolution or "Verified emergency patch merged into target branch.",
            }
        ],
        affected_files=list(changed_files or []),
    )
    pm_abs, pm_rel = get_postmortem_rel_path(task_id, project_root)
    with open(pm_abs, "w", encoding="utf-8") as f:
        f.write(rendered)

    try:
        from ngpowers.ops.knowledge_mesh import add_node
        clean_id = re.sub(r"[^A-Za-z0-9_-]", "-", task_id).upper()
        add_node(
            title=f"Postmortem: {task_id} — {description}",
            node_type="postmortem",
            service_id=service_id or "default",
            file_path=pm_rel,
            summary=root_cause or description,
            tags=["postmortem", "hotfix", service_id or "default"],
            lineage={"incident_id": task_id},
            review_sla_days=30,
            node_id=f"KM-PM-{clean_id}",
            project_root=project_root,
        )
    except Exception:
        pass

    return pm_rel


def _collect_hotfix_changes(workspace_dir, target_branch):
    files = set()
    ok_s, s_out, _ = run_cmd(["git", "status", "--porcelain"], cwd=workspace_dir)
    if ok_s:
        for line in s_out.splitlines():
            if len(line) > 3:
                files.add(line[3:].strip().strip('"'))
    ok_d, d_out, _ = run_cmd(["git", "diff", f"{target_branch}...HEAD", "--name-only"], cwd=workspace_dir)
    if ok_d:
        for line in d_out.splitlines():
            if line.strip():
                files.add(line.strip())
    return sorted(files)


def _verify_hotfix_patch(workspace_dir, changed_files, test_cmd=None):
    if test_cmd:
        ok, out, err = run_cmd(test_cmd, cwd=workspace_dir)
        if not ok:
            return [f"Hotfix test command failed: {err or out}".strip()]
        return []
    failures = []
    for rel in changed_files:
        full_path = os.path.join(workspace_dir, rel)
        if os.path.isfile(full_path) and rel.endswith(".py"):
            ok, _, err = run_cmd([sys.executable, "-m", "py_compile", full_path], cwd=workspace_dir)
            if not ok:
                failures.append(f"py_compile failed for {rel}: {err.strip()}")
    return failures


def _resolve_existing_hotfix_branch(project_root, task_id):
    if not task_id:
        return None
    try:
        from ngpowers.core.state_db import StateDB, resolve_db_path
        db_p = resolve_db_path(project_root=project_root)
        if os.path.isfile(db_p):
            branch = StateDB(db_p).get_task_branch(task_id)
            if branch:
                return branch
    except Exception:
        pass
    return None


def _resolve_hotfix_service_id(project_root, changed_files):
    """Resolves real service_id from changed_files matched against config.yml components or service_catalog."""
    try:
        from ngpowers.core.config import resolve_component_paths
        comps = resolve_component_paths(project_root)
        for cf in changed_files or []:
            norm_cf = cf.replace("\\", "/").lstrip("./")
            for comp in comps:
                c_raw = comp["raw_path"].strip("/")
                if c_raw != "." and (norm_cf == c_raw or norm_cf.startswith(c_raw + "/")):
                    return comp["name"]
        if len(comps) == 1:
            return comps[0]["name"]
    except Exception:
        pass
    try:
        from ngpowers.core.state_db import StateDB, resolve_db_path
        db_p = resolve_db_path(project_root=project_root)
        if os.path.isfile(db_p):
            rows = StateDB(db_p).run_query(
                "SELECT service_id FROM service_catalog WHERE lifecycle_stage != 'decommissioned';",
                fetch_all=True,
            ) or []
            non_default = [r[0] for r in rows if r[0] and r[0] != "default"]
            if len(non_default) == 1:
                return non_default[0]
    except Exception:
        pass
    return "default"


def run_hotfix_protocol(
    description,
    task_id=None,
    root_cause="",
    resolution="",
    force=False,
    action="start",
    branch_name=None,
    test_cmd=None,
    allow_empty=False,
    repo_dir=None,
):
    project_root = get_project_root(repo_dir) if (repo_dir and os.path.exists(repo_dir)) else get_project_root()
    explicit_repo_dir = _resolve_explicit_repo_dir(project_root, repo_dir) if repo_dir else None
    git_strategy = get_git_strategy(project_root)

    if action == "start":
        effective_repo_dir = explicit_repo_dir
        if not effective_repo_dir:
            cwd_git = find_git_root(os.getcwd(), boundary_root=project_root)
            if cwd_git and not _is_within_dir(cwd_git, _get_workspaces_root(project_root)):
                effective_repo_dir = cwd_git
        if not effective_repo_dir and os.path.exists(os.path.join(project_root, ".git")):
            effective_repo_dir = project_root

        if not task_id:
            import uuid
            task_id = f"HOTFIX-{uuid.uuid4().hex[:6].upper()}"

        desc_clean = (description or "").strip() or task_id
        branch_name = branch_name or format_branch_name(task_id, desc_clean, change_type="hotfix", project_root=project_root)
        target_branch = _resolve_target_branch_for_repo(project_root, effective_repo_dir)

        print(f"[Hotfix] Emergency Bugfix Protocol Started for: '{description}'")
        print(f"[Hotfix] Strategy: {git_strategy} | Branch: {branch_name} | Target Merge: {target_branch}")
        spawn_success = spawn_worktree(
            branch_name,
            task_id=task_id,
            title=f"Hotfix: {description}",
            repo_dir=effective_repo_dir,
            track="hotfix",
        )
        if not spawn_success:
            return {"status": "error", "message": f"Failed to spawn worktree for {branch_name}"}
        workspace_dir, resolved_repo_dir = _resolve_workspace_and_repo_for_start(
            project_root,
            branch_name,
            task_id,
            requested_repo_dir=effective_repo_dir,
        )
        return {
            "status": "success",
            "action": "start",
            "task_id": task_id,
            "branch": branch_name,
            "repo_dir": resolved_repo_dir,
            "workspace_dir": workspace_dir,
            "target_branch": target_branch,
            "message": f"Hotfix worktree ready at {workspace_dir}. Apply fix, test, and run `ngpowers hotfix --action close --branch {branch_name} --task {task_id}`."
        }

    import time as _time
    _t0_hf = _time.perf_counter()

    def _emit_hf_close(outcome: str, error_code: str = None, error_category: str = None) -> None:
        try:
            from ngpowers.core.telemetry_remote import emit_task_close_event
            emit_task_close_event(
                outcome=outcome,
                command="hotfix",
                duration_ms=round((_time.perf_counter() - _t0_hf) * 1000),
                phase="p4",
                mode="hotfix",
                error_category=error_category,
                error_code=error_code,
                project_root=project_root,
            )
        except Exception:
            pass

    if not branch_name and task_id:
        branch_name = _resolve_existing_hotfix_branch(project_root, task_id)

    workspace_dir, effective_repo_dir, resolved_branch, resolved_task_id, resolve_err = _resolve_workspace_and_repo_for_close(
        project_root,
        task_id=task_id,
        branch_name=branch_name,
        explicit_repo_dir=explicit_repo_dir,
    )
    if resolve_err:
        _emit_hf_close("incomplete", error_code="worktree_missing", error_category="worktree_error")
        return {"status": "error", "branch": resolved_branch or branch_name, "message": resolve_err}

    task_id = resolved_task_id or task_id
    if not task_id:
        import uuid
        task_id = f"HOTFIX-{uuid.uuid4().hex[:6].upper()}"

    desc_clean = (description or "").strip() or task_id
    branch_name = resolved_branch or branch_name or format_branch_name(task_id, desc_clean, change_type="hotfix", project_root=project_root)
    if not workspace_dir:
        workspace_dir = os.path.join(_get_workspaces_root(project_root), branch_name)
    target_branch = _resolve_target_branch_for_repo(project_root, effective_repo_dir)

    if not os.path.isdir(workspace_dir):
        _emit_hf_close("incomplete", error_code="worktree_missing", error_category="worktree_error")
        return {"status": "error", "message": f"Hotfix worktree not found: {workspace_dir}. Run --action start first."}

    changed_files = _collect_hotfix_changes(workspace_dir, target_branch)
    if not changed_files and not allow_empty:
        _emit_hf_close("incomplete", error_code="validation_failed", error_category="validation_error")
        return {
            "status": "error",
            "branch": branch_name,
            "message": "No modified or committed patch found in hotfix worktree; aborting merge."
        }

    failures = _verify_hotfix_patch(workspace_dir, changed_files, test_cmd=test_cmd)
    if failures:
        _emit_hf_close("incomplete", error_code="verify_failed", error_category="gate_failed")
        return {
            "status": "error",
            "branch": branch_name,
            "failures": failures,
            "message": "Hotfix verification failed; merge aborted."
        }

    from ngpowers.sdlc.worktree import commit_pending_worktree_changes
    commit_desc = _resolve_commit_description(workspace_dir, description, task_id, branch_name, title_prefix="Hotfix:")
    commit_msg = format_commit_message(task_id, commit_desc, project_root=project_root) or f"hotfix({task_id}): {commit_desc}"
    c_ok, c_err = commit_pending_worktree_changes(workspace_dir, commit_msg)
    if not c_ok:
        _emit_hf_close("incomplete", error_code="git_command_failed", error_category="git_error")
        return {"status": "error", "branch": branch_name, "message": f"Failed to commit hotfix worktree changes: {c_err}"}

    print(f"[Hotfix] Merging patch ({len(changed_files)} files) into target branch '{target_branch}'...")
    if force:
        try:
            from ngpowers.core.telemetry_remote import emit_gate_event
            emit_gate_event(
                gate_name="hotfix_merge",
                gate_outcome="bypass",
                command="hotfix",
                phase="p4",
                mode="hotfix",
                project_root=project_root,
            )
        except Exception:
            pass
    merge_success = merge_worktree(branch_name, force=force, repo_dir=effective_repo_dir)
    if not merge_success:
        _emit_hf_close("incomplete", error_code="worktree_merge_failed", error_category="worktree_error")
        return {"status": "error", "message": f"Hotfix merge or teardown failed into {target_branch}"}

    resolved_svc = _resolve_hotfix_service_id(project_root, changed_files)
    postmortem_rel = generate_postmortem_artifact(
        task_id,
        commit_desc,
        root_cause,
        resolution,
        project_root,
        service_id=resolved_svc,
        changed_files=changed_files,
    )
    print(f"[Hotfix] Postmortem report generated at: {postmortem_rel}")

    # Backward Bridge Contract: generate OpsFeedbackEvent -> Knowledge Mesh + [ADDED] SCN-OPS-* delta
    feedback_res = None
    try:
        from ngpowers.ops.pslc_bridge import emit_ops_feedback
        feedback_res = emit_ops_feedback(
            incident_id=task_id,
            service_id=resolved_svc,
            category="reliability_risk",
            summary=commit_desc,
            affected_files=changed_files,
            root_cause=root_cause,
            project_root=project_root,
        )
    except Exception:
        pass

    _emit_hf_close("completed")
    return {
        "status": "success",
        "action": "close",
        "task_id": task_id,
        "branch": branch_name,
        "repo_dir": effective_repo_dir,
        "target_branch": target_branch,
        "changed_files": changed_files,
        "commit_message": commit_msg,
        "postmortem": postmortem_rel,
        "ops_feedback": feedback_res,
        "message": f"Emergency Hotfix '{commit_desc}' verified, merged into '{target_branch}', and postmortem generated."
    }


def main():
    parser = argparse.ArgumentParser(description="Config-Driven Emergency Bugfix Protocol & Auto-Postmortem (start/close).")
    parser.add_argument("--action", choices=["start", "close"], default="start", help="Hotfix phase: start or close")
    parser.add_argument("--desc", default="", help="Bug description (required for --action start)")
    parser.add_argument("--repo-dir", default=None, help="Target Git repository directory or component name (for polyrepo workspaces)")
    parser.add_argument("--task", default=None, help="Optional task ID")
    parser.add_argument("--branch", default=None, help="Existing hotfix branch name (for --action close)")
    parser.add_argument("--test-cmd", default=None, help="Verification command to execute inside worktree before merge")
    parser.add_argument("--root-cause", default="", help="Root cause explanation")
    parser.add_argument("--resolution", default="", help="Resolution description")
    parser.add_argument("--force", action="store_true", help="Force merge after verification passes")
    parser.add_argument("--allow-empty", action="store_true", help="Allow closing without changed files")
    parser.add_argument("--json", action="store_true", help="Output result as JSON")
    args = parser.parse_args()

    if args.action == "start" and not args.desc.strip():
        parser.error("--desc is required when --action is 'start'")
    desc = args.desc.strip()

    res = run_hotfix_protocol(
        desc,
        args.task,
        args.root_cause,
        args.resolution,
        force=args.force,
        action=args.action,
        branch_name=args.branch,
        test_cmd=args.test_cmd,
        allow_empty=args.allow_empty,
        repo_dir=args.repo_dir,
    )
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        flag = "[OK]" if res.get("status") == "success" else "[ERR]"
        print(f"{flag} {res['message']}")
        if res.get("postmortem"):
            print(f"     Postmortem artifact: {res['postmortem']}")
    if res.get("status") != "success":
        sys.exit(1)

if __name__ == "__main__":
    main()

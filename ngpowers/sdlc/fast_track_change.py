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

from ngpowers.core.config import (
    discover_git_repos,
    find_git_root,
    find_task_worktrees,
    format_branch_name,
    format_commit_message,
    get_project_root,
    get_target_branch,
    resolve_repo_target_branch,
)
from ngpowers.sdlc.worktree import (
    _find_branch_worktree_dir,
    _get_workspaces_root,
    _resolve_repo_dir,
    _resolve_worktree_workspace_dir,
    is_junction_or_symlink,
    merge_worktree,
    run_cmd,
    spawn_worktree,
)

def _collect_workspace_changes(workspace_dir, target_branch):
    """Return changed/untracked files inside workspace relative to target branch and working tree."""
    files = set()
    ok_status, status_out, _ = run_cmd(["git", "status", "--porcelain", "-uall"], cwd=workspace_dir)
    if ok_status:
        for line in status_out.splitlines():
            if len(line) > 3:
                rel = line[3:].strip()
                if " -> " in rel:
                    rel = rel.split(" -> ")[-1].strip()
                rel = rel.strip('"')
                if os.path.basename(rel) != ".ngpowers_task.json":
                    files.add(rel)
    ok_diff, diff_out, _ = run_cmd(["git", "diff", f"{target_branch}...HEAD", "--name-only"], cwd=workspace_dir)
    if ok_diff:
        for line in diff_out.splitlines():
            if line.strip() and os.path.basename(line.strip()) != ".ngpowers_task.json":
                files.add(line.strip())
    return sorted(files)


def _run_lightweight_checks(workspace_dir, changed_files):
    """Run fast polyglot syntax/lint verification on modified code files before merging."""
    failures = []
    linter = None
    try:
        from ngpowers.quality.fast_lint import FastLinter
        linter = FastLinter(project_root=workspace_dir)
    except Exception:
        linter = None

    for rel in changed_files:
        full_path = os.path.join(workspace_dir, rel)
        if not os.path.isfile(full_path):
            continue
        if linter is not None:
            res = linter.lint_file(full_path)
            if res.get("status") not in ("ok", "skipped"):
                errs = res.get("errors") or [f"fast_lint failed ({res.get('status')})"]
                failures.append(f"{rel}: {'; '.join(str(e) for e in errs[:3])}")
                continue
        elif rel.endswith(".py"):
            ok, _, err = run_cmd([sys.executable, "-m", "py_compile", full_path], cwd=workspace_dir)
            if not ok:
                failures.append(f"py_compile failed for {rel}: {err.strip()}")
        if rel.endswith(".go"):
            ok, out, _ = run_cmd(["gofmt", "-l", full_path], cwd=workspace_dir)
            if ok and out.strip():
                failures.append(f"gofmt check failed for {rel}")
    return failures


def _is_within_dir(path_val, base_dir):
    """Return True when path_val resides inside base_dir (case-insensitive on Windows)."""
    if not path_val or not base_dir:
        return False
    try:
        abs_p = os.path.abspath(path_val)
        abs_b = os.path.abspath(base_dir)
        common = os.path.commonpath([abs_p, abs_b])
        return os.path.normcase(common) == os.path.normcase(abs_b)
    except ValueError:
        return False


def _resolve_db_file(project_root):
    """Resolve the active NGPowers state.db path for project_root."""
    try:
        from ngpowers.core.state_db import resolve_db_path as resolve_state_db_path
        db_p = resolve_state_db_path(project_root=project_root)
        if os.path.isfile(db_p):
            return db_p
    except Exception:
        pass
    for folder in (".ngpowers", ".agents"):
        cand = os.path.join(project_root, folder, "state.db")
        if os.path.isfile(cand):
            return cand
    return None


def _resolve_explicit_repo_dir(project_root, repo_dir):
    """Resolve an explicit --repo-dir argument (path or component name) to its Git root."""
    if not repo_dir:
        return None
    raw = str(repo_dir).strip()
    if not raw:
        return None
    candidates = [os.path.abspath(raw)]
    if not os.path.isabs(raw):
        candidates.append(os.path.abspath(os.path.join(project_root, raw)))
    for cand in candidates:
        if os.path.exists(cand):
            return find_git_root(cand, boundary_root=project_root) or cand
    for repo in discover_git_repos(project_root):
        comp = str(repo.get("component") or "").strip()
        if comp and comp.lower() == raw.lower():
            return repo["path"]
    return _resolve_repo_dir(raw)


def _infer_repo_dir_from_file(project_root, file_path):
    """Infer the enclosing source Git repository root from a target file path."""
    if not file_path:
        return None
    raw = str(file_path).strip()
    if not raw:
        return None

    ws_root = _get_workspaces_root(project_root)

    def _valid_repo(git_root):
        if not git_root:
            return None
        if _is_within_dir(git_root, ws_root):
            return None
        return git_root

    if os.path.isabs(raw):
        return _valid_repo(find_git_root(os.path.abspath(raw), boundary_root=project_root))

    cwd_cand = os.path.abspath(raw)
    proj_cand = os.path.abspath(os.path.join(project_root, raw))
    g_cwd = _valid_repo(find_git_root(cwd_cand, boundary_root=project_root))
    g_proj = _valid_repo(find_git_root(proj_cand, boundary_root=project_root))
    proj_norm = os.path.normcase(os.path.abspath(project_root))

    if os.path.exists(cwd_cand) and g_cwd:
        return g_cwd
    if os.path.exists(proj_cand) and g_proj:
        return g_proj
    if g_proj and os.path.normcase(os.path.abspath(g_proj)) != proj_norm:
        return g_proj
    return g_cwd or g_proj


def _resolve_target_branch_for_repo(project_root, repo_dir=None):
    """Resolve the effective target merge branch for a repository (polyrepo-aware)."""
    if repo_dir and os.path.exists(os.path.join(repo_dir, ".git")):
        component = None
        repo_norm = os.path.normcase(os.path.abspath(repo_dir))
        for repo in discover_git_repos(project_root):
            if os.path.normcase(os.path.abspath(repo["path"])) == repo_norm:
                component = repo.get("component")
                break
        return resolve_repo_target_branch(repo_dir, project_root=project_root, component=component) or get_target_branch(project_root)
    return get_target_branch(project_root)


def _resolve_existing_branch_for_task(project_root, task_id, repo_dir=None):
    """Resolve an existing worktree branch name by task_id from StateDB or workspace manifests."""
    if not task_id:
        return None
    db_p = _resolve_db_file(project_root)
    repo_norm = os.path.normcase(os.path.abspath(repo_dir)) if repo_dir else None
    if db_p:
        try:
            from ngpowers.core.state_db import StateDB
            db = StateDB(db_p)
            active_wts = db.get_task_worktrees(task_id, active_only=True)
            for wt in active_wts:
                r_raw = wt.get("repo_dir") or ""
                r_abs = os.path.abspath(r_raw if os.path.isabs(r_raw) else os.path.join(project_root, r_raw)) if r_raw else ""
                if repo_norm and r_abs and os.path.normcase(r_abs) != repo_norm:
                    continue
                if wt.get("branch_name"):
                    return wt["branch_name"]
            branch = db.get_task_branch(task_id)
            if branch:
                return branch
        except Exception:
            pass

    for wt in find_task_worktrees(project_root, task_id=task_id, resolved_db=db_p):
        if is_junction_or_symlink(wt["path"]):
            continue
        if repo_norm and os.path.normcase(os.path.abspath(wt["repo_root"])) != repo_norm:
            continue
        if wt.get("branch"):
            return wt["branch"]

    ws_root = _get_workspaces_root(project_root)
    if os.path.isdir(ws_root):
        prefix = f"{task_id}_"
        for entry in sorted(os.listdir(ws_root)):
            cand = os.path.join(ws_root, entry)
            if not os.path.isdir(cand) or is_junction_or_symlink(cand):
                continue
            if entry.startswith(prefix):
                return entry
            if entry == task_id:
                if os.path.exists(os.path.join(cand, ".git")):
                    return entry
                for sub in sorted(os.listdir(cand)):
                    sub_p = os.path.join(cand, sub)
                    if not os.path.isdir(sub_p) or is_junction_or_symlink(sub_p) or not os.path.exists(os.path.join(sub_p, ".git")):
                        continue
                    manifest_p = os.path.join(sub_p, ".ngpowers_task.json")
                    if os.path.isfile(manifest_p):
                        try:
                            with open(manifest_p, "r", encoding="utf-8") as mf:
                                m_br = json.load(mf).get("branch")
                                if m_br:
                                    return str(m_br)
                        except (OSError, json.JSONDecodeError):
                            pass
                    ok_h, out_h, _ = run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=sub_p, quiet=True)
                    if ok_h and out_h.strip() and out_h.strip() != "HEAD":
                        return out_h.strip()
    return None


def _resolve_existing_task_id(workspace_dir, branch_name):
    """Resolves persisted task_id from worktree manifest or FastTrack/Hotfix branch prefix."""
    if workspace_dir:
        manifest_p = os.path.join(workspace_dir, ".ngpowers_task.json")
        if os.path.isfile(manifest_p):
            try:
                with open(manifest_p, "r", encoding="utf-8") as mf:
                    tid = json.load(mf).get("task_id")
                    if tid:
                        return str(tid)
            except (OSError, json.JSONDecodeError):
                pass
    if branch_name and branch_name.startswith(("FAST-", "HOTFIX-")) and "_" in branch_name:
        return branch_name.split("_", 1)[0]
    return None


def _resolve_commit_description(workspace_dir, description, task_id=None, branch_name=None, title_prefix="FastTrack:"):
    """Resolve commit summary from explicit description or persisted .ngpowers_task.json title."""
    raw_desc = str(description or "").strip()
    placeholders = {"close", str(task_id or "").strip(), str(branch_name or "").strip()}
    if raw_desc and raw_desc not in placeholders:
        return raw_desc
    if workspace_dir:
        manifest_p = os.path.join(workspace_dir, ".ngpowers_task.json")
        if os.path.isfile(manifest_p):
            try:
                with open(manifest_p, "r", encoding="utf-8") as mf:
                    title = str(json.load(mf).get("title") or "").strip()
                if title:
                    if title_prefix and title.lower().startswith(title_prefix.lower()):
                        title = title[len(title_prefix):].strip()
                    if title:
                        return title
            except (OSError, json.JSONDecodeError):
                pass
    return raw_desc or str(task_id or "").strip() or "micro-change"


def _resolve_workspace_and_repo_for_start(project_root, branch_name, task_id, requested_repo_dir=None):
    """Resolve the spawned worktree directory and Git repo root after spawn_worktree."""
    git_root = find_git_root(requested_repo_dir, boundary_root=project_root) if requested_repo_dir else None
    if not git_root and os.path.exists(os.path.join(project_root, ".git")):
        git_root = project_root

    db_p = _resolve_db_file(project_root)
    if db_p and task_id:
        try:
            from ngpowers.core.state_db import StateDB
            repo_norm = os.path.normcase(os.path.abspath(git_root)) if git_root else None
            for wt in StateDB(db_p).get_task_worktrees(task_id, active_only=True):
                wt_raw = wt.get("worktree_path") or ""
                wt_abs = os.path.abspath(wt_raw if os.path.isabs(wt_raw) else os.path.join(project_root, wt_raw)) if wt_raw else ""
                r_raw = wt.get("repo_dir") or ""
                r_abs = os.path.abspath(r_raw if os.path.isabs(r_raw) else os.path.join(project_root, r_raw)) if r_raw else git_root
                if repo_norm and r_abs and os.path.normcase(r_abs) != repo_norm:
                    continue
                if wt.get("branch_name") and wt["branch_name"] != branch_name:
                    continue
                if wt_abs and os.path.isdir(wt_abs) and not is_junction_or_symlink(wt_abs):
                    return wt_abs, (r_abs or git_root)
        except Exception:
            pass

    if git_root and os.path.exists(os.path.join(git_root, ".git")):
        wt_checkout = _find_branch_worktree_dir(git_root, branch_name)
        if wt_checkout and os.path.isdir(wt_checkout) and os.path.normcase(os.path.abspath(wt_checkout)) != os.path.normcase(os.path.abspath(git_root)):
            return os.path.abspath(wt_checkout), git_root
        return _resolve_worktree_workspace_dir(project_root, git_root, branch_name, task_id=task_id), git_root

    return os.path.join(_get_workspaces_root(project_root), branch_name), git_root


def _resolve_workspace_and_repo_for_close(project_root, task_id=None, branch_name=None, explicit_repo_dir=None):
    """Resolve (workspace_dir, repo_root, branch_name, task_id, error_msg) for fast-track close."""
    db_p = _resolve_db_file(project_root)
    candidates = [
        wt for wt in find_task_worktrees(project_root, task_id=task_id or "", branch_name=branch_name or "", resolved_db=db_p)
        if os.path.isdir(wt["path"]) and not is_junction_or_symlink(wt["path"])
    ]

    if explicit_repo_dir and candidates:
        exp_norm = os.path.normcase(os.path.abspath(explicit_repo_dir))
        repo_filtered = [c for c in candidates if os.path.normcase(os.path.abspath(c["repo_root"])) == exp_norm]
        if repo_filtered:
            candidates = repo_filtered
        else:
            candidates = []

    if branch_name and len(candidates) > 1:
        br_filtered = [c for c in candidates if c.get("branch") == branch_name]
        if br_filtered:
            candidates = br_filtered

    if len(candidates) > 1 and not explicit_repo_dir:
        cwd_git = find_git_root(os.getcwd(), boundary_root=project_root)
        if cwd_git and not _is_within_dir(cwd_git, _get_workspaces_root(project_root)):
            cwd_norm = os.path.normcase(os.path.abspath(cwd_git))
            cwd_filtered = [c for c in candidates if os.path.normcase(os.path.abspath(c["repo_root"])) == cwd_norm]
            if len(cwd_filtered) == 1:
                candidates = cwd_filtered

    if len(candidates) > 1:
        options = ", ".join(f"{os.path.basename(c['repo_root'])} ({c.get('branch') or c['path']})" for c in candidates)
        return None, None, branch_name, task_id, f"Multiple active worktrees match task/branch ({options}); pass --repo-dir or --branch to disambiguate."

    if len(candidates) == 1:
        chosen = candidates[0]
        ws_dir = chosen["path"]
        repo_root = chosen["repo_root"]
        resolved_branch = branch_name or chosen.get("branch") or ""
        if not resolved_branch:
            ok_h, out_h, _ = run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=ws_dir, quiet=True)
            if ok_h and out_h.strip() and out_h.strip() != "HEAD":
                resolved_branch = out_h.strip()
        if not resolved_branch and task_id:
            resolved_branch = _resolve_existing_branch_for_task(project_root, task_id, repo_dir=repo_root) or ""
        resolved_task_id = task_id or _resolve_existing_task_id(ws_dir, resolved_branch)
        return ws_dir, repo_root, (resolved_branch or None), resolved_task_id, None

    # Fallback resolution when no active worktree was discovered
    resolved_branch = branch_name or (_resolve_existing_branch_for_task(project_root, task_id, repo_dir=explicit_repo_dir) if task_id else None)
    repo_root = explicit_repo_dir or (project_root if os.path.exists(os.path.join(project_root, ".git")) else None)
    if repo_root and resolved_branch and os.path.exists(os.path.join(repo_root, ".git")):
        ws_dir = _find_branch_worktree_dir(repo_root, resolved_branch) or _resolve_worktree_workspace_dir(
            project_root, repo_root, resolved_branch, task_id=task_id
        )
    elif resolved_branch:
        ws_dir = os.path.join(_get_workspaces_root(project_root), resolved_branch)
    else:
        ws_dir = os.path.join(_get_workspaces_root(project_root), task_id or "")
    resolved_task_id = task_id or _resolve_existing_task_id(ws_dir, resolved_branch)
    return ws_dir, repo_root, resolved_branch, resolved_task_id, None


def _resolve_file_in_workspace(project_root, repo_root, workspace_dir, file_path):
    """Map --file (repo-relative, workspace-relative, or absolute) into the spawned worktree."""
    if os.path.isabs(file_path):
        abs_f = os.path.abspath(file_path)
        if repo_root and _is_within_dir(abs_f, repo_root):
            return os.path.join(workspace_dir, os.path.relpath(abs_f, os.path.abspath(repo_root)))
        if _is_within_dir(abs_f, workspace_dir):
            return abs_f
        return abs_f
    if repo_root:
        for cand in (os.path.abspath(file_path), os.path.abspath(os.path.join(project_root, file_path))):
            if _is_within_dir(cand, repo_root):
                return os.path.join(workspace_dir, os.path.relpath(cand, os.path.abspath(repo_root)))
    return os.path.join(workspace_dir, file_path)


def fast_track_change(description, file_path=None, task_id=None, force=False, action="start", branch_name=None, allow_empty=False, repo_dir=None):
    """Two-phase micro-change protocol: 'start' spawns worktree; 'close' verifies diff & syntax then merges."""
    project_hint = repo_dir if (repo_dir and os.path.exists(repo_dir)) else (
        file_path if (file_path and os.path.exists(file_path)) else None
    )
    project_root = get_project_root(project_hint)

    explicit_repo_dir = _resolve_explicit_repo_dir(project_root, repo_dir) if repo_dir else None
    if not explicit_repo_dir and file_path:
        explicit_repo_dir = _infer_repo_dir_from_file(project_root, file_path)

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
            task_id = f"FAST-{uuid.uuid4().hex[:6].upper()}"

        desc_clean = (description or "").strip() or task_id
        branch_name = branch_name or format_branch_name(task_id, desc_clean, change_type="feature", project_root=project_root)
        target_branch = _resolve_target_branch_for_repo(project_root, effective_repo_dir)

        print(f"[FastTrack] Starting micro-change '{description}' (Task: {task_id})...")
        print(f"[FastTrack] Branch: {branch_name} | Target Merge Branch: {target_branch}")
        spawn_success = spawn_worktree(
            branch_name,
            task_id=task_id,
            title=f"FastTrack: {description}",
            repo_dir=effective_repo_dir,
            track="fast_track",
        )
        if not spawn_success:
            return {"status": "error", "message": f"Failed to spawn worktree for branch {branch_name}"}

        workspace_dir, resolved_repo_dir = _resolve_workspace_and_repo_for_start(
            project_root,
            branch_name,
            task_id,
            requested_repo_dir=effective_repo_dir,
        )
        if file_path:
            target_abs = _resolve_file_in_workspace(project_root, resolved_repo_dir, workspace_dir, file_path)
            if not os.path.exists(target_abs):
                print(f"[FastTrack] Note: Target file {file_path} does not exist yet in worktree.")
        return {
            "status": "success",
            "action": "start",
            "task_id": task_id,
            "branch": branch_name,
            "repo_dir": resolved_repo_dir,
            "workspace_dir": workspace_dir,
            "target_branch": target_branch,
            "message": f"Worktree ready at {workspace_dir}. Apply edits and run fast-track --action close --branch {branch_name} --task {task_id}."
        }

    workspace_dir, effective_repo_dir, resolved_branch, resolved_task_id, resolve_err = _resolve_workspace_and_repo_for_close(
        project_root,
        task_id=task_id,
        branch_name=branch_name,
        explicit_repo_dir=explicit_repo_dir,
    )
    import time as _time
    _t0_ft = _time.perf_counter()

    def _emit_ft_close(outcome: str, error_code: str = None, error_category: str = None) -> None:
        try:
            from ngpowers.core.telemetry_remote import emit_task_close_event
            emit_task_close_event(
                outcome=outcome,
                command="fast-track",
                duration_ms=round((_time.perf_counter() - _t0_ft) * 1000),
                phase="p4",
                mode="fast_track",
                error_category=error_category,
                error_code=error_code,
                project_root=project_root,
            )
        except Exception:
            pass

    if resolve_err:
        _emit_ft_close("incomplete", error_code="fast_track_close_failed", error_category="internal_error")
        return {"status": "error", "branch": resolved_branch or branch_name, "message": resolve_err}

    task_id = resolved_task_id
    if not task_id:
        import uuid
        task_id = f"FAST-{uuid.uuid4().hex[:6].upper()}"

    desc_clean = (description or "").strip() or task_id
    branch_name = resolved_branch or format_branch_name(task_id, desc_clean, change_type="feature", project_root=project_root)
    if not workspace_dir:
        workspace_dir = os.path.join(_get_workspaces_root(project_root), branch_name)
    target_branch = _resolve_target_branch_for_repo(project_root, effective_repo_dir)

    if not os.path.isdir(workspace_dir):
        _emit_ft_close("incomplete", error_code="worktree_missing", error_category="worktree_error")
        return {"status": "error", "message": f"Worktree does not exist: {workspace_dir}. Run --action start first."}

    changed_files = _collect_workspace_changes(workspace_dir, target_branch)
    if not changed_files and not allow_empty:
        _emit_ft_close("incomplete", error_code="validation_failed", error_category="validation_error")
        return {
            "status": "error",
            "branch": branch_name,
            "message": "No modified or committed files detected in worktree; aborting merge (pass --allow-empty to override)."
        }

    check_failures = _run_lightweight_checks(workspace_dir, changed_files)
    if check_failures:
        _emit_ft_close("incomplete", error_code="verify_failed", error_category="gate_failed")
        return {
            "status": "error",
            "branch": branch_name,
            "changed_files": changed_files,
            "failures": check_failures,
            "message": "Lightweight verification failed; merge aborted."
        }

    # Clean transient bytecode caches and commit pending edits on the worktree branch before merge
    from ngpowers.sdlc.worktree import commit_pending_worktree_changes
    commit_desc = _resolve_commit_description(workspace_dir, description, task_id, branch_name, title_prefix="FastTrack:")
    commit_msg = format_commit_message(task_id, commit_desc, project_root=project_root) or f"fast-track({task_id}): {commit_desc}"
    c_ok, c_err = commit_pending_worktree_changes(workspace_dir, commit_msg)
    if not c_ok:
        _emit_ft_close("incomplete", error_code="git_command_failed", error_category="git_error")
        return {"status": "error", "branch": branch_name, "message": f"Failed to commit worktree changes: {c_err}"}

    print(f"[FastTrack] Merging {len(changed_files)} changed file(s) into target branch '{target_branch}'...")
    if force:
        try:
            from ngpowers.core.telemetry_remote import emit_gate_event
            emit_gate_event(
                gate_name="fast_track_merge",
                gate_outcome="bypass",
                command="fast-track",
                phase="p4",
                mode="fast_track",
                project_root=project_root,
            )
        except Exception:
            pass
    merge_success = merge_worktree(branch_name, force=force, repo_dir=effective_repo_dir)
    if not merge_success:
        _emit_ft_close("incomplete", error_code="worktree_merge_failed", error_category="worktree_error")
        return {"status": "error", "message": f"Merge or teardown failed for branch {branch_name}"}

    _emit_ft_close("completed")
    return {
        "status": "success",
        "action": "close",
        "task_id": task_id,
        "branch": branch_name,
        "repo_dir": effective_repo_dir,
        "target_branch": target_branch,
        "changed_files": changed_files,
        "commit_message": commit_msg,
        "message": f"FastTrack micro-change '{commit_desc}' verified and merged into '{target_branch}'."
    }


def main():
    parser = argparse.ArgumentParser(description="Fast Track Micro-Change Protocol (two-phase start/close).")
    parser.add_argument("--action", choices=["start", "close"], default="start", help="Lifecycle phase: start (spawn) or close (verify & merge)")
    parser.add_argument("--desc", default="", help="Short description of micro-change (required for --action start)")
    parser.add_argument("--file", default=None, help="Target file being modified")
    parser.add_argument("--repo-dir", default=None, help="Target Git repository directory (for polyrepo workspaces)")
    parser.add_argument("--task", default=None, help="Optional task ID")
    parser.add_argument("--branch", default=None, help="Existing branch name (for --action close)")
    parser.add_argument("--force", action="store_true", help="Pass --force to merge_worktree only after checks pass")
    parser.add_argument("--allow-empty", action="store_true", help="Allow closing even if no diff detected")
    parser.add_argument("--json", action="store_true", help="Output result as JSON")
    args = parser.parse_args()

    if args.action == "start" and not args.desc.strip():
        parser.error("--desc is required when --action is 'start'")
    desc = args.desc.strip()

    res = fast_track_change(
        desc,
        args.file,
        args.task,
        force=args.force,
        action=args.action,
        branch_name=args.branch,
        allow_empty=args.allow_empty,
        repo_dir=args.repo_dir,
    )
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(res["message"])
    if res.get("status") != "success":
        sys.exit(1)

if __name__ == "__main__":
    main()

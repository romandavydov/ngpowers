"""Pre-archival gates, commit helpers, and wave/stream merge logic for git worktrees."""

import json
import os
import shutil
import sqlite3
import sys

from ngpowers.core.config import get_docs_config, get_docs_path
from ngpowers.core.task_lifecycle import TaskLifecycleFSM
from ngpowers.sdlc.worktree_fs import (
    _find_branch_worktree_dir,
    _get_git_repo_root,
    _get_workspaces_root,
    _resolve_repo_dir,
    _resolve_worktree_workspace_dir,
    _validate_branch_name,
    get_project_root,
    resolve_db_path,
    run_cmd,
)


INTERNAL_WORKTREE_FILES = frozenset({".ngpowers_task.json", ".ngpowers_handoff.json"})

INTERNAL_NGPOWERS_STATE_FILES = frozenset({
    "state.db",
    "state.db-wal",
    "state.db-shm",
    "state.db-journal",
    "telemetry.jsonl",
    "audit.jsonl",
    "events.db",
    "events.db-wal",
    "events.db-shm",
    ".installed_manifest.json",
})

INTERNAL_NGPOWERS_SUBDIRS = frozenset({
    "workspaces",
    "reports",
    "inbox",
    "backups",
})

def _is_ignorable_worktree_path(rel_path: str) -> bool:
    """Return True for NGPowers internal manifests, runtime state/telemetry, and Python cache files."""
    norm = rel_path.replace("\\", "/").strip().strip('"')
    if " -> " in norm:
        norm = norm.split(" -> ", 1)[-1].strip().strip('"')
    norm_clean = norm.rstrip("/")
    base = os.path.basename(norm_clean)
    if base in INTERNAL_WORKTREE_FILES or norm_clean.endswith(".pyc"):
        return True
    parts = [p for p in norm_clean.split("/") if p]
    if any(p in ("__pycache__", ".pytest_cache") for p in parts):
        return True
    for idx, part in enumerate(parts):
        if part in (".ngpowers", ".agents") and idx + 1 < len(parts):
            sub = parts[idx + 1]
            if base in INTERNAL_NGPOWERS_STATE_FILES or sub in INTERNAL_NGPOWERS_SUBDIRS:
                return True
    return False

def commit_pending_worktree_changes(workspace_dir: str, commit_message: str):
    """Clean transient bytecode caches and commit pending worktree changes before merge."""
    for root_dir, dirs, _ in os.walk(workspace_dir):
        if "__pycache__" in dirs:
            shutil.rmtree(os.path.join(root_dir, "__pycache__"), ignore_errors=True)
    ok_st, st_out, _ = run_cmd(["git", "status", "--porcelain", "-uall"], cwd=workspace_dir)
    if not ok_st or not st_out.strip():
        return True, ""
    pending = [
        ln for ln in st_out.splitlines()
        if len(ln) > 3 and not _is_ignorable_worktree_path(ln[3:].strip().strip('"'))
    ]
    if not pending:
        return True, ""
    run_cmd(
        [
            "git",
            "add",
            "-A",
            "--",
            ".",
            ":!.ngpowers_task.json",
            ":!.ngpowers_handoff.json",
            ":!.ngpowers/state.db",
            ":!.ngpowers/state.db-wal",
            ":!.ngpowers/state.db-shm",
            ":!.ngpowers/state.db-journal",
            ":!.ngpowers/telemetry.jsonl",
        ],
        cwd=workspace_dir,
    )
    c_ok, _, c_err = run_cmd(["git", "commit", "--no-verify", "-m", commit_message], cwd=workspace_dir)
    return bool(c_ok), c_err

def _verify_single_repo_pre_archival_gate(
    repo_root: str,
    branch_name: str,
    force: bool = False,
    workspace_root=None,
    component=None,
    skip_push: bool = False,
    verbose: bool = True,
):
    """Run Pre-Archival Safety Gate checks against a concrete Git repository root."""
    cfg_root = workspace_root or repo_root

    def _log(msg: str, *, err: bool = False) -> None:
        if verbose:
            print(msg, file=sys.stderr if err else sys.stdout)

    # 1. Check branch existence and dedicated worktree checkouts BEFORE touching repo_root working tree
    branch_exists, _, _ = run_cmd(
        ["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{branch_name}"],
        cwd=repo_root,
        quiet=True,
    )
    wt_checkout = _find_branch_worktree_dir(repo_root, branch_name)
    legacy_ws = os.path.join(_get_workspaces_root(cfg_root), branch_name)
    has_wt_checkout = bool(wt_checkout and os.path.exists(wt_checkout))
    has_legacy_ws = os.path.exists(legacy_ws)

    if not branch_exists and not has_wt_checkout and not has_legacy_ws:
        _log(f"Branch '{branch_name}' does not exist in local Git repository '{repo_root}'. Skipping merge check.")
        return True, "Branch does not exist"

    # 2. Determine target_branch dynamically from config.yml (component-aware in polyrepos)
    target_branch = "master"
    try:
        from ngpowers.core.config import get_target_branch, resolve_repo_target_branch
        cfg_branch = resolve_repo_target_branch(repo_root, cfg_root, component=component) or get_target_branch(cfg_root, component=component)
        if cfg_branch:
            target_branch = cfg_branch
    except Exception:
        pass
    target_branch = _validate_branch_name(target_branch)

    # Auto-fallback if target_branch doesn't exist locally but develop/master/main does
    has_target, _, _ = run_cmd(["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{target_branch}"], cwd=repo_root, quiet=True)
    if not has_target:
        for alt_branch in ("develop", "master", "main", "trunk", "dev"):
            if alt_branch != target_branch:
                has_alt, _, _ = run_cmd(["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{alt_branch}"], cwd=repo_root, quiet=True)
                if has_alt:
                    target_branch = alt_branch
                    break

    # 3. Check if branch_name is already an ancestor of target_branch (merged)
    is_ancestor = False
    if branch_exists:
        is_ancestor, _, _ = run_cmd(
            ["git", "merge-base", "--is-ancestor", f"refs/heads/{branch_name}", f"refs/heads/{target_branch}"],
            cwd=repo_root,
            quiet=True,
        )

    # 4. Dirty check: always inspect dedicated worktrees; only require repo_root to be clean if
    # repo_root itself is checked out on branch_name or branch_name still needs merging into target_branch.
    if has_wt_checkout:
        check_dir = wt_checkout
        must_dirty_check = True
    elif has_legacy_ws:
        check_dir = legacy_ws
        must_dirty_check = True
    else:
        check_dir = repo_root
        cur_ok, cur_out, _ = run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=repo_root, quiet=True)
        current_branch = cur_out.strip() if cur_ok else ""
        must_dirty_check = (current_branch == branch_name) or (not is_ancestor)

    if must_dirty_check:
        success, stdout, _ = run_cmd(["git", "status", "--porcelain", "-uall"], cwd=check_dir, quiet=True)
        if success and stdout.strip():
            dirty_lines = [
                ln for ln in stdout.splitlines()
                if len(ln) > 3 and not _is_ignorable_worktree_path(ln[3:].strip().strip('"'))
            ]
            if dirty_lines:
                _log(f"[ERROR] Pre-Archival Gate Failed: Worktree for branch '{branch_name}' in '{repo_root}' has uncommitted changes:", err=True)
                for line in dirty_lines[:10]:
                    _log(f"   {line}", err=True)
                if len(dirty_lines) > 10:
                    _log(f"   ... and {len(dirty_lines) - 10} more files", err=True)
                if not force:
                    _log("Please commit or stash your changes in the worktree before archiving/removing.", err=True)
                    return False, f"Uncommitted changes in worktree ({os.path.basename(repo_root)})"
                else:
                    _log("Warning: Force flag set. Proceeding despite uncommitted changes.", err=True)

    if not branch_exists:
        _log(f"Branch '{branch_name}' does not exist in local Git repository '{repo_root}'. Skipping merge check.")
        return True, "Branch does not exist"

    # 5. Merge branch_name into target_branch if not already merged
    if not is_ancestor:
        _log(f"Branch '{branch_name}' is not yet merged into target branch '{target_branch}' in '{repo_root}'. Merging locally now...")
        co_ok, _, co_err = run_cmd(["git", "switch", target_branch], cwd=repo_root, quiet=not verbose)
        if co_ok:
            merged_ok, stdout, stderr = run_cmd(
                ["git", "merge", branch_name, "--no-ff", "-m", f"Merge branch '{branch_name}' into {target_branch}"],
                cwd=repo_root,
                quiet=not verbose,
            )
        else:
            merged_ok, stderr = False, co_err
        if not merged_ok:
            _log(f"[ERROR] Pre-Archival Gate Failed: Cannot automatically merge branch '{branch_name}' into '{target_branch}': {stderr}", err=True)
            if not force:
                return False, f"Merge conflict when merging '{branch_name}' into '{target_branch}'"
        else:
            _log(f"[OK] Successfully merged '{branch_name}' into target branch '{target_branch}'.")

    # 6. Remote Sync Check
    if skip_push:
        _log(f"[OK] Local merge mode: skipping remote push for target branch '{target_branch}' in '{repo_root}'.")
    else:
        has_remote, remote_out, _ = run_cmd(["git", "remote"], cwd=repo_root, quiet=True)
        if has_remote and "origin" in remote_out.split():
            _log(f"Checking remote sync with origin for target branch '{target_branch}' in '{repo_root}'...")
            push_ok, _, push_err = run_cmd(["git", "push", "origin", target_branch], cwd=repo_root, quiet=not verbose)
            if push_ok:
                _log(f"[OK] Successfully pushed '{target_branch}' to origin.")
            else:
                _log(f"Warning: Failed to push '{target_branch}' to origin: {push_err}", err=True)
                if not force:
                    _log("Tip: Use --force if you want to bypass remote push requirement.", err=True)
                    return False, "Failed to push target_branch to remote origin"
        else:
            _log(f"[OK] Local repository: no origin remote configured. Local merge into '{target_branch}' complete.")

    return True, "Gate passed"

def verify_pre_archival_gate(branch_name, force=False, repo_dir=None, workspace_root=None, component=None, skip_push=False, verbose=True):
    """
    Pre-Archival Safety Gate (supports both single-repo and polyrepo workspaces):
    1. Checks for uncommitted changes in the worktree workspace (Dirty Check).
    2. Resolves target_branch dynamically from config.yml via load_config.py.
    3. Ensures local merge into target_branch (or attempts merge).
    4. If remote 'origin' is configured and skip_push is False, pushes target_branch to origin.
    Returns (True, msg) if gate passed or merged successfully, (False, error_msg) if blocked.
    """
    branch_name = _validate_branch_name(branch_name)
    resolved_repo = _resolve_repo_dir(repo_dir) if repo_dir else None
    if resolved_repo and os.path.exists(os.path.join(resolved_repo, ".git")):
        return _verify_single_repo_pre_archival_gate(
            resolved_repo,
            branch_name,
            force=force,
            workspace_root=workspace_root,
            component=component,
            skip_push=skip_push,
            verbose=verbose,
        )

    project_root = get_project_root(repo_dir)
    if os.path.exists(os.path.join(project_root, ".git")):
        return _verify_single_repo_pre_archival_gate(
            project_root,
            branch_name,
            force=force,
            workspace_root=workspace_root or project_root,
            component=component,
            skip_push=skip_push,
            verbose=verbose,
        )

    # Polyrepo workspace: root has no .git, so resolve child Git repositories containing branch_name
    ws_root = os.path.abspath(workspace_root or repo_dir or project_root)
    try:
        from ngpowers.core.config import discover_git_repos
        child_repos = discover_git_repos(ws_root)
    except Exception:
        child_repos = []

    if not child_repos:
        return True, "Not a git repository"

    matched_repos = []
    for repo in child_repos:
        r_path = repo["path"]
        has_br, _, _ = run_cmd(["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{branch_name}"], cwd=r_path, quiet=True)
        if has_br:
            matched_repos.append(repo)

    if not matched_repos:
        return True, f"Branch '{branch_name}' does not exist in any discovered component repository"

    for repo in matched_repos:
        comp_name = component or repo.get("component")
        ok, msg = _verify_single_repo_pre_archival_gate(
            repo["path"],
            branch_name,
            force=force,
            workspace_root=ws_root,
            component=comp_name,
            skip_push=skip_push,
            verbose=verbose,
        )
        if not ok:
            label = comp_name or os.path.basename(repo["path"])
            return False, f"[{label}] {msg}"

    return True, f"Gate passed ({len(matched_repos)} component repo(s))"

def merge_worktree(branch_name, force=False, repo_dir=None, local_merge=False):
    """Full lifecycle merge: Verification -> Merge/PR Push -> Task Archival -> Worktree Removal."""
    from ngpowers.sdlc.worktree import remove_worktree
    branch_name = _validate_branch_name(branch_name)
    project_root = get_project_root(repo_dir)
    git_root = _get_git_repo_root(repo_dir)
    db_path = resolve_db_path(repo_dir)

    task_id = None
    if os.path.exists(db_path):
        conn = None
        try:
            import sqlite3
            conn = sqlite3.connect(db_path, timeout=30.0)
            conn.execute("PRAGMA busy_timeout = 30000;")
            cursor = conn.cursor()
            row = cursor.execute("SELECT task_id FROM tasks WHERE branch_name = ?;", (branch_name,)).fetchone()
            if row and row[0]:
                task_id = row[0]
            else:
                wt_row = cursor.execute(
                    "SELECT task_id FROM task_worktrees WHERE branch_name = ? ORDER BY id DESC LIMIT 1;",
                    (branch_name,),
                ).fetchone()
                if wt_row and wt_row[0]:
                    task_id = wt_row[0]
        except Exception as e:
            print(f"Warning DB query error: {e}", file=sys.stderr)
        finally:
            if conn:
                conn.close()

    is_fast_track = bool(
        (task_id and (task_id.startswith("FAST-") or task_id.startswith("HOTFIX-")))
        or branch_name.startswith(("fast-track/", "hotfix/"))
    )
    if not is_fast_track and task_id and os.path.exists(db_path):
        try:
            from ngpowers.core.state_db import StateDB
            with StateDB(db_path) as db_tr:
                is_fast_track = (db_tr.get_task_track(task_id) or "").lower() in ("fast_track", "lite", "hotfix")
        except Exception:
            pass

    # 1. Verification Gate
    if task_id and not force and not is_fast_track:
        try:
            from ngpowers.specs.validate_verify import validate_verify
            res = validate_verify(task_id, project_root, db_path)
            if not res.get("passed"):
                print(f"Error: Cannot merge branch '{branch_name}'. Phase 4 Verification Gate failed for task '{task_id}'.", file=sys.stderr)
                print(f"Details: {res.get('message')}", file=sys.stderr)
                print("Use --force to bypass verification gate if needed.", file=sys.stderr)
                return False
            print(f"[OK] Phase 4 Verification Gate passed for task {task_id}.")
        except Exception as e:
            fail_mode = "closed"
            try:
                from ngpowers.core.config import get_governance_config
                fail_mode = str(get_governance_config(project_root).get("fail_mode", "closed")).strip().lower()
            except Exception:
                fail_mode = "closed"
            if fail_mode == "closed":
                print(f"Error: Phase 4 Verification Gate error under governance.fail_mode=closed: {e}", file=sys.stderr)
                print("Use --force to bypass verification gate if needed.", file=sys.stderr)
                return False
            print(f"Warning: Verification gate check error: {e}", file=sys.stderr)

    # 2. Determine target_branch & PR policy from config.yml
    target_branch = "main"
    use_pr = False
    try:
        from ngpowers.core.config import get_target_branch, resolve_repo_target_branch, should_use_pull_requests
        target_branch = resolve_repo_target_branch(git_root, project_root) or get_target_branch(project_root)
        use_pr = should_use_pull_requests(project_root)
    except Exception:
        pass

    target_branch = _validate_branch_name(target_branch)

    # If use_pull_requests is enabled, not local_merge, and 'origin' remote exists -> push branch for PR
    if use_pr and not local_merge:
        has_origin, origin_url, _ = run_cmd(["git", "remote", "get-url", "origin"], cwd=git_root)
        if has_origin and origin_url.strip():
            push_ok, _, push_err = run_cmd(["git", "push", "-u", "origin", branch_name], cwd=git_root)
            if not push_ok:
                print(f"Error pushing branch '{branch_name}' to origin for PR: {push_err}", file=sys.stderr)
                return False
            pr_meta = {
                "mode": "pull_request",
                "branch": branch_name,
                "target_branch": target_branch,
                "remote": origin_url.strip(),
                "task_id": task_id,
                "message": f"Branch '{branch_name}' pushed to origin. Open PR against '{target_branch}'.",
            }
            import json as _json
            print(_json.dumps(pr_meta, indent=2, ensure_ascii=False))
            return True

    # 3. Perform local Git Merge into target_branch
    print(f"Merging branch '{branch_name}' into target branch '{target_branch}'...")
    co_ok, _, co_err = run_cmd(["git", "switch", target_branch], cwd=git_root)
    if not co_ok:
        print(f"Error checking out '{target_branch}': {co_err}", file=sys.stderr)
        return False
    success, stdout, stderr = run_cmd(["git", "merge", branch_name, "--no-ff", "-m", f"Merge branch '{branch_name}' into {target_branch}"], cwd=git_root)
    if not success:
        print(f"Error merging branch '{branch_name}' into '{target_branch}': {stderr}", file=sys.stderr)
        return False
    print(f"[OK] Successfully merged '{branch_name}' into '{target_branch}'.")

    # 3.1. Automatically sync Delta Specs into Living Baseline Spec if present
    try:
        from ngpowers.specs.sync_delta_spec import DeltaSpecSyncer
        active_rel = "docs/active"
        try:
            from ngpowers.core.config import get_docs_path
            active_rel = get_docs_path("active", project_root)
        except Exception:
            pass
        syncer = DeltaSpecSyncer(project_root=project_root)
        delta_candidates = []
        if task_id:
            active_dir = os.path.join(project_root, active_rel, task_id)
            if os.path.isfile(db_path):
                try:
                    from ngpowers.core.state_db import StateDB
                    with StateDB(db_path) as db_art:
                        art_res = db_art.get_artifact_dir(task_id)
                    if art_res.get("status") == "success" and art_res.get("artifact_dir"):
                        raw_art = art_res["artifact_dir"]
                        active_dir = raw_art if os.path.isabs(raw_art) else os.path.join(project_root, raw_art)
                except Exception:
                    pass
            if os.path.isdir(active_dir):
                for root, _, files in os.walk(active_dir):
                    for f in files:
                        if f.endswith(".delta.md"):
                            delta_candidates.append(os.path.join(root, f))
        for d_path in delta_candidates:
            if os.path.isfile(d_path):
                sync_res = syncer.sync_scenarios(d_path)
                print(
                    f"[OK] Delta Spec '{os.path.basename(d_path)}' synced into baseline: "
                    f"{sync_res.get('added_count', 0)} added, {sync_res.get('modified_count', 0)} modified, "
                    f"{sync_res.get('removed_count', 0)} removed."
                )
    except Exception as e:
        print(f"Warning: Delta spec sync error: {e}", file=sys.stderr)

    # 4. Archive task if task_id exists (skip full artifact archival for FastTrack micro-changes without artifact dir)
    if task_id:
        try:
            if is_fast_track:
                from ngpowers.core.state_db import StateDB
                with StateDB(db_path) as db_ft:
                    db_ft.update_task_state(task_id, phase=4, status="completed")
                print(f"[OK] Lightweight task {task_id} marked completed.")
            else:
                from ngpowers.sdlc.archive_task import archive_task
                arc_res = archive_task(task_id, project_root, db_path, skip_push=local_merge)
                arc_status = arc_res.get("status")
                if arc_status == "success":
                    print(f"[OK] Task {task_id} archived: {arc_res.get('archived_dir', arc_status)}")
                else:
                    print(f"[WARN] Task {task_id} archival failed ({arc_status}): {arc_res.get('message', '')}", file=sys.stderr)
        except Exception as e:
            print(f"Warning: Archival error for task {task_id}: {e}", file=sys.stderr)

    # 5. Remove worktree
    removed = remove_worktree(branch_name, repo_dir, force=force, skip_push=local_merge)
    if not removed:
        print(f"Error: Merged '{branch_name}' but failed to remove worktree cleanly.", file=sys.stderr)
        return False
    try:
        from ngpowers.sdlc.repo_skeletonizer import refresh_component_code_maps
        refresh_component_code_maps([os.path.basename(os.path.normpath(git_root))], project_root=project_root)
    except Exception:
        pass
    print(f"[OK] Full lifecycle merge complete for branch '{branch_name}'.")
    return True

def _resolve_wave_task_ids(task_ids=None, epic=None, project_root=None, db_path=None):
    ordered = []
    seen = set()
    if task_ids:
        raw_items = [task_ids] if isinstance(task_ids, str) else list(task_ids)
        for item in raw_items:
            for part in str(item or "").split(","):
                tid = part.strip()
                if tid and tid.upper() not in seen:
                    seen.add(tid.upper())
                    ordered.append(tid)
        return ordered

    if epic and db_path and os.path.isfile(db_path):
        from ngpowers.core.state_db import StateDB
        pat = f"%{str(epic).strip()}%"
        with StateDB(db_path) as db:
            rows = db.run_query(
                """
                SELECT t.task_id
                FROM tasks t
                LEFT JOIN task_artifacts ta ON t.task_id = ta.task_id
                WHERE LOWER(COALESCE(t.status, 'active')) NOT IN ('completed', 'archived', 'closed', 'merged', 'cancelled')
                  AND (COALESCE(t.sdd_spec_id, '') LIKE ? OR COALESCE(ta.artifact_dir, '') LIKE ?)
                ORDER BY t.created_at ASC, t.task_id ASC;
                """,
                (pat, pat),
                fetch_all=True,
            ) or []
        for r in rows:
            tid = str(r[0] or "").strip()
            if tid and tid.upper() not in seen:
                seen.add(tid.upper())
                ordered.append(tid)
    return ordered

def check_branch_behind_target(repo_abs: str, branch_name: str, target_branch: str) -> int:
    """Return how many local commits branch_name is behind target_branch or cached origin/target_branch (offline, 0 on error)."""
    if not repo_abs or not branch_name or not target_branch or branch_name == target_branch:
        return 0

    def _count_behind(ref_name: str) -> int:
        ok, out, _ = run_cmd(
            ["git", "rev-list", "--count", f"{branch_name}..{ref_name}"],
            cwd=repo_abs,
            quiet=True,
        )
        if not ok:
            return 0
        try:
            return max(0, int((out or "").strip()))
        except ValueError:
            return 0

    local_behind = _count_behind(target_branch)
    remote_behind = 0
    has_remote_ref, _, _ = run_cmd(
        ["git", "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{target_branch}"],
        cwd=repo_abs,
        quiet=True,
    )
    if has_remote_ref:
        remote_behind = _count_behind(f"origin/{target_branch}")
    return max(local_behind, remote_behind)


def merge_wave(task_ids=None, epic=None, project_root=None, force=False, local_merge=False, as_json=False):
    """Synchronously validate and merge an ordered wave of lockstep tasks across polyrepo worktrees."""
    from ngpowers.sdlc.worktree import remove_worktree
    root = os.path.abspath(project_root or get_project_root())
    db_path = resolve_db_path(root)
    ordered_tasks = _resolve_wave_task_ids(task_ids=task_ids, epic=epic, project_root=root, db_path=db_path)
    if not ordered_tasks:
        payload = {
            "status": "error",
            "passed": False,
            "message": "No tasks specified or active tasks matched for merge-wave.",
        }
        if as_json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            print(payload["message"], file=sys.stderr)
        return payload

    if not os.path.isfile(db_path):
        payload = {"status": "error", "passed": False, "message": f"state.db not found at {db_path}"}
        if as_json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            print(payload["message"], file=sys.stderr)
        return payload

    from ngpowers.core.config import find_task_worktrees, resolve_repo_target_branch, should_use_pull_requests
    from ngpowers.core.state_db import StateDB

    with StateDB(db_path) as db:
        use_pr = should_use_pull_requests(root)

        # Phase A: Pre-flight validation across ALL tasks in the wave (zero mutations)
        wave_plan = []
        preflight_errors = []
        base_branch_warnings = []
        for tid in ordered_tasks:
            if hasattr(db, "reconcile_task_worktrees"):
                db.reconcile_task_worktrees(project_root=root, task_id=tid)
            reg_wts = db.get_task_worktrees(tid, active_only=True) if hasattr(db, "get_task_worktrees") else []
            db_branch = db.get_task_branch(tid) if hasattr(db, "get_task_branch") else ""

            wt_targets = []
            seen_wt = set()
            for rwt in reg_wts:
                r_raw = str(rwt.get("repo_dir") or ".")
                r_abs = os.path.abspath(r_raw if os.path.isabs(r_raw) else os.path.join(root, r_raw))
                w_raw = str(rwt.get("worktree_path") or "")
                w_abs = os.path.abspath(w_raw if os.path.isabs(w_raw) else os.path.join(root, w_raw)) if w_raw else ""
                br = str(rwt.get("branch_name") or db_branch or "").strip()
                key = (os.path.normcase(r_abs), br)
                if br and key not in seen_wt:
                    seen_wt.add(key)
                    wt_targets.append({
                        "repo_abs": r_abs,
                        "worktree_path": w_abs,
                        "branch_name": br,
                        "component": rwt.get("component") or None,
                    })

            if not wt_targets and db_branch:
                for dwt in find_task_worktrees(root, task_id=tid, branch_name=db_branch, resolved_db=db_path):
                    r_abs = os.path.abspath(dwt.get("repo_root") or root)
                    w_abs = os.path.abspath(dwt["path"])
                    key = (os.path.normcase(r_abs), db_branch)
                    if key not in seen_wt:
                        seen_wt.add(key)
                        wt_targets.append({
                            "repo_abs": r_abs,
                            "worktree_path": w_abs,
                            "branch_name": db_branch,
                            "component": dwt.get("component") or None,
                        })

            if not wt_targets:
                preflight_errors.append(f"{tid}: no active worktree or branch found")
                continue

            track = (db.get_task_track(tid) or "").strip().lower()
            is_fast = tid.startswith(("FAST-", "HOTFIX-")) or track in ("fast_track", "lite", "hotfix")
            if not force:
                for wt in wt_targets:
                    w_dir = wt["worktree_path"]
                    if w_dir and os.path.isdir(w_dir):
                        ok_st, st_out, _ = run_cmd(["git", "status", "--porcelain", "-uall"], cwd=w_dir, quiet=True)
                        if ok_st and st_out.strip():
                            dirty = [
                                ln for ln in st_out.splitlines()
                                if len(ln) > 3 and not _is_ignorable_worktree_path(ln[3:].strip().strip('"'))
                            ]
                            if dirty:
                                preflight_errors.append(
                                    f"{tid} ({os.path.basename(wt['repo_abs'])}): uncommitted changes in worktree ({len(dirty)} file(s))"
                                )
                if not is_fast:
                    try:
                        from ngpowers.specs.validate_verify import validate_verify
                        v_res = validate_verify(tid, root, db_path)
                        if not v_res.get("passed"):
                            preflight_errors.append(f"{tid}: verify gate failed — {v_res.get('message')}")
                    except Exception as exc:
                        preflight_errors.append(f"{tid}: verify gate error — {exc}")

            for wt in wt_targets:
                t_br = _validate_branch_name(resolve_repo_target_branch(wt["repo_abs"], root, component=wt["component"]))
                ok_loc, out_loc, _ = run_cmd(
                    ["git", "rev-list", "--count", f"{wt['branch_name']}..{t_br}"],
                    cwd=wt["repo_abs"],
                    quiet=True,
                )
                try:
                    local_behind = max(0, int((out_loc or "").strip())) if ok_loc else 0
                except ValueError:
                    local_behind = 0
                behind = check_branch_behind_target(wt["repo_abs"], wt["branch_name"], t_br)
                if behind > 0:
                    drift_ref = t_br if local_behind > 0 else f"origin/{t_br}"
                    base_branch_warnings.append(
                        f"{tid} ({os.path.basename(wt['repo_abs'])}): branch '{wt['branch_name']}' is {behind} commit(s) behind '{drift_ref}'; rebase/merge '{drift_ref}' and re-verify before merging if changes interact."
                    )
                    if not force:
                        clean_ok, _ = _check_branches_merge_clean(wt["repo_abs"], [drift_ref, wt["branch_name"]])
                        if not clean_ok:
                            preflight_errors.append(
                                f"{tid} ({os.path.basename(wt['repo_abs'])}): merge conflict with '{drift_ref}'; rebase/merge '{drift_ref}' and resolve conflicts before merge-wave."
                            )

            wave_plan.append({"task_id": tid, "targets": wt_targets, "is_fast": is_fast})

        if preflight_errors:
            payload = {
                "status": "blocked",
                "passed": False,
                "tasks": ordered_tasks,
                "preflight_errors": preflight_errors,
                "message": f"Wave merge aborted at pre-flight ({len(preflight_errors)} issue(s)); zero branches merged.",
            }
            if base_branch_warnings:
                payload["base_branch_warnings"] = base_branch_warnings
            if as_json:
                print(json.dumps(payload, indent=2, ensure_ascii=False))
            else:
                print(f"[BLOCKED] {payload['message']}", file=sys.stderr)
                for err in preflight_errors:
                    print(f"  - {err}", file=sys.stderr)
                for warn in base_branch_warnings:
                    print(f"  [WARN] {warn}", file=sys.stderr)
            return payload

        # Phase B: Ordered merge & archival across wave
        merged_tasks = []
        results = []
        for item in wave_plan:
            tid = item["task_id"]
            wt_targets = item["targets"]
            is_fast = item["is_fast"]
            task_mode = "local_merge"

            for wt in wt_targets:
                r_abs = wt["repo_abs"]
                br = wt["branch_name"]
                has_origin, _, _ = run_cmd(["git", "remote", "get-url", "origin"], cwd=r_abs, quiet=True)
                if use_pr and not local_merge and has_origin:
                    task_mode = "pull_request"
                    p_ok, _, p_err = run_cmd(["git", "push", "-u", "origin", br], cwd=r_abs)
                    if not p_ok:
                        payload = {
                            "status": "error",
                            "passed": False,
                            "failed_task": tid,
                            "merged_tasks": merged_tasks,
                            "results": results,
                            "message": f"Failed pushing '{br}' in '{r_abs}': {p_err}",
                        }
                        if as_json:
                            print(json.dumps(payload, indent=2, ensure_ascii=False))
                        return payload
                    continue

                t_br = _validate_branch_name(resolve_repo_target_branch(r_abs, root, component=wt["component"]))
                co_ok, _, co_err = run_cmd(["git", "switch", t_br], cwd=r_abs)
                if not co_ok:
                    payload = {
                        "status": "error",
                        "passed": False,
                        "failed_task": tid,
                        "merged_tasks": merged_tasks,
                        "results": results,
                        "message": f"Failed checking out '{t_br}' in '{r_abs}': {co_err}",
                    }
                    if as_json:
                        print(json.dumps(payload, indent=2, ensure_ascii=False))
                    return payload
                m_ok, _, m_err = run_cmd(
                    ["git", "merge", br, "--no-ff", "-m", f"Merge branch '{br}' into {t_br}"],
                    cwd=r_abs,
                )
                if not m_ok:
                    payload = {
                        "status": "error",
                        "passed": False,
                        "failed_task": tid,
                        "merged_tasks": merged_tasks,
                        "results": results,
                        "message": f"Merge conflict merging '{br}' into '{t_br}' in '{r_abs}': {m_err}",
                    }
                    if as_json:
                        print(json.dumps(payload, indent=2, ensure_ascii=False))
                    return payload

            if task_mode == "local_merge":
                if is_fast:
                    db.update_task_state(tid, phase=4, status="completed")
                else:
                    try:
                        from ngpowers.sdlc.archive_task import archive_task
                        arc_res = archive_task(tid, root, db_path, force=force, skip_push=local_merge)
                        if arc_res.get("status") != "success":
                            payload = {
                                "status": "error",
                                "passed": False,
                                "failed_task": tid,
                                "merged_tasks": merged_tasks,
                                "results": results,
                                "message": f"Archival failed for {tid}: {arc_res.get('message', '')}",
                            }
                            if as_json:
                                print(json.dumps(payload, indent=2, ensure_ascii=False))
                            return payload
                    except Exception as exc:
                        payload = {
                            "status": "error",
                            "passed": False,
                            "failed_task": tid,
                            "merged_tasks": merged_tasks,
                            "results": results,
                            "message": f"Archival exception for {tid}: {exc}",
                        }
                        if as_json:
                            print(json.dumps(payload, indent=2, ensure_ascii=False))
                        return payload

                for wt in wt_targets:
                    if wt["worktree_path"] and os.path.exists(wt["worktree_path"]):
                        remove_worktree(wt["branch_name"], repo_dir=wt["repo_abs"], force=True, skip_push=local_merge)

            merged_tasks.append(tid)
            results.append({"task_id": tid, "mode": task_mode, "worktrees": len(wt_targets), "status": "merged"})

    payload = {
        "status": "success",
        "passed": True,
        "merged_tasks": merged_tasks,
        "results": results,
        "message": f"Wave merge completed for {len(merged_tasks)} task(s): {', '.join(merged_tasks)}",
    }
    if base_branch_warnings:
        payload["base_branch_warnings"] = base_branch_warnings
    if as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(f"[OK] {payload['message']}")
        for warn in base_branch_warnings:
            print(f"  [WARN] {warn}", file=sys.stderr)
    return payload

_STREAM_MERGE_ORDER = {
    "foundation": 0,
    "dba": 1,
    "backend": 2,
    "frontend": 3,
    "tests": 4,
}

def _check_branches_merge_clean(repo_abs: str, branches: list) -> tuple:
    """Run zero-mutation merge conflict preflight across ordered branches using git merge-tree."""
    if len(branches) < 2:
        return True, []

    base_ref = branches[0]
    conflicts = []
    for next_br in branches[1:]:
        ok_mt, out_mt, err_mt = run_cmd(
            ["git", "merge-tree", "--write-tree", base_ref, next_br],
            cwd=repo_abs,
            quiet=True,
        )
        combined = f"{out_mt}\n{err_mt}"
        if ok_mt:
            continue
        if "unknown option" in combined.lower() or "usage:" in combined.lower():
            # Older Git fallback: 3-arg merge-tree against merge-base
            ok_mb, mb_out, _ = run_cmd(["git", "merge-base", base_ref, next_br], cwd=repo_abs, quiet=True)
            mb = mb_out.strip() if ok_mb and mb_out.strip() else base_ref
            _, legacy_out, _ = run_cmd(["git", "merge-tree", mb, base_ref, next_br], cwd=repo_abs, quiet=True)
            if "<<<<<<<" in legacy_out or "changed in both" in legacy_out:
                conflicts.append({"branches": [base_ref, next_br], "details": legacy_out[:400]})
            continue

        conflict_files = []
        for ln in combined.splitlines():
            if "CONFLICT" in ln:
                conflict_files.append(ln.strip())
        conflicts.append({
            "branches": [base_ref, next_br],
            "files": conflict_files,
            "details": combined.strip()[:400],
        })
    return len(conflicts) == 0, conflicts

def merge_streams(
    task_id: str,
    target_branch_name: str = None,
    force: bool = False,
    as_json: bool = False,
    project_root: str = None,
    db_path: str = None,
) -> dict:
    """Task Refinery: preflight and merge parallel stream worktrees for a single task into feat/<task_id>."""
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = db_path or resolve_db_path(root)
    if not os.path.isfile(resolved_db):
        payload = {"status": "error", "passed": False, "message": f"state.db not found at {resolved_db}"}
        if as_json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        return payload

    from ngpowers.core.config import resolve_repo_target_branch, validate_safe_identifier
    from ngpowers.core.state_db import StateDB

    clean_tid = validate_safe_identifier(task_id, "task_id")
    with StateDB(resolved_db) as db:
        if hasattr(db, "reconcile_task_worktrees"):
            db.reconcile_task_worktrees(project_root=root, task_id=clean_tid)

        all_wts = db.get_task_worktrees(clean_tid, active_only=True)
        stream_wts = [wt for wt in all_wts if str(wt.get("stream") or "").strip()]
        if not stream_wts:
            if all_wts:
                payload = {
                    "status": "noop",
                    "passed": True,
                    "task_id": clean_tid,
                    "merged_streams": [],
                    "integration_worktrees": [
                        {
                            "repo_dir": w["repo_dir"],
                            "branch_name": w["branch_name"],
                            "worktree_path": w["worktree_path"],
                        }
                        for w in all_wts
                    ],
                    "message": f"Task {clean_tid} already uses a unified worktree; no stream merge needed.",
                }
            else:
                payload = {
                    "status": "error",
                    "passed": False,
                    "task_id": clean_tid,
                    "message": f"No active worktrees found for task {clean_tid}.",
                }
            if as_json:
                print(json.dumps(payload, indent=2, ensure_ascii=False))
            return payload

        by_repo = {}
        for wt in stream_wts:
            r_raw = str(wt.get("repo_dir") or ".")
            r_abs = os.path.abspath(r_raw if os.path.isabs(r_raw) else os.path.join(root, r_raw))
            by_repo.setdefault(os.path.normcase(r_abs), {"repo_abs": r_abs, "repo_rel": r_raw, "streams": []})["streams"].append(wt)

        # Phase A: Zero-Mutation Preflight across all repos & streams
        preflight_errors = []
        conflict_reports = []
        for entry in by_repo.values():
            entry["streams"].sort(key=lambda w: (_STREAM_MERGE_ORDER.get((w.get("stream") or "").lower(), 99), w.get("stream") or ""))
            for wt in entry["streams"]:
                w_dir = wt.get("worktree_path") or ""
                w_abs = os.path.abspath(w_dir if os.path.isabs(w_dir) else os.path.join(root, w_dir))
                wt["_abs_wt"] = w_abs
                if not os.path.isdir(w_abs):
                    preflight_errors.append(f"Missing stream worktree '{wt.get('stream')}' at {w_abs}")
                    continue
                if not force:
                    ok_st, st_out, _ = run_cmd(["git", "status", "--porcelain", "-uall"], cwd=w_abs, quiet=True)
                    if ok_st and st_out.strip():
                        dirty = [
                            ln for ln in st_out.splitlines()
                            if len(ln) > 3 and not _is_ignorable_worktree_path(ln[3:].strip().strip('"'))
                        ]
                        if dirty:
                            preflight_errors.append(
                                f"Stream '{wt.get('stream')}' has uncommitted changes ({len(dirty)} file(s)) at {w_abs}"
                            )
            if len(entry["streams"]) >= 2:
                branches = [w["branch_name"] for w in entry["streams"]]
                clean_ok, confs = _check_branches_merge_clean(entry["repo_abs"], branches)
                if not clean_ok:
                    conflict_reports.extend(confs)

        if preflight_errors:
            payload = {
                "status": "blocked",
                "passed": False,
                "task_id": clean_tid,
                "preflight_errors": preflight_errors,
                "message": f"Stream merge blocked at preflight ({len(preflight_errors)} issue(s)).",
            }
            if as_json:
                print(json.dumps(payload, indent=2, ensure_ascii=False))
            return payload

        if conflict_reports:
            payload = {
                "status": "conflict",
                "passed": False,
                "task_id": clean_tid,
                "conflicts": conflict_reports,
                "message": f"Merge conflict detected across stream branches for {clean_tid}; zero branches mutated.",
            }
            if as_json:
                print(json.dumps(payload, indent=2, ensure_ascii=False))
            return payload

        # Phase B: Deterministic Task Refinery integration per repository
        from ngpowers.sdlc.worktree import _cleanup_single_worktree_dir, _prune_empty_workspace_parents
        ws_root = _get_workspaces_root(root)
        merged_streams = []
        integration_worktrees = []
        for entry in by_repo.values():
            r_abs = entry["repo_abs"]
            r_rel = entry["repo_rel"]
            streams = entry["streams"]
            if len(streams) == 1:
                sole = streams[0]
                integration_worktrees.append({
                    "repo_dir": r_rel,
                    "branch_name": sole["branch_name"],
                    "worktree_path": sole["_abs_wt"],
                    "stream": sole.get("stream", ""),
                })
                continue

            stream_branches = [s["branch_name"] for s in streams]
            integ_branch = _validate_branch_name(target_branch_name or f"feat/{clean_tid.lower()}")
            if integ_branch in stream_branches:
                integ_branch = _validate_branch_name(f"{integ_branch}-integ")

            base_target = resolve_repo_target_branch(r_abs, root, component=streams[0].get("component") or None)
            ok_mb, mb_out, _ = run_cmd(["git", "merge-base", stream_branches[0], stream_branches[1]], cwd=r_abs, quiet=True)
            start_point = mb_out.strip() if ok_mb and mb_out.strip() else base_target

            integ_ws = _resolve_worktree_workspace_dir(root, r_abs, integ_branch, task_id=clean_tid, stream="")
            if os.path.exists(integ_ws):
                payload = {
                    "status": "error",
                    "passed": False,
                    "task_id": clean_tid,
                    "message": f"Integration worktree directory already exists: {integ_ws}",
                }
                if as_json:
                    print(json.dumps(payload, indent=2, ensure_ascii=False))
                return payload

            br_exists, _, _ = run_cmd(["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{integ_branch}"], cwd=r_abs, quiet=True)
            if br_exists:
                add_cmd = ["git", "worktree", "add", integ_ws, integ_branch]
            else:
                add_cmd = ["git", "worktree", "add", integ_ws, "-b", integ_branch, start_point]

            add_ok, _, add_err = run_cmd(add_cmd, cwd=r_abs)
            if not add_ok:
                payload = {
                    "status": "error",
                    "passed": False,
                    "task_id": clean_tid,
                    "message": f"Failed creating integration worktree '{integ_branch}': {add_err}",
                }
                if as_json:
                    print(json.dumps(payload, indent=2, ensure_ascii=False))
                return payload

            for swt in streams:
                s_br = swt["branch_name"]
                s_name = swt.get("stream") or ""
                m_ok, m_out, m_err = run_cmd(["git", "merge", "--no-ff", "--no-edit", s_br], cwd=integ_ws)
                if not m_ok:
                    run_cmd(["git", "merge", "--abort"], cwd=integ_ws, quiet=True)
                    _cleanup_single_worktree_dir(r_abs, integ_ws)
                    _prune_empty_workspace_parents(integ_ws, ws_root)
                    payload = {
                        "status": "conflict",
                        "passed": False,
                        "task_id": clean_tid,
                        "failed_stream": s_name,
                        "branch": s_br,
                        "message": f"Merge conflict integrating stream '{s_name}' ({s_br}): {m_err or m_out}",
                    }
                    if as_json:
                        print(json.dumps(payload, indent=2, ensure_ascii=False))
                    return payload
                merged_streams.append({"stream": s_name, "branch_name": s_br, "repo_dir": r_rel})

            # Clean up merged stream worktrees and branches safely (unlink junctions/symlinks first)
            for swt in streams:
                s_br = swt["branch_name"]
                s_ws = swt["_abs_wt"]
                if os.path.lexists(s_ws) or os.path.isdir(s_ws):
                    _cleanup_single_worktree_dir(r_abs, s_ws)
                    _prune_empty_workspace_parents(s_ws, ws_root)
                db.update_task_worktree_status(clean_tid, s_br, "removed", repo_dir=r_abs)
                run_cmd(["git", "branch", "-D", s_br], cwd=r_abs, quiet=True)

            from ngpowers.sdlc.worktree import _hydrate_worktree_environment, _write_worktree_task_manifest
            _hydrate_worktree_environment(root, r_abs, integ_ws, service=streams[0].get("component") or None)
            task_title = f"Parallel Task for {integ_branch}"
            try:
                t_row = db.run_query("SELECT title FROM tasks WHERE task_id = ?;", (clean_tid,), fetch_all=False)
                if t_row and t_row[0]:
                    task_title = str(t_row[0]).strip() or task_title
            except Exception:
                pass
            _write_worktree_task_manifest(root, integ_ws, task_id=clean_tid, branch_name=integ_branch, title=task_title, stream_slug="")
            db.register_task_worktree(
                task_id=clean_tid,
                repo_dir=r_rel,
                branch_name=integ_branch,
                worktree_path=integ_ws,
                component=streams[0].get("component") or "",
                status="active",
                stream="",
            )
            db.run_query("UPDATE tasks SET branch_name = ?, updated_at = CURRENT_TIMESTAMP WHERE task_id = ?;", (integ_branch, clean_tid), commit=True)
            integration_worktrees.append({
                "repo_dir": r_rel,
                "branch_name": integ_branch,
                "worktree_path": integ_ws,
                "stream": "",
            })

    payload = {
        "status": "success",
        "passed": True,
        "task_id": clean_tid,
        "merged_streams": merged_streams,
        "integration_worktrees": integration_worktrees,
        "message": f"Merged {len(merged_streams)} stream(s) for {clean_tid} into integration worktree.",
    }
    if as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(f"[OK] {payload['message']}")
    return payload

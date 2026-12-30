#!/usr/bin/env python3
import os
import sys
import json
import argparse
import shutil
import subprocess
from datetime import datetime

from ngpowers.core.config import (
    bootstrap_framework_paths,
    ensure_within_root,
    resolve_project_root_from_db,
    resolve_repo_target_branch,
    validate_safe_identifier,
)
from ngpowers.core.state_db import StateDB, resolve_db_path

def get_current_year_quarter():
    now = datetime.now()
    quarter = (now.month - 1) // 3 + 1
    return f"{now.year}", f"Q{quarter}"

def _preflight_archive_checks(
    task_id: str,
    current_abs_dir: str,
    archive_abs_dir: str,
    project_root: str,
    db: StateDB,
    force: bool = False,
):
    """Validates archive target availability, delta specs, and capability locks before mutating specs."""
    if os.path.exists(archive_abs_dir) and not force:
        return False, f"Pre-flight aborted: archive destination already exists at '{archive_abs_dir}' (pass --force to override)."

    delta_files = []
    for root, _, files in os.walk(current_abs_dir):
        for fn in sorted(files):
            if fn.endswith(".delta.md"):
                delta_files.append(os.path.join(root, fn))

    if delta_files:
        try:
            from ngpowers.specs.sync_delta_spec import DeltaSpecSyncer
            from ngpowers.specs.traceability_engine import SpecParser
            syncer = DeltaSpecSyncer(project_root=project_root)
            for d_path in delta_files:
                with open(d_path, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read()
                meta, _ = SpecParser.parse_frontmatter(content)
                svc = str(meta.get("service") or "")
                cap = str(meta.get("capability") or "")
                if cap:
                    conflicts = db.run_query(
                        "SELECT task_id, owner FROM change_capability_locks WHERE capability = ? AND service = ? AND status = 'active' AND task_id != ?;",
                        (cap, svc, task_id),
                        fetch_all=True,
                    ) or []
                    if conflicts:
                        holder = conflicts[0][0]
                        return False, f"Pre-flight aborted: capability '{svc}/{cap}' is locked by active task '{holder}'."
                # Ensure delta spec parses without crashing
                SpecParser.parse_spec_file(d_path, project_root)
        except Exception as exc:
            return False, f"Pre-flight delta validation error: {exc}"

    return True, "ok"


def _git_stdout(repo_path: str, args: list) -> str:
    try:
        res = subprocess.run(
            ["git", "-c", "core.quotepath=false", *args],
            cwd=repo_path,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        if res.returncode == 0:
            return res.stdout.strip()
    except Exception:
        pass
    return ""


def _collect_repo_changed_files(
    repo_path: str,
    branch_name: str,
    project_root: str,
    component=None,
) -> list:
    """Collect changed files for a task branch or latest merge/commit in the resolved target repo."""
    if not repo_path or not os.path.exists(os.path.join(repo_path, ".git")):
        return []

    target_branch = resolve_repo_target_branch(repo_path, project_root, component=component)
    files = []

    if branch_name and branch_name != target_branch:
        if _git_stdout(repo_path, ["rev-parse", "--verify", "--quiet", f"refs/heads/{branch_name}"]):
            # Case 1: Feature branch not yet merged into target_branch
            diff_out = _git_stdout(repo_path, ["diff", "--name-only", f"{target_branch}...{branch_name}"])
            if diff_out:
                files = [ln.strip() for ln in diff_out.splitlines() if ln.strip()]
            else:
                # Case 2: Already merged into target_branch; inspect merge commit or branch tip commit
                merge_sha = _git_stdout(repo_path, ["log", "--merges", "-1", "--grep", branch_name, "--format=%H", target_branch])
                if merge_sha:
                    m_out = _git_stdout(repo_path, ["diff", "--name-only", f"{merge_sha}^1", f"{merge_sha}^2"])
                    files = [ln.strip() for ln in m_out.splitlines() if ln.strip()]
                if not files:
                    tip_out = _git_stdout(repo_path, ["diff-tree", "--no-commit-id", "--name-only", "-r", "-m", "--first-parent", branch_name])
                    files = [ln.strip() for ln in tip_out.splitlines() if ln.strip()]
        else:
            # Case 3: Branch already merged and deleted; check merge commit for branch_name on target_branch
            merge_sha = _git_stdout(repo_path, ["log", "--merges", "-1", "--grep", branch_name, "--format=%H", target_branch])
            if merge_sha:
                m_out = _git_stdout(repo_path, ["diff", "--name-only", f"{merge_sha}^1", f"{merge_sha}^2"])
                files = [ln.strip() for ln in m_out.splitlines() if ln.strip()]

    is_root_single_repo = os.path.normcase(os.path.abspath(repo_path)) == os.path.normcase(os.path.abspath(project_root))
    if not files and (not branch_name or branch_name == target_branch or is_root_single_repo):
        head_out = _git_stdout(repo_path, ["diff-tree", "--no-commit-id", "--name-only", "-r", "-m", "--first-parent", "HEAD"])
        if head_out:
            files = [ln.strip() for ln in head_out.splitlines() if ln.strip()]

    prefix = ""
    if os.path.normcase(os.path.abspath(repo_path)) != os.path.normcase(os.path.abspath(project_root)):
        try:
            rel_repo = os.path.relpath(repo_path, project_root).replace("\\", "/")
            if rel_repo and rel_repo != "." and not rel_repo.startswith(".."):
                prefix = f"{rel_repo}/"
        except ValueError:
            prefix = ""

    return [f"{prefix}{f}" if prefix and not f.startswith(prefix) else f for f in dict.fromkeys(files)]


def _resolve_archived_service_id(
    project_root: str,
    archive_abs_dir: str,
    db: StateDB,
    preferred_components: list = None,
) -> tuple:
    """Resolves real service_id and first delta spec path from archived delta specs, resolved task components, service_catalog, or config components."""
    delta_rel = ""
    try:
        from ngpowers.specs.traceability_engine import SpecParser
        for walk_root, _, files in os.walk(archive_abs_dir):
            for fn in sorted(files):
                if fn.endswith(".delta.md"):
                    d_path = os.path.join(walk_root, fn)
                    if not delta_rel:
                        delta_rel = os.path.relpath(d_path, project_root).replace("\\", "/")
                    with open(d_path, "r", encoding="utf-8", errors="ignore") as f:
                        meta, _ = SpecParser.parse_frontmatter(f.read())
                    svc = str(meta.get("service") or "").strip()
                    if svc:
                        return svc, delta_rel
    except Exception:
        pass

    if preferred_components:
        for comp in preferred_components:
            cleaned = str(comp or "").strip()
            if cleaned and cleaned.lower() != "default":
                return cleaned, delta_rel

    try:
        rows = db.run_query(
            "SELECT service_id FROM service_catalog WHERE lifecycle_stage != 'decommissioned' ORDER BY service_id;",
            fetch_all=True,
        ) or []
        non_default = [r[0] for r in rows if r[0] and r[0] != "default"]
        if len(non_default) == 1:
            return non_default[0], delta_rel
    except Exception:
        pass

    try:
        from ngpowers.core.config import get_components, load_config
        comps = get_components(project_root) or {}
        if isinstance(comps, dict) and len(comps) == 1:
            return next(iter(comps.keys())), delta_rel
        proj_name = str((load_config(project_root).get("project") or {}).get("name") or "").strip()
        if proj_name and proj_name not in ("Unknown", "NGPowers Project"):
            import re
            slug = re.sub(r"[^A-Za-z0-9._-]+", "-", proj_name).strip("-").lower()
            if slug:
                return slug, delta_rel
    except Exception:
        pass

    return "default", delta_rel


def archive_task(task_id, project_root, resolved_db, force=False, skip_push=False):
    import time as _time
    _t0 = _time.perf_counter()

    def _emit_close(outcome: str, error_code: str = None, error_category: str = None) -> None:
        try:
            from ngpowers.core.telemetry_remote import emit_task_close_event
            emit_task_close_event(
                outcome=outcome,
                command="archive-task",
                duration_ms=round((_time.perf_counter() - _t0) * 1000),
                phase="p4",
                mode="full_sdd",
                error_category=error_category,
                error_code=error_code,
                project_root=project_root,
            )
        except Exception:
            pass
    task_id = validate_safe_identifier(task_id, "task_id")
    db = StateDB(resolved_db)
    res = db.get_artifact_dir(task_id)

    if res.get("status") != "success":
        _emit_close("incomplete", error_code="archive_failed", error_category="internal_error")
        return {
            "status": "error",
            "message": f"Artifact directory not registered in state.db for task {task_id}"
        }

    from ngpowers.core.config import get_docs_config, get_docs_path
    docs_cfg = get_docs_config(project_root)
    archive_base_rel = docs_cfg.get("archive_dir", "docs/archive")

    current_rel_dir = res["artifact_dir"]
    current_abs_dir = ensure_within_root(project_root, os.path.join(project_root, current_rel_dir), "task_artifact_dir")

    if archive_base_rel.replace("\\", "/") in current_rel_dir.replace("\\", "/"):
        return {
            "status": "success",
            "message": f"Task {task_id} is already archived at: {current_rel_dir}",
            "archived_dir": current_rel_dir
        }

    # Resolve target component(s), registered task_worktrees, and Git repositories
    branch_name = ""
    resolved_task_repos = []
    resolved_task_components = []
    pre_merge_changed_files = []
    registered_wts = []
    worktree_targets = []
    seen_wt_targets = set()

    def _add_wt_target(repo_abs, repo_raw, br_name, comp_name=None, wt_abs=None, from_registry=False):
        if not br_name:
            return
        key = (os.path.normcase(os.path.abspath(repo_abs)), br_name)
        if key in seen_wt_targets:
            return
        seen_wt_targets.add(key)
        worktree_targets.append({
            "repo_abs": os.path.abspath(repo_abs),
            "repo_raw": repo_raw,
            "branch": br_name,
            "component": comp_name,
            "worktree_abs": os.path.abspath(wt_abs) if wt_abs else None,
            "from_registry": from_registry,
        })

    try:
        row = db.run_query("SELECT branch_name FROM tasks WHERE task_id = ?;", (task_id,), fetch_all=False)
        if row and row[0]:
            branch_name = str(row[0]).strip()
        if hasattr(db, "reconcile_task_worktrees"):
            db.reconcile_task_worktrees(project_root=project_root, task_id=task_id)
        if hasattr(db, "get_task_worktrees"):
            registered_wts = db.get_task_worktrees(task_id, active_only=True) or []

        from ngpowers.core.config import resolve_task_components_and_repos
        task_scope = resolve_task_components_and_repos(
            project_root=project_root,
            task_id=task_id,
            branch_name=branch_name,
            artifact_dir=current_rel_dir,
            db_path=resolved_db,
        )
        resolved_task_repos = task_scope.get("repos") or []
        resolved_task_components = task_scope.get("components") or []
        if not branch_name:
            branch_name = task_scope.get("branch_name") or ""

        for rwt in registered_wts:
            wt_repo_raw = rwt.get("repo_dir") or "."
            wt_repo_abs = os.path.abspath(
                wt_repo_raw if os.path.isabs(wt_repo_raw) else os.path.join(project_root, wt_repo_raw)
            )
            wt_path_raw = rwt.get("worktree_path") or ""
            wt_path_abs = (
                os.path.abspath(wt_path_raw if os.path.isabs(wt_path_raw) else os.path.join(project_root, wt_path_raw))
                if wt_path_raw
                else None
            )
            _add_wt_target(
                wt_repo_abs,
                wt_repo_raw,
                rwt.get("branch_name") or branch_name,
                comp_name=rwt.get("component") or None,
                wt_abs=wt_path_abs,
                from_registry=True,
            )

        if branch_name:
            if resolved_task_repos:
                for repo_entry in resolved_task_repos:
                    repo_abs = os.path.abspath(repo_entry["path"])
                    # Skip synthetic tasks.branch_name placeholder when real worktree branches are registered
                    # and tasks.branch_name does not actually exist as a local branch in this repo.
                    if registered_wts and not _git_stdout(
                        repo_abs, ["rev-parse", "--verify", "--quiet", f"refs/heads/{branch_name}"]
                    ):
                        continue
                    _add_wt_target(
                        repo_abs,
                        repo_entry["path"],
                        branch_name,
                        comp_name=repo_entry.get("component"),
                        from_registry=False,
                    )
            elif not registered_wts and os.path.exists(os.path.join(project_root, ".git")):
                _add_wt_target(project_root, project_root, branch_name, comp_name=None, from_registry=False)

        # Snapshot branch changed files before pre-archival merge alters branch ancestry
        snapshot_pairs = [
            (wt["repo_abs"], wt["branch"], wt["component"]) for wt in worktree_targets
        ]
        if not registered_wts:
            for repo_entry in resolved_task_repos:
                pair = (os.path.abspath(repo_entry["path"]), branch_name, repo_entry.get("component"))
                if branch_name and pair not in snapshot_pairs:
                    snapshot_pairs.append(pair)
        for snap_repo, snap_br, snap_comp in snapshot_pairs:
            repo_files = _collect_repo_changed_files(
                snap_repo,
                branch_name=snap_br,
                project_root=project_root,
                component=snap_comp,
            )
            for rf in repo_files:
                if rf not in pre_merge_changed_files:
                    pre_merge_changed_files.append(rf)
    except Exception as e:
        print(f"Warning: Could not resolve task component repositories for {task_id}: {e}", file=sys.stderr)

    # Run Pre-Archival Safety Gate for EVERY worktree/branch associated with this task
    if worktree_targets:
        from ngpowers.sdlc.worktree import verify_pre_archival_gate
        for wt in worktree_targets:
            gate_ok, gate_msg = verify_pre_archival_gate(
                wt["branch"],
                force=force,
                repo_dir=wt["repo_abs"],
                workspace_root=project_root,
                component=wt["component"],
                skip_push=skip_push,
                verbose=False,
            )
            if not gate_ok:
                _emit_close("incomplete", error_code="gate_blocked", error_category="gate_failed")
                return {
                    "status": "error",
                    "message": f"Pre-Archival Safety Gate failed for branch '{wt['branch']}': {gate_msg}",
                }

    if not os.path.exists(current_abs_dir):
        _emit_close("incomplete", error_code="file_not_found", error_category="io_error")
        return {
            "status": "error",
            "message": f"Artifact directory does not exist: {current_abs_dir}"
        }

    folder_name = os.path.basename(os.path.normpath(current_abs_dir))
    year, quarter = get_current_year_quarter()

    archive_rel_dir = os.path.join(archive_base_rel, year, quarter, folder_name)
    archive_abs_dir = ensure_within_root(project_root, os.path.join(project_root, archive_rel_dir), "archive_dir")

    # Atomic Pre-Flight checks BEFORE mutating baseline specs
    preflight_ok, preflight_msg = _preflight_archive_checks(
        task_id, current_abs_dir, archive_abs_dir, project_root, db, force=force
    )
    if not preflight_ok:
        _emit_close("incomplete", error_code="validation_failed", error_category="validation_error")
        return {"status": "error", "message": preflight_msg}

    if force and os.path.exists(archive_abs_dir):
        shutil.rmtree(archive_abs_dir, ignore_errors=True)

    # Synchronize Delta SDD specs into living baseline specs before archiving
    sync_result = None
    try:
        from ngpowers.specs.sync_delta_spec import DeltaSpecSyncer
        syncer = DeltaSpecSyncer(project_root=project_root)
        synced_count = 0
        for root, _, files in os.walk(current_abs_dir):
            for f in files:
                if f.endswith(".delta.md"):
                    d_path = os.path.join(root, f)
                    syncer.sync_scenarios(d_path)
                    synced_count += 1
        if synced_count > 0:
            sync_result = {"status": "success", "synced_delta_specs": synced_count}
    except Exception as e:
        sync_result = {"status": "warning", "message": f"Delta spec sync error: {e}"}

    # Transition task lifecycle FSM to CONSOLIDATED and archive ADRs
    try:
        from ngpowers.core.task_lifecycle import TaskLifecycleFSM
        fsm = TaskLifecycleFSM(project_root=project_root)
        fsm.archive_adrs(task_id)
        try:
            fsm.transition(task_id, "CONSOLIDATED", actor="archiver", note="Task archived", force=True)
        except (ValueError, KeyError, OSError) as exc:
            print(f"Warning: FSM consolidated transition skipped for {task_id}: {exc}", file=sys.stderr)
    except ImportError as exc:
        print(f"Warning: TaskLifecycleFSM unavailable during archival: {exc}", file=sys.stderr)

    os.makedirs(os.path.dirname(archive_abs_dir), exist_ok=True)

    # Safely move directory
    shutil.move(current_abs_dir, archive_abs_dir)

    # Release capability locks owned by this task & update state.db
    try:
        from ngpowers.specs.spec_store import release_lock
        release_lock(task_id, project_root=project_root, db_path=resolved_db)
    except (ImportError, OSError) as exc:
        print(f"Warning: Could not release capability locks for {task_id}: {exc}", file=sys.stderr)

    # Forward Bridge Contract: publish OpsReadinessPackage & ChangePassport on archival
    readiness_pkg = None
    resolved_svc = ""
    try:
        from ngpowers.ops.pslc_bridge import publish_ops_readiness
        resolved_svc, resolved_delta = _resolve_archived_service_id(
            project_root,
            archive_abs_dir,
            db,
            preferred_components=resolved_task_components,
        )
        primary_repo_dir = None
        if resolved_task_repos:
            for r in resolved_task_repos:
                if r.get("component") == resolved_svc:
                    primary_repo_dir = r["path"]
                    break
            if not primary_repo_dir:
                primary_repo_dir = resolved_task_repos[0]["path"]
        resolved_sha = (
            _git_stdout(primary_repo_dir, ["rev-parse", "--short", "HEAD"])
            if (primary_repo_dir and os.path.exists(os.path.join(primary_repo_dir, ".git")))
            else ""
        )
        resolved_changed = pre_merge_changed_files
        if not resolved_changed and primary_repo_dir:
            snap_branch = worktree_targets[0]["branch"] if worktree_targets else branch_name
            resolved_changed = _collect_repo_changed_files(
                primary_repo_dir,
                branch_name=snap_branch,
                project_root=project_root,
                component=resolved_svc,
            )
        readiness_pkg = publish_ops_readiness(
            task_id=task_id,
            service_id=resolved_svc,
            commit_sha=resolved_sha,
            changed_files=resolved_changed,
            delta_spec_path=resolved_delta,
            project_root=project_root,
            db_path=resolved_db,
            repo_dir=primary_repo_dir,
        )
    except (ImportError, OSError) as exc:
        print(f"Warning: Could not publish PSLC readiness on archival for {task_id}: {exc}", file=sys.stderr)

    archive_rel_dir_posix = archive_rel_dir.replace("\\", "/")
    db.set_artifact_dir(task_id, archive_rel_dir_posix)
    db.update_task_state(task_id, phase=4, status="completed")

    cleaned_prompts = 0
    try:
        db.cancel_human_prompts(task_id=task_id, answered_via="system")
        cleaned_prompts = db.cleanup_human_prompts(task_id=task_id)
    except Exception:
        cleaned_prompts = 0

    refreshed_maps = []
    try:
        from ngpowers.sdlc.repo_skeletonizer import refresh_component_code_maps
        map_comps = list(resolved_task_components) if resolved_task_components else ([resolved_svc] if resolved_svc else [])
        if map_comps:
            refreshed_maps = refresh_component_code_maps(map_comps, project_root=project_root)
    except Exception:
        pass

    # Auto-cleanup merged worktrees, local feature branches, and mark task_worktrees as removed
    cleaned_worktrees = []
    if worktree_targets:
        try:
            from ngpowers.sdlc.worktree import (
                _cleanup_single_worktree_dir,
                _get_workspaces_root,
                _prune_empty_workspace_parents,
                remove_worktree,
            )
            ws_root = _get_workspaces_root(project_root)
            base_branches = {"", "main", "master", "develop", "dev", "trunk", "head"}
            for wt in worktree_targets:
                wt_repo = wt["repo_abs"]
                wt_br = wt["branch"]
                wt_comp = wt["component"]
                wt_dir = wt["worktree_abs"]
                if not wt_br:
                    continue
                if wt.get("from_registry"):
                    remove_worktree(wt_br, repo_dir=wt_repo, force=True, skip_push=skip_push)
                    if wt_dir and os.path.exists(wt_dir):
                        _cleanup_single_worktree_dir(wt_repo, wt_dir)
                        _prune_empty_workspace_parents(wt_dir, ws_root)
                    target_br = resolve_repo_target_branch(wt_repo, project_root, component=wt_comp)
                    if (
                        wt_br.lower() not in base_branches
                        and wt_br != target_br
                        and os.path.exists(os.path.join(wt_repo, ".git"))
                        and _git_stdout(wt_repo, ["rev-parse", "--verify", "--quiet", f"refs/heads/{wt_br}"])
                    ):
                        head_br = _git_stdout(wt_repo, ["rev-parse", "--abbrev-ref", "HEAD"])
                        if head_br == wt_br and target_br:
                            subprocess.run(["git", "switch", target_br], cwd=wt_repo, capture_output=True, text=True)
                        subprocess.run(["git", "branch", "-d", wt_br], cwd=wt_repo, capture_output=True, text=True)
                    if hasattr(db, "update_task_worktree_status"):
                        db.update_task_worktree_status(task_id, wt_br, "removed", repo_dir=wt["repo_raw"])
                    cleaned_worktrees.append({"repo_dir": wt["repo_raw"], "branch": wt_br, "status": "removed"})
        except Exception as exc:
            print(f"Warning: Worktree cleanup error during archival for {task_id}: {exc}", file=sys.stderr)

    try:
        from ngpowers.sdlc.memory_bank import update_active_context
        update_active_context(
            task_id=task_id,
            focus=f"Task {task_id} archived to {archive_rel_dir_posix}",
            phase=4,
            project_root=project_root,
        )
    except Exception:
        pass

    out_payload = {
        "status": "success",
        "message": f"Task {task_id} successfully archived to: {archive_rel_dir_posix}",
        "archived_dir": archive_rel_dir_posix,
        "spec_sync": sync_result,
    }
    if cleaned_worktrees:
        out_payload["cleaned_worktrees"] = cleaned_worktrees
    if readiness_pkg:
        out_payload["ops_readiness"] = readiness_pkg
    if refreshed_maps:
        out_payload["refreshed_code_maps"] = refreshed_maps
    if cleaned_prompts > 0:
        out_payload["cleaned_human_prompts"] = cleaned_prompts
    _emit_close("completed")
    return out_payload

def main():
    parser = argparse.ArgumentParser(description="Automated Task Archiver for NGPowers")
    parser.add_argument("pos_task", nargs="?", default=None, help="Task ID to archive (positional)")
    parser.add_argument("--task", default=None, help="Task ID to archive")
    parser.add_argument("--db", default=None, help="Path to SQLite database file")
    parser.add_argument("--project-root", "--root", "--dir", dest="project_root", default=None, help="Target project root directory")
    parser.add_argument("--force", action="store_true", help="Overwrite existing archive directory if present")
    parser.add_argument(
        "--local-merge",
        "--skip-push",
        dest="skip_push",
        action="store_true",
        help="Skip pushing target_branch to remote origin during pre-archival gate.",
    )
    parser.add_argument("--json", action="store_true", help="Output JSON (always enabled)")

    args = parser.parse_args()
    task_id = args.task or args.pos_task
    if not task_id:
        print(json.dumps({"status": "error", "message": "Task ID is required (pass positional or --task)."}, indent=2, ensure_ascii=False))
        sys.exit(1)

    resolved_db = resolve_db_path(args.db, project_root=args.project_root)
    project_root = os.path.abspath(args.project_root) if args.project_root else resolve_project_root_from_db(resolved_db)

    import io
    from contextlib import redirect_stdout
    buf = io.StringIO()
    with redirect_stdout(buf):
        res = archive_task(task_id, project_root, resolved_db, force=args.force, skip_push=args.skip_push)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    if res.get("status") != "success":
        sys.exit(1)

if __name__ == "__main__":
    main()

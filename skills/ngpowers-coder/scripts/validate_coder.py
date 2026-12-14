#!/usr/bin/env python3
import os
import sys
import json
import sqlite3
import argparse
import subprocess
import re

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
from load_config import bootstrap_framework_paths, resolve_project_root_from_db, resolve_task_source_spec
from state_db import StateDB, resolve_db_path

def check_task_phase3_completion(task_file):
    if not os.path.exists(task_file):
        return False, ["task.md file not found"]

    uncompleted = []
    in_phase3 = False

    with open(task_file, "r", encoding="utf-8") as f:
        for line_num, line in enumerate(f, 1):
            line_strip = line.strip()

            if "Фаза 3" in line_strip or "Phase 3" in line_strip:
                in_phase3 = True
                continue
            elif in_phase3 and ("Фаза 4" in line_strip or "Phase 4" in line_strip or "Фаза 5" in line_strip):
                in_phase3 = False
                break

            if in_phase3:
                if "- [ ]" in line_strip or "- [/]" in line_strip or "- `[ ]`" in line_strip or "- `[/]`" in line_strip:
                    task_desc = line_strip.replace("-", "").replace("`", "").replace("[ ]", "").replace("[/]", "").strip()
                    uncompleted.append(f"Line {line_num}: {task_desc}")

    return len(uncompleted) == 0, uncompleted

def validate_coder(task_id, project_root, resolved_db):
    db = StateDB(resolved_db)
    res = db.get_artifact_dir(task_id)

    if res.get("status") != "success":
        return {
            "status": "error",
            "passed": False,
            "message": f"Artifact directory not registered in state.db for task {task_id}"
        }

    artifact_rel = res["artifact_dir"]
    artifact_dir = os.path.join(project_root, artifact_rel)

    track = db.get_task_track(task_id) if hasattr(db, "get_task_track") else "full"
    track_norm = str(track or "full").strip().lower()
    purpose_file = os.path.join(artifact_dir, "purpose.md")
    prd_file = os.path.join(artifact_dir, "prd.md")
    task_file = os.path.join(artifact_dir, "task.md")
    source_spec = resolve_task_source_spec(artifact_dir, project_root=project_root, task_id=task_id, db=db)
    source_spec_abs = (
        (source_spec if os.path.isabs(source_spec) else os.path.join(project_root, source_spec))
        if source_spec else ""
    )

    prereq_issues = []
    if track_norm == "epic_slice":
        if not source_spec:
            prereq_issues.append("epic_slice task missing 'source_spec' reference")
        elif not os.path.isfile(source_spec_abs):
            prereq_issues.append(f"source_spec not found on disk: {source_spec}")
    elif track_norm not in ("lite", "fast_track", "hotfix"):
        if not os.path.exists(purpose_file):
            prereq_issues.append("purpose.md (Phase 0) missing")
        if not os.path.exists(prd_file):
            prereq_issues.append("prd.md (Phase 1) missing")
    if track_norm not in ("fast_track", "hotfix") and not os.path.exists(task_file):
        prereq_issues.append("task.md (Phase 2) missing")

    if prereq_issues:
        return {
            "status": "blocked",
            "passed": False,
            "message": f"Phase 0/1/2 prerequisites missing in {artifact_dir}",
            "issues": prereq_issues
        }

    # Verify Phase 3 checklist items completion (when task.md is used)
    if os.path.exists(task_file):
        completed, uncompleted_items = check_task_phase3_completion(task_file)
    else:
        completed, uncompleted_items = True, []

    issues = []
    if not completed:
        issues.append(f"Uncompleted Phase 3 tasks in task.md ({len(uncompleted_items)} items): {', '.join(uncompleted_items[:3])}")

    # Verify Git Worktree registration for task branch
    branch_name = db.get_task_branch(task_id) if hasattr(db, "get_task_branch") else None
    if not branch_name:
        conn = None
        try:
            conn = sqlite3.connect(resolved_db, timeout=30.0)
            conn.execute("PRAGMA busy_timeout = 30000;")
            cur = conn.cursor()
            cur.execute("SELECT branch_name FROM tasks WHERE task_id = ? LIMIT 1;", (task_id,))
            row = cur.fetchone()
            branch_name = row[0] if row else None
        except Exception:
            pass
        finally:
            if conn:
                conn.close()

    from load_config import (
        find_task_worktrees,
        get_target_branch,
        get_worktree_settings,
        is_task_branch_merged,
        resolve_repo_target_branch,
    )
    target_branch = get_target_branch(project_root)
    wt_settings = get_worktree_settings(project_root)

    if hasattr(db, "reconcile_task_worktrees"):
        db.reconcile_task_worktrees(project_root=project_root, task_id=task_id)

    registered_wts = db.get_task_worktrees(task_id, active_only=True) if hasattr(db, "get_task_worktrees") else []
    validated_targets = []
    seen_wt_paths = set()

    for rwt in registered_wts:
        wt_raw = rwt.get("worktree_path") or ""
        wt_abs = os.path.abspath(wt_raw if os.path.isabs(wt_raw) else os.path.join(project_root, wt_raw))
        r_raw = rwt.get("repo_dir") or ""
        r_abs = os.path.abspath(r_raw if os.path.isabs(r_raw) else os.path.join(project_root, r_raw)) if r_raw else wt_abs
        r_comp = rwt.get("component") or None
        r_branch = rwt.get("branch_name") or branch_name or ""

        if not os.path.isdir(wt_abs):
            issues.append(
                f"Registered worktree missing for branch '{r_branch}' (repo '{r_raw}') at {wt_raw}"
            )
            continue

        wt_norm = os.path.normcase(wt_abs)
        if wt_norm in seen_wt_paths:
            continue
        seen_wt_paths.add(wt_norm)

        wt_target_br = resolve_repo_target_branch(
            r_abs if os.path.isdir(r_abs) else wt_abs,
            project_root,
            component=r_comp,
        )
        validated_targets.append({
            "path": wt_abs,
            "repo_root": r_abs,
            "component": r_comp,
            "target_branch": wt_target_br,
            "label": r_raw or os.path.basename(wt_abs),
        })

    has_task_ws_dir = bool(task_id and os.path.isdir(os.path.join(wt_settings["workspace_dir"], task_id)))
    discovered_wts = []
    if (branch_name and branch_name != target_branch) or registered_wts or has_task_ws_dir:
        discovered_wts = find_task_worktrees(
            project_root,
            task_id=task_id,
            branch_name=branch_name or "",
            resolved_db=resolved_db,
        )

    for wt in discovered_wts:
        wt_abs = os.path.abspath(wt["path"])
        wt_norm = os.path.normcase(wt_abs)
        if wt_norm in seen_wt_paths:
            continue
        seen_wt_paths.add(wt_norm)
        validated_targets.append({
            "path": wt_abs,
            "repo_root": wt.get("repo_root"),
            "component": wt.get("component"),
            "target_branch": wt.get("target_branch"),
            "label": wt.get("component") or os.path.basename(wt.get("repo_root") or wt_abs),
        })

    if wt_settings["mandatory"] and not validated_targets and branch_name and branch_name != target_branch:
        if not is_task_branch_merged(
            project_root,
            task_id=task_id,
            branch_name=branch_name,
            resolved_db=resolved_db,
        ):
            ws_rel = wt_settings["workspace_dir_rel"]
            issues.append(
                f"Worktree workspace for branch '{branch_name}' missing at {ws_rel}/{branch_name} "
                f"(or {ws_rel}/{task_id}/<component>) and no merged commits found on '{target_branch}'. "
                "Code must be developed in a Worktree."
            )

    # Check delta compliance / scope creep when PRD or epic source_spec exists
    if os.path.exists(prd_file) or (source_spec_abs and os.path.isfile(source_spec_abs)):
        try:
            from validate_delta_compliance import validate_delta_compliance
            if validated_targets:
                for tgt in validated_targets:
                    delta_res = validate_delta_compliance(
                        task_id,
                        project_root,
                        resolved_db,
                        worktree_dir=tgt["path"],
                        target_branch=tgt.get("target_branch"),
                        component=tgt.get("component"),
                        repo_dir=tgt.get("repo_root"),
                    )
                    if not delta_res.get("passed"):
                        issues.append(f"Scope Creep Gate [{tgt['label']}]: {delta_res.get('message')}")
            else:
                delta_res = validate_delta_compliance(
                    task_id,
                    project_root,
                    resolved_db,
                )
                if not delta_res.get("passed"):
                    issues.append(f"Scope Creep Gate: {delta_res.get('message')}")
        except Exception as e:
            print(f"Warning: Delta compliance check error: {e}", file=sys.stderr)

    if issues:
        return {
            "status": "blocked",
            "passed": False,
            "message": "Validation failed for Phase 3 Code Implementation",
            "issues": issues
        }

    return {
        "status": "success",
        "passed": True,
        "message": f"Phase 3 Code Implementation validated successfully for task {task_id}"
    }

def main():
    parser = argparse.ArgumentParser(description="Phase 3 Code Implementation Quality Gate Validator")
    parser.add_argument("pos_task", nargs="?", default=None, help="Task ID to validate Phase 3 (positional)")
    parser.add_argument("--task", default=None, help="Task ID to validate Phase 3")
    parser.add_argument("--db", default=None, help="Path to SQLite database file")
    parser.add_argument("--project-root", "--root", "--dir", dest="project_root", default=None, help="Target project root directory")
    parser.add_argument("--json", action="store_true", help="Output JSON (always enabled)")

    args = parser.parse_args()
    task_id = args.task or args.pos_task
    if not task_id:
        print(json.dumps({"status": "error", "passed": False, "message": "Task ID is required (pass positional or --task)."}, indent=2, ensure_ascii=False))
        sys.exit(1)

    resolved_db = resolve_db_path(args.db, project_root=args.project_root)
    project_root = os.path.abspath(args.project_root) if args.project_root else resolve_project_root_from_db(resolved_db)

    res = validate_coder(task_id, project_root, resolved_db)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    if not res.get("passed"):
        sys.exit(1)

if __name__ == "__main__":
    main()

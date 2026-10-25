#!/usr/bin/env python3
import os
import sys
import json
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
from load_config import bootstrap_framework_paths, resolve_project_root_from_db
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

    purpose_file = os.path.join(artifact_dir, "purpose.md")
    prd_file = os.path.join(artifact_dir, "prd.md")
    task_file = os.path.join(artifact_dir, "task.md")

    prereq_issues = []
    if not os.path.exists(purpose_file):
        prereq_issues.append("purpose.md (Phase 0) missing")
    if not os.path.exists(prd_file):
        prereq_issues.append("prd.md (Phase 1) missing")
    if not os.path.exists(task_file):
        prereq_issues.append("task.md (Phase 2) missing")

    if prereq_issues:
        return {
            "status": "blocked",
            "passed": False,
            "message": f"Phase 0/1/2 prerequisites missing in {artifact_dir}",
            "issues": prereq_issues
        }

    # Verify Phase 3 checklist items completion
    completed, uncompleted_items = check_task_phase3_completion(task_file)

    issues = []
    if not completed:
        issues.append(f"Uncompleted Phase 3 tasks in task.md ({len(uncompleted_items)} items): {', '.join(uncompleted_items[:3])}")

    # Verify Git Worktree registration for task branch
    branch_name = db.get_task_branch(task_id) if hasattr(db, "get_task_branch") else None
    if not branch_name:
        try:
            conn = sqlite3.connect(resolved_db)
            cur = conn.cursor()
            cur.execute("SELECT branch_name FROM tasks WHERE task_id = ? LIMIT 1;", (task_id,))
            row = cur.fetchone()
            branch_name = row[0] if row else None
            conn.close()
        except Exception:
            pass

    from load_config import get_target_branch
    target_branch = get_target_branch(project_root)
    if branch_name and branch_name != target_branch:
        workspace_dir = os.path.join(project_root, ".ngpowers", "workspaces", branch_name)
        if not os.path.exists(workspace_dir):
            issues.append(f"Worktree workspace for branch '{branch_name}' missing at .ngpowers/workspaces/{branch_name}. Code must be developed in a Worktree.")

    # Check pre_commit_gate script execution
    # Check delta compliance / scope creep
    try:
        from validate_delta_compliance import validate_delta_compliance
        delta_res = validate_delta_compliance(task_id, project_root, resolved_db)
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
    parser.add_argument("--task", required=True, help="Task ID to validate Phase 3")
    parser.add_argument("--db", default=None, help="Path to SQLite database file")

    args = parser.parse_args()

    resolved_db = resolve_db_path(args.db)
    project_root = resolve_project_root_from_db(resolved_db)

    res = validate_coder(args.task, project_root, resolved_db)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    if not res.get("passed"):
        sys.exit(1)

if __name__ == "__main__":
    main()

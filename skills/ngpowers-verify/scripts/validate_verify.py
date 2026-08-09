#!/usr/bin/env python3
import os
import sys

# Dynamic project root & root scripts path resolution
_script_dir = os.path.dirname(os.path.abspath(__file__))
_curr = _script_dir
_project_root = None
while _curr != os.path.dirname(_curr):
    if os.path.exists(os.path.join(_curr, '.git')):
        _project_root = _curr
        break
    _curr = os.path.dirname(_curr)
if not _project_root:
    _project_root = os.path.abspath(os.path.join(_script_dir, '..', '..', '..'))

_root_scripts = os.path.join(_project_root, 'scripts')
if os.path.exists(_root_scripts) and _root_scripts not in sys.path:
    sys.path.insert(0, _root_scripts)
import os
import sys
import json
import argparse

# Add skills/*/scripts to sys.path for modularized script imports
script_dir = os.path.dirname(os.path.abspath(__file__))
ngpowers_root = os.path.abspath(os.path.join(script_dir, ".."))
skills_dir = os.path.join(ngpowers_root, "skills")
if os.path.isdir(skills_dir):
    for sk in os.listdir(skills_dir):
        sk_scripts = os.path.join(skills_dir, sk, "scripts")
        if os.path.isdir(sk_scripts) and sk_scripts not in sys.path:
            sys.path.insert(0, sk_scripts)

from state_db import StateDB, resolve_db_path

def check_task_all_phases_completed(task_file):
    if not os.path.exists(task_file):
        return False, ["task.md file not found"]

    uncompleted = []
    with open(task_file, "r", encoding="utf-8") as f:
        for line_num, line in enumerate(f, 1):
            line_strip = line.strip()

            # Skip header indicator lines like "- [/] Фаза 0"
            if line_strip.startswith("- [/] Фаза") or line_strip.startswith("- `[/]` Фаза") or line_strip.startswith("- [/] Phase") or line_strip.startswith("- `[/]` Phase"):
                continue

            if "- [ ]" in line_strip or "- [/]" in line_strip or "- `[ ]`" in line_strip or "- `[/]`" in line_strip:
                task_desc = line_strip.replace("-", "").replace("`", "").replace("[ ]", "").replace("[/]", "").strip()
                uncompleted.append(f"Line {line_num}: {task_desc}")

    return len(uncompleted) == 0, uncompleted

def validate_verify(task_id, project_root, resolved_db):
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
    walkthrough_file = os.path.join(artifact_dir, "walkthrough.md")

    prereq_issues = []
    if not os.path.exists(purpose_file):
        prereq_issues.append("purpose.md (Phase 0) missing")
    if not os.path.exists(prd_file):
        prereq_issues.append("prd.md (Phase 1) missing")
    if not os.path.exists(task_file):
        prereq_issues.append("task.md (Phase 2) missing")
    if not os.path.exists(walkthrough_file):
        prereq_issues.append("walkthrough.md (Phase 4 verification report) missing")

    if prereq_issues:
        return {
            "status": "blocked",
            "passed": False,
            "message": f"Prerequisites missing in {artifact_dir}",
            "issues": prereq_issues
        }

    # Verify task.md all phases checklist completion
    completed, uncompleted_items = check_task_all_phases_completed(task_file)

    # Check open defects & vulnerabilities in state.db
    open_defects = db.get_defects(task_id, status="open")
    open_vulns = db.get_vulnerabilities(task_id, status="open")

    issues = []
    if not completed:
        issues.append(f"Uncompleted tasks in task.md ({len(uncompleted_items)} items): {', '.join(uncompleted_items[:3])}")
    if open_defects:
        issues.append(f"QA Defects Gate blocked: {len(open_defects)} open defects remain in state.db for task {task_id}")
    if open_vulns:
        issues.append(f"CISO Security Gate blocked: {len(open_vulns)} open vulnerabilities remain in state.db for task {task_id}")

    # Check Architectural Spec Drift
    drift_info = None
    try:
        from detect_spec_drift import detect_all_spec_drift
        drift_res = detect_all_spec_drift(project_root)
        if drift_res.get("has_drift"):
            drift_info = f"Spec Drift Warning: {drift_res.get('drifting_components_count')} component(s) have code modified after service_spec.md."
    except Exception as e:
        print(f"Warning: Spec drift check error: {e}", file=sys.stderr)

    # Determine target branch from config.yml
    target_branch = "main"
    try:
        from load_config import load_config
        config = load_config(project_root)
        target_branch = config.get("git", {}).get("target_branch") or config.get("target_branch") or "main"
    except Exception:
        pass

    if issues:
        return {
            "status": "blocked",
            "passed": False,
            "message": f"Verification Gate failed for task {task_id}",
            "issues": issues
        }

    return {
        "status": "success",
        "passed": True,
        "message": f"Phase 4 Verification Gate PASSED for task {task_id}",
        "target_branch": target_branch,
        "next_steps": f"Task verified. Merge branch into '{target_branch}' and run 'python scripts/manage_worktree.py prune'."
    }

def main():
    parser = argparse.ArgumentParser(description="Phase 4 Verification & Quality Gate Validator")
    parser.add_argument("--task", required=True, help="Task ID to validate Phase 4")
    parser.add_argument("--db", default=None, help="Path to SQLite database file")

    args = parser.parse_args()

    resolved_db = resolve_db_path(args.db)
    project_root = os.path.abspath(os.path.join(os.path.dirname(resolved_db), ".."))

    res = validate_verify(args.task, project_root, resolved_db)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    if not res.get("passed"):
        sys.exit(1)

if __name__ == "__main__":
    main()


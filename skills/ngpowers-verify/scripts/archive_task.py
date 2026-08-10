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
    _project_root = os.path.abspath(os.path.join(_script_dir, '..', '..', '..', '..'))

_root_scripts = os.path.join(_project_root, 'scripts')
if os.path.exists(_root_scripts) and _root_scripts not in sys.path:
    sys.path.insert(0, _root_scripts)
import os
import sys
import json
import argparse
import shutil
from datetime import datetime
from state_db import StateDB, resolve_db_path

def get_current_year_quarter():
    now = datetime.now()
    quarter = (now.month - 1) // 3 + 1
    return f"{now.year}", f"Q{quarter}"

def archive_task(task_id, project_root, resolved_db):
    db = StateDB(resolved_db)
    res = db.get_artifact_dir(task_id)

    if res.get("status") != "success":
        return {
            "status": "error",
            "message": f"Artifact directory not registered in state.db for task {task_id}"
        }

    from load_config import get_docs_config, get_docs_path
    docs_cfg = get_docs_config(project_root)
    archive_base_rel = docs_cfg.get("archive_dir", "docs/archive")

    current_rel_dir = res["artifact_dir"]
    current_abs_dir = os.path.join(project_root, current_rel_dir)

    if archive_base_rel.replace("\\", "/") in current_rel_dir.replace("\\", "/"):
        return {
            "status": "success",
            "message": f"Task {task_id} is already archived at: {current_rel_dir}",
            "archived_dir": current_rel_dir
        }

    # Run Pre-Archival Safety Gate for the branch associated with this task
    try:
        cursor = db.conn.cursor()
        row = cursor.execute("SELECT branch_name FROM tasks WHERE task_id = ?;", (task_id,)).fetchone()
        if row and row[0]:
            branch_name = row[0]
            from manage_worktree import verify_pre_archival_gate
            gate_ok, gate_msg = verify_pre_archival_gate(branch_name, repo_dir=project_root)
            if not gate_ok:
                return {
                    "status": "error",
                    "message": f"Pre-Archival Safety Gate failed for branch '{branch_name}': {gate_msg}"
                }
    except Exception as e:
        print(f"Warning: Pre-Archival Gate check error during archival: {e}", file=sys.stderr)

    if not os.path.exists(current_abs_dir):
        return {
            "status": "error",
            "message": f"Artifact directory does not exist: {current_abs_dir}"
        }

    folder_name = os.path.basename(os.path.normpath(current_abs_dir))
    year, quarter = get_current_year_quarter()

    archive_rel_dir = os.path.join(archive_base_rel, year, quarter, folder_name)
    archive_abs_dir = os.path.join(project_root, archive_rel_dir)

    # Perform service_spec.md synchronization from prd.md before archiving
    prd_file = os.path.join(current_abs_dir, "prd.md")
    sync_result = None
    if os.path.exists(prd_file):
        try:
            from sync_service_spec import parse_delta_specs_from_prd, sync_service_spec
            deltas = parse_delta_specs_from_prd(prd_file)
            sync_result = sync_service_spec(project_root, deltas)
        except Exception as e:
            sync_result = {"status": "warning", "message": f"Service spec sync error: {e}"}

    os.makedirs(os.path.dirname(archive_abs_dir), exist_ok=True)

    # Safely move directory
    shutil.move(current_abs_dir, archive_abs_dir)

    # Update artifact dir in state.db
    archive_rel_dir_posix = archive_rel_dir.replace("\\", "/")
    db.set_artifact_dir(task_id, archive_rel_dir_posix)

    return {
        "status": "success",
        "message": f"Task {task_id} successfully archived to: {archive_rel_dir_posix}",
        "archived_dir": archive_rel_dir_posix,
        "spec_sync": sync_result
    }

def main():
    parser = argparse.ArgumentParser(description="Automated Task Archiver for NGPowers")
    parser.add_argument("--task", required=True, help="Task ID to archive")
    parser.add_argument("--db", default=None, help="Path to SQLite database file")

    args = parser.parse_args()

    resolved_db = resolve_db_path(args.db)
    project_root = os.path.abspath(os.path.join(os.path.dirname(resolved_db), ".."))

    res = archive_task(args.task, project_root, resolved_db)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    if res.get("status") != "success":
        sys.exit(1)

if __name__ == "__main__":
    main()

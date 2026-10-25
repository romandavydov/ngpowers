#!/usr/bin/env python3
import os
import sys
import json
import argparse
import shutil
from datetime import datetime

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
        row = db.run_query("SELECT branch_name FROM tasks WHERE task_id = ?;", (task_id,), fetch_all=False)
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

    # Synchronize Delta SDD specs into living baseline specs before archiving
    sync_result = None
    try:
        from sync_delta_spec import DeltaSpecSyncer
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
        from task_lifecycle import TaskLifecycleFSM
        fsm = TaskLifecycleFSM(project_root=project_root)
        fsm.archive_adrs(task_id)
        try:
            fsm.transition(task_id, "CONSOLIDATED", actor="archiver", note="Task archived", force=True)
        except Exception:
            pass
    except Exception:
        pass

    os.makedirs(os.path.dirname(archive_abs_dir), exist_ok=True)

    # Safely move directory
    shutil.move(current_abs_dir, archive_abs_dir)

    # Update artifact dir and task status in state.db
    archive_rel_dir_posix = archive_rel_dir.replace("\\", "/")
    db.set_artifact_dir(task_id, archive_rel_dir_posix)
    db.update_task_state(task_id, phase=4, status="completed")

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
    project_root = resolve_project_root_from_db(resolved_db)

    res = archive_task(args.task, project_root, resolved_db)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    if res.get("status") != "success":
        sys.exit(1)

if __name__ == "__main__":
    main()

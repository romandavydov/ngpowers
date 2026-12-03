#!/usr/bin/env python3
"""
scripts/archive_task.py - Canonical CLI and module entry point for task archival.
Delegates to skills/ngpowers-verify/scripts/archive_task.py with robust path resolution.
"""

import os
import sys
import argparse

script_dir = os.path.dirname(os.path.realpath(__file__))
if script_dir not in sys.path:
    sys.path.insert(0, script_dir)

from load_config import bootstrap_framework_paths, get_framework_root, resolve_project_root_from_db
framework_root = get_framework_root()
bootstrap_framework_paths()

verify_scripts = os.path.join(framework_root, "skills", "ngpowers-verify", "scripts")
if os.path.isdir(verify_scripts) and verify_scripts not in sys.path:
    sys.path.insert(0, verify_scripts)

import importlib.util
target_py = os.path.join(verify_scripts, "archive_task.py")
if os.path.isfile(target_py):
    spec = importlib.util.spec_from_file_location("archive_task_skill", target_py)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    archive_task = getattr(mod, "archive_task")
    get_current_year_quarter = getattr(mod, "get_current_year_quarter", None)
else:
    def archive_task(task_id, project_root, resolved_db, force=False):
        return {"status": "error", "message": f"Archiver script not found at {target_py}"}

from state_db import resolve_db_path

def main():
    parser = argparse.ArgumentParser(description="Archive active task based on .ngpowers/config.yml settings")
    parser.add_argument("--task", required=True, help="Task ID or folder name (e.g. TASK-18)")
    parser.add_argument("--db", default=None, help="Path to SQLite database file (optional)")
    parser.add_argument("--force", action="store_true", help="Overwrite existing archive directory if present")
    args = parser.parse_args()

    resolved_db = resolve_db_path(args.db)
    project_root = resolve_project_root_from_db(resolved_db)
    res = archive_task(args.task, project_root, resolved_db, force=args.force)
    print(res.get("message", str(res)))
    if res.get("status") != "success":
        sys.exit(1)

if __name__ == "__main__":
    main()

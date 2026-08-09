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
"""
NGPowers State Hydration Engine
Scans docs/active/* specification folders and updates local SQLite state.db.
Allows zero-maintenance team synchronization across git checkout / pull / merge.
"""

import os
import sys
import re
import sqlite3
import subprocess

# Add script directory to sys.path to allow importing state_db
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

try:
    from state_db import resolve_db_path, StateDB
except ImportError:
    StateDB = None
    resolve_db_path = None


def find_git_root():
    curr = os.getcwd()
    while curr != os.path.dirname(curr):
        if os.path.exists(os.path.join(curr, ".git")):
            return curr
        curr = os.path.dirname(curr)
    return os.getcwd()


def get_current_branch(git_root):
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True, text=True, check=True, cwd=git_root
        )
        return res.stdout.strip()
    except Exception:
        return "main"


def extract_task_id(dir_name_or_branch):
    """Extracts task ID (e.g., CIA-123 or PAY-100) from string."""
    match = re.search(r"([A-Z0-9]+-\d+)", dir_name_or_branch, re.IGNORECASE)
    if match:
        return match.group(1).upper()
    return dir_name_or_branch


def parse_checklist_progress(task_md_path):
    """Parses task.md checklist items: returns (completed_count, total_count)."""
    if not os.path.exists(task_md_path):
        return 0, 0
    
    try:
        with open(task_md_path, "r", encoding="utf-8") as f:
            content = f.read()
        
        # Match markdown list checkboxes: - [ ] or - [x] or - [/]
        total_items = len(re.findall(r"^\s*[-*]\s*\[[ xX/.]\]", content, re.MULTILINE))
        completed_items = len(re.findall(r"^\s*[-*]\s*\[[xX]\]", content, re.MULTILINE))
        return completed_items, total_items
    except Exception:
        return 0, 0


def analyze_spec_directory(spec_dir):
    """
    Analyzes spec directory and returns (phase, status, completed_tasks, total_tasks).
    Phases:
      0: Purpose complete (purpose.md)
      1: Design/PRD complete (prd.md)
      2: Plan/Task breakdown complete (task.md created)
      3: In Coding (task.md checklist in progress)
      4: Verification ready/complete (walkthrough.md present or 100% tasks completed)
    """
    purpose_file = os.path.join(spec_dir, "purpose.md")
    prd_file = os.path.join(spec_dir, "prd.md")
    task_file = os.path.join(spec_dir, "task.md")
    walkthrough_file = os.path.join(spec_dir, "walkthrough.md")

    if not os.path.exists(purpose_file):
        return -1, "uninitialized", 0, 0

    if not os.path.exists(prd_file):
        return 0, "purpose_done", 0, 0

    if not os.path.exists(task_file):
        return 1, "design_done", 0, 0

    completed, total = parse_checklist_progress(task_file)

    if os.path.exists(walkthrough_file) or (total > 0 and completed == total):
        return 4, "verify_done", completed, total

    if completed > 0:
        return 3, "in_coding", completed, total

    return 2, "plan_done", completed, total


def ensure_db_schema(cursor):
    """Ensures tasks table exists and contains all required columns."""
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS tasks (
        task_id TEXT PRIMARY KEY,
        branch_name TEXT,
        current_phase INTEGER DEFAULT 0,
        status TEXT DEFAULT 'active',
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
    );""")

    # Check for completed_tasks and total_tasks columns
    cursor.execute("PRAGMA table_info(tasks);")
    columns = [row[1] for row in cursor.fetchall()]

    if "completed_tasks" not in columns:
        cursor.execute("ALTER TABLE tasks ADD COLUMN completed_tasks INTEGER DEFAULT 0;")
    if "total_tasks" not in columns:
        cursor.execute("ALTER TABLE tasks ADD COLUMN total_tasks INTEGER DEFAULT 0;")

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS task_artifacts (
        task_id TEXT PRIMARY KEY,
        artifact_dir TEXT NOT NULL,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    );""")


def hydrate_state():
    git_root = find_git_root()
    branch_name = get_current_branch(git_root)
    
    # Resolve SQLite database path
    if resolve_db_path:
        db_path = resolve_db_path()
    else:
        db_path = os.path.join(git_root, ".ngpowers", "state.db")

    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    
    # Initialize DB connection
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()

    # Scan active tasks directory dynamically
    try:
        from load_config import get_docs_path
        docs_active = get_docs_path("active", git_root)
    except Exception:
        docs_active = os.path.join(git_root, "docs", "active")
    updated_tasks = 0

    if os.path.exists(docs_active):
        for item in os.listdir(docs_active):
            spec_dir = os.path.join(docs_active, item)
            if not os.path.isdir(spec_dir):
                continue

            task_id = extract_task_id(item)
            phase, status, completed, total = analyze_spec_directory(spec_dir)

            if phase >= 0:
                cursor.execute("""
                INSERT INTO tasks (task_id, branch_name, current_phase, status, completed_tasks, total_tasks, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(task_id) DO UPDATE SET
                    branch_name = excluded.branch_name,
                    current_phase = excluded.current_phase,
                    status = excluded.status,
                    completed_tasks = excluded.completed_tasks,
                    total_tasks = excluded.total_tasks,
                    updated_at = CURRENT_TIMESTAMP;
                """, (task_id, branch_name, phase, status, completed, total))

                cursor.execute("""
                INSERT INTO task_artifacts (task_id, artifact_dir)
                VALUES (?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    artifact_dir = excluded.artifact_dir;
                """, (task_id, spec_dir))
                
                updated_tasks += 1

    conn.commit()
    conn.close()
    
    print(f"[NGPowers Hydration] Synced {updated_tasks} task(s) from specs into {db_path}")
    return updated_tasks


if __name__ == "__main__":
    hydrate_state()

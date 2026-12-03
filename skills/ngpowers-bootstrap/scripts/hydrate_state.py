#!/usr/bin/env python3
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
from load_config import get_project_root, bootstrap_framework_paths

try:
    from state_db import (
        INACTIVE_TASK_STATUSES,
        StateDB,
        extract_task_id_from_branch,
        resolve_db_path,
    )
except ImportError:
    StateDB = None
    resolve_db_path = None
    INACTIVE_TASK_STATUSES = ("completed", "archived", "closed", "merged", "cancelled")
    extract_task_id_from_branch = None

_BASE_BRANCH_NAMES = frozenset({"", "main", "master", "develop", "dev", "trunk", "head"})
_UPPER_TASK_ID_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9]*-\d+)(?![A-Za-z0-9])")
_CI_TASK_ID_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9]*-\d+)(?![A-Za-z0-9])", re.IGNORECASE)
_UNSET = object()


def find_git_root():
    return get_project_root()


def _resolve_branch_repo_root(git_root):
    """Resolve the enclosing Git repository/worktree root for branch detection."""
    try:
        git_root_abs = os.path.abspath(git_root)
        cwd_abs = os.path.abspath(os.getcwd())
        if os.path.commonpath([git_root_abs, cwd_abs]) != git_root_abs:
            return git_root
        res = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=True, cwd=cwd_abs
        )
        top = res.stdout.strip()
        if top and os.path.isdir(top):
            return os.path.abspath(top)
    except Exception:
        pass
    return git_root


def get_current_branch(git_root):
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=True, cwd=git_root
        )
        return res.stdout.strip()
    except Exception:
        try:
            from load_config import get_target_branch
            return get_target_branch(git_root)
        except Exception:
            return "main"


def _extract_branch_task_id(branch_name):
    """Extract canonical task ID from a branch or folder string, returning None for base/non-task names."""
    if extract_task_id_from_branch is not None:
        return extract_task_id_from_branch(branch_name)
    if not isinstance(branch_name, str):
        return None
    cleaned = branch_name.strip()
    if cleaned.lower() in _BASE_BRANCH_NAMES:
        return None
    match = _UPPER_TASK_ID_RE.search(cleaned) or _CI_TASK_ID_RE.search(cleaned)
    return match.group(1).upper() if match else None


def extract_task_id(dir_name_or_branch):
    """Extracts task ID (e.g., TASK-123 or PROJ-100) from string."""
    extracted = _extract_branch_task_id(dir_name_or_branch)
    if extracted:
        return extracted
    return dir_name_or_branch


def _branch_matches_task(branch_name, task_id, branch_task_id=_UNSET):
    """Return True only when branch_name unambiguously belongs to task_id."""
    if not branch_name or not task_id:
        return False
    cleaned = branch_name.strip()
    if cleaned.lower() in _BASE_BRANCH_NAMES:
        return False
    tid_upper = task_id.strip().upper()
    resolved_branch_tid = _extract_branch_task_id(cleaned) if branch_task_id is _UNSET else branch_task_id
    if resolved_branch_tid:
        return resolved_branch_tid.upper() == tid_upper
    tail = cleaned.rsplit("/", 1)[-1].upper()
    return tail == tid_upper or tail.startswith(f"{tid_upper}_") or tail.startswith(f"{tid_upper}-")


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
    branch_repo_root = _resolve_branch_repo_root(git_root)
    branch_name = get_current_branch(branch_repo_root)
    branch_task_id = _extract_branch_task_id(branch_name)
    
    # Resolve SQLite database path
    if resolve_db_path:
        db_path = resolve_db_path(project_root=git_root)
    else:
        db_path = os.path.join(git_root, ".ngpowers", "state.db")

    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    
    # Initialize DB connection
    conn = sqlite3.connect(db_path, timeout=30.0)
    conn.execute("PRAGMA busy_timeout = 30000;")
    cursor = conn.cursor()
    ensure_db_schema(cursor)

    # Scan active tasks directory dynamically
    try:
        from load_config import get_docs_path
        docs_active = get_docs_path("active", git_root)
    except Exception:
        docs_active = os.path.join(git_root, "docs", "active")
    updated_tasks = 0
    inactive_statuses = tuple(INACTIVE_TASK_STATUSES)
    inactive_placeholders = ", ".join("?" for _ in inactive_statuses)

    try:
        if os.path.exists(docs_active):
            for item in sorted(os.listdir(docs_active)):
                spec_dir = os.path.join(docs_active, item)
                if not os.path.isdir(spec_dir):
                    continue

                task_id = extract_task_id(item)
                phase, status, completed, total = analyze_spec_directory(spec_dir)

                if phase >= 0:
                    # Only attach the current branch to the matching task so parallel worktrees
                    # never overwrite or pollute other active/new tasks' branch_name.
                    task_branch = (
                        branch_name
                        if _branch_matches_task(branch_name, task_id, branch_task_id)
                        else ""
                    )
                    cursor.execute(
                        f"""
                        INSERT INTO tasks (task_id, branch_name, current_phase, status, completed_tasks, total_tasks, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                        ON CONFLICT(task_id) DO UPDATE SET
                            branch_name = CASE
                                WHEN LOWER(COALESCE(tasks.status, 'active')) IN ({inactive_placeholders})
                                THEN tasks.branch_name
                                WHEN excluded.branch_name NOT IN ('', 'main', 'master', 'develop')
                                THEN excluded.branch_name
                                ELSE tasks.branch_name
                            END,
                            current_phase = CASE
                                WHEN LOWER(COALESCE(tasks.status, 'active')) IN ({inactive_placeholders})
                                THEN tasks.current_phase
                                ELSE MAX(COALESCE(tasks.current_phase, 0), excluded.current_phase)
                            END,
                            status = CASE
                                WHEN LOWER(COALESCE(tasks.status, 'active')) IN ({inactive_placeholders})
                                THEN tasks.status
                                WHEN excluded.current_phase >= COALESCE(tasks.current_phase, 0)
                                THEN excluded.status
                                ELSE tasks.status
                            END,
                            completed_tasks = CASE
                                WHEN LOWER(COALESCE(tasks.status, 'active')) IN ({inactive_placeholders})
                                THEN tasks.completed_tasks
                                ELSE excluded.completed_tasks
                            END,
                            total_tasks = CASE
                                WHEN LOWER(COALESCE(tasks.status, 'active')) IN ({inactive_placeholders})
                                THEN tasks.total_tasks
                                ELSE excluded.total_tasks
                            END,
                            updated_at = CURRENT_TIMESTAMP;
                        """,
                        (
                            task_id,
                            task_branch,
                            phase,
                            status,
                            completed,
                            total,
                            *inactive_statuses,
                            *inactive_statuses,
                            *inactive_statuses,
                            *inactive_statuses,
                            *inactive_statuses,
                        ),
                    )

                    rel_spec_dir = os.path.relpath(spec_dir, git_root).replace("\\", "/")
                    cursor.execute("""
                    INSERT INTO task_artifacts (task_id, artifact_dir)
                    VALUES (?, ?)
                    ON CONFLICT(task_id) DO NOTHING;
                    """, (task_id, rel_spec_dir))

                    updated_tasks += 1

        conn.commit()
    finally:
        conn.close()

    # Also hydrate Git-as-Code AI-PSLC artifacts (.ngpowers/services/*.yml and .ngpowers/knowledge/*.yml)
    synced_services = 0
    synced_knowledge = 0
    try:
        if os.path.isdir(os.path.join(git_root, ".ngpowers", "services")):
            from service_lifecycle import sync_all_service_passports
            s_res = sync_all_service_passports(project_root=git_root, db_path=db_path)
            synced_services = int(s_res.get("synced_count", 0))
    except Exception:
        pass
    try:
        if os.path.isdir(os.path.join(git_root, ".ngpowers", "knowledge")):
            from knowledge_mesh import sync_seed_file
            k_res = sync_seed_file(project_root=git_root, db_path=db_path)
            synced_knowledge = int(k_res.get("synced_count", 0))
    except Exception:
        pass

    print(
        f"[NGPowers Hydration] Synced {updated_tasks} task(s), {synced_services} service(s), "
        f"{synced_knowledge} knowledge node(s) into {db_path}"
    )
    return updated_tasks


if __name__ == "__main__":
    hydrate_state()

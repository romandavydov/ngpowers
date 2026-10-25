#!/usr/bin/env python3
"""
worktree_dashboard.py - Renders visual progress matrix and status of active NGPowers Git Worktrees.
"""

import os
import sys
import json
import sqlite3
import subprocess
import argparse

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
from load_config import get_project_root
from state_db import resolve_db_path as _state_resolve_db_path

def resolve_db_path(project_root=None):
    if not project_root:
        return _state_resolve_db_path()
    if os.path.exists(os.path.join(project_root, ".ngpowers")):
        db_dir = ".ngpowers"
    elif os.path.exists(os.path.join(project_root, ".agents")):
        db_dir = ".agents"
    else:
        db_dir = ".ngpowers"
    return os.path.join(project_root, db_dir, "state.db")

def run_cmd(cmd, cwd=None):
    res = subprocess.run(cmd, shell=True, capture_output=True, text=True, cwd=cwd)
    if res.returncode != 0:
        return False, res.stdout, res.stderr
    return True, res.stdout, res.stderr

def get_active_worktrees(project_root):
    success, stdout, _ = run_cmd("git worktree list", cwd=project_root)
    worktrees = []
    if not success or not stdout:
        return worktrees

    for line in stdout.strip().splitlines():
        parts = line.split()
        if len(parts) >= 1:
            path = parts[0]
            branch = ""
            if len(parts) >= 3 and parts[2].startswith("[") and parts[2].endswith("]"):
                branch = parts[2][1:-1]
            elif len(parts) >= 2 and parts[1].startswith("[") and parts[1].endswith("]"):
                branch = parts[1][1:-1]
            worktrees.append({"path": path, "branch": branch})
    return worktrees

def get_tasks_map(db_path):
    tasks_map = {}
    if not os.path.exists(db_path):
        return tasks_map
    try:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        cursor.execute("PRAGMA table_info(tasks);")
        cols = [r[1] for r in cursor.fetchall()]

        if "title" in cols:
            query = "SELECT task_id, branch_name, title, current_phase, status FROM tasks"
        else:
            query = "SELECT task_id, branch_name, current_phase, status FROM tasks"

        rows = cursor.execute(query).fetchall()
        for r in rows:
            branch = r["branch_name"]
            if branch:
                tasks_map[branch] = {
                    "task_id": r["task_id"],
                    "title": r["title"] if "title" in cols else "Active Task",
                    "phase": r["current_phase"],
                    "status": r["status"]
                }
        conn.close()
    except Exception as e:
        print(f"Warning: DB query error: {e}", file=sys.stderr)
    return tasks_map

def check_worktree_modified_files(worktree_path):
    success, stdout, _ = run_cmd("git status --porcelain", cwd=worktree_path)
    if not success or not stdout:
        return []
    files = []
    for line in stdout.strip().splitlines():
        if len(line) > 3:
            files.append(line[3:].strip())
    return files

def get_cross_worktree_overlaps(project_root):
    workspaces_dir = os.path.join(project_root, ".ngpowers", "workspaces")
    if not os.path.exists(workspaces_dir):
        return {}

    file_map = {}
    for branch_name in os.listdir(workspaces_dir):
        ws_path = os.path.join(workspaces_dir, branch_name)
        if not os.path.isdir(ws_path):
            continue
        modified_files = check_worktree_modified_files(ws_path)
        for f in modified_files:
            file_map.setdefault(f, []).append(branch_name)

    overlaps = {f: branches for f, branches in file_map.items() if len(branches) > 1}
    return overlaps

def generate_dashboard_data(project_root=None):
    if not project_root:
        project_root = get_project_root()
    db_path = resolve_db_path(project_root)
    worktrees = get_active_worktrees(project_root)
    tasks_map = get_tasks_map(db_path)
    overlaps = get_cross_worktree_overlaps(project_root)

    items = []
    for wt in worktrees:
        branch = wt["branch"]
        path = wt["path"]
        is_main = (os.path.abspath(path) == os.path.abspath(project_root))
        task_info = tasks_map.get(branch, {})
        
        modified_files = []
        if os.path.exists(path):
            modified_files = check_worktree_modified_files(path)

        branch_overlaps = [f for f, branches in overlaps.items() if branch in branches]

        phase_str = f"Phase {task_info.get('phase', 0)}" if "phase" in task_info else "Main Repo"
        if is_main:
            phase_str = "Main Branch"

        items.append({
            "branch": branch or "detached",
            "path": path,
            "is_main": is_main,
            "task_id": task_info.get("task_id", "N/A"),
            "title": task_info.get("title", "Main Workspace"),
            "phase": phase_str,
            "status": task_info.get("status", "active" if not is_main else "main"),
            "modified_count": len(modified_files),
            "overlaps": branch_overlaps
        })

    return {
        "worktrees": items,
        "overlaps": overlaps
    }

def render_dashboard_text(data):
    lines = []
    lines.append("[NGPowers] Active Worktree Dashboard & SDLC Status Matrix")
    lines.append("=" * 80)

    wt_list = data.get("worktrees", [])
    if not wt_list:
        lines.append("No active Git worktrees found.")
        return "\n".join(lines)

    header = f"{'Branch / Worktree':<26} {'Task ID':<10} {'Phase / Type':<14} {'Status':<12} {'Mod Files':<10} {'Overlaps'}"
    lines.append(header)
    lines.append("-" * 80)

    for wt in wt_list:
        branch = wt["branch"]
        if len(branch) > 24:
            branch = branch[:21] + "..."
        task_id = wt["task_id"]
        phase = wt["phase"]
        status = wt["status"]
        mod_count = str(wt["modified_count"])
        overlap_info = f"[!] {len(wt['overlaps'])} files" if wt["overlaps"] else "None"

        lines.append(f"{branch:<26} {task_id:<10} {phase:<14} {status:<12} {mod_count:<10} {overlap_info}")

    lines.append("-" * 80)

    overlaps = data.get("overlaps", {})
    if overlaps:
        lines.append("\n[!] Cross-Worktree File Overlaps Detected:")
        for file, branches in overlaps.items():
            lines.append(f"  * File: {file} -> Modified in: {', '.join(branches)}")
    else:
        lines.append("\n[OK] No file modification overlaps detected across active worktrees.")

    return "\n".join(lines)

def watch_dashboard(interval_sec=3):
    import time
    try:
        while True:
            os.system('cls' if os.name == 'nt' else 'clear')
            data = generate_dashboard_data()
            print(render_dashboard_text(data))
            print(f"\n[Watch Mode Active - Updating every {interval_sec}s. Press Ctrl+C to exit]")
            time.sleep(interval_sec)
    except KeyboardInterrupt:
        print("\nExited watch mode.")

def main():
    parser = argparse.ArgumentParser(description="Render NGPowers Worktree Dashboard.")
    parser.add_argument("--json", action="store_true", help="Output dashboard data as JSON.")
    parser.add_argument("--watch", "-w", action="store_true", help="Watch mode: continuously re-render dashboard.")
    parser.add_argument("--interval", type=int, default=3, help="Watch mode refresh interval in seconds (default: 3).")
    args = parser.parse_args()

    if args.watch:
        watch_dashboard(args.interval)
    elif args.json:
        data = generate_dashboard_data()
        print(json.dumps(data, indent=2))
    else:
        data = generate_dashboard_data()
        print(render_dashboard_text(data))

if __name__ == "__main__":
    main()

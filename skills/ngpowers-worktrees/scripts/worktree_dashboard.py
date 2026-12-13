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
from load_config import discover_git_repos, get_project_root, get_target_branch, read_worktree_task_manifest
from state_db import extract_task_id_from_branch, is_task_active, resolve_db_path as _state_resolve_db_path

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
    res = subprocess.run(
        cmd,
        shell=isinstance(cmd, str),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=cwd,
    )
    if res.returncode != 0:
        return False, res.stdout, res.stderr
    return True, res.stdout, res.stderr

def _parse_porcelain_worktrees(repo_dir, component=None):
    """Discover worktrees for a single Git repository using `git worktree list --porcelain`."""
    success, stdout, _ = run_cmd(["git", "worktree", "list", "--porcelain"], cwd=repo_dir)
    entries = []
    if not success or not stdout:
        return entries

    repo_abs = os.path.abspath(repo_dir)
    repo_norm = os.path.normcase(repo_abs)
    curr = {}

    def _flush():
        if not curr.get("path"):
            return
        wt_abs = os.path.abspath(curr["path"])
        entries.append({
            "path": wt_abs,
            "branch": curr.get("branch", ""),
            "repo_root": repo_abs,
            "component": component,
            "is_repo_main": (os.path.normcase(wt_abs) == repo_norm),
        })

    for raw in stdout.splitlines():
        line = raw.strip()
        if not line:
            _flush()
            curr = {}
            continue
        if line.startswith("worktree "):
            curr["path"] = line[len("worktree "):].strip()
        elif line.startswith("branch "):
            ref = line[len("branch "):].strip()
            curr["branch"] = ref.replace("refs/heads/", "")
    _flush()
    return entries


def get_active_worktrees(project_root):
    """Discover active worktrees across single-repo, components[*].path, and .ngpowers/workspaces/**/.git."""
    root_abs = os.path.abspath(project_root)
    root_norm = os.path.normcase(root_abs)
    has_root_git = os.path.exists(os.path.join(root_abs, ".git"))
    workspaces_dir = os.path.join(root_abs, ".ngpowers", "workspaces")

    worktrees = []
    seen_paths = set()

    for repo in discover_git_repos(root_abs):
        for wt in _parse_porcelain_worktrees(repo["path"], component=repo.get("component")):
            wt_norm = os.path.normcase(wt["path"])
            if wt_norm in seen_paths:
                continue
            # In single-repo keep root main checkout; in polyrepo omit child base repo checkouts
            if wt["is_repo_main"] and not (has_root_git and wt_norm == root_norm):
                continue
            seen_paths.add(wt_norm)
            worktrees.append({
                "path": wt["path"],
                "branch": wt["branch"],
                "repo_root": wt["repo_root"],
                "component": wt["component"],
                "is_main": (has_root_git and wt_norm == root_norm),
            })

    if os.path.isdir(workspaces_dir):
        for root, dirs, _ in os.walk(workspaces_dir):
            if os.path.exists(os.path.join(root, ".git")):
                ws_abs = os.path.abspath(root)
                ws_norm = os.path.normcase(ws_abs)
                dirs[:] = []
                if ws_norm in seen_paths:
                    continue
                seen_paths.add(ws_norm)
                ok_br, out_br, _ = run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=ws_abs)
                branch = out_br.strip() if ok_br and out_br.strip() not in ("", "HEAD") else ""
                rel_ws = os.path.relpath(ws_abs, workspaces_dir).replace("\\", "/")
                parts = rel_ws.split("/")
                comp = parts[1] if len(parts) >= 2 and os.path.isdir(os.path.join(root_abs, parts[1])) else os.path.basename(ws_abs)
                worktrees.append({
                    "path": ws_abs,
                    "branch": branch or rel_ws,
                    "repo_root": ws_abs,
                    "component": comp if comp != os.path.basename(ws_abs) or os.path.isdir(os.path.join(root_abs, comp)) else None,
                    "is_main": False,
                })

    return worktrees


def get_tasks_index(db_path):
    """Load tasks from state.db indexed both by task_id and by branch_name (preferring active tasks)."""
    by_task_id = {}
    by_branch = {}
    if not os.path.exists(db_path):
        return by_task_id, by_branch
    conn = None
    try:
        conn = sqlite3.connect(db_path, timeout=30.0)
        conn.execute("PRAGMA busy_timeout = 30000;")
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
            info = {
                "task_id": r["task_id"],
                "branch_name": r["branch_name"],
                "title": r["title"] if "title" in cols else "Active Task",
                "phase": r["current_phase"],
                "status": r["status"],
            }
            by_task_id[r["task_id"]] = info
            branch = r["branch_name"]
            if branch:
                prev = by_branch.get(branch)
                if prev is None or (is_task_active(info["status"]) and not is_task_active(prev.get("status"))):
                    by_branch[branch] = info
    except Exception as e:
        print(f"Warning: DB query error: {e}", file=sys.stderr)
    finally:
        if conn:
            conn.close()
    return by_task_id, by_branch


def get_tasks_map(db_path):
    _, by_branch = get_tasks_index(db_path)
    return by_branch

_IGNORED_OVERLAP_PREFIXES = (".ngpowers/", ".agents/")
_IGNORED_OVERLAP_BASENAMES = {".ngpowers_task.json"}


def _is_ignorable_overlap_file(rel_path):
    norm = rel_path.replace("\\", "/").strip().strip('"')
    if not norm:
        return True
    if os.path.basename(norm) in _IGNORED_OVERLAP_BASENAMES:
        return True
    return any(norm.startswith(pref) for pref in _IGNORED_OVERLAP_PREFIXES)


def check_worktree_modified_files(worktree_path):
    success, stdout, _ = run_cmd(["git", "status", "--porcelain"], cwd=worktree_path)
    if not success or not stdout:
        return []
    files = []
    for line in stdout.splitlines():
        if len(line) > 3:
            raw_path = line[3:].strip()
            if " -> " in raw_path:
                raw_path = raw_path.split(" -> ", 1)[1].strip()
            rel_path = raw_path.replace("\\", "/").strip('"')
            if not _is_ignorable_overlap_file(rel_path):
                files.append(rel_path)
    return files

def _list_git_worktrees(project_root):
    """Discover all active linked worktrees across single-repo and polyrepo layouts."""
    return [wt for wt in get_active_worktrees(project_root) if not wt.get("is_main")]


def _collect_worktree_changed_files(ws_path, branch_name, target_branch="main"):
    """Collect both uncommitted and branch-committed modified files in a worktree."""
    files = set(check_worktree_modified_files(ws_path))
    safe_target = str(target_branch or "main").strip()
    if safe_target.startswith("-") or any(ch.isspace() for ch in safe_target):
        raise ValueError(f"Unsafe target_branch: {target_branch!r}")
    if branch_name and branch_name != safe_target:
        diff_range = safe_target + "...HEAD"
        try:
            res = subprocess.run(
                ["git", "diff", diff_range, "--name-only"],
                cwd=ws_path,
                shell=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
            )
            if res.returncode == 0:
                for f in res.stdout.splitlines():
                    if f.strip():
                        files.add(f.strip().replace("\\", "/"))
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"Warning: Could not diff worktree {branch_name}: {exc}", file=sys.stderr)
    return sorted(files)


def get_cross_worktree_overlaps(project_root):
    root_abs = os.path.abspath(project_root)
    workspaces_dir = os.path.join(root_abs, ".ngpowers", "workspaces")
    ws_dir_norm = os.path.normcase(os.path.abspath(workspaces_dir))
    default_target = get_target_branch(root_abs) or "main"

    file_map = {}
    root_norm = os.path.normcase(root_abs)
    worktrees = get_active_worktrees(root_abs)

    seen_paths = set()
    for wt in worktrees:
        ws_path = os.path.abspath(wt["path"])
        ws_norm = os.path.normcase(ws_path)
        if ws_norm == root_norm or ws_norm in seen_paths or not os.path.isdir(ws_path):
            continue
        seen_paths.add(ws_norm)

        comp = wt.get("component")
        target_branch = (get_target_branch(root_abs, component=comp) if comp else default_target) or default_target
        branch_name = wt.get("branch") or os.path.basename(ws_path)
        if ws_norm.startswith(ws_dir_norm + os.sep):
            rel_ws = os.path.relpath(ws_path, workspaces_dir).replace("\\", "/")
            label = rel_ws if comp else branch_name
        else:
            label = branch_name

        for f in _collect_worktree_changed_files(ws_path, branch_name, target_branch):
            # In polyrepo, scope changed file paths by component so independent repos don't falsely overlap
            file_key = f"{comp}/{f}" if comp and os.path.normcase(wt.get("repo_root", root_abs)) != root_norm else f
            file_map.setdefault(file_key, set()).add(label)

    overlaps = {f: sorted(branches) for f, branches in file_map.items() if len(branches) > 1}
    return overlaps


def _resolve_worktree_task(wt, workspaces_dir, by_task_id, by_branch):
    """Resolve state.db task info by .ngpowers_task.json (when branch-consistent), folder task_id, or branch_name."""
    if wt.get("is_main"):
        return {}
    path = wt["path"]
    branch = wt.get("branch", "")

    ws_norm = os.path.normcase(os.path.abspath(workspaces_dir))
    wt_norm = os.path.normcase(os.path.abspath(path))
    first_seg = ""
    if wt_norm.startswith(ws_norm + os.sep):
        rel_ws = os.path.relpath(path, workspaces_dir).replace("\\", "/")
        first_seg = rel_ws.split("/")[0]

    manifest = read_worktree_task_manifest(path)
    m_tid = str(manifest.get("task_id") or "").strip()
    m_br = str(manifest.get("branch") or "").strip()
    manifest_branch_mismatch = bool(branch and branch != "detached" and m_br and m_br != branch)

    if m_tid and not manifest_branch_mismatch and m_tid in by_task_id:
        if not first_seg or first_seg not in by_task_id or first_seg == m_tid:
            return by_task_id[m_tid]

    if first_seg and first_seg in by_task_id:
        return by_task_id[first_seg]

    if first_seg:
        top_manifest = read_worktree_task_manifest(os.path.join(workspaces_dir, first_seg))
        top_tid = str(top_manifest.get("task_id") or "").strip()
        top_br = str(top_manifest.get("branch") or "").strip()
        top_mismatch = bool(branch and branch != "detached" and top_br and top_br != branch)
        if top_tid and not top_mismatch and top_tid in by_task_id:
            return by_task_id[top_tid]

    if branch in by_branch:
        return by_branch[branch]

    extracted_tid = extract_task_id_from_branch(branch)
    if extracted_tid and extracted_tid in by_task_id:
        return by_task_id[extracted_tid]

    if m_tid and not manifest_branch_mismatch:
        return {"task_id": m_tid, "title": manifest.get("title", "Active Task"), "status": "active"}
    return {}


def generate_dashboard_data(project_root=None):
    if not project_root:
        project_root = get_project_root()
    root_abs = os.path.abspath(project_root)
    workspaces_dir = os.path.join(root_abs, ".ngpowers", "workspaces")
    ws_norm = os.path.normcase(os.path.abspath(workspaces_dir))

    db_path = resolve_db_path(root_abs)
    worktrees = get_active_worktrees(root_abs)
    by_task_id, by_branch = get_tasks_index(db_path)
    overlaps = get_cross_worktree_overlaps(root_abs)

    items = []
    for wt in worktrees:
        branch = wt.get("branch", "")
        path = wt["path"]
        is_main = bool(wt.get("is_main", os.path.normcase(os.path.abspath(path)) == os.path.normcase(root_abs)))
        task_info = _resolve_worktree_task(wt, workspaces_dir, by_task_id, by_branch)

        modified_files = check_worktree_modified_files(path) if os.path.exists(path) else []

        rel_ws = None
        if os.path.normcase(os.path.abspath(path)).startswith(ws_norm + os.sep):
            rel_ws = os.path.relpath(path, workspaces_dir).replace("\\", "/")
        branch_overlaps = [
            f for f, branches in overlaps.items()
            if branch in branches or (rel_ws and rel_ws in branches)
        ]

        phase_str = f"Phase {task_info.get('phase', 0)}" if "phase" in task_info else "Main Repo"
        if is_main:
            phase_str = "Main Branch"

        item = {
            "branch": branch or "detached",
            "path": path,
            "is_main": is_main,
            "task_id": task_info.get("task_id", "N/A"),
            "title": task_info.get("title", "Main Workspace"),
            "phase": phase_str,
            "status": task_info.get("status", "active" if not is_main else "main"),
            "modified_count": len(modified_files),
            "overlaps": branch_overlaps,
        }
        if wt.get("component"):
            item["component"] = wt["component"]
        items.append(item)

    return {
        "worktrees": items,
        "overlaps": overlaps,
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

def watch_dashboard(interval_sec=3, max_iterations=None):
    import time
    iterations = 0
    try:
        while max_iterations is None or iterations < max_iterations:
            sys.stdout.write("\033[2J\033[H")
            sys.stdout.flush()
            data = generate_dashboard_data()
            print(render_dashboard_text(data))
            print(f"\n[Watch Mode Active - Updating every {interval_sec}s. Press Ctrl+C to exit]")
            iterations += 1
            if max_iterations is not None and iterations >= max_iterations:
                break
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

#!/usr/bin/env python3
import os
import sys
import argparse
import subprocess
import shutil
import platform

def run_cmd(cmd, cwd=None):
    print(f"Running: {cmd}")
    res = subprocess.run(cmd, shell=True, capture_output=True, text=True, cwd=cwd)
    if res.returncode != 0:
        print(f"Error: {res.stderr.strip()}", file=sys.stderr)
        return False, res.stdout, res.stderr
    return True, res.stdout, res.stderr

def is_junction_or_symlink(path):
    if not os.path.exists(path) and not os.path.islink(path):
        return False
    if os.path.islink(path):
        return True
    if platform.system() == "Windows":
        # Check if path is a Windows Directory Junction or Reparse Point
        try:
            if hasattr(os.path, 'isjunction'):
                return os.path.isjunction(path)
            # Fallback for Python < 3.12: check reparse point attribute
            import ctypes
            FILE_ATTRIBUTE_REPARSE_POINT = 0x400
            attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))
            return attrs != -1 and bool(attrs & FILE_ATTRIBUTE_REPARSE_POINT)
        except Exception:
            return False
    return False

def remove_junction_or_link(dest):
    """Safely remove a junction or symlink without removing contents of the target."""
    if platform.system() == "Windows":
        cmd = f'cmd /c rmdir "{os.path.abspath(dest)}"'
        success, _, _ = run_cmd(cmd)
        return success
    else:
        try:
            os.unlink(dest)
            return True
        except Exception as e:
            print(f"Failed to unlink {dest}: {e}")
            return False

def handle_remove_readonly(func, path, exc_info):
    """Handler for shutil.rmtree to unlock read-only files on Windows."""
    import stat
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except Exception as e:
        print(f"Warning: Could not remove path {path}: {e}", file=sys.stderr)

def create_junction(src, dest):
    if os.path.exists(dest) or os.path.islink(dest):
        if is_junction_or_symlink(dest):
            if not remove_junction_or_link(dest):
                print(f"Failed to remove existing symlink/junction {dest}")
                return False
        else:
            print(f"Destination {dest} already exists and is a real directory/file. Skipping link creation.")
            return False

    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if platform.system() == "Windows":
        cmd = f'mklink /j "{os.path.abspath(dest)}" "{os.path.abspath(src)}"'
        success, _, _ = run_cmd(cmd)
        return success
    else:
        try:
            os.symlink(os.path.abspath(src), os.path.abspath(dest))
            print(f"Linked: {dest} -> {src}")
            return True
        except Exception as e:
            print(f"Failed to create symlink: {e}")
            return False

def get_project_root(target_dir=None):
    search_starts = []
    if target_dir:
        search_starts.append(os.path.abspath(target_dir))
    search_starts.append(os.getcwd())
    search_starts.append(os.path.abspath(os.path.dirname(__file__)))

    for start in search_starts:
        curr = start
        while curr and curr != os.path.dirname(curr):
            if os.path.exists(os.path.join(curr, ".git")):
                return curr
            curr = os.path.dirname(curr)

    return os.path.abspath(target_dir) if target_dir else os.getcwd()

def resolve_db_path(repo_dir=None):
    project_root = get_project_root(repo_dir)
    script_dir = os.path.dirname(os.path.abspath(__file__))
    parent_dir_name = os.path.basename(script_dir)
    if parent_dir_name.lower() in ("ngpowers", ".ngpowers"):
        db_dir = ".ngpowers"
    elif parent_dir_name.lower() in ("agents", ".agents"):
        db_dir = ".agents"
    else:
        db_dir = ".ngpowers"
    return os.path.join(project_root, db_dir, "state.db")

def auto_prune_worktrees(project_root):
    """Run git worktree prune to clear stale metadata."""
    run_cmd("git worktree prune", cwd=project_root)

def setup_worktree(branch_name, repo_dir=None):
    project_root = get_project_root(repo_dir)
    if not os.path.exists(os.path.join(project_root, ".git")):
        print(f"Error: Target path '{project_root}' is not a Git repository (no .git found). Pass --repo-dir <path-to-git-repo> or execute from within a Git repo.", file=sys.stderr)
        return False

    auto_prune_worktrees(project_root)

    workspace_dir = os.path.join(project_root, ".ngpowers", "workspaces", branch_name)

    if os.path.exists(workspace_dir):
        print(f"Workspace directory already exists: {workspace_dir}")
        return False

    # Check if branch exists accurately using rev-parse
    branch_exists, _, _ = run_cmd(f'git rev-parse --verify --quiet refs/heads/{branch_name}', cwd=project_root)

    # Prepare git worktree command
    if branch_exists:
        cmd = f'git worktree add "{workspace_dir}" "{branch_name}"'
    else:
        cmd = f'git worktree add "{workspace_dir}" -b "{branch_name}"'

    success, _, stderr = run_cmd(cmd, cwd=project_root)
    if not success:
        if "already checked out" in stderr:
            print("Tip: If the worktree directory was manually deleted, run 'git worktree prune' to clean up Git metadata.", file=sys.stderr)
        return False

    print(f"Created worktree at: {workspace_dir}")

    # Walk through the main repository to find package.json and link node_modules
    for root, dirs, files in os.walk(project_root):
        # Skip hidden folders and build caches
        dirs[:] = [d for d in dirs if d not in (".git", "node_modules", ".ngpowers", ".agents")]
        
        if "package.json" in files:
            rel_path = os.path.relpath(root, project_root)
            main_node_modules = os.path.join(root, "node_modules")
            
            # If main node_modules exists, link it to the worktree workspace
            if os.path.exists(main_node_modules):
                target_node_modules = os.path.join(workspace_dir, rel_path, "node_modules")
                print(f"Found node_modules in main repo at: {rel_path}. Linking...")
                create_junction(main_node_modules, target_node_modules)

            # Calculate worktree index for dynamic port offset
            workspaces_dir = os.path.join(project_root, ".ngpowers", "workspaces")
            wt_index = len(os.listdir(workspaces_dir)) if os.path.exists(workspaces_dir) else 1

            # Copy and apply dynamic port offset to .env files
            for file in files:
                if file.startswith(".env"):
                    src_env = os.path.join(root, file)
                    dest_env = os.path.join(workspace_dir, rel_path, file)
                    try:
                        shutil.copy2(src_env, dest_env)
                        
                        # Apply port offset to PORT, SERVER_PORT, APP_PORT lines
                        modified_env = False
                        env_lines = []
                        with open(dest_env, "r", encoding="utf-8", errors="ignore") as ef:
                            for line in ef:
                                line_str = line.strip()
                                if any(line_str.startswith(prefix) for prefix in ("PORT=", "SERVER_PORT=", "APP_PORT=")):
                                    key, val = line_str.split("=", 1)
                                    try:
                                        base_port = int(val.strip())
                                        new_port = base_port + wt_index
                                        env_lines.append(f"{key}={new_port}\n")
                                        modified_env = True
                                        print(f"Dynamic Port Offset applied: {key}={new_port} in {os.path.join(rel_path, file)}")
                                    except ValueError:
                                        env_lines.append(line)
                                else:
                                    env_lines.append(line)
                        
                        if modified_env:
                            with open(dest_env, "w", encoding="utf-8") as ef:
                                ef.writelines(env_lines)

                        print(f"Copied env file: {os.path.join(rel_path, file)}")
                    except Exception as e:
                        print(f"Failed to copy env file: {e}")

    print(f"\nWorkspace setup completed successfully!")
    print(f"To start working, change directory to: {workspace_dir}")
    return True

def verify_pre_archival_gate(branch_name, force=False, repo_dir=None):
    """
    Pre-Archival Safety Gate:
    1. Checks for uncommitted changes in the worktree workspace (Dirty Check).
    2. Resolves target_branch dynamically from config.yml via load_config.py.
    3. Ensures local merge into target_branch (or attempts merge).
    4. If remote 'origin' is configured, pushes target_branch to origin.
    Returns (True, msg) if gate passed or merged successfully, (False, error_msg) if blocked.
    """
    project_root = get_project_root(repo_dir)
    workspace_dir = os.path.join(project_root, ".ngpowers", "workspaces", branch_name)

    # 1. Uncommitted changes check (Dirty Check)
    check_dir = workspace_dir if os.path.exists(workspace_dir) else project_root
    success, stdout, _ = run_cmd("git status --porcelain", cwd=check_dir)
    if success and stdout.strip():
        dirty_lines = stdout.strip().splitlines()
        print(f"[ERROR] Pre-Archival Gate Failed: Worktree for branch '{branch_name}' has uncommitted changes:", file=sys.stderr)
        for line in dirty_lines[:10]:
            print(f"   {line}", file=sys.stderr)
        if len(dirty_lines) > 10:
            print(f"   ... and {len(dirty_lines) - 10} more files", file=sys.stderr)
        if not force:
            print("Please commit or stash your changes in the worktree before archiving/removing.", file=sys.stderr)
            return False, "Uncommitted changes in worktree"
        else:
            print("Warning: Force flag set. Proceeding despite uncommitted changes.", file=sys.stderr)

    # 2. Determine target_branch dynamically from config.yml
    target_branch = "main"
    try:
        from load_config import get_target_branch
        target_branch = get_target_branch(project_root)
    except Exception:
        pass

    # 3. Check if branch_name exists in Git
    branch_exists, _, _ = run_cmd(f"git rev-parse --verify --quiet refs/heads/{branch_name}", cwd=project_root)
    if not branch_exists:
        print(f"Branch '{branch_name}' does not exist in local Git repository. Skipping merge check.")
        return True, "Branch does not exist"

    # 4. Check if branch_name is ancestor of target_branch (merged)
    is_ancestor, _, _ = run_cmd(f"git merge-base --is-ancestor refs/heads/{branch_name} refs/heads/{target_branch}", cwd=project_root)
    if not is_ancestor:
        print(f"Branch '{branch_name}' is not yet merged into target branch '{target_branch}'. Merging locally now...")
        merge_cmd = f"git checkout {target_branch} && git merge {branch_name} --no-ff -m \"Merge branch '{branch_name}' into {target_branch}\""
        merged_ok, stdout, stderr = run_cmd(merge_cmd, cwd=project_root)
        if not merged_ok:
            print(f"[ERROR] Pre-Archival Gate Failed: Cannot automatically merge branch '{branch_name}' into '{target_branch}': {stderr}", file=sys.stderr)
            if not force:
                return False, f"Merge conflict when merging '{branch_name}' into '{target_branch}'"
        else:
            print(f"[OK] Successfully merged '{branch_name}' into target branch '{target_branch}'.")

    # 5. Remote Sync Check
    has_remote, remote_out, _ = run_cmd("git remote", cwd=project_root)
    if has_remote and "origin" in remote_out.split():
        print(f"Checking remote sync with origin for target branch '{target_branch}'...")
        push_ok, _, push_err = run_cmd(f"git push origin {target_branch}", cwd=project_root)
        if push_ok:
            print(f"[OK] Successfully pushed '{target_branch}' to origin.")
        else:
            print(f"Warning: Failed to push '{target_branch}' to origin: {push_err}", file=sys.stderr)
            if not force:
                print("Tip: Use --force if you want to bypass remote push requirement.", file=sys.stderr)
                return False, "Failed to push target_branch to remote origin"
    else:
        print(f"[OK] Local repository: no origin remote configured. Local merge into '{target_branch}' complete.")

    return True, "Gate passed"

def remove_worktree(branch_name, repo_dir=None, force=False):
    project_root = get_project_root(repo_dir)

    # Run Pre-Archival Safety Gate check unless force=True
    gate_ok, gate_msg = verify_pre_archival_gate(branch_name, force=force, repo_dir=repo_dir)
    if not gate_ok:
        print(f"Error: Pre-Archival Safety Gate blocked worktree removal for branch '{branch_name}': {gate_msg}", file=sys.stderr)
        return False

    workspace_dir = os.path.join(project_root, ".ngpowers", "workspaces", branch_name)

    if not os.path.exists(workspace_dir):
        print(f"Workspace directory does not exist: {workspace_dir}")
        auto_prune_worktrees(project_root)
        return True

    # Safely find and unlink all junctions inside workspace_dir before deleting folder
    for root, dirs, files in os.walk(workspace_dir, topdown=False):
        for d in dirs:
            dir_path = os.path.join(root, d)
            if is_junction_or_symlink(dir_path):
                remove_junction_or_link(dir_path)

    # Remove the worktree via git
    cmd = f'git worktree remove "{workspace_dir}" --force'
    success, _, stderr = run_cmd(cmd, cwd=project_root)
    if not success:
        print(f"Warning: git worktree remove returned error. Ensure no processes are locking files in {workspace_dir}.", file=sys.stderr)

    # In case any files remain, delete the folder safely
    if os.path.exists(workspace_dir):
        try:
            shutil.rmtree(workspace_dir, onerror=handle_remove_readonly)
            print(f"Cleaned up directory: {workspace_dir}")
        except Exception as e:
            print(f"Failed to delete directory {workspace_dir}: {e}")

    auto_prune_worktrees(project_root)

    # Clean up SQLite task database records for this branch
    db_path = resolve_db_path(repo_dir)
    if os.path.exists(db_path):
        try:
            import sqlite3
            conn = sqlite3.connect(db_path)
            cursor = conn.cursor()
            cursor.execute("DELETE FROM tasks WHERE branch_name = ?;", (branch_name,))
            conn.commit()
            conn.close()
            print(f"Cleaned up SQLite task database records for branch: {branch_name}")
        except Exception as e:
            print(f"Warning: Failed to clean up database records: {e}", file=sys.stderr)

    return True

def list_worktrees(repo_dir=None):
    project_root = get_project_root(repo_dir)
    auto_prune_worktrees(project_root)
    success, stdout, _ = run_cmd("git worktree list", cwd=project_root)
    if success:
        print(stdout)
    return success

def prune_worktrees(repo_dir=None, force=False):
    """Remove worktrees whose corresponding tasks are completed or archived."""
    project_root = get_project_root(repo_dir)
    auto_prune_worktrees(project_root)
    workspaces_dir = os.path.join(project_root, ".ngpowers", "workspaces")

    if not os.path.exists(workspaces_dir):
        print(f"No workspaces directory found at: {workspaces_dir}")
        return True

    db_path = resolve_db_path(repo_dir)
    completed_branches = set()

    if os.path.exists(db_path):
        try:
            import sqlite3
            conn = sqlite3.connect(db_path)
            cursor = conn.cursor()
            rows = cursor.execute(
                "SELECT t.branch_name FROM tasks t "
                "LEFT JOIN task_artifacts ta ON t.task_id = ta.task_id "
                "WHERE t.current_phase = 4 OR t.status = 'completed' OR ta.artifact_dir LIKE 'docs/archive%';"
            ).fetchall()
            for r in rows:
                if r[0]:
                    completed_branches.add(r[0])
            conn.close()
        except Exception as e:
            print(f"Warning DB query error: {e}", file=sys.stderr)

    pruned_count = 0
    for branch_name in os.listdir(workspaces_dir):
        if branch_name in completed_branches:
            print(f"Pruning completed/archived worktree for branch: {branch_name}")
            if remove_worktree(branch_name, repo_dir, force=force):
                pruned_count += 1

    print(f"Prune completed. Removed {pruned_count} worktree(s).")
    return True

def spawn_worktree(branch_name, task_id=None, title=None, repo_dir=None):
    """Programmatically setup a worktree workspace and initialize task state in SQLite."""
    print(f"Spawning isolated worktree workspace for branch: {branch_name}...")
    success = setup_worktree(branch_name, repo_dir)
    if not success:
        return False

    db_path = resolve_db_path(repo_dir)
    project_root = get_project_root(repo_dir)
    workspace_dir = os.path.join(project_root, ".ngpowers", "workspaces", branch_name)

    if not task_id:
        import uuid
        task_id = f"TASK-{uuid.uuid4().hex[:6].upper()}"

    if not title:
        title = f"Parallel Task for {branch_name}"

    try:
        from state_db import StateDB
        db = StateDB(db_path)
        cursor = db.conn.cursor()
        
        # Check if title column exists in tasks table before inserting
        cursor.execute("PRAGMA table_info(tasks);")
        cols = [r[1] for r in cursor.fetchall()]
        
        if "title" in cols:
            cursor.execute(
                "INSERT OR REPLACE INTO tasks (task_id, branch_name, current_phase, status, title) VALUES (?, ?, 0, 'active', ?);",
                (task_id, branch_name, title)
            )
        else:
            cursor.execute(
                "INSERT OR REPLACE INTO tasks (task_id, branch_name, current_phase, status) VALUES (?, ?, 0, 'active');",
                (task_id, branch_name)
            )
        db.conn.commit()
        db.close()
        print(f"Initialized task {task_id} ('{title}') in SQLite state DB.")
    except Exception as e:
        print(f"Warning: Failed to initialize state DB record: {e}", file=sys.stderr)

    # Write self-contained task manifest .ngpowers_task.json inside worktree root
    manifest_path = os.path.join(workspace_dir, ".ngpowers_task.json")
    try:
        import json
        from datetime import datetime
        manifest = {
            "task_id": task_id,
            "branch": branch_name,
            "title": title,
            "created_at": datetime.now().isoformat(),
            "workspace_path": os.path.relpath(workspace_dir, project_root)
        }
        with open(manifest_path, "w", encoding="utf-8") as mf:
            json.dump(manifest, mf, indent=2, ensure_ascii=False)
        print(f"Created task manifest file: .ngpowers_task.json")
    except Exception as e:
        print(f"Warning: Failed to write .ngpowers_task.json manifest: {e}", file=sys.stderr)

    print(f"Worktree spawn complete. Path: {workspace_dir}")
    return True

def show_dashboard(as_json=False):
    """Render dashboard matrix of active worktrees."""
    try:
        import worktree_dashboard
        data = worktree_dashboard.generate_dashboard_data()
        if as_json:
            import json
            print(json.dumps(data, indent=2))
        else:
            print(worktree_dashboard.render_dashboard_text(data))
    except Exception as e:
        print(f"Error rendering dashboard: {e}", file=sys.stderr)

def check_overlaps(as_json=False):
    """Check for cross-worktree file modification overlaps."""
    try:
        import worktree_dashboard
        project_root = get_project_root()
        overlaps = worktree_dashboard.get_cross_worktree_overlaps(project_root)
        if as_json:
            import json
            print(json.dumps(overlaps, indent=2))
        else:
            if overlaps:
                print("[!] Cross-Worktree File Overlaps Detected:")
                for file, branches in overlaps.items():
                    print(f"  * {file} -> Modified in: {', '.join(branches)}")
            else:
                print("[OK] No file modification overlaps detected across active worktrees.")
    except Exception as e:
        print(f"Error checking overlaps: {e}", file=sys.stderr)

def merge_worktree(branch_name, force=False, repo_dir=None):
    """Full lifecycle merge: Verification -> Merge into target_branch -> Task Archival -> Worktree Removal."""
    project_root = get_project_root(repo_dir)
    db_path = resolve_db_path(repo_dir)

    task_id = None
    if os.path.exists(db_path):
        try:
            import sqlite3
            conn = sqlite3.connect(db_path)
            cursor = conn.cursor()
            row = cursor.execute("SELECT task_id FROM tasks WHERE branch_name = ?;", (branch_name,)).fetchone()
            if row:
                task_id = row[0]
            conn.close()
        except Exception as e:
            print(f"Warning DB query error: {e}", file=sys.stderr)

    # 1. Verification Gate
    if task_id and not force:
        try:
            from validate_verify import validate_verify
            res = validate_verify(task_id, project_root, db_path)
            if not res.get("passed"):
                print(f"Error: Cannot merge branch '{branch_name}'. Phase 4 Verification Gate failed for task '{task_id}'.", file=sys.stderr)
                print(f"Details: {res.get('message')}", file=sys.stderr)
                print("Use --force to bypass verification gate if needed.", file=sys.stderr)
                return False
            print(f"[OK] Phase 4 Verification Gate passed for task {task_id}.")
        except Exception as e:
            print(f"Warning: Verification gate check error: {e}", file=sys.stderr)

    # 2. Determine target_branch from config.yml
    target_branch = "main"
    try:
        from load_config import get_target_branch
        target_branch = get_target_branch(project_root)
    except Exception:
        pass

    # 3. Perform Git Merge into target_branch
    print(f"Merging branch '{branch_name}' into target branch '{target_branch}'...")
    success, stdout, stderr = run_cmd(f"git checkout {target_branch} && git merge {branch_name}", cwd=project_root)
    if not success:
        print(f"Error merging branch '{branch_name}' into '{target_branch}': {stderr}", file=sys.stderr)
        return False
    print(f"[OK] Successfully merged '{branch_name}' into '{target_branch}'.")

    # 4. Archive task if task_id exists
    if task_id:
        try:
            from archive_task import archive_task
            arc_res = archive_task(task_id, project_root, db_path)
            print(f"[OK] Task {task_id} archival status: {arc_res.get('status')}")
        except Exception as e:
            print(f"Warning: Archival error for task {task_id}: {e}", file=sys.stderr)

    # 5. Remove worktree
    remove_worktree(branch_name, repo_dir)
    print(f"[OK] Full lifecycle merge complete for branch '{branch_name}'.")
    return True

def main():
    parent_parser = argparse.ArgumentParser(add_help=False)
    parent_parser.add_argument("--repo-dir", help="Path to target Git repository for multi-repo structures.")

    parser = argparse.ArgumentParser(description="Manage Git Worktrees for parallel development.", parents=[parent_parser])
    subparsers = parser.add_subparsers(dest="command", required=True)

    add_parser = subparsers.add_parser("add", help="Add a new isolated worktree workspace.", parents=[parent_parser])
    add_parser.add_argument("branch", help="Name of the branch to create/checkout.")

    spawn_parser = subparsers.add_parser("spawn", help="Spawn an isolated worktree and initialize SDLC task state.", parents=[parent_parser])
    spawn_parser.add_argument("branch", help="Name of the branch to create/checkout.")
    spawn_parser.add_argument("--task-id", help="Optional task ID.")
    spawn_parser.add_argument("--title", help="Optional task title.")

    merge_parser = subparsers.add_parser("merge", help="Full lifecycle merge: Validate -> Git Merge -> Archive -> Teardown.", parents=[parent_parser])
    merge_parser.add_argument("branch", help="Name of the branch workspace to merge.")
    merge_parser.add_argument("--force", action="store_true", help="Bypass verification quality gate.")

    remove_parser = subparsers.add_parser("remove", help="Remove an existing worktree workspace.", parents=[parent_parser])
    remove_parser.add_argument("branch", help="Name of the branch workspace to remove.")
    remove_parser.add_argument("--force", action="store_true", help="Bypass Pre-Archival Safety Gate.")

    list_parser = subparsers.add_parser("list", help="List all active git worktrees.", parents=[parent_parser])

    prune_parser = subparsers.add_parser("prune", help="Prune worktrees of completed or archived tasks.", parents=[parent_parser])
    prune_parser.add_argument("--force", action="store_true", help="Bypass Pre-Archival Safety Gate.")

    dashboard_parser = subparsers.add_parser("dashboard", help="Render visual dashboard of active worktrees.", parents=[parent_parser])
    dashboard_parser.add_argument("--json", action="store_true", help="Output data as JSON.")
    dashboard_parser.add_argument("--watch", "-w", action="store_true", help="Watch mode: continuously re-render dashboard.")
    dashboard_parser.add_argument("--interval", type=int, default=3, help="Watch mode refresh interval in seconds.")

    overlaps_parser = subparsers.add_parser("overlaps", help="Check for overlapping file modifications across worktrees.", parents=[parent_parser])
    overlaps_parser.add_argument("--json", action="store_true", help="Output data as JSON.")

    args = parser.parse_args()

    repo_dir = getattr(args, "repo_dir", None)
    force = getattr(args, "force", False)

    if args.command == "add":
        setup_worktree(args.branch, repo_dir)
    elif args.command == "spawn":
        spawn_worktree(args.branch, args.task_id, args.title, repo_dir)
    elif args.command == "merge":
        merge_worktree(args.branch, force, repo_dir)
    elif args.command == "remove":
        remove_worktree(args.branch, repo_dir, force=force)
    elif args.command == "list":
        list_worktrees(repo_dir)
    elif args.command == "prune":
        prune_worktrees(repo_dir, force=force)
    elif args.command == "dashboard":
        if args.watch:
            import worktree_dashboard
            worktree_dashboard.watch_dashboard(args.interval)
        else:
            show_dashboard(args.json)
    elif args.command == "overlaps":
        check_overlaps(args.json)

if __name__ == "__main__":
    main()




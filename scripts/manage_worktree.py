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

def create_junction(src, dest):
    if os.path.exists(dest):
        if os.path.islink(dest) or (platform.system() == "Windows" and os.path.isdir(dest)):
            try:
                if platform.system() == "Windows":
                    os.rmdir(dest) # Removes directory junction on Windows
                else:
                    os.unlink(dest)
            except Exception as e:
                print(f"Failed to remove existing symlink/junction {dest}: {e}")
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

def resolve_db_path():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    parent_dir_name = os.path.basename(os.path.abspath(os.path.join(script_dir, "..")))
    if parent_dir_name.lower() in ("ngpowers", ".ngpowers"):
        parent_dir_name = ".ngpowers"
    elif parent_dir_name.lower() in ("agents", ".agents"):
        parent_dir_name = ".agents"
        
    curr = os.getcwd()
    while curr != os.path.dirname(curr):
        if os.path.exists(os.path.join(curr, ".git")):
            return os.path.join(curr, parent_dir_name, "state.db")
        curr = os.path.dirname(curr)
    return os.path.join(os.getcwd(), parent_dir_name, "state.db")

def setup_worktree(branch_name):
    script_dir = os.path.dirname(os.path.abspath(__file__))
    parent_dir_name = os.path.basename(os.path.abspath(os.path.join(script_dir, "..")))
    if parent_dir_name.lower() in ("ngpowers", ".ngpowers"):
        parent_dir_name = ".ngpowers"
    elif parent_dir_name.lower() in ("agents", ".agents"):
        parent_dir_name = ".agents"
    
    project_root = os.path.abspath(os.path.join(script_dir, "..", ".."))
    workspace_dir = os.path.join(project_root, parent_dir_name, "workspaces", branch_name)

    if os.path.exists(workspace_dir):
        print(f"Workspace directory already exists: {workspace_dir}")
        return False

    # Check if branch exists
    _, stdout, _ = run_cmd("git branch --list " + branch_name, cwd=project_root)
    branch_exists = branch_name in stdout

    # Prepare git worktree command
    if branch_exists:
        cmd = f'git worktree add "{workspace_dir}" {branch_name}'
    else:
        cmd = f'git worktree add "{workspace_dir}" -b {branch_name}'

    success, _, _ = run_cmd(cmd, cwd=project_root)
    if not success:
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

            # Copy any .env files
            for file in files:
                if file.startswith(".env"):
                    src_env = os.path.join(root, file)
                    dest_env = os.path.join(workspace_dir, rel_path, file)
                    try:
                        shutil.copy2(src_env, dest_env)
                        print(f"Copied env file: {os.path.join(rel_path, file)}")
                    except Exception as e:
                        print(f"Failed to copy env file: {e}")

    print(f"\nWorkspace setup completed successfully!")
    print(f"To start working, change directory to: {workspace_dir}")
    return True

def remove_worktree(branch_name):
    script_dir = os.path.dirname(os.path.abspath(__file__))
    parent_dir_name = os.path.basename(os.path.abspath(os.path.join(script_dir, "..")))
    if parent_dir_name.lower() in ("ngpowers", ".ngpowers"):
        parent_dir_name = ".ngpowers"
    elif parent_dir_name.lower() in ("agents", ".agents"):
        parent_dir_name = ".agents"
    
    project_root = os.path.abspath(os.path.join(script_dir, "..", ".."))
    workspace_dir = os.path.join(project_root, parent_dir_name, "workspaces", branch_name)

    if not os.path.exists(workspace_dir):
        print(f"Workspace directory does not exist: {workspace_dir}")
        return False

    # Remove the worktree via git
    cmd = f'git worktree remove "{workspace_dir}" --force'
    success, _, _ = run_cmd(cmd, cwd=project_root)
    
    # In case any files or junctions remain, delete the folder
    if os.path.exists(workspace_dir):
        try:
            shutil.rmtree(workspace_dir)
            print(f"Cleaned up directory: {workspace_dir}")
        except Exception as e:
            print(f"Failed to delete directory {workspace_dir}: {e}")

    # Clean up SQLite task database records for this branch
    db_path = resolve_db_path()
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

    return success

def list_worktrees():
    project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    success, stdout, _ = run_cmd("git worktree list", cwd=project_root)
    if success:
        print(stdout)
    return success

def main():
    parser = argparse.ArgumentParser(description="Manage Git Worktrees for parallel development.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    add_parser = subparsers.add_parser("add", help="Add a new isolated worktree workspace.")
    add_parser.add_argument("branch", help="Name of the branch to create/checkout.")

    remove_parser = subparsers.add_parser("remove", help="Remove an existing worktree workspace.")
    remove_parser.add_argument("branch", help="Name of the branch workspace to remove.")

    list_parser = subparsers.add_parser("list", help="List all active git worktrees.")

    args = parser.parse_args()

    if args.command == "add":
        setup_worktree(args.branch)
    elif args.command == "remove":
        remove_worktree(args.branch)
    elif args.command == "list":
        list_worktrees()

if __name__ == "__main__":
    main()

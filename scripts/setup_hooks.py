#!/usr/bin/env python3
import os
import sys
import stat

def install_hook_in_dir(git_dir, folder_name):
    hooks_dir = os.path.join(git_dir, "hooks")
    os.makedirs(hooks_dir, exist_ok=True)
    hook_path = os.path.join(hooks_dir, "pre-commit")

    # Resolve absolute path of the global pre_commit_gate.py script
    script_dir = os.path.dirname(os.path.abspath(__file__))
    gate_script_path = os.path.abspath(os.path.join(script_dir, "pre_commit_gate.py")).replace("\\", "/")

    # Git hook executes the global validator with dynamic Python detection
    hook_content = f"""#!/bin/sh
# NGPowers Git Pre-Commit Hook Gate

# Detect Python executable dynamically (virtualenv, uv, poetry, or system fallback)
if [ -n "$VIRTUAL_ENV" ] && [ -f "$VIRTUAL_ENV/bin/python" ]; then
    PYTHON_EXEC="$VIRTUAL_ENV/bin/python"
elif [ -n "$VIRTUAL_ENV" ] && [ -f "$VIRTUAL_ENV/Scripts/python.exe" ]; then
    PYTHON_EXEC="$VIRTUAL_ENV/Scripts/python.exe"
elif command -v python3 >/dev/null 2>&1; then
    PYTHON_EXEC="python3"
elif command -v python >/dev/null 2>&1; then
    PYTHON_EXEC="python"
elif command -v py >/dev/null 2>&1; then
    PYTHON_EXEC="py"
else
    echo "[NGPowers Gate] ERROR: Python executable not found on PATH." >&2
    exit 1
fi

"$PYTHON_EXEC" "{gate_script_path}" "$@"
"""

    try:
        with open(hook_path, 'w', newline='\n', encoding='utf-8') as f:
            f.write(hook_content)
        
        # Make the hook file executable on Unix/macOS
        if os.name != 'nt':
            st = os.stat(hook_path)
            os.chmod(hook_path, st.st_mode | stat.S_IEXEC)
        
        print(f"Hook successfully installed in: {hook_path}")
        return True
    except Exception as e:
        print(f"Failed to install git hook in {hook_path}: {e}")
        return False

def main():
    # Setup runs from the scripts folder, project root is two levels up
    project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    
    # Detect folder name dynamically (either .ngpowers or .agents)
    parent_dir_name = os.path.basename(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
    print(f"Installing hooks for folder: {parent_dir_name} recursively under: {project_root}")

    installed_count = 0
    
    # Recursive search for all .git folders
    for root, dirs, files in os.walk(project_root):
        # Check if .git is present before we prune the directory list
        has_git = '.git' in dirs
        
        # Exclude directories we don't want to scan (performance & safety)
        dirs[:] = [d for d in dirs if d not in ('.worktrees', 'node_modules', 'vendor', '.git')]
        
        if has_git:
            git_dir = os.path.join(root, '.git')
            # Check if this is a real directory or a submodule link file
            if os.path.isdir(git_dir):
                if install_hook_in_dir(git_dir, parent_dir_name):
                    installed_count += 1

    print(f"\nFinished. Pre-commit hooks installed in {installed_count} repository/repositories.")

if __name__ == "__main__":
    main()

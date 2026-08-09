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
NGPowers Git Hooks Setup Utility
Installs pre-commit, post-checkout, and post-merge hooks into .git/hooks.
Enables automatic state hydration and SDLC quality gates across team workflow.
"""

import os
import sys
import stat

HOOK_TEMPLATE = """#!/bin/sh
# NGPowers Git Hook: {hook_name}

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

"$PYTHON_EXEC" "{target_script_path}" "$@"
"""

def install_hook_file(hooks_dir, hook_name, target_script_path):
    hook_path = os.path.join(hooks_dir, hook_name)
    content = HOOK_TEMPLATE.format(
        hook_name=hook_name,
        target_script_path=target_script_path.replace("\\", "/")
    )
    
    try:
        with open(hook_path, 'w', newline='\n', encoding='utf-8') as f:
            f.write(content)
        
        # Make executable on Unix/macOS
        if os.name != 'nt':
            st = os.stat(hook_path)
            os.chmod(hook_path, st.st_mode | stat.S_IEXEC)
        return True
    except Exception as e:
        print(f"Failed to write hook {hook_name} in {hook_path}: {e}")
        return False

def install_hooks_in_dir(git_dir):
    hooks_dir = os.path.join(git_dir, "hooks")
    os.makedirs(hooks_dir, exist_ok=True)
    
    script_dir = os.path.dirname(os.path.abspath(__file__))
    gate_script = os.path.abspath(os.path.join(script_dir, "pre_commit_gate.py"))
    hydrate_script = os.path.abspath(os.path.join(script_dir, "hydrate_state.py"))
    
    success_count = 0
    if install_hook_file(hooks_dir, "pre-commit", gate_script):
        success_count += 1
    if install_hook_file(hooks_dir, "post-checkout", hydrate_script):
        success_count += 1
    if install_hook_file(hooks_dir, "post-merge", hydrate_script):
        success_count += 1

    if success_count == 3:
        print(f"Successfully installed NGPowers hooks (pre-commit, post-checkout, post-merge) in: {hooks_dir}")
        return True
    return False

def install_git_hook(git_dir):
    return install_hooks_in_dir(git_dir)

def main():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    project_root = os.path.abspath(os.path.join(script_dir, "..", ".."))
    
    print(f"Installing NGPowers Git hooks recursively under: {project_root}")
    installed_count = 0
    
    for root, dirs, files in os.walk(project_root):
        has_git = '.git' in dirs
        dirs[:] = [d for d in dirs if d not in ('.worktrees', 'node_modules', 'vendor', '.git')]
        
        if has_git:
            git_dir = os.path.join(root, '.git')
            if os.path.isdir(git_dir):
                if install_hooks_in_dir(git_dir):
                    installed_count += 1

    print(f"\nFinished. Git hooks installed in {installed_count} repository/repositories.")

if __name__ == "__main__":
    main()

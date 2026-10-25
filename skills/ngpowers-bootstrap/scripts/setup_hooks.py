#!/usr/bin/env python3
"""
NGPowers Git Hooks Setup Utility
Installs pre-commit, post-checkout, and post-merge hooks into .git/hooks.
Enables automatic state hydration and SDLC quality gates across team workflow.
"""

import os
import sys
import stat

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
from load_config import get_project_root, get_framework_root

HOOK_TEMPLATE = """#!/bin/sh
# NGPowers Git Hook: {hook_name}

if command -v ngpowers >/dev/null 2>&1; then
    ngpowers {cli_cmd} "$@"
    exit $?
fi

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

def install_hook_file(hooks_dir, hook_name, target_script_path, cli_cmd):
    hook_path = os.path.join(hooks_dir, hook_name)
    content = HOOK_TEMPLATE.format(
        hook_name=hook_name,
        cli_cmd=cli_cmd,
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
    git_dir = os.path.abspath(git_dir)
    if os.path.basename(os.path.normpath(git_dir)) != ".git":
        candidate_git = os.path.join(git_dir, ".git")
        if os.path.isdir(candidate_git):
            git_dir = candidate_git
        else:
            return False

    hooks_dir = os.path.join(git_dir, "hooks")
    os.makedirs(hooks_dir, exist_ok=True)
    
    fw_root = get_framework_root()
    gate_script = os.path.abspath(os.path.join(fw_root, "scripts", "pre_commit_gate.py"))
    hydrate_script = os.path.abspath(os.path.join(fw_root, "skills", "ngpowers-bootstrap", "scripts", "hydrate_state.py"))
    
    success_count = 0
    if install_hook_file(hooks_dir, "pre-commit", gate_script, "pre-commit-gate"):
        success_count += 1
    if install_hook_file(hooks_dir, "post-checkout", hydrate_script, "hydrate-state"):
        success_count += 1
    if install_hook_file(hooks_dir, "post-merge", hydrate_script, "hydrate-state"):
        success_count += 1

    if success_count == 3:
        print(f"Successfully installed NGPowers hooks (pre-commit, post-checkout, post-merge) in: {hooks_dir}")
        return True
    return False

def install_git_hook(git_dir):
    return install_hooks_in_dir(git_dir)

def main():
    project_root = get_project_root()
    
    print(f"Installing NGPowers Git hooks recursively under: {project_root}")
    installed_count = 0
    
    for root, dirs, files in os.walk(project_root):
        has_git = '.git' in dirs
        dirs[:] = [d for d in dirs if d not in ('.worktrees', '.ngpowers', '.agents', 'node_modules', 'vendor', '.git')]
        
        if has_git:
            git_dir = os.path.join(root, '.git')
            if os.path.isdir(git_dir):
                if install_hooks_in_dir(git_dir):
                    installed_count += 1

    print(f"\nFinished. Git hooks installed in {installed_count} repository/repositories.")

if __name__ == "__main__":
    main()

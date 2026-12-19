#!/usr/bin/env python3
"""
NGPowers Git Hooks Setup Utility
Installs pre-commit, post-checkout, and post-merge hooks into .git/hooks.
Enables automatic state hydration and SDLC quality gates across team workflow.
"""

import os
import shlex
import sys
import stat

from ngpowers.core.config import AGENT_ENV_DIRS, get_project_root, get_framework_root, is_ephemeral_uvx_runtime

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
elif [ -x {installer_python} ]; then
    PYTHON_EXEC={installer_python}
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

PYTHONPATH="{framework_root}${{PYTHONPATH:+:$PYTHONPATH}}" "$PYTHON_EXEC" -m {target_module} "$@"
"""

EPHEMERAL_HOOK_TEMPLATE = """#!/bin/sh
# NGPowers Git Hook: {hook_name} (ephemeral uvx fallback-safe mode)

if command -v ngpowers >/dev/null 2>&1; then
    ngpowers {cli_cmd} "$@"
    exit $?
fi

echo "[NGPowers Hook] 'ngpowers' CLI not found on PATH (project was initialized via ephemeral uvx)." >&2
echo "[NGPowers Hook] Run 'uv tool install ngpowers && ngpowers update' for persistent Git hooks." >&2
exit 0
"""


def install_hook_file(hooks_dir, hook_name, target_module, cli_cmd, framework_root=""):
    hook_path = os.path.join(hooks_dir, hook_name)
    fw_root = (framework_root or get_framework_root()).replace("\\", "/")
    if is_ephemeral_uvx_runtime(fw_root):
        content = EPHEMERAL_HOOK_TEMPLATE.format(
            hook_name=hook_name,
            cli_cmd=cli_cmd,
        )
    else:
        content = HOOK_TEMPLATE.format(
            # Windows may expose a nonfunctional python3 app alias on PATH.
            installer_python=shlex.quote(sys.executable.replace("\\", "/")),
            hook_name=hook_name,
            cli_cmd=cli_cmd,
            target_module=target_module,
            framework_root=fw_root,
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


def install_hooks_in_dir(git_dir, include_pre_push=False):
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
    installed_names = []
    if install_hook_file(hooks_dir, "pre-commit", "ngpowers.quality.pre_commit_gate", "pre-commit-gate", fw_root):
        installed_names.append("pre-commit")
    if install_hook_file(hooks_dir, "post-checkout", "ngpowers.sdlc.hydrate_state", "hydrate-state", fw_root):
        installed_names.append("post-checkout")
    if install_hook_file(hooks_dir, "post-merge", "ngpowers.sdlc.hydrate_state", "hydrate-state", fw_root):
        installed_names.append("post-merge")

    if include_pre_push:
        src_pre_push = os.path.join(fw_root, ".githooks", "pre-push")
        if os.path.isfile(src_pre_push):
            dst_pre_push = os.path.join(hooks_dir, "pre-push")
            try:
                with open(src_pre_push, "r", encoding="utf-8") as sf:
                    pp_content = sf.read()
                with open(dst_pre_push, "w", newline="\n", encoding="utf-8") as df:
                    df.write(pp_content)
                if os.name != "nt":
                    st = os.stat(dst_pre_push)
                    os.chmod(dst_pre_push, st.st_mode | stat.S_IEXEC)
                installed_names.append("pre-push")
            except Exception as e:
                print(f"Failed to write hook pre-push in {dst_pre_push}: {e}")

    if len(installed_names) >= 3:
        print(f"Successfully installed NGPowers hooks ({', '.join(installed_names)}) in: {hooks_dir}")
        return True
    return False

def _collect_configured_git_repos(root_dir):
    """Collect deduplicated .git repository roots from config components, .code-workspace, and split siblings."""
    repos = []
    try:
        from ngpowers.core.config import (
            discover_code_workspace_folders,
            discover_split_workspace_roots,
            find_git_root,
            resolve_component_paths,
        )
        candidates = (
            [sib["root"] for sib in discover_split_workspace_roots(root_dir) if sib.get("root")]
            + [comp["abs_path"] for comp in resolve_component_paths(root_dir)]
            + [wf["abs_path"] for wf in discover_code_workspace_folders(root_dir)]
        )
        for repo_path in candidates:
            target_repo = repo_path
            if not os.path.exists(os.path.join(target_repo, ".git")):
                target_repo = find_git_root(target_repo, boundary_root=None) or ""
            if target_repo and os.path.exists(os.path.join(target_repo, ".git")):
                repos.append(os.path.abspath(target_repo))
    except Exception:
        pass
    return repos


def install_git_hook(git_dir):
    git_dir = os.path.abspath(git_dir)
    installed_any = install_hooks_in_dir(git_dir)

    seen = {os.path.normcase(git_dir)}
    for target_repo in _collect_configured_git_repos(git_dir):
        norm = os.path.normcase(target_repo)
        if norm not in seen:
            seen.add(norm)
            if install_hooks_in_dir(target_repo):
                installed_any = True

    return installed_any


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Install NGPowers Git hooks across project repositories.")
    parser.add_argument("--with-pre-push", action="store_true", help="Also install skill security audit & diff-mutation pre-push hook.")
    args, _ = parser.parse_known_args()

    project_root = get_project_root()

    print(f"Installing NGPowers Git hooks recursively under: {project_root}")
    installed_count = 0
    seen_repos = set()

    ignored_hook_dirs = {"node_modules", "vendor", ".git"} | set(AGENT_ENV_DIRS)
    for root, dirs, files in os.walk(project_root):
        has_git = '.git' in dirs
        dirs[:] = [d for d in dirs if d not in ignored_hook_dirs]

        if has_git:
            git_dir = os.path.join(root, '.git')
            if os.path.isdir(git_dir):
                seen_repos.add(os.path.normcase(os.path.abspath(root)))
                if install_hooks_in_dir(git_dir, include_pre_push=args.with_pre_push):
                    installed_count += 1

    for target_repo in _collect_configured_git_repos(project_root):
        norm = os.path.normcase(target_repo)
        if norm not in seen_repos:
            seen_repos.add(norm)
            if install_hooks_in_dir(os.path.join(target_repo, ".git"), include_pre_push=args.with_pre_push):
                installed_count += 1

    print(f"\nFinished. Git hooks installed in {installed_count} repository/repositories.")

if __name__ == "__main__":
    main()

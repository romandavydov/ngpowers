#!/usr/bin/env python3
"""
NGPowers Git Hooks Setup Utility
Installs pre-commit, post-checkout, and post-merge hooks into .git/hooks.
Enables automatic state hydration and SDLC quality gates across team workflow.
"""

import os
import shlex
import shutil
import sys
import stat

from ngpowers.core.config import AGENT_ENV_DIRS, get_project_root, get_framework_root, is_ephemeral_uvx_runtime, load_config

NGPOWERS_HOOK_MARKERS = ("# NGPowers Git Hook:", "# NGPowers Pre-Push Gate:")
USER_HOOK_BACKUP_SUFFIX = ".ngpowers-user-backup"

USER_HOOK_CHAIN_BLOCK = """USER_HOOK="$(dirname "$0")/{hook_name}.ngpowers-user-backup"
if [ -f "$USER_HOOK" ]; then
    if [ -x "$USER_HOOK" ]; then
        "$USER_HOOK" "$@" || exit $?
    else
        sh "$USER_HOOK" "$@" || exit $?
    fi
fi
"""

HOOK_TEMPLATE = """#!/bin/sh
# NGPowers Git Hook: {hook_name}

USER_HOOK="$(dirname "$0")/{hook_name}.ngpowers-user-backup"
if [ -f "$USER_HOOK" ]; then
    if [ -x "$USER_HOOK" ]; then
        "$USER_HOOK" "$@" || exit $?
    else
        sh "$USER_HOOK" "$@" || exit $?
    fi
fi
{project_root_export}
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

USER_HOOK="$(dirname "$0")/{hook_name}.ngpowers-user-backup"
if [ -f "$USER_HOOK" ]; then
    if [ -x "$USER_HOOK" ]; then
        "$USER_HOOK" "$@" || exit $?
    else
        sh "$USER_HOOK" "$@" || exit $?
    fi
fi
{project_root_export}
if command -v ngpowers >/dev/null 2>&1; then
    ngpowers {cli_cmd} "$@"
    exit $?
fi

echo "[NGPowers Hook] 'ngpowers' CLI not found on PATH (project was initialized via ephemeral uvx)." >&2
echo "[NGPowers Hook] Run 'uv tool install ngpowers && ngpowers update' for persistent Git hooks." >&2
exit 0
"""


def is_ngpowers_git_hook(hook_path: str) -> bool:
    """Return True if hook_path is a regular file containing an NGPowers hook header marker."""
    if not os.path.isfile(hook_path):
        return False
    try:
        with open(hook_path, "r", encoding="utf-8", errors="replace") as f:
            head = f.read(4096)
    except OSError:
        return False
    return any(marker in head for marker in NGPOWERS_HOOK_MARKERS)


def _backup_user_hook_if_needed(hook_path: str) -> bool:
    """Back up a non-NGPowers user hook once before installing the NGPowers wrapper."""
    if not os.path.isfile(hook_path) or is_ngpowers_git_hook(hook_path):
        return False
    backup_path = hook_path + USER_HOOK_BACKUP_SUFFIX
    if not os.path.exists(backup_path):
        shutil.copy2(hook_path, backup_path)
    return True


def _inject_user_hook_chain(content: str, hook_name: str) -> str:
    """Insert portable user-hook chaining block after the shebang line when absent."""
    if USER_HOOK_BACKUP_SUFFIX in content:
        return content
    chain_block = USER_HOOK_CHAIN_BLOCK.format(hook_name=hook_name)
    lines = content.splitlines(keepends=True)
    if lines and lines[0].startswith("#!"):
        return lines[0] + chain_block + "\n" + "".join(lines[1:])
    return chain_block + "\n" + content


def install_hook_file(hooks_dir, hook_name, target_module, cli_cmd, framework_root="", project_root=""):
    hook_path = os.path.join(hooks_dir, hook_name)
    fw_root = (framework_root or get_framework_root()).replace("\\", "/")
    proj_export = ""
    if project_root:
        proj_posix = os.path.abspath(project_root).replace("\\", "/")
        proj_export = f'\nexport PROJECT_ROOT="${{PROJECT_ROOT:-{proj_posix}}}"\n'
    if is_ephemeral_uvx_runtime(fw_root):
        content = EPHEMERAL_HOOK_TEMPLATE.format(
            hook_name=hook_name,
            cli_cmd=cli_cmd,
            project_root_export=proj_export,
        )
    else:
        content = HOOK_TEMPLATE.format(
            # Windows may expose a nonfunctional python3 app alias on PATH.
            installer_python=shlex.quote(sys.executable.replace("\\", "/")),
            hook_name=hook_name,
            cli_cmd=cli_cmd,
            target_module=target_module,
            framework_root=fw_root,
            project_root_export=proj_export,
        )

    try:
        _backup_user_hook_if_needed(hook_path)
        with open(hook_path, 'w', newline='\n', encoding='utf-8') as f:
            f.write(content)

        # Make executable on Unix/macOS
        if os.name != 'nt':
            st = os.stat(hook_path)
            os.chmod(hook_path, st.st_mode | stat.S_IEXEC)
        return True
    except Exception as e:
        print(f"Failed to write hook {hook_name} in {hook_path}: {e}", file=sys.stderr)
        return False


def install_hooks_in_dir(git_dir, include_pre_push=False, quiet=False, project_root=None):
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
    if install_hook_file(hooks_dir, "pre-commit", "ngpowers.quality.pre_commit_gate", "pre-commit-gate", fw_root, project_root=project_root or ""):
        installed_names.append("pre-commit")
    if install_hook_file(hooks_dir, "post-checkout", "ngpowers.sdlc.hydrate_state", "hydrate-state", fw_root, project_root=project_root or ""):
        installed_names.append("post-checkout")
    if install_hook_file(hooks_dir, "post-merge", "ngpowers.sdlc.hydrate_state", "hydrate-state", fw_root, project_root=project_root or ""):
        installed_names.append("post-merge")

    if include_pre_push:
        if install_hook_file(hooks_dir, "pre-push", "ngpowers.quality.pre_push_gate", "pre-push-gate", fw_root, project_root=project_root or ""):
            installed_names.append("pre-push")

    if len(installed_names) >= 3:
        if not quiet:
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


def _should_install_pre_push(project_root, explicit_flag=False):
    if explicit_flag:
        return True
    try:
        cfg = load_config(project_root) or {}
        hooks_cfg = cfg.get("hooks") if isinstance(cfg.get("hooks"), dict) else {}
        return bool(hooks_cfg.get("install_pre_push", False))
    except Exception:
        return False


def install_git_hook(git_dir, quiet=False, include_pre_push=False):
    git_dir = os.path.abspath(git_dir)
    want_pre_push = _should_install_pre_push(git_dir, explicit_flag=include_pre_push)
    installed_any = install_hooks_in_dir(
        git_dir,
        include_pre_push=want_pre_push,
        quiet=quiet,
        project_root=git_dir,
    )

    seen = {os.path.normcase(git_dir)}
    for target_repo in _collect_configured_git_repos(git_dir):
        norm = os.path.normcase(target_repo)
        if norm not in seen:
            seen.add(norm)
            if install_hooks_in_dir(
                target_repo,
                include_pre_push=want_pre_push,
                quiet=quiet,
                project_root=git_dir,
            ):
                installed_any = True

    return installed_any


def uninstall_hooks_in_dir(git_dir, quiet=False):
    """Remove NGPowers-managed Git hooks in git_dir and restore backed-up user hooks."""
    result = {"removed": [], "restored": [], "preserved": []}
    git_dir = os.path.abspath(git_dir)
    if os.path.basename(os.path.normpath(git_dir)) != ".git":
        candidate_git = os.path.join(git_dir, ".git")
        if os.path.isdir(candidate_git):
            git_dir = candidate_git
        else:
            return result

    hooks_dir = os.path.join(git_dir, "hooks")
    if not os.path.isdir(hooks_dir):
        return result

    for hook_name in ("pre-commit", "post-merge", "post-checkout", "pre-push"):
        hook_path = os.path.join(hooks_dir, hook_name)
        if not os.path.lexists(hook_path):
            continue
        if is_ngpowers_git_hook(hook_path):
            try:
                os.unlink(hook_path)
            except OSError:
                continue
            backup_path = hook_path + USER_HOOK_BACKUP_SUFFIX
            if os.path.isfile(backup_path):
                try:
                    os.replace(backup_path, hook_path)
                    result["restored"].append(hook_name)
                    if not quiet:
                        print(f"[OK] Restored custom Git {hook_name} hook from backup.")
                except OSError:
                    result["removed"].append(hook_name)
                    if not quiet:
                        print(f"[OK] Removed NGPowers Git {hook_name} hook.")
            else:
                result["removed"].append(hook_name)
                if not quiet:
                    print(f"[OK] Removed NGPowers Git {hook_name} hook.")
        else:
            result["preserved"].append(hook_name)
            if not quiet:
                print(f"[SKIP] Preserved custom Git {hook_name} hook (not NGPowers-managed).")
    return result


def uninstall_git_hook(target_dir, quiet=False):
    """Remove NGPowers-managed Git hooks across target_dir and configured split/child repos."""
    target_dir = os.path.abspath(target_dir)
    summary = {"repos": [], "removed": 0, "restored": 0, "preserved": 0}
    seen = set()
    for repo_dir in [target_dir] + _collect_configured_git_repos(target_dir):
        norm = os.path.normcase(os.path.abspath(repo_dir))
        if norm in seen:
            continue
        seen.add(norm)
        res = uninstall_hooks_in_dir(repo_dir, quiet=quiet)
        if res["removed"] or res["restored"] or res["preserved"]:
            summary["repos"].append({"root": repo_dir, **res})
            summary["removed"] += len(res["removed"])
            summary["restored"] += len(res["restored"])
            summary["preserved"] += len(res["preserved"])
    return summary


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Install NGPowers Git hooks across project repositories.")
    parser.add_argument("--with-pre-push", action="store_true", help="Also install deterministic component DoD pre-push hook.")
    args, _ = parser.parse_known_args()

    project_root = get_project_root()
    want_pre_push = _should_install_pre_push(project_root, explicit_flag=args.with_pre_push)

    print(f"Installing NGPowers Git hooks recursively under: {project_root} (pre-push={'on' if want_pre_push else 'off'})")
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
                if install_hooks_in_dir(git_dir, include_pre_push=want_pre_push, project_root=project_root):
                    installed_count += 1

    for target_repo in _collect_configured_git_repos(project_root):
        norm = os.path.normcase(target_repo)
        if norm not in seen_repos:
            seen_repos.add(norm)
            if install_hooks_in_dir(os.path.join(target_repo, ".git"), include_pre_push=want_pre_push, project_root=project_root):
                installed_count += 1

    print(f"\nFinished. Git hooks installed in {installed_count} repository/repositories.")

if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
install_agent_env.py - NGPowers Universal Multi-IDE Lifecycle Manager (Variant A: Editable CLI + Directory Junctions).
Supports automatic discovery, 1-click installation, seamless live Git updates via Directory Junctions,
and clean uninstallation across all AI IDEs:
- GigaCode (.gigacode / GIGACODE.md)
- Cursor (.cursor / .cursor/rules/ngpowers.mdc)
- Windsurf (.windsurf / .windsurfrules)
- Google Antigravity / Gemini (.agents / GEMINI.md)
- Claude Code (.claude / CLAUDE.md)
- Qwen (.qwen / QWEN.md)
- VS Code / Continue / Roo Code (.vscode / .vscode/mcp.json)
"""

import os
import sys
import json
import argparse
import subprocess
import shutil

# Always resolve FRAMEWORK_ROOT from realpath(__file__)
_script_dir = os.path.dirname(os.path.realpath(__file__))
if _script_dir not in sys.path:
    sys.path.insert(0, _script_dir)

from load_config import (
    get_framework_root,
    get_project_root,
    bootstrap_framework_paths,
    load_config,
)

bootstrap_framework_paths()
_framework_root = get_framework_root()

SUPPORTED_ENVS = {
    "cursor": {
        "dir": ".cursor",
        "doc": ".cursor/rules/ngpowers.mdc",
        "label": "Cursor IDE",
    },
    "gigacode": {
        "dir": ".gigacode",
        "doc": "GIGACODE.md",
        "label": "GigaCode IDE",
    },
    "windsurf": {
        "dir": ".windsurf",
        "doc": ".windsurfrules",
        "label": "Windsurf (Cascade)",
    },
    "antigravity": {
        "dir": ".agents",
        "doc": "GEMINI.md",
        "label": "Google Antigravity / Gemini 2.0",
    },
    "claude": {
        "dir": ".claude",
        "doc": "CLAUDE.md",
        "label": "Claude Code",
    },
    "qwen": {
        "dir": ".qwen",
        "doc": "QWEN.md",
        "label": "Qwen Code",
    },
    "vscode": {
        "dir": ".vscode",
        "doc": ".vscode/mcp.json",
        "label": "VS Code / Continue / Roo Code",
    },
}

SUBDIRS_TO_LINK = ["skills", "workflows", "templates", "rules", "scripts"]
MARKER_START = "<!-- NGPowers Rules Start -->"
MARKER_END = "<!-- NGPowers Rules End -->"


def is_junction_or_symlink(path: str) -> bool:
    """Returns True if path is a Windows Directory Junction or POSIX/Windows symbolic link."""
    if os.path.islink(path):
        return True
    if hasattr(os.path, "isjunction") and os.path.isjunction(path):
        return True
    if sys.platform == "win32":
        try:
            st = os.lstat(path)
            if hasattr(st, "st_file_attributes") and (st.st_file_attributes & 0x400):
                return True
        except OSError:
            pass
    return False


def create_symlink(target_path: str, link_path: str, is_dir: bool = False) -> None:
    """
    Creates a live Directory Junction (mklink /J on Windows, os.symlink on Unix) for directories.
    Never creates file hardlinks (mklink /H) because git pull/checkout breaks hardlink inodes.
    """
    target_path = os.path.normpath(os.path.abspath(target_path))
    link_path = os.path.normpath(os.path.abspath(link_path))

    # Guard against self-linking when installing inside the NGPowers repository itself
    if os.path.normcase(target_path) == os.path.normcase(link_path):
        return

    if os.path.lexists(link_path) or is_junction_or_symlink(link_path):
        if is_junction_or_symlink(link_path):
            # Already a junction or symlink; recreate it to ensure target is up to date
            remove_single_link(link_path)
        elif is_dir and os.path.isdir(link_path):
            # Destination is a real directory (e.g. user has custom skills in .agents/skills).
            # Link subdirectories as Directory Junctions!
            for item in os.listdir(target_path):
                s_item = os.path.join(target_path, item)
                d_item = os.path.join(link_path, item)
                create_symlink(s_item, d_item, is_dir=os.path.isdir(s_item))
            return
        else:
            # Destination is a regular file; replace with fresh copy/symlink on update
            try:
                os.unlink(link_path)
            except OSError:
                return

    os.makedirs(os.path.dirname(link_path), exist_ok=True)
    if sys.platform == "win32":
        if is_dir:
            cmd = f'mklink /J "{link_path}" "{target_path}"'
            res = subprocess.run(cmd, shell=True, capture_output=True, text=True)
            if res.returncode != 0:
                shutil.copytree(target_path, link_path, dirs_exist_ok=True)
        else:
            # Never use mklink /H (hardlink) for files as Git checkout/pull breaks hardlinks.
            # Try true symlink first (works with Developer Mode), fallback to clean file copy.
            try:
                os.symlink(target_path, link_path, target_is_directory=False)
            except OSError:
                shutil.copy2(target_path, link_path)
    else:
        os.symlink(target_path, link_path, target_is_directory=is_dir)


def remove_single_link(link_path: str) -> None:
    """Safely removes a single Directory Junction or symlink without deleting target contents."""
    try:
        os.unlink(link_path)
    except OSError:
        try:
            os.rmdir(link_path)
        except OSError:
            pass


def ensure_editable_cli(framework_root: str) -> bool:
    """Installs or updates the NGPowers CLI ('ngpowers' / 'ngp') in editable mode."""
    pyproject_path = os.path.join(framework_root, "pyproject.toml")
    if not os.path.exists(pyproject_path):
        return False

    # Fast check if ngpowers_cli is already importable from framework_root
    cmd = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--no-build-isolation",
        "--no-deps",
        "--quiet",
        "-e",
        framework_root,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    return res.returncode == 0


def auto_discover_envs(target_dir: str) -> list:
    detected = []
    for env_key, info in SUPPORTED_ENVS.items():
        env_path = os.path.join(target_dir, info["dir"])
        if os.path.exists(env_path):
            detected.append(env_key)

    if not detected:
        detected = ["cursor", "gigacode", "antigravity", "vscode"]
    return detected


def install_ngpowers(target_dir: str, selected_envs=None, install_cli: bool = False) -> dict:
    ngpowers_root = get_framework_root()
    target_dir = os.path.abspath(target_dir)

    if not selected_envs or "all" in selected_envs:
        selected_envs = auto_discover_envs(target_dir)

    print(f"[NGPowers Installer] Framework Root : {ngpowers_root}")
    print(f"[NGPowers Installer] Target Project : {target_dir}")
    print(f"[NGPowers Installer] Target IDEs    : {', '.join(selected_envs)}")

    # 0. Optionally ensure editable CLI package is registered in Python environment
    if install_cli:
        if ensure_editable_cli(ngpowers_root):
            print("[OK] Editable CLI ('ngpowers' / 'ngp') registered in Python environment.")

    # 1. Initialize .ngpowers config, state directory, and .ngpowers/scripts junction
    ngpowers_dir = os.path.join(target_dir, ".ngpowers")
    os.makedirs(ngpowers_dir, exist_ok=True)
    os.makedirs(os.path.join(ngpowers_dir, "workspaces"), exist_ok=True)

    # Link core scripts into .ngpowers/scripts via Directory Junction for legacy compatibility
    for sdir in SUBDIRS_TO_LINK:
        src_path = os.path.join(ngpowers_root, sdir)
        dst_path = os.path.join(ngpowers_dir, sdir)
        if os.path.exists(src_path):
            create_symlink(src_path, dst_path, is_dir=True)

    config_yml = os.path.join(ngpowers_dir, "config.yml")
    import yaml

    cfg_data = load_config(target_dir)
    cfg_data["paths"] = {
        "framework_root": ngpowers_root.replace("\\", "/"),
        "project_root": target_dir.replace("\\", "/"),
    }
    existed_cfg = os.path.exists(config_yml)
    with open(config_yml, "w", encoding="utf-8") as f:
        yaml.dump(cfg_data, f, default_flow_style=False, allow_unicode=True)
    if not existed_cfg:
        print("[OK] Created default config at .ngpowers/config.yml")
    else:
        print("[OK] Updated paths in .ngpowers/config.yml (User settings preserved)")

    # 2. Link subdirectories (skills, workflows, templates, rules, scripts) via Directory Junctions
    for env_key in selected_envs:
        if env_key not in SUPPORTED_ENVS:
            continue

        info = SUPPORTED_ENVS[env_key]
        env_dir = os.path.join(target_dir, info["dir"])
        os.makedirs(env_dir, exist_ok=True)

        for sdir in SUBDIRS_TO_LINK:
            src_path = os.path.join(ngpowers_root, sdir)
            dst_path = os.path.join(env_dir, sdir)
            if os.path.exists(src_path):
                create_symlink(src_path, dst_path, is_dir=True)

        print(f"[OK] Environment '{info['label']}' configured at {info['dir']} (Directory Junctions)")

    # 3. Setup Git pre-commit hooks in target_dir
    try:
        from setup_hooks import install_git_hook

        install_git_hook(target_dir)
        print("[OK] Git pre-commit quality gate hook installed.")
    except Exception as e:
        print(f"Warning setting up git hooks: {e}")

    # 4. Generate VS Code / Generic MCP config (mcp.json)
    mcp_json_path = os.path.join(target_dir, ".vscode", "mcp.json")
    os.makedirs(os.path.dirname(mcp_json_path), exist_ok=True)
    mcp_config = {
        "mcpServers": {
            "ngpowers-triage": {
                "command": sys.executable,
                "args": [os.path.join(ngpowers_root, "scripts", "mcp_server.py")],
                "env": {
                    "FRAMEWORK_ROOT": ngpowers_root,
                    "PROJECT_ROOT": target_dir,
                },
            }
        }
    }
    with open(mcp_json_path, "w", encoding="utf-8") as f:
        json.dump(mcp_config, f, indent=2)
    print("[OK] Universal MCP config generated at .vscode/mcp.json")

    return {
        "status": "success",
        "framework_root": ngpowers_root,
        "target_dir": target_dir,
        "installed_envs": selected_envs,
    }


def update_ngpowers(target_dir: str, selected_envs=None, install_cli: bool = False) -> dict:
    print(f"[NGPowers Installer] Updating NGPowers framework at: {target_dir}")
    res = install_ngpowers(target_dir, selected_envs=selected_envs, install_cli=install_cli)
    print("[OK] NGPowers framework updated successfully (User config preserved).")
    return res


def remove_ngpowers_links(link_path: str, src_path: str) -> None:
    link_path = os.path.normpath(os.path.abspath(link_path))
    src_path = os.path.normpath(os.path.abspath(src_path))
    if not os.path.lexists(link_path) and not is_junction_or_symlink(link_path):
        return

    if is_junction_or_symlink(link_path):
        remove_single_link(link_path)
        return

    if os.path.isdir(link_path):
        if os.path.exists(src_path) and os.path.isdir(src_path):
            ng_items = set(os.listdir(src_path))
            for item in os.listdir(link_path):
                if item.startswith("ngpowers-") or item in ng_items:
                    item_path = os.path.join(link_path, item)
                    item_src = os.path.join(src_path, item)
                    remove_ngpowers_links(item_path, item_src)


def uninstall_ngpowers(target_dir: str) -> dict:
    ngpowers_root = get_framework_root()
    target_dir = os.path.abspath(target_dir)
    print(f"[NGPowers Installer] Uninstalling NGPowers from: {target_dir}")

    # 1. Clean .ngpowers linked directories (preserving config.yml and state.db)
    ngpowers_dir = os.path.join(target_dir, ".ngpowers")
    if os.path.exists(ngpowers_dir):
        for sdir in SUBDIRS_TO_LINK:
            remove_ngpowers_links(os.path.join(ngpowers_dir, sdir), os.path.join(ngpowers_root, sdir))

    # 2. Clean environment junctions safely without deleting user directories
    for env_key, info in SUPPORTED_ENVS.items():
        env_dir = os.path.join(target_dir, info["dir"])
        if os.path.exists(env_dir):
            for sdir in SUBDIRS_TO_LINK:
                link_path = os.path.join(env_dir, sdir)
                src_path = os.path.join(ngpowers_root, sdir)
                remove_ngpowers_links(link_path, src_path)
            print(f"[OK] Cleaned NGPowers links from {info['dir']}")

    # 3. Remove git hooks if present
    for hook_name in ("pre-commit", "post-merge", "post-checkout"):
        hook_path = os.path.join(target_dir, ".git", "hooks", hook_name)
        if os.path.exists(hook_path):
            try:
                os.unlink(hook_path)
                print(f"[OK] Removed NGPowers Git {hook_name} hook.")
            except OSError:
                pass

    print("[OK] NGPowers completely uninstalled (Source code, state.db & user skills untouched).")
    return {"status": "success"}


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Universal Multi-IDE Lifecycle Manager.")
    parser.add_argument("action", choices=["install", "update", "uninstall"], default="install", nargs="?")
    parser.add_argument("--dir", "--target", dest="dir", default=".", help="Target project directory")
    parser.add_argument(
        "--env",
        "--agent",
        dest="env",
        nargs="*",
        choices=list(SUPPORTED_ENVS.keys()) + ["all"],
        help="Target IDE environments",
    )
    parser.add_argument("--update", action="store_true", help="Alias for action=update")
    parser.add_argument("--uninstall", action="store_true", help="Alias for action=uninstall")
    parser.add_argument("--cli", action="store_true", default=True, help="Register editable CLI (default: True)")
    parser.add_argument("--no-cli", dest="cli", action="store_false", help="Skip pip editable CLI registration")
    parser.add_argument("--json", action="store_true", help="Output as JSON.")
    args = parser.parse_args()

    target_dir = os.path.abspath(args.dir)
    action = "uninstall" if args.uninstall else ("update" if args.update else args.action)

    if action == "install":
        res = install_ngpowers(target_dir, args.env, install_cli=args.cli)
    elif action == "update":
        res = update_ngpowers(target_dir, args.env, install_cli=args.cli)
    else:
        res = uninstall_ngpowers(target_dir)

    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
NGPowers Agent Installer Script
Installs NGPowers configuration into target directory for specific AI Environments:
- Antigravity / Gemini 2.0 (.agents/ + GEMINI.md)
- Claude Code (.claude/ + CLAUDE.md)
- Windsurf (.windsurf/ + cascade.md)
- Cursor (.cursor/ + .cursorrules)
- Codex / OpenCode (.agents/ or .opencode/ + AGENTS.md)
"""

import os
import sys
import argparse
import subprocess
import shutil

SUPPORTED_ENVS = {
    "antigravity": {
        "dir": ".agents",
        "doc": "GEMINI.md",
        "label": "Google Antigravity / Gemini 2.0"
    },
    "claude": {
        "dir": ".claude",
        "doc": "CLAUDE.md",
        "label": "Claude Code"
    },
    "windsurf": {
        "dir": ".windsurf",
        "doc": "cascade.md",
        "label": "Windsurf (Cascade)"
    },
    "cursor": {
        "dir": ".cursor",
        "doc": ".cursorrules",
        "label": "Cursor"
    },
    "opencode": {
        "dir": ".opencode",
        "doc": "AGENTS.md",
        "label": "OpenCode / Codex"
    }
}

SUBDIRS_TO_LINK = ["skills", "workflows", "templates", "scripts"]
FILES_TO_LINK = ["plugin.json"]

def get_ngpowers_root():
    # Root of NGPowers repository (parent of scripts/)
    script_dir = os.path.dirname(os.path.abspath(__file__))
    ngpowers_root = os.path.abspath(os.path.join(script_dir, ".."))
    return ngpowers_root

def create_symlink(target_path, link_path, is_dir=False):
    if os.path.lexists(link_path):
        if os.path.isdir(link_path) and not os.path.islink(link_path):
            # Check if junction under Windows
            try:
                os.rmdir(link_path)
            except Exception:
                shutil.rmtree(link_path)
        else:
            try:
                os.unlink(link_path)
            except Exception:
                pass

    if sys.platform == "win32":
        if is_dir:
            # Use directory junction on Windows
            cmd = ["cmd", "/c", "mklink", "/J", link_path, target_path]
            res = subprocess.run(cmd, capture_output=True, text=True)
            if res.returncode != 0:
                raise RuntimeError(f"Failed to create junction: {res.stderr}")
        else:
            # Try hardlink first for files, fallback to symlink/copy
            cmd = ["cmd", "/c", "mklink", "/H", link_path, target_path]
            res = subprocess.run(cmd, capture_output=True, text=True)
            if res.returncode != 0:
                shutil.copy2(target_path, link_path)
    else:
        os.symlink(target_path, link_path, target_is_directory=is_dir)

def install(env_key, target_dir):
    env_config = SUPPORTED_ENVS[env_key]
    ngpowers_root = get_ngpowers_root()

    agent_dir_name = env_config["dir"]
    doc_name = env_config["doc"]

    dest_agent_dir = os.path.abspath(os.path.join(target_dir, agent_dir_name))
    os.makedirs(dest_agent_dir, exist_ok=True)

    print(f"Installing NGPowers for '{env_config['label']}' in: {target_dir}")
    print(f"Agent Directory: {dest_agent_dir}")

    # 1. Link subdirectories (skills, workflows, templates, scripts)
    for sub in SUBDIRS_TO_LINK:
        src = os.path.join(ngpowers_root, sub)
        dst = os.path.join(dest_agent_dir, sub)
        if os.path.exists(src):
            create_symlink(src, dst, is_dir=True)
            print(f"  [+] Linked folder: {sub} -> {dst}")

    # 2. Link plugin.json if present
    for f in FILES_TO_LINK:
        src = os.path.join(ngpowers_root, f)
        dst = os.path.join(dest_agent_dir, f)
        if os.path.exists(src):
            create_symlink(src, dst, is_dir=False)
            print(f"  [+] Linked file: {f} -> {dst}")

    # 3. Link main rules file GIGACODE.md to system's target doc name (e.g., GEMINI.md, CLAUDE.md)
    gigacode_src = os.path.join(ngpowers_root, "GIGACODE.md")
    doc_dst = os.path.join(dest_agent_dir, doc_name)
    if os.path.exists(gigacode_src):
        create_symlink(gigacode_src, doc_dst, is_dir=False)
        print(f"  [+] Linked rules: GIGACODE.md -> {doc_dst}")

    print("\n[SUCCESS] NGPowers agent environment installed successfully!")

def main():
    parser = argparse.ArgumentParser(description="NGPowers Agent Environment Installer")
    parser.add_argument(
        "--env",
        choices=list(SUPPORTED_ENVS.keys()),
        help="Target AI system environment (antigravity, claude, windsurf, cursor, opencode)"
    )
    parser.add_argument(
        "--target-dir",
        default=".",
        help="Target project directory where agent config should be installed (default: current directory)"
    )

    args = parser.parse_args()

    env_key = args.env
    if not env_key:
        print("Select target AI system environment:")
        for idx, (key, info) in enumerate(SUPPORTED_ENVS.items(), 1):
            print(f"  {idx}. {info['label']} ({key})")
        
        try:
            choice = input("\nEnter number or key (default: 1 [antigravity]): ").strip()
            if not choice:
                env_key = "antigravity"
            elif choice.isdigit() and 1 <= int(choice) <= len(SUPPORTED_ENVS):
                env_key = list(SUPPORTED_ENVS.keys())[int(choice) - 1]
            elif choice in SUPPORTED_ENVS:
                env_key = choice
            else:
                print("Invalid choice, defaulting to 'antigravity'")
                env_key = "antigravity"
        except (KeyboardInterrupt, EOFError):
            sys.exit(1)

    install(env_key, args.target_dir)

if __name__ == "__main__":
    main()

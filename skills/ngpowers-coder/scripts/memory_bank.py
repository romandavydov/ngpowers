#!/usr/bin/env python3
"""
memory_bank.py - Persistent Memory Bank Subsystem for Token Efficiency.
Maintains lightweight memory bank files (.ngpowers/memory_bank/) so subagents can resume work instantly with ~150 tokens instead of reading 30k tokens of chat history.
"""

import os
import sys
import json
import argparse
from datetime import datetime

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
from load_config import get_project_root, bootstrap_framework_paths

try:
    from state_db import StateDB, resolve_db_path
except ImportError:
    StateDB = None
    resolve_db_path = None

def get_memory_bank_dir(project_root=None):
    if not project_root:
        project_root = get_project_root()
    mb_dir = os.path.join(project_root, ".ngpowers", "memory_bank")
    os.makedirs(mb_dir, exist_ok=True)
    return mb_dir

def init_memory_bank(project_root=None):
    mb_dir = get_memory_bank_dir(project_root)

    active_ctx = os.path.join(mb_dir, "activeContext.md")
    if not os.path.exists(active_ctx):
        with open(active_ctx, "w", encoding="utf-8") as f:
            f.write("# NGPowers Governing Framework Active\n\n## Memory Bank: Active Context\n\n* **Current Focus:** Initializing Memory Bank\n* **Active Task:** N/A\n* **Target Files:** N/A\n* **Updated:** " + datetime.now().isoformat() + "\n")

    progress = os.path.join(mb_dir, "progress.md")
    if not os.path.exists(progress):
        with open(progress, "w", encoding="utf-8") as f:
            f.write("# Memory Bank: Progress Roadmap\n\n## Completed Tasks\n- [x] Initialized NGPowers Memory Bank\n\n## Pending Tasks\n- [ ] Ready for feature development\n")

    patterns = os.path.join(mb_dir, "systemPatterns.md")
    if not os.path.exists(patterns):
        with open(patterns, "w", encoding="utf-8") as f:
            f.write("# Memory Bank: System Patterns & Architecture Rules\n\n- **Pattern 1:** PSDD Pointer-based specs with file:/// Ground Truth links.\n- **Pattern 2:** Git Worktree isolation for all code development.\n- **Pattern 3:** Zero-downtime database migrations with Expand-and-Contract.\n")

    return {"status": "success", "message": "Memory Bank initialized successfully at .ngpowers/memory_bank/"}

def read_memory_file(target="activeContext", project_root=None):
    mb_dir = get_memory_bank_dir(project_root)
    file_map = {
        "activeContext": "activeContext.md",
        "progress": "progress.md",
        "systemPatterns": "systemPatterns.md"
    }

    filename = file_map.get(target, "activeContext.md")
    file_path = os.path.join(mb_dir, filename)

    if not os.path.exists(file_path):
        init_memory_bank(project_root)

    with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
        content = f.read().strip()

    return {
        "status": "success",
        "target": target,
        "filename": filename,
        "content": content,
        "character_count": len(content),
        "estimated_tokens": len(content) // 4
    }

def update_active_context(task_id, focus, target_files="", phase=0, project_root=None):
    mb_dir = get_memory_bank_dir(project_root)
    active_ctx = os.path.join(mb_dir, "activeContext.md")

    lines = []
    lines.append("# NGPowers Governing Framework Active")
    lines.append("")
    lines.append("## Memory Bank: Active Context")
    lines.append("")
    lines.append(f"* **Active Task ID:** `{task_id}`")
    lines.append(f"* **Current Phase:** Phase {phase}")
    lines.append(f"* **Current Focus:** {focus}")
    lines.append(f"* **Target Files:** {target_files or 'N/A'}")
    lines.append(f"* **Last Updated:** {datetime.now().isoformat()}")

    content = "\n".join(lines)
    with open(active_ctx, "w", encoding="utf-8") as f:
        f.write(content)

    if StateDB and resolve_db_path:
        try:
            db_p = resolve_db_path(project_root=project_root)
            db = StateDB(db_p)
            db.upsert_episodic_memory(
                task_id=task_id,
                objective=focus,
                next_action="Review phase checklist"
            )
        except Exception:
            pass

    return {
        "status": "success",
        "task_id": task_id,
        "updated_file": "activeContext.md",
        "content": content
    }

def main():
    parser = argparse.ArgumentParser(description="Persistent Memory Bank Subsystem for Token Efficiency.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser("init", help="Initialize memory bank files.")

    read_parser = subparsers.add_parser("read", help="Read memory bank file.")
    read_parser.add_argument("target", choices=["activeContext", "progress", "systemPatterns"], default="activeContext", nargs="?")
    read_parser.add_argument("--json", action="store_true", help="Output as JSON.")

    update_parser = subparsers.add_parser("update", help="Update activeContext memory bank file.")
    update_parser.add_argument("--task", required=True, help="Task ID")
    update_parser.add_argument("--focus", required=True, help="Current focus description")
    update_parser.add_argument("--files", default="", help="Target files being edited")
    update_parser.add_argument("--phase", type=int, default=0, help="Current SDLC phase")
    update_parser.add_argument("--json", action="store_true", help="Output as JSON.")

    args = parser.parse_args()

    if args.command == "init":
        res = init_memory_bank()
        print(res["message"])

    elif args.command == "read":
        res = read_memory_file(args.target)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(res["content"])

    elif args.command == "update":
        res = update_active_context(args.task, args.focus, args.files, args.phase)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"[OK] Memory Bank activeContext updated for task {args.task}.")

if __name__ == "__main__":
    main()

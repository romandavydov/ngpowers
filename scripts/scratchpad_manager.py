#!/usr/bin/env python3
"""
scratchpad_manager.py - Episodic Scratchpad & Context Compaction Engine.
Maintains a living, compact (<300 tokens) operational memory in docs/active/<task_id>/scratchpad.md,
preventing 'Lost in the Middle' hallucinations in long multi-agent sessions.
"""

import os
import sys
import time
import json
import argparse
from typing import Dict, List, Optional, Any

_script_dir = os.path.dirname(os.path.abspath(__file__))
if _script_dir not in sys.path:
    sys.path.insert(0, _script_dir)

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

try:
    from load_config import get_project_root, get_docs_path, validate_safe_identifier, ensure_within_root
except ImportError:
    def get_project_root():
        return os.getcwd()
    def get_docs_path(doc_type="active", project_root=None):
        return "docs/active"
    def validate_safe_identifier(value, label="identifier"):
        return str(value).strip()
    def ensure_within_root(base_dir, candidate_path, label="path"):
        return os.path.abspath(candidate_path)

try:
    from state_db import StateDB, resolve_db_path
except ImportError:
    StateDB = None
    resolve_db_path = None


class ScratchpadManager:
    """Manages structured episodic memory and context rollups for active tasks."""

    def __init__(self, project_root: Optional[str] = None):
        self.project_root = project_root or get_project_root()
        self.active_docs_dir = get_docs_path("active", self.project_root)
        self.db = None
        if StateDB and resolve_db_path:
            try:
                db_p = resolve_db_path(project_root=self.project_root)
                self.db = StateDB(db_p)
            except Exception:
                self.db = None

    def _sync_to_db(self, task_id: str, parsed_data: Dict[str, Any]):
        """Persists parsed episodic scratchpad memory directly into SQLite SSOT."""
        if not self.db:
            return
        try:
            self.db.upsert_episodic_memory(
                task_id=task_id,
                objective=parsed_data.get("objective", ""),
                facts=parsed_data.get("verified_facts", []),
                hypotheses=parsed_data.get("hypotheses", []),
                next_action=parsed_data.get("next_action", "")
            )
        except Exception as e:
            print(f"[Scratchpad] Warning: Failed to sync with state_db: {e}", file=sys.stderr)

    def _sync_memory_bank_active_context(self, task_id: str, objective: str = "", next_action: str = ""):
        """Mirrors active scratchpad context into .ngpowers/memory_bank/activeContext.md."""
        mb_dir = os.path.join(self.project_root, ".ngpowers", "memory_bank")
        os.makedirs(mb_dir, exist_ok=True)
        mb_file = os.path.join(mb_dir, "activeContext.md")
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        content = f"""# NGPowers Governing Framework Active

## Memory Bank: Active Context (SSOT Synced)

* **Active Task ID:** `{task_id}`
* **Current Focus / Objective:** {objective or 'Ongoing implementation.'}
* **Next Action:** {next_action or 'Proceed with phase checklist.'}
* **Last Updated:** {now}
"""
        try:
            with open(mb_file, "w", encoding="utf-8") as f:
                f.write(content)
        except Exception as e:
            print(f"[Scratchpad] Warning: Failed to sync memory_bank file: {e}", file=sys.stderr)

    def _get_task_dir(self, task_id: str) -> str:
        """Resolve task folder from state.db artifact_dir or existing '<task_id>_*' directory."""
        task_id = validate_safe_identifier(task_id, "task_id")
        if self.db:
            try:
                row = self.db.run_query(
                    "SELECT artifact_dir FROM task_artifacts WHERE task_id = ?;",
                    (task_id,),
                    fetch_all=False,
                )
                if row and row[0]:
                    cand = row[0] if os.path.isabs(row[0]) else os.path.join(self.project_root, row[0])
                    return ensure_within_root(self.project_root, cand, "scratchpad_dir")
            except ValueError:
                raise
            except Exception:
                pass
        exact = ensure_within_root(self.project_root, os.path.join(self.active_docs_dir, task_id), "scratchpad_dir")
        if os.path.isdir(exact):
            return exact
        if os.path.isdir(self.active_docs_dir):
            prefix = f"{task_id}_"
            for entry in sorted(os.listdir(self.active_docs_dir)):
                cand = os.path.join(self.active_docs_dir, entry)
                if entry.startswith(prefix) and os.path.isdir(cand):
                    return ensure_within_root(self.project_root, cand, "scratchpad_dir")
        return exact

    def _get_scratchpad_path(self, task_id: str) -> str:
        return os.path.join(self._get_task_dir(task_id), "scratchpad.md")

    def init_scratchpad(self, task_id: str, objective: str = "") -> Dict[str, Any]:
        """Initializes a new scratchpad for a task if not already present."""
        task_dir = self._get_task_dir(task_id)
        os.makedirs(task_dir, exist_ok=True)
        pad_path = self._get_scratchpad_path(task_id)

        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        initial_content = f"""# Episodic Scratchpad: {task_id}

> [!NOTE]
> Last Updated: {now}

## 🎯 1. Current Objective
{objective or "Initialize task implementation and verify baseline requirements."}

## ✅ 2. Verified Facts & Green Scenarios
- Task initialized in active workspace.

## 🧪 3. Working Hypotheses & Discarded Paths
- Awaiting implementation discovery.

## ⏭️ 4. Next Concrete Action
Draft Delta SDD or run initial reproducer test.
"""
        with open(pad_path, "w", encoding="utf-8") as f:
            f.write(initial_content)

        parsed = self._parse_scratchpad(initial_content)
        self._sync_to_db(task_id, parsed)
        self._sync_memory_bank_active_context(task_id, parsed.get("objective", ""), parsed.get("next_action", ""))

        return {
            "status": "success",
            "task_id": task_id,
            "scratchpad_path": os.path.relpath(pad_path, self.project_root).replace("\\", "/"),
            "content": initial_content,
            "parsed": parsed
        }

    def get_scratchpad(self, task_id: str) -> Dict[str, Any]:
        """Retrieves and parses current scratchpad contents."""
        pad_path = self._get_scratchpad_path(task_id)
        if not os.path.isfile(pad_path):
            return self.init_scratchpad(task_id)

        with open(pad_path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()

        parsed = self._parse_scratchpad(content)
        return {
            "status": "success",
            "task_id": task_id,
            "scratchpad_path": os.path.relpath(pad_path, self.project_root).replace("\\", "/"),
            "raw_content": content,
            "parsed": parsed
        }

    def update_scratchpad(
        self,
        task_id: str,
        objective: Optional[str] = None,
        add_verified_fact: Optional[str] = None,
        add_hypothesis: Optional[str] = None,
        next_action: Optional[str] = None,
        compact: bool = False,
        max_items: int = 5
    ) -> Dict[str, Any]:
        """Updates specific scratchpad sections and optionally compacts older items."""
        current = self.get_scratchpad(task_id)
        data = current.get("parsed", {})
        data.setdefault("verified_facts", [])
        data.setdefault("hypotheses", [])

        if objective:
            data["objective"] = objective.strip()
        if add_verified_fact:
            fact = add_verified_fact.strip()
            if fact not in data["verified_facts"]:
                data["verified_facts"].append(fact)
        if add_hypothesis:
            hypo = add_hypothesis.strip()
            if hypo not in data["hypotheses"]:
                data["hypotheses"].append(hypo)
        if next_action:
            data["next_action"] = next_action.strip()

        if compact:
            if len(data["verified_facts"]) > max_items:
                older_count = len(data["verified_facts"]) - max_items
                data["verified_facts"] = [f"[... {older_count} older verified steps summarized ...]"] + data["verified_facts"][-max_items:]
            if len(data["hypotheses"]) > max_items:
                older_count = len(data["hypotheses"]) - max_items
                data["hypotheses"] = [f"[... {older_count} older discarded paths pruned ...]"] + data["hypotheses"][-max_items:]

        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        facts_md = "\n".join(f"- {f}" for f in data["verified_facts"]) if data["verified_facts"] else "- None recorded yet."
        hypo_md = "\n".join(f"- {h}" for h in data["hypotheses"]) if data["hypotheses"] else "- None recorded yet."

        new_content = f"""# Episodic Scratchpad: {task_id}

> [!NOTE]
> Last Updated: {now}

## 🎯 1. Current Objective
{data.get("objective", "Ongoing implementation.")}

## ✅ 2. Verified Facts & Green Scenarios
{facts_md}

## 🧪 3. Working Hypotheses & Discarded Paths
{hypo_md}

## ⏭️ 4. Next Concrete Action
{data.get("next_action", "Proceed with active task checklist.")}
"""
        pad_path = self._get_scratchpad_path(task_id)
        os.makedirs(os.path.dirname(pad_path), exist_ok=True)
        with open(pad_path, "w", encoding="utf-8") as f:
            f.write(new_content)

        self._sync_to_db(task_id, data)
        self._sync_memory_bank_active_context(task_id, data.get("objective", ""), data.get("next_action", ""))

        return {
            "status": "success",
            "task_id": task_id,
            "scratchpad_path": os.path.relpath(pad_path, self.project_root).replace("\\", "/"),
            "content": new_content,
            "parsed": data
        }

    @staticmethod
    def _parse_scratchpad(content: str) -> Dict[str, Any]:
        """Parses sections out of scratchpad markdown."""
        parsed = {
            "objective": "",
            "verified_facts": [],
            "hypotheses": [],
            "next_action": ""
        }
        current_section = None
        lines = content.splitlines()

        for line in lines:
            stripped = line.strip()
            if stripped.startswith("## 🎯 1."):
                current_section = "objective"
                continue
            elif stripped.startswith("## ✅ 2."):
                current_section = "verified_facts"
                continue
            elif stripped.startswith("## 🧪 3."):
                current_section = "hypotheses"
                continue
            elif stripped.startswith("## ⏭️ 4."):
                current_section = "next_action"
                continue

            if current_section == "objective":
                if stripped and not stripped.startswith("#") and not stripped.startswith(">"):
                    parsed["objective"] = (parsed["objective"] + " " + stripped).strip()
            elif current_section == "verified_facts":
                if stripped.startswith("- "):
                    parsed["verified_facts"].append(stripped[2:].strip())
            elif current_section == "hypotheses":
                if stripped.startswith("- "):
                    parsed["hypotheses"].append(stripped[2:].strip())
            elif current_section == "next_action":
                if stripped and not stripped.startswith("#") and not stripped.startswith(">"):
                    parsed["next_action"] = (parsed["next_action"] + " " + stripped).strip()

        return parsed


def main():
    parser = argparse.ArgumentParser(description="NGPowers Episodic Scratchpad & Context Compactor")
    parser.add_argument("--task", required=True, help="Task ID (e.g. TASK-101)")
    parser.add_argument("--objective", help="Set current objective")
    parser.add_argument("--add-fact", help="Add verified fact or green scenario")
    parser.add_argument("--add-hypo", help="Add working hypothesis or discarded path")
    parser.add_argument("--next-action", help="Set next concrete action")
    parser.add_argument("--compact", action="store_true", help="Compact and prune older items")
    parser.add_argument("--json", action="store_true", help="Output JSON result")

    args = parser.parse_args()

    manager = ScratchpadManager()
    if args.objective or args.add_fact or args.add_hypo or args.next_action or args.compact:
        result = manager.update_scratchpad(
            task_id=args.task,
            objective=args.objective,
            add_verified_fact=args.add_fact,
            add_hypothesis=args.add_hypo,
            next_action=args.next_action,
            compact=args.compact
        )
    else:
        result = manager.get_scratchpad(args.task)

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(result.get("content") or result.get("raw_content"))


if __name__ == "__main__":
    main()

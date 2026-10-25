#!/usr/bin/env python3
"""
task_lifecycle.py - Deterministic Task State Machine (FSM) & Micro-ADR Manager.
Orchestrates task states across SDLC phases:
DISCOVERY -> SPEC_DRAFTED -> DEV_TESTING -> GATE_PASSED -> CONSOLIDATED
and manages lightweight Architecture Decision Records (Micro-ADRs).
"""

import os
import sys
import json
import time
import shutil
import argparse
from typing import Dict, List, Optional, Any, Tuple

# Setup local imports
_script_dir = os.path.dirname(os.path.abspath(__file__))
if _script_dir not in sys.path:
    sys.path.insert(0, _script_dir)

try:
    from load_config import get_project_root, get_docs_path
except ImportError:
    def get_project_root():
        return os.getcwd()
    def get_docs_path(doc_type="active", project_root=None):
        return "docs/active" if doc_type == "active" else "docs"

try:
    from state_db import StateDB, resolve_db_path
except ImportError:
    StateDB = None
    resolve_db_path = None


class TaskLifecycleFSM:
    """Manages strict deterministic state transitions for active tasks."""

    STATES = (
        "DISCOVERY",
        "SPEC_DRAFTED",
        "DEV_TESTING",
        "GATE_PASSED",
        "CONSOLIDATED",
    )

    STATE_TO_PHASE = {
        "DISCOVERY": 0,
        "SPEC_DRAFTED": 1,
        "DEV_TESTING": 3,
        "GATE_PASSED": 4,
        "CONSOLIDATED": 4,
    }

    ALLOWED_TRANSITIONS = {
        "DISCOVERY": {"SPEC_DRAFTED"},
        "SPEC_DRAFTED": {"DEV_TESTING", "DISCOVERY"},
        "DEV_TESTING": {"GATE_PASSED", "SPEC_DRAFTED"},
        "GATE_PASSED": {"CONSOLIDATED", "DEV_TESTING"},
        "CONSOLIDATED": set(),  # Terminal state
    }

    def __init__(self, project_root: Optional[str] = None):
        self.project_root = project_root or get_project_root()
        self.active_tasks_dir = get_docs_path("active", self.project_root)
        self.archived_adr_dir = os.path.join(get_docs_path("root", self.project_root), "adr")

    def _get_task_folder(self, task_id: str) -> str:
        return os.path.join(self.active_tasks_dir, task_id)

    def _get_lifecycle_path(self, task_id: str) -> str:
        return os.path.join(self._get_task_folder(task_id), ".lifecycle.json")

    def _get_decisions_path(self, task_id: str) -> str:
        return os.path.join(self._get_task_folder(task_id), "decisions.md")

    def _sync_to_state_db(self, task_id: str, state: str, title: str = ""):
        """Synchronize FSM state change to SQLite state.db."""
        if not StateDB or not resolve_db_path:
            return
        try:
            db_path = resolve_db_path(project_root=self.project_root)
            db = StateDB(db_path)
            phase = self.STATE_TO_PHASE.get(state, 0)
            status = "completed" if state == "CONSOLIDATED" else "active"
            
            rows = db.run_query("SELECT task_id FROM tasks WHERE task_id = ?;", (task_id,), fetch_all=False)
            if not rows:
                db.run_query(
                    "INSERT INTO tasks (task_id, branch_name, current_phase, status) VALUES (?, ?, ?, ?);",
                    (task_id, f"feat/{task_id}", phase, status),
                    commit=True
                )
            else:
                db.update_task_state(task_id, phase=phase, status=status)

            rel_dir = os.path.relpath(self._get_task_folder(task_id), self.project_root).replace("\\", "/")
            db.set_artifact_dir(task_id, rel_dir)
        except Exception:
            pass

    def init_task(self, task_id: str, title: str = "", preserve_existing: bool = True) -> Dict[str, Any]:
        """Initializes a new task in the DISCOVERY state, or preserves existing state if already initialized."""
        folder = self._get_task_folder(task_id)
        os.makedirs(folder, exist_ok=True)

        lifecycle_path = self._get_lifecycle_path(task_id)
        if preserve_existing and os.path.isfile(lifecycle_path):
            try:
                with open(lifecycle_path, "r", encoding="utf-8") as f:
                    existing = json.load(f)
                if title and (not existing.get("title") or existing.get("title") == task_id):
                    existing["title"] = title
                    with open(lifecycle_path, "w", encoding="utf-8") as f:
                        json.dump(existing, f, indent=2, ensure_ascii=False)
                self._sync_to_state_db(
                    task_id,
                    existing.get("current_state", "DISCOVERY"),
                    title=existing.get("title", title)
                )
                return existing
            except Exception:
                pass

        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        state_data = {
            "task_id": task_id,
            "title": title or task_id,
            "current_state": "DISCOVERY",
            "created_at": now,
            "updated_at": now,
            "history": [
                {
                    "from_state": None,
                    "to_state": "DISCOVERY",
                    "timestamp": now,
                    "actor": "system",
                    "note": "Task initialized"
                }
            ]
        }

        with open(lifecycle_path, "w", encoding="utf-8") as f:
            json.dump(state_data, f, indent=2, ensure_ascii=False)

        self._sync_to_state_db(task_id, "DISCOVERY", title=title)
        return state_data

    def get_status(self, task_id: str) -> Dict[str, Any]:
        """Retrieves the current state and transition history of a task."""
        p = self._get_lifecycle_path(task_id)
        if not os.path.isfile(p):
            # If folder exists without lifecycle file, auto-initialize
            folder = self._get_task_folder(task_id)
            if os.path.isdir(folder):
                return self.init_task(task_id)
            raise FileNotFoundError(f"Task not found: {task_id}")

        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)

    def transition(
        self,
        task_id: str,
        target_state: str,
        actor: str = "agent",
        note: str = "",
        force: bool = False
    ) -> Dict[str, Any]:
        """Validates and executes a state transition."""
        status = self.get_status(task_id)
        current = status["current_state"]
        target = target_state.upper()

        if target not in self.STATES:
            raise ValueError(f"Unknown target state: {target}. Valid states: {', '.join(self.STATES)}")

        allowed = self.ALLOWED_TRANSITIONS.get(current, set())
        if not force and target not in allowed:
            raise ValueError(
                f"Invalid state transition from '{current}' to '{target}'. Allowed next states: {', '.join(allowed) or 'None (Terminal)'}"
            )

        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        status["current_state"] = target
        status["updated_at"] = now
        status["history"].append({
            "from_state": current,
            "to_state": target,
            "timestamp": now,
            "actor": actor,
            "note": note
        })

        with open(self._get_lifecycle_path(task_id), "w", encoding="utf-8") as f:
            json.dump(status, f, indent=2, ensure_ascii=False)

        self._sync_to_state_db(task_id, target)
        return status

    def record_adr(
        self,
        task_id: str,
        title: str,
        context: str,
        decision: str,
        consequences: str,
        service: str = "",
        capability: str = ""
    ) -> str:
        """Appends a lightweight Micro-ADR entry to task's decisions.md."""
        folder = self._get_task_folder(task_id)
        os.makedirs(folder, exist_ok=True)
        decisions_file = self._get_decisions_path(task_id)

        now_date = time.strftime("%Y-%m-%d")
        adr_id = f"ADR-{task_id}-{int(time.time()) % 10000:04d}"

        entry_lines = [
            f"## 🏛️ [{adr_id}] {title}",
            f"* **Date:** {now_date} | **Status:** `ACCEPTED`",
        ]
        if service:
            entry_lines.append(f"* **Service:** `{service}`")
        if capability:
            entry_lines.append(f"* **Capability:** `{capability}`")

        entry_lines.extend([
            "",
            "### 1. Контекст (Context)",
            context.strip(),
            "",
            "### 2. Решение (Decision)",
            decision.strip(),
            "",
            "### 3. Последствия (Consequences)",
            consequences.strip(),
            "",
            "---",
            ""
        ])

        header = ""
        if not os.path.exists(decisions_file):
            header = f"# Architecture Decisions Log: {task_id}\n\n> Журнал архитектурных решений, принятых в рамках задачи {task_id}.\n\n---\n\n"

        with open(decisions_file, "a", encoding="utf-8") as f:
            if header:
                f.write(header)
            f.write("\n".join(entry_lines))

        return adr_id

    def archive_adrs(self, task_id: str) -> Optional[str]:
        """Transfers task decisions into root docs/adr directory upon task completion."""
        decisions_file = self._get_decisions_path(task_id)
        if not os.path.isfile(decisions_file):
            return None

        os.makedirs(self.archived_adr_dir, exist_ok=True)
        dest_filename = f"{task_id}_decisions.md"
        dest_path = os.path.join(self.archived_adr_dir, dest_filename)

        shutil.copy2(decisions_file, dest_path)
        return dest_path


# ----------------------------------------------------------------------
# CLI Interface
# ----------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="NGPowers Task Lifecycle FSM & Micro-ADR Manager")
    subparsers = parser.add_subparsers(dest="action", help="Lifecycle actions")

    # init
    p_init = subparsers.add_parser("init", help="Initialize a new task")
    p_init.add_argument("task_id", help="Task ID (e.g. TASK-101)")
    p_init.add_argument("--title", default="", help="Task title")

    # status
    p_status = subparsers.add_parser("status", help="Get current task status")
    p_status.add_argument("task_id", help="Task ID")

    # transition
    p_trans = subparsers.add_parser("transition", help="Transition task to new state")
    p_trans.add_argument("task_id", help="Task ID")
    p_trans.add_argument("state", help="Target state: DISCOVERY, SPEC_DRAFTED, DEV_TESTING, GATE_PASSED, CONSOLIDATED")
    p_trans.add_argument("--actor", default="agent", help="Actor triggering transition")
    p_trans.add_argument("--note", default="", help="Note on transition")

    # adr
    p_adr = subparsers.add_parser("record-adr", help="Record a Micro-ADR")
    p_adr.add_argument("task_id", help="Task ID")
    p_adr.add_argument("--title", required=True, help="Decision title")
    p_adr.add_argument("--context", required=True, help="Problem context")
    p_adr.add_argument("--decision", required=True, help="Chosen decision")
    p_adr.add_argument("--consequences", required=True, help="Consequences / pros and cons")
    p_adr.add_argument("--service", default="", help="Target service")
    p_adr.add_argument("--capability", default="", help="Target capability")

    # archive
    p_arch = subparsers.add_parser("archive-adrs", help="Archive task decisions to docs/adr/")
    p_arch.add_argument("task_id", help="Task ID")

    args = parser.parse_args()
    if not args.action:
        parser.print_help()
        sys.exit(1)

    fsm = TaskLifecycleFSM()

    try:
        if args.action == "init":
            res = fsm.init_task(args.task_id, args.title)
            print(json.dumps(res, indent=2, ensure_ascii=False))
        elif args.action == "status":
            res = fsm.get_status(args.task_id)
            print(json.dumps(res, indent=2, ensure_ascii=False))
        elif args.action == "transition":
            res = fsm.transition(args.task_id, args.state, actor=args.actor, note=args.note)
            print(json.dumps(res, indent=2, ensure_ascii=False))
        elif args.action == "record-adr":
            adr_id = fsm.record_adr(
                args.task_id,
                title=args.title,
                context=args.context,
                decision=args.decision,
                consequences=args.consequences,
                service=args.service,
                capability=args.capability
            )
            print(json.dumps({"status": "recorded", "adr_id": adr_id, "task_id": args.task_id}))
        elif args.action == "archive-adrs":
            archived = fsm.archive_adrs(args.task_id)
            print(json.dumps({"status": "archived" if archived else "none", "path": archived}))
    except Exception as e:
        print(f"[Error] {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()

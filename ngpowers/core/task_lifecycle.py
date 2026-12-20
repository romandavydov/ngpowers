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

try:
    from ngpowers.core.config import get_project_root, get_docs_path, validate_safe_identifier, ensure_within_root
except ImportError:
    def get_project_root():
        return os.getcwd()
    def get_docs_path(doc_type="active", project_root=None):
        return "docs/active" if doc_type == "active" else "docs"
    def validate_safe_identifier(value, label="identifier"):
        return str(value).strip()
    def ensure_within_root(base_dir, candidate_path, label="path"):
        return os.path.abspath(candidate_path)

try:
    from ngpowers.core.state_db import StateDB, resolve_db_path
except ImportError:
    StateDB = None
    resolve_db_path = None


class TaskLifecycleFSM:
    """Manages strict deterministic state transitions for active tasks."""

    STATES = (
        "DISCOVERY",
        "SPEC_DRAFTED",
        "SPEC_APPROVED",
        "DEV_TESTING",
        "GATE_PASSED",
        "CONSOLIDATED",
    )

    STATE_TO_PHASE = {
        "DISCOVERY": 0,
        "SPEC_DRAFTED": 1,
        "SPEC_APPROVED": 2,
        "DEV_TESTING": 3,
        "GATE_PASSED": 4,
        "CONSOLIDATED": 4,
    }

    ALLOWED_TRANSITIONS = {
        "DISCOVERY": {"SPEC_DRAFTED"},
        "SPEC_DRAFTED": {"SPEC_APPROVED", "DEV_TESTING", "DISCOVERY"},
        "SPEC_APPROVED": {"DEV_TESTING", "SPEC_DRAFTED"},
        "DEV_TESTING": {"GATE_PASSED", "SPEC_DRAFTED"},
        "GATE_PASSED": {"CONSOLIDATED", "DEV_TESTING"},
        "CONSOLIDATED": set(),  # Terminal state
    }

    def __init__(self, project_root: Optional[str] = None):
        self.project_root = project_root or get_project_root()
        self.active_tasks_dir = get_docs_path("active", self.project_root)
        self.archived_adr_dir = os.path.join(get_docs_path("root", self.project_root), "adr")

    def _get_task_folder(self, task_id: str) -> str:
        """Resolve task folder from state_db artifact_dir or active '<task_id>*' folder before fallback."""
        task_id = validate_safe_identifier(task_id, "task_id")
        if StateDB and resolve_db_path:
            try:
                db_path = resolve_db_path(project_root=self.project_root)
                if os.path.isfile(db_path):
                    with StateDB(db_path) as db:
                        row = db.run_query(
                            "SELECT artifact_dir FROM task_artifacts WHERE task_id = ?;",
                            (task_id,),
                            fetch_all=False,
                        )
                    if row and row[0]:
                        cand = row[0] if os.path.isabs(row[0]) else os.path.join(self.project_root, row[0])
                        return ensure_within_root(self.project_root, cand, "task_folder")
            except ValueError:
                raise
            except Exception:
                pass
        exact = ensure_within_root(self.project_root, os.path.join(self.active_tasks_dir, task_id), "task_folder")
        if os.path.isdir(exact):
            return exact
        if os.path.isdir(self.active_tasks_dir):
            prefix = f"{task_id}_"
            for entry in sorted(os.listdir(self.active_tasks_dir)):
                cand = os.path.join(self.active_tasks_dir, entry)
                if entry.startswith(prefix) and os.path.isdir(cand):
                    return ensure_within_root(self.project_root, cand, "task_folder")
        return exact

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
            phase = self.STATE_TO_PHASE.get(state, 0)
            status = "completed" if state == "CONSOLIDATED" else "active"
            with StateDB(db_path) as db:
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
                db.set_artifact_dir(task_id, rel_dir, overwrite=False)
        except (ImportError, OSError, ValueError) as exc:
            print(f"Warning: Failed syncing task {task_id} to state.db: {exc}", file=sys.stderr)

    _PHASE_TO_STATE = {
        0: "DISCOVERY",
        1: "SPEC_DRAFTED",
        2: "SPEC_APPROVED",
        3: "DEV_TESTING",
        4: "GATE_PASSED",
    }

    def _read_db_task_state(self, task_id: str) -> Optional[Tuple[str, str]]:
        """Read (fsm_state, title) from state.db tasks table if the task exists."""
        if not StateDB or not resolve_db_path:
            return None
        try:
            db_path = resolve_db_path(project_root=self.project_root)
            if not os.path.isfile(db_path):
                return None
            with StateDB(db_path) as db:
                cols_rows = db.run_query("PRAGMA table_info(tasks);", fetch_all=True)
                col_names = {r[1] for r in (cols_rows or [])}
                sel = "current_phase, title" if "title" in col_names else "current_phase, ''"
                row = db.run_query(
                    f"SELECT {sel} FROM tasks WHERE task_id = ?;",
                    (task_id,),
                    fetch_all=False,
                )
            if not row:
                return None
            phase = int(row[0] or 0)
            db_title = str(row[1] or "").strip()
            return self._PHASE_TO_STATE.get(phase, "DISCOVERY"), db_title
        except Exception:
            return None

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
            except (OSError, json.JSONDecodeError) as exc:
                print(f"Warning: Re-initializing malformed lifecycle file for {task_id}: {exc}", file=sys.stderr)

        initial_state = "DISCOVERY"
        db_title = ""
        if preserve_existing:
            db_state = self._read_db_task_state(task_id)
            if db_state is not None:
                initial_state, db_title = db_state

        effective_title = title or db_title or task_id
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        state_data = {
            "task_id": task_id,
            "title": effective_title,
            "current_state": initial_state,
            "created_at": now,
            "updated_at": now,
            "history": [
                {
                    "from_state": None,
                    "to_state": initial_state,
                    "timestamp": now,
                    "actor": "system",
                    "note": "Task initialized" if initial_state == "DISCOVERY" else f"Task initialized from state.db ({initial_state})",
                }
            ]
        }

        with open(lifecycle_path, "w", encoding="utf-8") as f:
            json.dump(state_data, f, indent=2, ensure_ascii=False)

        self._sync_to_state_db(task_id, initial_state, title=effective_title)
        return state_data

    def _init_from_state_db_if_exists(self, task_id: str) -> Optional[Dict[str, Any]]:
        """Auto-initialize lifecycle state when task exists in state.db without .lifecycle.json."""
        db_state = self._read_db_task_state(task_id)
        if db_state is None:
            return None
        _, db_title = db_state
        return self.init_task(task_id, title=db_title or task_id, preserve_existing=True)

    def get_status(self, task_id: str) -> Dict[str, Any]:
        """Retrieves the current state and transition history of a task."""
        p = self._get_lifecycle_path(task_id)
        if not os.path.isfile(p):
            # If folder exists without lifecycle file, or task exists in state.db, auto-initialize
            folder = self._get_task_folder(task_id)
            if os.path.isdir(folder):
                return self.init_task(task_id)
            synced = self._init_from_state_db_if_exists(task_id)
            if synced is not None:
                return synced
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

        # Enforce explicit human SPEC_APPROVED gate when configured in .ngpowers/config.yml
        if not force and current == "SPEC_DRAFTED" and target == "DEV_TESTING":
            cfg_path = os.path.join(self.project_root, ".ngpowers", "config.yml")
            if os.path.isfile(cfg_path):
                try:
                    from ngpowers.core.config import get_governance_config, load_profile
                    gov = get_governance_config(self.project_root)
                    prof = load_profile(self.project_root)
                    if gov.get("require_human_spec_approval", False) and prof.get("pdlc_depth", "standard") != "lite":
                        raise ValueError(
                            "Human specification approval gate is enabled: transition to 'SPEC_APPROVED' via approve_spec() before 'DEV_TESTING'."
                        )
                except ValueError:
                    raise
                except (ImportError, OSError) as exc:
                    print(f"Warning: Governance gate config read error: {exc}", file=sys.stderr)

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
        self._refresh_memory_bank(task_id, target, note=note)
        return status

    def _refresh_memory_bank(self, task_id: str, state: str, note: str = "") -> None:
        """Auto-refresh .ngpowers/memory_bank/activeContext.md on lifecycle transitions."""
        ng_dir = os.path.join(self.project_root, ".ngpowers")
        if not os.path.isdir(ng_dir):
            return
        try:
            from ngpowers.sdlc.memory_bank import update_active_context
            focus = note.strip() if note and note.strip() else f"Task {task_id} transitioned to {state}"
            update_active_context(
                task_id=task_id,
                focus=focus,
                phase=self.STATE_TO_PHASE.get(state, 0),
                project_root=self.project_root,
            )
        except Exception:
            pass

    def approve_spec(self, task_id: str, approver: str, note: str = "") -> Dict[str, Any]:
        """Explicitly records human approval of the specification before coding begins."""
        if not approver or not approver.strip():
            raise ValueError("approve_spec requires a non-empty accountable human approver.")
        return self.transition(
            task_id,
            "SPEC_APPROVED",
            actor=approver.strip(),
            note=note or f"Specification approved by {approver.strip()}",
        )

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

        from ngpowers.core.config import resolve_project_language
        lang = resolve_project_language(self.project_root)

        if lang == "ru":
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
        else:
            entry_lines.extend([
                "",
                "### 1. Context",
                context.strip(),
                "",
                "### 2. Decision",
                decision.strip(),
                "",
                "### 3. Consequences",
                consequences.strip(),
                "",
                "---",
                ""
            ])

        header = ""
        if not os.path.exists(decisions_file):
            if lang == "ru":
                header = f"# Architecture Decisions Log: {task_id}\n\n> Журнал архитектурных решений, принятых в рамках задачи {task_id}.\n\n---\n\n"
            else:
                header = f"# Architecture Decisions Log: {task_id}\n\n> Log of architectural decisions made during task {task_id}.\n\n---\n\n"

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
    common_parser = argparse.ArgumentParser(add_help=False)
    common_parser.add_argument("--json", action="store_true", help="Output JSON")

    parser = argparse.ArgumentParser(description="NGPowers Task Lifecycle FSM & Micro-ADR Manager", parents=[common_parser])
    subparsers = parser.add_subparsers(dest="action", help="Lifecycle actions")

    # init
    p_init = subparsers.add_parser("init", help="Initialize a new task", parents=[common_parser])
    p_init.add_argument("task_id", help="Task ID (e.g. TASK-101)")
    p_init.add_argument("--title", default="", help="Task title")

    # status
    p_status = subparsers.add_parser("status", help="Get current task status", parents=[common_parser])
    p_status.add_argument("task_id", help="Task ID")

    # transition
    p_trans = subparsers.add_parser("transition", help="Transition task to new state", parents=[common_parser])
    p_trans.add_argument("task_id", help="Task ID")
    p_trans.add_argument("state", help="Target state: DISCOVERY, SPEC_DRAFTED, SPEC_APPROVED, DEV_TESTING, GATE_PASSED, CONSOLIDATED")
    p_trans.add_argument("--actor", default="agent", help="Actor triggering transition")
    p_trans.add_argument("--note", default="", help="Note on transition")

    # adr
    p_adr = subparsers.add_parser("record-adr", help="Record a Micro-ADR", parents=[common_parser])
    p_adr.add_argument("task_id", help="Task ID")
    p_adr.add_argument("--title", required=True, help="Decision title")
    p_adr.add_argument("--context", required=True, help="Problem context")
    p_adr.add_argument("--decision", required=True, help="Chosen decision")
    p_adr.add_argument("--consequences", required=True, help="Consequences / pros and cons")
    p_adr.add_argument("--service", default="", help="Target service")
    p_adr.add_argument("--capability", default="", help="Target capability")

    # archive
    p_arch = subparsers.add_parser("archive-adrs", help="Archive task decisions to docs/adr/", parents=[common_parser])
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

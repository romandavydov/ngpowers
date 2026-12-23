#!/usr/bin/env python3
"""Board addon persistence mixin: structured HITL prompts and whitelisted board command queue."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from ngpowers.core.config import validate_safe_identifier

VALID_PROMPT_KINDS = ("gate_approval", "question_set", "po_review", "contract_change")
VALID_PROMPT_STATUSES = ("PENDING", "ANSWERED", "CANCELLED", "EXPIRED")
VALID_PROMPT_CHANNELS = ("board_ui", "ide_chat", "cli", "system")

VALID_BOARD_COMMAND_TYPES = (
    "po_refine",
    "decompose_epic",
    "approve_promote",
    "start_flow",
    "run_full_cycle",
    "run_epic_dag",
    "stop_run",
)
VALID_BOARD_COMMAND_STATUSES = (
    "PENDING",
    "DISPATCHED",
    "RUNNING",
    "SUCCEEDED",
    "FAILED",
    "CANCELLED",
)


class PromptAlreadyAnsweredError(ValueError):
    """Raised when a human_prompt is no longer PENDING during an atomic answer attempt."""

    def __init__(self, prompt_id: str, status: str = "", answered_via: str = "", answered_at: str = "") -> None:
        self.prompt_id = prompt_id
        self.status = status
        self.answered_via = answered_via
        self.answered_at = answered_at
        detail = f"status={status}" if status else "not PENDING"
        if answered_via:
            detail += f", answered_via={answered_via}"
        super().__init__(f"ALREADY_ANSWERED: prompt {prompt_id} ({detail})")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc_after_hours_iso(hours: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=max(0.0, float(hours)))).strftime("%Y-%m-%dT%H:%M:%SZ")


def _row_to_prompt(row: tuple) -> Dict[str, Any]:
    return {
        "prompt_id": row[0],
        "task_id": row[1],
        "run_id": row[2] or "",
        "node_id": row[3] or "",
        "task_version": int(row[4] or 1),
        "prompt_kind": row[5],
        "payload": json.loads(row[6] or "{}"),
        "status": row[7],
        "answer": json.loads(row[8] or "{}"),
        "answered_via": row[9] or "",
        "answered_by": row[10] or "",
        "created_at": row[11],
        "answered_at": row[12] or "",
        "expires_at": row[13] or "",
    }


def _row_to_command(row: tuple) -> Dict[str, Any]:
    return {
        "cmd_id": row[0],
        "task_id": row[1] or "",
        "command_type": row[2],
        "driver": row[3] or "auto",
        "args": json.loads(row[4] or "{}"),
        "status": row[5],
        "pid": int(row[6]) if row[6] is not None else None,
        "log_path": row[7] or "",
        "error_text": row[8] or "",
        "created_at": row[9],
        "updated_at": row[10],
    }


class StateDBBoardMixin:
    """Mixin providing human_prompts (first-writer-wins + payload cleanup) and board_commands queue."""

    def create_human_prompt(
        self,
        task_id: str,
        prompt_kind: str = "gate_approval",
        payload: Optional[Dict[str, Any]] = None,
        run_id: str = "",
        node_id: str = "",
        task_version: Optional[int] = None,
        ttl_hours: float = 24.0,
        prompt_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        clean_tid = validate_safe_identifier(str(task_id or "").strip().upper(), "task_id")
        norm_kind = str(prompt_kind or "gate_approval").strip().lower()
        if norm_kind not in VALID_PROMPT_KINDS:
            raise ValueError(
                f"Invalid prompt_kind '{prompt_kind}'. Expected one of: {', '.join(VALID_PROMPT_KINDS)}"
            )
        pid = (
            validate_safe_identifier(prompt_id.strip().upper(), "prompt_id")
            if prompt_id
            else f"PRM-{uuid.uuid4().hex[:8].upper()}"
        )
        now_iso = _utc_now_iso()
        exp_iso = _utc_after_hours_iso(ttl_hours) if ttl_hours and ttl_hours > 0 else ""

        self.connect()
        cur = self.conn.cursor()
        eff_ver = task_version
        if eff_ver is None:
            vrow = cur.execute(
                "SELECT COALESCE(version, 1) FROM tasks WHERE task_id = ? LIMIT 1;",
                (clean_tid,),
            ).fetchone()
            eff_ver = int(vrow[0]) if vrow else 1

        payload_str = json.dumps(payload or {}, ensure_ascii=False)
        cur.execute(
            """
            INSERT INTO human_prompts (
                prompt_id, task_id, run_id, node_id, task_version,
                prompt_kind, payload_json, status, answer_json,
                answered_via, answered_by, created_at, answered_at, expires_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 'PENDING', '{}', '', '', ?, '', ?);
            """,
            (
                pid,
                clean_tid,
                str(run_id or "").strip(),
                str(node_id or "").strip(),
                int(eff_ver),
                norm_kind,
                payload_str,
                now_iso,
                exp_iso,
            ),
        )
        self.conn.commit()
        return self.get_human_prompt(pid)  # type: ignore[return-value]

    def get_human_prompt(self, prompt_id: str) -> Optional[Dict[str, Any]]:
        clean_pid = validate_safe_identifier(str(prompt_id or "").strip().upper(), "prompt_id")
        self.connect()
        row = self.conn.execute(
            """
            SELECT prompt_id, task_id, run_id, node_id, task_version, prompt_kind,
                   payload_json, status, answer_json, answered_via, answered_by,
                   created_at, answered_at, expires_at
            FROM human_prompts
            WHERE prompt_id = ? LIMIT 1;
            """,
            (clean_pid,),
        ).fetchone()
        return _row_to_prompt(row) if row else None

    def list_human_prompts(
        self,
        task_id: Optional[str] = None,
        status: Optional[str] = "PENDING",
        run_id: Optional[str] = None,
        node_id: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if task_id:
            clauses.append("task_id = ?")
            params.append(validate_safe_identifier(str(task_id).strip().upper(), "task_id"))
        if status:
            norm_st = str(status).strip().upper()
            if norm_st not in VALID_PROMPT_STATUSES:
                raise ValueError(f"Invalid prompt status '{status}'.")
            clauses.append("status = ?")
            params.append(norm_st)
        if run_id:
            clauses.append("run_id = ?")
            params.append(str(run_id).strip())
        if node_id:
            clauses.append("node_id = ?")
            params.append(str(node_id).strip())
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(int(limit), 500)))
        self.connect()
        rows = self.conn.execute(
            f"""
            SELECT prompt_id, task_id, run_id, node_id, task_version, prompt_kind,
                   payload_json, status, answer_json, answered_via, answered_by,
                   created_at, answered_at, expires_at
            FROM human_prompts
            {where_sql}
            ORDER BY created_at DESC, prompt_id DESC
            LIMIT ?;
            """,
            tuple(params),
        ).fetchall()
        return [_row_to_prompt(r) for r in rows]

    def answer_human_prompt(
        self,
        prompt_id: str,
        answer: Optional[Dict[str, Any]] = None,
        answered_via: str = "cli",
        answered_by: str = "",
    ) -> Dict[str, Any]:
        """Atomically answer a PENDING prompt (first-writer-wins) and clear payload_json to keep state.db lean."""
        clean_pid = validate_safe_identifier(str(prompt_id or "").strip().upper(), "prompt_id")
        norm_via = str(answered_via or "cli").strip().lower()
        if norm_via not in VALID_PROMPT_CHANNELS:
            raise ValueError(
                f"Invalid answered_via '{answered_via}'. Expected one of: {', '.join(VALID_PROMPT_CHANNELS)}"
            )
        now_iso = _utc_now_iso()
        ans_str = json.dumps(answer or {}, ensure_ascii=False)

        self.connect()
        cur = self.conn.cursor()
        existing = cur.execute(
            "SELECT task_id, status, answered_via, answered_at FROM human_prompts WHERE prompt_id = ? LIMIT 1;",
            (clean_pid,),
        ).fetchone()
        if not existing:
            raise KeyError(f"Human prompt '{clean_pid}' not found")
        if str(existing[1]).upper() != "PENDING":
            raise PromptAlreadyAnsweredError(
                clean_pid,
                status=str(existing[1]),
                answered_via=str(existing[2] or ""),
                answered_at=str(existing[3] or ""),
            )

        cur.execute(
            """
            UPDATE human_prompts
            SET status = 'ANSWERED',
                answer_json = ?,
                answered_via = ?,
                answered_by = ?,
                answered_at = ?,
                payload_json = '{}'
            WHERE prompt_id = ? AND status = 'PENDING';
            """,
            (ans_str, norm_via, str(answered_by or "").strip(), now_iso, clean_pid),
        )
        if cur.rowcount == 0:
            self.conn.rollback()
            fresh = cur.execute(
                "SELECT status, answered_via, answered_at FROM human_prompts WHERE prompt_id = ? LIMIT 1;",
                (clean_pid,),
            ).fetchone()
            raise PromptAlreadyAnsweredError(
                clean_pid,
                status=str(fresh[0]) if fresh else "UNKNOWN",
                answered_via=str(fresh[1] or "") if fresh else "",
                answered_at=str(fresh[2] or "") if fresh else "",
            )

        task_id = str(existing[0])
        trow = cur.execute("SELECT status FROM tasks WHERE task_id = ? LIMIT 1;", (task_id,)).fetchone()
        if trow:
            cur_status = str(trow[0] or "waiting_human").strip().lower()
            ev_source = "board_ui" if norm_via == "board_ui" else ("cli" if norm_via in ("cli", "ide_chat") else "system")
            cur.execute(
                """
                INSERT INTO task_events (task_id, actor_source, from_status, to_status, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?);
                """,
                (
                    task_id,
                    ev_source,
                    cur_status,
                    cur_status,
                    json.dumps(
                        {
                            "event": "prompt_answered",
                            "prompt_id": clean_pid,
                            "answered_via": norm_via,
                            "answered_by": str(answered_by or "").strip(),
                        },
                        ensure_ascii=False,
                    ),
                    now_iso,
                ),
            )

        self.conn.commit()
        return self.get_human_prompt(clean_pid)  # type: ignore[return-value]

    def cancel_human_prompts(
        self,
        prompt_id: Optional[str] = None,
        task_id: Optional[str] = None,
        run_id: Optional[str] = None,
        node_id: Optional[str] = None,
        answered_via: str = "system",
    ) -> int:
        """Cancel PENDING prompt(s) matching filters and clear payload_json."""
        clauses = ["status = 'PENDING'"]
        params: List[Any] = []
        if prompt_id:
            clauses.append("prompt_id = ?")
            params.append(validate_safe_identifier(str(prompt_id).strip().upper(), "prompt_id"))
        if task_id:
            clauses.append("task_id = ?")
            params.append(validate_safe_identifier(str(task_id).strip().upper(), "task_id"))
        if run_id:
            clauses.append("run_id = ?")
            params.append(str(run_id).strip())
        if node_id:
            clauses.append("node_id = ?")
            params.append(str(node_id).strip())
        if len(clauses) == 1:
            raise ValueError("Provide at least one filter (prompt_id, task_id, run_id, or node_id).")

        now_iso = _utc_now_iso()
        norm_via = str(answered_via or "system").strip().lower()
        if norm_via not in VALID_PROMPT_CHANNELS:
            norm_via = "system"
        self.connect()
        cur = self.conn.cursor()
        cur.execute(
            f"""
            UPDATE human_prompts
            SET status = 'CANCELLED',
                answered_via = ?,
                answered_at = ?,
                payload_json = '{{}}'
            WHERE {' AND '.join(clauses)};
            """,
            tuple([norm_via, now_iso] + params),
        )
        count = int(cur.rowcount or 0)
        self.conn.commit()
        return count

    def cleanup_human_prompts(
        self,
        task_id: Optional[str] = None,
        older_than_hours: float = 24.0,
    ) -> int:
        """Expire overdue PENDING prompts and delete closed prompts (for task or older than TTL)."""
        self.connect()
        cur = self.conn.cursor()
        now_iso = _utc_now_iso()
        if task_id:
            clean_tid = validate_safe_identifier(str(task_id).strip().upper(), "task_id")
            cur.execute(
                "DELETE FROM human_prompts WHERE task_id = ? AND status IN ('ANSWERED', 'CANCELLED', 'EXPIRED');",
                (clean_tid,),
            )
            deleted = int(cur.rowcount or 0)
            self.conn.commit()
            return deleted

        cur.execute(
            """
            UPDATE human_prompts
            SET status = 'EXPIRED', payload_json = '{}', answered_at = ?
            WHERE status = 'PENDING' AND expires_at != '' AND expires_at < ?;
            """,
            (now_iso, now_iso),
        )
        cutoff_iso = (datetime.now(timezone.utc) - timedelta(hours=max(0.0, float(older_than_hours)))).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        cur.execute(
            """
            DELETE FROM human_prompts
            WHERE status IN ('ANSWERED', 'CANCELLED', 'EXPIRED')
              AND COALESCE(NULLIF(answered_at, ''), created_at) <= ?;
            """,
            (cutoff_iso,),
        )
        deleted = int(cur.rowcount or 0)
        self.conn.commit()
        return deleted

    def enqueue_board_command(
        self,
        command_type: str,
        task_id: str = "",
        driver: str = "auto",
        args: Optional[Dict[str, Any]] = None,
        cmd_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Enqueue a strictly whitelisted board command for pickup or runner execution."""
        norm_type = str(command_type or "").strip().lower()
        if norm_type not in VALID_BOARD_COMMAND_TYPES:
            raise ValueError(
                f"Unsupported board command_type '{command_type}'. Allowed: {', '.join(VALID_BOARD_COMMAND_TYPES)}"
            )
        clean_tid = (
            validate_safe_identifier(str(task_id).strip().upper(), "task_id")
            if str(task_id or "").strip()
            else ""
        )
        cid = (
            validate_safe_identifier(cmd_id.strip().upper(), "cmd_id")
            if cmd_id
            else f"CMD-{uuid.uuid4().hex[:8].upper()}"
        )
        now_iso = _utc_now_iso()
        self.connect()
        self.conn.execute(
            """
            INSERT INTO board_commands (
                cmd_id, task_id, command_type, driver, args_json,
                status, pid, log_path, error_text, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, 'PENDING', NULL, '', '', ?, ?);
            """,
            (
                cid,
                clean_tid,
                norm_type,
                str(driver or "auto").strip().lower(),
                json.dumps(args or {}, ensure_ascii=False),
                now_iso,
                now_iso,
            ),
        )
        self.conn.commit()
        return self.get_board_command(cid)  # type: ignore[return-value]

    def get_board_command(self, cmd_id: str) -> Optional[Dict[str, Any]]:
        clean_cid = validate_safe_identifier(str(cmd_id or "").strip().upper(), "cmd_id")
        self.connect()
        row = self.conn.execute(
            """
            SELECT cmd_id, task_id, command_type, driver, args_json,
                   status, pid, log_path, error_text, created_at, updated_at
            FROM board_commands
            WHERE cmd_id = ? LIMIT 1;
            """,
            (clean_cid,),
        ).fetchone()
        return _row_to_command(row) if row else None

    def list_board_commands(
        self,
        status: Optional[str] = None,
        task_id: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if status:
            norm_st = str(status).strip().upper()
            if norm_st not in VALID_BOARD_COMMAND_STATUSES:
                raise ValueError(f"Invalid board command status '{status}'.")
            clauses.append("status = ?")
            params.append(norm_st)
        if task_id:
            clauses.append("task_id = ?")
            params.append(validate_safe_identifier(str(task_id).strip().upper(), "task_id"))
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(int(limit), 500)))
        self.connect()
        rows = self.conn.execute(
            f"""
            SELECT cmd_id, task_id, command_type, driver, args_json,
                   status, pid, log_path, error_text, created_at, updated_at
            FROM board_commands
            {where_sql}
            ORDER BY created_at DESC, cmd_id DESC
            LIMIT ?;
            """,
            tuple(params),
        ).fetchall()
        return [_row_to_command(r) for r in rows]

    def update_board_command(
        self,
        cmd_id: str,
        status: str,
        pid: Optional[int] = None,
        log_path: Optional[str] = None,
        error_text: Optional[str] = None,
        args: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        clean_cid = validate_safe_identifier(str(cmd_id or "").strip().upper(), "cmd_id")
        norm_st = str(status or "").strip().upper()
        if norm_st not in VALID_BOARD_COMMAND_STATUSES:
            raise ValueError(f"Invalid board command status '{status}'.")
        sets = ["status = ?", "updated_at = ?"]
        params: List[Any] = [norm_st, _utc_now_iso()]
        if pid is not None:
            sets.append("pid = ?")
            params.append(int(pid))
        if log_path is not None:
            sets.append("log_path = ?")
            params.append(str(log_path))
        if error_text is not None:
            sets.append("error_text = ?")
            params.append(str(error_text))
        if args is not None:
            sets.append("args_json = ?")
            params.append(json.dumps(args, ensure_ascii=False))
        params.append(clean_cid)
        self.connect()
        cur = self.conn.cursor()
        cur.execute(
            f"UPDATE board_commands SET {', '.join(sets)} WHERE cmd_id = ?;",
            tuple(params),
        )
        if cur.rowcount == 0:
            raise KeyError(f"Board command '{clean_cid}' not found")
        self.conn.commit()
        return self.get_board_command(clean_cid)  # type: ignore[return-value]

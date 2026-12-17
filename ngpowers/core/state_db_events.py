#!/usr/bin/env python3
"""Event outbox, optimistic board transitions, and idempotent cursor consumer methods for StateDB."""

import json
import sqlite3
from datetime import datetime, timezone
from typing import Optional

from ngpowers.core.config import validate_safe_identifier

VALID_TASK_STATUSES = (
    "backlog",
    "proposed",
    "approved",
    "planned",
    "draft",
    "active",
    "in_progress",
    "purpose_done",
    "design_done",
    "plan_done",
    "code_done",
    "in_review",
    "waiting_human",
    "verify_done",
    "blocked",
    "completed",
    "archived",
    "closed",
    "merged",
    "cancelled",
)

VALID_EVENT_SOURCES = ("board_ui", "flow_engine", "external_sync", "cli", "system")


class StateDBEventsMixin:
    """Mixin providing task_events outbox, consumer cursors, and optimistic board transitions."""

    def record_task_event(
        self,
        task_id: str,
        actor_source: str,
        to_status: str,
        from_status: Optional[str] = None,
        payload: Optional[dict] = None,
        correlation_id: str = "",
        idempotency_key: str = "",
    ) -> int:
        """Append a task status transition event to task_events (idempotent when idempotency_key is set)."""
        norm_source = str(actor_source or "cli").strip().lower()
        if norm_source not in VALID_EVENT_SOURCES:
            raise ValueError(f"Invalid actor_source '{actor_source}'. Expected one of: {', '.join(VALID_EVENT_SOURCES)}")
        norm_to = str(to_status or "").strip().lower()
        if norm_to not in VALID_TASK_STATUSES:
            raise ValueError(f"Invalid task status '{to_status}'.")
        corr_id = str(correlation_id or "").strip()
        idem_key = str(idempotency_key or "").strip()

        self.connect()
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        cur = self.conn.cursor()
        try:
            if idem_key:
                existing = cur.execute(
                    "SELECT id FROM task_events WHERE idempotency_key = ? LIMIT 1;",
                    (idem_key,),
                ).fetchone()
                if existing:
                    return int(existing[0])
            try:
                cur.execute(
                    """
                    INSERT INTO task_events (
                        task_id, actor_source, from_status, to_status,
                        payload_json, correlation_id, idempotency_key, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        str(task_id).strip().upper(),
                        norm_source,
                        str(from_status).strip().lower() if from_status is not None else None,
                        norm_to,
                        json.dumps(payload or {}, ensure_ascii=False),
                        corr_id,
                        idem_key,
                        now_iso,
                    ),
                )
                self.conn.commit()
                return int(cur.lastrowid or 0)
            except sqlite3.IntegrityError:
                if idem_key:
                    existing = cur.execute(
                        "SELECT id FROM task_events WHERE idempotency_key = ? LIMIT 1;",
                        (idem_key,),
                    ).fetchone()
                    if existing:
                        return int(existing[0])
                raise
        finally:
            cur.close()
            self.close()

    def get_task_events(
        self,
        task_id: Optional[str] = None,
        after_id: int = 0,
        actor_source: Optional[str] = None,
        exclude_source: Optional[str] = None,
        limit: int = 100,
    ) -> list:
        """Read ordered task_events outbox records with optional task, cursor, and source filters."""
        clauses = ["id > ?"]
        params: list = [int(after_id or 0)]
        if task_id:
            clauses.append("task_id = ?")
            params.append(validate_safe_identifier(str(task_id).strip().upper(), "task_id"))
        if actor_source:
            clauses.append("LOWER(actor_source) = ?")
            params.append(str(actor_source).strip().lower())
        if exclude_source:
            clauses.append("LOWER(actor_source) != ?")
            params.append(str(exclude_source).strip().lower())
        params.append(max(1, int(limit or 100)))
        rows = self.run_query(
            f"SELECT id, task_id, actor_source, from_status, to_status, payload_json, created_at, "
            f"COALESCE(correlation_id, ''), COALESCE(idempotency_key, '') "
            f"FROM task_events WHERE {' AND '.join(clauses)} ORDER BY id ASC LIMIT ?;",
            tuple(params),
            fetch_all=True,
        ) or []
        out = []
        for r in rows:
            parsed_p = {}
            if r[5]:
                try:
                    parsed_p = json.loads(r[5])
                except Exception:
                    parsed_p = {}
            out.append({
                "id": r[0],
                "task_id": r[1],
                "actor_source": r[2],
                "from_status": r[3],
                "to_status": r[4],
                "payload": parsed_p,
                "created_at": r[6],
                "correlation_id": r[7] or "",
                "idempotency_key": r[8] or "",
            })
        return out

    def get_event_cursor(self, consumer_id: str) -> int:
        """Return the last processed task_events ID for a consumer addon (0 if unseen)."""
        cid = validate_safe_identifier(str(consumer_id or "").strip(), "consumer_id")
        row = self.run_query(
            "SELECT last_event_id FROM event_cursors WHERE consumer_id = ? LIMIT 1;",
            (cid,),
            fetch_all=False,
        )
        return int(row[0]) if row and row[0] is not None else 0

    def advance_event_cursor(self, consumer_id: str, last_event_id: int) -> dict:
        """Persist monotonic consumer cursor checkpoint for at-least-once task_events processing."""
        cid = validate_safe_identifier(str(consumer_id or "").strip(), "consumer_id")
        ev_id = max(0, int(last_event_id))
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.run_query(
            """
            INSERT INTO event_cursors (consumer_id, last_event_id, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(consumer_id) DO UPDATE SET
                last_event_id = CASE
                    WHEN excluded.last_event_id > event_cursors.last_event_id THEN excluded.last_event_id
                    ELSE event_cursors.last_event_id
                END,
                updated_at = excluded.updated_at;
            """,
            (cid, ev_id, now_iso),
            commit=True,
        )
        return {
            "status": "success",
            "consumer_id": cid,
            "last_event_id": self.get_event_cursor(cid),
            "updated_at": now_iso,
        }

    def consume_task_events(
        self,
        consumer_id: str,
        limit: int = 100,
        actor_source: Optional[str] = None,
        exclude_source: Optional[str] = None,
        ack: bool = False,
    ) -> dict:
        """Fetch unread task_events after consumer's cursor, optionally acknowledging on read."""
        cid = validate_safe_identifier(str(consumer_id or "").strip(), "consumer_id")
        cursor_id = self.get_event_cursor(cid)
        events = self.get_task_events(
            after_id=cursor_id,
            actor_source=actor_source,
            exclude_source=exclude_source,
            limit=limit,
        )
        next_cursor = events[-1]["id"] if events else cursor_id
        acked = False
        if ack and next_cursor > cursor_id:
            self.advance_event_cursor(cid, next_cursor)
            acked = True
        return {
            "consumer_id": cid,
            "cursor": cursor_id,
            "next_cursor": next_cursor,
            "acked": acked,
            "count": len(events),
            "events": events,
        }

    def transition_task_board_status(
        self,
        task_id: str,
        to_status: str,
        actor_source: str = "cli",
        expected_version: Optional[int] = None,
        payload: Optional[dict] = None,
        correlation_id: str = "",
        idempotency_key: str = "",
    ) -> dict:
        """Atomically transition task status with optimistic locking and idempotent outbox emission."""
        clean_tid = validate_safe_identifier(str(task_id or "").strip().upper(), "task_id")
        norm_to = str(to_status or "").strip().lower()
        if norm_to not in VALID_TASK_STATUSES:
            raise ValueError(f"Invalid task status '{to_status}'. Expected one of: {', '.join(VALID_TASK_STATUSES)}")
        norm_source = str(actor_source or "cli").strip().lower()
        if norm_source not in VALID_EVENT_SOURCES:
            raise ValueError(f"Invalid actor_source '{actor_source}'. Expected one of: {', '.join(VALID_EVENT_SOURCES)}")
        corr_id = str(correlation_id or "").strip()
        idem_key = str(idempotency_key or "").strip()

        self.connect()
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        cur = self.conn.cursor()
        try:
            row = cur.execute(
                "SELECT status, COALESCE(version, 1) FROM tasks WHERE task_id = ? LIMIT 1;",
                (clean_tid,),
            ).fetchone()
            if not row:
                raise KeyError(f"Task '{clean_tid}' not found")
            cur_status = str(row[0] or "active").strip().lower()
            cur_ver = int(row[1] or 1)

            if idem_key:
                dup_row = cur.execute(
                    "SELECT id, from_status, to_status, actor_source FROM task_events WHERE idempotency_key = ? LIMIT 1;",
                    (idem_key,),
                ).fetchone()
                if dup_row:
                    return {
                        "status": "duplicate",
                        "deduplicated": True,
                        "task_id": clean_tid,
                        "event_id": int(dup_row[0]),
                        "version": cur_ver,
                        "from_status": dup_row[1],
                        "to_status": dup_row[2],
                        "actor_source": dup_row[3],
                    }

            if expected_version is not None and cur_ver != int(expected_version):
                raise ValueError(
                    f"OPTIMISTIC_LOCK_CONFLICT: task {clean_tid} expected version {expected_version}, current version {cur_ver}"
                )
            cur.execute(
                """
                UPDATE tasks
                SET status = ?,
                    version = COALESCE(version, 1) + 1,
                    updated_at = CURRENT_TIMESTAMP
                WHERE task_id = ? AND COALESCE(version, 1) = ?;
                """,
                (norm_to, clean_tid, cur_ver),
            )
            if cur.rowcount == 0:
                self.conn.rollback()
                raise ValueError(f"OPTIMISTIC_LOCK_CONFLICT: concurrent update on task {clean_tid}")
            cur.execute(
                """
                INSERT INTO task_events (
                    task_id, actor_source, from_status, to_status,
                    payload_json, correlation_id, idempotency_key, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    clean_tid,
                    norm_source,
                    cur_status,
                    norm_to,
                    json.dumps(payload or {}, ensure_ascii=False),
                    corr_id,
                    idem_key,
                    now_iso,
                ),
            )
            event_id = int(cur.lastrowid or 0)
            self.conn.commit()
            return {
                "status": "success",
                "task_id": clean_tid,
                "from_status": cur_status,
                "to_status": norm_to,
                "version": cur_ver + 1,
                "event_id": event_id,
                "actor_source": norm_source,
                "correlation_id": corr_id,
                "idempotency_key": idem_key,
            }
        finally:
            cur.close()
            self.close()

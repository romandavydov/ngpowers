#!/usr/bin/env python3
"""
track_token_budget.py - Phase Circuit Breaker & Token Budget Tracker.
Monitors phase attempt counts in state.db and trips Circuit Breaker if an agent retries a phase > 5 times without success.
"""

import os
import sys
import json
import sqlite3
import argparse

from ngpowers.core.config import bootstrap_framework_paths
from ngpowers.core.state_db import StateDB, resolve_db_path

def _connect_db(db_path):
    conn = sqlite3.connect(db_path, timeout=30.0)
    conn.execute("PRAGMA busy_timeout = 30000;")
    return conn


def init_attempts_table(db_path):
    conn = _connect_db(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS phase_attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT NOT NULL,
            phase INTEGER NOT NULL,
            attempt_count INTEGER DEFAULT 1,
            last_error TEXT,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(task_id, phase)
        );""")
        conn.commit()
    finally:
        conn.close()

def record_phase_attempt(task_id, phase, error_msg="", max_attempts=5, db_path=None):
    if not db_path:
        db_path = resolve_db_path()
    init_attempts_table(db_path)

    conn = _connect_db(db_path)
    try:
        cursor = conn.cursor()

        # Get current attempt count
        row = cursor.execute("SELECT attempt_count FROM phase_attempts WHERE task_id = ? AND phase = ?;", (task_id, phase)).fetchone()
        if row:
            attempt_count = row[0] + 1
            cursor.execute(
                "UPDATE phase_attempts SET attempt_count = ?, last_error = ?, updated_at = CURRENT_TIMESTAMP WHERE task_id = ? AND phase = ?;",
                (attempt_count, error_msg, task_id, phase)
            )
        else:
            attempt_count = 1
            cursor.execute(
                "INSERT INTO phase_attempts (task_id, phase, attempt_count, last_error) VALUES (?, ?, 1, ?);",
                (task_id, phase, error_msg)
            )

        conn.commit()

        tripped = False
        if attempt_count > max_attempts:
            tripped = True
            cursor.execute("UPDATE tasks SET status = 'blocked_circuit_breaker' WHERE task_id = ?;", (task_id,))
            conn.commit()
    finally:
        conn.close()

    if tripped:
        return {
            "status": "circuit_breaker_tripped",
            "task_id": task_id,
            "phase": phase,
            "attempt_count": attempt_count,
            "message": f"Circuit Breaker Tripped! Phase {phase} failed {attempt_count} times (> {max_attempts}). Task blocked to prevent token burn."
        }

    return {
        "status": "recorded",
        "task_id": task_id,
        "phase": phase,
        "attempt_count": attempt_count,
        "max_attempts": max_attempts
    }

def get_phase_attempt_status(task_id, phase, max_attempts=5, db_path=None):
    if not db_path:
        db_path = resolve_db_path()
    if not os.path.isfile(db_path):
        return {
            "status": "ok",
            "task_id": task_id,
            "phase": phase,
            "attempt_count": 0,
            "max_attempts": max_attempts,
            "last_error": "",
            "tripped": False,
        }

    conn = _connect_db(db_path)
    try:
        try:
            row = conn.execute(
                "SELECT attempt_count, last_error FROM phase_attempts WHERE task_id = ? AND phase = ?;",
                (task_id, phase),
            ).fetchone()
        except sqlite3.OperationalError:
            row = None
    finally:
        conn.close()

    attempt_count = int(row[0] or 0) if row else 0
    last_error = str(row[1] or "") if row else ""
    tripped = attempt_count > max_attempts
    return {
        "status": "circuit_breaker_tripped" if tripped else "ok",
        "task_id": task_id,
        "phase": phase,
        "attempt_count": attempt_count,
        "max_attempts": max_attempts,
        "last_error": last_error,
        "tripped": tripped,
    }


def reset_phase_attempt(task_id, phase, db_path=None):
    if not db_path:
        db_path = resolve_db_path()
    init_attempts_table(db_path)

    conn = _connect_db(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM phase_attempts WHERE task_id = ? AND phase = ?;", (task_id, phase))
        conn.commit()
    finally:
        conn.close()
    return {"status": "reset", "task_id": task_id, "phase": phase}

def main():
    parser = argparse.ArgumentParser(description="Phase Circuit Breaker & Token Budget Tracker.")
    parser.add_argument("--task", required=True, help="Task ID")
    parser.add_argument("--phase", type=int, required=True, choices=[0, 1, 2, 3, 4], help="Phase number")
    parser.add_argument("--error", default="", help="Error message if attempt failed")
    parser.add_argument("--status", action="store_true", help="Inspect current phase attempt counter without incrementing")
    parser.add_argument("--reset", action="store_true", help="Reset attempt counter for phase")
    parser.add_argument("--json", action="store_true", help="Output result as JSON")
    args = parser.parse_args()

    if args.status and (args.reset or args.error):
        parser.error("--status cannot be combined with --reset or --error")

    if args.status:
        res = get_phase_attempt_status(args.task, args.phase)
    elif args.reset:
        res = reset_phase_attempt(args.task, args.phase)
    else:
        res = record_phase_attempt(args.task, args.phase, args.error)

    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    elif args.status:
        print(
            f"[STATUS] Task {args.task} phase {args.phase}: "
            f"{res['attempt_count']}/{res['max_attempts']} attempts (tripped={res['tripped']})."
        )
    else:
        print(res.get("message", f"[OK] Attempt {res.get('attempt_count')} recorded for task {args.task} phase {args.phase}."))

if __name__ == "__main__":
    main()

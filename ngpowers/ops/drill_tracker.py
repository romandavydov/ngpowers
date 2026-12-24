#!/usr/bin/env python3
"""
drill_tracker.py - Skill Retention & Anti-Degradation Engine for AI-PSLC.
Tracks manual engineer tasks vs AI-assisted tasks and No-AI emergency drills against
thresholds in config.yml -> pslc.anti_degradation.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from ngpowers.core.config import bootstrap_framework_paths, get_project_root, get_pslc_config
from ngpowers.core.policy_engine import append_audit_event
from ngpowers.core.state_db import StateDB, resolve_db_path
from ngpowers.core.utils import parse_iso_dt

bootstrap_framework_paths()

VALID_DRILL_TYPES: Tuple[str, ...] = ("no_ai_drill", "manual_task", "ai_assisted_task")
VALID_OUTCOMES: Tuple[str, ...] = ("passed", "partial", "failed")


def _parse_conducted_at(raw: Any) -> Optional[datetime]:
    """Parse a drill timestamp into timezone-aware UTC datetime, returning None on failure."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    dt = parse_iso_dt(text)
    if dt is not None:
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def _redact_notes(notes: str, project_root: str) -> str:
    """Scrub secrets/tokens from drill notes before persisting to SQLite."""
    clean = str(notes or "").strip()
    if not clean:
        return ""
    try:
        from ngpowers.core.execution_backend import GuardrailsMiddleware

        return GuardrailsMiddleware(project_root=project_root).redact_text(clean)
    except Exception:
        return clean


def _validate_window_days(window_days: Optional[int]) -> Optional[str]:
    """Validate optional rolling window and return UTC cutoff string for SQLite comparisons."""
    if window_days is None:
        return None
    if int(window_days) < 1:
        raise ValueError("window_days must be >= 1")
    cutoff = datetime.now(timezone.utc) - timedelta(days=int(window_days))
    return cutoff.strftime("%Y-%m-%d %H:%M:%S")


def record_drill_or_manual_task(
    drill_type: str,
    engineer: str,
    service_id: str = "",
    scenario: str = "",
    outcome: str = "passed",
    notes: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Persist a validated, redacted drill or task record into manual_drill_log."""
    root = os.path.abspath(project_root or get_project_root())
    dtype = (drill_type or "").strip().lower()
    if dtype not in VALID_DRILL_TYPES:
        raise ValueError(f"drill_type must be one of: {', '.join(VALID_DRILL_TYPES)}")

    clean_outcome = (outcome or "").strip().lower()
    if clean_outcome not in VALID_OUTCOMES:
        raise ValueError(f"outcome must be one of: {', '.join(VALID_OUTCOMES)}")

    clean_engineer = (engineer or "").strip()
    if not clean_engineer:
        raise ValueError("engineer must be non-empty")

    clean_service = (service_id or "").strip()
    clean_scenario = (scenario or "").strip()
    redacted_notes = _redact_notes(notes, root)

    with StateDB(resolve_db_path(db_path, project_root=root)) as db:
        db.run_query(
            """
            INSERT INTO manual_drill_log (drill_type, engineer, service_id, scenario, outcome, notes)
            VALUES (?, ?, ?, ?, ?, ?);
            """,
            (dtype, clean_engineer, clean_service, clean_scenario, clean_outcome, redacted_notes),
            commit=True,
        )

    append_audit_event(
        "drill_recorded",
        {
            "drill_type": dtype,
            "engineer": clean_engineer,
            "service_id": clean_service,
            "outcome": clean_outcome,
        },
        project_root=root,
    )
    return {
        "status": "recorded",
        "drill_type": dtype,
        "engineer": clean_engineer,
        "service_id": clean_service,
        "scenario": clean_scenario,
        "outcome": clean_outcome,
    }


def list_drills(
    service_id: str = "",
    drill_type: str = "",
    limit: int = 20,
    window_days: Optional[int] = None,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """List recent drill and manual/AI task entries with optional filters."""
    root = os.path.abspath(project_root or get_project_root())
    clean_service = (service_id or "").strip()
    clean_dtype = (drill_type or "").strip().lower()
    if clean_dtype and clean_dtype not in VALID_DRILL_TYPES:
        raise ValueError(f"drill_type must be one of: {', '.join(VALID_DRILL_TYPES)}")

    cutoff_str = _validate_window_days(window_days)
    safe_limit = max(1, min(200, int(limit)))

    sql = """
        SELECT id, drill_type, engineer, service_id, scenario, outcome, notes, conducted_at
        FROM manual_drill_log
        WHERE (? = '' OR service_id = ?)
          AND (? = '' OR drill_type = ?)
          AND (? IS NULL OR conducted_at >= ?)
        ORDER BY conducted_at DESC, id DESC
        LIMIT ?;
    """
    params: Tuple[Any, ...] = (
        clean_service,
        clean_service,
        clean_dtype,
        clean_dtype,
        cutoff_str,
        cutoff_str,
        safe_limit,
    )

    with StateDB(resolve_db_path(db_path, project_root=root)) as db:
        rows = db.run_query(sql, params, fetch_all=True) or []

    records: List[Dict[str, Any]] = [
        {
            "id": r[0],
            "drill_type": r[1],
            "engineer": r[2],
            "service_id": r[3] or "",
            "scenario": r[4] or "",
            "outcome": r[5] or "",
            "notes": r[6] or "",
            "conducted_at": r[7] or "",
        }
        for r in rows
    ]
    return {
        "count": len(records),
        "service_id": clean_service,
        "drill_type": clean_dtype,
        "window_days": window_days,
        "records": records,
    }


def get_compliance_status(
    service_id: str = "",
    window_days: Optional[int] = None,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Compute anti-degradation quota and No-AI drill interval compliance."""
    root = os.path.abspath(project_root or get_project_root())
    clean_service = (service_id or "").strip()
    cutoff_str = _validate_window_days(window_days)

    anti = get_pslc_config(root).get("anti_degradation", {})
    req_quota_pct = float(anti.get("manual_task_quota_pct", 15))
    max_drill_days = int(anti.get("no_ai_drill_interval_days", 30))

    scope_params: Tuple[Any, ...] = (clean_service, clean_service, cutoff_str, cutoff_str)

    with StateDB(resolve_db_path(db_path, project_root=root)) as db:
        rows = db.run_query(
            """
            SELECT drill_type, outcome, engineer, conducted_at
            FROM manual_drill_log
            WHERE (? = '' OR service_id = ?)
              AND (? IS NULL OR conducted_at >= ?)
            ORDER BY conducted_at DESC, id DESC;
            """,
            scope_params,
            fetch_all=True,
        ) or []
        task_manual_row = db.run_query(
            """
            SELECT COUNT(*)
            FROM tasks
            WHERE COALESCE(LOWER(status), '') != 'cancelled'
              AND (? = '' OR service_id = ?)
              AND (? IS NULL OR created_at >= ?)
              AND effort_mode = 'manual';
            """,
            scope_params,
            fetch_all=False,
        )
        task_total_row = db.run_query(
            """
            SELECT COUNT(*)
            FROM tasks
            WHERE COALESCE(LOWER(status), '') != 'cancelled'
              AND (? = '' OR service_id = ?)
              AND (? IS NULL OR created_at >= ?);
            """,
            scope_params,
            fetch_all=False,
        )

    manual_cnt = sum(1 for r in rows if r[0] == "manual_task")
    ai_cnt = sum(1 for r in rows if r[0] == "ai_assisted_task")
    total_tasks = (int(task_total_row[0]) if task_total_row else 0) + manual_cnt + ai_cnt
    total_manual = (int(task_manual_row[0]) if task_manual_row else 0) + manual_cnt

    has_task_data = total_tasks > 0
    manual_pct = round((total_manual / total_tasks) * 100.0, 1) if has_task_data else 100.0
    quota_met = (manual_pct >= req_quota_pct) if has_task_data else True

    drill_rows = [r for r in rows if r[0] == "no_ai_drill"]
    passed_drills = [r for r in drill_rows if str(r[1] or "").strip().lower() == "passed"]
    failed_drills = [r for r in drill_rows if str(r[1] or "").strip().lower() in ("failed", "partial")]
    last_drill_outcome = str(drill_rows[0][1] or "").strip().lower() if drill_rows else ""
    distinct_drill_engineers = sorted({str(r[2] or "").strip() for r in passed_drills if str(r[2] or "").strip()})

    days_since_drill: Optional[float] = None
    overdue_drill = True
    if passed_drills:
        dt = _parse_conducted_at(passed_drills[0][3])
        if dt is not None:
            days_since_drill = round((datetime.now(timezone.utc) - dt).total_seconds() / 86400.0, 1)
            overdue_drill = days_since_drill > max_drill_days

    return {
        "service_id": clean_service,
        "window_days": window_days,
        "has_task_data": has_task_data,
        "quota_met": quota_met,
        "manual_task_pct": manual_pct,
        "required_manual_quota_pct": req_quota_pct,
        "total_logged_tasks": total_tasks,
        "no_ai_drills_recorded": len(drill_rows),
        "no_ai_drills_passed": len(passed_drills),
        "no_ai_drills_failed": len(failed_drills),
        "last_drill_outcome": last_drill_outcome,
        "distinct_drill_engineers": distinct_drill_engineers,
        "days_since_last_drill": days_since_drill,
        "max_drill_interval_days": max_drill_days,
        "overdue_drill": overdue_drill,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Anti-Degradation & No-AI Drill Tracker")
    parser.add_argument("action", choices=["record", "status", "list"])
    parser.add_argument("--type", default=None, choices=list(VALID_DRILL_TYPES))
    parser.add_argument("--engineer", default="oncall", help="Engineer name")
    parser.add_argument("--service", default="", help="Service ID")
    parser.add_argument("--scenario", default="", help="Drill/task scenario")
    parser.add_argument("--outcome", default="passed", choices=list(VALID_OUTCOMES), help="Outcome")
    parser.add_argument("--notes", default="", help="Redacted drill notes")
    parser.add_argument("--window-days", type=int, default=None, help="Optional rolling lookback window in days")
    parser.add_argument("--limit", type=int, default=20, help="Max records returned by list")
    parser.add_argument("--project-root", "--root", "--dir", dest="project_root", default=None, help="Target project root")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    try:
        if args.action == "record":
            res = record_drill_or_manual_task(
                args.type or "no_ai_drill",
                args.engineer,
                args.service,
                args.scenario,
                args.outcome,
                args.notes,
                project_root=args.project_root,
            )
        elif args.action == "list":
            res = list_drills(
                service_id=args.service,
                drill_type=args.type or "",
                limit=args.limit,
                window_days=args.window_days,
                project_root=args.project_root,
            )
        else:
            res = get_compliance_status(
                service_id=args.service,
                window_days=args.window_days,
                project_root=args.project_root,
            )
    except ValueError as exc:
        try:
            from ngpowers.core.telemetry_remote import set_last_cli_error_code

            set_last_cli_error_code("validation_failed")
        except Exception:
            pass
        print(json.dumps({"status": "error", "message": str(exc)}, indent=2, ensure_ascii=False))
        sys.exit(1)

    print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

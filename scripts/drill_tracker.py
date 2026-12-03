#!/usr/bin/env python3
"""
drill_tracker.py - Skill Retention & Anti-Degradation Engine for AI-PSLC.
Tracks manual engineer tasks vs AI-assisted tasks and No-AI emergency drills against
thresholds in config.yml -> pslc.anti_degradation.
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from typing import Any, Dict, Optional

_script_dir = os.path.dirname(os.path.realpath(__file__))
if _script_dir not in sys.path:
    sys.path.insert(0, _script_dir)

from load_config import bootstrap_framework_paths, get_project_root, get_pslc_config
from state_db import StateDB, resolve_db_path

bootstrap_framework_paths()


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
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))
    dtype = drill_type.lower()
    if dtype not in ("no_ai_drill", "manual_task", "ai_assisted_task"):
        raise ValueError("drill_type must be one of: no_ai_drill, manual_task, ai_assisted_task")
    db.run_query(
        """
        INSERT INTO manual_drill_log (drill_type, engineer, service_id, scenario, outcome, notes)
        VALUES (?, ?, ?, ?, ?, ?);
        """,
        (dtype, engineer, service_id, scenario, outcome, notes),
        commit=True,
    )
    return {"status": "recorded", "drill_type": dtype, "engineer": engineer, "service_id": service_id, "outcome": outcome}


def get_compliance_status(project_root: Optional[str] = None, db_path: Optional[str] = None) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))
    anti = get_pslc_config(root).get("anti_degradation", {})
    req_quota_pct = float(anti.get("manual_task_quota_pct", 15))
    max_drill_days = int(anti.get("no_ai_drill_interval_days", 30))

    rows = db.run_query("SELECT drill_type, conducted_at FROM manual_drill_log ORDER BY conducted_at DESC;", fetch_all=True) or []
    manual_cnt = sum(1 for r in rows if r[0] == "manual_task")
    ai_cnt = sum(1 for r in rows if r[0] == "ai_assisted_task")
    # Also incorporate tasks table effort_mode='manual' if any
    task_manual_row = db.run_query("SELECT COUNT(*) FROM tasks WHERE effort_mode = 'manual';", fetch_all=False)
    task_total_row = db.run_query("SELECT COUNT(*) FROM tasks;", fetch_all=False)
    total_tasks = (task_total_row[0] if task_total_row else 0) + manual_cnt + ai_cnt
    total_manual = (task_manual_row[0] if task_manual_row else 0) + manual_cnt

    manual_pct = round((total_manual / total_tasks) * 100.0, 1) if total_tasks > 0 else 100.0
    quota_met = (manual_pct >= req_quota_pct) if total_tasks > 0 else True

    drill_rows = [r for r in rows if r[0] == "no_ai_drill"]
    days_since_drill: Optional[float] = None
    overdue_drill = True
    if drill_rows and drill_rows[0][1]:
        try:
            dt = datetime.strptime(drill_rows[0][1], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
            days_since_drill = round((datetime.now(timezone.utc) - dt).total_seconds() / 86400.0, 1)
            overdue_drill = days_since_drill > max_drill_days
        except Exception:
            overdue_drill = False

    return {
        "quota_met": quota_met,
        "manual_task_pct": manual_pct,
        "required_manual_quota_pct": req_quota_pct,
        "total_logged_tasks": total_tasks,
        "no_ai_drills_recorded": len(drill_rows),
        "days_since_last_drill": days_since_drill,
        "max_drill_interval_days": max_drill_days,
        "overdue_drill": overdue_drill,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Anti-Degradation & No-AI Drill Tracker")
    parser.add_argument("action", choices=["record", "status"])
    parser.add_argument("--type", default="no_ai_drill", choices=["no_ai_drill", "manual_task", "ai_assisted_task"])
    parser.add_argument("--engineer", default="oncall", help="Engineer name")
    parser.add_argument("--service", default="", help="Service ID")
    parser.add_argument("--scenario", default="", help="Drill/task scenario")
    parser.add_argument("--outcome", default="passed", help="Outcome")
    parser.add_argument("--notes", default="", help="Notes")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    if args.action == "record":
        res = record_drill_or_manual_task(args.type, args.engineer, args.service, args.scenario, args.outcome, args.notes)
    else:
        res = get_compliance_status()

    print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

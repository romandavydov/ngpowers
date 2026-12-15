#!/usr/bin/env python3
"""
portfolio_radar.py - Lightweight Multi-Repo Portfolio, Blocker & Bus-Factor Radar.
Aggregates active tasks, DORA KPIs, SPOF counts, and aged blockers (`owner` & `blocked_days`)
across multiple repositories or registered NGPowers Spec Stores without central servers.
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

_script_dir = os.path.dirname(os.path.realpath(__file__))
if _script_dir not in sys.path:
    sys.path.insert(0, _script_dir)

from load_config import bootstrap_framework_paths, get_project_root
from metrics_exporter import compute_metrics
from spec_store import list_stores
from state_db import NON_EXECUTION_TASK_STATUSES, StateDB, resolve_db_path

bootstrap_framework_paths()


def _age_days(ts_str: Optional[str]) -> float:
    if not ts_str:
        return 0.0
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.strptime(ts_str[:19], fmt).replace(tzinfo=timezone.utc)
            return round(max(0.0, (datetime.now(timezone.utc) - dt).total_seconds() / 86400.0), 1)
        except Exception:
            continue
    return 0.0


def scan_portfolio(repo_paths: Optional[List[str]] = None, project_root: Optional[str] = None) -> Dict[str, Any]:
    candidates: List[str] = []
    if repo_paths:
        candidates.extend(os.path.abspath(p) for p in repo_paths)
    else:
        root = os.path.abspath(project_root or get_project_root())
        if os.path.isdir(os.path.join(root, ".ngpowers")):
            candidates.append(root)
        for st in list_stores().values():
            p = st.get("path")
            if p and os.path.isdir(os.path.join(p, ".ngpowers")):
                candidates.append(os.path.abspath(p))

    seen = set()
    repos_summary: List[Dict[str, Any]] = []
    blockers: List[Dict[str, Any]] = []

    for rpath in candidates:
        norm = os.path.normcase(rpath)
        if norm in seen or not os.path.isdir(rpath):
            continue
        seen.add(norm)
        db_file = resolve_db_path(project_root=rpath)
        if not os.path.isfile(db_file):
            continue

        db = StateDB(db_file)
        m = compute_metrics(project_root=rpath, db_path=db_file)
        repo_name = os.path.basename(rpath)

        placeholders = ", ".join("?" for _ in NON_EXECUTION_TASK_STATUSES)
        active_row = db.run_query(
            f"SELECT COUNT(*) FROM tasks WHERE LOWER(TRIM(COALESCE(NULLIF(status, ''), 'active'))) NOT IN ({placeholders});",
            NON_EXECUTION_TASK_STATUSES,
            fetch_all=False,
        )
        blocked_rows = db.run_query(
            "SELECT task_id, accountable_human, status, updated_at FROM tasks WHERE status IN ('blocked', 'paused');",
            fetch_all=True,
        ) or []
        for tid, owner, st, upd in blocked_rows:
            blockers.append({
                "repo": repo_name,
                "blocker_id": tid,
                "kind": f"task:{st}",
                "owner": (owner or "").strip() or "unassigned",
                "blocked_days": _age_days(upd),
            })

        ops_rows = db.run_query(
            "SELECT event_id, service_id, summary, created_at FROM ops_feedback_events WHERE status = 'open';",
            fetch_all=True,
        ) or []
        for eid, svc, summ, cat in ops_rows:
            svc_owner_row = db.run_query(
                "SELECT owner FROM service_catalog WHERE service_id = ?;",
                (svc,),
                fetch_all=False,
            )
            owner_name = (svc_owner_row[0] if svc_owner_row else "") or "unassigned"
            blockers.append({
                "repo": repo_name,
                "blocker_id": eid,
                "kind": f"ops_debt:{svc}",
                "owner": owner_name,
                "blocked_days": _age_days(cat),
                "summary": summ,
            })

        repos_summary.append({
            "repo": repo_name,
            "path": rpath,
            "active_tasks": active_row[0] if active_row else 0,
            "dora": m["dora"],
            "sdd_task_ratio_pct": m["sdd"]["sdd_task_ratio_pct"],
            "spof_count": m["competency"]["spof_count"],
            "product": m.get("product", {}),
        })

    blockers.sort(key=lambda b: b["blocked_days"], reverse=True)
    return {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "repo_count": len(repos_summary),
        "total_active_tasks": sum(r["active_tasks"] for r in repos_summary),
        "total_spof_warnings": sum(r["spof_count"] for r in repos_summary),
        "blocker_count": len(blockers),
        "repositories": repos_summary,
        "blockers": blockers,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Multi-Repo Portfolio Radar")
    parser.add_argument("action", choices=["status", "export"], default="status", nargs="?")
    parser.add_argument("--repos", nargs="*", default=[], help="List of repository root paths to scan")
    parser.add_argument("--output", default="", help="Optional JSON export file path")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    res = scan_portfolio(repo_paths=args.repos or None)
    if args.output:
        os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(res, f, indent=2, ensure_ascii=False)

    if args.json or args.action == "export":
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(f"[NGPowers Portfolio Radar] repos={res['repo_count']} active_tasks={res['total_active_tasks']} spofs={res['total_spof_warnings']} blockers={res['blocker_count']}")
        for b in res["blockers"]:
            print(f"  - [{b['repo']}] {b['blocker_id']} ({b['kind']}) | owner={b['owner']} | blocked_days={b['blocked_days']}")


if __name__ == "__main__":
    main()

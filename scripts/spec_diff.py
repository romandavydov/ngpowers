#!/usr/bin/env python3
"""
spec_diff.py - SDD 2.0 Pre-Merge Spec Diff Preview & Cross-Task Batch Status.
Compares proposed .delta.md changes against baseline service_spec.md / *.spec.md before sync,
and aggregates active tasks, phases, tracks, deltas, and capability locks into a unified status report.
"""

import argparse
import difflib
import json
import os
import re
import sys
from typing import Any, Dict, List, Optional

_script_dir = os.path.dirname(os.path.realpath(__file__))
if _script_dir not in sys.path:
    sys.path.insert(0, _script_dir)

from load_config import bootstrap_framework_paths, get_docs_path, get_project_root
from state_db import StateDB, is_task_active, resolve_db_path
from sync_delta_spec import DeltaSpecSyncer
from traceability_engine import SpecParser

bootstrap_framework_paths()


def preview_delta_diff(
    delta_path: str,
    baseline_path: Optional[str] = None,
    project_root: Optional[str] = None,
) -> Dict[str, Any]:
    """Computes a dry-run baseline diff showing exact lines that syncing `delta_path` will change."""
    root = os.path.abspath(project_root or get_project_root())
    syncer = DeltaSpecSyncer(project_root=root)

    with open(delta_path, "r", encoding="utf-8", errors="ignore") as f:
        delta_content = f.read()
    delta_meta, _ = SpecParser.parse_frontmatter(delta_content)
    resolved_baseline = syncer.find_baseline_spec(
        target_spec_hint=baseline_path or delta_meta.get("target_spec"),
        delta_dir=os.path.dirname(os.path.abspath(delta_path)),
        service=delta_meta.get("service"),
        capability=delta_meta.get("capability"),
    )
    if not resolved_baseline or not os.path.isfile(resolved_baseline):
        return {
            "status": "error",
            "delta_file": delta_path,
            "message": "Baseline spec could not be resolved for delta preview.",
        }

    with open(resolved_baseline, "r", encoding="utf-8", errors="ignore") as f:
        before_lines = f.read().splitlines(keepends=True)
    sync_summary = syncer.sync_scenarios(delta_path, baseline_path=resolved_baseline, dry_run=True)

    # Generate simulated post-sync text using a temporary copy in memory via helper or dry-run text reconstruction
    delta_scenarios = SpecParser.parse_spec_file(delta_path, root)
    simulated = "".join(before_lines)
    section_pattern = re.compile(r"(##\s*[^\n]*(?:Сценарии поведения системы|Living BDD Baseline)[\s\S]*?)(##|\Z)", re.MULTILINE)
    if not section_pattern.search(simulated):
        simulated = simulated.rstrip() + "\n\n---\n\n## 🧭 Сценарии поведения системы (Living BDD Baseline)\n\n"
    for scn in delta_scenarios:
        scn_block_re = re.compile(rf"(###\s*\[{re.escape(scn.scenario_id)}\][^\n]*\n[\s\S]*?)(?=###|##|\Z)", re.MULTILINE)
        existing = scn_block_re.search(simulated)
        if scn.status in ("DEPRECATED", "DEP"):
            if existing:
                updated_hdr = re.sub(
                    r"###\s*\[" + re.escape(scn.scenario_id) + r"\]\s*([^\n\[]*)(?:\[[^\]]+\])?",
                    lambda m: f"### [{scn.scenario_id}] {m.group(1).strip()} [DEPRECATED]",
                    existing.group(1),
                )
                simulated = simulated[: existing.start()] + updated_hdr + simulated[existing.end() :]
        else:
            rendered = syncer.render_scenario_markdown(scn, status="ACTIVE")
            if existing:
                simulated = simulated[: existing.start()] + rendered + simulated[existing.end() :]
            else:
                sm = section_pattern.search(simulated)
                if sm:
                    sec_body = sm.group(1).rstrip()
                    pos = sm.start() + len(sec_body)
                    simulated = simulated[:pos] + "\n\n" + rendered + simulated[pos:]

    after_lines = simulated.splitlines(keepends=True)
    rel_base = os.path.relpath(resolved_baseline, root).replace("\\", "/")
    diff_text = "".join(
        difflib.unified_diff(
            before_lines,
            after_lines,
            fromfile=f"a/{rel_base}",
            tofile=f"b/{rel_base}",
        )
    )
    return {
        "status": "success",
        "delta_file": os.path.relpath(delta_path, root).replace("\\", "/"),
        "baseline_file": rel_base,
        "summary": sync_summary,
        "unified_diff": diff_text,
    }


def diff_task(task_id: str, project_root: Optional[str] = None, db_path: Optional[str] = None) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    artifact_dir = None
    if os.path.isfile(resolved_db):
        res = StateDB(resolved_db).get_artifact_dir(task_id)
        if res.get("status") == "success":
            artifact_dir = os.path.join(root, res["artifact_dir"])
    if not artifact_dir or not os.path.isdir(artifact_dir):
        artifact_dir = os.path.join(get_docs_path("active", root), task_id)

    deltas = []
    if os.path.isdir(artifact_dir):
        for dp, _, fns in os.walk(artifact_dir):
            for fn in sorted(fns):
                if fn.endswith(".delta.md"):
                    deltas.append(preview_delta_diff(os.path.join(dp, fn), project_root=root))

    return {
        "status": "success",
        "task_id": task_id,
        "delta_count": len(deltas),
        "deltas": deltas,
    }


def batch_status(project_root: Optional[str] = None, db_path: Optional[str] = None) -> Dict[str, Any]:
    """Returns cross-task and cross-delta status summary for active and queued tasks."""
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    tasks_out: List[Dict[str, Any]] = []
    locks: List[Dict[str, Any]] = []

    if os.path.isfile(resolved_db):
        db = StateDB(resolved_db)
        rows = db.run_query(
            "SELECT task_id, branch_name, current_phase, status, track, accountable_human FROM tasks ORDER BY updated_at DESC;",
            fetch_all=True,
        ) or []
        for tid, branch, phase, status, track, owner in rows:
            art = db.get_artifact_dir(tid)
            art_dir = art.get("artifact_dir") if art.get("status") == "success" else ""
            delta_files = []
            if art_dir and os.path.isdir(os.path.join(root, art_dir)):
                for _, _, fns in os.walk(os.path.join(root, art_dir)):
                    delta_files.extend(fn for fn in fns if fn.endswith(".delta.md"))
            tasks_out.append({
                "task_id": tid,
                "branch": branch,
                "phase": phase,
                "status": status,
                "track": track or "full",
                "accountable_human": owner or "",
                "artifact_dir": art_dir,
                "delta_files": sorted(delta_files),
            })

        lock_rows = db.run_query(
            "SELECT task_id, service, capability, status, owner FROM change_capability_locks WHERE status = 'active';",
            fetch_all=True,
        ) or []
        locks = [
            {"task_id": r[0], "service": r[1], "capability": r[2], "status": r[3], "owner": r[4]}
            for r in lock_rows
        ]

    return {
        "status": "success",
        "project_root": root,
        "total_tasks": len(tasks_out),
        "active_tasks": sum(1 for t in tasks_out if is_task_active(t.get("status"))),
        "tasks": tasks_out,
        "active_capability_locks": locks,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Spec Diff Preview & Batch Status")
    parser.add_argument("target", nargs="?", default=None, help="Task ID or path to .delta.md (or omit with --all)")
    parser.add_argument("--task", default=None, help="Task ID for spec diff")
    parser.add_argument("--delta", default=None, help="Explicit .delta.md path")
    parser.add_argument("--all", action="store_true", help="Show batch status across all active tasks and locks")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    if args.all or (not args.target and not args.task and not args.delta):
        res = batch_status()
    elif args.delta or (args.target and args.target.endswith(".delta.md")):
        res = preview_delta_diff(args.delta or args.target)
    else:
        res = diff_task(args.task or args.target)

    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        if "tasks" in res:
            print(f"[NGPowers Batch Status] total={res['total_tasks']} active={res['active_tasks']}")
            for t in res["tasks"]:
                print(f"  - {t['task_id']} | phase={t['phase']} | status={t['status']} | track={t['track']} | deltas={len(t['delta_files'])}")
        elif "unified_diff" in res:
            print(res["unified_diff"] or "(No diff)")
        else:
            for d in res.get("deltas", []):
                print(f"=== {d.get('delta_file')} -> {d.get('baseline_file')} ===")
                print(d.get("unified_diff") or "(No changes)")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
flow_engine.py - Declarative YAML Golden Flow Engine & Run Console for NGPowers v2.0.
Executes versioned workflows (full-sdd, lite, fast-track, hotfix, pslc-triage) with
rework retries, human_takeover/resume checkpoints, and Run Console audit bundles.
"""

import argparse
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import yaml

_script_dir = os.path.dirname(os.path.realpath(__file__))
if _script_dir not in sys.path:  # mutate: disable  # equivalent: sys.path bootstrap
    sys.path.insert(0, _script_dir)

from load_config import bootstrap_framework_paths, get_framework_root, get_project_root
from state_db import StateDB, resolve_db_path

bootstrap_framework_paths()


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_flow_definition(flow_name: str, project_root: Optional[str] = None) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    fw_root = get_framework_root()
    candidates = [
        os.path.join(root, ".ngpowers", "flows", f"{flow_name}.yaml"),
        os.path.join(root, ".ngpowers", "flows", f"{flow_name}.yml"),
        os.path.join(fw_root, "templates", "flows", f"{flow_name}.yaml"),
        os.path.join(fw_root, "templates", "flows", f"{flow_name}.yml"),
    ]
    for cand in candidates:
        if os.path.isfile(cand):
            with open(cand, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
            if isinstance(data, dict) and "nodes" in data:
                return data
    raise FileNotFoundError(f"Flow definition '{flow_name}' not found.")


def _write_run_console_bundle(
    project_root: str,
    run_id: str,
    node_id: str,
    node_cfg: Dict[str, Any],
    status: str,
    summary: str = "",
    artifacts: Optional[Dict[str, Any]] = None,
    rework_instruction: str = "",
) -> str:
    bundle_dir = os.path.join(project_root, ".ngpowers", "runs", run_id, node_id)
    os.makedirs(bundle_dir, exist_ok=True)

    inst_lines = [
        f"# Run Console Node: {node_id}",
        "",
        f"- **Run ID:** `{run_id}`",
        f"- **Node Type:** `{node_cfg.get('type', 'ai_executor')}`",
        f"- **Skill:** `{node_cfg.get('skill', 'none')}`",
        f"- **Status:** `{status}`",
    ]
    if rework_instruction:
        inst_lines.extend(["", "## Rework Instruction", rework_instruction])

    with open(os.path.join(bundle_dir, "instruction.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(inst_lines) + "\n")

    prompt_txt = (
        f"Execute node '{node_id}' ({node_cfg.get('type', 'ai_executor')})"
        f" using skill '{node_cfg.get('skill', 'default')}'.\n"
        + (f"Rework instruction: {rework_instruction}\n" if rework_instruction else "")
    )
    with open(os.path.join(bundle_dir, "prompt.txt"), "w", encoding="utf-8") as f:
        f.write(prompt_txt)

    with open(os.path.join(bundle_dir, "artifacts.json"), "w", encoding="utf-8") as f:
        json.dump(artifacts or {}, f, indent=2, ensure_ascii=False)

    with open(os.path.join(bundle_dir, "summary.md"), "w", encoding="utf-8") as f:
        f.write(summary or f"Node `{node_id}` state: `{status}` at {_utc_now()}\n")

    with open(os.path.join(bundle_dir, "execution.log"), "a", encoding="utf-8") as f:
        f.write(f"[{_utc_now()}] node={node_id} status={status} summary={summary}\n")

    return bundle_dir


class FlowEngine:
    def __init__(self, project_root: Optional[str] = None, db_path: Optional[str] = None):
        self.project_root = os.path.abspath(project_root or get_project_root())
        self.db_path = resolve_db_path(db_path, project_root=self.project_root)
        self.db = StateDB(self.db_path)

    def start_run(
        self,
        flow_name: str,
        task_id: str,
        actor: str = "agent",
        initial_context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        flow_def = load_flow_definition(flow_name, self.project_root)
        init_node = flow_def["initial_node"]
        node_cfg = flow_def["nodes"][init_node]
        run_id = f"RUN-{uuid.uuid4().hex[:8].upper()}"

        self.db.run_query(
            """
            INSERT INTO flow_runs (run_id, task_id, flow_name, flow_version, current_node, status, retries_json, context_json)
            VALUES (?, ?, ?, ?, ?, 'RUNNING', '{}', ?);
            """,
            (
                run_id,
                task_id,
                flow_name,
                str(flow_def.get("version", "2.0")),
                init_node,
                json.dumps(initial_context or {}, ensure_ascii=False),
            ),
            commit=True,
        )
        self.db.run_query(
            """
            INSERT INTO flow_node_history (run_id, node_id, node_type, actor, status, summary, artifacts_json)
            VALUES (?, ?, ?, ?, 'ENTERED', 'Run started', ?);
            """,
            (run_id, init_node, node_cfg.get("type", "ai_executor"), actor, json.dumps(initial_context or {})),
            commit=True,
        )
        bundle_dir = _write_run_console_bundle(
            self.project_root, run_id, init_node, node_cfg, "RUNNING", summary="Flow started", artifacts=initial_context
        )
        return {
            "status": "RUNNING",
            "run_id": run_id,
            "task_id": task_id,
            "flow_name": flow_name,
            "current_node": init_node,
            "run_console_dir": bundle_dir,
        }

    def _get_run_row(self, run_id: str) -> Dict[str, Any]:
        row = self.db.run_query(
            "SELECT run_id, task_id, flow_name, flow_version, current_node, status, retries_json, context_json FROM flow_runs WHERE run_id = ?;",
            (run_id,),
            fetch_all=False,
        )
        if not row:
            raise FileNotFoundError(f"Flow run not found: {run_id}")
        return {
            "run_id": row[0],
            "task_id": row[1],
            "flow_name": row[2],
            "flow_version": row[3],
            "current_node": row[4],
            "status": row[5],
            "retries": json.loads(row[6] or "{}"),
            "context": json.loads(row[7] or "{}"),
        }

    def advance(
        self,
        run_id: str,
        summary: str = "",
        artifacts: Optional[Dict[str, Any]] = None,
        actor: str = "agent",
    ) -> Dict[str, Any]:
        run = self._get_run_row(run_id)
        if run["status"] == "PAUSED_TAKEOVER":
            raise RuntimeError(f"Run {run_id} is paused in human_takeover; call resume first.")
        if run["status"] == "COMPLETED":
            return run

        flow_def = load_flow_definition(run["flow_name"], self.project_root)
        curr_id = run["current_node"]
        curr_cfg = flow_def["nodes"][curr_id]

        # Enforce human approval for human_gate unless actor explicitly human/approver
        if curr_cfg.get("type") == "human_gate" and actor == "agent":
            return {
                "status": "WAITING_HUMAN",
                "run_id": run_id,
                "current_node": curr_id,
                "message": f"Node '{curr_id}' is a human_gate; pass --actor human after approval.",
            }

        self.db.run_query(
            "UPDATE flow_node_history SET status = 'SUCCEEDED', summary = ?, exited_at = CURRENT_TIMESTAMP WHERE run_id = ? AND node_id = ? AND exited_at IS NULL;",
            (summary or "Node succeeded", run_id, curr_id),
            commit=True,
        )
        _write_run_console_bundle(
            self.project_root, run_id, curr_id, curr_cfg, "SUCCEEDED", summary=summary, artifacts=artifacts
        )

        next_id = curr_cfg.get("on_success")
        if not next_id:
            self.db.run_query(
                "UPDATE flow_runs SET status = 'COMPLETED', updated_at = CURRENT_TIMESTAMP WHERE run_id = ?;",
                (run_id,),
                commit=True,
            )
            return {"status": "COMPLETED", "run_id": run_id, "task_id": run["task_id"], "last_node": curr_id}

        next_cfg = flow_def["nodes"][next_id]
        next_status = "WAITING_HUMAN" if next_cfg.get("type") == "human_gate" else "RUNNING"
        self.db.run_query(
            "UPDATE flow_runs SET current_node = ?, status = ?, updated_at = CURRENT_TIMESTAMP WHERE run_id = ?;",
            (next_id, next_status, run_id),
            commit=True,
        )
        self.db.run_query(
            "INSERT INTO flow_node_history (run_id, node_id, node_type, actor, status, summary, artifacts_json) VALUES (?, ?, ?, ?, 'ENTERED', ?, ?);",
            (run_id, next_id, next_cfg.get("type", "ai_executor"), actor, summary or "Transitioned", json.dumps(artifacts or {})),
            commit=True,
        )
        _write_run_console_bundle(
            self.project_root, run_id, next_id, next_cfg, next_status, summary="Entered node", artifacts=artifacts
        )
        return {"status": next_status, "run_id": run_id, "task_id": run["task_id"], "current_node": next_id}

    def rework(
        self,
        run_id: str,
        rework_instruction: str = "",
        actor: str = "gate",
    ) -> Dict[str, Any]:
        run = self._get_run_row(run_id)
        flow_def = load_flow_definition(run["flow_name"], self.project_root)
        curr_id = run["current_node"]
        curr_cfg = flow_def["nodes"][curr_id]
        rework_cfg = curr_cfg.get("on_rework")
        if not isinstance(rework_cfg, dict):
            return self.human_takeover(run_id, reason=f"No on_rework transition defined for '{curr_id}'.", actor=actor)

        target_node = rework_cfg["target"]
        max_retries = int(rework_cfg.get("max_retries", 2))
        retries = dict(run["retries"])
        count = int(retries.get(curr_id, 0)) + 1
        retries[curr_id] = count

        instr = rework_instruction or rework_cfg.get("rework_instruction", "Fix issues and retry.")
        if count > max_retries:
            return self.human_takeover(
                run_id,
                reason=f"Max rework retries ({max_retries}) exceeded at node '{curr_id}'. Last instruction: {instr}",
                actor=actor,
            )

        self.db.run_query(
            "UPDATE flow_node_history SET status = 'REWORK', summary = ?, exited_at = CURRENT_TIMESTAMP WHERE run_id = ? AND node_id = ? AND exited_at IS NULL;",
            (instr, run_id, curr_id),
            commit=True,
        )
        target_cfg = flow_def["nodes"][target_node]
        self.db.run_query(
            "UPDATE flow_runs SET current_node = ?, status = 'RUNNING', retries_json = ?, updated_at = CURRENT_TIMESTAMP WHERE run_id = ?;",
            (target_node, json.dumps(retries), run_id),
            commit=True,
        )
        self.db.run_query(
            "INSERT INTO flow_node_history (run_id, node_id, node_type, actor, status, summary) VALUES (?, ?, ?, ?, 'REWORK_ENTERED', ?);",
            (run_id, target_node, target_cfg.get("type", "ai_executor"), actor, instr),
            commit=True,
        )
        _write_run_console_bundle(
            self.project_root,
            run_id,
            target_node,
            target_cfg,
            "REWORK",
            summary=f"Rework attempt {count}/{max_retries}",
            rework_instruction=instr,
        )
        return {
            "status": "RUNNING",
            "run_id": run_id,
            "current_node": target_node,
            "retry_count": count,
            "max_retries": max_retries,
            "keep_changes": bool(rework_cfg.get("keep_changes", True)),
            "rework_instruction": instr,
        }

    def human_takeover(self, run_id: str, reason: str = "Manual operator takeover", actor: str = "human") -> Dict[str, Any]:
        run = self._get_run_row(run_id)
        flow_def = load_flow_definition(run["flow_name"], self.project_root)
        curr_id = run["current_node"]
        self.db.run_query(
            "UPDATE flow_runs SET status = 'PAUSED_TAKEOVER', updated_at = CURRENT_TIMESTAMP WHERE run_id = ?;",
            (run_id,),
            commit=True,
        )
        self.db.run_query(
            "INSERT INTO flow_node_history (run_id, node_id, node_type, actor, status, summary) VALUES (?, ?, 'human_takeover', ?, 'PAUSED', ?);",
            (run_id, curr_id, actor, reason),
            commit=True,
        )
        _write_run_console_bundle(
            self.project_root, run_id, curr_id, flow_def["nodes"][curr_id], "PAUSED_TAKEOVER", summary=reason
        )
        return {"status": "PAUSED_TAKEOVER", "run_id": run_id, "current_node": curr_id, "reason": reason}

    def resume(self, run_id: str, note: str = "Resumed after manual intervention", actor: str = "human") -> Dict[str, Any]:
        run = self._get_run_row(run_id)
        if run["status"] != "PAUSED_TAKEOVER":
            return {"status": run["status"], "run_id": run_id, "current_node": run["current_node"]}
        self.db.run_query(
            "UPDATE flow_runs SET status = 'RUNNING', updated_at = CURRENT_TIMESTAMP WHERE run_id = ?;",
            (run_id,),
            commit=True,
        )
        self.db.run_query(
            "INSERT INTO flow_node_history (run_id, node_id, node_type, actor, status, summary) VALUES (?, ?, 'human_resume', ?, 'RESUMED', ?);",
            (run_id, run["current_node"], actor, note),
            commit=True,
        )
        return {"status": "RUNNING", "run_id": run_id, "current_node": run["current_node"], "note": note}

    def status(self, run_id: Optional[str] = None, task_id: Optional[str] = None) -> Dict[str, Any]:
        if run_id:
            run = self._get_run_row(run_id)
            hist = self.db.run_query(
                "SELECT node_id, node_type, actor, status, summary, entered_at, exited_at FROM flow_node_history WHERE run_id = ? ORDER BY id ASC;",
                (run_id,),
                fetch_all=True,
            ) or []
            run["history"] = [
                {"node_id": h[0], "node_type": h[1], "actor": h[2], "status": h[3], "summary": h[4], "entered_at": h[5], "exited_at": h[6]}
                for h in hist
            ]
            return run
        query = "SELECT run_id, task_id, flow_name, current_node, status, updated_at FROM flow_runs"
        params = ()
        if task_id:
            query += " WHERE task_id = ?"
            params = (task_id,)
        query += " ORDER BY updated_at DESC;"
        rows = self.db.run_query(query, params, fetch_all=True) or []
        return {
            "runs": [
                {"run_id": r[0], "task_id": r[1], "flow_name": r[2], "current_node": r[3], "status": r[4], "updated_at": r[5]}
                for r in rows
            ]
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Declarative YAML Flow Engine")
    parser.add_argument("action", choices=["start", "advance", "rework", "takeover", "resume", "status", "list"])
    parser.add_argument("--flow", default="full-sdd", help="Flow template name")
    parser.add_argument("--task", default="", help="Task ID")
    parser.add_argument("--run", default="", help="Run ID")
    parser.add_argument("--actor", default="agent", help="Actor (agent | human | gate)")
    parser.add_argument("--summary", default="", help="Summary or reason")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    engine = FlowEngine()
    if args.action == "start":
        if not args.task:
            parser.error("start requires --task")
        res = engine.start_run(args.flow, args.task, actor=args.actor)
    elif args.action == "advance":
        res = engine.advance(args.run, summary=args.summary, actor=args.actor)
    elif args.action == "rework":
        res = engine.rework(args.run, rework_instruction=args.summary, actor=args.actor)
    elif args.action == "takeover":
        res = engine.human_takeover(args.run, reason=args.summary, actor=args.actor)
    elif args.action == "resume":
        res = engine.resume(args.run, note=args.summary, actor=args.actor)
    elif args.action == "list":
        res = engine.status(task_id=args.task or None)
    else:
        res = engine.status(run_id=args.run or None, task_id=args.task or None)

    print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

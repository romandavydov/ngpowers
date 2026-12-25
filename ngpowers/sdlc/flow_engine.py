#!/usr/bin/env python3
"""
flow_engine.py - Declarative YAML Golden Flow Engine & Run Console for NGPowers.
Executes versioned workflows (full-sdd, lite, fast-track, epic-slice, hotfix, pslc-*) with
parallel_fanout enforcement, refinery_merge nodes, board_status sync, rework retries,
human_takeover/resume checkpoints, and Run Console audit bundles.
"""

import argparse
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence
import yaml


from ngpowers.core.config import bootstrap_framework_paths, get_framework_root, get_project_root, load_profile
from ngpowers.core.state_db import StateDB, VALID_TASK_STATUSES, resolve_db_path

bootstrap_framework_paths()

_ROLE_CANON_MAP = {
    "qa": "ngpowers-qa",
    "code-reviewer": "ngpowers-code-reviewer",
    "reviewer": "ngpowers-code-reviewer",
    "security": "ngpowers-security",
    "ciso": "ngpowers-security",
    "backend": "ngpowers-backend-dev",
    "backend-dev": "ngpowers-backend-dev",
    "frontend": "ngpowers-frontend-dev",
    "frontend-dev": "ngpowers-frontend-dev",
    "dba": "ngpowers-dba",
    "architect": "ngpowers-architect",
    "analyst": "ngpowers-analyst",
    "po": "ngpowers-product-owner",
    "product-owner": "ngpowers-product-owner",
}


_STREAM_ROLE_MAP = {
    "backend": "ngpowers-backend-dev",
    "frontend": "ngpowers-frontend-dev",
    "tests": "ngpowers-qa",
    "dba": "ngpowers-dba",
}


from ngpowers.core.utils import utc_now_iso as _utc_now


def _canon_role(role: str) -> str:
    raw = str(role or "").strip().lower()
    return _ROLE_CANON_MAP.get(raw, raw)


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
    if node_cfg.get("board_status"):
        inst_lines.append(f"- **Board Status:** `{node_cfg['board_status']}`")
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

    def close(self) -> None:
        try:
            self.db.close()
        except Exception:
            pass

    def _sync_task_board_state(
        self,
        task_id: str,
        node_cfg: Dict[str, Any],
        flow_status: str,
        run_id: str = "",
        node_id: str = "",
    ) -> None:
        """Synchronize flow node transitions onto existing tasks rows with versioned task_events."""
        if not task_id or not self.db._task_exists(task_id):
            return

        target_status: Optional[str] = None
        if flow_status == "WAITING_HUMAN":
            target_status = "waiting_human"
        elif flow_status == "PAUSED_TAKEOVER":
            target_status = "blocked"
        elif flow_status == "COMPLETED":
            target_status = "completed"
        else:
            cand = str(node_cfg.get("board_status") or "").strip().lower()
            if cand in VALID_TASK_STATUSES:
                target_status = cand

        phase_val = node_cfg.get("phase")
        if phase_val is not None:
            try:
                self.db.update_phase(task_id, int(phase_val))
            except Exception:
                pass

        if target_status:
            try:
                self.db.transition_task_board_status(
                    task_id,
                    target_status,
                    actor_source="flow_engine",
                    payload={"run_id": run_id, "node_id": node_id, "flow_status": flow_status},
                )
            except Exception:
                self.db.run_query(
                    "UPDATE tasks SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE task_id = ?;",
                    (target_status, task_id),
                    commit=True,
                )

    def _collect_task_context_files(self, task_id: str) -> List[str]:
        files: List[str] = []
        if not task_id:
            return files
        try:
            row = self.db.run_query(
                "SELECT spec_path FROM tasks WHERE task_id = ? LIMIT 1;",
                (task_id,),
                fetch_all=False,
            )
            if row and row[0]:
                sp = str(row[0]).strip().replace("\\", "/")
                if sp and sp not in files:
                    files.append(sp)
        except Exception:
            pass
        active_root = os.path.join(self.project_root, "docs", "active")
        if os.path.isdir(active_root):
            prefix = f"{task_id}"
            for entry in sorted(os.listdir(active_root)):
                if entry == prefix or entry.startswith(f"{prefix}_") or entry.startswith(f"{prefix}-"):
                    entry_dir = os.path.join(active_root, entry)
                    if os.path.isdir(entry_dir):
                        for fn in sorted(os.listdir(entry_dir)):
                            if fn.endswith(".md"):
                                rel = f"docs/active/{entry}/{fn}"
                                if rel not in files:
                                    files.append(rel)
        return files[:10]

    def _ensure_human_gate_prompt(
        self,
        task_id: str,
        run_id: str,
        node_id: str,
        node_cfg: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        if node_cfg.get("type") != "human_gate" or not task_id:
            return None
        try:
            existing = self.db.list_human_prompts(
                task_id=task_id,
                status="PENDING",
                run_id=run_id,
                node_id=node_id,
            )
            if existing:
                return existing[0]
            from ngpowers.core.config import get_board_config

            ttl_hours = float(get_board_config(self.project_root).get("prompt_ttl_hours", 24))
            ctx_files = self._collect_task_context_files(task_id)
            return self.db.create_human_prompt(
                task_id=task_id,
                prompt_kind="gate_approval",
                run_id=run_id,
                node_id=node_id,
                ttl_hours=ttl_hours,
                payload={
                    "title": f"Human approval required: {node_id}",
                    "context_files": ctx_files,
                    "actions": ["approve", "rework", "cancel"],
                    "questions": [],
                },
            )
        except Exception:
            return None

    def _close_human_gate_prompts(
        self,
        run_id: str,
        node_id: str,
        decision: str,
        summary: str = "",
        actor: str = "human",
        answered_via: str = "ide_chat",
    ) -> int:
        if not run_id or not node_id:
            return 0
        closed = 0
        try:
            pending = self.db.list_human_prompts(
                status="PENDING",
                run_id=run_id,
                node_id=node_id,
            )
            for p in pending:
                try:
                    self.db.answer_human_prompt(
                        p["prompt_id"],
                        answer={"decision": decision, "comment": str(summary or "").strip()},
                        answered_via=answered_via,
                        answered_by=actor,
                    )
                    closed += 1
                except Exception:
                    continue
        except Exception:
            return 0
        return closed

    def _is_fanout_bypassed(self, task_id: str) -> bool:
        try:
            prof = load_profile(self.project_root) or {}
        except Exception:
            prof = {}
        if str(prof.get("org_mode") or "small_team").strip().lower() == "solo":
            return True
        if task_id and self.db._task_exists(task_id):
            track = str(self.db.get_task_track(task_id) or "").strip().lower()
            if track == "fast_track":
                return True
        return False

    def _record_inline_override(self, run: Dict[str, Any], node_id: str, reason: str) -> None:
        clean_reason = str(reason or "").strip()
        if not clean_reason:
            raise ValueError("inline_override requires a non-empty --reason.")
        if self.db._task_exists(run["task_id"]):
            self.db.create_dispatch_handoff(
                task_id=run["task_id"],
                role="orchestrator",
                stream="inline_override",
                run_id=run["run_id"],
                node_id=node_id,
                model_tier="inherit",
                payload_data={"reason": clean_reason},
                initial_status="inline_override",
            )
        try:
            from ngpowers.core.policy_engine import append_audit_event
            append_audit_event(
                "FLOW_INLINE_OVERRIDE",
                {
                    "run_id": run["run_id"],
                    "task_id": run["task_id"],
                    "node_id": node_id,
                    "reason": clean_reason,
                },
                project_root=self.project_root,
            )
        except Exception:
            pass
        try:
            from ngpowers.core.telemetry_remote import emit_gate_event, mark_cli_telemetry_emitted
            curr_phase = "p3"
            try:
                flow_def = load_flow_definition(run["flow_name"], self.project_root)
                p_val = (flow_def.get("nodes", {}).get(node_id) or {}).get("phase")
                if p_val is not None:
                    curr_phase = f"p{p_val}"
            except Exception:
                pass
            emit_gate_event(
                gate_name="parallel_fanout",
                gate_outcome="bypass",
                command="flow",
                phase=curr_phase,
                mode=run["flow_name"],
                project_root=self.project_root,
            )
            mark_cli_telemetry_emitted("gate_check")
        except Exception:
            pass

    @staticmethod
    def _extract_node_roles(node_cfg: Dict[str, Any]) -> List[Dict[str, str]]:
        roles_raw = node_cfg.get("roles")
        if not isinstance(roles_raw, list):
            return []
        parsed: List[Dict[str, str]] = []
        for entry in roles_raw:
            if isinstance(entry, str) and entry.strip():
                parsed.append({"role": _canon_role(entry), "model_tier": "auto", "stream": ""})
            elif isinstance(entry, dict) and str(entry.get("role") or "").strip():
                parsed.append({
                    "role": _canon_role(str(entry["role"])),
                    "model_tier": str(entry.get("model_tier") or "auto").strip(),
                    "stream": str(entry.get("stream") or "").strip().lower(),
                })
        return parsed

    @staticmethod
    def _is_unscoped_handoff_compatible(handoff: Dict[str, Any], node_id: str) -> bool:
        """Check whether an unscoped (no node_id) handoff belongs to the given flow node phase."""
        stream = str(handoff.get("stream") or "").strip().lower()
        role = _canon_role(str(handoff.get("role") or ""))
        nid = str(node_id or "").strip().lower()
        if "verify" in nid:
            return stream == "verify" or (
                not stream and role in ("ngpowers-code-reviewer", "ngpowers-security", "ngpowers-qa")
            )
        if "research" in nid:
            return stream == "research" or role == "research"
        return stream not in ("verify", "research") and role not in (
            "ngpowers-code-reviewer", "ngpowers-security", "research"
        )

    def _collect_node_handoffs(self, task_id: str, run_id: str, node_id: str) -> List[Dict[str, Any]]:
        if not task_id or not self.db._task_exists(task_id):
            return []
        all_h = self.db.get_dispatch_handoffs(task_id)
        matched = [
            h for h in all_h
            if h["node_id"] == node_id and h["run_id"] in (run_id, "")
        ]
        unscoped = [
            h for h in all_h
            if not h["node_id"]
            and h["run_id"] in (run_id, "")
            and self._is_unscoped_handoff_compatible(h, node_id)
        ]
        return [*unscoped, *matched]

    def _resolve_task_streams(self, task_id: str, curr_cfg: Dict[str, Any]) -> List[str]:
        """Resolve execution streams from task.md (when streams_from=='task_streams') and active worktrees."""
        declared_streams: List[str] = []
        if str(curr_cfg.get("streams_from") or "").strip().lower() == "task_streams":
            if self.db._task_exists(task_id):
                art_res = self.db.get_artifact_dir(task_id)
                art_rel = art_res.get("artifact_dir", "") if art_res.get("status") == "success" else ""
                if art_rel:
                    art_abs = os.path.join(self.project_root, art_rel)
                    task_md_path = os.path.join(art_abs, "task.md")
                    from ngpowers.sdlc.handoff_dispatcher import parse_task_streams
                    if os.path.isfile(task_md_path):
                        try:
                            with open(task_md_path, "r", encoding="utf-8", errors="ignore") as f:
                                task_text = f.read()
                            declared_streams = parse_task_streams(task_text)
                        except OSError:
                            declared_streams = []
                    if not declared_streams:
                        from ngpowers.core.config import resolve_task_source_spec
                        source_spec = resolve_task_source_spec(
                            art_abs, project_root=self.project_root, task_id=task_id, db=self.db
                        )
                        if source_spec:
                            spec_abs = (
                                source_spec
                                if os.path.isabs(source_spec)
                                else os.path.join(self.project_root, source_spec)
                            )
                            if os.path.isfile(spec_abs):
                                try:
                                    with open(spec_abs, "r", encoding="utf-8", errors="ignore") as sf:
                                        declared_streams = parse_task_streams(sf.read())
                                except OSError:
                                    declared_streams = []

        wts = self.db.get_task_worktrees(task_id, active_only=True) if self.db._task_exists(task_id) else []
        wt_streams = [str(w.get("stream") or "").strip().lower() for w in wts if str(w.get("stream") or "").strip()]
        return list(dict.fromkeys([*declared_streams, *wt_streams]))

    def _collect_contract_change_handoffs(
        self,
        task_id: str,
        run_id: str,
        curr_id: str,
        curr_cfg: Dict[str, Any],
        handled_ids: Optional[Sequence[str]] = None,
    ) -> List[Dict[str, str]]:
        """Return latest handoffs per role/stream still escalated with needs_contract_change."""
        handoffs = self._collect_node_handoffs(task_id, run_id, curr_id)
        if not handoffs:
            return []

        handled_set = {str(x) for x in (handled_ids or ()) if str(x)}

        def _fmt(h: Dict[str, Any]) -> Dict[str, str]:
            return {
                "handoff_id": str(h.get("handoff_id") or ""),
                "role": _canon_role(str(h.get("role") or "")),
                "stream": str(h.get("stream") or ""),
                "summary": str(h.get("summary") or ""),
            }

        escalated: List[Dict[str, str]] = []
        seen_ids = set()
        required_roles = self._extract_node_roles(curr_cfg)
        if required_roles:
            latest_by_role: Dict[str, Dict[str, Any]] = {}
            for h in handoffs:
                latest_by_role[_canon_role(h["role"])] = h
            for req in required_roles:
                h = latest_by_role.get(req["role"])
                hid = str((h or {}).get("handoff_id") or "")
                if h and h["status"] == "needs_contract_change" and hid not in handled_set and hid not in seen_ids:
                    seen_ids.add(hid)
                    escalated.append(_fmt(h))
            return escalated

        declared_streams = self._resolve_task_streams(task_id, curr_cfg)
        if declared_streams:
            for st in declared_streams:
                role_name = _STREAM_ROLE_MAP.get(st, "ngpowers-backend-dev")
                matched_h = [
                    h for h in handoffs
                    if (h.get("stream") or "").strip().lower() == st or _canon_role(h["role"]) == role_name
                ]
                latest_h = matched_h[-1] if matched_h else None
                hid = str((latest_h or {}).get("handoff_id") or "")
                if latest_h and latest_h["status"] == "needs_contract_change" and hid not in handled_set and hid not in seen_ids:
                    seen_ids.add(hid)
                    escalated.append(_fmt(latest_h))
            return escalated

        latest_by_key: Dict[tuple, Dict[str, Any]] = {}
        for h in handoffs:
            key = (_canon_role(str(h.get("role") or "")), str(h.get("stream") or "").strip().lower())
            latest_by_key[key] = h
        for h in latest_by_key.values():
            hid = str(h.get("handoff_id") or "")
            if h["status"] == "needs_contract_change" and hid not in handled_set:
                escalated.append(_fmt(h))
        return escalated

    def _check_parallel_fanout_gate(
        self,
        run: Dict[str, Any],
        curr_id: str,
        curr_cfg: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        task_id = run["task_id"]
        if self._is_fanout_bypassed(task_id):
            return None

        join_policy = str(curr_cfg.get("join_policy") or "all_done").strip().lower()
        acceptable = {"pass", "inline_override"} if join_policy == "all_passed" else {"done", "pass", "inline_override"}

        handoffs = self._collect_node_handoffs(task_id, run["run_id"], curr_id)
        if any(h["status"] == "inline_override" for h in handoffs):
            return None

        required_roles = self._extract_node_roles(curr_cfg)
        missing_roles: List[str] = []
        incomplete: List[Dict[str, str]] = []

        if required_roles:
            latest_by_role: Dict[str, Dict[str, Any]] = {}
            for h in handoffs:
                latest_by_role[_canon_role(h["role"])] = h
            for req in required_roles:
                rname = req["role"]
                h = latest_by_role.get(rname)
                if not h:
                    missing_roles.append(rname)
                elif h["status"] not in acceptable:
                    incomplete.append({
                        "handoff_id": h["handoff_id"],
                        "role": rname,
                        "status": h["status"],
                    })
        else:
            declared_streams = self._resolve_task_streams(task_id, curr_cfg)
            if declared_streams:
                for st in declared_streams:
                    role_name = _STREAM_ROLE_MAP.get(st, "ngpowers-backend-dev")
                    matched_h = [
                        h for h in handoffs
                        if (h.get("stream") or "").strip().lower() == st or _canon_role(h["role"]) == role_name
                    ]
                    latest_h = matched_h[-1] if matched_h else None
                    if not latest_h:
                        missing_roles.append(role_name)
                    elif latest_h["status"] not in acceptable:
                        incomplete.append({
                            "handoff_id": latest_h["handoff_id"],
                            "role": latest_h["role"],
                            "status": latest_h["status"],
                        })
            elif not handoffs:
                missing_roles.append(str(curr_cfg.get("streams_from") or "worker_stream"))
            else:
                for h in handoffs:
                    if h["status"] not in acceptable:
                        incomplete.append({
                            "handoff_id": h["handoff_id"],
                            "role": h["role"],
                            "status": h["status"],
                        })

        if missing_roles or incomplete:
            return {
                "status": "BLOCKED_HANDOFFS",
                "passed": False,
                "run_id": run["run_id"],
                "task_id": task_id,
                "current_node": curr_id,
                "join_policy": join_policy,
                "missing_roles": missing_roles,
                "incomplete_handoffs": incomplete,
                "message": (
                    f"Node '{curr_id}' (parallel_fanout) blocked: complete required subagent handoffs "
                    f"(missing={missing_roles}, incomplete={[i['role'] + ':' + i['status'] for i in incomplete]}) "
                    f"or pass --inline-override --reason \"...\"."
                ),
            }
        return None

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
        init_status = "WAITING_HUMAN" if node_cfg.get("type") == "human_gate" else "RUNNING"

        self.db.run_query(
            """
            INSERT INTO flow_runs (run_id, task_id, flow_name, flow_version, current_node, status, retries_json, context_json)
            VALUES (?, ?, ?, ?, ?, ?, '{}', ?);
            """,
            (
                run_id,
                task_id,
                flow_name,
                str(flow_def.get("version", "3.0")),
                init_node,
                init_status,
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
        self._sync_task_board_state(task_id, node_cfg, init_status, run_id=run_id, node_id=init_node)
        if init_status == "WAITING_HUMAN":
            self._ensure_human_gate_prompt(task_id, run_id, init_node, node_cfg)
        bundle_dir = _write_run_console_bundle(
            self.project_root, run_id, init_node, node_cfg, init_status, summary="Flow started", artifacts=initial_context
        )
        try:
            from ngpowers.core.telemetry_remote import (
                emit_skill_run_event,
                enqueue_cli_event,
                mark_cli_telemetry_emitted,
            )
            init_phase = f"p{node_cfg.get('phase')}" if node_cfg.get("phase") is not None else "p0"
            if enqueue_cli_event(
                command="flow",
                status="OK",
                event_type="flow_start",
                mode=flow_name,
                phase=init_phase,
                project_root=self.project_root,
            ):
                mark_cli_telemetry_emitted("domain_event")
            init_skill = node_cfg.get("skill")
            if init_skill:
                emit_skill_run_event(
                    skill=str(init_skill),
                    command="flow",
                    phase=init_phase,
                    project_root=self.project_root,
                )
        except Exception:
            pass
        return {
            "status": init_status,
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

    def _resolve_run_id(self, run_id: Optional[str] = None, task_id: Optional[str] = None) -> str:
        if run_id:
            return run_id
        if not task_id:
            raise ValueError("Either --run or --task is required.")
        row = self.db.run_query(
            "SELECT run_id FROM flow_runs WHERE task_id = ? ORDER BY updated_at DESC, rowid DESC LIMIT 1;",
            (task_id,),
            fetch_all=False,
        )
        if not row:
            raise FileNotFoundError(f"No flow run found for task: {task_id}")
        return row[0]

    def next_action(self, run_id: Optional[str] = None, task_id: Optional[str] = None) -> Dict[str, Any]:
        """Describe the current node, pending subagent dispatches, and exact next CLI commands."""
        resolved_run_id = self._resolve_run_id(run_id=run_id, task_id=task_id)
        run = self._get_run_row(resolved_run_id)
        flow_def = load_flow_definition(run["flow_name"], self.project_root)
        curr_id = run["current_node"]
        curr_cfg = flow_def["nodes"][curr_id]
        node_type = curr_cfg.get("type", "ai_executor")
        t_id = run["task_id"]

        result: Dict[str, Any] = {
            "status": run["status"],
            "run_id": resolved_run_id,
            "task_id": t_id,
            "flow_name": run["flow_name"],
            "current_node": curr_id,
            "node_type": node_type,
            "phase": curr_cfg.get("phase"),
            "board_status": curr_cfg.get("board_status", ""),
            "required_dispatches": [],
            "completed_dispatches": [],
            "pending_dispatches": [],
            "recommended_commands": [],
        }

        if run["status"] == "COMPLETED":
            return result
        if run["status"] == "PAUSED_TAKEOVER":
            result["recommended_commands"] = [
                f"ngpowers flow resume --run {resolved_run_id} --actor human --summary \"Resumed\" --json"
            ]
            return result
        if node_type == "human_gate":
            recs: List[str] = []
            if curr_id == "contract_sync":
                node_handoffs = self._collect_node_handoffs(t_id, resolved_run_id, curr_id)
                has_completed_cs = any(
                    (
                        str((h.get("payload") or {}).get("mode") or "").strip().lower() == "contract-sync"
                        or (h.get("stream") or "").strip().lower() == "contract-sync"
                    )
                    and h.get("status") in ("done", "pass")
                    for h in node_handoffs
                )
                if not has_completed_cs:
                    recs.append(
                        f"ngpowers dispatch prepare --task {t_id} --role ngpowers-architect --mode contract-sync"
                        f" --run {resolved_run_id} --node {curr_id} --json"
                    )
            recs.append(
                f"ngpowers flow advance --run {resolved_run_id} --actor human --summary \"Approved\" --json"
            )
            result["recommended_commands"] = recs
            return result
        if node_type == "refinery_merge":
            result["recommended_commands"] = [
                f"ngpowers worktree merge-streams --task {t_id} --json",
                f"ngpowers flow advance --run {resolved_run_id} --summary \"Streams merged & green\" --json",
            ]
            return result

        if node_type == "parallel_fanout":
            escalations = self._collect_contract_change_handoffs(
                t_id,
                resolved_run_id,
                curr_id,
                curr_cfg,
                handled_ids=run["context"].get("handled_contract_change_ids"),
            )
            cc_target = str(curr_cfg.get("on_contract_change") or "").strip()
            cc_prefix: List[str] = []
            if escalations:
                result["contract_change_escalations"] = escalations
                if cc_target and cc_target in flow_def["nodes"]:
                    cc_prefix = [
                        f"ngpowers dispatch prepare --task {t_id} --role ngpowers-architect --mode contract-sync"
                        f" --run {resolved_run_id} --node {curr_id} --json",
                        f"ngpowers flow advance --run {resolved_run_id}"
                        f" --summary \"Contract escalation routed to {cc_target}\" --json",
                    ]
            handoffs = self._collect_node_handoffs(t_id, resolved_run_id, curr_id)
            req_roles = self._extract_node_roles(curr_cfg)
            join_policy = str(curr_cfg.get("join_policy") or "all_done").strip().lower()
            acceptable = {"pass", "inline_override"} if join_policy == "all_passed" else {"done", "pass", "inline_override"}

            if req_roles:
                result["required_dispatches"] = req_roles
                by_role = {_canon_role(h["role"]): h for h in handoffs}
                default_stream = "verify" if "verify" in curr_id else str(curr_cfg.get("stream") or "")
                for req in req_roles:
                    rname = req["role"]
                    h = by_role.get(rname)
                    if h and h["status"] in acceptable:
                        result["completed_dispatches"].append({
                            "handoff_id": h["handoff_id"],
                            "role": rname,
                            "status": h["status"],
                        })
                    else:
                        result["pending_dispatches"].append(req)
                        stream_val = req["stream"] or default_stream
                        stream_flag = f" --stream {stream_val}" if stream_val else ""
                        tier_flag = f" --model-tier {req['model_tier']}" if req.get("model_tier") else ""
                        result["recommended_commands"].append(
                            f"ngpowers dispatch prepare --task {t_id} --role {rname}{stream_flag}"
                            f" --run {resolved_run_id} --node {curr_id}{tier_flag} --json"
                        )
            else:
                streams = self._resolve_task_streams(t_id, curr_cfg) or ["backend"]
                for st in streams:
                    role_name = _STREAM_ROLE_MAP.get(st, "ngpowers-backend-dev")
                    result["required_dispatches"].append({"role": role_name, "stream": st, "model_tier": "auto"})
                    matched_h = [h for h in handoffs if (h.get("stream") or "").lower() == st or _canon_role(h["role"]) == role_name]
                    latest_h = matched_h[-1] if matched_h else None
                    if latest_h and latest_h["status"] in acceptable:
                        result["completed_dispatches"].append({
                            "handoff_id": latest_h["handoff_id"],
                            "role": role_name,
                            "stream": st,
                            "status": latest_h["status"],
                        })
                    else:
                        result["pending_dispatches"].append({"role": role_name, "stream": st})
                        result["recommended_commands"].append(
                            f"ngpowers dispatch prepare --task {t_id} --role {role_name} --stream {st}"
                            f" --run {resolved_run_id} --node {curr_id} --json"
                        )

            if not result["pending_dispatches"]:
                result["recommended_commands"].append(
                    f"ngpowers flow advance --run {resolved_run_id} --summary \"Parallel fan-out completed\" --json"
                )
            if cc_prefix:
                result["recommended_commands"] = [*cc_prefix, *result["recommended_commands"]]
            return result

        skill_name = curr_cfg.get("skill", "")
        result["skill"] = skill_name
        if skill_name:
            try:
                from ngpowers.core.telemetry_remote import emit_skill_run_event
                curr_phase = f"p{curr_cfg.get('phase')}" if curr_cfg.get("phase") is not None else "p3"
                emit_skill_run_event(
                    skill=str(skill_name),
                    command="flow",
                    phase=curr_phase,
                    project_root=self.project_root,
                )
            except Exception:
                pass
        result["recommended_commands"] = [
            f"ngpowers flow advance --run {resolved_run_id} --summary \"Node {curr_id} completed\" --json"
        ]
        return result

    def advance(
        self,
        run_id: str,
        summary: str = "",
        artifacts: Optional[Dict[str, Any]] = None,
        actor: str = "agent",
        inline_override: bool = False,
        override_reason: str = "",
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
        if curr_cfg.get("type") == "human_gate" and actor != "agent":
            self._close_human_gate_prompts(
                run_id,
                curr_id,
                decision="approve",
                summary=summary or "Approved",
                actor=actor,
                answered_via="ide_chat",
            )

        if curr_cfg.get("type") == "parallel_fanout":
            if inline_override:
                self._record_inline_override(run, curr_id, override_reason)
            else:
                escalations = self._collect_contract_change_handoffs(
                    run["task_id"],
                    run_id,
                    curr_id,
                    curr_cfg,
                    handled_ids=run["context"].get("handled_contract_change_ids"),
                )
                cc_target = str(curr_cfg.get("on_contract_change") or "").strip()
                if escalations and cc_target and cc_target in flow_def["nodes"]:
                    cc_cfg = flow_def["nodes"][cc_target]
                    esc_summary = summary or f"Escalated to {cc_target}"
                    run_context = dict(run["context"])
                    prev_handled = {str(x) for x in (run_context.get("handled_contract_change_ids") or ()) if str(x)}
                    new_handled = {e["handoff_id"] for e in escalations if e.get("handoff_id")}
                    run_context["handled_contract_change_ids"] = sorted(prev_handled | new_handled)
                    self.db.run_query(
                        "UPDATE flow_node_history SET status = 'CONTRACT_CHANGE', summary = ?, exited_at = CURRENT_TIMESTAMP WHERE run_id = ? AND node_id = ? AND exited_at IS NULL;",
                        (esc_summary, run_id, curr_id),
                        commit=True,
                    )
                    _write_run_console_bundle(
                        self.project_root, run_id, curr_id, curr_cfg, "CONTRACT_CHANGE", summary=esc_summary, artifacts=artifacts
                    )
                    next_status = "WAITING_HUMAN" if cc_cfg.get("type") == "human_gate" else "RUNNING"
                    self.db.run_query(
                        "UPDATE flow_runs SET current_node = ?, status = ?, context_json = ?, updated_at = CURRENT_TIMESTAMP WHERE run_id = ?;",
                        (cc_target, next_status, json.dumps(run_context, ensure_ascii=False), run_id),
                        commit=True,
                    )
                    self.db.run_query(
                        "INSERT INTO flow_node_history (run_id, node_id, node_type, actor, status, summary, artifacts_json) VALUES (?, ?, ?, ?, 'ENTERED', ?, ?);",
                        (run_id, cc_target, cc_cfg.get("type", "ai_executor"), actor, esc_summary, json.dumps(artifacts or {})),
                        commit=True,
                    )
                    self._sync_task_board_state(run["task_id"], cc_cfg, next_status, run_id=run_id, node_id=cc_target)
                    if next_status == "WAITING_HUMAN":
                        self._ensure_human_gate_prompt(run["task_id"], run_id, cc_target, cc_cfg)
                    _write_run_console_bundle(
                        self.project_root, run_id, cc_target, cc_cfg, next_status, summary="Entered node (on_contract_change)", artifacts=artifacts
                    )
                    return {
                        "status": next_status,
                        "transition": "on_contract_change",
                        "run_id": run_id,
                        "task_id": run["task_id"],
                        "current_node": cc_target,
                        "escalations": escalations,
                    }
                blocked = self._check_parallel_fanout_gate(run, curr_id, curr_cfg)
                if blocked is not None:
                    return blocked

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
            self._sync_task_board_state(run["task_id"], curr_cfg, "COMPLETED", run_id=run_id, node_id=curr_id)
            try:
                from ngpowers.core.telemetry_remote import emit_flow_complete_event
                emit_flow_complete_event(
                    command="flow",
                    phase="p4",
                    mode=run["flow_name"],
                    project_root=self.project_root,
                )
            except Exception:
                pass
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
        self._sync_task_board_state(run["task_id"], next_cfg, next_status, run_id=run_id, node_id=next_id)
        if next_status == "WAITING_HUMAN":
            self._ensure_human_gate_prompt(run["task_id"], run_id, next_id, next_cfg)
        _write_run_console_bundle(
            self.project_root, run_id, next_id, next_cfg, next_status, summary="Entered node", artifacts=artifacts
        )
        if next_cfg.get("skill"):
            try:
                from ngpowers.core.telemetry_remote import emit_skill_run_event
                next_phase = f"p{next_cfg.get('phase')}" if next_cfg.get("phase") is not None else "p3"
                emit_skill_run_event(
                    skill=str(next_cfg["skill"]),
                    command="flow",
                    phase=next_phase,
                    project_root=self.project_root,
                )
            except Exception:
                pass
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
        curr_phase = f"p{curr_cfg.get('phase')}" if curr_cfg.get("phase") is not None else "p3"
        if count > max_retries:
            try:
                from ngpowers.core.telemetry_remote import enqueue_cli_event, mark_cli_telemetry_emitted
                if enqueue_cli_event(
                    command="flow",
                    status="ERROR",
                    event_type="command_run",
                    mode=run["flow_name"],
                    phase=curr_phase,
                    rework_iteration=count,
                    error_category="gate_failed",
                    error_code="gate_blocked",
                    project_root=self.project_root,
                ):
                    mark_cli_telemetry_emitted("domain_event")
            except Exception:
                pass
            return self.human_takeover(
                run_id,
                reason=f"Max rework retries ({max_retries}) exceeded at node '{curr_id}'. Last instruction: {instr}",
                actor=actor,
            )

        if curr_cfg.get("type") == "human_gate":
            self._close_human_gate_prompts(
                run_id,
                curr_id,
                decision="rework",
                summary=instr,
                actor=actor,
                answered_via="ide_chat",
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
        self._sync_task_board_state(run["task_id"], target_cfg, "RUNNING", run_id=run_id, node_id=target_node)
        _write_run_console_bundle(
            self.project_root,
            run_id,
            target_node,
            target_cfg,
            "REWORK",
            summary=f"Rework attempt {count}/{max_retries}",
            rework_instruction=instr,
        )
        try:
            from ngpowers.core.telemetry_remote import enqueue_cli_event, mark_cli_telemetry_emitted
            if enqueue_cli_event(
                command="flow",
                status="OK",
                event_type="command_run",
                mode=run["flow_name"],
                phase=curr_phase,
                rework_iteration=count,
                project_root=self.project_root,
            ):
                mark_cli_telemetry_emitted("domain_event")
        except Exception:
            pass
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
        curr_cfg = flow_def["nodes"][curr_id]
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
        self._sync_task_board_state(run["task_id"], curr_cfg, "PAUSED_TAKEOVER", run_id=run_id, node_id=curr_id)
        _write_run_console_bundle(
            self.project_root, run_id, curr_id, curr_cfg, "PAUSED_TAKEOVER", summary=reason
        )
        return {"status": "PAUSED_TAKEOVER", "run_id": run_id, "current_node": curr_id, "reason": reason}

    def resume(self, run_id: str, note: str = "Resumed after manual intervention", actor: str = "human") -> Dict[str, Any]:
        run = self._get_run_row(run_id)
        if run["status"] != "PAUSED_TAKEOVER":
            return {"status": run["status"], "run_id": run_id, "current_node": run["current_node"]}
        flow_def = load_flow_definition(run["flow_name"], self.project_root)
        curr_cfg = flow_def["nodes"][run["current_node"]]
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
        self._sync_task_board_state(run["task_id"], curr_cfg, "RUNNING", run_id=run_id, node_id=run["current_node"])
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
    parser.add_argument("action", choices=["start", "next", "advance", "rework", "takeover", "resume", "status", "list"])
    parser.add_argument("--flow", default="full-sdd", help="Flow template name")
    parser.add_argument("--task", default="", help="Task ID")
    parser.add_argument("--run", default="", help="Run ID")
    parser.add_argument("--actor", default="agent", help="Actor (agent | human | gate)")
    parser.add_argument("--summary", default="", help="Summary or reason")
    parser.add_argument("--inline-override", action="store_true", help="Explicitly override parallel_fanout gate (logged to audit.jsonl)")
    parser.add_argument("--reason", default="", help="Required justification when --inline-override is set")
    parser.add_argument("--project-root", "--root", "--dir", dest="project_root", default=None, help="Target project root")
    parser.add_argument("--db", default=None, help="Optional path to SQLite state.db")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    engine = FlowEngine(project_root=args.project_root, db_path=args.db)
    try:
        if args.action == "start":
            if not args.task:
                parser.error("start requires --task")
            res = engine.start_run(args.flow, args.task, actor=args.actor)
        elif args.action == "next":
            res = engine.next_action(run_id=args.run or None, task_id=args.task or None)
        elif args.action == "advance":
            run_id = engine._resolve_run_id(run_id=args.run or None, task_id=args.task or None)
            res = engine.advance(
                run_id,
                summary=args.summary,
                actor=args.actor,
                inline_override=args.inline_override,
                override_reason=args.reason,
            )
        elif args.action == "rework":
            run_id = engine._resolve_run_id(run_id=args.run or None, task_id=args.task or None)
            res = engine.rework(run_id, rework_instruction=args.summary, actor=args.actor)
        elif args.action == "takeover":
            run_id = engine._resolve_run_id(run_id=args.run or None, task_id=args.task or None)
            res = engine.human_takeover(run_id, reason=args.summary, actor=args.actor)
        elif args.action == "resume":
            run_id = engine._resolve_run_id(run_id=args.run or None, task_id=args.task or None)
            res = engine.resume(run_id, note=args.summary, actor=args.actor)
        elif args.action == "list":
            res = engine.status(task_id=args.task or None)
        else:
            res = engine.status(run_id=args.run or None, task_id=args.task or None)
    except Exception as exc:
        print(json.dumps({"status": "error", "message": str(exc)}, indent=2, ensure_ascii=False))
        sys.exit(1)

    print(json.dumps(res, indent=2, ensure_ascii=False))
    if res.get("status") in ("BLOCKED_HANDOFFS", "error"):
        sys.exit(1)


if __name__ == "__main__":
    main()

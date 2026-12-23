#!/usr/bin/env python3
"""Independent Board command dispatcher with whitelist, kill-switch, guardrails, and Checkpoint-and-Resume."""

from __future__ import annotations

import heapq
import inspect
import os
from typing import Any, Callable, Dict, List, Optional, Tuple

from ngpowers.board.drivers import (
    detect_driver_capabilities,
    get_driver,
    stop_active_process,
)
from ngpowers.core.acp_gate import is_kill_switch_active
from ngpowers.core.config import ensure_within_root, get_project_root, load_config
from ngpowers.core.execution_backend import GuardrailsMiddleware
from ngpowers.core.state_db import INACTIVE_TASK_STATUSES, StateDB, resolve_db_path
from ngpowers.core.state_db_board import VALID_BOARD_COMMAND_TYPES

ALLOWED_COMMANDS = frozenset(VALID_BOARD_COMMAND_TYPES)
_MAX_LOG_BYTES = 65536
_RESUME_DRIVER_FACTORY: Optional[Callable[[str], Any]] = None


def set_resume_driver_factory(factory: Optional[Callable[[str], Any]]) -> None:
    """Optional hook (used by tests) to override the driver factory on Checkpoint-and-Resume."""
    global _RESUME_DRIVER_FACTORY
    _RESUME_DRIVER_FACTORY = factory


def _sanitize_args(project_root: str, raw_args: Dict[str, Any]) -> Dict[str, Any]:
    guardrails = GuardrailsMiddleware(project_root)
    cleaned: Dict[str, Any] = dict(raw_args) if isinstance(raw_args, dict) else {}
    for key in ("note", "instruction", "prompt", "summary"):
        if key in cleaned and cleaned[key] is not None:
            cleaned[key] = guardrails.redact_text(guardrails.sanitize_input(str(cleaned[key])))
    return cleaned


def _build_epic_dag_context(db_path: str, epic_id: str) -> str:
    """Build a topologically ordered Epic DAG execution plan from child tasks and depends_on edges."""
    if not epic_id:
        return ""
    try:
        with StateDB(db_path) as db:
            rows = db.run_query(
                """
                SELECT task_id, title, status, wave
                FROM tasks
                WHERE parent_id = ?
                ORDER BY COALESCE(wave, 9999) ASC, task_id ASC;
                """,
                (epic_id,),
                fetch_all=True,
            ) or []
            if not rows:
                return "No child tasks found under this epic."

            children: Dict[str, Dict[str, Any]] = {}
            for r in rows:
                tid = str(r[0])
                children[tid] = {
                    "task_id": tid,
                    "title": str(r[1] or tid),
                    "status": str(r[2] or "planned").lower(),
                    "wave": int(r[3]) if r[3] is not None else 9999,
                }

            child_ids = list(children.keys())
            placeholders = ", ".join("?" for _ in child_ids)
            edge_rows = db.run_query(
                f"""
                SELECT source_id, target_id
                FROM task_relations
                WHERE source_id IN ({placeholders}) AND relation_type = 'depends_on';
                """,
                tuple(child_ids),
                fetch_all=True,
            ) or []

            deps_map: Dict[str, List[str]] = {tid: [] for tid in child_ids}
            ext_dep_ids = set()
            for src, tgt in edge_rows:
                s, t = str(src), str(tgt)
                if s in deps_map and t not in deps_map[s]:
                    deps_map[s].append(t)
                if t not in children:
                    ext_dep_ids.add(t)

            ext_statuses: Dict[str, str] = {}
            if ext_dep_ids:
                for ext_id in sorted(ext_dep_ids):
                    row = db.run_query(
                        "SELECT status FROM tasks WHERE task_id = ?;",
                        (ext_id,),
                        fetch_all=False,
                    )
                    if row:
                        ext_statuses[str(ext_id)] = str(row[0] or "planned").lower()
    except Exception:
        return ""

    # Kahn's topological sort ordered by (wave, task_id)
    indeg: Dict[str, int] = {tid: 0 for tid in children}
    adj: Dict[str, List[str]] = {tid: [] for tid in children}
    for tid, deps in deps_map.items():
        for dep in deps:
            if dep in children:
                indeg[tid] += 1
                adj[dep].append(tid)

    heap: List[Tuple[int, str]] = [
        (children[tid]["wave"], tid) for tid, deg in indeg.items() if deg == 0
    ]
    heapq.heapify(heap)
    ordered: List[str] = []
    while heap:
        _, cur = heapq.heappop(heap)
        ordered.append(cur)
        for nxt in adj[cur]:
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                heapq.heappush(heap, (children[nxt]["wave"], nxt))

    cyclic = sorted(tid for tid in children if tid not in set(ordered))
    ordered.extend(cyclic)

    def _is_done(dep_id: str) -> bool:
        if dep_id in children:
            return children[dep_id]["status"] in INACTIVE_TASK_STATUSES
        return ext_statuses.get(dep_id, "planned") in INACTIVE_TASK_STATUSES

    ready: List[str] = []
    lines: List[str] = [f"### Epic DAG Execution Plan ({len(children)} child tasks)"]
    for tid in ordered:
        ch = children[tid]
        wave_label = f"Wave {ch['wave']}" if ch["wave"] < 9999 else "Wave ?"
        deps = sorted(deps_map.get(tid, []))
        dep_note = f" [depends_on: {', '.join(deps)}]" if deps else ""
        lines.append(f"- [{wave_label}] `{tid}` ({ch['status']}) — {ch['title']}{dep_note}")
        if ch["status"] not in INACTIVE_TASK_STATUSES and all(_is_done(d) for d in deps):
            ready.append(tid)

    if ready:
        lines.append("")
        lines.append(f"**Ready to execute now:** {', '.join(f'`{t}`' for t in ready)}")
    if cyclic:
        lines.append(f"**Warning:** Dependency cycle detected involving: {', '.join(f'`{t}`' for t in cyclic)}")
    return "\n".join(lines)


def _supports_extra_context(dispatch_fn: Callable[..., Any]) -> bool:
    try:
        sig = inspect.signature(dispatch_fn)
    except (TypeError, ValueError):
        return False
    for name, param in sig.parameters.items():
        if name == "extra_context" or param.kind == inspect.Parameter.VAR_KEYWORD:
            return True
    return False


def _fetch_task_info(db_path: str, task_id: str) -> Optional[Dict[str, Any]]:
    if not task_id:
        return None
    try:
        with StateDB(db_path) as db:
            row = db.run_query(
                """
                SELECT task_id, title, status, item_type, spec_path, track,
                       COALESCE(description, ''), COALESCE(constraints_text, ''),
                       COALESCE(acceptance_criteria, ''), COALESCE(owner_role, ''),
                       COALESCE(service_id, ''), COALESCE(backlog_item_id, '')
                FROM tasks WHERE task_id = ? LIMIT 1;
                """,
                (task_id,),
                fetch_all=False,
            )
            if not row:
                return None
            desc_val = row[6] or ""
            cons_val = row[7] or ""
            ac_val = row[8] or ""
            bl_ref = str(row[11] or "").strip()
            if bl_ref and (not desc_val or not cons_val or not ac_val):
                bl_row = db.run_query(
                    """
                    SELECT COALESCE(hypothesis, ''), COALESCE(out_of_scope, ''), COALESCE(target_kpi, '')
                    FROM backlog_items WHERE item_id = ? LIMIT 1;
                    """,
                    (bl_ref,),
                    fetch_all=False,
                )
                if bl_row:
                    if not desc_val:
                        desc_val = bl_row[0] or ""
                    if not cons_val:
                        cons_val = bl_row[1] or ""
                    if not ac_val:
                        ac_val = bl_row[2] or ""
            return {
                "task_id": row[0],
                "title": row[1] or row[0],
                "status": row[2] or "",
                "item_type": row[3] or "task",
                "spec_path": row[4] or "",
                "track": row[5] or "full",
                "description": desc_val,
                "constraints_text": cons_val,
                "acceptance_criteria": ac_val,
                "owner_role": row[9] or "",
                "service_id": row[10] or "",
                "backlog_item_id": bl_ref,
            }
    except Exception:
        return None


def stop_board_command(
    project_root: str,
    cmd_id: str,
    db_path: Optional[str] = None,
) -> Tuple[int, Dict[str, Any]]:
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    with StateDB(resolved_db) as db:
        cmd = db.get_board_command(cmd_id)
        if not cmd:
            return 404, {"error": "NOT_FOUND", "message": f"Board command '{cmd_id}' not found"}
        stopped = stop_active_process(cmd["cmd_id"], pid=cmd.get("pid"))
        updated = db.update_board_command(cmd["cmd_id"], "CANCELLED")
    return 200, {"status": "stopped", "stopped_process": stopped, "command": updated}


def read_command_logs(
    project_root: str,
    cmd_id: str,
    offset: int = 0,
    max_bytes: int = _MAX_LOG_BYTES,
    db_path: Optional[str] = None,
) -> Tuple[int, Dict[str, Any]]:
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    with StateDB(resolved_db) as db:
        cmd = db.get_board_command(cmd_id)
        if not cmd:
            return 404, {"error": "NOT_FOUND", "message": f"Board command '{cmd_id}' not found"}
        log_rel = str(cmd.get("log_path") or "")

    if not log_rel:
        return 200, {
            "cmd_id": cmd["cmd_id"],
            "status": cmd["status"],
            "offset": 0,
            "next_offset": 0,
            "content": "",
            "eof": True,
        }

    try:
        abs_log = ensure_within_root(root, os.path.join(root, log_rel), "board_log")
    except ValueError as exc:
        return 403, {"error": "FORBIDDEN_PATH", "message": str(exc)}

    if not os.path.isfile(abs_log):
        return 200, {
            "cmd_id": cmd["cmd_id"],
            "status": cmd["status"],
            "offset": 0,
            "next_offset": 0,
            "content": "",
            "eof": True,
        }

    start = max(0, int(offset or 0))
    limit = max(1, min(int(max_bytes or _MAX_LOG_BYTES), _MAX_LOG_BYTES))
    size = os.path.getsize(abs_log)
    with open(abs_log, "rb") as f:
        f.seek(min(start, size))
        chunk = f.read(limit)
    next_offset = min(start, size) + len(chunk)
    raw_txt = chunk.decode("utf-8", errors="replace")
    redacted = GuardrailsMiddleware(root).redact_text(raw_txt)
    return 200, {
        "cmd_id": cmd["cmd_id"],
        "status": cmd["status"],
        "offset": start,
        "next_offset": next_offset,
        "content": redacted,
        "eof": next_offset >= size,
    }


def dispatch_board_command(
    project_root: str,
    payload: Dict[str, Any],
    db_path: Optional[str] = None,
    *,
    driver_factory: Optional[Callable[[str], Any]] = None,
) -> Tuple[int, Dict[str, Any]]:
    """Validate whitelist, kill-switch, guardrails, and dispatch a board command."""
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)

    cmd_type = str(payload.get("command_type") or "").strip().lower()
    if cmd_type not in ALLOWED_COMMANDS:
        return 400, {
            "error": "COMMAND_NOT_ALLOWED",
            "command_type": cmd_type,
            "message": f"Command '{cmd_type}' is not in the allowed whitelist.",
        }

    args = _sanitize_args(root, payload.get("args") if isinstance(payload.get("args"), dict) else {})
    task_id = str(payload.get("task_id") or "").strip().upper()

    if cmd_type == "stop_run":
        target_cmd = str(args.get("cmd_id") or payload.get("cmd_id") or "").strip().upper()
        if not target_cmd:
            return 400, {"error": "INVALID_INPUT", "message": "cmd_id is required for stop_run"}
        return stop_board_command(root, target_cmd, db_path=resolved_db)

    # Enforce ACP kill-switch before launching any agent execution
    try:
        ks = is_kill_switch_active(project_root=root, db_path=resolved_db)
    except Exception:
        ks = None
    if ks:
        from ngpowers.board.telemetry import emit_board_event
        emit_board_event(
            "board_dispatch",
            project_root=root,
            status="ERROR",
            phase="p3",
            gate_name="acp_kill_switch",
            gate_outcome="fail",
            error_code="board_kill_switch_active",
            exit_code=1,
            attributes={"command_type": cmd_type},
        )
        return 423, {
            "error": "KILL_SWITCH_ACTIVE",
            "kill_switch": ks,
            "message": f"ACP kill-switch active ({ks.get('scope', 'global')}): {ks.get('reason', '')}",
        }

    cfg = load_config(root) or {}
    wt_cfg = cfg.get("worktrees") if isinstance(cfg.get("worktrees"), dict) else {}
    if cmd_type == "run_full_cycle":
        mode = str(args.get("mode") or payload.get("mode") or "guided").strip().lower()
        if mode not in ("guided", "autopilot"):
            return 400, {"error": "INVALID_MODE", "message": f"Invalid run_full_cycle mode '{mode}'"}
        args["mode"] = mode
        args["worktrees_mandatory"] = bool(wt_cfg.get("mandatory", True))
        args["enforce_phase4"] = True
        args.setdefault("step", 1)

    if cmd_type == "approve_promote":
        if not task_id:
            return 400, {"error": "INVALID_INPUT", "message": "task_id is required for approve_promote"}
        approver = str(args.get("approver") or "board_ui").strip() or "board_ui"
        try:
            if task_id.startswith("BL-"):
                from ngpowers.sdlc.backlog_engine import approve_backlog_item, promote_backlog_item

                approve_backlog_item(task_id, approver=approver, project_root=root, db_path=resolved_db)
                if args.get("promote"):
                    promote_backlog_item(
                        task_id,
                        approver=approver,
                        allow_experiment=bool(args.get("allow_experiment", False)),
                        project_root=root,
                        db_path=resolved_db,
                    )
            else:
                with StateDB(resolved_db) as db:
                    db.transition_task_board_status(
                        task_id,
                        "planned",
                        actor_source="board_ui",
                        payload={"command_type": "approve_promote", "approver": approver},
                    )
        except KeyError as exc:
            return 404, {"error": "NOT_FOUND", "message": str(exc)}
        except ValueError as exc:
            return 400, {"error": "INVALID_INPUT", "message": str(exc)}

        with StateDB(resolved_db) as db:
            cmd = db.enqueue_board_command("approve_promote", task_id=task_id, driver="builtin", args=args)
            cmd = db.update_board_command(cmd["cmd_id"], "SUCCEEDED")
        return 202, {
            "status": "accepted",
            "cmd_id": cmd["cmd_id"],
            "driver": "builtin",
            "dispatch_mode": "autonomous",
            "command": cmd,
            "pickup_cli": "",
        }

    caps = detect_driver_capabilities(root)
    eff_driver_name = str(payload.get("driver") or caps["effective_driver"]).strip().lower()
    if eff_driver_name == "auto":
        eff_driver_name = caps["effective_driver"]

    with StateDB(resolved_db) as db:
        cmd = db.enqueue_board_command(cmd_type, task_id=task_id, driver=eff_driver_name, args=args)

    task_info = _fetch_task_info(resolved_db, task_id)
    extra_context = _build_epic_dag_context(resolved_db, task_id) if (cmd_type == "run_epic_dag" and task_id) else ""
    factory = driver_factory or get_driver
    driver = factory(eff_driver_name)
    dispatch_kwargs: Dict[str, Any] = {"db_path": resolved_db, "task_info": task_info}
    if extra_context and _supports_extra_context(driver.dispatch):
        dispatch_kwargs["extra_context"] = extra_context
    try:
        dispatch_res = driver.dispatch(root, cmd, **dispatch_kwargs)
    except ValueError as exc:
        with StateDB(resolved_db) as db:
            db.update_board_command(cmd["cmd_id"], "FAILED", error_text=str(exc))
        from ngpowers.board.telemetry import emit_board_event
        emit_board_event(
            "board_dispatch",
            project_root=root,
            status="ERROR",
            error_code="board_driver_config_invalid",
            exit_code=1,
            attributes={"command_type": cmd_type, "driver": eff_driver_name},
        )
        return 400, {
            "error": "INVALID_DRIVER_CONFIG",
            "cmd_id": cmd["cmd_id"],
            "message": str(exc),
        }

    with StateDB(resolved_db) as db:
        fresh_cmd = db.get_board_command(cmd["cmd_id"]) or cmd

    from ngpowers.board.telemetry import emit_board_event
    emit_board_event(
        "board_dispatch",
        project_root=root,
        status="OK",
        attributes={
            "command_type": cmd_type,
            "driver": str(dispatch_res.get("driver", eff_driver_name)),
            "dispatch_mode": str(dispatch_res.get("dispatch_mode", "pickup_only")),
        },
    )
    return 202, {
        "status": "accepted",
        "cmd_id": cmd["cmd_id"],
        "driver": dispatch_res.get("driver", eff_driver_name),
        "dispatch_mode": dispatch_res.get("dispatch_mode", "pickup_only"),
        "pickup_cli": dispatch_res.get("pickup_cli", ""),
        "brief_path": dispatch_res.get("brief_path", ""),
        "log_path": dispatch_res.get("log_path", ""),
        "command": fresh_cmd,
    }


def resume_after_prompt_answer(
    project_root: str,
    prompt: Dict[str, Any],
    *,
    flow_result: Optional[Dict[str, Any]] = None,
    db_path: Optional[str] = None,
    driver_factory: Optional[Callable[[str], Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Resume a checkpointed guided run_full_cycle command after its human_gate prompt is answered."""
    task_id = str(prompt.get("task_id") or "").strip().upper()
    if not task_id:
        return None
    answer = prompt.get("answer") if isinstance(prompt.get("answer"), dict) else {}
    decision = str(answer.get("decision") or "approve").strip().lower()
    if decision not in ("", "approve", "approved", "accept", "rework", "reject", "changes_requested"):
        return None

    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)

    with StateDB(resolved_db) as db:
        cmds = db.list_board_commands(task_id=task_id, limit=20)
    checkpoint_cmd = next(
        (
            c
            for c in cmds
            if c.get("command_type") == "run_full_cycle"
            and c.get("status") == "DISPATCHED"
            and c.get("driver") == "cli_runner"
            and str((c.get("args") or {}).get("mode") or "") == "guided"
            and bool((c.get("args") or {}).get("checkpointed", False))
        ),
        None,
    )
    if checkpoint_cmd is None:
        return None

    prev_args = dict(checkpoint_cmd.get("args") or {})
    # Atomically close the checkpoint so subsequent prompt answers cannot duplicate-resume it
    with StateDB(resolved_db) as db:
        db.update_board_command(
            checkpoint_cmd["cmd_id"],
            "SUCCEEDED",
            args={**prev_args, "checkpointed": False, "resumed": True},
        )

    next_step = int(prev_args.get("step") or 1) + 1
    resume_payload = {
        "command_type": "run_full_cycle",
        "task_id": task_id,
        "driver": "cli_runner",
        "args": {
            **prev_args,
            "mode": "guided",
            "checkpointed": False,
            "step": next_step,
            "resume_from_prompt": prompt.get("prompt_id", ""),
            "resume_answer": answer,
            "resumed_from_cmd": checkpoint_cmd.get("cmd_id", ""),
            "flow_status": (flow_result or {}).get("status", ""),
        },
    }
    factory = driver_factory or _RESUME_DRIVER_FACTORY
    code, res = dispatch_board_command(root, resume_payload, db_path=resolved_db, driver_factory=factory)
    return {"http_status": code, **res}


def _handle_get_commands(
    _method: str,
    path: str,
    qs: Dict[str, Any],
    ctx: Dict[str, Any],
) -> Tuple[int, Dict[str, Any]]:
    root = str(ctx.get("project_root") or get_project_root())
    resolved_db = resolve_db_path(ctx.get("db_path"), project_root=root)

    if path.startswith("/api/commands/") and path.endswith("/logs"):
        cmd_id = path[len("/api/commands/"):-len("/logs")].strip("/")
        raw_off = ((qs.get("offset") or ["0"])[0] or "0").strip()
        try:
            offset = int(raw_off)
        except ValueError:
            offset = 0
        raw_max = ((qs.get("max_bytes") or [""])[0] or "").strip()
        try:
            max_bytes = int(raw_max) if raw_max else _MAX_LOG_BYTES
        except ValueError:
            max_bytes = _MAX_LOG_BYTES
        return read_command_logs(root, cmd_id, offset=offset, max_bytes=max_bytes, db_path=resolved_db)

    if path.rstrip("/") == "/api/commands":
        task_id = ((qs.get("task_id") or [""])[0] or "").strip() or None
        status_filter = ((qs.get("status") or [""])[0] or "").strip().upper() or None
        try:
            with StateDB(resolved_db) as db:
                cmds = db.list_board_commands(status=status_filter, task_id=task_id, limit=50)
        except ValueError as exc:
            return 400, {"error": "INVALID_INPUT", "message": str(exc)}
        return 200, {"commands": cmds, "count": len(cmds)}

    return 404, {"error": "NOT_FOUND", "message": f"Unknown commands endpoint: {path}"}


def _handle_post_commands(
    _method: str,
    path: str,
    body: Dict[str, Any],
    ctx: Dict[str, Any],
) -> Tuple[int, Dict[str, Any]]:
    root = str(ctx.get("project_root") or get_project_root())
    resolved_db = resolve_db_path(ctx.get("db_path"), project_root=root)

    if path.startswith("/api/commands/") and path.endswith("/stop"):
        cmd_id = path[len("/api/commands/"):-len("/stop")].strip("/")
        return stop_board_command(root, cmd_id, db_path=resolved_db)

    if path.rstrip("/") == "/api/commands":
        return dispatch_board_command(root, body, db_path=resolved_db)

    return 404, {"error": "NOT_FOUND", "message": f"Unknown commands endpoint: {path}"}


def register_runner_routes() -> None:
    """Register board command orchestration API routes on the local board server."""
    from ngpowers.board.server import register_api_extension

    register_api_extension("GET", "/api/commands", _handle_get_commands)
    register_api_extension("POST", "/api/commands", _handle_post_commands)

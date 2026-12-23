#!/usr/bin/env python3
"""HITL prompt synchronization between Board UI, IDE chat, CLI, and FlowEngine."""

from __future__ import annotations

import os
from typing import Any, Dict, Optional, Tuple

from ngpowers.core.config import get_project_root
from ngpowers.core.state_db import PromptAlreadyAnsweredError, StateDB, resolve_db_path

_APPROVE_DECISIONS = frozenset({"", "approve", "approved", "accept"})
_REWORK_DECISIONS = frozenset({"rework", "reject", "changes_requested"})


def answer_and_sync(
    project_root: str,
    prompt_id: str,
    decision: str = "",
    answers: Optional[Dict[str, Any]] = None,
    comment: str = "",
    via: str = "cli",
    actor: str = "",
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Atomically answer a PENDING human_prompt (first-writer-wins) and synchronize FlowEngine / runner."""
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)

    merged: Dict[str, Any] = dict(answers) if isinstance(answers, dict) else {}
    norm_decision = str(decision or merged.get("decision") or "").strip().lower()
    if norm_decision:
        merged["decision"] = norm_decision
    clean_comment = str(comment if comment != "" else (merged.get("comment") or "")).strip()
    if clean_comment:
        merged["comment"] = clean_comment

    with StateDB(resolved_db) as db:
        updated = db.answer_human_prompt(
            prompt_id,
            answer=merged,
            answered_via=via,
            answered_by=actor,
        )

    flow_result: Optional[Dict[str, Any]] = None
    run_id = str(updated.get("run_id") or "").strip()
    node_id = str(updated.get("node_id") or "").strip()
    prompt_kind = str(updated.get("prompt_kind") or "").strip().lower()

    if run_id and prompt_kind == "gate_approval":
        from ngpowers.sdlc.flow_engine import FlowEngine

        engine = FlowEngine(project_root=root, db_path=resolved_db)
        try:
            run = engine._get_run_row(run_id)
            if run.get("status") == "WAITING_HUMAN" and (not node_id or run.get("current_node") == node_id):
                if norm_decision in _APPROVE_DECISIONS:
                    flow_result = engine.advance(
                        run_id,
                        summary=clean_comment or f"Approved via {via}",
                        actor="human",
                    )
                elif norm_decision in _REWORK_DECISIONS:
                    flow_result = engine.rework(
                        run_id,
                        rework_instruction=clean_comment or f"Rework requested via {via}",
                        actor="human",
                    )
                elif norm_decision == "cancel":
                    flow_result = engine.human_takeover(
                        run_id,
                        reason=clean_comment or f"Cancelled via {via}",
                        actor="human",
                    )
        except FileNotFoundError:
            flow_result = None
        finally:
            engine.close()

    resume_result: Optional[Dict[str, Any]] = None
    try:
        from ngpowers.board.runner import resume_after_prompt_answer

        resume_result = resume_after_prompt_answer(
            root,
            updated,
            flow_result=flow_result,
            db_path=resolved_db,
        )
    except ImportError:
        resume_result = None

    from ngpowers.board.telemetry import emit_board_event
    emit_board_event(
        "board_prompt_answer",
        project_root=root,
        status="OK",
        command="prompt" if str(via or "cli") != "board_ui" else "board",
        attributes={"via": str(via or "cli"), "decision": norm_decision or "approve"},
    )
    return {
        "status": "answered",
        "prompt": updated,
        "flow_result": flow_result,
        "resume_result": resume_result,
    }


def _handle_get_prompts(
    _method: str,
    path: str,
    qs: Dict[str, Any],
    ctx: Dict[str, Any],
) -> Tuple[int, Dict[str, Any]]:
    if path.rstrip("/") != "/api/prompts":
        return 404, {"error": "NOT_FOUND", "message": f"Unknown prompts endpoint: {path}"}

    task_id = ((qs.get("task_id") or [""])[0] or "").strip() or None
    run_id = ((qs.get("run_id") or [""])[0] or "").strip() or None
    raw_status = ((qs.get("status") or ["PENDING"])[0] or "PENDING").strip().upper()
    status_filter = None if raw_status == "ALL" else raw_status

    root = str(ctx.get("project_root") or get_project_root())
    resolved_db = resolve_db_path(ctx.get("db_path"), project_root=root)
    try:
        with StateDB(resolved_db) as db:
            prompts = db.list_human_prompts(task_id=task_id, status=status_filter, run_id=run_id)
    except ValueError as exc:
        return 400, {"error": "INVALID_INPUT", "message": str(exc)}

    return 200, {"prompts": prompts, "count": len(prompts)}


def _handle_post_prompts(
    _method: str,
    path: str,
    body: Dict[str, Any],
    ctx: Dict[str, Any],
) -> Tuple[int, Dict[str, Any]]:
    prefix = "/api/prompts/"
    suffix = "/answer"
    if not (path.startswith(prefix) and path.endswith(suffix)):
        return 404, {"error": "NOT_FOUND", "message": f"Unknown prompts endpoint: {path}"}

    prompt_id = path[len(prefix):-len(suffix)].strip("/")
    if not prompt_id:
        return 400, {"error": "INVALID_INPUT", "message": "prompt_id is required"}

    root = str(ctx.get("project_root") or get_project_root())
    resolved_db = resolve_db_path(ctx.get("db_path"), project_root=root)

    try:
        res = answer_and_sync(
            root,
            prompt_id,
            decision=str(body.get("decision") or ""),
            answers=body.get("answers") if isinstance(body.get("answers"), dict) else None,
            comment=str(body.get("comment") or ""),
            via="board_ui",
            actor=str(body.get("actor") or ""),
            db_path=resolved_db,
        )
    except PromptAlreadyAnsweredError as exc:
        from ngpowers.board.telemetry import emit_board_event
        emit_board_event(
            "board_prompt_answer",
            project_root=root,
            status="ERROR",
            command="board",
            error_code="prompt_already_answered",
            exit_code=4,
            attributes={"via": "board_ui"},
        )
        return 409, {
            "error": "ALREADY_ANSWERED",
            "prompt_id": exc.prompt_id,
            "current_status": exc.status,
            "answered_via": exc.answered_via,
            "answered_at": exc.answered_at,
            "message": str(exc),
        }
    except KeyError as exc:
        return 404, {"error": "NOT_FOUND", "message": str(exc)}
    except ValueError as exc:
        return 400, {"error": "INVALID_INPUT", "message": str(exc)}

    return 200, res


def register_prompt_routes() -> None:
    """Register HITL prompt API routes on the local board server."""
    from ngpowers.board.server import register_api_extension

    register_api_extension("GET", "/api/prompts", _handle_get_prompts)
    register_api_extension("POST", "/api/prompts/", _handle_post_prompts)

#!/usr/bin/env python3
"""Fail-silent, zero-PII SSOT v1 telemetry helpers for the Kanban Board addon."""

from __future__ import annotations

import os
from typing import Any, Dict, Mapping, Optional

from ngpowers.core.config import get_project_root
from ngpowers.core.telemetry import AgentTelemetry
from ngpowers.core.telemetry_remote import (
    CANONICAL_ERROR_CODES,
    emit_gate_event,
    enqueue_cli_event,
)

ALLOWED_BOARD_ACTIONS = frozenset({
    "board_up",
    "board_create_task",
    "board_create_hypothesis",
    "board_move_task",
    "board_bulk_transition",
    "board_prompt_answer",
    "board_dispatch",
    "board_pickup",
    "board_mcp_app_open",
})

ALLOWED_BOARD_GATES = frozenset({
    "pol_prod_001",
    "board_dependencies",
    "acp_kill_switch",
})

_TRUTHY_OPT_OUT = frozenset({"1", "true", "yes", "on"})


def _is_env_disabled(env: Optional[Mapping[str, str]] = None) -> bool:
    eff = os.environ if env is None else env
    return str(eff.get("NGPOWERS_TELEMETRY_DISABLED") or "").strip().lower() in _TRUTHY_OPT_OUT


def emit_board_event(
    action: str,
    *,
    project_root: Optional[str] = None,
    status: str = "OK",
    duration_ms: int = 0,
    phase: Optional[str] = None,
    gate_name: Optional[str] = None,
    gate_outcome: Optional[str] = None,
    error_code: Optional[str] = None,
    exit_code: Optional[int] = None,
    command: str = "board",
    attributes: Optional[Dict[str, Any]] = None,
    env: Optional[Mapping[str, str]] = None,
) -> bool:
    """Emit a local AgentTelemetry span and a wire-compatible zero-PII remote v1 event.

    Strictly fail-silent and never forwards task IDs, titles, filesystem paths,
    hostnames, URLs, prompts, or raw exception messages to remote telemetry.
    """
    try:
        eff_env = os.environ if env is None else env
        if _is_env_disabled(eff_env):
            return False

        norm_action = str(action or "").strip().lower()
        if norm_action not in ALLOWED_BOARD_ACTIONS:
            return False

        norm_cmd = "prompt" if str(command or "").strip().lower() == "prompt" else "board"
        eff_status = "OK" if str(status or "OK").upper() == "OK" else "ERROR"
        eff_duration = max(0, int(duration_ms or 0))
        eff_exit = exit_code if exit_code is not None else (0 if eff_status == "OK" else 1)

        eff_err_code: Optional[str] = None
        eff_err_cat: Optional[str] = None
        if error_code is not None:
            cand = str(error_code).strip().lower()
            if cand in CANONICAL_ERROR_CODES:
                eff_err_code = cand
                eff_err_cat = CANONICAL_ERROR_CODES[cand]
        elif eff_status != "OK":
            eff_err_code = "validation_failed"
            eff_err_cat = CANONICAL_ERROR_CODES[eff_err_code]

        eff_gate = str(gate_name or "").strip().lower() or None
        if eff_gate and eff_gate not in ALLOWED_BOARD_GATES:
            eff_gate = None

        root = os.path.abspath(project_root or get_project_root())

        # Local span (never triggers duplicate remote emission from record_span)
        local_attrs: Dict[str, Any] = {
            "telemetry.event_type": "gate_check" if eff_gate else "command_run",
            "board.action": norm_action,
            "telemetry.exit_code": eff_exit,
        }
        if eff_gate:
            local_attrs["telemetry.gate_name"] = eff_gate
            local_attrs["telemetry.gate_outcome"] = str(gate_outcome or ("pass" if eff_status == "OK" else "fail")).lower()
        if phase:
            local_attrs["telemetry.phase"] = str(phase).lower()
        if eff_err_cat:
            local_attrs["telemetry.error_category"] = eff_err_cat
        if eff_err_code:
            local_attrs["telemetry.error_code"] = eff_err_code
        if isinstance(attributes, dict):
            # Only allow simple scalar metadata locally (no raw prompts/secrets)
            for k, v in attributes.items():
                if isinstance(v, (bool, int, float)) or (isinstance(v, str) and len(v) <= 64):
                    local_attrs[str(k)] = v

        tel = AgentTelemetry(project_root=root, env=dict(eff_env))
        tel.record_span(
            name=f"board.{norm_action}",
            duration_ms=eff_duration,
            status=eff_status,
            attributes=local_attrs,
            emit_remote=False,
        )

        # Remote wire-compatible v1 event (no task_id, no free-text, spawn_worker=False)
        if eff_gate:
            return emit_gate_event(
                gate_name=eff_gate,
                gate_outcome=str(gate_outcome or ("pass" if eff_status == "OK" else "fail")).lower(),
                command=norm_cmd,
                duration_ms=eff_duration,
                phase=phase,
                error_category=eff_err_cat,
                error_code=eff_err_code,
                exit_code=eff_exit,
                project_root=root,
                env=eff_env,
                spawn_worker=False,
            )

        return enqueue_cli_event(
            command=norm_action if norm_cmd == "board" else "prompt",
            status=eff_status,
            duration_ms=eff_duration,
            event_type="command_run",
            project_root=root,
            phase=phase,
            error_category=eff_err_cat,
            error_code=eff_err_code,
            exit_code=eff_exit,
            env=eff_env,
            spawn_worker=False,
        )
    except Exception:
        return False

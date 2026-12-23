#!/usr/bin/env python3
"""Single-source-of-truth (SSOT) preset-aware Kanban workflow FSM for tasks and hypotheses."""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

ALL_COLUMNS: Tuple[str, ...] = (
    "discovery",
    "ready",
    "in_progress",
    "waiting_human",
    "verify",
    "done",
)

CLOSED_HYPOTHESIS_STATUSES = frozenset({
    "promoted",
    "completed",
    "archived",
    "closed",
    "cancelled",
    "rejected",
    "pruned",
})

_BASE_TASK_TRANSITIONS: Dict[str, Tuple[str, ...]] = {
    "discovery": ("ready", "cancelled"),
    "ready": ("in_progress", "discovery", "cancelled"),
    "in_progress": ("verify", "ready", "cancelled"),
    "waiting_human": ("ready", "in_progress", "verify", "discovery", "cancelled"),
    "verify": ("done", "in_progress", "cancelled"),
    "done": ("ready", "done"),
}

_STATUS_TO_COL: Dict[str, str] = {
    "backlog": "discovery",
    "proposed": "discovery",
    "draft": "discovery",
    "approved": "ready",
    "planned": "ready",
    "purpose_done": "ready",
    "design_done": "ready",
    "plan_done": "ready",
    "active": "in_progress",
    "in_progress": "in_progress",
    "code_done": "in_progress",
    "waiting_human": "waiting_human",
    "blocked": "waiting_human",
    "in_review": "verify",
    "verify_done": "verify",
    "completed": "done",
    "merged": "done",
    "archived": "done",
    "closed": "done",
    "cancelled": "done",
}

_HYPOTHESIS_TARGET_ALIASES: Dict[str, str] = {
    "ready": "ready",
    "planned": "ready",
    "approved": "ready",
    "cancelled": "cancelled",
    "canceled": "cancelled",
    "rejected": "cancelled",
    "pruned": "cancelled",
}


def status_to_column_id(status: str) -> str:
    norm = str(status or "planned").strip().lower()
    return _STATUS_TO_COL.get(norm, "ready")


def visible_columns_for_profile(caps: Dict[str, Any]) -> List[str]:
    """Return ordered Kanban column IDs visible in the active preset/profile."""
    subscope = str(caps.get("pdlc_subscope") or "all").strip().lower()
    has_discovery = bool(caps.get("has_discovery", True))
    if subscope == "discovery":
        return ["discovery", "ready", "waiting_human"]
    if not has_discovery or subscope == "delivery":
        return ["ready", "in_progress", "waiting_human", "verify", "done"]
    return list(ALL_COLUMNS)


def build_workflow_policy(caps: Dict[str, Any]) -> Dict[str, Any]:
    """Build JSON-serializable SSOT workflow policy embedded in ui_capabilities."""
    depth = str(caps.get("pdlc_depth") or "standard").strip().lower()
    has_discovery = bool(caps.get("has_discovery", True))
    visible = visible_columns_for_profile(caps)
    vis_set = set(visible)
    allow_direct_done = depth == "lite" and "done" in vis_set

    task_transitions: Dict[str, List[str]] = {}
    for from_col, targets in _BASE_TASK_TRANSITIONS.items():
        if from_col not in vis_set:
            continue
        allowed: List[str] = []
        for tgt in targets:
            if tgt == "cancelled" or tgt in vis_set:
                allowed.append(tgt)
        if from_col == "in_progress" and allow_direct_done and "done" not in allowed:
            allowed.append("done")
        task_transitions[from_col] = allowed

    hyp_targets: List[str] = []
    if has_discovery and "discovery" in vis_set:
        if "ready" in vis_set:
            hyp_targets.append("ready")
        hyp_targets.append("cancelled")

    quick_drop_done_from: List[str] = []
    if "done" in vis_set:
        for col in ("verify", "done"):
            if col in vis_set:
                quick_drop_done_from.append(col)
        if allow_direct_done and "in_progress" in vis_set:
            quick_drop_done_from.append("in_progress")

    quick_drop_cancel_from = [
        col for col in ("discovery", "ready", "in_progress", "waiting_human", "verify") if col in vis_set
    ]

    return {
        "visible_columns": visible,
        "task_transitions": task_transitions,
        "hypothesis_transitions": {"discovery": hyp_targets},
        "allow_direct_done_from_in_progress": allow_direct_done,
        "quick_drop_done_from": quick_drop_done_from,
        "quick_drop_cancel_from": quick_drop_cancel_from,
    }


def validate_task_transition(
    from_status: str,
    to_status: str,
    caps: Dict[str, Any],
) -> Tuple[bool, str, List[str]]:
    """Validate a task transition against the active preset workflow FSM.

    Returns `(ok, reason_code, allowed_targets)`.
    """
    policy = caps.get("workflow") if isinstance(caps.get("workflow"), dict) else build_workflow_policy(caps)
    vis_set = set(policy.get("visible_columns") or visible_columns_for_profile(caps))
    norm_from = str(from_status or "planned").strip().lower()
    norm_to = str(to_status or "").strip().lower()
    from_col = status_to_column_id(norm_from)
    to_col = status_to_column_id(norm_to)

    transitions = policy.get("task_transitions") or {}
    allowed = list(transitions.get(from_col) or [])

    # Explicit cancellation is always allowed from non-done columns
    if norm_to == "cancelled":
        if from_col == "done":
            return True, "ok", allowed
        if "cancelled" in allowed:
            return True, "ok", allowed
        return False, "CANCEL_NOT_ALLOWED", allowed

    # Disallow moving into columns hidden by the active preset
    if to_col not in vis_set:
        return False, "COLUMN_NOT_IN_PROFILE", allowed

    # Allow intra-column status refinement (e.g. completed -> archived, active -> in_progress)
    if from_col == to_col:
        return True, "ok", allowed

    if to_col in allowed:
        return True, "ok", allowed

    return False, "INVALID_WORKFLOW_TRANSITION", allowed


def validate_hypothesis_transition(
    cur_status: str,
    to_target: str,
    caps: Dict[str, Any],
) -> Tuple[bool, str, List[str]]:
    """Validate a backlog hypothesis (`BL-*`) move against the active preset workflow."""
    has_discovery = bool(caps.get("has_discovery", True))
    if not has_discovery:
        return False, "DISCOVERY_DISABLED", []

    policy = caps.get("workflow") if isinstance(caps.get("workflow"), dict) else build_workflow_policy(caps)
    allowed = list((policy.get("hypothesis_transitions") or {}).get("discovery") or [])

    norm_cur = str(cur_status or "proposed").strip().lower()
    if norm_cur in CLOSED_HYPOTHESIS_STATUSES:
        return False, "HYPOTHESIS_CLOSED", []

    norm_tgt = _HYPOTHESIS_TARGET_ALIASES.get(str(to_target or "").strip().lower(), "")
    if not norm_tgt or norm_tgt not in allowed:
        return False, "INVALID_WORKFLOW_TRANSITION", allowed

    return True, "ok", allowed

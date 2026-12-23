#!/usr/bin/env python3
"""Guarded board mutations and allowlisted artifact reader (extracted from snapshot.py)."""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Tuple

from ngpowers.board.snapshot import (
    _safe_query_all,
    build_ui_capabilities,
    column_to_default_status,
    status_to_column,
)
from ngpowers.core.acp_gate import is_kill_switch_active
from ngpowers.core.config import ensure_within_root, get_project_root
from ngpowers.core.state_db import INACTIVE_TASK_STATUSES, StateDB, resolve_db_path

_EXECUTION_STATUSES = frozenset({"active", "in_progress", "code_done"})
_ALLOWED_ROOT_ARTIFACTS = frozenset({"service_spec.md", "frontend_spec.md", "SYSTEM_MAP.md", "README.md"})
_ALLOWED_ARTIFACT_EXTS = frozenset({".md", ".yaml", ".yml", ".json"})
_MAX_ARTIFACT_BYTES = 262_144


def create_board_item(
    project_root: str,
    payload: Dict[str, Any],
    db_path: Optional[str] = None,
) -> Tuple[int, Dict[str, Any]]:
    """Create a hypothesis (backlog_items) or work item (tasks) safely from the board UI."""
    from ngpowers.board.prompt_compiler import (
        derive_title_from_description,
        resolve_board_context_catalog,
    )

    root = os.path.abspath(project_root or get_project_root())
    description = str(payload.get("description") or payload.get("hypothesis") or "").strip()
    title = str(payload.get("title") or "").strip()
    if not title and description:
        title = derive_title_from_description(description)
    if not title:
        return 400, {"error": "INVALID_INPUT", "message": "title or description is required"}

    kind = str(payload.get("kind") or payload.get("item_type") or "task").strip().lower()
    resolved_db = resolve_db_path(db_path, project_root=root)
    catalog = resolve_board_context_catalog(root, db_path=resolved_db)

    if kind == "hypothesis":
        if not catalog.get("has_discovery", True):
            from ngpowers.board.telemetry import emit_board_event
            emit_board_event(
                "board_create_hypothesis",
                project_root=root,
                status="ERROR",
                phase="p-1",
                error_code="board_discovery_disabled",
                exit_code=1,
            )
            return 400, {
                "error": "DISCOVERY_DISABLED",
                "message": "Hypothesis creation is disabled in this profile (Phase -1 discovery is off).",
            }
        from ngpowers.sdlc.backlog_engine import add_backlog_item

        res = add_backlog_item(
            title=title,
            service_id=str(payload.get("service_id") or "").strip(),
            category=str(payload.get("category") or "value").strip(),
            hypothesis=description or title,
            appetite=str(payload.get("appetite") or "S").strip().upper(),
            evidence_refs=[e for e in (payload.get("evidence_refs") or []) if str(e).strip()],
            target_kpi=str(payload.get("acceptance_criteria") or payload.get("target_kpi") or "").strip(),
            out_of_scope=str(payload.get("constraints_text") or payload.get("out_of_scope") or "").strip(),
            project_root=root,
            db_path=resolved_db,
        )
        from ngpowers.board.telemetry import emit_board_event
        emit_board_event("board_create_hypothesis", project_root=root, status="OK", phase="p-1")
        return 201, {"status": "created", "kind": "hypothesis", "item": res}

    if kind not in ("initiative", "epic", "task", "bug", "spike"):
        return 400, {"error": "INVALID_INPUT", "message": f"Unsupported kind '{kind}'"}

    req_role = str(payload.get("owner_role") or payload.get("role") or "").strip().lower()
    allowed_role_ids = {r["id"] for r in catalog["available_roles"]}
    validated_role = req_role if (req_role and req_role != "auto" and req_role in allowed_role_ids) else ""

    default_status = "proposed" if catalog.get("has_discovery", True) else "planned"
    status = column_to_default_status(str(payload.get("status") or default_status)) or default_status
    with StateDB(resolved_db) as db:
        created = db.create_item(
            item_type=kind,
            title=title,
            parent_id=str(payload.get("parent_id") or "").strip(),
            service_id=str(payload.get("service_id") or "").strip(),
            status=status,
            wave=payload.get("wave"),
            accountable_human=str(payload.get("accountable_human") or "").strip(),
            owner_role=validated_role,
            description=description,
            constraints_text=str(payload.get("constraints_text") or "").strip(),
            acceptance_criteria=str(payload.get("acceptance_criteria") or "").strip(),
        )
    from ngpowers.board.telemetry import emit_board_event
    emit_board_event("board_create_task", project_root=root, status="OK", attributes={"item_kind": kind})
    return 201, {"status": "created", "kind": kind, "item": created}


def move_board_task(
    project_root: str,
    task_id: str,
    to_status: str,
    expected_version: Optional[int] = None,
    allow_experiment: bool = False,
    track: str = "",
    db_path: Optional[str] = None,
) -> Tuple[int, Dict[str, Any]]:
    """Validate FSM, POL-PROD-001, dependencies, honest DnD policy, and move task atomically."""
    root = os.path.abspath(project_root or get_project_root())
    norm_to = column_to_default_status(to_status)
    if not norm_to:
        return 400, {"error": "INVALID_STATUS", "message": f"Unknown target status/column '{to_status}'"}

    resolved_db = resolve_db_path(db_path, project_root=root)
    caps = build_ui_capabilities(root, db_path=resolved_db)
    moving_to_exec = norm_to in _EXECUTION_STATUSES

    if moving_to_exec and caps["can_dispatch_autonomous"]:
        ks = is_kill_switch_active(project_root=root, db_path=resolved_db)
        if ks:
            from ngpowers.board.telemetry import emit_board_event
            emit_board_event(
                "board_move_task",
                project_root=root,
                status="ERROR",
                phase="p3",
                gate_name="acp_kill_switch",
                gate_outcome="fail",
                error_code="board_kill_switch_active",
                exit_code=1,
            )
            return 423, {
                "error": "KILL_SWITCH_ACTIVE",
                "kill_switch": ks,
                "message": f"ACP kill-switch active ({ks.get('scope', 'global')}): {ks.get('reason', '')}",
            }

    dispatch_mode = "none"
    command = None
    pickup_cli = ""
    with StateDB(resolved_db) as db:
        db.connect()
        clean_tid = str(task_id or "").strip().upper()
        row = db.conn.execute(
            "SELECT task_id, status, COALESCE(version, 1), backlog_item_id FROM tasks WHERE task_id = ? LIMIT 1;",
            (clean_tid,),
        ).fetchone()
        if not row:
            return 404, {"error": "NOT_FOUND", "message": f"Task '{clean_tid}' not found"}

        cur_status = str(row[1] or "planned").strip().lower()
        from ngpowers.board.workflow import status_to_column_id, validate_task_transition

        wf_ok, wf_reason, allowed_targets = validate_task_transition(cur_status, norm_to, caps)
        if not wf_ok:
            from ngpowers.board.telemetry import emit_board_event
            emit_board_event(
                "board_move_task",
                project_root=root,
                status="ERROR",
                error_code="board_workflow_transition_invalid",
                exit_code=1,
            )
            from_col = status_to_column_id(cur_status)
            to_col = status_to_column_id(norm_to)
            return 422, {
                "error": "INVALID_WORKFLOW_TRANSITION",
                "reason": wf_reason,
                "from_status": cur_status,
                "from_column": from_col,
                "to_status": norm_to,
                "to_column": to_col,
                "allowed_targets": allowed_targets,
                "message": (
                    f"Cannot move task '{clean_tid}' from '{from_col}' ({cur_status}) "
                    f"to '{to_col}' ({norm_to}). Allowed: {', '.join(allowed_targets) or 'none'}."
                ),
            }

        bl_id = str(row[3] or "").strip()
        is_unvalidated = False
        if bl_id:
            bl_row = db.conn.execute(
                "SELECT unvalidated_hypothesis FROM backlog_items WHERE item_id = ? LIMIT 1;",
                (bl_id,),
            ).fetchone()
            if bl_row:
                is_unvalidated = bool(bl_row[0])

        if moving_to_exec and norm_to not in INACTIVE_TASK_STATUSES:
            if is_unvalidated and caps["pdlc_depth"] in ("standard", "strict") and not allow_experiment:
                from ngpowers.board.telemetry import emit_board_event
                emit_board_event(
                    "board_move_task",
                    project_root=root,
                    status="ERROR",
                    phase="p3",
                    gate_name="pol_prod_001",
                    gate_outcome="fail",
                    error_code="board_pol_prod_001_blocked",
                    exit_code=1,
                )
                return 422, {
                    "error": "POL_PROD_001",
                    "code": "POL-PROD-001",
                    "message": (
                        f"Task '{clean_tid}' is linked to an unvalidated hypothesis. "
                        "Confirm allow_experiment=true to proceed."
                    ),
                }

            dep_rows = _safe_query_all(
                db.conn,
                """
                SELECT r.target_id, COALESCE(t.status, 'planned')
                FROM task_relations r
                LEFT JOIN tasks t ON t.task_id = r.target_id
                WHERE r.source_id = ? AND r.relation_type = 'depends_on';
                """,
                (clean_tid,),
            )
            unmet = [
                {"task_id": tid, "status": str(st).lower()}
                for tid, st in dep_rows
                if str(st).lower() not in INACTIVE_TASK_STATUSES
            ]
            if unmet:
                from ngpowers.board.telemetry import emit_board_event
                emit_board_event(
                    "board_move_task",
                    project_root=root,
                    status="ERROR",
                    phase="p3",
                    gate_name="board_dependencies",
                    gate_outcome="fail",
                    error_code="board_dependency_blocked",
                    exit_code=1,
                )
                return 422, {
                    "error": "BLOCKED_DEPENDENCIES",
                    "unmet_deps": unmet,
                    "message": f"Blocked by unfinished dependencies: {', '.join(u['task_id'] for u in unmet)}",
                }

            if not caps["can_dispatch_autonomous"] and caps["dnd_execution_policy"] == "require_autonomous":
                return 422, {
                    "error": "AUTONOMOUS_DRIVER_REQUIRED",
                    "dispatch_mode": "pickup_only",
                    "message": (
                        "Autonomous execution driver is not configured. "
                        "Enable cli_runner/builtin_llm or switch board.dnd_execution_policy to pickup_modal."
                    ),
                }

        try:
            res = db.transition_task_board_status(
                clean_tid,
                norm_to,
                actor_source="board_ui",
                expected_version=int(expected_version) if expected_version is not None else None,
                payload={"allow_experiment": bool(allow_experiment), "track": track or "auto"},
            )
        except ValueError as exc:
            msg = str(exc)
            if "OPTIMISTIC_LOCK_CONFLICT" in msg:
                return 409, {"error": "OPTIMISTIC_LOCK_CONFLICT", "message": msg}
            return 400, {"error": "INVALID_TRANSITION", "message": msg}
        except KeyError as exc:
            return 404, {"error": "NOT_FOUND", "message": str(exc)}

        if moving_to_exec and not caps["can_dispatch_autonomous"]:
            from ngpowers.board.drivers import write_command_brief
            from ngpowers.board.runner import _fetch_task_info

            dispatch_mode = "pickup_only"
            command = db.enqueue_board_command(
                "start_flow",
                task_id=clean_tid,
                driver=str(caps.get("effective_driver") or "ide_pickup"),
                args={"track": track or "auto"},
            )
            task_info = _fetch_task_info(resolved_db, clean_tid)
            brief_rel = write_command_brief(root, command, task_info=task_info, db_path=resolved_db)
            command = db.update_board_command(command["cmd_id"], "PENDING", log_path=brief_rel)
            pickup_cli = f"ngpowers board pickup {command['cmd_id']}"

    if moving_to_exec and caps["can_dispatch_autonomous"]:
        from ngpowers.board.runner import dispatch_board_command

        _dcode, dres = dispatch_board_command(
            root,
            {"command_type": "start_flow", "task_id": clean_tid, "args": {"track": track or "auto"}},
            db_path=resolved_db,
        )
        dispatch_mode = str(dres.get("dispatch_mode") or "autonomous")
        command = dres.get("command")
        pickup_cli = str(dres.get("pickup_cli") or "")

    from ngpowers.board.telemetry import emit_board_event
    emit_board_event(
        "board_move_task",
        project_root=root,
        status="OK",
        attributes={"to_column": status_to_column(norm_to), "dispatch_mode": dispatch_mode},
    )
    return 200, {
        **res,
        "column": status_to_column(norm_to),
        "dispatch_mode": dispatch_mode,
        "command": command,
        "pickup_cli": pickup_cli,
    }


def move_board_hypothesis(
    project_root: str,
    item_id: str,
    to_target: str,
    allow_experiment: bool = False,
    db_path: Optional[str] = None,
) -> Tuple[int, Dict[str, Any]]:
    """Validate preset workflow and POL-PROD-001, then promote or reject a backlog hypothesis (`BL-*`)."""
    from ngpowers.board.workflow import validate_hypothesis_transition
    from ngpowers.sdlc.backlog_engine import (
        approve_backlog_item,
        promote_backlog_item,
        prune_backlog_item,
    )

    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    caps = build_ui_capabilities(root, db_path=resolved_db)
    clean_id = str(item_id or "").strip().upper()

    with StateDB(resolved_db) as db:
        db.connect()
        row = db.conn.execute(
            "SELECT item_id, status, COALESCE(unvalidated_hypothesis, 0), COALESCE(promoted_task_id, '') "
            "FROM backlog_items WHERE item_id = ? LIMIT 1;",
            (clean_id,),
        ).fetchone()
    if not row:
        return 404, {"error": "NOT_FOUND", "message": f"Hypothesis '{clean_id}' not found"}

    cur_status = str(row[1] or "proposed").strip().lower()
    is_unvalidated = bool(row[2])
    raw_tgt = str(to_target or "").strip().lower()

    wf_ok, wf_reason, allowed_targets = validate_hypothesis_transition(cur_status, raw_tgt, caps)
    if not wf_ok:
        from ngpowers.board.telemetry import emit_board_event
        emit_board_event(
            "board_move_task",
            project_root=root,
            status="ERROR",
            phase="p-1",
            error_code="board_workflow_transition_invalid",
            exit_code=1,
        )
        return 422, {
            "error": "INVALID_WORKFLOW_TRANSITION",
            "reason": wf_reason,
            "kind": "hypothesis",
            "item_id": clean_id,
            "from_status": cur_status,
            "from_column": "discovery",
            "to_status": raw_tgt,
            "allowed_targets": allowed_targets,
            "message": (
                f"Cannot move hypothesis '{clean_id}' from 'discovery' ({cur_status}) "
                f"to '{raw_tgt}'. Allowed: {', '.join(allowed_targets) or 'none'}."
            ),
        }

    if raw_tgt in ("cancelled", "canceled", "rejected", "pruned"):
        prune_backlog_item(clean_id, status="rejected", project_root=root, db_path=resolved_db)
        from ngpowers.board.telemetry import emit_board_event
        emit_board_event("board_move_task", project_root=root, status="OK", phase="p-1")
        return 200, {
            "status": "success",
            "kind": "hypothesis",
            "item_id": clean_id,
            "from_status": cur_status,
            "to_status": "rejected",
            "column": "cancelled",
        }

    # Promoting into Ready column (requires POL-PROD-001 evidence check in standard/strict)
    if is_unvalidated and caps["pdlc_depth"] in ("standard", "strict") and not allow_experiment:
        from ngpowers.board.telemetry import emit_board_event
        emit_board_event(
            "board_move_task",
            project_root=root,
            status="ERROR",
            phase="p-1",
            gate_name="pol_prod_001",
            gate_outcome="fail",
            error_code="board_pol_prod_001_blocked",
            exit_code=1,
        )
        return 422, {
            "error": "POL_PROD_001",
            "code": "POL-PROD-001",
            "kind": "hypothesis",
            "item_id": clean_id,
            "message": (
                f"Hypothesis '{clean_id}' is unvalidated. "
                "Confirm allow_experiment=true to promote it to Ready."
            ),
        }

    if cur_status != "approved":
        approve_backlog_item(clean_id, approver="board_ui", project_root=root, db_path=resolved_db)

    prom = promote_backlog_item(
        clean_id,
        approver="board_ui",
        allow_experiment=bool(allow_experiment),
        project_root=root,
        db_path=resolved_db,
    )
    if prom.get("status") == "blocked":
        from ngpowers.board.telemetry import emit_board_event
        emit_board_event(
            "board_move_task",
            project_root=root,
            status="ERROR",
            phase="p-1",
            gate_name="pol_prod_001",
            gate_outcome="fail",
            error_code="board_pol_prod_001_blocked",
            exit_code=1,
        )
        return 422, {
            "error": "POL_PROD_001",
            "code": str(prom.get("policy_id") or "POL-PROD-001"),
            "kind": "hypothesis",
            "item_id": clean_id,
            "message": str(prom.get("reason") or "Evidence gate blocked promotion."),
        }

    promoted_tid = str(prom.get("task_id") or "").strip().upper()
    if promoted_tid:
        with StateDB(resolved_db) as db:
            db.connect()
            t_row = db.conn.execute(
                "SELECT status FROM tasks WHERE task_id = ? LIMIT 1;",
                (promoted_tid,),
            ).fetchone()
            if t_row and str(t_row[0] or "").lower() == "active":
                db.transition_task_board_status(
                    promoted_tid,
                    "planned",
                    actor_source="board_ui",
                    payload={"promoted_from": clean_id},
                )

    from ngpowers.board.telemetry import emit_board_event
    emit_board_event("board_move_task", project_root=root, status="OK", phase="p0")
    return 200, {
        "status": "success",
        "kind": "hypothesis",
        "item_id": clean_id,
        "task_id": promoted_tid,
        "from_status": cur_status,
        "to_status": "planned",
        "column": "ready",
    }


def bulk_transition_board_tasks(
    project_root: str,
    task_ids: List[str],
    to_status: str,
    db_path: Optional[str] = None,
) -> Tuple[int, Dict[str, Any]]:
    """Apply a bulk status revision (completed / archived / cancelled / planned) from the Audit modal."""
    root = os.path.abspath(project_root or get_project_root())
    norm_to = column_to_default_status(to_status)
    if norm_to not in ("completed", "archived", "cancelled", "planned", "proposed"):
        return 400, {
            "error": "INVALID_BULK_STATUS",
            "message": f"Bulk transition supports completed/archived/cancelled/planned/proposed, got '{to_status}'",
        }
    clean_ids = [str(tid).strip().upper() for tid in (task_ids or []) if str(tid).strip()]
    if not clean_ids:
        return 400, {"error": "INVALID_INPUT", "message": "task_ids must be a non-empty list"}

    resolved_db = resolve_db_path(db_path, project_root=root)
    updated: List[str] = []
    errors: List[Dict[str, str]] = []
    with StateDB(resolved_db) as db:
        for tid in clean_ids[:200]:
            try:
                db.transition_task_board_status(
                    tid,
                    norm_to,
                    actor_source="board_ui",
                    payload={"bulk_revision": True},
                )
                updated.append(tid)
            except (KeyError, ValueError) as exc:
                errors.append({"task_id": tid, "error": str(exc)})
    from ngpowers.board.telemetry import emit_board_event

    emit_board_event(
        "board_bulk_transition",
        project_root=root,
        status="OK",
        attributes={"to_status": norm_to, "updated_count": len(updated), "error_count": len(errors)},
    )
    return 200, {"status": "ok", "to_status": norm_to, "updated": updated, "errors": errors}


def read_board_artifact(project_root: str, rel_path: str) -> Tuple[int, Dict[str, Any]]:
    """Safely read allowlisted markdown/yaml/json artifacts inside project_root."""
    root = os.path.abspath(project_root or get_project_root())
    raw_rel = str(rel_path or "").strip().replace("\\", "/").lstrip("/")
    if not raw_rel or ".." in raw_rel.split("/"):
        return 403, {"error": "FORBIDDEN_PATH", "message": "Invalid artifact path"}

    is_allowed_prefix = raw_rel.startswith("docs/") or raw_rel in _ALLOWED_ROOT_ARTIFACTS
    _, ext = os.path.splitext(raw_rel.lower())
    if not is_allowed_prefix or ext not in _ALLOWED_ARTIFACT_EXTS:
        return 403, {"error": "FORBIDDEN_PATH", "message": f"Artifact path '{raw_rel}' is not allowlisted"}

    try:
        abs_target = ensure_within_root(root, os.path.join(root, raw_rel))
    except ValueError as exc:
        return 403, {"error": "FORBIDDEN_PATH", "message": str(exc)}

    if not os.path.isfile(abs_target):
        return 404, {"error": "NOT_FOUND", "message": f"Artifact '{raw_rel}' not found"}

    size_bytes = os.path.getsize(abs_target)
    with open(abs_target, "r", encoding="utf-8", errors="replace") as f:
        content = f.read(_MAX_ARTIFACT_BYTES)
    return 200, {
        "path": raw_rel,
        "content": content,
        "size_bytes": size_bytes,
        "truncated": size_bytes > _MAX_ARTIFACT_BYTES,
    }

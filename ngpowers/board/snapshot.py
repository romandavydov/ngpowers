#!/usr/bin/env python3
"""Snapshot builder, ui_capabilities resolver, audit classifier, and cursor digest."""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from ngpowers.board.snapshot_views import (
    collect_events_summary,
    collect_pslc_summary,
    load_brand_manifest,
    verify_brand_css_integrity,
)
from ngpowers.core.acp_gate import is_kill_switch_active
from ngpowers.core.config import (
    get_board_config,
    get_project_root,
    load_config,
    load_profile,
    resolve_project_language,
)
from ngpowers.core.state_db import INACTIVE_TASK_STATUSES, StateDB, resolve_db_path
from ngpowers.core.state_db_events import VALID_TASK_STATUSES

COLUMN_DEFS: Tuple[Dict[str, Any], ...] = (
    {"id": "discovery", "i18n_key": "col.discovery", "phase_hint": "-1", "statuses": ("backlog", "proposed", "draft")},
    {
        "id": "ready",
        "i18n_key": "col.ready",
        "phase_hint": "0–2",
        "statuses": ("approved", "planned", "purpose_done", "design_done", "plan_done"),
    },
    {"id": "in_progress", "i18n_key": "col.in_progress", "phase_hint": "3", "statuses": ("active", "in_progress", "code_done")},
    {"id": "waiting_human", "i18n_key": "col.waiting_human", "phase_hint": "HITL", "statuses": ("waiting_human", "blocked")},
    {"id": "verify", "i18n_key": "col.verify", "phase_hint": "4", "statuses": ("in_review", "verify_done")},
    {
        "id": "done",
        "i18n_key": "col.done",
        "phase_hint": "✓",
        "statuses": ("completed", "merged", "archived", "closed", "cancelled"),
    },
)

COLUMN_DEFAULT_STATUS: Dict[str, str] = {
    "discovery": "proposed",
    "ready": "planned",
    "in_progress": "in_progress",
    "waiting_human": "waiting_human",
    "verify": "in_review",
    "done": "completed",
}

_STATUS_TO_COLUMN: Dict[str, str] = {
    st: col["id"] for col in COLUMN_DEFS for st in col["statuses"]
}


def status_to_column(status: str) -> str:
    norm = str(status or "planned").strip().lower()
    return _STATUS_TO_COLUMN.get(norm, "ready")


def column_to_default_status(col_or_status: str) -> str:
    norm = str(col_or_status or "").strip().lower()
    if norm in COLUMN_DEFAULT_STATUS:
        return COLUMN_DEFAULT_STATUS[norm]
    if norm in VALID_TASK_STATUSES:
        return norm
    return ""


def _detect_driver_info(project_root: str, board_cfg: Dict[str, Any]) -> Dict[str, Any]:
    from ngpowers.board.drivers import detect_driver_capabilities

    return detect_driver_capabilities(project_root, board_cfg=board_cfg)


def build_ui_capabilities(
    project_root: Optional[str] = None,
    cfg: Optional[Dict[str, Any]] = None,
    profile: Optional[Dict[str, Any]] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Derive profile-adaptive UI flags from .ngpowers/config.yml and profile.yml."""
    root = os.path.abspath(project_root or get_project_root())
    eff_cfg = cfg if isinstance(cfg, dict) else (load_config(root) or {})
    eff_prof = profile if isinstance(profile, dict) else (load_profile(root) or {})
    bcfg = eff_cfg.get("board") if isinstance(eff_cfg.get("board"), dict) else get_board_config(root)

    lifecycle = str(eff_prof.get("lifecycle_scope") or "pdlc").strip().lower()
    if lifecycle not in ("pdlc", "pslc", "e2e"):
        lifecycle = "pdlc"
    subscope = str(eff_prof.get("pdlc_subscope") or "all").strip().lower()
    if subscope not in ("discovery", "delivery", "all"):
        subscope = "all"
    depth = str(eff_prof.get("pdlc_depth") or "standard").strip().lower()
    if depth not in ("lite", "standard", "strict"):
        depth = "standard"
    org_mode = str(eff_prof.get("org_mode") or "small_team").strip().lower()
    addons = sorted({str(a).strip().lower() for a in (eff_prof.get("addons") or []) if str(a).strip()})
    lang = resolve_project_language(root, cfg=eff_cfg)
    dnd_policy = str(bcfg.get("dnd_execution_policy") or "pickup_modal").strip().lower()
    if dnd_policy not in ("pickup_modal", "require_autonomous"):
        dnd_policy = "pickup_modal"

    brand_info = verify_brand_css_integrity()
    driver_info = _detect_driver_info(root, bcfg)
    project_name = str((eff_cfg.get("project") or {}).get("name") or os.path.basename(root) or "NGPowers")
    from ngpowers.board.prompt_compiler import resolve_board_context_catalog
    from ngpowers.board.workflow import build_workflow_policy

    ctx_catalog = resolve_board_context_catalog(root, cfg=eff_cfg, profile=eff_prof, db_path=db_path)

    caps: Dict[str, Any] = {
        "project_name": project_name,
        "lifecycle_scope": lifecycle,
        "pdlc_subscope": subscope,
        "pdlc_depth": depth,
        "org_mode": org_mode,
        "addons": addons,
        "language": lang if lang in ("en", "ru") else "en",
        "has_bridge": lifecycle == "e2e",
        "has_pslc_view": lifecycle in ("pslc", "e2e"),
        "has_events": "events" in addons,
        "has_orr": lifecycle in ("pslc", "e2e") and depth in ("standard", "strict"),
        "has_telemetry_gate": depth == "strict",
        "has_discovery": bool(ctx_catalog.get("has_discovery", True)),
        "available_roles": list(ctx_catalog.get("available_roles") or []),
        "available_services": list(ctx_catalog.get("available_services") or []),
        "can_dispatch_autonomous": bool(driver_info.get("can_dispatch_autonomous", False)),
        "effective_driver": str(driver_info.get("effective_driver") or "ide_pickup"),
        "dnd_execution_policy": dnd_policy,
        "execution_driver": str(bcfg.get("execution_driver") or "auto").strip().lower(),
        "pslc_autonomy": str(eff_prof.get("pslc_autonomy") or "R2").strip().upper(),
        "mcp_app": bool(bcfg.get("mcp_app", False)),
        "brand_css_sha256": str(brand_info.get("sha256") or ""),
        "brand_css_ok": bool(brand_info.get("ok", False)),
    }
    caps["workflow"] = build_workflow_policy(caps)
    return caps


def _compute_age_days(ts_str: str) -> int:
    raw = str(ts_str or "").strip()
    if not raw:
        return 0
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.strptime(raw[:19], fmt).replace(tzinfo=timezone.utc)
            delta = datetime.now(timezone.utc) - dt
            return max(0, int(delta.total_seconds() // 86400))
        except ValueError:
            continue
    return 0


def _classify_stale_reason(status: str, title: str, task_id: str, age_days: int) -> str:
    st = str(status or "").strip().lower()
    if st in INACTIVE_TASK_STATUSES:
        return ""
    if st == "verify_done":
        return "unarchived_verify"
    if st == "in_review" and age_days >= 7:
        return "unarchived_verify"
    if st in ("in_progress", "active", "code_done") and age_days >= 7:
        return "stale_in_progress"
    if st in ("waiting_human", "blocked") and age_days >= 5:
        return "stale_waiting"
    if st in ("plan_done", "planned") and age_days >= 14:
        return "stale_ready"
    clean_title = str(title or "").strip()
    if not clean_title or clean_title == task_id:
        return "empty_title"
    return ""


def _build_config_overview(cfg: Dict[str, Any], prof: Dict[str, Any], bcfg: Dict[str, Any]) -> Dict[str, Any]:
    gov = cfg.get("governance") if isinstance(cfg.get("governance"), dict) else {}
    wt = cfg.get("worktrees") if isinstance(cfg.get("worktrees"), dict) else {}
    tel = cfg.get("telemetry") if isinstance(cfg.get("telemetry"), dict) else {}
    return {
        "profile": {
            "lifecycle_scope": str(prof.get("lifecycle_scope") or "pdlc"),
            "pdlc_subscope": str(prof.get("pdlc_subscope") or "all"),
            "pdlc_depth": str(prof.get("pdlc_depth") or "standard"),
            "org_mode": str(prof.get("org_mode") or "small_team"),
            "pslc_autonomy": str(prof.get("pslc_autonomy") or "R2"),
            "mcp_mode": str(prof.get("mcp_mode") or "off"),
            "agent_roster": str(prof.get("agent_roster") or "lean"),
            "include_admin_skills": bool(prof.get("include_admin_skills", False)),
            "stacks": list(prof.get("stacks") or []),
            "addons": list(prof.get("addons") or []),
            "ides": list(prof.get("ides") or []),
            "language": str(prof.get("language") or "en"),
        },
        "board": {
            "host": str(bcfg.get("host") or "127.0.0.1"),
            "port": int(bcfg.get("port") or 27420),
            "port_fallback": bool(bcfg.get("port_fallback", True)),
            "launch_mode": str(bcfg.get("launch_mode") or "on_demand"),
            "execution_driver": str(bcfg.get("execution_driver") or "auto"),
            "dnd_execution_policy": str(bcfg.get("dnd_execution_policy") or "pickup_modal"),
            "mcp_app": bool(bcfg.get("mcp_app", False)),
        },
        "governance": {
            "fail_mode": str(gov.get("fail_mode") or "closed"),
            "require_human_spec_approval": bool(gov.get("require_human_spec_approval", True)),
        },
        "worktrees": {
            "mandatory": bool(wt.get("mandatory", True)),
        },
        "telemetry": {
            "mandatory": bool(tel.get("mandatory", False)),
        },
    }


def _safe_query_all(conn: sqlite3.Connection, sql: str, params: Tuple[Any, ...] = ()) -> List[tuple]:
    try:
        return conn.execute(sql, params).fetchall()
    except sqlite3.Error:
        return []


def _safe_scalar(conn: sqlite3.Connection, sql: str, params: Tuple[Any, ...] = (), default: Any = 0) -> Any:
    try:
        row = conn.execute(sql, params).fetchone()
        return row[0] if row and row[0] is not None else default
    except sqlite3.Error:
        return default


_BOARD_CURSOR_TABLE_QUERIES: Tuple[Tuple[str, str], ...] = (
    ("SELECT COUNT(*) FROM tasks;", "SELECT COALESCE(MAX(updated_at), '') FROM tasks;"),
    ("SELECT COUNT(*) FROM backlog_items;", "SELECT COALESCE(MAX(updated_at), '') FROM backlog_items;"),
    ("SELECT COUNT(*) FROM human_prompts;", "SELECT COALESCE(MAX(created_at), '') FROM human_prompts;"),
    ("SELECT COUNT(*) FROM board_commands;", "SELECT COALESCE(MAX(updated_at), '') FROM board_commands;"),
    ("SELECT COUNT(*) FROM flow_runs;", "SELECT COALESCE(MAX(updated_at), '') FROM flow_runs;"),
    ("SELECT COUNT(*) FROM handoffs;", "SELECT COALESCE(MAX(created_at), '') FROM handoffs;"),
)


def compute_board_cursor(project_root: Optional[str] = None, db_path: Optional[str] = None) -> str:
    """Fast WAL cursor string across board-visible tables for SSE delta detection."""
    root = os.path.abspath(project_root or get_project_root())
    resolved = resolve_db_path(db_path, project_root=root)
    if not os.path.isfile(resolved):
        return "empty"
    parts: List[str] = []
    conn = sqlite3.connect(resolved, timeout=2.0)
    try:
        parts.append(str(_safe_scalar(conn, "SELECT COALESCE(MAX(id), 0) FROM task_events;", default=0)))
        for count_sql, max_ts_sql in _BOARD_CURSOR_TABLE_QUERIES:
            cnt = _safe_scalar(conn, count_sql, default=0)
            upd = _safe_scalar(conn, max_ts_sql, default="")
            parts.append(f"{cnt}:{upd}")
        prompt_ans = _safe_scalar(conn, "SELECT COUNT(*) FROM human_prompts WHERE status = 'PENDING';", default=0)
        cmd_digest = _safe_scalar(
            conn,
            "SELECT COALESCE(GROUP_CONCAT(cmd_id || ':' || status, ','), '') "
            "FROM (SELECT cmd_id, status FROM board_commands ORDER BY updated_at DESC, rowid DESC LIMIT 20);",
            default="",
        )
        prm_digest = _safe_scalar(
            conn,
            "SELECT COALESCE(GROUP_CONCAT(prompt_id || ':' || status, ','), '') "
            "FROM (SELECT prompt_id, status FROM human_prompts ORDER BY created_at DESC, rowid DESC LIMIT 20);",
            default="",
        )
        ks_digest = _safe_scalar(
            conn,
            "SELECT COALESCE(GROUP_CONCAT(scope || ':' || revoked || ':' || COALESCE(updated_at, ''), ','), '') "
            "FROM acp_kill_switch WHERE revoked = 1;",
            default="",
        )
        parts.append(f"pp{prompt_ans}|{cmd_digest}|{prm_digest}|ks:{ks_digest}")
        return "|".join(parts)
    except sqlite3.Error:
        return "err"
    finally:
        conn.close()


def collect_board_snapshot(project_root: Optional[str] = None, db_path: Optional[str] = None) -> Dict[str, Any]:
    """Collect full read-only board snapshot for HTTP API and SSE stream."""
    root = os.path.abspath(project_root or get_project_root())
    cfg = load_config(root) or {}
    prof = load_profile(root) or {}
    resolved_db = resolve_db_path(db_path, project_root=root)
    caps = build_ui_capabilities(root, cfg=cfg, profile=prof, db_path=resolved_db)

    tasks: List[Dict[str, Any]] = []
    backlog_items: List[Dict[str, Any]] = []
    relations: List[Dict[str, Any]] = []
    recent_events: List[Dict[str, Any]] = []
    pslc_summary: Optional[Dict[str, Any]] = None
    events_summary: Optional[Dict[str, Any]] = None
    audit_items: List[Dict[str, Any]] = []
    audit_counts: Dict[str, int] = {
        "stale_in_progress": 0,
        "unarchived_verify": 0,
        "stale_waiting": 0,
        "stale_ready": 0,
        "empty_title": 0,
    }

    if os.path.isfile(resolved_db):
        with StateDB(resolved_db) as db:
            db.connect()
            conn = db.conn
            bl_rows = _safe_query_all(
                conn,
                """
                SELECT item_id, title, category, hypothesis, appetite, evidence_count,
                       unvalidated_hypothesis, rice_score, wsjf_score, composite_score,
                       quadrant, status, promoted_task_id, service_id, updated_at,
                       COALESCE(target_kpi, ''), COALESCE(out_of_scope, '')
                FROM backlog_items
                ORDER BY composite_score DESC, updated_at DESC
                LIMIT 200;
                """,
            )
            bl_by_id: Dict[str, Dict[str, Any]] = {}
            for r in bl_rows:
                item = {
                    "item_id": r[0],
                    "title": r[1] or r[0],
                    "category": r[2] or "value",
                    "hypothesis": r[3] or "",
                    "appetite": r[4] or "S",
                    "evidence_count": int(r[5] or 0),
                    "unvalidated_hypothesis": bool(r[6]),
                    "rice_score": float(r[7] or 0.0),
                    "wsjf_score": float(r[8] or 0.0),
                    "composite_score": float(r[9] or 0.0),
                    "quadrant": r[10] or "fill_in",
                    "status": str(r[11] or "proposed").lower(),
                    "promoted_task_id": r[12] or "",
                    "service_id": r[13] or "",
                    "updated_at": r[14] or "",
                    "target_kpi": r[15] or "",
                    "out_of_scope": r[16] or "",
                }
                backlog_items.append(item)
                bl_by_id[item["item_id"]] = item

            rel_rows = _safe_query_all(
                conn,
                "SELECT source_id, target_id, relation_type FROM task_relations LIMIT 500;",
            )
            deps_map: Dict[str, List[str]] = {}
            blocks_map: Dict[str, List[str]] = {}
            for src, tgt, rtype in rel_rows:
                relations.append({"source_id": src, "target_id": tgt, "relation_type": rtype})
                if rtype in ("depends_on", "blocks"):
                    deps_map.setdefault(src, []).append(tgt)
                    blocks_map.setdefault(tgt, []).append(src)

            flow_map: Dict[str, Dict[str, Any]] = {}
            for r in _safe_query_all(
                conn,
                """
                SELECT task_id, run_id, flow_name, current_node, status, updated_at
                FROM flow_runs ORDER BY updated_at DESC, rowid DESC LIMIT 200;
                """,
            ):
                if r[0] and r[0] not in flow_map:
                    flow_map[r[0]] = {
                        "run_id": r[1],
                        "flow_name": r[2],
                        "current_node": r[3],
                        "status": r[4],
                        "updated_at": r[5] or "",
                    }

            handoffs_map: Dict[str, List[Dict[str, Any]]] = {}
            for r in _safe_query_all(
                conn,
                "SELECT task_id, handoff_id, role, stream, status FROM handoffs ORDER BY rowid DESC LIMIT 300;",
            ):
                handoffs_map.setdefault(r[0], []).append(
                    {"handoff_id": r[1], "role": r[2] or "", "stream": r[3] or "", "status": r[4] or ""}
                )

            wt_map: Dict[str, List[Dict[str, Any]]] = {}
            for r in _safe_query_all(
                conn,
                "SELECT task_id, branch_name, stream, status FROM task_worktrees WHERE status = 'active';",
            ):
                wt_map.setdefault(r[0], []).append({"branch_name": r[1], "stream": r[2] or "", "status": r[3]})

            prompt_counts: Dict[str, int] = {}
            for tid, cnt in _safe_query_all(
                conn,
                "SELECT task_id, COUNT(*) FROM human_prompts WHERE status = 'PENDING' GROUP BY task_id;",
            ):
                prompt_counts[tid] = int(cnt or 0)

            cmd_map: Dict[str, Dict[str, Any]] = {}
            for r in _safe_query_all(
                conn,
                """
                SELECT task_id, cmd_id, command_type, driver, status, updated_at, COALESCE(log_path, '')
                FROM board_commands WHERE task_id != '' ORDER BY updated_at DESC, rowid DESC LIMIT 200;
                """,
            ):
                if r[0] not in cmd_map:
                    cmd_map[r[0]] = {
                        "cmd_id": r[1],
                        "command_type": r[2],
                        "driver": r[3],
                        "status": r[4],
                        "updated_at": r[5] or "",
                        "log_path": r[6] or "",
                    }

            for item in backlog_items:
                item["age_days"] = _compute_age_days(item["updated_at"])
                item["last_command"] = cmd_map.get(item["item_id"])

            task_rows = _safe_query_all(
                conn,
                """
                SELECT task_id, branch_name, current_phase, status, track, accountable_human,
                       owner_role, item_type, parent_id, title, service_id, external_key,
                       wave, spec_path, backlog_item_id, completed_tasks, total_tasks,
                       COALESCE(version, 1), updated_at,
                       COALESCE(description, ''), COALESCE(constraints_text, ''), COALESCE(acceptance_criteria, '')
                FROM tasks
                ORDER BY
                    CASE WHEN LOWER(COALESCE(status,'active')) IN ('completed','archived','closed','merged','cancelled') THEN 1 ELSE 0 END ASC,
                    updated_at DESC,
                    COALESCE(wave, 999) ASC
                LIMIT 400;
                """,
            )
            child_stats: Dict[str, Dict[str, int]] = {}
            for r in task_rows:
                parent_id = r[8] or ""
                st = str(r[3] or "active").lower()
                if parent_id:
                    cs = child_stats.setdefault(parent_id, {"total": 0, "done": 0})
                    cs["total"] += 1
                    if st in INACTIVE_TASK_STATUSES:
                        cs["done"] += 1

            for r in task_rows:
                tid = r[0]
                st = str(r[3] or "active").lower()
                raw_title = r[9] or ""
                updated_at = r[18] or ""
                age_days = _compute_age_days(updated_at)
                stale_reason = _classify_stale_reason(st, raw_title, tid, age_days)
                col_id = status_to_column(st)
                if stale_reason:
                    audit_counts[stale_reason] = audit_counts.get(stale_reason, 0) + 1
                    audit_items.append(
                        {
                            "task_id": tid,
                            "title": raw_title or tid,
                            "status": st,
                            "column": col_id,
                            "age_days": age_days,
                            "stale_reason": stale_reason,
                            "updated_at": updated_at,
                        }
                    )
                bl_id = r[14] or ""
                bl_obj = bl_by_id.get(bl_id)
                desc_val = r[19] or (bl_obj["hypothesis"] if bl_obj else "")
                cons_val = r[20] or (bl_obj["out_of_scope"] if bl_obj else "")
                ac_val = r[21] or (bl_obj["target_kpi"] if bl_obj else "")
                cs = child_stats.get(tid, {"total": 0, "done": 0})
                tasks.append(
                    {
                        "task_id": tid,
                        "branch_name": r[1] or "",
                        "current_phase": int(r[2] or 0),
                        "status": st,
                        "column": col_id,
                        "track": r[4] or "full",
                        "accountable_human": r[5] or "",
                        "owner_role": r[6] or "",
                        "item_type": str(r[7] or "task").lower(),
                        "parent_id": r[8] or "",
                        "title": raw_title or tid,
                        "description": desc_val,
                        "constraints_text": cons_val,
                        "acceptance_criteria": ac_val,
                        "service_id": r[10] or "",
                        "external_key": r[11] or "",
                        "wave": r[12],
                        "spec_path": r[13] or "",
                        "backlog_item_id": bl_id,
                        "completed_tasks": int(r[15] or 0),
                        "total_tasks": int(r[16] or 0),
                        "children_total": cs["total"],
                        "children_done": cs["done"],
                        "version": int(r[17] or 1),
                        "updated_at": updated_at,
                        "age_days": age_days,
                        "stale_reason": stale_reason,
                        "is_stale": bool(stale_reason),
                        "unvalidated_hypothesis": bool(bl_obj["unvalidated_hypothesis"]) if bl_obj else False,
                        "depends_on": deps_map.get(tid, []),
                        "blocks": blocks_map.get(tid, []),
                        "flow_run": flow_map.get(tid),
                        "handoffs": handoffs_map.get(tid, [])[:5],
                        "worktrees": wt_map.get(tid, []),
                        "pending_prompts": prompt_counts.get(tid, 0),
                        "last_command": cmd_map.get(tid),
                    }
                )

            for r in _safe_query_all(
                conn,
                """
                SELECT id, task_id, actor_source, from_status, to_status, created_at
                FROM task_events ORDER BY id DESC LIMIT 40;
                """,
            ):
                recent_events.append(
                    {
                        "id": int(r[0]),
                        "task_id": r[1],
                        "actor_source": r[2],
                        "from_status": r[3] or "",
                        "to_status": r[4],
                        "created_at": r[5] or "",
                    }
                )

            if caps["has_pslc_view"]:
                pslc_summary = collect_pslc_summary(
                    conn,
                    caps["pslc_autonomy"],
                    query_all=_safe_query_all,
                    scalar=_safe_scalar,
                )

            if caps["has_events"]:
                events_summary = collect_events_summary(
                    conn,
                    query_all=_safe_query_all,
                    scalar=_safe_scalar,
                )

    kill_switch = None
    try:
        kill_switch = is_kill_switch_active(project_root=root, db_path=resolved_db)
    except Exception:
        kill_switch = None

    bcfg = cfg.get("board") if isinstance(cfg.get("board"), dict) else get_board_config(root)
    audit_summary = {
        "total_flagged": len(audit_items),
        **audit_counts,
        "items": audit_items[:150],
    }

    return {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "cursor": compute_board_cursor(root, db_path=resolved_db),
        "ui_capabilities": caps,
        "config_overview": _build_config_overview(cfg, prof, bcfg),
        "audit_summary": audit_summary,
        "columns": [
            {"id": c["id"], "i18n_key": c["i18n_key"], "phase_hint": c["phase_hint"], "statuses": list(c["statuses"])}
            for c in COLUMN_DEFS
        ],
        "tasks": tasks,
        "epics": [t for t in tasks if t["item_type"] == "epic"],
        "backlog_items": backlog_items,
        "relations": relations,
        "recent_events": recent_events,
        "pslc_summary": pslc_summary,
        "events_summary": events_summary,
        "kill_switch": kill_switch,
    }


_MUTATION_REEXPORTS = (
    "bulk_transition_board_tasks",
    "create_board_item",
    "move_board_hypothesis",
    "move_board_task",
    "read_board_artifact",
)


def __getattr__(name: str) -> Any:
    """Lazy backward-compatible re-exports from ngpowers.board.mutations (avoids circular imports)."""
    if name in _MUTATION_REEXPORTS:
        from ngpowers.board import mutations as _mutations

        return getattr(_mutations, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

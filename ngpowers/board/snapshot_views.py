#!/usr/bin/env python3
"""Brand manifest verification and secondary view collectors for board snapshots."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from typing import Any, Callable, Dict, List, Optional, Tuple

from ngpowers.core.config import get_framework_root

QueryAllFn = Callable[[sqlite3.Connection, str, Tuple[Any, ...]], List[tuple]]
ScalarFn = Callable[[sqlite3.Connection, str, Tuple[Any, ...], Any], Any]


def _default_query_all(conn: sqlite3.Connection, sql: str, params: Tuple[Any, ...] = ()) -> List[tuple]:
    try:
        return conn.execute(sql, params).fetchall()
    except sqlite3.Error:
        return []


def _default_scalar(conn: sqlite3.Connection, sql: str, params: Tuple[Any, ...] = (), default: Any = 0) -> Any:
    try:
        row = conn.execute(sql, params).fetchone()
        return row[0] if row and row[0] is not None else default
    except sqlite3.Error:
        return default


def load_brand_manifest(framework_root: Optional[str] = None) -> Dict[str, Any]:
    fw_root = framework_root or get_framework_root()
    manifest_path = os.path.join(fw_root, "templates", "board", "assets", "brand.manifest.json")
    if not os.path.isfile(manifest_path):
        return {}
    try:
        with open(manifest_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def verify_brand_css_integrity(framework_root: Optional[str] = None) -> Dict[str, Any]:
    """Verify vendored brand.css matches brand.manifest.json SHA-256 and byte length."""
    fw_root = framework_root or get_framework_root()
    assets_dir = os.path.join(fw_root, "templates", "board", "assets")
    manifest = load_brand_manifest(fw_root)
    css_path = os.path.join(assets_dir, "brand.css")
    if not manifest or not os.path.isfile(css_path):
        return {"ok": False, "reason": "missing_manifest_or_css", "sha256": ""}
    ver = str(manifest.get("latest") or "")
    entry = (manifest.get("versions") or {}).get(ver) or {}
    expected_sha = str(entry.get("sha256") or "")
    expected_bytes = int(entry.get("bytes") or 0)
    with open(css_path, "rb") as f:
        raw = f.read()
    actual_sha = hashlib.sha256(raw).hexdigest()
    ok = bool(expected_sha) and actual_sha == expected_sha and (expected_bytes <= 0 or len(raw) == expected_bytes)
    return {
        "ok": ok,
        "version": ver,
        "sha256": actual_sha,
        "expected_sha256": expected_sha,
        "bytes": len(raw),
    }


def collect_pslc_summary(
    conn: sqlite3.Connection,
    pslc_autonomy: str,
    *,
    query_all: Optional[QueryAllFn] = None,
    scalar: Optional[ScalarFn] = None,
) -> Dict[str, Any]:
    """Collect PSLC services, change passports, incidents, and feedback summary."""
    q_all = query_all or _default_query_all
    q_scalar = scalar or _default_scalar
    services_list = [
        {
            "service_id": s[0],
            "owner": s[1] or "",
            "criticality": s[2] or "medium",
            "lifecycle_stage": s[3] or "incubating",
            "tier": s[4] or "tier2_standard",
            "orr_status": s[5] or "pending",
            "orr_score": int(s[6] or 0),
        }
        for s in q_all(
            conn,
            """
            SELECT service_id, owner, criticality, lifecycle_stage, tier, orr_status, orr_score
            FROM service_catalog ORDER BY orr_score ASC, service_id ASC LIMIT 30;
            """,
            (),
        )
    ]
    recent_passports = [
        {
            "passport_id": p[0],
            "task_id": p[1] or "",
            "service_id": p[2] or "",
            "commit_sha": p[3] or "",
            "delta_spec_path": p[4] or "",
            "created_at": p[5] or "",
        }
        for p in q_all(
            conn,
            """
            SELECT passport_id, task_id, service_id, commit_sha, delta_spec_path, created_at
            FROM change_passports ORDER BY created_at DESC LIMIT 30;
            """,
            (),
        )
    ]
    incidents_list = [
        {
            "incident_id": i[0],
            "service_id": i[1] or "",
            "severity": i[2] or "high",
            "status": i[3] or "open",
            "title": i[4] or i[0],
            "root_cause": i[5] or "",
            "env": i[6] or "prod",
            "created_at": i[7] or "",
        }
        for i in q_all(
            conn,
            """
            SELECT incident_id, service_id, severity, status, title, root_cause, env, created_at
            FROM incidents ORDER BY created_at DESC LIMIT 30;
            """,
            (),
        )
    ]
    feedback_list = [
        {
            "event_id": f[0],
            "service_id": f[1] or "",
            "category": f[2] or "",
            "summary": f[3] or "",
            "status": f[4] or "open",
            "created_at": f[5] or "",
        }
        for f in q_all(
            conn,
            """
            SELECT event_id, service_id, category, summary, status, created_at
            FROM ops_feedback_events ORDER BY created_at DESC LIMIT 30;
            """,
            (),
        )
    ]
    return {
        "pslc_autonomy": pslc_autonomy,
        "open_incidents": int(
            q_scalar(
                conn,
                "SELECT COUNT(*) FROM incidents WHERE LOWER(COALESCE(status,'')) NOT IN ('resolved','closed');",
                (),
                0,
            )
        ),
        "change_passports": int(q_scalar(conn, "SELECT COUNT(*) FROM change_passports;", (), 0)),
        "ops_feedback_events": int(q_scalar(conn, "SELECT COUNT(*) FROM ops_feedback_events;", (), 0)),
        "services": int(q_scalar(conn, "SELECT COUNT(*) FROM service_catalog;", (), 0)),
        "services_list": services_list,
        "recent_passports": recent_passports,
        "incidents_list": incidents_list,
        "feedback_list": feedback_list,
    }


def collect_events_summary(
    conn: sqlite3.Connection,
    *,
    query_all: Optional[QueryAllFn] = None,
    scalar: Optional[ScalarFn] = None,
) -> Dict[str, Any]:
    """Collect events addon error groups and pending agent proposals summary."""
    q_all = query_all or _default_query_all
    q_scalar = scalar or _default_scalar
    top_groups = [
        {
            "group_id": g[0],
            "service_id": g[1] or "",
            "severity": g[2] or "error",
            "status": g[3] or "NEW",
            "title": g[4] or g[0],
            "occurrence_count": int(g[5] or 0),
        }
        for g in q_all(
            conn,
            """
            SELECT group_id, service_id, severity, status, title, occurrence_count
            FROM error_groups ORDER BY updated_at DESC LIMIT 20;
            """,
            (),
        )
    ]
    return {
        "group_count": int(q_scalar(conn, "SELECT COUNT(*) FROM error_groups;", (), 0)),
        "pending_proposals": int(
            q_scalar(conn, "SELECT COUNT(*) FROM agent_proposals WHERE status = 'PENDING';", (), 0)
        ),
        "top_groups": top_groups,
    }

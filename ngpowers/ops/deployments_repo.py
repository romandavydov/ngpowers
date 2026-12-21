#!/usr/bin/env python3
"""
deployments_repo.py - Unified idempotent repository for the `deployments` table
and ReleaseVerdict v1 ingestion across metrics_exporter, pslc_bridge, change_risk,
events/store, and release_bridge.
"""

from __future__ import annotations

import hashlib
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from ngpowers.core.config import get_project_root
from ngpowers.core.policy_engine import append_audit_event
from ngpowers.core.state_db import StateDB, resolve_db_path
from ngpowers.ops.release_verdict import validate_release_verdict


def _fmt_dt(dt: Optional[datetime] = None) -> str:
    return (dt or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M:%S")


def commits_match(sha_a: str, sha_b: str) -> bool:
    """Compare commit SHAs allowing prefix matching when the shorter hex SHA has >= 7 chars."""
    a = str(sha_a or "").strip().lower()
    b = str(sha_b or "").strip().lower()
    if not a or not b:
        return False
    if a == b:
        return True
    shorter, longer = (a, b) if len(a) <= len(b) else (b, a)
    if len(shorter) < 7:
        return False
    return longer.startswith(shorter)


def _compute_idempotency_key(
    provider: str,
    run_id_or_release: str,
    env: str,
    service_id: str,
    trigger_type: str,
) -> str:
    raw = f"{provider}|{run_id_or_release}|{env}|{service_id}|{trigger_type}".lower()
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _deployment_columns(db: StateDB) -> set[str]:
    rows = db.run_query("PRAGMA table_info(deployments);", fetch_all=True) or []
    return {str(r[1]) for r in rows if len(r) > 1}


def record_deployment_unified(
    service_id: str,
    *,
    environment: str = "prod",
    status: str = "succeeded",
    task_id: str = "",
    task_ids: Optional[List[str]] = None,
    commit_sha: str = "",
    release_version: str = "",
    release_id: str = "",
    artifact_digest: str = "",
    provider: str = "",
    run_id: str = "",
    approval_id: str = "",
    duration_sec: int = 0,
    pipeline_url: str = "",
    job_url: str = "",
    trigger_type: str = "deploy",
    rollback_reason: str = "",
    idempotency_key: str = "",
    deployed_at: Optional[str] = None,
    emit_audit: bool = False,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Single canonical writer for `deployments` with optional idempotency, task timestamp sync, and audit logging."""
    root = os.path.abspath(project_root or get_project_root())
    env_norm = str(environment or "prod").strip().lower()
    status_norm = str(status or "succeeded").strip().lower()
    now_s = str(deployed_at or "").strip() or _fmt_dt()
    rb_at = now_s if status_norm == "rolled_back" else None
    all_tasks = [t.strip() for t in (task_ids or []) if t and t.strip()]
    primary_task = (task_id or "").strip() or (all_tasks[0] if all_tasks else "")
    if primary_task and primary_task not in all_tasks:
        all_tasks.insert(0, primary_task)

    eff_key = str(idempotency_key or "").strip()
    deduplicated = False

    with StateDB(resolve_db_path(db_path, project_root=root)) as db:
        cols = _deployment_columns(db)
        if eff_key and "idempotency_key" in cols:
            existing = db.run_query(
                "SELECT deployment_id, status, deployed_at FROM deployments WHERE idempotency_key = ? LIMIT 1;",
                (eff_key,),
                fetch_all=False,
            )
            if existing:
                deduplicated = True
                dep_id = str(existing[0])
                # Allow updating a previously non-terminal/different status if re-ingested with richer terminal data
                if str(existing[1] or "").lower() != status_norm:
                    if "rolled_back_at" in cols:
                        db.run_query(
                            "UPDATE deployments SET status = ?, rolled_back_at = COALESCE(?, rolled_back_at), "
                            "rollback_reason = CASE WHEN ? != '' THEN ? ELSE rollback_reason END WHERE deployment_id = ?;",
                            (status_norm, rb_at, rollback_reason, rollback_reason, dep_id),
                            commit=True,
                        )
                    else:
                        db.run_query(
                            "UPDATE deployments SET status = ? WHERE deployment_id = ?;",
                            (status_norm, dep_id),
                            commit=True,
                        )
                return {
                    "deployment_id": dep_id,
                    "service_id": service_id,
                    "task_id": primary_task,
                    "environment": env_norm,
                    "status": status_norm,
                    "commit_sha": commit_sha.strip(),
                    "release_version": release_version.strip(),
                    "deployed_at": str(existing[2] or now_s),
                    "rolled_back_at": rb_at,
                    "rollback_reason": rollback_reason.strip(),
                    "idempotency_key": eff_key,
                    "deduplicated": deduplicated,
                }

        dep_id = f"DEP-{uuid.uuid4().hex[:8].upper()}"
        fields = ["deployment_id", "task_id", "service_id", "environment", "status", "deployed_at"]
        values: List[Any] = [dep_id, primary_task, service_id, env_norm, status_norm, now_s]

        optional_map = {
            "commit_sha": commit_sha.strip(),
            "release_version": release_version.strip(),
            "rolled_back_at": rb_at,
            "rollback_reason": rollback_reason.strip(),
            "release_id": release_id.strip(),
            "artifact_digest": artifact_digest.strip(),
            "provider": provider.strip(),
            "run_id": run_id.strip(),
            "approval_id": approval_id.strip(),
            "duration_sec": max(0, int(duration_sec or 0)),
            "pipeline_url": pipeline_url.strip(),
            "job_url": job_url.strip(),
            "trigger_type": (trigger_type or "deploy").strip().lower(),
            "idempotency_key": eff_key,
        }
        for col, val in optional_map.items():
            if col in cols:
                fields.append(col)
                values.append(val)

        placeholders = ", ".join("?" for _ in fields)
        db.run_query(
            f"INSERT INTO deployments ({', '.join(fields)}) VALUES ({placeholders});",
            tuple(values),
            commit=True,
        )

        if all_tasks and status_norm == "succeeded":
            for tid in all_tasks:
                db.run_query(
                    "UPDATE tasks SET deployed_at = COALESCE(deployed_at, CURRENT_TIMESTAMP) WHERE task_id = ?;",
                    (tid,),
                    commit=True,
                )

    if emit_audit:
        append_audit_event(
            "release_deployment_recorded",
            {
                "deployment_id": dep_id,
                "service_id": service_id,
                "task_id": primary_task,
                "environment": env_norm,
                "status": status_norm,
                "commit_sha": commit_sha.strip(),
                "artifact_digest": artifact_digest.strip(),
                "release_id": release_id.strip(),
                "provider": provider.strip(),
                "approval_id": approval_id.strip(),
            },
            project_root=root,
        )

    return {
        "deployment_id": dep_id,
        "service_id": service_id,
        "task_id": primary_task,
        "environment": env_norm,
        "status": status_norm,
        "commit_sha": commit_sha.strip(),
        "release_version": release_version.strip(),
        "deployed_at": now_s,
        "rolled_back_at": rb_at,
        "rollback_reason": rollback_reason.strip(),
        "idempotency_key": eff_key,
        "deduplicated": False,
    }


def _extract_rollback_reason(svc_err: Any) -> str:
    if not svc_err:
        return ""
    if isinstance(svc_err, str):
        return svc_err[:200]
    if isinstance(svc_err, dict):
        top = svc_err.get("top_errors") or []
        if top:
            return str(top[0])[:200]
        return str(svc_err.get("code") or svc_err.get("stage") or "")[:200]
    return ""


def ingest_release_verdict(
    verdict: Dict[str, Any],
    *,
    source: str = "ci_api",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Validate and idempotently ingest a ReleaseVerdict v1 payload into `deployments` and `audit.jsonl`."""
    root = os.path.abspath(project_root or get_project_root())
    ok, errs, normalized = validate_release_verdict(verdict, project_root=root)
    if not ok:
        return {
            "status": "error",
            "error_code": "release_verdict_invalid",
            "errors": errs,
        }

    provider = str(normalized.get("provider") or "custom_cli")
    run_id = str(normalized.get("run_id") or "")
    release_id = str(normalized.get("release_id") or "")
    env_name = str(normalized.get("env") or "prod")
    trigger_type = str(normalized.get("trigger_type") or "promote")
    duration_sec = int(normalized.get("duration_sec") or 0)
    pipeline_url = str(normalized.get("pipeline_url") or "")
    job_url = str(normalized.get("job_url") or "")
    approval = normalized.get("approval") or {}
    approval_id = str(approval.get("ngp_approval_id") or "") if isinstance(approval, dict) else ""
    finished_at_raw = str(normalized.get("finished_at") or "").strip()
    deployed_at_sql = ""
    if finished_at_raw:
        # Normalize ISO-8601 (YYYY-MM-DDTHH:MM:SSZ) into SQLite UTC timestamp format
        deployed_at_sql = finished_at_raw[:19].replace("T", " ")

    recorded: List[Dict[str, Any]] = []
    recorded_count = 0
    dedup_count = 0

    for svc in normalized.get("services") or []:
        svc_name = str(svc.get("name") or "")
        svc_status = str(svc.get("status") or "failed")
        if svc_status == "skipped":
            continue
        idem_key = _compute_idempotency_key(provider, run_id or release_id, env_name, svc_name, trigger_type)
        rec = record_deployment_unified(
            svc_name,
            environment=env_name,
            status=svc_status,
            task_ids=list(svc.get("task_ids") or []),
            commit_sha=str(svc.get("commit_sha") or ""),
            release_version=str(svc.get("release_tag") or ""),
            release_id=release_id,
            artifact_digest=str(svc.get("artifact_digest") or ""),
            provider=provider,
            run_id=run_id,
            approval_id=approval_id,
            duration_sec=duration_sec,
            pipeline_url=pipeline_url,
            job_url=job_url,
            trigger_type=trigger_type,
            rollback_reason=_extract_rollback_reason(svc.get("error_summary")),
            idempotency_key=idem_key,
            deployed_at=deployed_at_sql or None,
            emit_audit=False,
            project_root=root,
            db_path=db_path,
        )
        recorded.append(rec)
        if rec.get("deduplicated"):
            dedup_count += 1
        else:
            recorded_count += 1

    append_audit_event(
        "release_verdict_ingested",
        {
            "source": source,
            "release_id": release_id,
            "provider": provider,
            "run_id": run_id,
            "env": env_name,
            "status": normalized.get("status"),
            "trigger_type": trigger_type,
            "approval": approval if isinstance(approval, dict) else {},
            "service_count": len(recorded),
            "recorded_count": recorded_count,
            "deduplicated_count": dedup_count,
            "pipeline_url": pipeline_url,
        },
        project_root=root,
    )

    return {
        "status": "ingested",
        "source": source,
        "release_id": release_id,
        "verdict_status": normalized.get("status"),
        "recorded_count": recorded_count,
        "deduplicated_count": dedup_count,
        "deployments": recorded,
        "verdict": normalized,
    }

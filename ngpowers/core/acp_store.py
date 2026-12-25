"""SQLite-backed ACP state operations: kill-switch, decisions, HITL tokens, and audit status."""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import timedelta
from typing import Any, Dict, List, Optional

from ngpowers.core.acp_policy import (
    AUTONOMY_RANK,
    _fmt_dt,
    _normalize_kill_scope,
    _required_autonomy,
    _utc_now,
    is_disallowed_approver,
)
from ngpowers.core.config import get_project_root, get_pslc_config
from ngpowers.core.policy_engine import append_audit_event
from ngpowers.core.state_db import StateDB, resolve_db_path
from ngpowers.core.utils import parse_iso_dt as _parse_dt


def _resolve_service_tier(db: StateDB, target_resource: str) -> str:
    row = db.run_query(
        "SELECT tier, criticality FROM service_catalog WHERE service_id = ?;",
        (target_resource,),
        fetch_all=False,
    )
    if not row:
        return "tier2_standard"
    tier = (row[0] or "").strip().lower()
    if tier:
        return tier
    crit = (row[1] or "").strip().lower()
    if crit in ("critical", "business_critical"):
        return "tier0_critical"
    if crit == "high":
        return "tier1_high"
    return "tier2_standard"


def is_kill_switch_active(
    scope: str = "global",
    target_env: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    root = os.path.abspath(project_root or get_project_root())
    norm_scope = _normalize_kill_scope(scope)
    norm_env = (target_env or "").strip()
    with StateDB(resolve_db_path(db_path, project_root=root)) as db:
        row = db.run_query(
            "SELECT scope, reason, revoked_by, updated_at FROM acp_kill_switch "
            "WHERE revoked = 1 AND scope IN ('global', 'all', ?, ?) LIMIT 1;",
            (norm_scope, norm_env),
            fetch_all=False,
        )
    if row:
        return {"scope": row[0], "reason": row[1], "revoked_by": row[2], "updated_at": row[3]}
    return None


def revoke_kill_switch(
    scope: str = "global",
    reason: str = "Emergency ACP revocation",
    revoked_by: str = "human",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    norm_scope = _normalize_kill_scope(scope)
    with StateDB(resolve_db_path(db_path, project_root=root)) as db:
        db.run_query(
            "INSERT INTO acp_kill_switch (scope, revoked, reason, revoked_by, updated_at) "
            "VALUES (?, 1, ?, ?, CURRENT_TIMESTAMP) "
            "ON CONFLICT(scope) DO UPDATE SET revoked = 1, reason = excluded.reason, "
            "revoked_by = excluded.revoked_by, updated_at = CURRENT_TIMESTAMP;",
            (norm_scope, reason, revoked_by),
            commit=True,
        )
    append_audit_event("acp_kill_switch_revoked", {"scope": norm_scope, "reason": reason, "revoked_by": revoked_by}, project_root=root)
    return {"status": "revoked", "scope": norm_scope, "reason": reason, "revoked_by": revoked_by}


def restore_kill_switch(
    scope: str = "global",
    restored_by: str = "human",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    if not str(restored_by or "").strip():
        return {"status": "error", "message": "Non-empty approver is required to restore kill-switch."}
    if is_disallowed_approver(restored_by):
        return {
            "status": "error",
            "message": f"Restorer '{restored_by.strip()}' cannot be an automated agent identity; specify an accountable human.",
        }
    clean_restorer = restored_by.strip()
    root = os.path.abspath(project_root or get_project_root())
    norm_scope = _normalize_kill_scope(scope)
    with StateDB(resolve_db_path(db_path, project_root=root)) as db:
        db.run_query(
            "UPDATE acp_kill_switch SET revoked = 0, updated_at = CURRENT_TIMESTAMP WHERE scope IN (?, 'all', 'global') AND (? = 'global' OR scope = ?);",
            (norm_scope, norm_scope, norm_scope),
            commit=True,
        )
    append_audit_event("acp_kill_switch_restored", {"scope": norm_scope, "restored_by": clean_restorer}, project_root=root)
    return {"status": "restored", "scope": norm_scope, "restored_by": clean_restorer}


def _log_acp(
    db: StateDB,
    root: str,
    res: Dict[str, Any],
    actor_role: str,
    action: str,
    target_resource: str,
    target_env: str,
    reversibility: str,
    rollback_plan: str,
    params: Optional[Dict[str, Any]],
    service_tier: str,
    token_expires_at: Optional[str],
    reasoning_summary: str,
) -> None:
    db.run_query(
        "INSERT INTO acp_audit_log (action_id, actor_role, action_name, target_resource, target_env, "
        "reversibility, decision, approval_token, rollback_plan, details_json, service_tier, "
        "token_expires_at, reasoning_summary) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);",
        (
            res["action_id"], actor_role, action, target_resource, target_env,
            reversibility, res["decision"], res.get("approval_token", ""), rollback_plan,
            json.dumps(params or {}, ensure_ascii=False), service_tier, token_expires_at, reasoning_summary,
        ),
        commit=True,
    )
    append_audit_event("acp_decision", {**res, "actor_role": actor_role, "action": action}, project_root=root)


def evaluate_acp_action(
    actor_role: str,
    action: str,
    target_resource: str,
    target_env: str = "local",
    params: Optional[Dict[str, Any]] = None,
    reversibility: str = "reversible",
    rollback_plan: str = "",
    reasoning_summary: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
    force_hitl: bool = False,
) -> Dict[str, Any]:
    """Evaluates (actor_role, action, target_resource, target_env, params, reversibility, service_tier) against ACP R0-R5."""
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))
    pslc_cfg = get_pslc_config(root)
    env_cfg = pslc_cfg.get("environments", {}).get(target_env, {"max_autonomy": "R2", "hitl_required": True})
    ttl_minutes = max(1, int(pslc_cfg.get("hitl_token_ttl_minutes", 30)))

    action_id = f"ACT-{uuid.uuid4().hex[:8].upper()}"
    service_tier = _resolve_service_tier(db, target_resource)

    ks = is_kill_switch_active(scope=actor_role, target_env=target_env, project_root=root, db_path=db_path)
    if ks:
        res = {
            "action_id": action_id,
            "decision": "DENY",
            "reason": f"Kill-switch active for scope '{ks['scope']}': {ks['reason']}",
            "kill_switch": ks,
            "service_tier": service_tier,
        }
        _log_acp(db, root, res, actor_role, action, target_resource, target_env, reversibility, rollback_plan, params, service_tier, None, reasoning_summary)
        return res

    req_level = _required_autonomy(action, reversibility)
    max_level = str(env_cfg.get("max_autonomy", "R2")).upper()
    req_rank = AUTONOMY_RANK.get(req_level, 2)
    max_rank = AUTONOMY_RANK.get(max_level, 2)
    hitl_required = bool(env_cfg.get("hitl_required", target_env == "prod"))
    needs_rollback = bool(env_cfg.get("require_rollback_plan", target_env == "prod"))

    # Tier-0 business-critical services in prod always require HITL for R2+ and deny irreversible actions
    tier0_prod_hitl = service_tier == "tier0_critical" and target_env == "prod" and req_rank >= 2
    tier0_prod_deny = service_tier == "tier0_critical" and target_env == "prod" and reversibility == "irreversible"

    approval_token = ""
    token_expires_at: Optional[str] = None
    if tier0_prod_deny or (req_rank > max_rank and reversibility == "irreversible" and target_env == "prod"):
        decision = "DENY"
        reason = (
            f"Action '{action}' requires {req_level} (> env ceiling {max_level} or tier0_critical policy) "
            f"and is irreversible in {target_env}."
        )
    elif (
        force_hitl
        or (req_rank > max_rank)
        or (hitl_required and req_rank >= 2)
        or tier0_prod_hitl
        or (needs_rollback and not rollback_plan.strip() and req_rank >= 2)
    ):
        decision = "REQUIRE_HITL"
        approval_token = "HITL-" + hashlib.sha256(f"{action_id}:{target_resource}:{target_env}".encode()).hexdigest()[:12].upper()
        token_expires_at = _fmt_dt(_utc_now() + timedelta(minutes=ttl_minutes))
        forced_note = ", forced_hitl=True" if force_hitl else ""
        reason = (
            f"Human confirmation required in '{target_env}' (action={req_level}, ceiling={max_level}, "
            f"tier={service_tier}, rollback_plan={'present' if rollback_plan.strip() else 'required'}{forced_note})."
        )
    else:
        decision = "ALLOW"
        reason = f"Authorized within {target_env} autonomy ceiling {max_level} ({req_level}, tier={service_tier})."

    blast_radius = {
        "target_resource": target_resource,
        "target_env": target_env,
        "service_tier": service_tier,
        "reversibility": reversibility,
        "required_autonomy": req_level,
        "env_max_autonomy": max_level,
    }
    res = {
        "action_id": action_id,
        "decision": decision,
        "reason": reason,
        "approval_token": approval_token,
        "token_expires_at": token_expires_at or "",
        "service_tier": service_tier,
        "blast_radius": blast_radius,
        "rollback_plan": rollback_plan or f"Revert {action} on {target_resource} via previous stable snapshot.",
    }
    _log_acp(db, root, res, actor_role, action, target_resource, target_env, reversibility, res["rollback_plan"], params, service_tier, token_expires_at, reasoning_summary)
    return res


def approve_hitl_token(
    token: str,
    approver: str,
    rollback_plan: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    if not token or not token.strip():
        return {"status": "error", "message": "Non-empty HITL approval token is required."}
    root = os.path.abspath(project_root or get_project_root())
    with StateDB(resolve_db_path(db_path, project_root=root)) as db:
        row = db.run_query(
            "SELECT action_id, target_resource, target_env, token_expires_at, token_consumed_at "
            "FROM acp_audit_log WHERE approval_token = ? AND approval_token != '';",
            (token,),
            fetch_all=False,
        )
        if not row:
            return {"status": "error", "message": f"Unknown HITL approval token: {token}"}
        if not approver.strip():
            return {"status": "error", "message": "Non-empty approver is required."}
        if is_disallowed_approver(approver):
            return {
                "status": "error",
                "message": f"Approver '{approver.strip()}' cannot be an automated agent identity; specify an accountable human.",
            }
        if row[4]:
            return {"status": "error", "message": f"HITL token already consumed: {token}"}
        exp_dt = _parse_dt(row[3])
        if exp_dt and _utc_now() > exp_dt:
            return {"status": "error", "message": f"HITL token expired at {row[3]}: {token}"}

        db.run_query(
            "UPDATE acp_audit_log SET decision = 'ALLOW', approved_by = ?, "
            "rollback_plan = CASE WHEN ? != '' THEN ? ELSE rollback_plan END WHERE approval_token = ?;",
            (approver.strip(), rollback_plan, rollback_plan, token),
            commit=True,
        )
    res = {"status": "approved", "action_id": row[0], "token": token, "approved_by": approver.strip(), "target_resource": row[1], "target_env": row[2]}
    append_audit_event("acp_hitl_approved", res, project_root=root)
    return res


def verify_hitl_token(
    token: str,
    target_resource: str,
    target_env: str,
    consume: bool = True,
    expected_action: str = "",
    expected_ref: str = "",
    expected_services: Optional[List[str]] = None,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Strictly verifies an approved single-use HITL token against
    (target_resource, target_env, TTL, consumed_at, and optional action/ref binding).
    Rejects unapproved, unknown, expired, replayed, or mismatched-scope tokens.
    """
    if not token or not token.strip():
        return {"valid": False, "code": "MISSING_TOKEN", "message": "Non-empty HITL token is required."}
    root = os.path.abspath(project_root or get_project_root())
    with StateDB(resolve_db_path(db_path, project_root=root)) as db:
        row = db.run_query(
            """
            SELECT action_id, decision, approved_by, target_resource, target_env,
                   token_expires_at, token_consumed_at, action_name, details_json
            FROM acp_audit_log
            WHERE approval_token = ? AND approval_token != '';
            """,
            (token.strip(),),
            fetch_all=False,
        )
        if not row:
            return {"valid": False, "code": "UNKNOWN_TOKEN", "message": f"Unknown HITL token: {token}"}

        action_id, decision, approved_by, tok_res, tok_env, exp_str, consumed_at, action_name, details_raw = row
        if decision != "ALLOW" or not (approved_by or "").strip():
            return {"valid": False, "code": "TOKEN_NOT_APPROVED", "message": f"HITL token '{token}' has not been approved by a human yet."}
        if consumed_at:
            return {"valid": False, "code": "TOKEN_ALREADY_CONSUMED", "message": f"HITL token '{token}' was already consumed at {consumed_at}."}
        exp_dt = _parse_dt(exp_str)
        if exp_dt and _utc_now() > exp_dt:
            return {"valid": False, "code": "TOKEN_EXPIRED", "message": f"HITL token '{token}' expired at {exp_str}."}
        if tok_res != target_resource or tok_env != target_env:
            return {"valid": False, "code": "TOKEN_SCOPE_MISMATCH", "message": f"HITL token '{token}' is scoped to ({tok_res}, {tok_env}), not ({target_resource}, {target_env})."}
        if expected_action and str(action_name or "").strip().lower() != expected_action.strip().lower():
            return {"valid": False, "code": "TOKEN_ACTION_MISMATCH", "message": f"HITL token '{token}' is scoped to action '{action_name}', not '{expected_action}'."}
        details: Dict[str, Any] = {}
        if expected_ref or expected_services:
            try:
                parsed_details = json.loads(details_raw or "{}")
                if isinstance(parsed_details, dict):
                    details = parsed_details
            except (ValueError, TypeError):
                details = {}
        if expected_services:
            bound_services = details.get("services")
            if isinstance(bound_services, list) and bound_services:
                bound_sorted = sorted({str(s).strip() for s in bound_services if str(s).strip()})
                expected_sorted = sorted({str(s).strip() for s in expected_services if str(s).strip()})
                if bound_sorted != expected_sorted:
                    return {"valid": False, "code": "TOKEN_SCOPE_MISMATCH", "message": f"HITL token '{token}' is bound to services {bound_sorted}, not {expected_sorted}."}
        if expected_ref:
            bound_digest = str(details.get("artifact_digest") or "").strip().lower()
            bound_sha = str(details.get("commit_sha") or "").strip().lower()
            exp_ref = expected_ref.strip().lower()
            if bound_digest or bound_sha:
                ref_ok = False
                if bound_digest and exp_ref.startswith("sha256:"):
                    ref_ok = exp_ref == bound_digest
                elif bound_sha and not exp_ref.startswith("sha256:"):
                    shorter, longer = (bound_sha, exp_ref) if len(bound_sha) <= len(exp_ref) else (exp_ref, bound_sha)
                    ref_ok = len(shorter) >= 7 and longer.startswith(shorter)
                elif bound_digest and exp_ref == bound_digest:
                    ref_ok = True
                if not ref_ok:
                    return {"valid": False, "code": "TOKEN_REF_MISMATCH", "message": f"HITL token '{token}' is bound to ref '{bound_digest or bound_sha}', not '{expected_ref}'."}

        if consume:
            cur = db.conn.execute(
                "UPDATE acp_audit_log SET token_consumed_at = CURRENT_TIMESTAMP "
                "WHERE action_id = ? AND token_consumed_at IS NULL;",
                (action_id,),
            )
            db.conn.commit()
            if cur.rowcount != 1:
                return {"valid": False, "code": "TOKEN_ALREADY_CONSUMED", "message": f"HITL token '{token}' was already consumed concurrently."}
            append_audit_event(
                "acp_hitl_consumed",
                {"action_id": action_id, "token": token.strip(), "approved_by": approved_by, "target_resource": tok_res, "target_env": tok_env, "action_name": action_name or ""},
                project_root=root,
            )

    return {"valid": True, "code": "OK", "action_id": action_id, "approved_by": approved_by, "target_resource": tok_res, "target_env": tok_env, "action_name": action_name or ""}


def record_rollback_status(
    action_id: str,
    rollback_status: str,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    with StateDB(resolve_db_path(db_path, project_root=root)) as db:
        db.run_query(
            "UPDATE acp_audit_log SET rollback_status = ? WHERE action_id = ?;",
            (rollback_status, action_id),
            commit=True,
        )
    res = {"action_id": action_id, "rollback_status": rollback_status}
    append_audit_event("acp_rollback_status", res, project_root=root)
    return res


def get_acp_status(
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Returns live ACP kill-switches, pending HITL approvals, and recent denials."""
    root = os.path.abspath(project_root or get_project_root())
    with StateDB(resolve_db_path(db_path, project_root=root)) as db:
        ks_rows = db.run_query(
            "SELECT scope, reason, revoked_by, updated_at FROM acp_kill_switch WHERE revoked = 1;",
            fetch_all=True,
        ) or []
        pending_rows = db.run_query(
            "SELECT action_id, action_name, target_resource, target_env, approval_token, token_expires_at "
            "FROM acp_audit_log WHERE decision = 'REQUIRE_HITL' AND token_consumed_at IS NULL ORDER BY created_at DESC LIMIT 20;",
            fetch_all=True,
        ) or []
        deny_rows = db.run_query(
            "SELECT action_id, actor_role, action_name, target_resource, target_env, created_at "
            "FROM acp_audit_log WHERE decision = 'DENY' ORDER BY created_at DESC LIMIT 10;",
            fetch_all=True,
        ) or []

    return {
        "active_kill_switches": [
            {"scope": r[0], "reason": r[1], "revoked_by": r[2], "updated_at": r[3]} for r in ks_rows
        ],
        "pending_hitl_approvals": [
            {"action_id": r[0], "action": r[1], "target_resource": r[2], "target_env": r[3], "approval_token": r[4], "token_expires_at": r[5] or ""}
            for r in pending_rows
        ],
        "recent_denials": [
            {"action_id": r[0], "actor_role": r[1], "action": r[2], "target_resource": r[3], "target_env": r[4], "created_at": r[5]}
            for r in deny_rows
        ],
    }

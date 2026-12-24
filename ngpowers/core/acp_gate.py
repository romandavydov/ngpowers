#!/usr/bin/env python3
"""
acp_gate.py - Agent Control Plane (ACP) R0-R5 Autonomy Gate, Single-Use HITL Tokens with TTL,
Service-Tier Risk Awareness, Post-Action Verify, Rollback Audit & Kill-Switch.
Enforces environment-aware privilege boundaries for PDLC and AI-PSLC operations.
"""

import argparse
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple


from ngpowers.core.config import bootstrap_framework_paths, get_project_root, get_pslc_config
from ngpowers.core.policy_engine import append_audit_event
from ngpowers.core.state_db import StateDB, resolve_db_path

bootstrap_framework_paths()

AUTONOMY_RANK = {"R0": 0, "R1": 1, "R2": 2, "R3": 3, "R4": 4, "R5": 5}

DEFAULT_ACTION_RISK = {
    "read": "R0",
    "query": "R0",
    "triage": "R0",
    "diagnose": "R1",
    "suggest": "R1",
    "patch": "R2",
    "restart": "R3",
    "rollback": "R3",
    "scale": "R4",
    "deploy": "R4",
    "migrate": "R5",
    "delete": "R5",
    "drop": "R5",
}


from ngpowers.core.utils import parse_iso_dt as _parse_dt


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _fmt_dt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _required_autonomy(action: str, reversibility: str) -> str:
    act = action.lower()
    if reversibility == "irreversible":
        return "R5"
    for kw, level in DEFAULT_ACTION_RISK.items():
        if kw in act:
            return level
    return "R2"


def _normalize_kill_scope(scope: str) -> str:
    norm = (scope or "global").strip()
    return "global" if norm.lower() in ("global", "all", "*") else norm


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


def is_mutating_script_call(script_path: str, args=None) -> bool:
    """Classify whether a module or script invocation mutates workspace files, git state, or DB."""
    raw_name = os.path.basename(str(script_path or ""))
    # Support dotted module paths (e.g. 'ngpowers.sdlc.worktree'), module stems, and legacy '.py' filenames
    if "." in raw_name and not raw_name.endswith(".py"):
        stem = raw_name.rsplit(".", 1)[-1]
    else:
        stem = os.path.splitext(raw_name)[0]
    aliases = {
        "worktree": "manage_worktree",
        "owasp_scan": "security_owasp_scan",
        "validate_audit": "validate_security_audit",
    }
    stem = aliases.get(stem, stem)
    arg_list = [str(a) for a in (args or [])]
    first = arg_list[0] if arg_list else ""
    norm_path = str(script_path or "").replace("\\", "/")
    if raw_name == "ngpowers.events.cli" or norm_path.endswith("events/cli.py"):
        return first in ("approve", "reject", "override", "link", "ingest", "init")
    if raw_name == "ngpowers.board.cli" or norm_path.endswith("board/cli.py"):
        mutating_pickup_flags = ("--mark-dispatched", "--start", "--complete", "--fail", "--task-status")
        return first in ("init", "create", "answer", "cancel") or (
            first == "pickup"
            and any(a in mutating_pickup_flags or a.startswith("--task-status=") for a in arg_list)
        )
    if stem == "manage_worktree":
        return first not in ("list", "dashboard", "overlaps")
    if stem in (
        "begin_task",
        "checkpoint",
        "fast_track_change",
        "hotfix_gate",
        "runbook_engine",
        "archive_task",
        "activate_subtask",
        "e2e_generator",
        "reverse_spec_gen",
    ):
        return True
    if stem == "pslc_bridge":
        return first in ("publish-readiness", "emit-feedback", "ingest", "record-deploy")
    if stem == "service_lifecycle":
        return first in ("init", "sync", "orr", "transition", "deprecate", "decommission")
    if stem == "change_risk":
        return first in ("assess", "verify-deploy", "pre-deploy", "post-deploy")
    if stem == "release_bridge":
        return first in ("promote", "rollback", "ingest")
    if stem == "incident_manager":
        return first in ("open", "triage", "mitigate", "postmortem", "close", "detect", "problem-detect", "problem-update", "resolve")
    if stem == "knowledge_mesh":
        return first in ("add", "review", "sync")
    if stem == "pslc_onboard":
        return (first == "onboard" and "--apply" in arg_list) or (first == "seed-knowledge" and "--dry-run" not in arg_list)
    if stem == "task_lifecycle":
        return first in ("init", "transition", "record-adr", "archive-adrs")
    if stem == "sync_delta_spec":
        return "--dry-run" not in arg_list
    if stem == "scratchpad_manager":
        return any(flag in arg_list for flag in ("--objective", "--add-fact", "--add-hypo", "--next-action", "--compact"))
    if stem == "memory_bank":
        return first in ("init", "update")
    if stem == "diagnose_sdlc":
        return "--fix-all" in arg_list or "--fix-task" in arg_list
    if stem == "observability_connectors":
        return "--persist" in arg_list
    if stem == "backlog_engine":
        if first == "setup":
            return "--detect-only" not in arg_list
        return first in ("ingest-signals", "opp-add", "add", "prioritize", "approve", "promote", "prune", "outcome-review", "export-md")
    if stem == "handoff_dispatcher":
        return first in ("prepare", "complete")
    if stem == "flow_engine":
        return first in ("start", "advance", "rework", "takeover", "resume")
    if stem == "validate_security_audit":
        return True
    return False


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
            """
            INSERT INTO acp_kill_switch (scope, revoked, reason, revoked_by, updated_at)
            VALUES (?, 1, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(scope) DO UPDATE SET revoked = 1, reason = excluded.reason, revoked_by = excluded.revoked_by, updated_at = CURRENT_TIMESTAMP;
            """,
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
    root = os.path.abspath(project_root or get_project_root())
    norm_scope = _normalize_kill_scope(scope)
    with StateDB(resolve_db_path(db_path, project_root=root)) as db:
        db.run_query(
            "UPDATE acp_kill_switch SET revoked = 0, updated_at = CURRENT_TIMESTAMP WHERE scope IN (?, 'all', 'global') AND (? = 'global' OR scope = ?);",
            (norm_scope, norm_scope, norm_scope),
            commit=True,
        )
    append_audit_event("acp_kill_switch_restored", {"scope": norm_scope, "restored_by": restored_by}, project_root=root)
    return {"status": "restored", "scope": norm_scope}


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
    tier0_prod_hitl = (service_tier == "tier0_critical" and target_env == "prod" and req_rank >= 2)
    tier0_prod_deny = (service_tier == "tier0_critical" and target_env == "prod" and reversibility == "irreversible")

    approval_token = ""
    token_expires_at: Optional[str] = None
    if tier0_prod_deny or (req_rank > max_rank and reversibility == "irreversible" and target_env == "prod"):
        decision = "DENY"
        reason = (
            f"Action '{action}' requires {req_level} (> env ceiling {max_level} or tier0_critical policy) "
            f"and is irreversible in {target_env}."
        )
    elif (
        (req_rank > max_rank)
        or (hitl_required and req_rank >= 2)
        or tier0_prod_hitl
        or (needs_rollback and not rollback_plan.strip() and req_rank >= 2)
    ):
        decision = "REQUIRE_HITL"
        approval_token = "HITL-" + hashlib.sha256(f"{action_id}:{target_resource}:{target_env}".encode()).hexdigest()[:12].upper()
        token_expires_at = _fmt_dt(_utc_now() + timedelta(minutes=ttl_minutes))
        reason = (
            f"Human confirmation required in '{target_env}' (action={req_level}, ceiling={max_level}, "
            f"tier={service_tier}, rollback_plan={'present' if rollback_plan.strip() else 'required'})."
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
        """
        INSERT INTO acp_audit_log (
            action_id, actor_role, action_name, target_resource, target_env,
            reversibility, decision, approval_token, rollback_plan, details_json,
            service_tier, token_expires_at, reasoning_summary
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            res["action_id"],
            actor_role,
            action,
            target_resource,
            target_env,
            reversibility,
            res["decision"],
            res.get("approval_token", ""),
            rollback_plan,
            json.dumps(params or {}, ensure_ascii=False),
            service_tier,
            token_expires_at,
            reasoning_summary,
        ),
        commit=True,
    )
    append_audit_event("acp_decision", {**res, "actor_role": actor_role, "action": action}, project_root=root)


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
        if row[4]:
            return {"status": "error", "message": f"HITL token already consumed: {token}"}
        exp_dt = _parse_dt(row[3])
        if exp_dt and _utc_now() > exp_dt:
            return {"status": "error", "message": f"HITL token expired at {row[3]}: {token}"}

        db.run_query(
            """
            UPDATE acp_audit_log
            SET decision = 'ALLOW', approved_by = ?, rollback_plan = CASE WHEN ? != '' THEN ? ELSE rollback_plan END
            WHERE approval_token = ?;
            """,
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
            return {
                "valid": False,
                "code": "TOKEN_SCOPE_MISMATCH",
                "message": f"HITL token '{token}' is scoped to ({tok_res}, {tok_env}), not ({target_resource}, {target_env}).",
            }
        if expected_action and str(action_name or "").strip().lower() != expected_action.strip().lower():
            return {
                "valid": False,
                "code": "TOKEN_ACTION_MISMATCH",
                "message": f"HITL token '{token}' is scoped to action '{action_name}', not '{expected_action}'.",
            }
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
                    return {
                        "valid": False,
                        "code": "TOKEN_SCOPE_MISMATCH",
                        "message": f"HITL token '{token}' is bound to services {bound_sorted}, not {expected_sorted}.",
                    }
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
                    return {
                        "valid": False,
                        "code": "TOKEN_REF_MISMATCH",
                        "message": f"HITL token '{token}' is bound to ref '{bound_digest or bound_sha}', not '{expected_ref}'.",
                    }

        if consume:
            cur = db.conn.execute(
                "UPDATE acp_audit_log SET token_consumed_at = CURRENT_TIMESTAMP "
                "WHERE action_id = ? AND token_consumed_at IS NULL;",
                (action_id,),
            )
            db.conn.commit()
            if cur.rowcount != 1:
                return {
                    "valid": False,
                    "code": "TOKEN_ALREADY_CONSUMED",
                    "message": f"HITL token '{token}' was already consumed concurrently.",
                }
            append_audit_event(
                "acp_hitl_consumed",
                {
                    "action_id": action_id,
                    "token": token.strip(),
                    "approved_by": approved_by,
                    "target_resource": tok_res,
                    "target_env": tok_env,
                    "action_name": action_name or "",
                },
                project_root=root,
            )

    return {
        "valid": True,
        "code": "OK",
        "action_id": action_id,
        "approved_by": approved_by,
        "target_resource": tok_res,
        "target_env": tok_env,
        "action_name": action_name or "",
    }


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
            {
                "action_id": r[0],
                "action": r[1],
                "target_resource": r[2],
                "target_env": r[3],
                "approval_token": r[4],
                "token_expires_at": r[5] or "",
            }
            for r in pending_rows
        ],
        "recent_denials": [
            {
                "action_id": r[0],
                "actor_role": r[1],
                "action": r[2],
                "target_resource": r[3],
                "target_env": r[4],
                "created_at": r[5],
            }
            for r in deny_rows
        ],
    }


_SHELL_OPERATOR_TOKENS = frozenset({";", "&&", "||", "|", ">", ">>", "<", "&", "`"})


def _parse_verify_argv(verify_cmd: Any) -> Tuple[Optional[List[str]], str]:
    """Parse a post-action verify command into argv for strict shell=False execution."""
    if isinstance(verify_cmd, (list, tuple)):
        tokens = [str(item) for item in verify_cmd if str(item).strip()]
    elif isinstance(verify_cmd, str) and verify_cmd.strip():
        try:
            tokens = shlex.split(verify_cmd.strip(), posix=(os.name != "nt"))
        except ValueError as exc:
            return None, f"Invalid verify command syntax: {exc}"
    else:
        return None, "Empty verify command."

    out: List[str] = []
    for tok in tokens:
        if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ("'", '"'):
            tok = tok[1:-1]
        if tok in _SHELL_OPERATOR_TOKENS:
            return None, f"Shell operator '{tok}' is forbidden in post_action_verify."
        if tok:
            out.append(tok)
    if not out:
        return None, "Empty verify command after tokenization."
    return out, ""


def post_action_verify(
    action_id: str,
    verify_cmd: Optional[str] = None,
    passed: Optional[bool] = None,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    output = ""
    ok = passed if passed is not None else True
    if verify_cmd:
        argv, parse_err = _parse_verify_argv(verify_cmd)
        if parse_err or not argv:
            ok = False
            output = (parse_err or "Invalid verify command.")[:400]
        elif os.name == "nt" and argv[0].lower() == "echo" and shutil.which(argv[0]) is None:
            # Windows has no standalone `echo` binary; handle it in-process without invoking cmd.exe.
            ok = True
            output = " ".join(argv[1:])[:400]
        else:
            try:
                proc = subprocess.run(
                    argv,
                    shell=False,
                    cwd=root,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=30,
                )
                ok = proc.returncode == 0
                output = (proc.stdout + "\n" + proc.stderr).strip()[:400]
            except (OSError, subprocess.TimeoutExpired) as exc:
                ok = False
                output = str(exc)[:400]

    v_status = "verified_ok" if ok else "verified_failed"
    with StateDB(resolve_db_path(db_path, project_root=root)) as db:
        db.run_query(
            "UPDATE acp_audit_log SET post_verify_status = ? WHERE action_id = ?;",
            (v_status, action_id),
            commit=True,
        )
    res = {"action_id": action_id, "post_verify_status": v_status, "passed": ok, "output": output}
    append_audit_event("acp_post_verify", res, project_root=root)
    return res


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Agent Control Plane (ACP) Gate")
    parser.add_argument("action", choices=["check", "approve", "verify", "revoke", "restore", "status"])
    parser.add_argument("--actor", default="agent", help="Actor role")
    parser.add_argument("--op", default="read", help="Requested operation (e.g. restart_service, read, migrate)")
    parser.add_argument("--resource", default="service", help="Target resource")
    parser.add_argument("--env", default="local", help="Environment (local|stage|prod)")
    parser.add_argument("--reversibility", choices=["reversible", "irreversible"], default="reversible")
    parser.add_argument("--rollback-plan", default="", help="Documented rollback plan")
    parser.add_argument("--reasoning", default="", help="Short reasoning summary for ACP audit")
    parser.add_argument("--token", default="", help="HITL token for approve")
    parser.add_argument("--approver", default="human", help="Approver identity")
    parser.add_argument("--action-id", default="", help="Action ID for verify")
    parser.add_argument("--verify-cmd", default="", help="Command for post-action verification")
    parser.add_argument("--scope", default="global", help="Kill-switch scope")
    parser.add_argument("--reason", default="", help="Reason for kill-switch revoke")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    if args.action == "check":
        res = evaluate_acp_action(
            args.actor,
            args.op,
            args.resource,
            args.env,
            reversibility=args.reversibility,
            rollback_plan=args.rollback_plan,
            reasoning_summary=args.reasoning,
        )
    elif args.action == "approve":
        res = approve_hitl_token(args.token, args.approver, rollback_plan=args.rollback_plan)
    elif args.action == "verify":
        res = post_action_verify(args.action_id, verify_cmd=args.verify_cmd or None)
    elif args.action == "revoke":
        res = revoke_kill_switch(args.scope, args.reason or "Manual emergency revoke", args.approver)
    elif args.action == "restore":
        res = restore_kill_switch(args.scope, restored_by=args.approver)
    else:
        res = get_acp_status()

    print(json.dumps(res, indent=2, ensure_ascii=False))
    if res.get("decision") == "DENY" or res.get("status") == "error" or res.get("passed") is False:
        sys.exit(1)


if __name__ == "__main__":
    main()

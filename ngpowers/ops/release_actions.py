"""Single-service release promote and rollback execution with ACP/HITL gates."""

from __future__ import annotations

import os
import time
from typing import Any, Callable, Dict, List, Optional

from ngpowers.core.acp_gate import evaluate_acp_action, is_kill_switch_active, verify_hitl_token
from ngpowers.core.config import get_project_root, validate_safe_identifier
from ngpowers.core.policy_engine import append_audit_event
from ngpowers.ops.change_risk_scoring import assess_change_risk
from ngpowers.ops.release_providers import ReleaseProvider, ReleaseProviderError
from ngpowers.ops.release_watch import (
    _consume_hitl_token,
    _is_valid_run_ref,
    _load_provider,
    watch_release,
)


def _execute_release_action(
    *,
    action_kind: str,  # promote | rollback
    service: str,
    env: str,
    sha: str = "",
    digest: str = "",
    release_tag: str = "",
    ref: str = "",
    to_ref: str = "",
    task_id: str = "",
    hitl_token: str = "",
    rollback_plan: str = "",
    base_ref: str = "",
    changed_files: Optional[List[str]] = None,
    provider_override: str = "",
    wait: bool = False,
    timeout_sec: Optional[int] = None,
    poll_interval_sec: Optional[float] = None,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
    provider_factory: Optional[Callable[..., ReleaseProvider]] = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    monotonic_fn: Callable[[], float] = time.monotonic,
) -> tuple[Dict[str, Any], int]:
    root = os.path.abspath(project_root or get_project_root())
    clean_svc = validate_safe_identifier(service, "service")
    env_norm = str(env or "prod").strip().lower()

    ks = is_kill_switch_active(scope="agent", target_env=env_norm, project_root=root, db_path=db_path)
    if ks:
        return {
            "status": "DENY",
            "error_code": "gate_blocked",
            "reason": f"ACP kill-switch active for scope '{ks['scope']}': {ks['reason']}",
        }, 1

    provider, _ci_cfg = _load_provider(provider_override, project_root=root, provider_factory=provider_factory)
    risk = assess_change_risk(
        service_id=clean_svc,
        changed_files=changed_files,
        base_ref=base_ref,
        target_env=env_norm,
        task_id=task_id,
        rollback_plan_ref=rollback_plan or to_ref,
        project_root=root,
        db_path=db_path,
    )
    risk_warnings = list(risk.get("diff_warnings") or [])
    risk_score = int(risk.get("risk_score", 0))
    if action_kind == "promote" and risk.get("recommended_mode") == "RELEASE_FREEZE":
        freeze_out: Dict[str, Any] = {
            "status": "RELEASE_FREEZE",
            "error_code": "gate_blocked",
            "risk_score": risk_score,
            "reason": "Error budget exhausted in target environment: feature promotion blocked (rollbacks remain allowed).",
        }
        if risk_warnings:
            freeze_out["risk_warnings"] = risk_warnings
        return freeze_out, 3

    expected_op = "deploy" if action_kind == "promote" else "rollback"
    expected_ref = (digest or sha) if action_kind == "promote" else to_ref
    approval_id = ""

    if hitl_token.strip():
        tok_res = verify_hitl_token(
            hitl_token.strip(),
            target_resource=clean_svc,
            target_env=env_norm,
            consume=False,
            expected_action=expected_op,
            expected_ref=expected_ref,
            project_root=root,
            db_path=db_path,
        )
        if not tok_res.get("valid"):
            return {
                "status": "INVALID_HITL_TOKEN",
                "error_code": "release_hitl_required",
                "code": tok_res.get("code", "INVALID_TOKEN"),
                "message": tok_res.get("message", "HITL token rejected."),
            }, 2
        approval_id = hitl_token.strip()
    else:
        acp_params: Dict[str, Any] = {}
        if sha:
            acp_params["commit_sha"] = sha
        if digest:
            acp_params["artifact_digest"] = digest
        if to_ref:
            acp_params["target_ref"] = to_ref
        acp_res = evaluate_acp_action(
            actor_role="agent",
            action=expected_op,
            target_resource=clean_svc,
            target_env=env_norm,
            params=acp_params,
            reversibility="reversible",
            rollback_plan=rollback_plan or to_ref or (f"Rollback {clean_svc} in {env_norm}" if env_norm == "prod" else ""),
            reasoning_summary=f"ngpowers release {action_kind} {clean_svc} -> {env_norm}",
            project_root=root,
            db_path=db_path,
        )
        if acp_res["decision"] == "DENY":
            return {
                "status": "DENY",
                "error_code": "gate_blocked",
                "reason": acp_res.get("reason", "Denied by ACP policy."),
            }, 1
        if acp_res["decision"] == "REQUIRE_HITL":
            hitl_out: Dict[str, Any] = {
                "status": "WAITING_HITL",
                "error_code": "release_hitl_required",
                "approval_token": acp_res.get("approval_token", ""),
                "token_expires_at": acp_res.get("token_expires_at", ""),
                "risk_score": risk_score,
                "reason": acp_res.get("reason", ""),
                "trust_boundary_note": (
                    "Local HITL-* is a pre-flight brake and audit correlation ID. "
                    "Native CI protected environments / human reviewers remain authoritative for prod."
                ),
            }
            if risk_warnings:
                hitl_out["risk_warnings"] = risk_warnings
            return hitl_out, 2

    if action_kind == "promote":
        run_ref = provider.trigger_promote(
            service=clean_svc,
            env=env_norm,
            sha=sha,
            digest=digest,
            release_tag=release_tag,
            ref=ref,
            approval_id=approval_id,
            risk_score=risk_score,
            task_id=task_id,
        )
        audit_type = "release_promoted"
    else:
        run_ref = provider.trigger_rollback(
            service=clean_svc,
            env=env_norm,
            to_ref=to_ref,
            ref=ref,
            approval_id=approval_id,
            risk_score=risk_score,
            task_id=task_id,
        )
        audit_type = "release_rollback_triggered"

    if not _is_valid_run_ref(run_ref):
        raise ReleaseProviderError(
            "CI provider returned an invalid or empty run reference.",
            error_code="release_provider_error",
        )

    consume_err = _consume_hitl_token(
        approval_id,
        target_resource=clean_svc,
        target_env=env_norm,
        expected_action=expected_op,
        expected_ref=expected_ref,
        project_root=root,
        db_path=db_path,
    )
    audit_payload: Dict[str, Any] = {
        "provider": run_ref.provider,
        "run_id": run_ref.run_id,
        "service_id": clean_svc,
        "env": env_norm,
        "commit_sha": sha,
        "artifact_digest": digest,
        "to_ref": to_ref,
        "ngp_approval_id": approval_id,
        "ngp_risk_score": risk_score,
        "pipeline_url": run_ref.pipeline_url,
    }
    if consume_err:
        audit_payload["hitl_consume_error"] = consume_err.get("code", "")
    append_audit_event(audit_type, audit_payload, project_root=root)
    if consume_err:
        consume_err["run_id"] = run_ref.run_id
        consume_err["pipeline_url"] = run_ref.pipeline_url
        return consume_err, 2

    if wait:
        watch_res = watch_release(
            service=clean_svc,
            env=env_norm,
            run_id=run_ref.run_id,
            provider_override=provider_override,
            timeout_sec=timeout_sec,
            poll_interval_sec=poll_interval_sec,
            trigger_type=action_kind,
            commit_sha=sha,
            artifact_digest=digest,
            release_tag=release_tag,
            task_id=task_id,
            approval_id=approval_id,
            risk_score=risk_score,
            project_root=root,
            db_path=db_path,
            provider_factory=provider_factory,
            sleep_fn=sleep_fn,
            monotonic_fn=monotonic_fn,
        )
        watch_res["approval_id"] = approval_id
        watch_res["risk_score"] = risk_score
        rc = 0 if watch_res.get("status") == "succeeded" else 1
        return watch_res, rc

    triggered_out: Dict[str, Any] = {
        "status": "triggered",
        "action": action_kind,
        "provider": run_ref.provider,
        "run_id": run_ref.run_id,
        "service": clean_svc,
        "env": env_norm,
        "approval_id": approval_id,
        "risk_score": risk_score,
        "pipeline_url": run_ref.pipeline_url,
        "job_url": run_ref.job_url,
    }
    if risk_warnings:
        triggered_out["risk_warnings"] = risk_warnings
    return triggered_out, 0


def promote_release(**kwargs: Any) -> tuple[Dict[str, Any], int]:
    return _execute_release_action(action_kind="promote", **kwargs)


def rollback_release(**kwargs: Any) -> tuple[Dict[str, Any], int]:
    return _execute_release_action(action_kind="rollback", **kwargs)


def _authorize_batch(
    *,
    clean_svcs: List[str],
    batch_scope: str,
    env_norm: str,
    sha: str,
    digest: str,
    hitl_token: str,
    rollback_plan: str,
    max_risk: int,
    batch_warnings: List[str],
    root: str,
    db_path: Optional[str],
) -> tuple[str, Optional[Dict[str, Any]], int]:
    """Validate an existing HITL token or evaluate ACP policy for a batch release."""
    if hitl_token.strip():
        tok_res = verify_hitl_token(
            hitl_token.strip(),
            target_resource=batch_scope,
            target_env=env_norm,
            consume=False,
            expected_action="deploy",
            expected_ref=digest or sha,
            expected_services=clean_svcs,
            project_root=root,
            db_path=db_path,
        )
        if not tok_res.get("valid"):
            return "", {
                "status": "INVALID_HITL_TOKEN",
                "error_code": "release_hitl_required",
                "code": tok_res.get("code", "INVALID_TOKEN"),
                "message": tok_res.get("message", "HITL token rejected."),
            }, 2
        return hitl_token.strip(), None, 0

    acp_params: Dict[str, Any] = {"services": clean_svcs}
    if sha:
        acp_params["commit_sha"] = sha
    if digest:
        acp_params["artifact_digest"] = digest
    acp_res = evaluate_acp_action(
        actor_role="agent",
        action="deploy",
        target_resource=batch_scope,
        target_env=env_norm,
        params=acp_params,
        reversibility="reversible",
        rollback_plan=rollback_plan or (f"Rollback {batch_scope} in {env_norm}" if env_norm == "prod" else ""),
        reasoning_summary=f"ngpowers release promote batch ({', '.join(clean_svcs)}) -> {env_norm}",
        project_root=root,
        db_path=db_path,
    )
    if acp_res["decision"] == "DENY":
        return "", {
            "status": "DENY",
            "error_code": "gate_blocked",
            "reason": acp_res.get("reason", "Denied by ACP policy."),
        }, 1
    if acp_res["decision"] == "REQUIRE_HITL":
        batch_hitl: Dict[str, Any] = {
            "status": "WAITING_HITL",
            "error_code": "release_hitl_required",
            "approval_token": acp_res.get("approval_token", ""),
            "token_expires_at": acp_res.get("token_expires_at", ""),
            "target_resource": batch_scope,
            "services": clean_svcs,
            "risk_score": max_risk,
            "reason": acp_res.get("reason", ""),
            "trust_boundary_note": (
                "Local HITL-* is a pre-flight brake and audit correlation ID. "
                "Native CI protected environments / human reviewers remain authoritative for prod."
            ),
        }
        if batch_warnings:
            batch_hitl["risk_warnings"] = batch_warnings
        return "", batch_hitl, 2
    return "", None, 0

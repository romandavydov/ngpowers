"""Coordinated multi-service batch release-train promotion (`per_service` and `single_pipeline`)."""

from __future__ import annotations

import os
import time
from typing import Any, Callable, Dict, List, Optional

from ngpowers.core.acp_gate import is_kill_switch_active
from ngpowers.core.config import get_project_root, resolve_runtime_mode, validate_safe_identifier
from ngpowers.core.policy_engine import append_audit_event
from ngpowers.ops.change_risk_scoring import assess_change_risk
from ngpowers.ops.release_actions import _authorize_batch, promote_release
from ngpowers.ops.release_providers import ReleaseProvider, ReleaseProviderError, VALID_BATCH_MODES
from ngpowers.ops.release_verdict import build_release_verdict, summarize_verdict_for_llm
from ngpowers.ops.release_watch import (
    _consume_hitl_token,
    _is_valid_run_ref,
    _load_provider,
    watch_release,
)


def promote_batch_release(
    *,
    services: List[str],
    env: str = "prod",
    sha: str = "",
    digest: str = "",
    release_tag: str = "",
    ref: str = "",
    task_id: str = "",
    hitl_token: str = "",
    rollback_plan: str = "",
    base_ref: str = "",
    changed_files: Optional[List[str]] = None,
    provider_override: str = "",
    orchestrator: str = "",
    batch_mode: str = "",
    wait: bool = False,
    timeout_sec: Optional[int] = None,
    poll_interval_sec: Optional[float] = None,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
    provider_factory: Optional[Callable[..., ReleaseProvider]] = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    monotonic_fn: Callable[[], float] = time.monotonic,
) -> tuple[Dict[str, Any], int]:
    """Promote multiple services as a coordinated release-train batch (`per_service` or `single_pipeline`)."""
    clean_svcs: List[str] = []
    for raw in services:
        s = validate_safe_identifier(raw, "service")
        if s not in clean_svcs:
            clean_svcs.append(s)
    if not clean_svcs:
        return {"status": "error", "error_code": "release_config_invalid", "message": "At least one service is required."}, 1

    root = os.path.abspath(project_root or get_project_root())
    env_norm = str(env or "prod").strip().lower()

    ks = is_kill_switch_active(scope="agent", target_env=env_norm, project_root=root, db_path=db_path)
    if ks:
        return {
            "status": "DENY",
            "error_code": "gate_blocked",
            "reason": f"ACP kill-switch active for scope '{ks['scope']}': {ks['reason']}",
        }, 1

    provider, ci_cfg = _load_provider(provider_override, project_root=root, provider_factory=provider_factory)
    eff_batch_mode = (str(batch_mode or "").strip() or str(ci_cfg.get("batch_mode") or "per_service").strip()).lower()
    if eff_batch_mode not in VALID_BATCH_MODES:
        raise ReleaseProviderError(
            f"Invalid batch_mode '{eff_batch_mode}'. Allowed: {', '.join(sorted(VALID_BATCH_MODES))}.",
            error_code="release_config_invalid",
        )
    raw_orch = str(orchestrator or "").strip() or str(ci_cfg.get("batch_service") or "").strip()
    eff_orch = validate_safe_identifier(raw_orch, "orchestrator") if raw_orch else ""

    if eff_batch_mode == "per_service" and len(clean_svcs) == 1 and not eff_orch:
        return promote_release(
            service=clean_svcs[0],
            env=env,
            sha=sha,
            digest=digest,
            release_tag=release_tag,
            ref=ref,
            task_id=task_id,
            hitl_token=hitl_token,
            rollback_plan=rollback_plan,
            base_ref=base_ref,
            changed_files=changed_files,
            provider_override=provider_override,
            wait=wait,
            timeout_sec=timeout_sec,
            poll_interval_sec=poll_interval_sec,
            project_root=project_root,
            db_path=db_path,
            provider_factory=provider_factory,
            sleep_fn=sleep_fn,
            monotonic_fn=monotonic_fn,
        )

    batch_scope = f"batch:{clean_svcs[0]}+{len(clean_svcs) - 1}" if len(clean_svcs) > 1 else clean_svcs[0]
    max_risk = 0
    batch_warnings: List[str] = []
    for svc in clean_svcs:
        risk = assess_change_risk(
            service_id=svc,
            changed_files=changed_files,
            base_ref=base_ref,
            target_env=env_norm,
            task_id=task_id,
            rollback_plan_ref=rollback_plan,
            project_root=root,
            db_path=db_path,
        )
        for w in (risk.get("diff_warnings") or []):
            if w not in batch_warnings:
                batch_warnings.append(w)
        max_risk = max(max_risk, int(risk.get("risk_score", 0)))
        if risk.get("recommended_mode") == "RELEASE_FREEZE":
            batch_freeze: Dict[str, Any] = {
                "status": "RELEASE_FREEZE",
                "error_code": "gate_blocked",
                "service": svc,
                "risk_score": max_risk,
                "reason": f"Error budget exhausted for '{svc}' in '{env_norm}': batch promotion blocked.",
            }
            if batch_warnings:
                batch_freeze["risk_warnings"] = batch_warnings
            return batch_freeze, 3

    approval_id, auth_err, auth_rc = _authorize_batch(
        clean_svcs=clean_svcs,
        batch_scope=batch_scope,
        env_norm=env_norm,
        sha=sha,
        digest=digest,
        hitl_token=hitl_token,
        rollback_plan=rollback_plan,
        max_risk=max_risk,
        batch_warnings=batch_warnings,
        root=root,
        db_path=db_path,
    )
    if auth_err is not None:
        return auth_err, auth_rc

    if eff_batch_mode == "single_pipeline":
        trigger_svc = eff_orch or clean_svcs[0]
        run_ref = provider.trigger_promote(
            service=trigger_svc,
            env=env_norm,
            sha=sha,
            digest=digest,
            release_tag=release_tag,
            ref=ref,
            approval_id=approval_id,
            risk_score=max_risk,
            task_id=task_id,
            services=clean_svcs,
        )
        if not _is_valid_run_ref(run_ref):
            raise ReleaseProviderError(
                "CI provider returned an invalid or empty run reference.",
                error_code="release_provider_error",
            )
        run_refs = [{
            "service": trigger_svc,
            "run_id": run_ref.run_id,
            "provider": run_ref.provider,
            "pipeline_url": run_ref.pipeline_url,
            "job_url": run_ref.job_url,
        }]
        consume_err = _consume_hitl_token(
            approval_id,
            target_resource=batch_scope,
            target_env=env_norm,
            expected_action="deploy",
            expected_ref=digest or sha,
            expected_services=clean_svcs,
            project_root=root,
            db_path=db_path,
        )
        batch_audit_payload: Dict[str, Any] = {
            "provider": provider.provider_id,
            "batch_mode": "single_pipeline",
            "orchestrator": eff_orch,
            "services": clean_svcs,
            "env": env_norm,
            "ngp_approval_id": approval_id,
            "ngp_risk_score": max_risk,
            "runs": [run_ref.run_id],
        }
        if consume_err:
            batch_audit_payload["hitl_consume_error"] = consume_err.get("code", "")
        append_audit_event("release_batch_promoted", batch_audit_payload, project_root=root)
        if consume_err:
            consume_err["run_id"] = run_ref.run_id
            consume_err["runs"] = run_refs
            consume_err["pipeline_url"] = run_ref.pipeline_url
            return consume_err, 2
        if not wait:
            return {
                "status": "triggered",
                "mode": "batch",
                "batch_mode": "single_pipeline",
                "orchestrator": eff_orch,
                "provider": provider.provider_id,
                "env": env_norm,
                "run_id": run_ref.run_id,
                "services": clean_svcs,
                "runs": run_refs,
                "approval_id": approval_id,
                "risk_score": max_risk,
                **({"risk_warnings": batch_warnings} if batch_warnings else {}),
            }, 0

        wres = watch_release(
            service=trigger_svc,
            env=env_norm,
            run_id=run_ref.run_id,
            provider_override=provider_override,
            timeout_sec=timeout_sec,
            poll_interval_sec=poll_interval_sec,
            trigger_type="promote",
            commit_sha=sha,
            artifact_digest=digest,
            release_tag=release_tag,
            task_id=task_id,
            approval_id=approval_id,
            risk_score=max_risk,
            expected_services=clean_svcs,
            project_root=root,
            db_path=db_path,
            provider_factory=provider_factory,
            sleep_fn=sleep_fn,
            monotonic_fn=monotonic_fn,
        )
        wres.update({
            "mode": "batch",
            "batch_mode": "single_pipeline",
            "orchestrator": eff_orch,
            "env": env_norm,
            "services": clean_svcs,
            "runs": run_refs,
            "approval_id": approval_id,
            "risk_score": max_risk,
        })
        return wres, (0 if wres.get("status") == "succeeded" else 1)

    run_refs = []
    consumed = False
    try:
        for svc in clean_svcs:
            run_ref = provider.trigger_promote(
                service=svc,
                env=env_norm,
                sha=sha,
                digest=digest,
                release_tag=release_tag,
                ref=ref,
                approval_id=approval_id,
                risk_score=max_risk,
                task_id=task_id,
            )
            if not _is_valid_run_ref(run_ref):
                raise ReleaseProviderError(
                    f"CI provider returned an invalid or empty run reference for service '{svc}'.",
                    error_code="release_provider_error",
                )
            run_refs.append({
                "service": svc,
                "run_id": run_ref.run_id,
                "provider": run_ref.provider,
                "pipeline_url": run_ref.pipeline_url,
                "job_url": run_ref.job_url,
            })
            # Consume once the first external trigger succeeds so later failures cannot replay it.
            if approval_id and not consumed:
                consume_err = _consume_hitl_token(
                    approval_id,
                    target_resource=batch_scope,
                    target_env=env_norm,
                    expected_action="deploy",
                    expected_ref=digest or sha,
                    expected_services=clean_svcs,
                    project_root=root,
                    db_path=db_path,
                )
                if consume_err:
                    append_audit_event(
                        "release_batch_promoted",
                        {
                            "provider": provider.provider_id,
                            "batch_mode": "per_service",
                            "services": clean_svcs,
                            "env": env_norm,
                            "ngp_approval_id": approval_id,
                            "ngp_risk_score": max_risk,
                            "runs": [r["run_id"] for r in run_refs],
                            "hitl_consume_error": consume_err.get("code", ""),
                        },
                        project_root=root,
                    )
                    consume_err["runs"] = run_refs
                    return consume_err, 2
                consumed = True
    except Exception as exc:
        if run_refs:
            append_audit_event(
                "release_batch_promoted",
                {
                    "provider": provider.provider_id,
                    "batch_mode": "per_service",
                    "services": clean_svcs,
                    "triggered_services": [r["service"] for r in run_refs],
                    "env": env_norm,
                    "ngp_approval_id": approval_id,
                    "ngp_risk_score": max_risk,
                    "runs": [r["run_id"] for r in run_refs],
                    "partial_trigger_error": str(exc)[:200],
                },
                project_root=root,
            )
        raise

    append_audit_event(
        "release_batch_promoted",
        {
            "provider": provider.provider_id,
            "batch_mode": "per_service",
            "services": clean_svcs,
            "env": env_norm,
            "ngp_approval_id": approval_id,
            "ngp_risk_score": max_risk,
            "runs": [r["run_id"] for r in run_refs],
        },
        project_root=root,
    )

    if not wait:
        batch_trig: Dict[str, Any] = {
            "status": "triggered",
            "mode": "batch",
            "batch_mode": "per_service",
            "provider": provider.provider_id,
            "env": env_norm,
            "services": clean_svcs,
            "runs": run_refs,
            "approval_id": approval_id,
            "risk_score": max_risk,
        }
        if batch_warnings:
            batch_trig["risk_warnings"] = batch_warnings
        return batch_trig, 0

    svc_entries: List[Dict[str, Any]] = []
    triages: Dict[str, Any] = {}
    for item in run_refs:
        svc = item["service"]
        wres = watch_release(
            service=svc,
            env=env_norm,
            run_id=item["run_id"],
            provider_override=provider_override,
            timeout_sec=timeout_sec,
            poll_interval_sec=poll_interval_sec,
            trigger_type="promote",
            commit_sha=sha,
            artifact_digest=digest,
            release_tag=release_tag,
            task_id=task_id,
            approval_id=approval_id,
            risk_score=max_risk,
            project_root=root,
            db_path=db_path,
            provider_factory=provider_factory,
            sleep_fn=sleep_fn,
            monotonic_fn=monotonic_fn,
        )
        v_svcs = (wres.get("verdict") or {}).get("services") or []
        if v_svcs:
            svc_entries.append(v_svcs[0])
        else:
            svc_entries.append({
                "name": svc,
                "status": wres.get("status", "failed"),
                "commit_sha": sha,
                "release_tag": release_tag,
                "artifact_digest": digest,
                "previous_digest": "",
                "task_ids": [task_id] if task_id else [],
                "rollout_verified": wres.get("status") == "succeeded",
                "verify_method": "rollout_status" if wres.get("status") == "succeeded" else "none",
                "rollback_triggered": wres.get("status") == "rolled_back",
                "rollback_status": "succeeded" if wres.get("status") == "rolled_back" else "not_required",
                "error_summary": None,
            })
        if wres.get("triage"):
            triages[svc] = wres["triage"]

    batch_verdict = build_release_verdict(
        service=clean_svcs[0],
        env=env_norm,
        provider=provider.provider_id,
        run_id=",".join(r["run_id"] for r in run_refs)[:120],
        trigger_type="promote",
        runtime_mode=resolve_runtime_mode(root, env=env_norm) or None,
        approval={
            "ngp_approval_id": approval_id,
            "ngp_risk_score": max_risk,
            "mechanism": "hitl_token" if approval_id else "none",
            "ci_approver": "",
        } if (approval_id or max_risk) else None,
        services=svc_entries,
    )
    summary = summarize_verdict_for_llm(batch_verdict)
    agg_state = batch_verdict["status"]
    out: Dict[str, Any] = {
        "status": agg_state,
        "mode": "batch",
        "batch_mode": "per_service",
        "provider": provider.provider_id,
        "env": env_norm,
        "services": clean_svcs,
        "runs": run_refs,
        "verdict": summary,
        "approval_id": approval_id,
        "risk_score": max_risk,
    }
    if triages:
        out["triage_by_service"] = triages
    if agg_state != "succeeded":
        out["error_code"] = "release_provider_error"
    return out, (0 if agg_state == "succeeded" else 1)

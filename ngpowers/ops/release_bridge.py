#!/usr/bin/env python3
"""
release_bridge.py - CI/CD-agnostic Release Bridge CLI (`ngpowers release`).
Triggers, watches (0 LLM tokens while polling), triages failing CI logs (<= 2 KB),
verifies ACP HITL tokens, auto-ingests ReleaseVerdict v1 into state.db, and audits config.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from typing import Any, Callable, Dict, List, Optional

from ngpowers.core.acp_gate import evaluate_acp_action, is_kill_switch_active, verify_hitl_token
from ngpowers.core.config import (
    bootstrap_framework_paths,
    get_project_root,
    get_pslc_ci_config,
    get_pslc_config,
    resolve_runtime_mode,
    validate_safe_identifier,
)
from ngpowers.core.execution_backend import GuardrailsMiddleware
from ngpowers.core.policy_engine import append_audit_event
from ngpowers.core.telemetry import AgentTelemetry
from ngpowers.ops.change_risk import assess_change_risk
from ngpowers.ops.deployments_repo import ingest_release_verdict
from ngpowers.ops.ops_triage import compress_ops_context
from ngpowers.ops.release_providers import (
    ReleaseProvider,
    ReleaseProviderError,
    VALID_BATCH_MODES,
    create_provider,
    normalize_provider_name,
    validate_ci_config,
)
from ngpowers.ops.release_verdict import (
    build_release_verdict,
    extract_verdict_from_log,
    summarize_verdict_for_llm,
)

bootstrap_framework_paths()

_MAX_LOG_TAIL_BYTES = 256 * 1024
_MAX_LOG_TAIL_LINES = 500
_RE_CI_ERROR = re.compile(
    r"(ErrImagePull|ImagePullBackOff|CrashLoopBackOff|OOMKilled|Step failed|"
    r"Permission denied|denied:\s*requested access|non-zero exit|error\[E\d+\]|"
    r"\bFAIL:|Timeout waiting for rollout|\bFATAL\b|\bERROR\b|\bEXCEPTION\b)",
    re.IGNORECASE,
)


def _estimate_tokens(text: str) -> int:
    return max(0, len(text or "") // 4)


def _safe_filename_slug(raw: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", str(raw or "run")).strip("-._")
    return cleaned[:64] or "run"


def triage_ci_logs(
    raw_log: str,
    *,
    service_id: str = "",
    run_id: str = "",
    project_root: Optional[str] = None,
) -> Dict[str, Any]:
    """Compress raw CI logs to top-3 redacted root-cause errors (<= 2 KB) with ROI telemetry."""
    t0 = time.perf_counter()
    root = os.path.abspath(project_root or get_project_root())
    guard = GuardrailsMiddleware(project_root=root)

    full_text = str(raw_log or "")
    raw_tokens = _estimate_tokens(full_text)
    raw_bytes = full_text.encode("utf-8", errors="replace")
    if len(raw_bytes) > _MAX_LOG_TAIL_BYTES:
        full_text = raw_bytes[-_MAX_LOG_TAIL_BYTES:].decode("utf-8", errors="replace")
    lines = full_text.splitlines()
    if len(lines) > _MAX_LOG_TAIL_LINES:
        lines = lines[-_MAX_LOG_TAIL_LINES:]
    tail_text = "\n".join(lines)

    redacted_tail = guard.sanitize_input(guard.redact_text(tail_text))

    # Persist redacted tail for optional human inspection
    log_rel = ""
    if redacted_tail.strip():
        logs_dir = os.path.join(root, ".ngpowers", "logs")
        os.makedirs(logs_dir, exist_ok=True)
        fname = f"release-{_safe_filename_slug(run_id or service_id)}.log"
        log_abs = os.path.join(logs_dir, fname)
        try:
            with open(log_abs, "w", encoding="utf-8") as fh:
                fh.write(redacted_tail)
            log_rel = os.path.relpath(log_abs, root).replace("\\", "/")
        except OSError:
            log_rel = ""

    top_errors: List[str] = []
    seen = set()

    # Reuse ops_triage compression first
    if redacted_tail.strip():
        try:
            digest = compress_ops_context(redacted_tail, service_id=service_id or "release", project_root=root)
            for item in (digest.get("top_signatures") or []):
                msg = (
                    str(item.get("signature") or item.get("sample") or item.get("pattern") or item).strip()
                    if isinstance(item, dict)
                    else str(item).strip()
                )
                msg = guard.sanitize_input(guard.redact_text(msg))[:200]
                key = msg.lower()
                if msg and key not in seen:
                    seen.add(key)
                    top_errors.append(msg)
                if len(top_errors) >= 3:
                    break
        except Exception:
            pass

    # Supplement with CI-specific failure patterns from tail
    if len(top_errors) < 3:
        for ln in reversed(redacted_tail.splitlines()):
            s = ln.strip()
            if not s or not _RE_CI_ERROR.search(s):
                continue
            clipped = s[:200]
            key = clipped.lower()
            if key not in seen:
                seen.add(key)
                top_errors.append(clipped)
            if len(top_errors) >= 3:
                break

    # Final fallback: last non-empty lines
    if not top_errors:
        for ln in reversed(redacted_tail.splitlines()):
            s = ln.strip()
            if s:
                top_errors.append(s[:200])
                if len(top_errors) >= 3:
                    break

    result = {
        "stage": "ci_pipeline",
        "code": "release_provider_error" if top_errors else "unknown",
        "top_errors": top_errors[:3],
        "log_path": log_rel,
    }
    compressed_tokens = _estimate_tokens(json.dumps(result, ensure_ascii=False))
    duration_ms = max(0, round((time.perf_counter() - t0) * 1000))
    try:
        AgentTelemetry(project_root=root).record_span(
            "release.log_triage",
            duration_ms=duration_ms,
            status="OK",
            attributes={
                "service_id": service_id,
                "raw_tokens_estimated": raw_tokens,
                "compressed_tokens_estimated": compressed_tokens,
                "tokens_saved": max(0, raw_tokens - compressed_tokens),
            },
            emit_remote=False,
        )
    except Exception:
        pass
    return result


def _load_provider(
    provider_override: str = "",
    project_root: Optional[str] = None,
    provider_factory: Optional[Callable[..., ReleaseProvider]] = None,
) -> tuple[ReleaseProvider, Dict[str, Any]]:
    root = os.path.abspath(project_root or get_project_root())
    ci_cfg = get_pslc_ci_config(root)
    validation = validate_ci_config(ci_cfg)
    if not validation["valid"]:
        raise ReleaseProviderError(
            f"Invalid pslc.ci configuration: {'; '.join(validation['errors'])}",
            error_code="release_config_invalid",
        )
    eff_name = (provider_override or "").strip() or str(ci_cfg.get("provider") or "").strip()
    if not eff_name:
        raise ReleaseProviderError(
            "No CI release provider configured. Set pslc.ci.provider in .ngpowers/config.yml or pass --provider.",
            error_code="release_config_invalid",
        )
    factory = provider_factory or create_provider
    return factory(eff_name, ci_cfg, root), ci_cfg


def watch_release(
    *,
    service: str,
    env: str = "prod",
    run_id: str,
    provider_override: str = "",
    timeout_sec: Optional[int] = None,
    poll_interval_sec: Optional[float] = None,
    trigger_type: str = "promote",
    commit_sha: str = "",
    artifact_digest: str = "",
    release_tag: str = "",
    task_id: str = "",
    approval_id: str = "",
    risk_score: Optional[int] = None,
    started_at: str = "",
    expected_services: Optional[List[str]] = None,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
    provider_factory: Optional[Callable[..., ReleaseProvider]] = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    monotonic_fn: Callable[[], float] = time.monotonic,
) -> Dict[str, Any]:
    """Blockingly poll an external CI release run (0 LLM tokens while waiting) and auto-ingest verdict."""
    t0 = monotonic_fn()
    root = os.path.abspath(project_root or get_project_root())
    provider, ci_cfg = _load_provider(provider_override, project_root=root, provider_factory=provider_factory)

    eff_timeout = max(1, int(timeout_sec if timeout_sec is not None else (ci_cfg.get("watch_timeout_sec") or 900)))
    interval = max(0.01, float(poll_interval_sec if poll_interval_sec is not None else (ci_cfg.get("poll_interval_sec") or 10)))
    deadline = t0 + eff_timeout
    cur_run_id = str(run_id or "").strip()
    last_status = None
    timed_out = False
    polls = 0

    while True:
        polls += 1
        last_status = provider.get_status(service=service, env=env, run_id=cur_run_id)
        if last_status.updated_run_id:
            cur_run_id = last_status.updated_run_id
        if last_status.is_terminal:
            break
        remaining = deadline - monotonic_fn()
        if remaining <= 0:
            timed_out = True
            break
        sleep_fn(min(interval, remaining))
        interval = min(60.0, interval * 1.5)

    raw_logs = ""
    verdict: Optional[Dict[str, Any]] = None
    verdict_source = "none"
    if not timed_out:
        fetch_res_fn = getattr(provider, "fetch_verdict_result", None)
        if callable(fetch_res_fn):
            try:
                vres = fetch_res_fn(service=service, env=env, run_id=cur_run_id)
                verdict = vres.verdict
                verdict_source = str(vres.source or ("artifact" if verdict is not None else "none"))
                raw_logs = str(vres.raw_logs or "")
            except Exception:
                verdict = None
                verdict_source = "none"
        else:
            try:
                verdict = provider.fetch_verdict(service=service, env=env, run_id=cur_run_id)
                if verdict is not None:
                    verdict_source = "artifact"
            except Exception:
                verdict = None
                verdict_source = "none"
        if verdict is None and not raw_logs:
            try:
                raw_logs = provider.fetch_logs(service=service, env=env, run_id=cur_run_id) or ""
                verdict = extract_verdict_from_log(raw_logs)
                if verdict is not None:
                    verdict_source = "log_marker"
            except Exception:
                verdict = None

    final_state = "timed_out" if timed_out else (last_status.state if last_status else "failed")
    triage: Optional[Dict[str, Any]] = None
    if final_state in ("failed", "timed_out", "rolled_back"):
        if not raw_logs and not timed_out:
            try:
                raw_logs = provider.fetch_logs(service=service, env=env, run_id=cur_run_id) or ""
            except Exception:
                raw_logs = ""
        if raw_logs.strip():
            triage = triage_ci_logs(raw_logs, service_id=service, run_id=cur_run_id, project_root=root)

    if verdict is None:
        verdict_source = "synthesized"
        approval_obj = None
        if approval_id or risk_score is not None or (last_status and last_status.ci_approver):
            approval_obj = {
                "ngp_approval_id": approval_id,
                "ngp_risk_score": risk_score,
                "mechanism": "protected_env" if (last_status and last_status.ci_approver) else ("hitl_token" if approval_id else "none"),
                "ci_approver": last_status.ci_approver if last_status else "",
            }
        err_summary = None
        if triage and triage.get("top_errors"):
            err_summary = {
                "stage": triage.get("stage", "ci_pipeline"),
                "code": triage.get("code", "release_provider_error"),
                "top_errors": triage["top_errors"],
            }
        elif timed_out:
            err_summary = {
                "stage": "watch",
                "code": "release_timeout",
                "top_errors": [f"Release run '{cur_run_id}' exceeded watch timeout of {eff_timeout}s."],
            }
        elif last_status and last_status.error_message:
            err_summary = {
                "stage": "ci_pipeline",
                "code": "release_provider_error",
                "top_errors": [last_status.error_message[:200]],
            }
        elapsed = max(0, round(monotonic_fn() - t0))
        synth_services = None
        if expected_services:
            clean_exp = [str(s).strip() for s in expected_services if str(s).strip()]
            if clean_exp:
                synth_services = [
                    {
                        "name": svc_name,
                        "status": final_state,
                        "commit_sha": commit_sha,
                        "release_tag": release_tag,
                        "artifact_digest": artifact_digest,
                        "previous_digest": "",
                        "task_ids": [task_id] if task_id else [],
                        "rollout_verified": final_state == "succeeded",
                        "verify_method": "rollout_status" if final_state == "succeeded" else "none",
                        "rollback_triggered": trigger_type == "rollback" or final_state == "rolled_back",
                        "rollback_status": "succeeded" if final_state == "rolled_back" else "not_required",
                        "error_summary": err_summary,
                    }
                    for svc_name in clean_exp
                ]
        verdict = build_release_verdict(
            service=service,
            env=env,
            provider=provider.provider_id,
            run_id=cur_run_id,
            status=final_state,
            trigger_type=trigger_type,
            commit_sha=commit_sha,
            release_tag=release_tag,
            artifact_digest=artifact_digest,
            task_ids=[task_id] if task_id else [],
            rollout_verified=final_state == "succeeded",
            verify_method="rollout_status" if final_state == "succeeded" else "none",
            rollback_triggered=trigger_type == "rollback" or final_state == "rolled_back",
            rollback_status="succeeded" if final_state == "rolled_back" else "not_required",
            runtime_mode=resolve_runtime_mode(root, env=env) or None,
            started_at=started_at or None,
            duration_sec=elapsed,
            pipeline_url=(last_status.pipeline_url if last_status else "") or None,
            job_url=(last_status.job_url if last_status else "") or None,
            approval=approval_obj,
            error_summary=err_summary,
            services=synth_services,
        )

    ingest_res = ingest_release_verdict(verdict, source="ci_api", project_root=root, db_path=db_path)
    eff_verdict = ingest_res.get("verdict") if ingest_res.get("status") == "ingested" else verdict
    summary = summarize_verdict_for_llm(eff_verdict)
    elapsed_ms = max(0, round((monotonic_fn() - t0) * 1000))

    raw_log_bytes = 0
    raw_log_bytes_source = "unavailable"
    if raw_logs:
        raw_log_bytes = len(raw_logs.encode("utf-8", errors="replace"))
        raw_log_bytes_source = "fetched_log"
    elif not timed_out and verdict_source == "artifact":
        size_fn = getattr(provider, "get_log_size_bytes", None)
        if callable(size_fn):
            try:
                sz_res = size_fn(service=service, env=env, run_id=cur_run_id)
                if isinstance(sz_res, tuple) and len(sz_res) == 2 and int(sz_res[0] or 0) > 0:
                    raw_log_bytes = int(sz_res[0])
                    raw_log_bytes_source = str(sz_res[1] or "head_content_length")
            except Exception:
                pass

    verdict_tokens = _estimate_tokens(json.dumps(eff_verdict, ensure_ascii=False, separators=(",", ":")))
    summary_tokens = _estimate_tokens(json.dumps(summary, ensure_ascii=False, separators=(",", ":")))
    raw_tokens = max(0, raw_log_bytes // 4)
    tokens_saved = max(0, raw_tokens - summary_tokens) if raw_log_bytes > 0 else 0
    polls_offloaded = polls

    try:
        AgentTelemetry(project_root=root).record_span(
            "release.watch",
            duration_ms=elapsed_ms,
            status="OK" if final_state == "succeeded" else "ERROR",
            task_id=task_id or None,
            attributes={
                "provider": provider.provider_id,
                "env": env,
                "final_state": final_state,
                "polls": polls,
                "polls_offloaded": polls_offloaded,
                "verdict_source": verdict_source,
                "verdict_tokens_estimated": verdict_tokens,
                "summary_tokens_estimated": summary_tokens,
                "raw_log_bytes_source": raw_log_bytes_source,
                "raw_tokens_estimated": raw_tokens,
                "tokens_saved": tokens_saved,
            },
            emit_remote=False,
        )
    except Exception:
        pass

    out: Dict[str, Any] = {
        "status": "timed_out" if timed_out else final_state,
        "provider": provider.provider_id,
        "run_id": cur_run_id,
        "polls": polls,
        "polls_offloaded": polls_offloaded,
        "duration_ms": elapsed_ms,
        "verdict_source": verdict_source,
        "verdict_tokens_estimated": verdict_tokens,
        "summary_tokens_estimated": summary_tokens,
        "raw_log_bytes_source": raw_log_bytes_source,
        "raw_tokens_estimated": raw_tokens,
        "tokens_saved": tokens_saved,
        "verdict": summary,
        "ingested": ingest_res.get("status") == "ingested",
        "recorded_count": ingest_res.get("recorded_count", 0),
        "deduplicated_count": ingest_res.get("deduplicated_count", 0),
    }
    if triage:
        out["triage"] = triage
    if timed_out:
        out["error_code"] = "release_timeout"
    elif final_state != "succeeded":
        out["error_code"] = "release_provider_error"
    return out


def _is_valid_run_ref(run_ref: Any) -> bool:
    return run_ref is not None and bool(str(getattr(run_ref, "run_id", "") or "").strip())


def _consume_hitl_token(
    approval_id: str,
    *,
    target_resource: str,
    target_env: str,
    expected_action: str,
    expected_ref: str,
    expected_services: Optional[List[str]] = None,
    project_root: str,
    db_path: Optional[str],
) -> Optional[Dict[str, Any]]:
    """Consume a pre-validated HITL token after trigger success; return error payload on race/failure."""
    if not approval_id:
        return None
    tok_res = verify_hitl_token(
        approval_id,
        target_resource=target_resource,
        target_env=target_env,
        consume=True,
        expected_action=expected_action,
        expected_ref=expected_ref,
        expected_services=expected_services,
        project_root=project_root,
        db_path=db_path,
    )
    if tok_res.get("valid"):
        return None
    return {
        "status": "INVALID_HITL_TOKEN",
        "error_code": "release_hitl_required",
        "code": tok_res.get("code", "INVALID_TOKEN"),
        "message": tok_res.get("message", "HITL token rejected."),
    }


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
        target_env=env_norm,
        task_id=task_id,
        rollback_plan_ref=rollback_plan or to_ref,
        project_root=root,
        db_path=db_path,
    )
    risk_score = int(risk.get("risk_score", 0))
    if action_kind == "promote" and risk.get("recommended_mode") == "RELEASE_FREEZE":
        return {
            "status": "RELEASE_FREEZE",
            "error_code": "gate_blocked",
            "risk_score": risk_score,
            "reason": "Error budget exhausted in target environment: feature promotion blocked (rollbacks remain allowed).",
        }, 3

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
            return {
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
            }, 2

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

    return {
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
    }, 0


def promote_release(**kwargs: Any) -> tuple[Dict[str, Any], int]:
    return _execute_release_action(action_kind="promote", **kwargs)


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
    for svc in clean_svcs:
        risk = assess_change_risk(
            service_id=svc,
            target_env=env_norm,
            task_id=task_id,
            rollback_plan_ref=rollback_plan,
            project_root=root,
            db_path=db_path,
        )
        max_risk = max(max_risk, int(risk.get("risk_score", 0)))
        if risk.get("recommended_mode") == "RELEASE_FREEZE":
            return {
                "status": "RELEASE_FREEZE",
                "error_code": "gate_blocked",
                "service": svc,
                "risk_score": max_risk,
                "reason": f"Error budget exhausted for '{svc}' in '{env_norm}': batch promotion blocked.",
            }, 3

    approval_id = ""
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
            return {
                "status": "INVALID_HITL_TOKEN",
                "error_code": "release_hitl_required",
                "code": tok_res.get("code", "INVALID_TOKEN"),
                "message": tok_res.get("message", "HITL token rejected."),
            }, 2
        approval_id = hitl_token.strip()
    else:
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
            return {
                "status": "DENY",
                "error_code": "gate_blocked",
                "reason": acp_res.get("reason", "Denied by ACP policy."),
            }, 1
        if acp_res["decision"] == "REQUIRE_HITL":
            return {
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
            }, 2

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
        return {
            "status": "triggered",
            "mode": "batch",
            "batch_mode": "per_service",
            "provider": provider.provider_id,
            "env": env_norm,
            "services": clean_svcs,
            "runs": run_refs,
            "approval_id": approval_id,
            "risk_score": max_risk,
        }, 0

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


def rollback_release(**kwargs: Any) -> tuple[Dict[str, Any], int]:
    return _execute_release_action(action_kind="rollback", **kwargs)


def release_status(
    *,
    service: str,
    env: str = "prod",
    run_id: str = "",
    provider_override: str = "",
    project_root: Optional[str] = None,
    provider_factory: Optional[Callable[..., ReleaseProvider]] = None,
) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    provider, _ = _load_provider(provider_override, project_root=root, provider_factory=provider_factory)
    st = provider.get_status(service=service, env=env, run_id=run_id)
    return {
        "provider": st.provider,
        "service": service,
        "env": env,
        "run_id": st.updated_run_id or st.run_id,
        "state": st.state,
        "is_terminal": st.is_terminal,
        "raw_status": st.raw_status,
        "pipeline_url": st.pipeline_url,
        "job_url": st.job_url,
        "ci_approver": st.ci_approver,
        "error_message": st.error_message,
    }


def release_doctor(
    *,
    provider_override: str = "",
    check_remote: bool = False,
    project_root: Optional[str] = None,
    provider_factory: Optional[Callable[..., ReleaseProvider]] = None,
) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    pslc_cfg = get_pslc_config(root) or {}
    ci_cfg = get_pslc_ci_config(root)
    val = validate_ci_config(ci_cfg)
    envs_cfg = pslc_cfg.get("environments") if isinstance(pslc_cfg.get("environments"), dict) else {}
    env_modes = {k: resolve_runtime_mode(root, env=k) for k in sorted(envs_cfg.keys() or ("local", "stage", "prod"))}

    report: Dict[str, Any] = {
        "valid": val["valid"],
        "provider": normalize_provider_name(provider_override or val.get("provider") or ""),
        "batch_mode": str(ci_cfg.get("batch_mode") or "per_service"),
        "batch_service": str(ci_cfg.get("batch_service") or ""),
        "errors": list(val["errors"]),
        "warnings": list(val["warnings"]),
        "environment_runtime_modes": env_modes,
        "credentials": {},
    }
    if val["valid"] and report["provider"]:
        try:
            provider, _ = _load_provider(provider_override, project_root=root, provider_factory=provider_factory)
            resolve_ref_fn = getattr(provider, "resolve_default_ref", None)
            if callable(resolve_ref_fn):
                report["default_ref"] = resolve_ref_fn("")
            report["credentials"] = provider.credential_env_report()
            if check_remote:
                cred_res = provider.check_credentials()
                report["remote_check"] = {
                    "ok": cred_res.ok,
                    "message": cred_res.message,
                    "scopes": list(cred_res.scopes),
                    "warnings": list(cred_res.warnings),
                    "capabilities": dict(getattr(cred_res, "capabilities", None) or {}),
                }
                report["warnings"].extend(cred_res.warnings)
        except ReleaseProviderError as exc:
            report["errors"].append(str(exc))
            report["valid"] = False
    return report


def release_ingest_file(
    file_path: str,
    *,
    source: str = "local_file",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    abs_p = file_path if os.path.isabs(file_path) else os.path.join(root, file_path)
    if not os.path.isfile(abs_p):
        return {"status": "error", "error_code": "file_not_found", "message": f"Verdict file not found: {file_path}"}
    try:
        with open(abs_p, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        return {"status": "error", "error_code": "release_verdict_invalid", "message": f"Failed to parse verdict JSON: {exc}"}
    res = ingest_release_verdict(data, source=source, project_root=root, db_path=db_path)
    if res.get("status") == "ingested":
        res["verdict"] = summarize_verdict_for_llm(res["verdict"])
    return res


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers CI/CD-Agnostic Release Bridge")
    sub = parser.add_subparsers(dest="action", required=True)

    p_doc = sub.add_parser("doctor", help="Validate pslc.ci config, env vars, and runtime modes")
    p_doc.add_argument("--provider", default="", help="Override configured provider")
    p_doc.add_argument("--check-remote", action="store_true", help="Verify scoped token against remote CI API")
    p_doc.add_argument("--json", action="store_true", help="Output JSON")

    p_st = sub.add_parser("status", help="Inspect external CI release status")
    p_st.add_argument("--service", required=True)
    p_st.add_argument("--env", default="prod")
    p_st.add_argument("--run", default="", dest="run_id")
    p_st.add_argument("--provider", default="")
    p_st.add_argument("--json", action="store_true")

    p_pr = sub.add_parser("promote", help="Trigger an immutable artifact promotion in CI")
    p_pr.add_argument("--service", default="", help="Single target service ID")
    p_pr.add_argument("--services", nargs="*", default=[], help="Multiple service IDs for batch release-train promotion")
    p_pr.add_argument("--orchestrator", default="", help="CI orchestrator service key for single_pipeline batch mode")
    p_pr.add_argument(
        "--batch-mode",
        default="",
        choices=["", "per_service", "single_pipeline"],
        help="Override pslc.ci.batch_mode for batch promotion",
    )
    p_pr.add_argument("--env", default="prod")
    p_pr.add_argument("--sha", default="")
    p_pr.add_argument("--digest", default="")
    p_pr.add_argument("--tag", default="", dest="release_tag")
    p_pr.add_argument("--ref", default="")
    p_pr.add_argument("--task", default="")
    p_pr.add_argument("--rollback", default="", help="Rollback plan ref")
    p_pr.add_argument("--hitl-token", default="")
    p_pr.add_argument("--provider", default="")
    p_pr.add_argument("--wait", action="store_true")
    p_pr.add_argument("--timeout", type=int, default=None)
    p_pr.add_argument("--json", action="store_true")

    p_wt = sub.add_parser("watch", help="Blockingly poll CI run (0 LLM tokens) and auto-ingest verdict")
    p_wt.add_argument("--service", required=True)
    p_wt.add_argument("--env", default="prod")
    p_wt.add_argument("--run", required=True, dest="run_id")
    p_wt.add_argument("--timeout", type=int, default=None)
    p_wt.add_argument("--provider", default="")
    p_wt.add_argument("--task", default="")
    p_wt.add_argument("--json", action="store_true")

    p_rb = sub.add_parser("rollback", help="Trigger deterministic rollback in CI")
    p_rb.add_argument("--service", required=True)
    p_rb.add_argument("--env", default="prod")
    p_rb.add_argument("--to", default="", dest="to_ref")
    p_rb.add_argument("--ref", default="", help="Git branch/ref override for CI rollback trigger")
    p_rb.add_argument("--task", default="")
    p_rb.add_argument("--hitl-token", default="")
    p_rb.add_argument("--provider", default="")
    p_rb.add_argument("--wait", action="store_true")
    p_rb.add_argument("--timeout", type=int, default=None)
    p_rb.add_argument("--json", action="store_true")

    p_in = sub.add_parser("ingest", help="Validate and ingest a ReleaseVerdict v1 JSON file")
    p_in.add_argument("--file", required=True)
    p_in.add_argument("--source", default="local_file", choices=["local_file", "ci_api"])
    p_in.add_argument("--json", action="store_true")

    args = parser.parse_args()
    try:
        if args.action == "doctor":
            res = release_doctor(provider_override=args.provider, check_remote=args.check_remote)
            rc = 0 if res.get("valid") else 1
        elif args.action == "status":
            res = release_status(service=args.service, env=args.env, run_id=args.run_id, provider_override=args.provider)
            rc = 0
        elif args.action == "promote":
            if args.service and args.services:
                parser.error(
                    "Cannot combine --service and --services. Use --service for single-service promote, "
                    "or --services (with optional --orchestrator / pslc.ci.batch_service) for batch promote."
                )
            if args.services:
                eff_mode = args.batch_mode or ("single_pipeline" if args.orchestrator else "")
                res, rc = promote_batch_release(
                    services=list(args.services),
                    env=args.env,
                    sha=args.sha,
                    digest=args.digest,
                    release_tag=args.release_tag,
                    ref=args.ref,
                    task_id=args.task,
                    rollback_plan=args.rollback,
                    hitl_token=args.hitl_token,
                    provider_override=args.provider,
                    orchestrator=args.orchestrator,
                    batch_mode=eff_mode,
                    wait=args.wait,
                    timeout_sec=args.timeout,
                )
            elif args.service and (args.orchestrator or args.batch_mode == "single_pipeline"):
                res, rc = promote_batch_release(
                    services=[args.service],
                    env=args.env,
                    sha=args.sha,
                    digest=args.digest,
                    release_tag=args.release_tag,
                    ref=args.ref,
                    task_id=args.task,
                    rollback_plan=args.rollback,
                    hitl_token=args.hitl_token,
                    provider_override=args.provider,
                    orchestrator=args.orchestrator,
                    batch_mode="single_pipeline",
                    wait=args.wait,
                    timeout_sec=args.timeout,
                )
            elif args.service:
                res, rc = promote_release(
                    service=args.service,
                    env=args.env,
                    sha=args.sha,
                    digest=args.digest,
                    release_tag=args.release_tag,
                    ref=args.ref,
                    task_id=args.task,
                    rollback_plan=args.rollback,
                    hitl_token=args.hitl_token,
                    provider_override=args.provider,
                    wait=args.wait,
                    timeout_sec=args.timeout,
                )
            else:
                parser.error("promote requires --service or --services")
        elif args.action == "watch":
            res = watch_release(
                service=args.service,
                env=args.env,
                run_id=args.run_id,
                timeout_sec=args.timeout,
                provider_override=args.provider,
                task_id=args.task,
            )
            rc = 0 if res.get("status") == "succeeded" else 1
        elif args.action == "rollback":
            res, rc = rollback_release(
                service=args.service,
                env=args.env,
                to_ref=args.to_ref,
                ref=args.ref,
                task_id=args.task,
                hitl_token=args.hitl_token,
                provider_override=args.provider,
                wait=args.wait,
                timeout_sec=args.timeout,
            )
        else:
            res = release_ingest_file(args.file, source=args.source)
            rc = 0 if res.get("status") == "ingested" else 1
    except ReleaseProviderError as exc:
        res = {"status": "error", "error_code": exc.error_code, "message": str(exc)}
        rc = 1

    if rc != 0 and isinstance(res, dict) and res.get("error_code"):
        try:
            from ngpowers.core.telemetry_remote import set_last_cli_error_code
            set_last_cli_error_code(str(res["error_code"]))
        except Exception:
            pass
    print(json.dumps(res, indent=2, ensure_ascii=False))
    sys.exit(rc)


if __name__ == "__main__":
    main()

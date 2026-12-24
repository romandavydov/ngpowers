"""CI release watcher (0 LLM tokens while polling), log triage, and HITL token helpers."""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Callable, Dict, List, Optional

from ngpowers.core.acp_gate import verify_hitl_token
from ngpowers.core.config import get_project_root, get_pslc_ci_config, resolve_runtime_mode
from ngpowers.core.execution_backend import GuardrailsMiddleware
from ngpowers.core.telemetry import AgentTelemetry
from ngpowers.ops.deployments_repo import ingest_release_verdict
from ngpowers.ops.ops_triage import compress_ops_context
from ngpowers.ops.release_providers import (
    ReleaseProvider,
    ReleaseProviderError,
    create_provider,
    validate_ci_config,
)
from ngpowers.ops.release_verdict import (
    build_release_verdict,
    extract_verdict_from_log,
    summarize_verdict_for_llm,
)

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

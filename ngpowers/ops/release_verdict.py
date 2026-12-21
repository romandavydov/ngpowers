#!/usr/bin/env python3
"""
release_verdict.py - ReleaseVerdict v1 schema validator, log-marker extractor,
builder, and LLM-budgeted summarizer (zero external dependencies).
"""

from __future__ import annotations

import copy
import json
import re
import urllib.parse
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ngpowers.core.execution_backend import GuardrailsMiddleware

SCHEMA_VERSION = "1.0"
SINGLE_MAX_BYTES = 2048
BATCH_MAX_BYTES = 16384
LLM_SUMMARY_MAX_BYTES = 2048
MAX_ERROR_ITEMS = 3
MAX_ERROR_ITEM_CHARS = 200
MAX_ERROR_STR_CHARS = 500

LOG_MARKER_PREFIX = "NGP_RELEASE_VERDICT_V1:"
LOG_MARKER_BEGIN = "NGP_RELEASE_VERDICT_V1_BEGIN"
LOG_MARKER_END = "NGP_RELEASE_VERDICT_V1_END"

VALID_PROVIDERS = frozenset({
    "github_actions",
    "gitea_actions",
    "gitlab_ci",
    "jenkins",
    "bitbucket_pipelines",
    "custom_cli",
    "manual",
})
VALID_MODES = frozenset({"single", "batch"})
VALID_TRIGGER_TYPES = frozenset({"promote", "rollback", "auto_deploy", "hotfix"})
VALID_TOP_STATUSES = frozenset({
    "succeeded",
    "partial_failure",
    "failed",
    "rolled_back",
    "canceled",
    "timed_out",
})
VALID_SERVICE_STATUSES = frozenset({
    "succeeded",
    "failed",
    "rolled_back",
    "skipped",
    "canceled",
    "timed_out",
})
VALID_VERIFY_METHODS = frozenset({
    "rollout_status",
    "healthz",
    "passive_smoke",
    "slo_window",
    "none",
})
VALID_ROLLBACK_STATUSES = frozenset({"not_required", "succeeded", "failed"})
VALID_APPROVAL_MECHANISMS = frozenset({"protected_env", "manual_job", "hitl_token", "none"})
VALID_RUNTIME_MODES = frozenset({
    "kubernetes",
    "docker_compose",
    "docker_swarm",
    "systemd",
    "release_artifact",
    "local_dev",
})

_RE_HEX_SHA = re.compile(r"^[0-9a-fA-F]{7,40}$")
_RE_DIGEST = re.compile(r"^sha256:[0-9a-fA-F]{12,64}$")
_RE_SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@/-]{0,127}$")
_RE_ENV_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _validate_url(value: Any, field: str, errors: List[str]) -> Optional[str]:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        errors.append(f"{field} must be a URL string or null.")
        return None
    raw = value.strip()
    if len(raw) > 512:
        errors.append(f"{field} exceeds 512 characters.")
        return None
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        errors.append(f"{field} must use http:// or https:// scheme with a valid host.")
        return None
    if parsed.username or parsed.password:
        errors.append(f"{field} must not contain embedded userinfo credentials.")
        return None
    return raw


def _sanitize_error_summary(raw: Any, guard: GuardrailsMiddleware, errors: List[str], field: str) -> Any:
    if raw is None or raw == "":
        return None
    if isinstance(raw, str):
        cleaned = guard.sanitize_input(guard.redact_text(raw.strip()))
        return cleaned[:MAX_ERROR_STR_CHARS] if cleaned else None
    if isinstance(raw, dict):
        stage = guard.sanitize_input(guard.redact_text(str(raw.get("stage") or "").strip()))[:64]
        code = guard.sanitize_input(guard.redact_text(str(raw.get("code") or "").strip()))[:64]
        top_raw = raw.get("top_errors")
        top_list: List[str] = []
        if top_raw is not None:
            if not isinstance(top_raw, list):
                errors.append(f"{field}.top_errors must be a list of strings.")
            else:
                for item in top_raw[:MAX_ERROR_ITEMS]:
                    txt = guard.sanitize_input(guard.redact_text(str(item or "").strip()))
                    if txt:
                        top_list.append(txt[:MAX_ERROR_ITEM_CHARS])
        return {"stage": stage, "code": code, "top_errors": top_list}
    errors.append(f"{field} must be null, a string, or an object with stage/code/top_errors.")
    return None


def compute_aggregate_status(services: Sequence[Dict[str, Any]], mode: str = "single") -> str:
    """Compute deterministic top-level status from per-service statuses."""
    statuses = [str(s.get("status") or "").strip().lower() for s in services]
    if not statuses:
        return "failed"
    if mode == "single":
        st = statuses[0]
        return st if st in VALID_TOP_STATUSES else "failed"

    active = [st for st in statuses if st != "skipped"]
    if not active:
        return "succeeded"
    unique = set(active)
    if unique == {"succeeded"}:
        return "succeeded"
    if unique == {"rolled_back"}:
        return "rolled_back"
    if unique == {"canceled"}:
        return "canceled"
    if unique == {"timed_out"}:
        return "timed_out"
    if "succeeded" in unique:
        return "partial_failure"
    if "rolled_back" in unique and len(unique) > 1:
        return "partial_failure"
    if "timed_out" in unique and "failed" not in unique:
        return "timed_out"
    if "canceled" in unique and "failed" not in unique:
        return "canceled"
    return "failed"


def validate_release_verdict(
    data: Any,
    *,
    raw_bytes: Optional[int] = None,
    project_root: Optional[str] = None,
) -> Tuple[bool, List[str], Dict[str, Any]]:
    """Validate and sanitize a ReleaseVerdict v1 payload."""
    errors: List[str] = []
    if not isinstance(data, dict):
        return False, ["ReleaseVerdict payload must be a JSON object."], {}

    guard = GuardrailsMiddleware(project_root=project_root)

    if str(data.get("schema_version") or "") != SCHEMA_VERSION:
        errors.append(f"schema_version must be '{SCHEMA_VERSION}'.")

    release_id = str(data.get("release_id") or "").strip()
    if not release_id or len(release_id) > 128:
        errors.append("release_id is required (1..128 chars).")

    mode = str(data.get("mode") or "").strip().lower()
    if mode not in VALID_MODES:
        errors.append(f"mode must be one of {sorted(VALID_MODES)}.")

    trigger_type = str(data.get("trigger_type") or "").strip().lower()
    if trigger_type not in VALID_TRIGGER_TYPES:
        errors.append(f"trigger_type must be one of {sorted(VALID_TRIGGER_TYPES)}.")

    env_name = str(data.get("env") or "").strip().lower()
    if not env_name or not _RE_ENV_NAME.match(env_name):
        errors.append("env must be a safe environment identifier (1..64 chars).")

    runtime_mode_raw = data.get("runtime_mode")
    runtime_mode: Optional[str] = None
    if runtime_mode_raw not in (None, ""):
        rm = str(runtime_mode_raw).strip().lower()
        if rm not in VALID_RUNTIME_MODES:
            errors.append(f"runtime_mode '{rm}' is invalid.")
        else:
            runtime_mode = rm

    provider = str(data.get("provider") or "").strip().lower()
    if provider not in VALID_PROVIDERS:
        errors.append(f"provider must be one of {sorted(VALID_PROVIDERS)}.")

    run_id = str(data.get("run_id") or "").strip()[:128]

    status = str(data.get("status") or "").strip().lower()
    if status not in VALID_TOP_STATUSES:
        errors.append(f"status must be one of {sorted(VALID_TOP_STATUSES)}.")

    dur_raw = data.get("duration_sec")
    duration_sec: Optional[int] = None
    if dur_raw is not None:
        if isinstance(dur_raw, bool) or not isinstance(dur_raw, int) or dur_raw < 0:
            errors.append("duration_sec must be a non-negative integer or null.")
        else:
            duration_sec = dur_raw

    pipeline_url = _validate_url(data.get("pipeline_url"), "pipeline_url", errors)
    job_url = _validate_url(data.get("job_url"), "job_url", errors)

    approval_raw = data.get("approval")
    approval: Optional[Dict[str, Any]] = None
    if approval_raw is not None:
        if not isinstance(approval_raw, dict):
            errors.append("approval must be an object or null.")
        else:
            mech = str(approval_raw.get("mechanism") or "none").strip().lower()
            if mech not in VALID_APPROVAL_MECHANISMS:
                errors.append(f"approval.mechanism '{mech}' is invalid.")
            risk_raw = approval_raw.get("ngp_risk_score")
            risk_score: Optional[int] = None
            if risk_raw is not None:
                if isinstance(risk_raw, bool) or not isinstance(risk_raw, int) or not (0 <= risk_raw <= 100):
                    errors.append("approval.ngp_risk_score must be an integer 0..100 or null.")
                else:
                    risk_score = risk_raw
            approval = {
                "ngp_approval_id": guard.redact_text(str(approval_raw.get("ngp_approval_id") or "").strip())[:64],
                "ngp_risk_score": risk_score,
                "mechanism": mech if mech in VALID_APPROVAL_MECHANISMS else "none",
                "ci_approver": guard.redact_text(str(approval_raw.get("ci_approver") or "").strip())[:128],
            }

    services_raw = data.get("services")
    sanitized_services: List[Dict[str, Any]] = []
    if not isinstance(services_raw, list) or len(services_raw) == 0:
        errors.append("services must be a non-empty list.")
    else:
        for idx, item in enumerate(services_raw):
            prefix = f"services[{idx}]"
            if not isinstance(item, dict):
                errors.append(f"{prefix} must be an object.")
                continue
            name = str(item.get("name") or "").strip()
            if not name or not _RE_SAFE_NAME.match(name) or ".." in name:
                errors.append(f"{prefix}.name must be a safe service identifier.")
            svc_status = str(item.get("status") or "").strip().lower()
            if svc_status not in VALID_SERVICE_STATUSES:
                errors.append(f"{prefix}.status '{svc_status}' is invalid.")
            commit_sha = str(item.get("commit_sha") or "").strip()
            if commit_sha and not _RE_HEX_SHA.match(commit_sha):
                errors.append(f"{prefix}.commit_sha must be 7..40 hex chars when provided.")
            artifact_digest = str(item.get("artifact_digest") or "").strip()
            if artifact_digest and not _RE_DIGEST.match(artifact_digest):
                errors.append(f"{prefix}.artifact_digest must match sha256:<hex> when provided.")
            previous_digest = str(item.get("previous_digest") or "").strip()
            if previous_digest and not _RE_DIGEST.match(previous_digest):
                errors.append(f"{prefix}.previous_digest must match sha256:<hex> when provided.")
            verify_method = str(item.get("verify_method") or "none").strip().lower()
            if verify_method not in VALID_VERIFY_METHODS:
                errors.append(f"{prefix}.verify_method '{verify_method}' is invalid.")
            rb_status = str(item.get("rollback_status") or "not_required").strip().lower()
            if rb_status not in VALID_ROLLBACK_STATUSES:
                errors.append(f"{prefix}.rollback_status '{rb_status}' is invalid.")
            task_ids_raw = item.get("task_ids") or []
            if not isinstance(task_ids_raw, list):
                errors.append(f"{prefix}.task_ids must be a list of strings.")
                task_ids: List[str] = []
            else:
                task_ids = [str(t).strip()[:64] for t in task_ids_raw if str(t).strip()][:10]
            svc_err = _sanitize_error_summary(item.get("error_summary"), guard, errors, f"{prefix}.error_summary")
            sanitized_services.append({
                "name": name,
                "status": svc_status,
                "commit_sha": commit_sha,
                "release_tag": str(item.get("release_tag") or "").strip()[:128],
                "artifact_digest": artifact_digest,
                "previous_digest": previous_digest,
                "task_ids": task_ids,
                "rollout_verified": bool(item.get("rollout_verified", False)),
                "verify_method": verify_method,
                "rollback_triggered": bool(item.get("rollback_triggered", False)),
                "rollback_status": rb_status,
                "error_summary": svc_err,
            })

    if mode == "single" and sanitized_services:
        if len(sanitized_services) != 1:
            errors.append("mode='single' requires exactly 1 entry in services[].")
        if status == "partial_failure":
            errors.append("status='partial_failure' is forbidden when mode='single'.")
        if status in VALID_TOP_STATUSES and sanitized_services[0]["status"] != status:
            errors.append(
                f"mode='single' status '{status}' must match services[0].status '{sanitized_services[0]['status']}'."
            )

    top_err = _sanitize_error_summary(data.get("error_summary"), guard, errors, "error_summary")
    omitted_raw = data.get("services_omitted")
    services_omitted = 0
    if omitted_raw is not None:
        if isinstance(omitted_raw, bool) or not isinstance(omitted_raw, int) or omitted_raw < 0:
            errors.append("services_omitted must be a non-negative integer.")
        else:
            services_omitted = omitted_raw

    normalized: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "release_id": release_id,
        "mode": mode,
        "trigger_type": trigger_type,
        "env": env_name,
        "runtime_mode": runtime_mode,
        "provider": provider,
        "run_id": run_id,
        "status": status,
        "started_at": str(data.get("started_at") or "").strip() or None,
        "finished_at": str(data.get("finished_at") or "").strip() or None,
        "duration_sec": duration_sec,
        "pipeline_url": pipeline_url,
        "job_url": job_url,
        "approval": approval,
        "services": sanitized_services,
        "error_summary": top_err,
    }
    if services_omitted > 0:
        normalized["services_omitted"] = services_omitted

    size_limit = SINGLE_MAX_BYTES if mode == "single" else BATCH_MAX_BYTES
    effective_bytes = raw_bytes if raw_bytes is not None else len(
        json.dumps(normalized, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )
    if effective_bytes > size_limit:
        errors.append(
            f"ReleaseVerdict payload size {effective_bytes} bytes exceeds limit {size_limit} bytes for mode='{mode}'."
        )

    return len(errors) == 0, errors, normalized


def extract_verdict_from_log(log_text: str) -> Optional[Dict[str, Any]]:
    """Extract the last ReleaseVerdict v1 JSON object from CI stdout/logs."""
    if not log_text:
        return None
    candidate: Optional[Dict[str, Any]] = None

    # 1. Single-line marker: NGP_RELEASE_VERDICT_V1:{...}
    for line in log_text.splitlines():
        idx = line.find(LOG_MARKER_PREFIX)
        if idx == -1:
            continue
        raw_json = line[idx + len(LOG_MARKER_PREFIX):].strip()
        if not raw_json.startswith("{"):
            continue
        try:
            obj = json.loads(raw_json)
            if isinstance(obj, dict) and str(obj.get("schema_version") or "") == SCHEMA_VERSION:
                candidate = obj
        except ValueError:
            continue

    # 2. Fenced marker block: NGP_RELEASE_VERDICT_V1_BEGIN ... NGP_RELEASE_VERDICT_V1_END
    begin_idx = log_text.rfind(LOG_MARKER_BEGIN)
    if begin_idx != -1:
        end_idx = log_text.find(LOG_MARKER_END, begin_idx + len(LOG_MARKER_BEGIN))
        if end_idx != -1:
            block = log_text[begin_idx + len(LOG_MARKER_BEGIN):end_idx].strip()
            try:
                obj = json.loads(block)
                if isinstance(obj, dict) and str(obj.get("schema_version") or "") == SCHEMA_VERSION:
                    candidate = obj
            except ValueError:
                pass

    return candidate


def summarize_verdict_for_llm(verdict: Dict[str, Any], max_bytes: int = LLM_SUMMARY_MAX_BYTES) -> Dict[str, Any]:
    """Return a compact JSON-serializable summary guaranteed to fit within `max_bytes` UTF-8 bytes."""
    summary: Dict[str, Any] = copy.deepcopy(verdict)

    def _encoded_len(obj: Dict[str, Any]) -> int:
        return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))

    if _encoded_len(summary) <= max_bytes:
        return summary

    # Prioritize failing/rolled_back/timed_out entries first when truncating batch verdicts.
    services = list(summary.get("services") or [])
    priority_order = {
        "failed": 0,
        "timed_out": 1,
        "rolled_back": 2,
        "canceled": 3,
        "succeeded": 4,
        "skipped": 5,
    }
    services.sort(key=lambda s: priority_order.get(str(s.get("status") or ""), 6))
    existing_omitted = int(summary.get("services_omitted") or 0)

    compact_svcs: List[Dict[str, Any]] = []
    for svc in services:
        compact_svcs.append({
            "name": svc.get("name", ""),
            "status": svc.get("status", ""),
            "commit_sha": str(svc.get("commit_sha") or "")[:12],
            "artifact_digest": str(svc.get("artifact_digest") or "")[:23],
            "rollback_status": svc.get("rollback_status", "not_required"),
            "error_summary": svc.get("error_summary"),
        })

    kept: List[Dict[str, Any]] = []
    for item in compact_svcs:
        trial = dict(summary)
        trial["services"] = kept + [item]
        omitted = existing_omitted + (len(compact_svcs) - len(kept) - 1)
        if omitted > 0:
            trial["services_omitted"] = omitted
        else:
            trial.pop("services_omitted", None)
        if _encoded_len(trial) <= max_bytes:
            kept.append(item)
        else:
            break

    summary["services"] = kept
    omitted_final = existing_omitted + (len(compact_svcs) - len(kept))
    if omitted_final > 0:
        summary["services_omitted"] = omitted_final
    if _encoded_len(summary) > max_bytes:
        summary.pop("approval", None)
        summary.pop("pipeline_url", None)
        summary.pop("job_url", None)
        if _encoded_len(summary) > max_bytes:
            summary["services"] = []
            summary["services_omitted"] = existing_omitted + len(compact_svcs)
            err = summary.get("error_summary")
            if isinstance(err, dict) and err.get("top_errors"):
                err["top_errors"] = [str(x)[:80] for x in err["top_errors"][:1]]
    return summary


def build_release_verdict(
    *,
    service: str,
    env: str,
    provider: str = "manual",
    run_id: str = "",
    status: str = "succeeded",
    trigger_type: str = "promote",
    commit_sha: str = "",
    release_tag: str = "",
    artifact_digest: str = "",
    previous_digest: str = "",
    task_ids: Optional[List[str]] = None,
    rollout_verified: bool = True,
    verify_method: str = "healthz",
    rollback_triggered: bool = False,
    rollback_status: str = "not_required",
    runtime_mode: Optional[str] = None,
    started_at: Optional[str] = None,
    finished_at: Optional[str] = None,
    duration_sec: Optional[int] = 0,
    pipeline_url: Optional[str] = None,
    job_url: Optional[str] = None,
    approval: Optional[Dict[str, Any]] = None,
    error_summary: Any = None,
    release_id: str = "",
    services: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Construct a canonical ReleaseVerdict v1 dictionary."""
    now_iso = _utc_now_iso()
    eff_provider = provider if provider in VALID_PROVIDERS else "custom_cli"
    eff_run_id = str(run_id or "").strip()
    eff_rel_id = release_id.strip() or f"{eff_provider}:{eff_run_id or now_iso}:{env}"

    if services:
        svc_list = list(services)
        mode = "single" if len(svc_list) == 1 else "batch"
        agg_status = compute_aggregate_status(svc_list, mode=mode)
    else:
        eff_st = status if status in VALID_SERVICE_STATUSES else "failed"
        svc_list = [{
            "name": service,
            "status": eff_st,
            "commit_sha": commit_sha,
            "release_tag": release_tag,
            "artifact_digest": artifact_digest,
            "previous_digest": previous_digest,
            "task_ids": list(task_ids or []),
            "rollout_verified": bool(rollout_verified),
            "verify_method": verify_method if verify_method in VALID_VERIFY_METHODS else "none",
            "rollback_triggered": bool(rollback_triggered),
            "rollback_status": rollback_status if rollback_status in VALID_ROLLBACK_STATUSES else "not_required",
            "error_summary": error_summary,
        }]
        mode = "single"
        agg_status = eff_st

    return {
        "schema_version": SCHEMA_VERSION,
        "release_id": eff_rel_id,
        "mode": mode,
        "trigger_type": trigger_type if trigger_type in VALID_TRIGGER_TYPES else "promote",
        "env": str(env).strip().lower(),
        "runtime_mode": runtime_mode or None,
        "provider": eff_provider,
        "run_id": eff_run_id,
        "status": agg_status,
        "started_at": started_at or now_iso,
        "finished_at": finished_at or now_iso,
        "duration_sec": max(0, int(duration_sec or 0)),
        "pipeline_url": pipeline_url or None,
        "job_url": job_url or None,
        "approval": approval,
        "services": svc_list,
        "error_summary": error_summary,
    }

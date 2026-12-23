#!/usr/bin/env python3
"""
base.py - Shared contracts, dataclasses, and fail-closed config validator
for pluggable CI/CD release providers.
"""

from __future__ import annotations

import abc
import os
import re
import urllib.parse
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from ngpowers.core.config import _read_raw_project_config
from ngpowers.core.network import http_request_direct
from ngpowers.events.config import _scan_literal_secrets, _split_argv

TERMINAL_STATES = frozenset({"succeeded", "failed", "canceled", "rolled_back", "timed_out"})
VALID_BATCH_MODES = frozenset({"per_service", "single_pipeline"})
_RE_SAFE_VAR_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_RE_SAFE_SERVICE_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@/-]{0,127}$")
_RE_CONTENT_RANGE = re.compile(r"^bytes\s+\d+-\d+/(\d+)$", re.IGNORECASE)
_BINARY_LOG_CONTENT_TYPES = ("zip", "gzip", "octet-stream")
VALID_CI_PROVIDERS = frozenset({
    "github_actions",
    "gitea_actions",
    "gitlab_ci",
    "jenkins",
    "bitbucket_pipelines",
    "custom_cli",
})
VALID_PROVIDER_INPUTS = VALID_CI_PROVIDERS | frozenset({
    "github",
    "gitea",
    "forgejo",
    "gitverse",
    "gitlab",
    "bitbucket",
    "custom",
})


class ReleaseProviderError(RuntimeError):
    """Typed error raised by CI/CD release providers mapped to canonical telemetry error codes."""

    def __init__(self, message: str, *, error_code: str = "release_provider_error", status_code: int = 0):
        super().__init__(message)
        self.error_code = error_code
        self.status_code = status_code


@dataclass(frozen=True)
class ReleaseRunRef:
    provider: str
    run_id: str
    service: str
    env: str
    pipeline_url: str = ""
    job_url: str = ""
    raw_meta: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ReleaseRunStatus:
    provider: str
    run_id: str
    state: str  # queued | running | succeeded | failed | canceled | rolled_back | timed_out | unknown
    raw_status: str = ""
    pipeline_url: str = ""
    job_url: str = ""
    updated_run_id: str = ""
    ci_approver: str = ""
    error_message: str = ""

    @property
    def is_terminal(self) -> bool:
        return self.state in TERMINAL_STATES


@dataclass(frozen=True)
class VerdictFetchResult:
    verdict: Optional[Dict[str, Any]]
    source: str = "none"  # artifact | log_marker | none
    raw_logs: str = ""


@dataclass(frozen=True)
class CredentialCheckResult:
    ok: bool
    provider: str
    message: str
    warnings: Tuple[str, ...] = ()
    scopes: Tuple[str, ...] = ()
    capabilities: Dict[str, Any] = field(default_factory=dict)


_CLEARABLE_SERVICE_OVERRIDE_KEYS = frozenset({
    "default_workflow",
    "rollback_workflow",
    "services_var",
})


def resolve_service_ci_config(ci_cfg: Dict[str, Any], service_id: str = "") -> Dict[str, Any]:
    """Merge top-level `pslc.ci` with optional per-service overrides under `pslc.ci.services.<svc>`.

    Omitted keys and `None` inherit the top-level value. Explicit empty-string (`""`)
    overrides are preserved for clearable keys (`default_workflow`, `rollback_workflow`,
    `services_var`) so a service/orchestrator entry can opt out of a top-level setting.
    """
    merged = dict(ci_cfg or {})
    services_map = merged.get("services")
    if service_id and isinstance(services_map, dict):
        svc_override = services_map.get(service_id)
        if isinstance(svc_override, dict):
            for k, v in svc_override.items():
                if v is None:
                    continue
                if v == "" and k not in _CLEARABLE_SERVICE_OVERRIDE_KEYS:
                    continue
                merged[k] = v
    return merged


def probe_http_log_size_via_range(
    http_fn: Callable[..., Any],
    url: str,
    *,
    timeout: int = 5,
    token_env: str = "",
    auth_scheme: str = "Bearer",
    basic_user_env: str = "",
    headers: Optional[Dict[str, str]] = None,
    follow_redirects: bool = False,
    reject_binary: bool = False,
) -> Optional[int]:
    """Probe uncompressed log size via a bounded 1-byte Range GET when HEAD omits Content-Length."""
    req_headers = dict(headers or {})
    req_headers["Range"] = "bytes=0-0"
    call_kwargs: Dict[str, Any] = {
        "method": "GET",
        "token_env": token_env,
        "auth_scheme": auth_scheme,
        "headers": req_headers,
        "timeout": timeout,
        "expect_json": False,
        "max_response_bytes": 1,
    }
    if basic_user_env:
        call_kwargs["basic_user_env"] = basic_user_env
    if follow_redirects:
        call_kwargs["follow_redirects"] = True
    _data, err, meta = http_fn(url, **call_kwargs)
    if err or int(meta.get("status_code") or 0) != 206:
        return None
    hdrs = {str(k).lower(): str(v) for k, v in (meta.get("headers") or {}).items()}
    if reject_binary:
        ctype = hdrs.get("content-type", "").lower()
        if any(tok in ctype for tok in _BINARY_LOG_CONTENT_TYPES):
            return None
    content_range = hdrs.get("content-range", "").strip()
    match = _RE_CONTENT_RANGE.match(content_range)
    if match:
        total = int(match.group(1))
        return total if total > 0 else None
    return None


def _is_loopback_host(host: str) -> bool:
    h = (host or "").strip().lower().strip("[]")
    return h in ("localhost", "127.0.0.1", "::1")


def validate_ci_config(ci_cfg: Any) -> Dict[str, Any]:
    """Fail-closed validator for `pslc.ci` configuration."""
    errors: List[str] = []
    warnings: List[str] = []

    if not isinstance(ci_cfg, dict):
        return {"valid": False, "errors": ["`pslc.ci` must be a mapping."], "warnings": [], "provider": ""}

    # Reject any literal secrets/tokens anywhere inside pslc.ci
    _scan_literal_secrets(ci_cfg, "pslc.ci", errors)

    provider = str(ci_cfg.get("provider") or "").strip().lower()
    if provider and provider not in VALID_PROVIDER_INPUTS:
        errors.append(
            f"Invalid pslc.ci.provider '{provider}'. Allowed: {', '.join(sorted(VALID_CI_PROVIDERS))} "
            "(aliases: github, gitea, forgejo, gitverse, gitlab, bitbucket, custom)."
        )

    def _validate_base_url(val: Any, path_label: str) -> str:
        url_str = str(val or "").strip()
        if not url_str:
            return ""
        parsed = urllib.parse.urlparse(url_str)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            errors.append(f"Invalid {path_label} '{url_str}': only http:// or https:// URLs with host are allowed.")
        elif parsed.username or parsed.password:
            errors.append(f"{path_label} must not contain embedded credentials; use user_env/token_env.")
        elif parsed.scheme == "http" and not _is_loopback_host(parsed.hostname or ""):
            warnings.append(f"{path_label} '{url_str}' uses plaintext HTTP; prefer HTTPS outside localhost.")
        return url_str

    def _validate_services_var(val: Any, path_label: str) -> None:
        var_str = str(val or "").strip()
        if var_str and not _RE_SAFE_VAR_NAME.match(var_str):
            errors.append(
                f"Invalid {path_label} '{var_str}': must match ^[A-Za-z_][A-Za-z0-9_]{{0,63}}$."
            )

    def _validate_custom_cli(val: Any, path_label: str) -> None:
        if val is None:
            return
        if not isinstance(val, dict):
            errors.append(f"{path_label} must be a mapping of action -> argv command.")
            return
        for action_key, cmd_val in val.items():
            if cmd_val in (None, "", []):
                continue
            _, cmd_err = _split_argv(cmd_val)
            if cmd_err:
                errors.append(f"{path_label}.{action_key}: unsafe command ({cmd_err})")

    def _validate_default_ref(val: Any, path_label: str) -> None:
        if val in (None, ""):
            return
        if not isinstance(val, str):
            errors.append(f"{path_label} must be a non-empty string.")
            return
        ref_str = val.strip()
        if any(ord(ch) < 32 or ch.isspace() for ch in ref_str) or ".." in ref_str:
            errors.append(f"Invalid {path_label} '{ref_str}': whitespace, control chars, and '..' are not allowed.")

    base_url = _validate_base_url(ci_cfg.get("base_url"), "pslc.ci.base_url")
    if provider in ("gitea", "forgejo", "gitverse", "gitea_actions", "jenkins") and not base_url:
        warnings.append(f"pslc.ci.provider='{provider}' normally requires pslc.ci.base_url.")

    batch_mode = str(ci_cfg.get("batch_mode") or "").strip().lower()
    if batch_mode and batch_mode not in VALID_BATCH_MODES:
        errors.append(
            f"Invalid pslc.ci.batch_mode '{batch_mode}'. Allowed: {', '.join(sorted(VALID_BATCH_MODES))}."
        )

    batch_service = str(ci_cfg.get("batch_service") or "").strip()
    if batch_service and (not _RE_SAFE_SERVICE_KEY.match(batch_service) or ".." in batch_service):
        errors.append(f"Invalid pslc.ci.batch_service '{batch_service}': must be a safe service identifier.")

    _validate_services_var(ci_cfg.get("services_var"), "pslc.ci.services_var")
    _validate_default_ref(ci_cfg.get("default_ref"), "pslc.ci.default_ref")
    _validate_custom_cli(ci_cfg.get("custom_cli"), "pslc.ci.custom_cli")

    services_map = ci_cfg.get("services")
    if isinstance(services_map, dict):
        for svc_key, svc_val in services_map.items():
            if isinstance(svc_val, dict):
                prefix = f"pslc.ci.services.{svc_key}"
                _validate_base_url(svc_val.get("base_url"), f"{prefix}.base_url")
                _validate_services_var(svc_val.get("services_var"), f"{prefix}.services_var")
                _validate_default_ref(svc_val.get("default_ref"), f"{prefix}.default_ref")
                _validate_custom_cli(svc_val.get("custom_cli"), f"{prefix}.custom_cli")

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "provider": provider,
    }


def _env_var_status(env_name: str) -> Dict[str, Any]:
    name = str(env_name or "").strip()
    if not name:
        return {"env": "", "configured": False, "is_set": False}
    return {"env": name, "configured": True, "is_set": bool(os.environ.get(name, "").strip())}


class ReleaseProvider(abc.ABC):
    """Abstract base class implemented by every CI/CD release provider adapter."""

    provider_id: str = ""

    def __init__(
        self,
        ci_cfg: Dict[str, Any],
        project_root: str,
        http_fn: Optional[Callable[..., Any]] = None,
    ):
        self.ci_cfg = dict(ci_cfg or {})
        self.project_root = os.path.abspath(project_root)
        self.http_fn = http_fn or http_request_direct

    def service_cfg(self, service: str) -> Dict[str, Any]:
        return resolve_service_ci_config(self.ci_cfg, service)

    def resolve_default_ref(self, service: str = "", explicit_ref: str = "") -> str:
        """Resolve git ref deterministically without scanning local git subdirectories."""
        eff_explicit = str(explicit_ref or "").strip()
        if eff_explicit:
            return eff_explicit
        cfg_ref = str(self.service_cfg(service).get("default_ref") or "").strip()
        if cfg_ref:
            return cfg_ref
        try:
            raw_cfg = _read_raw_project_config(self.project_root)
            if isinstance(raw_cfg, dict):
                git_cfg = raw_cfg.get("git")
                if isinstance(git_cfg, dict):
                    tb = str(git_cfg.get("target_branch") or "").strip()
                    if tb:
                        return tb
        except Exception:
            pass
        return "main"

    def _batch_vars(self, service: str, services: Optional[List[str]]) -> Dict[str, str]:
        if not services:
            return {}
        clean = [str(s).strip() for s in services if str(s).strip()]
        if not clean:
            return {}
        joined = ",".join(clean)
        out: Dict[str, str] = {
            "NGP_SERVICES": joined,
            "NGP_BATCH_MODE": "single_pipeline",
        }
        services_var = str(self.service_cfg(service).get("services_var") or "").strip()
        if services_var and _RE_SAFE_VAR_NAME.match(services_var):
            out[services_var] = joined
        return out

    def _timeout(self) -> int:
        return max(5, min(60, int(self.ci_cfg.get("http_timeout_sec", 15) or 15)))

    @abc.abstractmethod
    def trigger_promote(
        self,
        *,
        service: str,
        env: str,
        sha: str = "",
        digest: str = "",
        release_tag: str = "",
        ref: str = "",
        approval_id: str = "",
        risk_score: Optional[int] = None,
        task_id: str = "",
        services: Optional[List[str]] = None,
    ) -> ReleaseRunRef:
        raise NotImplementedError

    @abc.abstractmethod
    def trigger_rollback(
        self,
        *,
        service: str,
        env: str,
        to_ref: str = "",
        ref: str = "",
        approval_id: str = "",
        risk_score: Optional[int] = None,
        task_id: str = "",
    ) -> ReleaseRunRef:
        raise NotImplementedError

    @abc.abstractmethod
    def get_status(self, *, service: str, env: str, run_id: str = "") -> ReleaseRunStatus:
        raise NotImplementedError

    def fetch_verdict(self, *, service: str, env: str, run_id: str) -> Optional[Dict[str, Any]]:
        """Attempt to download and parse ReleaseVerdict v1 from CI artifacts or log markers."""
        return None

    def fetch_verdict_result(self, *, service: str, env: str, run_id: str) -> VerdictFetchResult:
        """Fetch ReleaseVerdict v1 along with its exact source ('artifact' | 'log_marker' | 'none')."""
        v = self.fetch_verdict(service=service, env=env, run_id=run_id)
        return VerdictFetchResult(verdict=v, source="artifact" if v is not None else "none", raw_logs="")

    def get_log_size_bytes(self, *, service: str, env: str, run_id: str) -> Optional[Tuple[int, str]]:
        """Return optional `(uncompressed_bytes, source_label)` without downloading full raw logs."""
        return None

    def fetch_logs(self, *, service: str, env: str, run_id: str) -> str:
        """Fetch bounded CI job logs for triage and marker extraction."""
        return ""

    def check_credentials(self) -> CredentialCheckResult:
        tok_env = str(self.ci_cfg.get("token_env") or "").strip()
        if tok_env and not os.environ.get(tok_env, "").strip():
            return CredentialCheckResult(
                ok=False,
                provider=self.provider_id,
                message=f"Environment variable '{tok_env}' is not set.",
            )
        return CredentialCheckResult(
            ok=True,
            provider=self.provider_id,
            message="Local credential configuration present.",
        )

    def credential_env_report(self) -> Dict[str, Any]:
        return {
            "token": _env_var_status(str(self.ci_cfg.get("token_env") or "")),
            "user": _env_var_status(str(self.ci_cfg.get("user_env") or "")),
        }

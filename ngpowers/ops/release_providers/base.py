#!/usr/bin/env python3
"""
base.py - Shared contracts, dataclasses, and fail-closed config validator
for pluggable CI/CD release providers.
"""

from __future__ import annotations

import abc
import os
import urllib.parse
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from ngpowers.core.network import http_request_direct
from ngpowers.events.config import _scan_literal_secrets, _split_argv

TERMINAL_STATES = frozenset({"succeeded", "failed", "canceled", "rolled_back", "timed_out"})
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
class CredentialCheckResult:
    ok: bool
    provider: str
    message: str
    warnings: Tuple[str, ...] = ()
    scopes: Tuple[str, ...] = ()


def resolve_service_ci_config(ci_cfg: Dict[str, Any], service_id: str = "") -> Dict[str, Any]:
    """Merge top-level `pslc.ci` with optional per-service overrides under `pslc.ci.services.<svc>`."""
    merged = dict(ci_cfg or {})
    services_map = merged.get("services")
    if service_id and isinstance(services_map, dict):
        svc_override = services_map.get(service_id)
        if isinstance(svc_override, dict):
            for k, v in svc_override.items():
                if v not in (None, ""):
                    merged[k] = v
    return merged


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

    base_url = str(ci_cfg.get("base_url") or "").strip()
    if base_url:
        parsed = urllib.parse.urlparse(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            errors.append(f"Invalid pslc.ci.base_url '{base_url}': only http:// or https:// URLs with host are allowed.")
        elif parsed.username or parsed.password:
            errors.append("pslc.ci.base_url must not contain embedded credentials; use user_env/token_env.")
        elif parsed.scheme == "http" and not _is_loopback_host(parsed.hostname or ""):
            warnings.append(f"pslc.ci.base_url '{base_url}' uses plaintext HTTP; prefer HTTPS outside localhost.")

    if provider in ("gitea", "forgejo", "gitverse", "gitea_actions", "jenkins") and not base_url:
        warnings.append(f"pslc.ci.provider='{provider}' normally requires pslc.ci.base_url.")

    custom_cli = ci_cfg.get("custom_cli")
    if custom_cli is not None:
        if not isinstance(custom_cli, dict):
            errors.append("pslc.ci.custom_cli must be a mapping of action -> argv command.")
        else:
            for action_key, cmd_val in custom_cli.items():
                if cmd_val in (None, "", []):
                    continue
                _, cmd_err = _split_argv(cmd_val)
                if cmd_err:
                    errors.append(f"pslc.ci.custom_cli.{action_key}: unsafe command ({cmd_err})")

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
    ) -> ReleaseRunRef:
        raise NotImplementedError

    @abc.abstractmethod
    def trigger_rollback(
        self,
        *,
        service: str,
        env: str,
        to_ref: str = "",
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

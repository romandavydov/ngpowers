#!/usr/bin/env python3
"""
custom_cli.py - Universal shell-free `custom_cli` release provider adapter.
Supports SourceCraft, Azure DevOps, TeamCity, Buildkite, Argo Workflows, or proprietary
enterprise CI systems using declarative argv arrays (`shell=False`) and typed `NGP_*` env vars.
"""

from __future__ import annotations

import json
import os
import subprocess
from typing import Any, Dict, List, Optional, Tuple

from ngpowers.events.config import _split_argv
from ngpowers.ops.release_providers.base import (
    CredentialCheckResult,
    ReleaseProvider,
    ReleaseProviderError,
    ReleaseRunRef,
    ReleaseRunStatus,
    VerdictFetchResult,
    _RE_SAFE_VAR_NAME,
)
from ngpowers.ops.release_verdict import extract_verdict_from_log

_STATE_MAP = {
    "queued": "queued",
    "pending": "queued",
    "waiting": "queued",
    "running": "running",
    "in_progress": "running",
    "success": "succeeded",
    "succeeded": "succeeded",
    "passed": "succeeded",
    "ok": "succeeded",
    "failure": "failed",
    "failed": "failed",
    "error": "failed",
    "rolled_back": "rolled_back",
    "canceled": "canceled",
    "cancelled": "canceled",
    "aborted": "canceled",
    "timed_out": "timed_out",
    "timeout": "timed_out",
}


class CustomCliProvider(ReleaseProvider):
    """Executes user-declared shell-free CLI commands with typed `NGP_*` env variables."""

    provider_id = "custom_cli"

    def _commands_map(self, service: str) -> Dict[str, Any]:
        cfg = self.service_cfg(service)
        raw = cfg.get("custom_cli")
        return dict(raw) if isinstance(raw, dict) else {}

    def _run_action(
        self,
        action_key: str,
        *,
        service: str,
        env_vars: Dict[str, str],
        required: bool = True,
    ) -> Optional[subprocess.CompletedProcess[str]]:
        cmds = self._commands_map(service)
        raw_cmd = cmds.get(action_key)
        if not raw_cmd:
            if required:
                raise ReleaseProviderError(
                    f"pslc.ci.custom_cli.{action_key} is not configured.",
                    error_code="release_config_invalid",
                )
            return None

        argv, err = _split_argv(raw_cmd)
        if err or not argv:
            raise ReleaseProviderError(
                f"Invalid pslc.ci.custom_cli.{action_key}: {err}",
                error_code="release_config_invalid",
            )

        proc_env = os.environ.copy()
        for k, v in env_vars.items():
            proc_env[k] = str(v if v is not None else "")

        timeout_sec = max(5, min(180, int(self.ci_cfg.get("http_timeout_sec", 60) or 60)))
        try:
            return subprocess.run(
                argv,
                cwd=self.project_root,
                env=proc_env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=False,
                timeout=timeout_sec,
            )
        except subprocess.TimeoutExpired as exc:
            raise ReleaseProviderError(
                f"custom_cli.{action_key} timed out after {timeout_sec}s.",
                error_code="release_timeout",
            ) from exc
        except OSError as exc:
            raise ReleaseProviderError(
                f"custom_cli.{action_key} failed to execute: {exc}",
                error_code="release_provider_error",
            ) from exc

    def _parse_json_stdout(self, stdout: str) -> Optional[Dict[str, Any]]:
        txt = (stdout or "").strip()
        if not txt:
            return None
        try:
            obj = json.loads(txt)
            if isinstance(obj, dict):
                return obj
        except ValueError:
            pass
        return extract_verdict_from_log(txt)

    def _build_env(
        self,
        *,
        service: str,
        env: str,
        trigger_type: str = "",
        sha: str = "",
        digest: str = "",
        release_tag: str = "",
        to_ref: str = "",
        git_ref: str = "",
        run_id: str = "",
        approval_id: str = "",
        risk_score: Optional[int] = None,
        task_id: str = "",
        services: Optional[List[str]] = None,
        batch_mode: str = "",
        services_var: str = "",
    ) -> Dict[str, str]:
        out = {
            "NGP_SERVICE": service,
            "NGP_ENV": env,
            "NGP_TRIGGER_TYPE": trigger_type,
            "NGP_COMMIT_SHA": sha,
            "NGP_ARTIFACT_DIGEST": digest,
            "NGP_RELEASE_TAG": release_tag,
            "NGP_TARGET_REF": to_ref,
            "NGP_RUN_ID": run_id,
            "NGP_APPROVAL_ID": approval_id,
            "NGP_RISK_SCORE": "" if risk_score is None else str(risk_score),
            "NGP_TASK_ID": task_id,
        }
        if git_ref:
            out["NGP_REF"] = git_ref
        clean_svcs = [str(s).strip() for s in (services or []) if str(s).strip()]
        if clean_svcs:
            joined = ",".join(clean_svcs)
            out["NGP_SERVICES"] = joined
            if batch_mode:
                out["NGP_BATCH_MODE"] = batch_mode
            if services_var and _RE_SAFE_VAR_NAME.match(services_var):
                out[services_var] = joined
        return out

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
        clean_svcs = [str(s).strip() for s in (services or []) if str(s).strip()]
        eff_ref = self.resolve_default_ref(service, ref)
        services_var = str(self.service_cfg(service).get("services_var") or "").strip()
        proc = self._run_action(
            "promote",
            service=service,
            env_vars=self._build_env(
                service=service,
                env=env,
                trigger_type="promote",
                sha=sha,
                digest=digest,
                release_tag=release_tag,
                to_ref=eff_ref,
                approval_id=approval_id,
                risk_score=risk_score,
                task_id=task_id,
                services=clean_svcs or None,
                batch_mode="single_pipeline" if clean_svcs else "",
                services_var=services_var,
            ),
        )
        assert proc is not None
        if proc.returncode != 0:
            raise ReleaseProviderError(
                f"custom_cli.promote exited {proc.returncode}: {(proc.stderr or proc.stdout).strip()[:200]}",
                error_code="release_provider_error",
            )
        payload = self._parse_json_stdout(proc.stdout) or {}
        run_id = str(payload.get("run_id") or payload.get("release_id") or "").strip() or "custom-run"
        return ReleaseRunRef(
            provider=self.provider_id,
            run_id=run_id,
            service=service,
            env=env,
            pipeline_url=str(payload.get("pipeline_url") or ""),
            job_url=str(payload.get("job_url") or ""),
            raw_meta=payload,
        )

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
        eff_ref = self.resolve_default_ref(service, ref)
        proc = self._run_action(
            "rollback",
            service=service,
            env_vars=self._build_env(
                service=service,
                env=env,
                trigger_type="rollback",
                to_ref=to_ref,
                git_ref=eff_ref,
                approval_id=approval_id,
                risk_score=risk_score,
                task_id=task_id,
            ),
        )
        assert proc is not None
        if proc.returncode != 0:
            raise ReleaseProviderError(
                f"custom_cli.rollback exited {proc.returncode}: {(proc.stderr or proc.stdout).strip()[:200]}",
                error_code="release_rollback_failed",
            )
        payload = self._parse_json_stdout(proc.stdout) or {}
        run_id = str(payload.get("run_id") or payload.get("release_id") or "").strip() or "custom-rollback"
        return ReleaseRunRef(
            provider=self.provider_id,
            run_id=run_id,
            service=service,
            env=env,
            pipeline_url=str(payload.get("pipeline_url") or ""),
            job_url=str(payload.get("job_url") or ""),
            raw_meta=payload,
        )

    def get_status(self, *, service: str, env: str, run_id: str = "") -> ReleaseRunStatus:
        cmds = self._commands_map(service)
        action = "watch_poll" if (run_id and cmds.get("watch_poll")) else "status"
        proc = self._run_action(
            action,
            service=service,
            env_vars=self._build_env(service=service, env=env, run_id=run_id),
        )
        assert proc is not None
        if proc.returncode != 0:
            return ReleaseRunStatus(
                provider=self.provider_id,
                run_id=run_id,
                state="failed",
                raw_status=f"exit={proc.returncode}",
                error_message=(proc.stderr or proc.stdout).strip()[:200],
            )
        payload = self._parse_json_stdout(proc.stdout) or {}
        raw_st = str(payload.get("state") or payload.get("status") or "unknown").strip().lower()
        return ReleaseRunStatus(
            provider=self.provider_id,
            run_id=str(payload.get("run_id") or run_id),
            state=_STATE_MAP.get(raw_st, "unknown"),
            raw_status=raw_st,
            pipeline_url=str(payload.get("pipeline_url") or ""),
            job_url=str(payload.get("job_url") or ""),
            ci_approver=str((payload.get("approval") or {}).get("ci_approver") or ""),
        )

    def fetch_verdict_result(self, *, service: str, env: str, run_id: str) -> VerdictFetchResult:
        cmds = self._commands_map(service)
        action = "fetch_verdict" if cmds.get("fetch_verdict") else ("watch_poll" if cmds.get("watch_poll") else "status")
        proc = self._run_action(
            action,
            service=service,
            env_vars=self._build_env(service=service, env=env, run_id=run_id),
            required=False,
        )
        if not proc or proc.returncode != 0:
            return VerdictFetchResult(verdict=None, source="none", raw_logs="")
        stdout = (proc.stdout or "").strip()
        if not stdout:
            return VerdictFetchResult(verdict=None, source="none", raw_logs="")
        payload: Optional[Dict[str, Any]] = None
        from_marker = False
        try:
            obj = json.loads(stdout)
            if isinstance(obj, dict):
                payload = obj
        except ValueError:
            payload = extract_verdict_from_log(stdout)
            from_marker = payload is not None
        if not payload:
            return VerdictFetchResult(verdict=None, source="none", raw_logs=stdout if from_marker else "")
        if str(payload.get("schema_version") or "") == "1.0":
            return VerdictFetchResult(
                verdict=payload,
                source="log_marker" if from_marker else "artifact",
                raw_logs=stdout if from_marker else "",
            )
        vpath = str(payload.get("verdict_path") or "").strip()
        if vpath:
            abs_p = vpath if os.path.isabs(vpath) else os.path.join(self.project_root, vpath)
            if os.path.isfile(abs_p):
                try:
                    with open(abs_p, "r", encoding="utf-8") as fh:
                        loaded = json.load(fh)
                    if isinstance(loaded, dict) and str(loaded.get("schema_version") or "") == "1.0":
                        return VerdictFetchResult(verdict=loaded, source="artifact", raw_logs="")
                except (OSError, ValueError):
                    return VerdictFetchResult(verdict=None, source="none", raw_logs="")
        return VerdictFetchResult(verdict=None, source="none", raw_logs="")

    def fetch_verdict(self, *, service: str, env: str, run_id: str) -> Optional[Dict[str, Any]]:
        return self.fetch_verdict_result(service=service, env=env, run_id=run_id).verdict

    def get_log_size_bytes(self, *, service: str, env: str, run_id: str) -> Optional[Tuple[int, str]]:
        cmds = self._commands_map(service)
        if not cmds.get("log_size"):
            return None
        try:
            proc = self._run_action(
                "log_size",
                service=service,
                env_vars=self._build_env(service=service, env=env, run_id=run_id),
                required=False,
            )
            if not proc or proc.returncode != 0:
                return None
            txt = (proc.stdout or "").strip()
            if txt.isdigit() and int(txt) > 0:
                return (int(txt), "custom_cli_log_size")
            obj = json.loads(txt)
            if isinstance(obj, dict):
                raw_b = obj.get("bytes")
                if isinstance(raw_b, int) and not isinstance(raw_b, bool) and raw_b > 0:
                    return (raw_b, "custom_cli_log_size")
            return None
        except Exception:
            return None

    def fetch_logs(self, *, service: str, env: str, run_id: str) -> str:
        proc = self._run_action(
            "fetch_logs",
            service=service,
            env_vars=self._build_env(service=service, env=env, run_id=run_id),
            required=False,
        )
        if not proc:
            return ""
        return (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")

    def check_credentials(self) -> CredentialCheckResult:
        cmds = self._commands_map("")
        warnings: List[str] = []
        if not cmds:
            return CredentialCheckResult(
                ok=False,
                provider=self.provider_id,
                message="pslc.ci.custom_cli has no configured commands.",
            )
        if not cmds.get("promote"):
            warnings.append("custom_cli.promote is not configured.")
        if not cmds.get("status"):
            warnings.append("custom_cli.status is not configured.")
        base = super().check_credentials()
        if not base.ok:
            return CredentialCheckResult(ok=False, provider=self.provider_id, message=base.message, warnings=tuple(warnings))
        return CredentialCheckResult(
            ok=True,
            provider=self.provider_id,
            message=f"custom_cli configured with {len(cmds)} command(s).",
            warnings=tuple(warnings),
        )

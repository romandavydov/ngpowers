#!/usr/bin/env python3
"""
actions_base.py - Shared Actions REST provider base for GitHub Actions and
Gitea-compatible platforms (Gitea, Forgejo, GitVerse).
"""

from __future__ import annotations

import io
import json
import os
import time
import urllib.parse
import zipfile
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from ngpowers.ops.release_providers.base import (
    CredentialCheckResult,
    ReleaseProvider,
    ReleaseProviderError,
    ReleaseRunRef,
    ReleaseRunStatus,
    VerdictFetchResult,
    _RE_SAFE_VAR_NAME,
    probe_http_log_size_via_range,
)
from ngpowers.ops.release_verdict import extract_verdict_from_log

_MAX_VERDICT_ZIP_MEMBER_BYTES = 1024 * 1024
_MAX_LOG_BYTES = 256 * 1024
_OVERBROAD_SCOPES = frozenset({"admin:org", "admin:enterprise", "delete_repo", "site_admin"})


def _map_actions_state(status: str, conclusion: str) -> str:
    st = str(status or "").strip().lower()
    conc = str(conclusion or "").strip().lower()
    if st in ("queued", "waiting", "pending", "requested"):
        return "queued"
    if st in ("in_progress", "running"):
        return "running"
    if st in ("completed", "success", "failure", "cancelled", "canceled") or conc:
        if conc == "success" or (not conc and st == "success"):
            return "succeeded"
        if conc in ("cancelled", "canceled", "skipped") or (not conc and st in ("cancelled", "canceled")):
            return "canceled"
        if conc == "timed_out":
            return "timed_out"
        return "failed"
    return "unknown"


def _extract_verdict_from_zip(raw_zip: bytes) -> Optional[Dict[str, Any]]:
    try:
        with zipfile.ZipFile(io.BytesIO(raw_zip), "r") as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                base = os.path.basename(info.filename).lower()
                if base == "release-verdict.json" or base.endswith("verdict.json"):
                    if info.file_size > _MAX_VERDICT_ZIP_MEMBER_BYTES:
                        return None
                    data = zf.read(info)
                    obj = json.loads(data.decode("utf-8", errors="replace"))
                    if isinstance(obj, dict) and str(obj.get("schema_version") or "") == "1.0":
                        return obj
    except (zipfile.BadZipFile, ValueError, OSError):
        return None
    return None


def _extract_text_from_zip_or_raw(raw: Any) -> str:
    if isinstance(raw, str):
        return raw[-_MAX_LOG_BYTES:]
    if isinstance(raw, bytes):
        if raw.startswith(b"PK\x03\x04"):
            try:
                chunks: List[str] = []
                total = 0
                with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
                    for info in sorted(zf.infolist(), key=lambda i: i.filename):
                        if info.is_dir() or info.file_size > _MAX_VERDICT_ZIP_MEMBER_BYTES:
                            continue
                        txt = zf.read(info).decode("utf-8", errors="replace")
                        chunks.append(txt)
                        total += len(txt)
                        if total >= _MAX_LOG_BYTES:
                            break
                return "\n".join(chunks)[-_MAX_LOG_BYTES:]
            except (zipfile.BadZipFile, OSError):
                return ""
        return raw[-_MAX_LOG_BYTES:].decode("utf-8", errors="replace")
    return ""


class ActionsBaseProvider(ReleaseProvider):
    """Shared REST client for GitHub Actions and Gitea/Forgejo/GitVerse Actions."""

    default_base_url: str = ""
    default_api_prefix: str = ""
    default_auth_scheme: str = "Bearer"
    default_token_env: str = "GITHUB_TOKEN"
    supports_artifacts_api: bool = True

    def __init__(
        self,
        ci_cfg: Dict[str, Any],
        project_root: str,
        http_fn: Optional[Callable[..., Any]] = None,
        *,
        sleep_fn: Callable[[float], None] = time.sleep,
        dispatch_poll_attempts: int = 5,
        dispatch_poll_delay_sec: float = 1.0,
    ):
        super().__init__(ci_cfg, project_root, http_fn=http_fn)
        self._sleep_fn = sleep_fn
        self._dispatch_poll_attempts = max(1, int(dispatch_poll_attempts))
        self._dispatch_poll_delay_sec = max(0.0, float(dispatch_poll_delay_sec))

    @staticmethod
    def _parse_run_created_at(raw: Any) -> Optional[datetime]:
        txt = str(raw or "").strip()
        if not txt:
            return None
        try:
            norm = txt[:-1] + "+00:00" if txt.endswith("Z") else txt
            dt = datetime.fromisoformat(norm)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None

    def _base_and_prefix(self, service: str) -> Tuple[str, str]:
        cfg = self.service_cfg(service)
        base = str(cfg.get("base_url") or self.default_base_url).strip().rstrip("/")
        prefix = str(cfg.get("api_prefix") if cfg.get("api_prefix") not in (None, "") else self.default_api_prefix).strip().rstrip("/")
        if not base:
            raise ReleaseProviderError(
                f"pslc.ci.base_url is required for provider '{self.provider_id}'.",
                error_code="release_config_invalid",
            )
        return base, prefix

    def _repo(self, service: str) -> Tuple[str, str]:
        cfg = self.service_cfg(service)
        proj = str(cfg.get("project") or "").strip().strip("/")
        if "/" not in proj:
            raise ReleaseProviderError(
                f"pslc.ci.project must be 'owner/repo' for provider '{self.provider_id}'.",
                error_code="release_config_invalid",
            )
        owner, repo = proj.split("/", 1)
        return urllib.parse.quote(owner, safe=""), urllib.parse.quote(repo, safe="")

    def _auth_params(self, service: str) -> Tuple[str, str]:
        cfg = self.service_cfg(service)
        tok_env = str(cfg.get("token_env") or self.default_token_env).strip()
        scheme = str(cfg.get("auth_scheme") or self.default_auth_scheme).strip()
        return tok_env, scheme

    def _workflow(self, service: str, workflow_override: Optional[str] = None) -> str:
        cfg = self.service_cfg(service)
        if workflow_override is not None:
            wf = str(workflow_override).strip() or "release.yml"
        else:
            wf = str(cfg.get("default_workflow") or "release.yml").strip()
        return urllib.parse.quote(wf, safe="")

    def _headers(self) -> Dict[str, str]:
        if self.provider_id == "github_actions":
            return {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        return {"Accept": "application/json"}

    def _dispatch(
        self,
        *,
        service: str,
        env: str,
        ref: str,
        inputs: Dict[str, str],
        workflow_override: Optional[str] = None,
    ) -> ReleaseRunRef:
        base, prefix = self._base_and_prefix(service)
        owner, repo = self._repo(service)
        wf = self._workflow(service, workflow_override=workflow_override)
        tok_env, scheme = self._auth_params(service)
        url = f"{base}{prefix}/repos/{owner}/{repo}/actions/workflows/{wf}/dispatches"
        body = {
            "ref": self.resolve_default_ref(service, ref),
            "inputs": {k: v for k, v in inputs.items() if v != ""},
        }
        runs_url = f"{base}{prefix}/repos/{owner}/{repo}/actions/runs?event=workflow_dispatch&per_page=5"
        # Snapshot existing workflow_dispatch run IDs before dispatching to avoid locking onto a stale run.
        prev_run_ids = set()
        before_utc = datetime.now(timezone.utc) - timedelta(seconds=5)
        pre_data, pre_err, _ = self.http_fn(
            runs_url,
            method="GET",
            token_env=tok_env,
            auth_scheme=scheme,
            headers=self._headers(),
            timeout=self._timeout(),
            expect_json=True,
        )
        if not pre_err and isinstance(pre_data, dict):
            for r in pre_data.get("workflow_runs") or []:
                if isinstance(r, dict) and r.get("id") is not None:
                    prev_run_ids.add(str(r["id"]))

        _data, err, meta = self.http_fn(
            url,
            method="POST",
            json_body=body,
            token_env=tok_env,
            auth_scheme=scheme,
            headers=self._headers(),
            timeout=self._timeout(),
            expect_json=False,
        )
        if err:
            code = "release_auth_failed" if meta.get("status_code") in (401, 403) else "release_provider_error"
            raise ReleaseProviderError(f"{self.provider_id} dispatch failed: {err}", error_code=code, status_code=int(meta.get("status_code") or 0))

        # Poll briefly for the newly created workflow_dispatch run ID without matching stale runs.
        run_id = ""
        html_url = ""
        for attempt in range(self._dispatch_poll_attempts):
            runs_data, runs_err, _ = self.http_fn(
                runs_url,
                method="GET",
                token_env=tok_env,
                auth_scheme=scheme,
                headers=self._headers(),
                timeout=self._timeout(),
                expect_json=True,
            )
            if not runs_err and isinstance(runs_data, dict):
                for candidate in runs_data.get("workflow_runs") or []:
                    if not isinstance(candidate, dict):
                        continue
                    cid = str(candidate.get("id") or "").strip()
                    if not cid or cid in prev_run_ids:
                        continue
                    created_dt = self._parse_run_created_at(candidate.get("created_at"))
                    if created_dt is not None and created_dt < before_utc:
                        continue
                    run_id = cid
                    html_url = str(candidate.get("html_url") or "")
                    break
            if run_id:
                break
            if attempt + 1 < self._dispatch_poll_attempts and self._dispatch_poll_delay_sec > 0:
                self._sleep_fn(self._dispatch_poll_delay_sec)
        return ReleaseRunRef(
            provider=self.provider_id,
            run_id=run_id or "pending",
            service=service,
            env=env,
            pipeline_url=html_url,
        )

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
        inputs: Dict[str, str] = {
            "service_id": service,
            "target_env": env,
            "commit_sha": sha,
            "artifact_digest": digest,
            "release_tag": release_tag,
            "trigger_type": "promote",
            "ngp_approval_id": approval_id,
            "ngp_risk_score": "" if risk_score is None else str(risk_score),
            "task_id": task_id,
        }
        clean_svcs = [str(s).strip() for s in (services or []) if str(s).strip()]
        if clean_svcs:
            joined = ",".join(clean_svcs)
            inputs["ngp_services"] = joined
            services_var = str(self.service_cfg(service).get("services_var") or "").strip()
            if services_var and _RE_SAFE_VAR_NAME.match(services_var):
                inputs[services_var] = joined
        return self._dispatch(
            service=service,
            env=env,
            ref=self.resolve_default_ref(service, ref),
            inputs=inputs,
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
        cfg = self.service_cfg(service)
        rb_wf = str(cfg.get("rollback_workflow") or "").strip()
        services_map = self.ci_cfg.get("services")
        svc_override = services_map.get(service) if isinstance(services_map, dict) else None
        explicit_empty_rb = (
            isinstance(svc_override, dict)
            and "rollback_workflow" in svc_override
            and svc_override.get("rollback_workflow") == ""
        )
        wf_override: Optional[str] = "" if explicit_empty_rb else (rb_wf or None)
        return self._dispatch(
            service=service,
            env=env,
            ref=self.resolve_default_ref(service, ref),
            workflow_override=wf_override,
            inputs={
                "service_id": service,
                "target_env": env,
                "artifact_digest": to_ref if to_ref.startswith("sha256:") else "",
                "commit_sha": to_ref if not to_ref.startswith("sha256:") else "",
                "trigger_type": "rollback",
                "ngp_approval_id": approval_id,
                "ngp_risk_score": "" if risk_score is None else str(risk_score),
                "task_id": task_id,
            },
        )

    def get_status(self, *, service: str, env: str, run_id: str = "") -> ReleaseRunStatus:
        base, prefix = self._base_and_prefix(service)
        owner, repo = self._repo(service)
        tok_env, scheme = self._auth_params(service)
        if not run_id or run_id == "pending":
            url = f"{base}{prefix}/repos/{owner}/{repo}/actions/runs?per_page=1"
            data, err, meta = self.http_fn(
                url,
                method="GET",
                token_env=tok_env,
                auth_scheme=scheme,
                headers=self._headers(),
                timeout=self._timeout(),
                expect_json=True,
            )
            if err or not isinstance(data, dict):
                return ReleaseRunStatus(provider=self.provider_id, run_id=run_id, state="unknown", error_message=err or "invalid response")
            runs = data.get("workflow_runs") or []
            if not runs:
                return ReleaseRunStatus(provider=self.provider_id, run_id=run_id, state="queued", raw_status="no_runs")
            run = runs[0]
        else:
            url = f"{base}{prefix}/repos/{owner}/{repo}/actions/runs/{urllib.parse.quote(str(run_id), safe='')}"
            run, err, meta = self.http_fn(
                url,
                method="GET",
                token_env=tok_env,
                auth_scheme=scheme,
                headers=self._headers(),
                timeout=self._timeout(),
                expect_json=True,
            )
            if err or not isinstance(run, dict):
                code = "release_auth_failed" if meta.get("status_code") in (401, 403) else "release_provider_error"
                raise ReleaseProviderError(f"{self.provider_id} status failed: {err}", error_code=code, status_code=int(meta.get("status_code") or 0))

        raw_st = str(run.get("status") or "")
        conc = str(run.get("conclusion") or "")
        actor = str((run.get("triggering_actor") or run.get("actor") or {}).get("login") or "")
        return ReleaseRunStatus(
            provider=self.provider_id,
            run_id=str(run.get("id") or run_id),
            state=_map_actions_state(raw_st, conc),
            raw_status=f"{raw_st}/{conc}".strip("/"),
            pipeline_url=str(run.get("html_url") or ""),
            job_url=str(run.get("html_url") or ""),
            updated_run_id=str(run.get("id") or run_id),
            ci_approver=actor,
        )

    def fetch_verdict_result(self, *, service: str, env: str, run_id: str) -> VerdictFetchResult:
        if self.supports_artifacts_api and run_id:
            base, prefix = self._base_and_prefix(service)
            owner, repo = self._repo(service)
            tok_env, scheme = self._auth_params(service)
            art_url = f"{base}{prefix}/repos/{owner}/{repo}/actions/runs/{urllib.parse.quote(str(run_id), safe='')}/artifacts"
            data, err, _meta = self.http_fn(
                art_url,
                method="GET",
                token_env=tok_env,
                auth_scheme=scheme,
                headers=self._headers(),
                timeout=self._timeout(),
                expect_json=True,
            )
            if not err and isinstance(data, dict):
                for art in data.get("artifacts") or []:
                    name = str(art.get("name") or "").lower()
                    dl_url = str(art.get("archive_download_url") or "")
                    if dl_url and ("verdict" in name or "release-verdict" in name):
                        raw_zip, dl_err, _ = self.http_fn(
                            dl_url,
                            method="GET",
                            token_env=tok_env,
                            auth_scheme=scheme,
                            headers=self._headers(),
                            timeout=self._timeout(),
                            expect_json=False,
                            return_bytes=True,
                            follow_redirects=True,
                        )
                        if not dl_err and isinstance(raw_zip, (bytes, bytearray)):
                            verdict = _extract_verdict_from_zip(bytes(raw_zip))
                            if verdict:
                                return VerdictFetchResult(verdict=verdict, source="artifact", raw_logs="")
        logs = self.fetch_logs(service=service, env=env, run_id=run_id)
        verdict = extract_verdict_from_log(logs)
        return VerdictFetchResult(
            verdict=verdict,
            source="log_marker" if verdict is not None else "none",
            raw_logs=logs,
        )

    def fetch_verdict(self, *, service: str, env: str, run_id: str) -> Optional[Dict[str, Any]]:
        return self.fetch_verdict_result(service=service, env=env, run_id=run_id).verdict

    def fetch_logs(self, *, service: str, env: str, run_id: str) -> str:
        if not run_id:
            return ""
        base, prefix = self._base_and_prefix(service)
        owner, repo = self._repo(service)
        tok_env, scheme = self._auth_params(service)
        url = f"{base}{prefix}/repos/{owner}/{repo}/actions/runs/{urllib.parse.quote(str(run_id), safe='')}/logs"
        raw, err, _meta = self.http_fn(
            url,
            method="GET",
            token_env=tok_env,
            auth_scheme=scheme,
            headers=self._headers(),
            timeout=self._timeout(),
            expect_json=False,
            return_bytes=True,
            follow_redirects=True,
        )
        if err or raw is None:
            return ""
        return _extract_text_from_zip_or_raw(raw)

    def check_credentials(self) -> CredentialCheckResult:
        base_check = super().check_credentials()
        if not base_check.ok:
            return base_check
        base, prefix = self._base_and_prefix("")
        tok_env, scheme = self._auth_params("")
        _data, err, meta = self.http_fn(
            f"{base}{prefix}/user",
            method="GET",
            token_env=tok_env,
            auth_scheme=scheme,
            headers=self._headers(),
            timeout=self._timeout(),
            expect_json=True,
        )
        if err:
            return CredentialCheckResult(ok=False, provider=self.provider_id, message=f"Auth check failed: {err}")
        raw_scopes = str((meta.get("headers") or {}).get("x-oauth-scopes") or "")
        scopes = tuple(s.strip() for s in raw_scopes.split(",") if s.strip())
        warnings: List[str] = []
        broad = sorted(set(scopes) & _OVERBROAD_SCOPES)
        if broad:
            warnings.append(
                f"Overly broad token scopes detected ({', '.join(broad)}); prefer least-privilege scoped token."
            )
        return CredentialCheckResult(
            ok=True,
            provider=self.provider_id,
            message="Authenticated against Actions API.",
            warnings=tuple(warnings),
            scopes=scopes,
        )


class GitHubActionsProvider(ActionsBaseProvider):
    provider_id = "github_actions"
    default_base_url = "https://api.github.com"
    default_api_prefix = ""
    default_auth_scheme = "Bearer"
    default_token_env = "GITHUB_TOKEN"
    supports_artifacts_api = True

    def get_log_size_bytes(self, *, service: str, env: str, run_id: str) -> Optional[Tuple[int, str]]:
        # GitHub Actions /logs returns a compressed zip archive; never treat compressed bytes as UTF-8 tokens.
        return None


class GiteaActionsProvider(ActionsBaseProvider):
    """Unified adapter for Gitea, Forgejo, and GitVerse Actions-compatible APIs."""

    provider_id = "gitea_actions"
    default_base_url = ""
    default_api_prefix = "/api/v1"
    default_auth_scheme = "token"
    default_token_env = "GITEA_TOKEN"
    supports_artifacts_api = False

    def get_log_size_bytes(self, *, service: str, env: str, run_id: str) -> Optional[Tuple[int, str]]:
        if not run_id:
            return None
        try:
            base, prefix = self._base_and_prefix(service)
            owner, repo = self._repo(service)
            tok_env, scheme = self._auth_params(service)
            url = f"{base}{prefix}/repos/{owner}/{repo}/actions/runs/{urllib.parse.quote(str(run_id), safe='')}/logs"
            _data, err, meta = self.http_fn(
                url,
                method="HEAD",
                token_env=tok_env,
                auth_scheme=scheme,
                headers=self._headers(),
                timeout=min(5, self._timeout()),
                expect_json=False,
                follow_redirects=True,
            )
            if err or int(meta.get("status_code") or 0) >= 400:
                return None
            hdrs = {str(k).lower(): str(v) for k, v in (meta.get("headers") or {}).items()}
            ctype = hdrs.get("content-type", "").lower()
            if any(tok in ctype for tok in ("zip", "gzip", "octet-stream")):
                return None
            raw_cl = hdrs.get("content-length", "").strip()
            if raw_cl.isdigit() and int(raw_cl) > 0:
                return (int(raw_cl), "head_content_length")
            range_size = probe_http_log_size_via_range(
                self.http_fn,
                url,
                timeout=min(5, self._timeout()),
                token_env=tok_env,
                auth_scheme=scheme,
                headers=self._headers(),
                follow_redirects=True,
                reject_binary=True,
            )
            if range_size is not None and range_size > 0:
                return (range_size, "range_probe")
            return None
        except Exception:
            return None

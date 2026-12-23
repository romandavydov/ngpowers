#!/usr/bin/env python3
"""
gitlab_ci.py - GitLab CI release provider adapter (manual job play / pipeline trigger,
job artifacts download, and bounded trace log fallback).
"""

from __future__ import annotations

import json
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

from ngpowers.ops.release_providers.base import (
    CredentialCheckResult,
    ReleaseProvider,
    ReleaseProviderError,
    ReleaseRunRef,
    ReleaseRunStatus,
    TERMINAL_STATES,
    VerdictFetchResult,
    probe_http_log_size_via_range,
)
from ngpowers.ops.release_verdict import extract_verdict_from_log

_MAX_LOG_BYTES = 256 * 1024
_LOG_SIZE_SOURCE_ORDER = ("head_content_length", "job_metadata", "range_probe")
_STATE_MAP = {
    "created": "queued",
    "waiting_for_resource": "queued",
    "preparing": "queued",
    "pending": "queued",
    "manual": "queued",
    "scheduled": "queued",
    "running": "running",
    "success": "succeeded",
    "failed": "failed",
    "canceled": "canceled",
    "skipped": "canceled",
}


class GitLabCIProvider(ReleaseProvider):
    provider_id = "gitlab_ci"

    def __init__(self, ci_cfg: Dict[str, Any], project_root: str, http_fn=None):
        super().__init__(ci_cfg, project_root, http_fn=http_fn)
        self._job_ids_cache: Dict[Tuple[str, str], List[str]] = {}
        self._job_trace_sizes_cache: Dict[Tuple[str, str], int] = {}

    @staticmethod
    def _extract_trace_size_from_job(job: Dict[str, Any]) -> int:
        artifacts = job.get("artifacts")
        if not isinstance(artifacts, list):
            return 0
        for art in artifacts:
            if not isinstance(art, dict):
                continue
            if str(art.get("file_type") or "").strip().lower() != "trace":
                continue
            raw_size = art.get("size")
            if isinstance(raw_size, int) and not isinstance(raw_size, bool) and raw_size > 0:
                return raw_size
            if isinstance(raw_size, str) and raw_size.strip().isdigit() and int(raw_size.strip()) > 0:
                return int(raw_size.strip())
        return 0

    def _cache_job_trace_size(self, service: str, job_id: str, job: Dict[str, Any]) -> None:
        jid = str(job_id or "").strip()
        if not jid:
            return
        trace_size = self._extract_trace_size_from_job(job)
        raw_st = str(job.get("status") or "").strip().lower()
        if trace_size > 0 or _STATE_MAP.get(raw_st, "unknown") in TERMINAL_STATES:
            self._job_trace_sizes_cache[(str(service or "").strip(), jid)] = trace_size

    def _base(self, service: str) -> str:
        cfg = self.service_cfg(service)
        return str(cfg.get("base_url") or "https://gitlab.com").strip().rstrip("/")

    def _enc_project(self, service: str) -> str:
        cfg = self.service_cfg(service)
        proj = str(cfg.get("project") or "").strip().strip("/")
        if not proj:
            raise ReleaseProviderError(
                "pslc.ci.project (group/project or numeric ID) is required for gitlab_ci.",
                error_code="release_config_invalid",
            )
        return urllib.parse.quote(proj, safe="")

    def _tok_env(self, service: str) -> str:
        cfg = self.service_cfg(service)
        return str(cfg.get("token_env") or "GITLAB_TOKEN").strip()

    def _resolve_manual_job_id_by_name(
        self,
        service: str,
        job_name: str,
        *,
        sha: str = "",
        ref: str = "",
    ) -> str:
        base = self._base(service)
        proj = self._enc_project(service)
        tok_env = self._tok_env(service)
        target_name = job_name.strip()
        if not target_name:
            raise ReleaseProviderError(
                "Empty GitLab job name in default_workflow 'job_name:<name>'.",
                error_code="release_config_invalid",
            )

        pipelines: List[Dict[str, Any]] = []
        queries: List[str] = []
        if sha:
            queries.append(f"sha={urllib.parse.quote(sha, safe='')}&per_page=5")
        if ref:
            queries.append(f"ref={urllib.parse.quote(ref, safe='')}&per_page=5")
        if not queries:
            queries.append("per_page=5")

        for qs in queries:
            data, err, meta = self.http_fn(
                f"{base}/api/v4/projects/{proj}/pipelines?{qs}",
                method="GET",
                token_env=tok_env,
                auth_scheme="PRIVATE-TOKEN",
                timeout=self._timeout(),
                expect_json=True,
            )
            if err:
                code = "release_auth_failed" if meta.get("status_code") in (401, 403) else "release_provider_error"
                raise ReleaseProviderError(
                    f"gitlab_ci pipeline lookup failed: {err}",
                    error_code=code,
                    status_code=int(meta.get("status_code") or 0),
                )
            if isinstance(data, list) and data:
                pipelines = [p for p in data if isinstance(p, dict) and p.get("id")]
                break

        fallback_id = ""
        for pl in pipelines:
            pid = str(pl["id"])
            jobs, jerr, _ = self.http_fn(
                f"{base}/api/v4/projects/{proj}/pipelines/{urllib.parse.quote(pid, safe='')}/jobs?per_page=100",
                method="GET",
                token_env=tok_env,
                auth_scheme="PRIVATE-TOKEN",
                timeout=self._timeout(),
                expect_json=True,
            )
            if jerr or not isinstance(jobs, list):
                continue
            for job in jobs:
                if not isinstance(job, dict) or str(job.get("name") or "").strip() != target_name:
                    continue
                jid = str(job.get("id") or "")
                if not jid:
                    continue
                if str(job.get("status") or "").strip().lower() == "manual":
                    return jid
                if not fallback_id:
                    fallback_id = jid

        if fallback_id:
            return fallback_id
        scope_desc = f"sha={sha}" if sha else (f"ref={ref}" if ref else "recent pipelines")
        raise ReleaseProviderError(
            f"gitlab_ci manual job '{target_name}' not found in {scope_desc}.",
            error_code="release_provider_error",
        )

    def _trigger(
        self,
        *,
        service: str,
        env: str,
        ref: str,
        variables: Dict[str, str],
        sha: str = "",
        workflow_override: Optional[str] = None,
    ) -> ReleaseRunRef:
        base = self._base(service)
        proj = self._enc_project(service)
        tok_env = self._tok_env(service)
        cfg = self.service_cfg(service)
        wf = str(workflow_override if workflow_override is not None else (cfg.get("default_workflow") or "")).strip()

        eff_ref = self.resolve_default_ref(service, ref)
        var_list: List[Dict[str, str]] = [{"key": k, "value": v} for k, v in variables.items() if v != ""]
        job_id = ""
        if wf.startswith("job:") and wf[4:].isdigit():
            job_id = wf[4:]
        elif wf.startswith("job_name:"):
            job_id = self._resolve_manual_job_id_by_name(service, wf[len("job_name:"):], sha=sha, ref=eff_ref)

        if job_id:
            url = f"{base}/api/v4/projects/{proj}/jobs/{job_id}/play"
            body: Dict[str, Any] = {"job_variables_attributes": var_list}
            data, err, meta = self.http_fn(
                url,
                method="POST",
                json_body=body,
                token_env=tok_env,
                auth_scheme="PRIVATE-TOKEN",
                timeout=self._timeout(),
                expect_json=True,
            )
            if err or not isinstance(data, dict):
                code = "release_auth_failed" if meta.get("status_code") in (401, 403) else "release_provider_error"
                raise ReleaseProviderError(f"gitlab_ci job play failed: {err}", error_code=code, status_code=int(meta.get("status_code") or 0))
            return ReleaseRunRef(
                provider=self.provider_id,
                run_id=f"job:{data.get('id') or job_id}",
                service=service,
                env=env,
                pipeline_url=str((data.get("pipeline") or {}).get("web_url") or ""),
                job_url=str(data.get("web_url") or ""),
            )

        url = f"{base}/api/v4/projects/{proj}/pipeline"
        body = {"ref": eff_ref, "variables": var_list}
        data, err, meta = self.http_fn(
            url,
            method="POST",
            json_body=body,
            token_env=tok_env,
            auth_scheme="PRIVATE-TOKEN",
            timeout=self._timeout(),
            expect_json=True,
        )
        if err or not isinstance(data, dict):
            code = "release_auth_failed" if meta.get("status_code") in (401, 403) else "release_provider_error"
            raise ReleaseProviderError(f"gitlab_ci pipeline trigger failed: {err}", error_code=code, status_code=int(meta.get("status_code") or 0))
        return ReleaseRunRef(
            provider=self.provider_id,
            run_id=str(data.get("id") or ""),
            service=service,
            env=env,
            pipeline_url=str(data.get("web_url") or ""),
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
        clean_svcs = [str(s).strip() for s in (services or []) if str(s).strip()]
        svc_id = "" if (clean_svcs and (len(clean_svcs) > 1 or service not in clean_svcs)) else service
        variables: Dict[str, str] = {
            "SERVICE_ID": svc_id,
            "TARGET_ENV": env,
            "NGP_COMMIT_SHA": sha,
            "NGP_ARTIFACT_DIGEST": digest,
            "NGP_RELEASE_TAG": release_tag,
            "NGP_TRIGGER_TYPE": "promote",
            "NGP_APPROVAL_ID": approval_id,
            "NGP_RISK_SCORE": "" if risk_score is None else str(risk_score),
            "PSLC_TASK_ID": task_id,
        }
        variables.update(self._batch_vars(service, clean_svcs or None))
        return self._trigger(
            service=service,
            env=env,
            ref=self.resolve_default_ref(service, ref),
            sha=sha,
            variables=variables,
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
        target_sha = to_ref if (to_ref and not to_ref.startswith("sha256:")) else ""
        return self._trigger(
            service=service,
            env=env,
            ref=self.resolve_default_ref(service, ref),
            sha=target_sha,
            workflow_override=wf_override,
            variables={
                "SERVICE_ID": service,
                "TARGET_ENV": env,
                "NGP_TARGET_REF": to_ref,
                "NGP_TRIGGER_TYPE": "rollback",
                "NGP_APPROVAL_ID": approval_id,
                "NGP_RISK_SCORE": "" if risk_score is None else str(risk_score),
                "PSLC_TASK_ID": task_id,
            },
        )

    def get_status(self, *, service: str, env: str, run_id: str = "") -> ReleaseRunStatus:
        base = self._base(service)
        proj = self._enc_project(service)
        tok_env = self._tok_env(service)
        rid = str(run_id or "").strip()
        if rid.startswith("job:"):
            url = f"{base}/api/v4/projects/{proj}/jobs/{urllib.parse.quote(rid[4:], safe='')}"
        elif rid:
            url = f"{base}/api/v4/projects/{proj}/pipelines/{urllib.parse.quote(rid, safe='')}"
        else:
            url = f"{base}/api/v4/projects/{proj}/pipelines?per_page=1"
        data, err, meta = self.http_fn(
            url,
            method="GET",
            token_env=tok_env,
            auth_scheme="PRIVATE-TOKEN",
            timeout=self._timeout(),
            expect_json=True,
        )
        if err:
            code = "release_auth_failed" if meta.get("status_code") in (401, 403) else "release_provider_error"
            raise ReleaseProviderError(f"gitlab_ci status failed: {err}", error_code=code, status_code=int(meta.get("status_code") or 0))
        if isinstance(data, list):
            if not data:
                return ReleaseRunStatus(provider=self.provider_id, run_id=rid, state="queued", raw_status="no_pipelines")
            obj = data[0]
        elif isinstance(data, dict):
            obj = data
        else:
            return ReleaseRunStatus(provider=self.provider_id, run_id=rid, state="unknown")
        raw_st = str(obj.get("status") or "").strip().lower()
        if rid.startswith("job:") and rid[4:]:
            self._cache_job_trace_size(service, rid[4:], obj)
        user_obj = obj.get("user") if isinstance(obj.get("user"), dict) else {}
        return ReleaseRunStatus(
            provider=self.provider_id,
            run_id=rid or str(obj.get("id") or ""),
            state=_STATE_MAP.get(raw_st, "unknown"),
            raw_status=raw_st,
            pipeline_url=str(obj.get("web_url") or ""),
            job_url=str(obj.get("web_url") or ""),
            ci_approver=str(user_obj.get("username") or ""),
        )

    def _resolve_job_ids(self, service: str, run_id: str) -> List[str]:
        rid = str(run_id or "").strip()
        if rid.startswith("job:") and rid[4:]:
            return [rid[4:]]
        if not rid:
            return []
        cache_key = (str(service or "").strip(), rid)
        cached = self._job_ids_cache.get(cache_key)
        if cached:
            return list(cached)
        base = self._base(service)
        proj = self._enc_project(service)
        tok_env = self._tok_env(service)
        url = f"{base}/api/v4/projects/{proj}/pipelines/{urllib.parse.quote(rid, safe='')}/jobs?per_page=100"
        data, err, _ = self.http_fn(
            url,
            method="GET",
            token_env=tok_env,
            auth_scheme="PRIVATE-TOKEN",
            timeout=self._timeout(),
            expect_json=True,
        )
        if err or not isinstance(data, list):
            return []
        valid_jobs = [j for j in data if isinstance(j, dict) and j.get("id")]

        def _job_priority(job: Dict[str, Any]) -> tuple[int, int]:
            stage_name = f"{job.get('stage') or ''} {job.get('name') or ''}".lower()
            has_artifacts = bool(job.get("artifacts_file") or job.get("artifacts"))
            is_release = any(tok in stage_name for tok in ("deploy", "release", "promote", "rollback"))
            # Check release/deploy jobs with artifacts first, newest ID first within each tier.
            tier = 0 if (is_release and has_artifacts) else (1 if is_release else (2 if has_artifacts else 3))
            try:
                jid_num = -int(job["id"])
            except (ValueError, TypeError):
                jid_num = 0
            return (tier, jid_num)

        valid_jobs.sort(key=_job_priority)
        for job in valid_jobs:
            self._cache_job_trace_size(service, str(job["id"]), job)
        resolved = [str(j["id"]) for j in valid_jobs]
        if resolved:
            self._job_ids_cache[cache_key] = resolved
        return list(resolved)

    def fetch_verdict_result(self, *, service: str, env: str, run_id: str) -> VerdictFetchResult:
        base = self._base(service)
        proj = self._enc_project(service)
        tok_env = self._tok_env(service)
        for jid in self._resolve_job_ids(service, run_id):
            art_url = f"{base}/api/v4/projects/{proj}/jobs/{urllib.parse.quote(jid, safe='')}/artifacts/release-verdict.json"
            data, err, _ = self.http_fn(
                art_url,
                method="GET",
                token_env=tok_env,
                auth_scheme="PRIVATE-TOKEN",
                timeout=self._timeout(),
                expect_json=True,
                follow_redirects=True,
            )
            if not err and isinstance(data, dict) and str(data.get("schema_version") or "") == "1.0":
                return VerdictFetchResult(verdict=data, source="artifact", raw_logs="")
            if not err and isinstance(data, str):
                try:
                    parsed = json.loads(data)
                    if isinstance(parsed, dict) and str(parsed.get("schema_version") or "") == "1.0":
                        return VerdictFetchResult(verdict=parsed, source="artifact", raw_logs="")
                except ValueError:
                    pass
        logs = self.fetch_logs(service=service, env=env, run_id=run_id)
        verdict = extract_verdict_from_log(logs)
        return VerdictFetchResult(
            verdict=verdict,
            source="log_marker" if verdict is not None else "none",
            raw_logs=logs,
        )

    def fetch_verdict(self, *, service: str, env: str, run_id: str) -> Optional[Dict[str, Any]]:
        return self.fetch_verdict_result(service=service, env=env, run_id=run_id).verdict

    def _fetch_job_trace_size(self, service: str, jid: str) -> int:
        cache_key = (str(service or "").strip(), jid)
        if cache_key in self._job_trace_sizes_cache:
            return self._job_trace_sizes_cache[cache_key]
        base = self._base(service)
        proj = self._enc_project(service)
        tok_env = self._tok_env(service)
        url = f"{base}/api/v4/projects/{proj}/jobs/{urllib.parse.quote(jid, safe='')}"
        data, err, meta = self.http_fn(
            url,
            method="GET",
            token_env=tok_env,
            auth_scheme="PRIVATE-TOKEN",
            timeout=min(5, self._timeout()),
            expect_json=True,
        )
        if err or int(meta.get("status_code") or 0) >= 400 or not isinstance(data, dict):
            return 0
        self._cache_job_trace_size(service, jid, data)
        return self._extract_trace_size_from_job(data)

    def _probe_trace_size_via_range(self, url: str, tok_env: str) -> Optional[int]:
        return probe_http_log_size_via_range(
            self.http_fn,
            url,
            timeout=min(5, self._timeout()),
            token_env=tok_env,
            auth_scheme="PRIVATE-TOKEN",
        )

    def get_log_size_bytes(self, *, service: str, env: str, run_id: str) -> Optional[Tuple[int, str]]:
        try:
            base = self._base(service)
            proj = self._enc_project(service)
            tok_env = self._tok_env(service)
            total = 0
            used_sources: List[str] = []
            for jid in self._resolve_job_ids(service, run_id):
                url = f"{base}/api/v4/projects/{proj}/jobs/{urllib.parse.quote(jid, safe='')}/trace"
                _data, err, meta = self.http_fn(
                    url,
                    method="HEAD",
                    token_env=tok_env,
                    auth_scheme="PRIVATE-TOKEN",
                    timeout=min(5, self._timeout()),
                    expect_json=False,
                )
                if err or int(meta.get("status_code") or 0) >= 400:
                    continue
                hdrs = {str(k).lower(): str(v) for k, v in (meta.get("headers") or {}).items()}
                raw_cl = hdrs.get("content-length", "").strip()
                if raw_cl.isdigit() and int(raw_cl) > 0:
                    total += int(raw_cl)
                    used_sources.append("head_content_length")
                    continue
                # GitLab CE may respond HTTP 200 Content-Length: 0 on HEAD /trace for finished jobs.
                meta_size = self._fetch_job_trace_size(service, jid)
                if meta_size > 0:
                    total += meta_size
                    used_sources.append("job_metadata")
                    continue
                range_size = self._probe_trace_size_via_range(url, tok_env)
                if range_size is not None and range_size > 0:
                    total += range_size
                    used_sources.append("range_probe")
            if total <= 0:
                return None
            source = max(set(used_sources), key=_LOG_SIZE_SOURCE_ORDER.index)
            return (total, source)
        except Exception:
            return None

    def fetch_logs(self, *, service: str, env: str, run_id: str) -> str:
        base = self._base(service)
        proj = self._enc_project(service)
        tok_env = self._tok_env(service)
        chunks: List[str] = []
        for jid in self._resolve_job_ids(service, run_id):
            url = f"{base}/api/v4/projects/{proj}/jobs/{urllib.parse.quote(jid, safe='')}/trace"
            txt, err, _ = self.http_fn(
                url,
                method="GET",
                token_env=tok_env,
                auth_scheme="PRIVATE-TOKEN",
                timeout=self._timeout(),
                expect_json=False,
            )
            if not err and isinstance(txt, str) and txt:
                chunks.append(txt[-_MAX_LOG_BYTES:])
        return "\n".join(chunks)[-_MAX_LOG_BYTES:]

    def check_credentials(self) -> CredentialCheckResult:
        base_check = super().check_credentials()
        if not base_check.ok:
            return base_check
        base = self._base("")
        tok_env = self._tok_env("")
        _data, err, _ = self.http_fn(
            f"{base}/api/v4/user",
            method="GET",
            token_env=tok_env,
            auth_scheme="PRIVATE-TOKEN",
            timeout=self._timeout(),
            expect_json=True,
        )
        if err:
            return CredentialCheckResult(ok=False, provider=self.provider_id, message=f"GitLab auth failed: {err}")

        warnings: List[str] = []
        enterprise: Optional[bool] = None
        protected_env: Any = "unknown"
        try:
            meta_data, meta_err, meta_info = self.http_fn(
                f"{base}/api/v4/metadata",
                method="GET",
                token_env=tok_env,
                auth_scheme="PRIVATE-TOKEN",
                timeout=min(5, self._timeout()),
                expect_json=True,
            )
            if meta_err and int(meta_info.get("status_code") or 0) == 404:
                meta_data, meta_err, _ = self.http_fn(
                    f"{base}/api/v4/version",
                    method="GET",
                    token_env=tok_env,
                    auth_scheme="PRIVATE-TOKEN",
                    timeout=min(5, self._timeout()),
                    expect_json=True,
                )
            if not meta_err and isinstance(meta_data, dict) and isinstance(meta_data.get("enterprise"), bool):
                enterprise = meta_data["enterprise"]

            raw_proj = str(self.service_cfg("").get("project") or "").strip().strip("/")
            if raw_proj:
                proj = urllib.parse.quote(raw_proj, safe="")
                _pe_data, pe_err, pe_meta = self.http_fn(
                    f"{base}/api/v4/projects/{proj}/protected_environments",
                    method="GET",
                    token_env=tok_env,
                    auth_scheme="PRIVATE-TOKEN",
                    timeout=min(5, self._timeout()),
                    expect_json=True,
                )
                pe_status = int(pe_meta.get("status_code") or 0)
                if not pe_err and pe_status in (0, 200):
                    protected_env = True
                elif pe_status == 404:
                    if enterprise is False:
                        protected_env = False
                    else:
                        _p_data, p_err, p_meta = self.http_fn(
                            f"{base}/api/v4/projects/{proj}",
                            method="GET",
                            token_env=tok_env,
                            auth_scheme="PRIVATE-TOKEN",
                            timeout=min(5, self._timeout()),
                            expect_json=True,
                        )
                        if not p_err and int(p_meta.get("status_code") or 0) in (0, 200):
                            protected_env = False
                        else:
                            protected_env = "unknown"
                else:
                    protected_env = "unknown"
            elif enterprise is False:
                protected_env = False
        except Exception:
            protected_env = "unknown"

        if protected_env is False:
            warnings.append(
                "GitLab Protected Environments API is unavailable (likely CE/Free tier). "
                "Harden prod with the 4-layer Free-tier boundary: protected branch, ref_protected fast-lane runner, "
                "fail-closed ALLOWED_PROD_APPROVERS (with user-defined pipeline variable override restricted), "
                "and ACP HITL-* correlation."
            )

        capabilities: Dict[str, Any] = {
            "protected_environments": protected_env,
            "enterprise": enterprise,
        }
        return CredentialCheckResult(
            ok=True,
            provider=self.provider_id,
            message="Authenticated against GitLab API.",
            warnings=tuple(warnings),
            capabilities=capabilities,
        )

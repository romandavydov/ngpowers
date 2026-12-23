#!/usr/bin/env python3
"""
bitbucket.py - Bitbucket Pipelines release provider adapter (custom pipeline trigger,
step status polling, and ReleaseVerdict v1 log-marker extraction).
"""

from __future__ import annotations

import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

from ngpowers.ops.release_providers.base import (
    CredentialCheckResult,
    ReleaseProvider,
    ReleaseProviderError,
    ReleaseRunRef,
    ReleaseRunStatus,
    VerdictFetchResult,
    probe_http_log_size_via_range,
)
from ngpowers.ops.release_verdict import extract_verdict_from_log

_MAX_LOG_BYTES = 256 * 1024


def _map_bb_state(state_obj: Dict[str, Any]) -> str:
    name = str(state_obj.get("name") or "").strip().upper()
    res_obj = state_obj.get("result") if isinstance(state_obj.get("result"), dict) else {}
    res_name = str(res_obj.get("name") or "").strip().upper()
    if name in ("PENDING", "PAUSED"):
        return "queued"
    if name == "IN_PROGRESS":
        return "running"
    if name == "COMPLETED":
        if res_name == "SUCCESSFUL":
            return "succeeded"
        if res_name == "STOPPED":
            return "canceled"
        if res_name in ("FAILED", "ERROR"):
            return "failed"
    return "unknown"


class BitbucketPipelinesProvider(ReleaseProvider):
    provider_id = "bitbucket_pipelines"

    def _base(self, service: str) -> str:
        cfg = self.service_cfg(service)
        return str(cfg.get("base_url") or "https://api.bitbucket.org").strip().rstrip("/")

    def _repo(self, service: str) -> tuple[str, str]:
        cfg = self.service_cfg(service)
        proj = str(cfg.get("project") or "").strip().strip("/")
        if "/" not in proj:
            raise ReleaseProviderError(
                "pslc.ci.project must be 'workspace/repo' for bitbucket_pipelines.",
                error_code="release_config_invalid",
            )
        ws, repo = proj.split("/", 1)
        return urllib.parse.quote(ws, safe=""), urllib.parse.quote(repo, safe="")

    def _auth(self, service: str) -> Dict[str, str]:
        cfg = self.service_cfg(service)
        tok_env = str(cfg.get("token_env") or "BITBUCKET_TOKEN").strip()
        user_env = str(cfg.get("user_env") or "").strip()
        scheme = str(cfg.get("auth_scheme") or "Bearer").strip()
        return {"token_env": tok_env, "basic_user_env": user_env, "auth_scheme": scheme}

    def _trigger(
        self,
        *,
        service: str,
        env: str,
        ref: str,
        pattern: str,
        variables: Dict[str, str],
    ) -> ReleaseRunRef:
        base = self._base(service)
        ws, repo = self._repo(service)
        auth = self._auth(service)
        body = {
            "target": {
                "type": "pipeline_ref_target",
                "ref_type": "branch",
                "ref_name": self.resolve_default_ref(service, ref),
                "selector": {"type": "custom", "pattern": pattern or "release-promote"},
            },
            "variables": [{"key": k, "value": v} for k, v in variables.items() if v != ""],
        }
        url = f"{base}/2.0/repositories/{ws}/{repo}/pipelines/"
        data, err, meta = self.http_fn(
            url,
            method="POST",
            json_body=body,
            timeout=self._timeout(),
            expect_json=True,
            **auth,
        )
        if err or not isinstance(data, dict):
            code = "release_auth_failed" if meta.get("status_code") in (401, 403) else "release_provider_error"
            raise ReleaseProviderError(f"bitbucket_pipelines trigger failed: {err}", error_code=code, status_code=int(meta.get("status_code") or 0))
        uuid = str(data.get("uuid") or "")
        links = data.get("links") if isinstance(data.get("links"), dict) else {}
        html_url = str((links.get("html") or {}).get("href") or "")
        return ReleaseRunRef(
            provider=self.provider_id,
            run_id=uuid,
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
        cfg = self.service_cfg(service)
        pattern = str(cfg.get("default_workflow") or "release-promote").strip()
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
            "TASK_ID": task_id,
        }
        variables.update(self._batch_vars(service, clean_svcs or None))
        return self._trigger(
            service=service,
            env=env,
            ref=self.resolve_default_ref(service, ref),
            pattern=pattern,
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
        pattern = str(cfg.get("rollback_workflow") or cfg.get("default_workflow") or "release-rollback").strip()
        return self._trigger(
            service=service,
            env=env,
            ref=self.resolve_default_ref(service, ref),
            pattern=pattern,
            variables={
                "SERVICE_ID": service,
                "TARGET_ENV": env,
                "NGP_TARGET_REF": to_ref,
                "NGP_TRIGGER_TYPE": "rollback",
                "NGP_APPROVAL_ID": approval_id,
                "NGP_RISK_SCORE": "" if risk_score is None else str(risk_score),
                "TASK_ID": task_id,
            },
        )

    def get_status(self, *, service: str, env: str, run_id: str = "") -> ReleaseRunStatus:
        base = self._base(service)
        ws, repo = self._repo(service)
        auth = self._auth(service)
        rid = urllib.parse.quote(str(run_id or ""), safe="{}")
        url = (
            f"{base}/2.0/repositories/{ws}/{repo}/pipelines/{rid}"
            if rid
            else f"{base}/2.0/repositories/{ws}/{repo}/pipelines/?sort=-created_on&pagelen=1"
        )
        data, err, meta = self.http_fn(
            url,
            method="GET",
            timeout=self._timeout(),
            expect_json=True,
            **auth,
        )
        if err or not isinstance(data, dict):
            code = "release_auth_failed" if meta.get("status_code") in (401, 403) else "release_provider_error"
            raise ReleaseProviderError(f"bitbucket_pipelines status failed: {err}", error_code=code)
        obj = (data.get("values") or [{}])[0] if "values" in data else data
        st_obj = obj.get("state") if isinstance(obj.get("state"), dict) else {}
        state = _map_bb_state(st_obj)
        links = obj.get("links") if isinstance(obj.get("links"), dict) else {}
        html_url = str((links.get("html") or {}).get("href") or "")
        return ReleaseRunStatus(
            provider=self.provider_id,
            run_id=str(obj.get("uuid") or run_id),
            state=state,
            raw_status=str(st_obj.get("name") or ""),
            pipeline_url=html_url,
            job_url=html_url,
            updated_run_id=str(obj.get("uuid") or run_id),
        )

    def fetch_verdict_result(self, *, service: str, env: str, run_id: str) -> VerdictFetchResult:
        logs = self.fetch_logs(service=service, env=env, run_id=run_id)
        verdict = extract_verdict_from_log(logs)
        return VerdictFetchResult(
            verdict=verdict,
            source="log_marker" if verdict is not None else "none",
            raw_logs=logs,
        )

    def fetch_verdict(self, *, service: str, env: str, run_id: str) -> Optional[Dict[str, Any]]:
        return self.fetch_verdict_result(service=service, env=env, run_id=run_id).verdict

    def get_log_size_bytes(self, *, service: str, env: str, run_id: str) -> Optional[Tuple[int, str]]:
        if not run_id:
            return None
        try:
            base = self._base(service)
            ws, repo = self._repo(service)
            auth = self._auth(service)
            rid = urllib.parse.quote(str(run_id), safe="{}")
            steps_url = f"{base}/2.0/repositories/{ws}/{repo}/pipelines/{rid}/steps/"
            data, err, _ = self.http_fn(
                steps_url,
                method="GET",
                timeout=min(5, self._timeout()),
                expect_json=True,
                **auth,
            )
            if err or not isinstance(data, dict):
                return None
            total = 0
            used_sources: List[str] = []
            for step in data.get("values") or []:
                suuid = urllib.parse.quote(str(step.get("uuid") or ""), safe="{}")
                if not suuid:
                    continue
                log_url = f"{base}/2.0/repositories/{ws}/{repo}/pipelines/{rid}/steps/{suuid}/log"
                _d, lerr, lmeta = self.http_fn(
                    log_url,
                    method="HEAD",
                    timeout=min(5, self._timeout()),
                    expect_json=False,
                    follow_redirects=True,
                    **auth,
                )
                if lerr or int(lmeta.get("status_code") or 0) >= 400:
                    continue
                hdrs = {str(k).lower(): str(v) for k, v in (lmeta.get("headers") or {}).items()}
                raw_cl = hdrs.get("content-length", "").strip()
                if raw_cl.isdigit() and int(raw_cl) > 0:
                    total += int(raw_cl)
                    used_sources.append("head_content_length")
                    continue
                range_size = probe_http_log_size_via_range(
                    self.http_fn,
                    log_url,
                    timeout=min(5, self._timeout()),
                    follow_redirects=True,
                    **auth,
                )
                if range_size is not None and range_size > 0:
                    total += range_size
                    used_sources.append("range_probe")
            if total <= 0:
                return None
            source = "range_probe" if "range_probe" in used_sources else "head_content_length"
            return (total, source)
        except Exception:
            return None

    def fetch_logs(self, *, service: str, env: str, run_id: str) -> str:
        if not run_id:
            return ""
        base = self._base(service)
        ws, repo = self._repo(service)
        auth = self._auth(service)
        rid = urllib.parse.quote(str(run_id), safe="{}")
        steps_url = f"{base}/2.0/repositories/{ws}/{repo}/pipelines/{rid}/steps/"
        data, err, _ = self.http_fn(
            steps_url,
            method="GET",
            timeout=self._timeout(),
            expect_json=True,
            **auth,
        )
        if err or not isinstance(data, dict):
            return ""
        chunks: List[str] = []
        for step in data.get("values") or []:
            suuid = urllib.parse.quote(str(step.get("uuid") or ""), safe="{}")
            if not suuid:
                continue
            log_url = f"{base}/2.0/repositories/{ws}/{repo}/pipelines/{rid}/steps/{suuid}/log"
            txt, lerr, _ = self.http_fn(
                log_url,
                method="GET",
                timeout=self._timeout(),
                expect_json=False,
                follow_redirects=True,
                **auth,
            )
            if not lerr and isinstance(txt, str) and txt:
                chunks.append(txt[-_MAX_LOG_BYTES:])
        return "\n".join(chunks)[-_MAX_LOG_BYTES:]

    def check_credentials(self) -> CredentialCheckResult:
        base_check = super().check_credentials()
        if not base_check.ok:
            return base_check
        base = self._base("")
        auth = self._auth("")
        _data, err, _ = self.http_fn(
            f"{base}/2.0/user",
            method="GET",
            timeout=self._timeout(),
            expect_json=True,
            **auth,
        )
        if err:
            return CredentialCheckResult(ok=False, provider=self.provider_id, message=f"Bitbucket auth failed: {err}")
        return CredentialCheckResult(ok=True, provider=self.provider_id, message="Authenticated against Bitbucket API.")

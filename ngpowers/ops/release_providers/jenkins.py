#!/usr/bin/env python3
"""
jenkins.py - Jenkins CI release provider adapter (CSRF crumb, BasicAuth via env,
parameterized build trigger, queue -> build resolution, archived artifact, progressive log).
"""

from __future__ import annotations

import re
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

from ngpowers.ops.release_providers.base import (
    CredentialCheckResult,
    ReleaseProvider,
    ReleaseProviderError,
    ReleaseRunRef,
    ReleaseRunStatus,
    VerdictFetchResult,
)
from ngpowers.ops.release_verdict import extract_verdict_from_log

_MAX_LOG_BYTES = 256 * 1024
_RE_QUEUE_ID = re.compile(r"/queue/item/(\d+)")


def _encode_job_path(project: str) -> str:
    parts = [p for p in str(project or "").strip("/").split("/") if p]
    if not parts:
        raise ReleaseProviderError(
            "pslc.ci.project (Jenkins job path, e.g. 'platform/orders-release') is required.",
            error_code="release_config_invalid",
        )
    return "/job/".join(urllib.parse.quote(p, safe="") for p in parts)


class JenkinsProvider(ReleaseProvider):
    provider_id = "jenkins"

    def _base(self, service: str) -> str:
        cfg = self.service_cfg(service)
        base = str(cfg.get("base_url") or "").strip().rstrip("/")
        if not base:
            raise ReleaseProviderError(
                "pslc.ci.base_url is required for jenkins provider.",
                error_code="release_config_invalid",
            )
        return base

    def _job_path(self, service: str) -> str:
        cfg = self.service_cfg(service)
        proj = str(cfg.get("project") or cfg.get("default_workflow") or "").strip()
        return _encode_job_path(proj)

    def _auth(self, service: str) -> tuple[str, str]:
        cfg = self.service_cfg(service)
        user_env = str(cfg.get("user_env") or "JENKINS_USER").strip()
        tok_env = str(cfg.get("token_env") or "JENKINS_TOKEN").strip()
        return user_env, tok_env

    def _crumb_header(self, service: str) -> Dict[str, str]:
        base = self._base(service)
        user_env, tok_env = self._auth(service)
        data, err, meta = self.http_fn(
            f"{base}/crumbIssuer/api/json",
            method="GET",
            token_env=tok_env,
            basic_user_env=user_env,
            timeout=self._timeout(),
            expect_json=True,
        )
        if err:
            # 404 means CSRF crumb issuer is disabled on this Jenkins controller
            if int(meta.get("status_code") or 0) == 404:
                return {}
            return {}
        if isinstance(data, dict) and data.get("crumbRequestField") and data.get("crumb"):
            return {str(data["crumbRequestField"]): str(data["crumb"])}
        return {}

    def _trigger(self, *, service: str, env: str, params: Dict[str, str]) -> ReleaseRunRef:
        base = self._base(service)
        job_path = self._job_path(service)
        user_env, tok_env = self._auth(service)
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        headers.update(self._crumb_header(service))
        encoded_body = urllib.parse.urlencode({k: v for k, v in params.items() if v != ""}).encode("utf-8")
        url = f"{base}/job/{job_path}/buildWithParameters"
        _data, err, meta = self.http_fn(
            url,
            method="POST",
            raw_body=encoded_body,
            token_env=tok_env,
            basic_user_env=user_env,
            headers=headers,
            timeout=self._timeout(),
            expect_json=False,
        )
        if err:
            code = "release_auth_failed" if meta.get("status_code") in (401, 403) else "release_provider_error"
            raise ReleaseProviderError(f"jenkins build trigger failed: {err}", error_code=code, status_code=int(meta.get("status_code") or 0))
        loc = str((meta.get("headers") or {}).get("location") or "")
        m = _RE_QUEUE_ID.search(loc)
        run_id = f"queue:{m.group(1)}" if m else "queue:latest"
        return ReleaseRunRef(
            provider=self.provider_id,
            run_id=run_id,
            service=service,
            env=env,
            pipeline_url=loc or f"{base}/job/{job_path}/",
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
        params: Dict[str, str] = {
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
        params.update(self._batch_vars(service, clean_svcs or None))
        return self._trigger(
            service=service,
            env=env,
            params=params,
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
        params: Dict[str, str] = {
            "SERVICE_ID": service,
            "TARGET_ENV": env,
            "NGP_TARGET_REF": to_ref,
            "NGP_TRIGGER_TYPE": "rollback",
            "NGP_APPROVAL_ID": approval_id,
            "NGP_RISK_SCORE": "" if risk_score is None else str(risk_score),
            "TASK_ID": task_id,
        }
        if str(ref or "").strip():
            params["NGP_REF"] = str(ref).strip()
        return self._trigger(
            service=service,
            env=env,
            params=params,
        )

    def get_status(self, *, service: str, env: str, run_id: str = "") -> ReleaseRunStatus:
        base = self._base(service)
        job_path = self._job_path(service)
        user_env, tok_env = self._auth(service)
        rid = str(run_id or "").strip()

        if rid.startswith("queue:") and rid[6:].isdigit():
            qid = rid[6:]
            qdata, qerr, qmeta = self.http_fn(
                f"{base}/queue/item/{qid}/api/json",
                method="GET",
                token_env=tok_env,
                basic_user_env=user_env,
                timeout=self._timeout(),
                expect_json=True,
            )
            if qerr or not isinstance(qdata, dict):
                code = "release_auth_failed" if qmeta.get("status_code") in (401, 403) else "release_provider_error"
                raise ReleaseProviderError(f"jenkins queue poll failed: {qerr}", error_code=code)
            if qdata.get("cancelled"):
                return ReleaseRunStatus(provider=self.provider_id, run_id=rid, state="canceled", raw_status="queue_cancelled")
            exe = qdata.get("executable") if isinstance(qdata.get("executable"), dict) else None
            if exe and exe.get("number") is not None:
                rid = str(exe["number"])
            else:
                return ReleaseRunStatus(provider=self.provider_id, run_id=rid, state="queued", raw_status="in_queue")

        build_seg = urllib.parse.quote(rid, safe="") if rid and not rid.startswith("queue:") else "lastBuild"
        data, err, meta = self.http_fn(
            f"{base}/job/{job_path}/{build_seg}/api/json",
            method="GET",
            token_env=tok_env,
            basic_user_env=user_env,
            timeout=self._timeout(),
            expect_json=True,
        )
        if err or not isinstance(data, dict):
            code = "release_auth_failed" if meta.get("status_code") in (401, 403) else "release_provider_error"
            raise ReleaseProviderError(f"jenkins build status failed: {err}", error_code=code)

        building = bool(data.get("building"))
        result = str(data.get("result") or "").strip().upper()
        if building:
            state = "running"
        elif result == "SUCCESS":
            state = "succeeded"
        elif result == "ABORTED":
            state = "canceled"
        elif result in ("FAILURE", "UNSTABLE"):
            state = "failed"
        else:
            state = "queued"
        build_num = str(data.get("number") or rid)
        build_url = str(data.get("url") or f"{base}/job/{job_path}/{build_num}/")
        return ReleaseRunStatus(
            provider=self.provider_id,
            run_id=build_num,
            state=state,
            raw_status="BUILDING" if building else result,
            pipeline_url=build_url,
            job_url=build_url,
            updated_run_id=build_num,
        )

    def fetch_verdict_result(self, *, service: str, env: str, run_id: str) -> VerdictFetchResult:
        if not run_id or run_id.startswith("queue:"):
            return VerdictFetchResult(verdict=None, source="none", raw_logs="")
        base = self._base(service)
        job_path = self._job_path(service)
        user_env, tok_env = self._auth(service)
        url = f"{base}/job/{job_path}/{urllib.parse.quote(str(run_id), safe='')}/artifact/release-verdict.json"
        data, err, _ = self.http_fn(
            url,
            method="GET",
            token_env=tok_env,
            basic_user_env=user_env,
            timeout=self._timeout(),
            expect_json=True,
        )
        if not err and isinstance(data, dict) and str(data.get("schema_version") or "") == "1.0":
            return VerdictFetchResult(verdict=data, source="artifact", raw_logs="")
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
        if not run_id or run_id.startswith("queue:"):
            return None
        try:
            base = self._base(service)
            job_path = self._job_path(service)
            user_env, tok_env = self._auth(service)
            url = f"{base}/job/{job_path}/{urllib.parse.quote(str(run_id), safe='')}/logText/progressiveText?start=0"
            _d, err, meta = self.http_fn(
                url,
                method="HEAD",
                token_env=tok_env,
                basic_user_env=user_env,
                timeout=min(5, self._timeout()),
                expect_json=False,
            )
            if err or int(meta.get("status_code") or 0) >= 400:
                return None
            hdrs = {str(k).lower(): str(v) for k, v in (meta.get("headers") or {}).items()}
            raw_ts = hdrs.get("x-text-size", "").strip()
            if raw_ts.isdigit() and int(raw_ts) > 0:
                return (int(raw_ts), "x_text_size")
            raw_cl = hdrs.get("content-length", "").strip()
            if raw_cl.isdigit() and int(raw_cl) > 0:
                return (int(raw_cl), "head_content_length")
            return None
        except Exception:
            return None

    def fetch_logs(self, *, service: str, env: str, run_id: str) -> str:
        if not run_id or run_id.startswith("queue:"):
            return ""
        base = self._base(service)
        job_path = self._job_path(service)
        user_env, tok_env = self._auth(service)
        url = f"{base}/job/{job_path}/{urllib.parse.quote(str(run_id), safe='')}/logText/progressiveText?start=0"
        txt, err, _ = self.http_fn(
            url,
            method="GET",
            token_env=tok_env,
            basic_user_env=user_env,
            timeout=self._timeout(),
            expect_json=False,
        )
        if err or not isinstance(txt, str):
            return ""
        return txt[-_MAX_LOG_BYTES:]

    def check_credentials(self) -> CredentialCheckResult:
        base_check = super().check_credentials()
        if not base_check.ok:
            return base_check
        base = self._base("")
        user_env, tok_env = self._auth("")
        _data, err, _ = self.http_fn(
            f"{base}/whoAmI/api/json",
            method="GET",
            token_env=tok_env,
            basic_user_env=user_env,
            timeout=self._timeout(),
            expect_json=True,
        )
        if err:
            return CredentialCheckResult(ok=False, provider=self.provider_id, message=f"Jenkins auth failed: {err}")
        return CredentialCheckResult(ok=True, provider=self.provider_id, message="Authenticated against Jenkins API.")

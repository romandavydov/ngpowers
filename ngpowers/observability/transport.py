#!/usr/bin/env python3
"""Shared read-only HTTP transport, ENV-only auth header builder, TLS/proxy resolver, and error classifier."""

from __future__ import annotations

import base64
import os
from typing import Any, Dict, Mapping, Optional, Tuple

from ngpowers.core.network import http_request_json_direct


def build_auth_headers(
    cfg: Mapping[str, Any],
    *,
    default_token_env: str = "",
    default_scheme: str = "Bearer",
) -> Tuple[Dict[str, str], Optional[str]]:
    """Build HTTP auth headers strictly from ENV variable references (never returns raw secrets in errors)."""
    headers: Dict[str, str] = {}
    auth_cfg = cfg.get("auth") if isinstance(cfg.get("auth"), Mapping) else {}

    auth_type = str(auth_cfg.get("type") or "").strip().lower()
    token_env = str(auth_cfg.get("token_env") or cfg.get("token_env") or default_token_env or "").strip()
    user_env = str(auth_cfg.get("user_env") or cfg.get("user_env") or "").strip()
    password_env = str(auth_cfg.get("password_env") or cfg.get("password_env") or "").strip()
    header_name = str(auth_cfg.get("header_name") or "").strip()
    header_prefix = str(auth_cfg.get("header_prefix") or "")

    # Infer auth_type when omitted for concise config.yml entries
    if not auth_type:
        if header_name and token_env:
            auth_type = "header"
        elif user_env and password_env:
            auth_type = "basic"
        elif token_env:
            auth_type = "api_key" if default_scheme.lower() == "apikey" else "bearer"
        else:
            auth_type = "none"

    if auth_type == "basic":
        if user_env and password_env:
            user = os.environ.get(user_env, "")
            pwd = os.environ.get(password_env, "")
            if user or pwd:
                encoded = base64.b64encode(f"{user}:{pwd}".encode("utf-8")).decode("ascii")
                headers["Authorization"] = f"Basic {encoded}"
            else:
                return headers, f"Missing Basic auth env vars ({user_env}/{password_env})"
    elif auth_type == "api_key":
        if token_env:
            tok = os.environ.get(token_env, "").strip()
            if tok:
                headers["Authorization"] = f"ApiKey {tok}"
    elif auth_type == "bearer":
        if token_env:
            tok = os.environ.get(token_env, "").strip()
            if tok:
                headers["Authorization"] = f"Bearer {tok}" if default_scheme else tok
    elif auth_type == "header":
        if header_name and token_env:
            tok = os.environ.get(token_env, "").strip()
            if tok:
                headers[header_name] = f"{header_prefix}{tok}"

    # Support multi-header ENV references (e.g. Datadog DD-API-KEY + DD-APPLICATION-KEY)
    extra_env = auth_cfg.get("headers_env")
    if isinstance(extra_env, Mapping):
        for h_name, env_var in extra_env.items():
            ev_name = str(env_var or "").strip()
            if ev_name:
                val = os.environ.get(ev_name, "").strip()
                if val:
                    headers[str(h_name)] = val

    return headers, None


def resolve_tls_and_proxy(
    cfg: Optional[Mapping[str, Any]] = None,
    net_cfg: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Merge connector-level TLS/mTLS/proxy overrides with project-level `network` config."""
    c = cfg if isinstance(cfg, Mapping) else {}
    n = net_cfg if isinstance(net_cfg, Mapping) else {}

    ca_bundle = str(c.get("ca_bundle") or n.get("ca_bundle") or "").strip()
    proxy_url = str(c.get("proxy_url") or n.get("proxy_url") or "").strip()
    tls_verify = bool(c.get("tls_verify", True))

    cert_env = str(c.get("client_cert_env") or "").strip()
    key_env = str(c.get("client_key_env") or "").strip()
    client_cert = str(os.environ.get(cert_env, "").strip() if cert_env else c.get("client_cert") or "").strip()
    client_key = str(os.environ.get(key_env, "").strip() if key_env else c.get("client_key") or "").strip()

    return {
        "ca_bundle": ca_bundle,
        "proxy_url": proxy_url,
        "tls_verify": tls_verify,
        "client_cert": client_cert,
        "client_key": client_key,
    }


def classify_transport_error(err: Optional[str], meta: Mapping[str, Any]) -> str:
    """Map HTTP/network transport failures to canonical SSOT v1 connector error codes."""
    if not err:
        return ""
    status = int(meta.get("status_code") or 0)
    kind = str(meta.get("failure_kind") or "").lower()
    if status in (401, 403):
        return "connector_auth_failed"
    if kind in ("connect_timeout", "read_timeout") or "timeout" in err.lower():
        return "connector_timeout"
    if kind == "tls_error":
        return "connector_tls_failed"
    if kind == "invalid_url":
        return "connector_config_invalid"
    if kind in ("dns_error", "tcp_unreachable", "upstream_5xx", "block_response", "offline_cooldown") or status >= 500:
        return "connector_unreachable"
    if status >= 400 or "json" in err.lower():
        return "connector_query_failed"
    return "connector_unreachable"


def request_json(
    url: str,
    *,
    method: str = "GET",
    json_body: Optional[Any] = None,
    raw_body: Optional[bytes] = None,
    cfg: Optional[Mapping[str, Any]] = None,
    net_cfg: Optional[Mapping[str, Any]] = None,
    extra_headers: Optional[Mapping[str, str]] = None,
    default_token_env: str = "",
    default_scheme: str = "Bearer",
    timeout: int = 10,
    expect_json: bool = True,
) -> Tuple[Optional[Any], Optional[str], Dict[str, Any]]:
    """Execute a bounded read-only HTTP GET/POST with unified auth, CA/mTLS/proxy, and error taxonomy."""
    c = cfg if isinstance(cfg, Mapping) else {}
    auth_headers, auth_err = build_auth_headers(c, default_token_env=default_token_env, default_scheme=default_scheme)
    if auth_err:
        return None, auth_err, {
            "status_code": 0,
            "failure_kind": "config_error",
            "rtt_ms": 0,
            "raw_bytes": 0,
            "error_code": "connector_auth_failed",
        }

    req_headers: Dict[str, str] = {"Accept": "application/json", "User-Agent": "NGPowers-Observability/2.0"}
    req_headers.update(auth_headers)
    if isinstance(c.get("headers"), Mapping):
        for hk, hv in c["headers"].items():
            if hk and hv is not None:
                req_headers[str(hk)] = str(hv)
    if extra_headers:
        req_headers.update({str(k): str(v) for k, v in extra_headers.items()})

    tls_opts = resolve_tls_and_proxy(c, net_cfg)
    data, err, meta = http_request_json_direct(
        url,
        method=method,
        json_body=json_body,
        raw_body=raw_body,
        headers=req_headers,
        timeout=timeout,
        expect_json=expect_json,
        **tls_opts,
    )
    if err:
        meta["error_code"] = classify_transport_error(err, meta)
    return data, err, meta

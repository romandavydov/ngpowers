#!/usr/bin/env python3
"""
network.py - Unified Endpoint Resolution, Mirror Failover (.dev -> .ru),
Bounded Stdlib HTTP Transport, and Detached Worker Spawner for NGPowers.
"""

from __future__ import annotations

import argparse
import http.client
import ipaddress
import json
import os
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from ngpowers.core.config import bootstrap_framework_paths, get_network_config, get_user_config_dir
from ngpowers.core.mirror_state import (
    MirrorStateStore,
    acquire_worker_lock,
    is_cooldown_active,
    touch_cooldown,
)

bootstrap_framework_paths()

MIRROR_DOMAINS: Dict[str, str] = {
    "dev": "ngpowers.dev",
    "ru": "ngpowers.ru",
}
VALID_MIRROR_MODES = frozenset({"auto", "dev", "ru", "off"})
_TRUTHY_VALUES = frozenset({"1", "true", "yes", "on"})


class FailureKind(str, Enum):
    NONE = "none"
    DNS_ERROR = "dns_error"
    DNS_SINKHOLE = "dns_sinkhole"
    CONNECT_TIMEOUT = "connect_timeout"
    TCP_UNREACHABLE = "tcp_unreachable"
    TLS_ERROR = "tls_error"
    READ_TIMEOUT = "read_timeout"
    BLOCK_RESPONSE = "block_response"
    UPSTREAM_5XX = "upstream_5xx"
    CLIENT_4XX = "client_4xx"
    INVALID_URL = "invalid_url"
    DISABLED = "disabled"
    OFFLINE_COOLDOWN = "offline_cooldown"
    UNKNOWN = "unknown"


FAILOVER_ELIGIBLE_FAILURES = frozenset({
    FailureKind.DNS_ERROR,
    FailureKind.DNS_SINKHOLE,
    FailureKind.CONNECT_TIMEOUT,
    FailureKind.TCP_UNREACHABLE,
    FailureKind.TLS_ERROR,
    FailureKind.READ_TIMEOUT,
    FailureKind.BLOCK_RESPONSE,
    FailureKind.UPSTREAM_5XX,
})


@dataclass(frozen=True)
class ServiceSpec:
    name: str
    subdomain: str
    default_path: str
    env_override: str


SERVICE_SPECS: Dict[str, ServiceSpec] = {
    "telemetry": ServiceSpec(
        name="telemetry",
        subdomain="telemetry",
        default_path="/v1/events",
        env_override="NGPOWERS_TELEMETRY_ENDPOINT",
    ),
    "docs": ServiceSpec(
        name="docs",
        subdomain="",
        default_path="/docs",
        env_override="NGPOWERS_DOCS_ENDPOINT",
    ),
    "updates": ServiceSpec(
        name="updates",
        subdomain="",
        default_path="/version.json",
        env_override="NGPOWERS_UPDATES_ENDPOINT",
    ),
    "web": ServiceSpec(
        name="web",
        subdomain="",
        default_path="/",
        env_override="NGPOWERS_WEB_ENDPOINT",
    ),
}


@dataclass(frozen=True)
class ResolvedTarget:
    service: str
    mode: str
    primary_url: Optional[str]
    fallback_url: Optional[str]
    primary_mirror: Optional[str]
    fallback_mirror: Optional[str]
    source: str
    is_explicit: bool = False
    disabled_reason: str = ""
    should_probe_dev: bool = False


@dataclass
class HttpResponse:
    ok: bool
    status_code: int = 0
    headers: Dict[str, str] = field(default_factory=dict)
    body: str = ""
    json_data: Any = None
    url: str = ""
    mirror: str = ""
    rtt_ms: int = 0
    failure_kind: FailureKind = FailureKind.NONE
    error: str = ""
    attempts: List[Dict[str, Any]] = field(default_factory=list)


def is_truthy_env(value: Optional[str]) -> bool:
    return str(value or "").strip().lower() in _TRUTHY_VALUES


def validate_http_url(url: str) -> str:
    """Validate that `url` uses http/https with a non-empty host and no whitespace/control chars."""
    raw = str(url or "").strip()
    if not raw or any(ord(ch) < 32 or ch.isspace() for ch in raw):
        raise ValueError(f"Invalid URL: {url!r}")
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc or not parsed.hostname:
        raise ValueError(f"Unsupported URL scheme or host: {url!r}")
    return raw


def _is_mirror_host(hostname: Optional[str]) -> bool:
    host = (hostname or "").strip().lower().rstrip(".")
    return any(
        host == apex or host.endswith(f".{apex}")
        for apex in MIRROR_DOMAINS.values()
    )


def rewrite_mirror_url(url: str, target_mirror: str) -> str:
    """Adapt an `*.ngpowers.{dev,ru}` URL to `target_mirror` (`dev` or `ru`), preserving non-mirror URLs."""
    raw = str(url or "").strip()
    if target_mirror not in MIRROR_DOMAINS or not raw:
        return raw
    try:
        parsed = urllib.parse.urlparse(raw)
    except ValueError:
        return raw
    host = (parsed.hostname or "").lower()
    src_mirror = "dev" if (host == "ngpowers.dev" or host.endswith(".ngpowers.dev")) else (
        "ru" if (host == "ngpowers.ru" or host.endswith(".ngpowers.ru")) else ""
    )
    if not src_mirror or src_mirror == target_mirror:
        return raw
    src_apex = MIRROR_DOMAINS[src_mirror]
    dst_apex = MIRROR_DOMAINS[target_mirror]
    new_host = dst_apex if host == src_apex else f"{host[:-len(src_apex)]}{dst_apex}"
    port_suffix = f":{parsed.port}" if parsed.port else ""
    return urllib.parse.urlunparse(parsed._replace(netloc=f"{new_host}{port_suffix}"))


def _join_url(base_url: str, path: str) -> str:
    clean_base = base_url.rstrip("/")
    if not path:
        return base_url
    clean_path = path if path.startswith("/") else f"/{path}"
    parsed = urllib.parse.urlparse(clean_base)
    if parsed.path and parsed.path not in ("", "/"):
        return clean_base
    return f"{clean_base}{clean_path}"


def _build_service_url(
    service: str,
    mirror: str,
    path: str = "",
    mirror_bases: Optional[Mapping[str, Mapping[str, str]]] = None,
) -> str:
    spec = SERVICE_SPECS.get(service)
    eff_path = path or (spec.default_path if spec else "/")
    if mirror_bases and mirror in mirror_bases:
        m_map = mirror_bases[mirror]
        if service in m_map and m_map[service]:
            return validate_http_url(_join_url(str(m_map[service]), eff_path))
        if "_default" in m_map and m_map["_default"]:
            return validate_http_url(_join_url(str(m_map["_default"]), eff_path))

    apex = MIRROR_DOMAINS[mirror]
    sub = spec.subdomain if spec else service
    host = f"{sub}.{apex}" if sub else apex
    clean_path = eff_path if eff_path.startswith("/") else f"/{eff_path}"
    return f"https://{host}{clean_path}"


def _normalize_mirror_mode(raw: Optional[str]) -> Optional[str]:
    norm = str(raw or "").strip().lower()
    if norm in ("disabled", "disable", "offline", "none"):
        return "off"
    if norm in VALID_MIRROR_MODES:
        return norm
    return None


class EndpointResolver:
    """Resolves primary/fallback URLs using strict precedence: CLI > ENV > Project > User > Cache > Default."""

    def __init__(
        self,
        project_root: Optional[str] = None,
        cache_dir: Optional[str] = None,
        env: Optional[Mapping[str, str]] = None,
        state_store: Optional[MirrorStateStore] = None,
        mirror_bases: Optional[Mapping[str, Mapping[str, str]]] = None,
    ):
        self.project_root = project_root
        self.env = env if env is not None else os.environ
        if cache_dir is not None:
            self.cache_dir = os.path.abspath(cache_dir)
        elif self.env.get("NGPOWERS_CACHE_DIR"):
            self.cache_dir = os.path.abspath(os.path.expanduser(str(self.env["NGPOWERS_CACHE_DIR"])))
        else:
            self.cache_dir = get_user_config_dir()
        self.state_store = state_store or MirrorStateStore(self.cache_dir)
        self.mirror_bases = mirror_bases
        self._net_cfg = self._load_network_cfg()

    def _load_network_cfg(self) -> Dict[str, Any]:
        # Re-bind user config lookup when an isolated env dict provides NGPOWERS_CACHE_DIR
        prev_cache = os.environ.get("NGPOWERS_CACHE_DIR")
        custom_cache = self.env.get("NGPOWERS_CACHE_DIR") if self.env is not os.environ else None
        try:
            if custom_cache:
                os.environ["NGPOWERS_CACHE_DIR"] = str(custom_cache)
            return get_network_config(self.project_root)
        finally:
            if custom_cache:
                if prev_cache is None:
                    os.environ.pop("NGPOWERS_CACHE_DIR", None)
                else:
                    os.environ["NGPOWERS_CACHE_DIR"] = prev_cache

    @property
    def network_config(self) -> Dict[str, Any]:
        return dict(self._net_cfg)

    def resolve(
        self,
        service: str,
        *,
        path: str = "",
        mirror_override: Optional[str] = None,
        endpoint_override: Optional[str] = None,
        now: Optional[float] = None,
    ) -> ResolvedTarget:
        svc = str(service or "web").strip().lower()
        spec = SERVICE_SPECS.get(svc)

        # 1. Explicit CLI endpoint override
        if endpoint_override and str(endpoint_override).strip():
            url = validate_http_url(_join_url(str(endpoint_override).strip(), path))
            return ResolvedTarget(
                service=svc,
                mode="explicit",
                primary_url=url,
                fallback_url=None,
                primary_mirror="explicit",
                fallback_mirror=None,
                source="cli:endpoint",
                is_explicit=True,
            )

        # 2. Global offline / off ENV gate (takes precedence unless CLI mirror_override forces a mirror)
        if not mirror_override and is_truthy_env(self.env.get("NGPOWERS_OFFLINE")):
            return ResolvedTarget(
                service=svc,
                mode="off",
                primary_url=None,
                fallback_url=None,
                primary_mirror=None,
                fallback_mirror=None,
                source="env:NGPOWERS_OFFLINE",
                disabled_reason="NGPOWERS_OFFLINE is enabled",
            )

        # 3. Per-service explicit endpoint ENV override (disables .dev/.ru fallback)
        if spec and str(self.env.get(spec.env_override) or "").strip():
            raw_ep = str(self.env[spec.env_override]).strip()
            url = validate_http_url(_join_url(raw_ep, path))
            return ResolvedTarget(
                service=svc,
                mode="explicit",
                primary_url=url,
                fallback_url=None,
                primary_mirror="explicit",
                fallback_mirror=None,
                source=f"env:{spec.env_override}",
                is_explicit=True,
            )

        # 4. Config explicit endpoint override (project/user network.endpoints.<service>)
        endpoints_cfg = self._net_cfg.get("endpoints") if isinstance(self._net_cfg.get("endpoints"), dict) else {}
        cfg_ep = str(endpoints_cfg.get(svc) or "").strip()
        if cfg_ep and not mirror_override:
            url = validate_http_url(_join_url(cfg_ep, path))
            return ResolvedTarget(
                service=svc,
                mode="explicit",
                primary_url=url,
                fallback_url=None,
                primary_mirror="explicit",
                fallback_mirror=None,
                source=f"config:network.endpoints.{svc}",
                is_explicit=True,
            )

        # 5. Resolve mirror mode (CLI > ENV NGPOWERS_MIRROR > Config > Default 'auto')
        mode = "auto"
        source = "default"
        if mirror_override:
            norm = _normalize_mirror_mode(mirror_override)
            if not norm:
                raise ValueError(f"Invalid mirror mode: {mirror_override!r}")
            mode = norm
            source = "cli:mirror"
        elif str(self.env.get("NGPOWERS_MIRROR") or "").strip():
            norm = _normalize_mirror_mode(self.env.get("NGPOWERS_MIRROR"))
            if norm:
                mode = norm
                source = "env:NGPOWERS_MIRROR"
        else:
            norm_cfg = _normalize_mirror_mode(str(self._net_cfg.get("mirror") or "auto"))
            if norm_cfg:
                mode = norm_cfg
                source = "config:network.mirror"

        if mode == "off":
            return ResolvedTarget(
                service=svc,
                mode="off",
                primary_url=None,
                fallback_url=None,
                primary_mirror=None,
                fallback_mirror=None,
                source=source,
                disabled_reason="Mirror mode set to 'off'",
            )

        if mode in ("dev", "ru"):
            primary_url = _build_service_url(svc, mode, path=path, mirror_bases=self.mirror_bases)
            return ResolvedTarget(
                service=svc,
                mode=mode,
                primary_url=primary_url,
                fallback_url=None,
                primary_mirror=mode,
                fallback_mirror=None,
                source=source,
            )

        # Auto mode: check sticky cache
        eff_mirror, cache_src = self.state_store.get_effective_mirror(now=now)
        if eff_mirror == "ru":
            primary_url = _build_service_url(svc, "ru", path=path, mirror_bases=self.mirror_bases)
            fallback_url = _build_service_url(svc, "dev", path=path, mirror_bases=self.mirror_bases)
            return ResolvedTarget(
                service=svc,
                mode="auto",
                primary_url=primary_url,
                fallback_url=fallback_url,
                primary_mirror="ru",
                fallback_mirror="dev",
                source=f"sticky_cache ({source})",
                should_probe_dev=self.state_store.should_probe_dev(now=now),
            )

        primary_url = _build_service_url(svc, "dev", path=path, mirror_bases=self.mirror_bases)
        fallback_url = _build_service_url(svc, "ru", path=path, mirror_bases=self.mirror_bases)
        return ResolvedTarget(
            service=svc,
            mode="auto",
            primary_url=primary_url,
            fallback_url=fallback_url,
            primary_mirror="dev",
            fallback_mirror="ru",
            source=source,
        )


def _is_sinkhole_ip(ip_str: str) -> bool:
    try:
        ip_obj = ipaddress.ip_address(ip_str.split("%", 1)[0])
    except ValueError:
        return False
    return ip_obj.is_loopback or ip_obj.is_unspecified or ip_obj.is_link_local


def _resolve_addresses_bounded(
    host: str,
    port: int,
    timeout_s: float,
) -> Tuple[Optional[List[Tuple[int, int, int, str, Any]]], Optional[FailureKind], str]:
    """Run socket.getaddrinfo in a daemon thread capped by `timeout_s` so OS DNS never hangs the CLI."""
    result_box: Dict[str, Any] = {}
    done = threading.Event()

    def _lookup() -> None:
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            result_box["infos"] = infos
        except socket.gaierror as exc:
            result_box["gaierror"] = exc
        except OSError as exc:
            result_box["oserror"] = exc
        finally:
            done.set()

    worker = threading.Thread(target=_lookup, name="ngp-dns", daemon=True)
    worker.start()
    if not done.wait(max(0.05, timeout_s)):
        return None, FailureKind.DNS_ERROR, f"DNS resolution timed out after {timeout_s:.2f}s"

    if "gaierror" in result_box:
        return None, FailureKind.DNS_ERROR, f"DNS lookup failed: {result_box['gaierror']}"
    if "oserror" in result_box:
        return None, FailureKind.DNS_ERROR, f"DNS lookup error: {result_box['oserror']}"

    infos = result_box.get("infos") or []
    if not infos:
        return None, FailureKind.DNS_ERROR, f"DNS returned no addresses for {host}"

    # Cap to at most 2 addresses (preferring 1 IPv4 + 1 IPv6 when both exist) to avoid N*timeout blackholes
    v4 = [item for item in infos if item[0] == socket.AF_INET]
    v6 = [item for item in infos if item[0] == socket.AF_INET6]
    selected: List[Tuple[int, int, int, str, Any]] = []
    if v4:
        selected.append(v4[0])
    if v6:
        selected.append(v6[0])
    if not selected:
        selected = list(infos[:2])
    return selected[:2], None, ""


class _DeadlineHTTPConnection(http.client.HTTPConnection):
    """Stdlib HTTPConnection with bounded DNS, sinkhole detection, and monotonic deadline."""

    def __init__(
        self,
        host: str,
        port: Optional[int] = None,
        *,
        connect_timeout: float = 0.8,
        read_timeout: float = 1.2,
        deadline_mono: Optional[float] = None,
        check_dns_sinkhole: bool = False,
        tunneled: bool = False,
    ):
        super().__init__(host, port=port, timeout=read_timeout)
        self._connect_timeout = connect_timeout
        self._read_timeout = read_timeout
        self._deadline = deadline_mono if deadline_mono is not None else (time.monotonic() + connect_timeout + read_timeout)
        self._check_dns_sinkhole = check_dns_sinkhole
        self._tunneled = tunneled
        self.failure_kind: FailureKind = FailureKind.NONE
        self.failure_detail: str = ""

    def _remaining(self) -> float:
        return self._deadline - time.monotonic()

    def connect(self) -> None:
        rem = self._remaining()
        if rem <= 0:
            self.failure_kind = FailureKind.CONNECT_TIMEOUT
            raise TimeoutError("Overall request deadline exceeded before connect")

        infos, err_kind, err_msg = _resolve_addresses_bounded(
            self.host,
            self.port,
            min(self._connect_timeout, rem),
        )
        if err_kind is not None or not infos:
            self.failure_kind = err_kind or FailureKind.DNS_ERROR
            self.failure_detail = err_msg
            raise OSError(err_msg)

        if self._check_dns_sinkhole and not self._tunneled:
            for item in infos:
                ip_addr = str(item[4][0])
                if _is_sinkhole_ip(ip_addr):
                    self.failure_kind = FailureKind.DNS_SINKHOLE
                    self.failure_detail = f"DNS sinkhole detected for {self.host} -> {ip_addr}"
                    raise OSError(self.failure_detail)

        last_exc: Optional[BaseException] = None
        for af, socktype, proto, _canon, sa in infos:
            rem = self._remaining()
            if rem <= 0.01:
                self.failure_kind = FailureKind.CONNECT_TIMEOUT
                raise TimeoutError("Deadline exceeded during TCP connect")
            sock: Optional[socket.socket] = None
            try:
                sock = socket.socket(af, socktype, proto)
                sock.settimeout(min(self._connect_timeout, rem))
                sock.connect(sa)
                self.sock = sock
                return
            except TimeoutError as exc:
                last_exc = exc
                self.failure_kind = FailureKind.CONNECT_TIMEOUT
            except OSError as exc:
                last_exc = exc
                self.failure_kind = FailureKind.TCP_UNREACHABLE
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
        if last_exc is not None:
            raise last_exc


class _DeadlineHTTPSConnection(http.client.HTTPSConnection):
    """Stdlib HTTPSConnection with bounded DNS, sinkhole detection, and strict TLS verification."""

    def __init__(
        self,
        host: str,
        port: Optional[int] = None,
        *,
        context: Optional[ssl.SSLContext] = None,
        connect_timeout: float = 0.8,
        read_timeout: float = 1.2,
        deadline_mono: Optional[float] = None,
        check_dns_sinkhole: bool = False,
        tunneled: bool = False,
    ):
        super().__init__(host, port=port, timeout=read_timeout, context=context)
        self._connect_timeout = connect_timeout
        self._read_timeout = read_timeout
        self._deadline = deadline_mono if deadline_mono is not None else (time.monotonic() + connect_timeout + read_timeout)
        self._check_dns_sinkhole = check_dns_sinkhole
        self._tunneled = tunneled
        self.failure_kind: FailureKind = FailureKind.NONE
        self.failure_detail: str = ""

    def _remaining(self) -> float:
        return self._deadline - time.monotonic()

    def connect(self) -> None:
        raw_conn = _DeadlineHTTPConnection(
            self.host,
            port=self.port,
            connect_timeout=self._connect_timeout,
            read_timeout=self._read_timeout,
            deadline_mono=self._deadline,
            check_dns_sinkhole=self._check_dns_sinkhole,
            tunneled=self._tunneled,
        )
        try:
            raw_conn.connect()
        except BaseException:
            self.failure_kind = raw_conn.failure_kind
            self.failure_detail = raw_conn.failure_detail
            raise

        self.sock = raw_conn.sock
        if self._tunnel_host:
            rem = self._remaining()
            if rem <= 0.01:
                self.failure_kind = FailureKind.CONNECT_TIMEOUT
                raise TimeoutError("Deadline exceeded before proxy tunnel")
            if self.sock is not None:
                self.sock.settimeout(min(self._connect_timeout, rem))
            self._tunnel()

        rem = self._remaining()
        if rem <= 0.01:
            self.failure_kind = FailureKind.CONNECT_TIMEOUT
            raise TimeoutError("Deadline exceeded before TLS handshake")
        if self.sock is not None:
            self.sock.settimeout(min(self._connect_timeout, rem))

        server_hostname = self._tunnel_host or self.host
        self.sock = self._context.wrap_socket(self.sock, server_hostname=server_hostname)


class DeadlineHttpTransport:
    """Bounded zero-dependency HTTP/HTTPS client with failure taxonomy and redirect/DPI checks."""

    def __init__(
        self,
        *,
        connect_timeout_ms: int = 800,
        read_timeout_ms: int = 1200,
        attempt_deadline_ms: int = 1500,
        ca_bundle: str = "",
        proxy_url: str = "",
        tls_verify: bool = True,
        client_cert: str = "",
        client_key: str = "",
        env: Optional[Mapping[str, str]] = None,
    ):
        self.connect_timeout_ms = max(100, int(connect_timeout_ms))
        self.read_timeout_ms = max(100, int(read_timeout_ms))
        self.attempt_deadline_ms = max(200, int(attempt_deadline_ms))
        self.ca_bundle = str(ca_bundle or "").strip()
        self.proxy_url = str(proxy_url or "").strip()
        self.tls_verify = bool(tls_verify)
        self.client_cert = str(client_cert or "").strip()
        self.client_key = str(client_key or "").strip()
        self.env = env if env is not None else os.environ

    def _build_ssl_context(self) -> ssl.SSLContext:
        ca_file = (
            self.ca_bundle
            or str(self.env.get("NGPOWERS_CA_BUNDLE") or "").strip()
            or str(self.env.get("SSL_CERT_FILE") or "").strip()
            or str(self.env.get("REQUESTS_CA_BUNDLE") or "").strip()
        )
        if ca_file and os.path.isfile(ca_file):
            ctx = ssl.create_default_context(cafile=ca_file)
        else:
            ctx = ssl.create_default_context()
        if not self.tls_verify:
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        if self.client_cert and os.path.isfile(self.client_cert):
            ctx.load_cert_chain(certfile=self.client_cert, keyfile=self.client_key or None)
        return ctx

    def _resolve_proxy(self, parsed: urllib.parse.ParseResult) -> Optional[str]:
        host = parsed.hostname or ""
        if self.proxy_url:
            if urllib.request.proxy_bypass(host):
                return None
            return self.proxy_url
        proxies = urllib.request.getproxies()
        proxy = proxies.get(parsed.scheme.lower()) or proxies.get("all")
        if not proxy or urllib.request.proxy_bypass(host):
            return None
        return proxy

    def execute(
        self,
        url: str,
        *,
        method: str = "GET",
        headers: Optional[Mapping[str, str]] = None,
        body_bytes: Optional[bytes] = None,
        expect_json: bool = True,
        mirror_tag: str = "",
        check_dns_sinkhole: bool = False,
        timeout_ms: Optional[int] = None,
    ) -> HttpResponse:
        try:
            clean_url = validate_http_url(url)
        except ValueError as exc:
            return HttpResponse(ok=False, url=str(url), mirror=mirror_tag, failure_kind=FailureKind.INVALID_URL, error=str(exc))

        parsed = urllib.parse.urlparse(clean_url)
        deadline_ms = max(200, int(timeout_ms)) if timeout_ms is not None else self.attempt_deadline_ms
        connect_s = min(self.connect_timeout_ms, deadline_ms) / 1000.0
        read_s = min(self.read_timeout_ms, deadline_ms) / 1000.0
        start = time.monotonic()
        deadline_mono = start + (deadline_ms / 1000.0)

        proxy = self._resolve_proxy(parsed)
        req_headers = {"Accept": "application/json" if expect_json else "*/*", "User-Agent": "NGPowers-CLI/2.0"}
        if headers:
            req_headers.update({str(k): str(v) for k, v in headers.items()})
        if body_bytes is not None and "Content-Length" not in req_headers:
            req_headers["Content-Length"] = str(len(body_bytes))

        target_path = parsed.path or "/"
        if parsed.query:
            target_path = f"{target_path}?{parsed.query}"

        conn: Optional[http.client.HTTPConnection] = None
        try:
            scheme = parsed.scheme.lower()
            target_host = parsed.hostname or ""
            target_port = parsed.port or (443 if scheme == "https" else 80)

            if proxy:
                p_parsed = urllib.parse.urlparse(validate_http_url(proxy))
                p_host = p_parsed.hostname or ""
                p_port = p_parsed.port or (443 if p_parsed.scheme.lower() == "https" else 8080)
                if scheme == "https":
                    conn = _DeadlineHTTPSConnection(
                        p_host,
                        port=p_port,
                        context=self._build_ssl_context(),
                        connect_timeout=connect_s,
                        read_timeout=read_s,
                        deadline_mono=deadline_mono,
                        check_dns_sinkhole=False,
                        tunneled=True,
                    )
                    conn.set_tunnel(target_host, target_port)
                else:
                    conn = _DeadlineHTTPConnection(
                        p_host,
                        port=p_port,
                        connect_timeout=connect_s,
                        read_timeout=read_s,
                        deadline_mono=deadline_mono,
                        check_dns_sinkhole=False,
                        tunneled=True,
                    )
                    target_path = clean_url
            elif scheme == "https":
                conn = _DeadlineHTTPSConnection(
                    target_host,
                    port=target_port,
                    context=self._build_ssl_context(),
                    connect_timeout=connect_s,
                    read_timeout=read_s,
                    deadline_mono=deadline_mono,
                    check_dns_sinkhole=check_dns_sinkhole,
                )
            else:
                conn = _DeadlineHTTPConnection(
                    target_host,
                    port=target_port,
                    connect_timeout=connect_s,
                    read_timeout=read_s,
                    deadline_mono=deadline_mono,
                    check_dns_sinkhole=check_dns_sinkhole,
                )

            conn.request(method.upper(), target_path, body=body_bytes, headers=req_headers)
            if conn.sock is not None:
                rem = max(0.05, deadline_mono - time.monotonic())
                conn.sock.settimeout(min(read_s, rem))
            resp = conn.getresponse()
            if conn.sock is not None:
                rem = max(0.05, deadline_mono - time.monotonic())
                conn.sock.settimeout(min(read_s, rem))
            raw_bytes = resp.read()
            rtt_ms = round((time.monotonic() - start) * 1000)

            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            body_text = raw_bytes.decode("utf-8", errors="replace")
            content_type = resp_headers.get("content-type", "").lower()
            status = int(resp.status)

            # Classify HTTP-level blocks / DPI / upstream edge outages
            if status in (301, 302, 303, 307, 308):
                loc = resp_headers.get("location", "")
                loc_host = urllib.parse.urlparse(loc).hostname if loc else ""
                if loc_host and not _is_mirror_host(loc_host) and loc_host.lower() != target_host.lower():
                    return HttpResponse(
                        ok=False,
                        status_code=status,
                        headers=resp_headers,
                        body=body_text[:400],
                        url=clean_url,
                        mirror=mirror_tag,
                        rtt_ms=rtt_ms,
                        failure_kind=FailureKind.BLOCK_RESPONSE,
                        error=f"Unexpected cross-domain redirect ({status}) to {loc_host}",
                    )
                return HttpResponse(
                    ok=False,
                    status_code=status,
                    headers=resp_headers,
                    body=body_text[:400],
                    url=clean_url,
                    mirror=mirror_tag,
                    rtt_ms=rtt_ms,
                    failure_kind=FailureKind.BLOCK_RESPONSE if _is_mirror_host(target_host) else FailureKind.CLIENT_4XX,
                    error=f"HTTP {status} redirect to {loc or 'unknown'}",
                )

            if status == 451 or (500 <= status <= 599 and status != 501):
                fk = FailureKind.BLOCK_RESPONSE if status == 451 else FailureKind.UPSTREAM_5XX
                return HttpResponse(
                    ok=False,
                    status_code=status,
                    headers=resp_headers,
                    body=body_text[:400],
                    url=clean_url,
                    mirror=mirror_tag,
                    rtt_ms=rtt_ms,
                    failure_kind=fk,
                    error=f"HTTP {status}: {resp.reason}",
                )

            parsed_json: Any = None
            json_valid = False
            if expect_json and body_text.strip():
                try:
                    parsed_json = json.loads(body_text)
                    json_valid = True
                except json.JSONDecodeError:
                    json_valid = False

            # Detect ISP/DPI HTML block page returning 200/403 text/html on JSON endpoint
            if status == 403 and not json_valid:
                return HttpResponse(
                    ok=False,
                    status_code=status,
                    headers=resp_headers,
                    body=body_text[:400],
                    url=clean_url,
                    mirror=mirror_tag,
                    rtt_ms=rtt_ms,
                    failure_kind=FailureKind.BLOCK_RESPONSE,
                    error="HTTP 403 non-JSON response (possible block page)",
                )

            if expect_json and 200 <= status < 300 and "text/html" in content_type and not json_valid:
                return HttpResponse(
                    ok=False,
                    status_code=status,
                    headers=resp_headers,
                    body=body_text[:400],
                    url=clean_url,
                    mirror=mirror_tag,
                    rtt_ms=rtt_ms,
                    failure_kind=FailureKind.BLOCK_RESPONSE,
                    error="Unexpected text/html response on JSON endpoint",
                )

            if 200 <= status < 300:
                if expect_json and body_text.strip() and not json_valid:
                    return HttpResponse(
                        ok=False,
                        status_code=status,
                        headers=resp_headers,
                        body=body_text[:400],
                        url=clean_url,
                        mirror=mirror_tag,
                        rtt_ms=rtt_ms,
                        failure_kind=FailureKind.BLOCK_RESPONSE,
                        error="Invalid JSON payload in 2xx response",
                    )
                return HttpResponse(
                    ok=True,
                    status_code=status,
                    headers=resp_headers,
                    body=body_text,
                    json_data=parsed_json,
                    url=clean_url,
                    mirror=mirror_tag,
                    rtt_ms=rtt_ms,
                    failure_kind=FailureKind.NONE,
                )

            return HttpResponse(
                ok=False,
                status_code=status,
                headers=resp_headers,
                body=body_text[:400],
                json_data=parsed_json,
                url=clean_url,
                mirror=mirror_tag,
                rtt_ms=rtt_ms,
                failure_kind=FailureKind.CLIENT_4XX,
                error=f"HTTP {status}: {resp.reason}",
            )

        except ssl.SSLError as exc:
            return HttpResponse(
                ok=False,
                url=clean_url,
                mirror=mirror_tag,
                rtt_ms=round((time.monotonic() - start) * 1000),
                failure_kind=FailureKind.TLS_ERROR,
                error=f"TLS error: {exc}",
            )
        except (TimeoutError, socket.timeout) as exc:
            fk = getattr(conn, "failure_kind", FailureKind.NONE)
            if fk == FailureKind.NONE:
                fk = FailureKind.READ_TIMEOUT if (conn and conn.sock is not None) else FailureKind.CONNECT_TIMEOUT
            return HttpResponse(
                ok=False,
                url=clean_url,
                mirror=mirror_tag,
                rtt_ms=round((time.monotonic() - start) * 1000),
                failure_kind=fk,
                error=f"Timeout: {exc}",
            )
        except (ConnectionResetError, BrokenPipeError, http.client.RemoteDisconnected) as exc:
            return HttpResponse(
                ok=False,
                url=clean_url,
                mirror=mirror_tag,
                rtt_ms=round((time.monotonic() - start) * 1000),
                failure_kind=FailureKind.TLS_ERROR,
                error=f"Connection reset: {exc}",
            )
        except (OSError, http.client.HTTPException) as exc:
            fk = getattr(conn, "failure_kind", FailureKind.NONE)
            if fk == FailureKind.NONE:
                fk = FailureKind.TCP_UNREACHABLE
            detail = getattr(conn, "failure_detail", "") or str(exc)
            return HttpResponse(
                ok=False,
                url=clean_url,
                mirror=mirror_tag,
                rtt_ms=round((time.monotonic() - start) * 1000),
                failure_kind=fk,
                error=detail,
            )
        finally:
            if conn is not None:
                try:
                    conn.close()
                except OSError:
                    pass


def http_request_json_direct(
    url: str,
    *,
    method: str = "GET",
    json_body: Optional[Any] = None,
    raw_body: Optional[bytes] = None,
    token_env: str = "",
    auth_scheme: str = "Bearer",
    headers: Optional[Mapping[str, str]] = None,
    timeout: int = 10,
    ca_bundle: str = "",
    proxy_url: str = "",
    tls_verify: bool = True,
    client_cert: str = "",
    client_key: str = "",
    expect_json: bool = True,
) -> Tuple[Optional[Any], Optional[str], Dict[str, Any]]:
    """Bounded direct HTTP GET/POST returning `(parsed_json, error_str, meta)` without mirror rewriting."""
    meta: Dict[str, Any] = {"status_code": 0, "failure_kind": FailureKind.NONE.value, "rtt_ms": 0, "raw_bytes": 0}
    try:
        clean_url = validate_http_url(url)
    except ValueError:
        meta["failure_kind"] = FailureKind.INVALID_URL.value
        return None, f"Invalid URL scheme or host: {url}", meta

    verb = str(method or "GET").strip().upper()
    if verb not in ("GET", "POST"):
        meta["failure_kind"] = FailureKind.INVALID_URL.value
        return None, f"Unsupported read-only HTTP method: {verb}", meta

    req_headers: Dict[str, str] = {"Accept": "application/json" if expect_json else "*/*", "User-Agent": "NGPowers-HTTP/2.0"}
    if headers:
        req_headers.update({str(k): str(v) for k, v in headers.items()})
    if token_env and "Authorization" not in req_headers:
        tok = os.environ.get(token_env, "").strip()
        if tok:
            req_headers["Authorization"] = f"{auth_scheme} {tok}" if auth_scheme else tok

    body_bytes: Optional[bytes] = raw_body
    if json_body is not None and body_bytes is None:
        body_bytes = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")

    eff_sec = max(1, int(timeout))
    transport = DeadlineHttpTransport(
        connect_timeout_ms=eff_sec * 1000,
        read_timeout_ms=eff_sec * 1000,
        attempt_deadline_ms=eff_sec * 1000,
        ca_bundle=ca_bundle,
        proxy_url=proxy_url,
        tls_verify=tls_verify,
        client_cert=client_cert,
        client_key=client_key,
    )
    resp = transport.execute(
        clean_url,
        method=verb,
        headers=req_headers,
        body_bytes=body_bytes,
        expect_json=expect_json,
        check_dns_sinkhole=False,
    )
    meta = {
        "status_code": resp.status_code,
        "failure_kind": resp.failure_kind.value,
        "rtt_ms": resp.rtt_ms,
        "raw_bytes": len((resp.body or "").encode("utf-8", errors="ignore")),
    }
    if resp.ok:
        if resp.json_data is None and resp.body.strip():
            if not expect_json:
                return resp.body, None, meta
            try:
                return json.loads(resp.body), None, meta
            except json.JSONDecodeError as exc:
                return None, f"Request failed: {exc}", meta
        return resp.json_data, None, meta
    if resp.status_code > 0:
        return None, resp.error or f"HTTP {resp.status_code}", meta
    if resp.failure_kind in (FailureKind.DNS_ERROR, FailureKind.TCP_UNREACHABLE, FailureKind.TLS_ERROR):
        return None, f"URL error: {resp.error}", meta
    return None, f"Request failed: {resp.error}", meta


def _is_loopback_or_linklocal_host(hostname: str) -> bool:
    host = (hostname or "").strip().lower().strip("[]")
    if host in ("localhost", "127.0.0.1", "::1"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_loopback or ip.is_link_local or ip.is_unspecified
    except ValueError:
        return False


def _origin_tuple(url: str) -> Tuple[str, str, int]:
    parsed = urllib.parse.urlparse(url)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    port = parsed.port or (443 if scheme == "https" else 80)
    return (scheme, host, port)


_SENSITIVE_REDIRECT_HEADERS = frozenset({
    "authorization",
    "private-token",
    "cookie",
    "proxy-authorization",
})


def http_request_direct(
    url: str,
    *,
    method: str = "GET",
    json_body: Optional[Any] = None,
    raw_body: Optional[bytes] = None,
    token_env: str = "",
    auth_scheme: str = "Bearer",
    basic_user_env: str = "",
    headers: Optional[Mapping[str, str]] = None,
    timeout: int = 15,
    ca_bundle: str = "",
    proxy_url: str = "",
    tls_verify: bool = True,
    client_cert: str = "",
    client_key: str = "",
    expect_json: bool = True,
    return_bytes: bool = False,
    follow_redirects: bool = False,
    max_redirects: int = 3,
    max_response_bytes: int = 4 * 1024 * 1024,
) -> Tuple[Optional[Any], Optional[str], Dict[str, Any]]:
    """
    Bounded direct HTTP GET/POST/PUT/HEAD returning `(payload, error_str, meta)` without mirror rewriting.
    When `follow_redirects=True`, strips Authorization/PRIVATE-TOKEN/Cookie/Proxy-Authorization on
    cross-origin redirects and blocks redirects to loopback/link-local hosts unless the initial URL
    already targeted loopback.
    """
    import base64

    meta: Dict[str, Any] = {
        "status_code": 0,
        "failure_kind": FailureKind.NONE.value,
        "rtt_ms": 0,
        "raw_bytes": 0,
        "headers": {},
        "final_url": "",
    }
    try:
        current_url = validate_http_url(url)
    except ValueError:
        meta["failure_kind"] = FailureKind.INVALID_URL.value
        return None, f"Invalid URL scheme or host: {url}", meta

    verb = str(method or "GET").strip().upper()
    if verb not in ("GET", "POST", "PUT", "HEAD"):
        meta["failure_kind"] = FailureKind.INVALID_URL.value
        return None, f"Unsupported HTTP method: {verb}", meta

    initial_origin = _origin_tuple(current_url)
    initial_is_loopback = _is_loopback_or_linklocal_host(initial_origin[1])

    req_headers: Dict[str, str] = {
        "Accept": "application/json" if expect_json else "*/*",
        "User-Agent": "NGPowers-HTTP/2.0",
    }
    if headers:
        req_headers.update({str(k): str(v) for k, v in headers.items()})

    has_auth = any(k.lower() in ("authorization", "private-token") for k in req_headers)
    if not has_auth and token_env:
        tok = os.environ.get(token_env, "").strip()
        if tok:
            if basic_user_env:
                usr = os.environ.get(basic_user_env, "").strip()
                raw_cred = f"{usr}:{tok}".encode("utf-8")
                req_headers["Authorization"] = "Basic " + base64.b64encode(raw_cred).decode("ascii")
            elif auth_scheme.lower() == "private-token":
                req_headers["PRIVATE-TOKEN"] = tok
            else:
                req_headers["Authorization"] = f"{auth_scheme} {tok}" if auth_scheme else tok

    body_bytes: Optional[bytes] = raw_body
    if json_body is not None and body_bytes is None:
        body_bytes = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")

    eff_sec = max(1, int(timeout))
    deadline_mono = time.monotonic() + eff_sec
    transport = DeadlineHttpTransport(
        connect_timeout_ms=eff_sec * 1000,
        read_timeout_ms=eff_sec * 1000,
        attempt_deadline_ms=eff_sec * 1000,
        ca_bundle=ca_bundle,
        proxy_url=proxy_url,
        tls_verify=tls_verify,
        client_cert=client_cert,
        client_key=client_key,
    )

    total_rtt = 0
    hops = 0
    cur_verb = verb
    cur_body = body_bytes
    cur_headers = dict(req_headers)

    while True:
        rem_ms = max(250, int((deadline_mono - time.monotonic()) * 1000))
        transport.attempt_deadline_ms = rem_ms
        parsed = urllib.parse.urlparse(current_url)
        scheme = parsed.scheme.lower()
        target_host = parsed.hostname or ""
        target_port = parsed.port or (443 if scheme == "https" else 80)
        target_path = parsed.path or "/"
        if parsed.query:
            target_path = f"{target_path}?{parsed.query}"

        start = time.monotonic()
        conn = None
        try:
            connect_s = max(0.1, min(eff_sec, rem_ms / 1000.0))
            read_s = max(0.1, min(eff_sec, rem_ms / 1000.0))
            proxy = transport._resolve_proxy(parsed)
            if proxy:
                p_parsed = urllib.parse.urlparse(validate_http_url(proxy))
                p_host = p_parsed.hostname or ""
                p_port = p_parsed.port or (443 if p_parsed.scheme.lower() == "https" else 8080)
                if scheme == "https":
                    conn = _DeadlineHTTPSConnection(
                        p_host,
                        port=p_port,
                        context=transport._build_ssl_context(),
                        connect_timeout=connect_s,
                        read_timeout=read_s,
                        deadline_mono=deadline_mono,
                        check_dns_sinkhole=False,
                        tunneled=True,
                    )
                    conn.set_tunnel(target_host, target_port)
                else:
                    conn = _DeadlineHTTPConnection(
                        p_host,
                        port=p_port,
                        connect_timeout=connect_s,
                        read_timeout=read_s,
                        deadline_mono=deadline_mono,
                        check_dns_sinkhole=False,
                        tunneled=True,
                    )
                    target_path = current_url
            elif scheme == "https":
                conn = _DeadlineHTTPSConnection(
                    target_host,
                    port=target_port,
                    connect_timeout=connect_s,
                    read_timeout=read_s,
                    deadline_mono=deadline_mono,
                    context=transport._build_ssl_context(),
                    check_dns_sinkhole=False,
                )
            else:
                conn = _DeadlineHTTPConnection(
                    target_host,
                    port=target_port,
                    connect_timeout=connect_s,
                    read_timeout=read_s,
                    deadline_mono=deadline_mono,
                    check_dns_sinkhole=False,
                )

            conn.request(cur_verb, target_path, body=cur_body, headers=cur_headers)
            if conn.sock is not None:
                conn.sock.settimeout(max(0.05, min(read_s, deadline_mono - time.monotonic())))
            resp = conn.getresponse()
            if conn.sock is not None:
                conn.sock.settimeout(max(0.05, min(read_s, deadline_mono - time.monotonic())))

            raw_resp = b"" if cur_verb == "HEAD" else resp.read(max_response_bytes + 1)
            total_rtt += round((time.monotonic() - start) * 1000)
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            status = int(resp.status)
            meta = {
                "status_code": status,
                "failure_kind": FailureKind.NONE.value,
                "rtt_ms": total_rtt,
                "raw_bytes": len(raw_resp),
                "headers": resp_headers,
                "final_url": current_url,
            }

            if status in (301, 302, 303, 307, 308) and follow_redirects:
                loc = resp_headers.get("location", "").strip()
                if not loc:
                    meta["failure_kind"] = FailureKind.CLIENT_4XX.value
                    return None, f"HTTP {status} redirect missing Location header", meta
                if hops >= max_redirects:
                    meta["failure_kind"] = FailureKind.CLIENT_4XX.value
                    return None, f"Too many redirects (>{max_redirects})", meta
                next_url = urllib.parse.urljoin(current_url, loc)
                try:
                    next_url = validate_http_url(next_url)
                except ValueError:
                    meta["failure_kind"] = FailureKind.INVALID_URL.value
                    return None, f"Blocked redirect to invalid URL scheme: {loc}", meta
                next_origin = _origin_tuple(next_url)
                if not initial_is_loopback and _is_loopback_or_linklocal_host(next_origin[1]):
                    meta["failure_kind"] = FailureKind.BLOCK_RESPONSE.value
                    return None, f"Blocked redirect to loopback/link-local host: {next_origin[1]}", meta
                # CRITICAL CISO CONTROL: strip sensitive auth headers on cross-origin redirect
                if next_origin != _origin_tuple(current_url):
                    cur_headers = {
                        k: v for k, v in cur_headers.items() if k.lower() not in _SENSITIVE_REDIRECT_HEADERS
                    }
                if status in (301, 302, 303) and cur_verb not in ("GET", "HEAD"):
                    cur_verb = "GET"
                    cur_body = None
                    cur_headers.pop("Content-Type", None)
                    cur_headers.pop("content-type", None)
                current_url = next_url
                hops += 1
                continue

            if len(raw_resp) > max_response_bytes:
                raw_resp = raw_resp[:max_response_bytes]
                meta["truncated"] = True

            if 200 <= status < 300:
                if return_bytes:
                    return raw_resp, None, meta
                body_text = raw_resp.decode("utf-8", errors="replace")
                if not expect_json:
                    return body_text, None, meta
                if not body_text.strip():
                    return None, None, meta
                try:
                    return json.loads(body_text), None, meta
                except json.JSONDecodeError as exc:
                    meta["failure_kind"] = FailureKind.BLOCK_RESPONSE.value
                    return None, f"Invalid JSON payload: {exc}", meta

            meta["failure_kind"] = (
                FailureKind.UPSTREAM_5XX.value if 500 <= status <= 599 else FailureKind.CLIENT_4XX.value
            )
            return None, f"HTTP {status}: {resp.reason}", meta

        except ssl.SSLError as exc:
            meta["failure_kind"] = FailureKind.TLS_ERROR.value
            return None, f"URL error: TLS error: {exc}", meta
        except (TimeoutError, socket.timeout) as exc:
            meta["failure_kind"] = FailureKind.READ_TIMEOUT.value
            return None, f"Request failed: Timeout: {exc}", meta
        except (OSError, http.client.HTTPException) as exc:
            meta["failure_kind"] = FailureKind.TCP_UNREACHABLE.value
            return None, f"URL error: {exc}", meta
        finally:
            if conn is not None:
                try:
                    conn.close()
                except OSError:
                    pass


def http_get_json_direct(
    url: str,
    *,
    token_env: str = "",
    auth_scheme: str = "Bearer",
    headers: Optional[Mapping[str, str]] = None,
    timeout: int = 10,
    ca_bundle: str = "",
    proxy_url: str = "",
) -> Tuple[Optional[Any], Optional[str]]:
    """Bounded direct HTTP GET returning `(parsed_json, error_str)` without mirror rewriting."""
    data, err, _meta = http_request_json_direct(
        url,
        method="GET",
        token_env=token_env,
        auth_scheme=auth_scheme,
        headers=headers,
        timeout=timeout,
        ca_bundle=ca_bundle,
        proxy_url=proxy_url,
        expect_json=True,
    )
    return data, err


def spawn_detached_worker(
    module_name: str,
    extra_args: Sequence[str],
    *,
    lock_name: str = "",
    cooldown_sec: int = 60,
    cache_dir: Optional[str] = None,
    env_extra: Optional[Mapping[str, str]] = None,
) -> bool:
    """Spawn a detached non-blocking background worker with stdio redirected to DEVNULL."""
    eff_cache = os.path.abspath(cache_dir or get_user_config_dir())
    if lock_name and cooldown_sec > 0 and is_cooldown_active(lock_name, cooldown_sec, cache_dir=eff_cache):
        return False

    env = os.environ.copy()
    env["NGPOWERS_CACHE_DIR"] = eff_cache
    if env_extra:
        env.update({str(k): str(v) for k, v in env_extra.items()})

    cmd = [sys.executable, "-m", module_name, *[str(a) for a in extra_args]]
    popen_kwargs: Dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
        "env": env,
    }
    if os.name == "nt":
        detached = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
        no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        popen_kwargs["creationflags"] = detached | no_win
    else:
        popen_kwargs["start_new_session"] = True

    try:
        subprocess.Popen(cmd, **popen_kwargs)
        if lock_name and cooldown_sec > 0:
            touch_cooldown(lock_name, cache_dir=eff_cache)
        return True
    except OSError:
        return False


class MirrorHttpClient:
    """High-level HTTP client combining EndpointResolver, DeadlineHttpTransport, and sticky failover."""

    def __init__(
        self,
        *,
        resolver: Optional[EndpointResolver] = None,
        transport: Optional[DeadlineHttpTransport] = None,
        project_root: Optional[str] = None,
        cache_dir: Optional[str] = None,
        env: Optional[Mapping[str, str]] = None,
        mirror_bases: Optional[Mapping[str, Mapping[str, str]]] = None,
    ):
        self.env = env if env is not None else os.environ
        self.resolver = resolver or EndpointResolver(
            project_root=project_root,
            cache_dir=cache_dir,
            env=self.env,
            mirror_bases=mirror_bases,
        )
        self.state_store = self.resolver.state_store
        net_cfg = self.resolver.network_config
        self.transport = transport or DeadlineHttpTransport(
            connect_timeout_ms=int(net_cfg.get("connect_timeout_ms") or 800),
            read_timeout_ms=int(net_cfg.get("read_timeout_ms") or 1200),
            attempt_deadline_ms=int(net_cfg.get("attempt_deadline_ms") or 1500),
            ca_bundle=str(net_cfg.get("ca_bundle") or ""),
            proxy_url=str(net_cfg.get("proxy_url") or ""),
            env=self.env,
        )

    def _should_check_sinkhole(self, url: str) -> bool:
        parsed = urllib.parse.urlparse(url)
        return _is_mirror_host(parsed.hostname)

    def request(
        self,
        service: str,
        *,
        method: str = "GET",
        path: str = "",
        headers: Optional[Mapping[str, str]] = None,
        json_body: Any = None,
        expect_json: bool = True,
        mirror_override: Optional[str] = None,
        endpoint_override: Optional[str] = None,
        allow_offline_cooldown_bypass: bool = False,
        spawn_probe_on_sticky: bool = True,
        now: Optional[float] = None,
    ) -> HttpResponse:
        """Execute a bounded request with automatic `.dev -> .ru` failover and sticky caching."""
        try:
            target = self.resolver.resolve(
                service,
                path=path,
                mirror_override=mirror_override,
                endpoint_override=endpoint_override,
                now=now,
            )
        except ValueError as exc:
            return HttpResponse(ok=False, failure_kind=FailureKind.INVALID_URL, error=str(exc))

        if target.mode == "off" or not target.primary_url:
            return HttpResponse(
                ok=False,
                failure_kind=FailureKind.DISABLED,
                error=target.disabled_reason or "Network access disabled",
            )

        if (
            target.mode == "auto"
            and not target.is_explicit
            and not allow_offline_cooldown_bypass
            and self.state_store.is_offline_cooldown(now=now)
        ):
            return HttpResponse(
                ok=False,
                url=target.primary_url,
                mirror=target.primary_mirror or "",
                failure_kind=FailureKind.OFFLINE_COOLDOWN,
                error="Skipped during short offline cooldown",
            )

        req_headers = dict(headers or {})
        body_bytes: Optional[bytes] = None
        if json_body is not None:
            body_bytes = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json")

        net_cfg = self.resolver.network_config
        ttl_hours = int(net_cfg.get("sticky_ttl_hours") or 12)
        probe_min = int(net_cfg.get("probe_interval_minutes") or 60)
        offline_sec = int(net_cfg.get("offline_backoff_seconds") or 300)

        attempts: List[Dict[str, Any]] = []
        primary_mirror = target.primary_mirror or ""
        primary_resp = self.transport.execute(
            target.primary_url,
            method=method,
            headers=req_headers,
            body_bytes=body_bytes,
            expect_json=expect_json,
            mirror_tag=primary_mirror,
            check_dns_sinkhole=(not target.is_explicit and self._should_check_sinkhole(target.primary_url)),
        )
        attempts.append({
            "mirror": primary_mirror,
            "url": target.primary_url,
            "ok": primary_resp.ok,
            "status_code": primary_resp.status_code,
            "rtt_ms": primary_resp.rtt_ms,
            "failure_kind": primary_resp.failure_kind.value,
            "error": primary_resp.error,
        })

        if primary_resp.ok:
            if target.mode == "auto" and not target.is_explicit and primary_mirror in ("dev", "ru"):
                self.state_store.record_success(primary_mirror, primary_resp.rtt_ms, now=now)
                if primary_mirror == "ru" and target.should_probe_dev and spawn_probe_on_sticky:
                    spawn_detached_worker(
                        "ngpowers.core.network",
                        ["--probe-dev"],
                        lock_name="mirror_probe_spawn",
                        cooldown_sec=max(60, probe_min * 60),
                        cache_dir=self.resolver.cache_dir,
                    )
            primary_resp.attempts = attempts
            return primary_resp

        # Explicit overrides and non-failover HTTP 4xx never fail over
        if target.is_explicit or not target.fallback_url or primary_resp.failure_kind not in FAILOVER_ELIGIBLE_FAILURES:
            primary_resp.attempts = attempts
            return primary_resp

        fallback_mirror = target.fallback_mirror or ""
        fallback_resp = self.transport.execute(
            target.fallback_url,
            method=method,
            headers=req_headers,
            body_bytes=body_bytes,
            expect_json=expect_json,
            mirror_tag=fallback_mirror,
            check_dns_sinkhole=self._should_check_sinkhole(target.fallback_url),
        )
        attempts.append({
            "mirror": fallback_mirror,
            "url": target.fallback_url,
            "ok": fallback_resp.ok,
            "status_code": fallback_resp.status_code,
            "rtt_ms": fallback_resp.rtt_ms,
            "failure_kind": fallback_resp.failure_kind.value,
            "error": fallback_resp.error,
        })

        if fallback_resp.ok:
            if primary_mirror == "dev" and fallback_mirror == "ru":
                self.state_store.record_failover_to_ru(
                    service=service,
                    reason=primary_resp.failure_kind.value,
                    detail=primary_resp.error,
                    rtt_ms=fallback_resp.rtt_ms,
                    ttl_hours=ttl_hours,
                    probe_interval_min=probe_min,
                    now=now,
                )
            elif fallback_mirror == "dev":
                self.state_store.record_success("dev", fallback_resp.rtt_ms, now=now)
            fallback_resp.attempts = attempts
            return fallback_resp

        if target.mode == "auto":
            self.state_store.record_offline(
                service=service,
                reason=fallback_resp.failure_kind.value,
                detail=f"{primary_mirror}: {primary_resp.error}; {fallback_mirror}: {fallback_resp.error}",
                backoff_sec=offline_sec,
                now=now,
            )
        fallback_resp.attempts = attempts
        return fallback_resp

    def probe_dev(self, timeout_ms: int = 1000, now: Optional[float] = None) -> HttpResponse:
        """Probe primary `.dev` health endpoint and restore `dev` if healthy."""
        net_cfg = self.resolver.network_config
        ttl_hours = int(net_cfg.get("sticky_ttl_hours") or 12)
        probe_min = int(net_cfg.get("probe_interval_minutes") or 60)
        dev_url = _build_service_url("updates", "dev", mirror_bases=self.resolver.mirror_bases)
        resp = self.transport.execute(
            dev_url,
            method="GET",
            expect_json=True,
            mirror_tag="dev",
            check_dns_sinkhole=self._should_check_sinkhole(dev_url),
            timeout_ms=timeout_ms,
        )
        if resp.ok:
            self.state_store.record_success("dev", resp.rtt_ms, now=now)
        elif resp.failure_kind in FAILOVER_ELIGIBLE_FAILURES:
            self.state_store.record_dev_probe_failure(
                reason=resp.failure_kind.value,
                detail=resp.error,
                probe_interval_min=probe_min,
                ttl_hours=ttl_hours,
                now=now,
            )
        return resp


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers internal network worker")
    parser.add_argument("--probe-dev", action="store_true", help="Probe primary .dev mirror and update sticky cache")
    args = parser.parse_args()
    if args.probe_dev:
        with acquire_worker_lock("mirror_probe", ttl_sec=60) as lock:
            if lock is not None:
                MirrorHttpClient().probe_dev()


if __name__ == "__main__":
    main()

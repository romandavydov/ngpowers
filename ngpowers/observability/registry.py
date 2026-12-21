#!/usr/bin/env python3
"""Central registry of observability connectors and zero-touch hint auto-detection."""

from __future__ import annotations

import os
import re
from typing import Any, Callable, Dict, Mapping, Optional, Tuple

from ngpowers.core.config import get_observability_config, get_project_root
from ngpowers.observability.connectors_generic import (
    collect_internal_ngpowers_signals,
    collect_local_commands,
    collect_local_signal_files,
    query_custom_pipes,
    query_http_json,
)
from ngpowers.observability.connectors_logs import (
    query_clickhouse,
    query_loki,
    query_opensearch,
    query_traces,
)
from ngpowers.observability.connectors_metrics import (
    query_alertmanager,
    query_datadog,
    query_grafana,
    query_prometheus,
    query_zabbix,
)
from ngpowers.observability.connectors_product import (
    query_posthog,
    query_sentry,
    query_tracker,
)
from ngpowers.observability.models import ConnectorContext, ConnectorResult

ConnectorRunner = Callable[[Mapping[str, Any], ConnectorContext], ConnectorResult]

EXTERNAL_CONNECTORS: Dict[str, Tuple[str, ConnectorRunner, str]] = {
    "prometheus": ("prometheus", query_prometheus, "Prometheus / VictoriaMetrics PromQL metrics"),
    "grafana": ("grafana", query_grafana, "Grafana alerts & dashboard metadata"),
    "loki": ("loki", query_loki, "Grafana Loki LogQL log streams"),
    "opensearch": ("opensearch", query_opensearch, "OpenSearch / Elasticsearch / Kibana / PVS search & alerting"),
    "sentry": ("sentry", query_sentry, "Sentry (SaaS/self-hosted) & GlitchTip unresolved issues"),
    "clickhouse": ("clickhouse", query_clickhouse, "ClickHouse read-only HTTP analytics & logs"),
    "alertmanager": ("alertmanager", query_alertmanager, "Standalone Prometheus Alertmanager v2 active alerts"),
    "datadog": ("datadog", query_datadog, "Datadog triggered monitors & metric queries"),
    "posthog": ("posthog", query_posthog, "PostHog HogQL product analytics & insights"),
    "zabbix": ("zabbix", query_zabbix, "Zabbix JSON-RPC read-only active problems"),
    "traces": ("traces", query_traces, "Tempo / Jaeger slow & error distributed traces"),
    "tracker": ("tracker", query_tracker, "GitHub / GitLab / Jira / YouTrack issue signals"),
    "http_json": ("http_json", query_http_json, "Declarative read-only REST JSON endpoints"),
    "custom_pipe": ("custom_pipes", query_custom_pipes, "Shell-free custom NDJSON scripts/CLIs"),
}

LOCAL_CONNECTORS: Tuple[str, ...] = ("files", "commands", "internal")
EXTERNAL_SOURCE_NAMES: Tuple[str, ...] = tuple(EXTERNAL_CONNECTORS.keys())
ALL_SOURCE_NAMES: Tuple[str, ...] = EXTERNAL_SOURCE_NAMES + LOCAL_CONNECTORS

RELIABILITY_CONNECTORS = frozenset(
    {"prometheus", "grafana", "loki", "opensearch", "sentry", "alertmanager", "datadog", "zabbix", "traces"}
)
PRODUCT_ANALYTICS_CONNECTORS = frozenset({"clickhouse", "posthog", "tracker"})


def run_local_connector(name: str, ctx: ConnectorContext) -> ConnectorResult:
    if name == "files":
        return collect_local_signal_files(ctx)
    if name == "commands":
        return collect_local_commands(ctx)
    if name == "internal":
        return collect_internal_ngpowers_signals(ctx)
    raise ValueError(f"Unknown local connector: {name}")


def describe_connectors() -> Dict[str, Any]:
    return {
        "external": [
            {
                "name": name,
                "config_key": cfg_key,
                "description": desc,
                "category": "product" if name in PRODUCT_ANALYTICS_CONNECTORS else (
                    "universal" if name in ("http_json", "custom_pipe") else "reliability"
                ),
            }
            for name, (cfg_key, _fn, desc) in EXTERNAL_CONNECTORS.items()
        ],
        "local": list(LOCAL_CONNECTORS),
    }


def detect_observability_hints(project_root: Optional[str] = None) -> Dict[str, Any]:
    """Zero-touch scan detecting compose/env/config hints for all popular observability stacks."""
    root = os.path.abspath(project_root or get_project_root())
    obs_cfg = get_observability_config(root) or {}

    hint_keys = (
        "prometheus",
        "grafana",
        "loki",
        "opensearch",
        "kibana",
        "sentry",
        "clickhouse",
        "alertmanager",
        "datadog",
        "posthog",
        "zabbix",
        "traces",
    )
    hints: Dict[str, Any] = {k: {"detected": False, "url_hint": ""} for k in hint_keys}
    hints["signals_dir_exists"] = os.path.isdir(
        os.path.join(root, str(obs_cfg.get("signals_dir") or "docs/signals"))
    )
    hints["evidence_files"] = []

    skip_dirs = {".git", "node_modules", "vendor", "target", "dist", "build", ".venv", "__pycache__", ".ngpowers"}
    url_patterns = {
        "prometheus": (
            re.compile(r"prometheus|victoriametrics", re.IGNORECASE),
            re.compile(r"https?://[^\s'\"`]+(?:9090|8428|prometheus)[^\s'\"`]*", re.IGNORECASE),
            "http://localhost:9090",
        ),
        "grafana": (
            re.compile(r"\bgrafana\b", re.IGNORECASE),
            re.compile(r"https?://[^\s'\"`]+(?:3000|grafana)[^\s'\"`]*", re.IGNORECASE),
            "http://localhost:3000",
        ),
        "loki": (
            re.compile(r"\bloki\b", re.IGNORECASE),
            re.compile(r"https?://[^\s'\"`]+(?:3100|loki)[^\s'\"`]*", re.IGNORECASE),
            "http://localhost:3100",
        ),
        "opensearch": (
            re.compile(r"\b(opensearch|elasticsearch|elastic|pvs)\b", re.IGNORECASE),
            re.compile(r"https?://[^\s'\"`]+(?:9200|opensearch|elastic)[^\s'\"`]*", re.IGNORECASE),
            "http://localhost:9200",
        ),
        "kibana": (
            re.compile(r"\b(kibana|opensearch-dashboards|osd_proxy)\b", re.IGNORECASE),
            re.compile(r"https?://[^\s'\"`]+(?:5601|kibana)[^\s'\"`]*", re.IGNORECASE),
            "http://localhost:5601",
        ),
        "sentry": (
            re.compile(r"\b(sentry|glitchtip|SENTRY_DSN)\b", re.IGNORECASE),
            re.compile(r"https?://[^\s'\"`]+(?:sentry|glitchtip)[^\s'\"`]*", re.IGNORECASE),
            "https://sentry.io",
        ),
        "clickhouse": (
            re.compile(r"\bclickhouse\b", re.IGNORECASE),
            re.compile(r"https?://[^\s'\"`]+(?:8123|clickhouse)[^\s'\"`]*", re.IGNORECASE),
            "http://localhost:8123",
        ),
        "alertmanager": (
            re.compile(r"\balertmanager\b", re.IGNORECASE),
            re.compile(r"https?://[^\s'\"`]+(?:9093|alertmanager)[^\s'\"`]*", re.IGNORECASE),
            "http://localhost:9093",
        ),
        "datadog": (
            re.compile(r"\b(datadog|DD_API_KEY)\b", re.IGNORECASE),
            re.compile(r"https?://[^\s'\"`]*datadoghq[^\s'\"`]*", re.IGNORECASE),
            "https://api.datadoghq.com",
        ),
        "posthog": (
            re.compile(r"\b(posthog|POSTHOG_API_KEY)\b", re.IGNORECASE),
            re.compile(r"https?://[^\s'\"`]+posthog[^\s'\"`]*", re.IGNORECASE),
            "https://app.posthog.com",
        ),
        "zabbix": (
            re.compile(r"\bzabbix\b", re.IGNORECASE),
            re.compile(r"https?://[^\s'\"`]+zabbix[^\s'\"`]*", re.IGNORECASE),
            "http://localhost:8080/api_jsonrpc.php",
        ),
        "traces": (
            re.compile(r"\b(jaeger|tempo)\b", re.IGNORECASE),
            re.compile(r"https?://[^\s'\"`]+(?:16686|3200|jaeger|tempo)[^\s'\"`]*", re.IGNORECASE),
            "http://localhost:3200",
        ),
    }

    scan_prefixes = (
        "docker-compose",
        "compose.",
        "prometheus",
        "grafana",
        "loki",
        "opensearch",
        "elastic",
        "kibana",
        "sentry",
        "clickhouse",
        "alertmanager",
        "zabbix",
        "tempo",
        "jaeger",
        ".env",
    )

    for dirpath, dirnames, filenames in os.walk(root):
        rel = os.path.relpath(dirpath, root).replace("\\", "/") if dirpath != root else "."
        depth = 0 if rel == "." else rel.count("/") + 1
        dirnames[:] = [d for d in dirnames if d not in skip_dirs and not d.startswith(".")]
        if depth > 3:
            dirnames[:] = []
            continue
        for fn in sorted(filenames):
            low = fn.lower()
            if not (low.startswith(scan_prefixes) or low.endswith((".yml", ".yaml", ".env.example"))):
                continue
            fp = os.path.join(dirpath, fn)
            rel_fp = os.path.relpath(fp, root).replace("\\", "/")
            try:
                if os.path.getsize(fp) > 256_000:
                    continue
                with open(fp, "r", encoding="utf-8", errors="ignore") as f:
                    txt = f.read()
            except OSError:
                continue
            for key, (name_re, url_re, default_url) in url_patterns.items():
                if name_re.search(low) or name_re.search(txt):
                    hints[key]["detected"] = True
                    m = url_re.search(txt)
                    if m and not hints[key]["url_hint"]:
                        hints[key]["url_hint"] = m.group(0).rstrip(",;")
                    elif not hints[key]["url_hint"]:
                        hints[key]["url_hint"] = default_url
                    if rel_fp not in hints["evidence_files"]:
                        hints["evidence_files"].append(rel_fp)

    return hints

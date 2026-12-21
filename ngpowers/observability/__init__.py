#!/usr/bin/env python3
"""Shared modular observability package used by `observe`, `ops-triage`, `backlog`, and `events`."""

from __future__ import annotations

from ngpowers.observability.models import (
    AuthConfig,
    ConnectorContext,
    ConnectorResult,
    QuerySpec,
    ThresholdRule,
    VALID_CATEGORIES,
    VALID_SEVERITIES,
    compute_signal_hash,
    evaluate_threshold,
    extract_dot_path,
    infer_category_from_name,
    make_signal,
    normalize_log_line,
    parse_query_entry,
    parse_since_window,
)
from ngpowers.observability.registry import (
    ALL_SOURCE_NAMES,
    EXTERNAL_CONNECTORS,
    EXTERNAL_SOURCE_NAMES,
    LOCAL_CONNECTORS,
    PRODUCT_ANALYTICS_CONNECTORS,
    RELIABILITY_CONNECTORS,
    describe_connectors,
    detect_observability_hints,
    run_local_connector,
)
from ngpowers.observability.transport import (
    build_auth_headers,
    classify_transport_error,
    request_json,
    resolve_tls_and_proxy,
)

__all__ = [
    "ALL_SOURCE_NAMES",
    "AuthConfig",
    "ConnectorContext",
    "ConnectorResult",
    "EXTERNAL_CONNECTORS",
    "EXTERNAL_SOURCE_NAMES",
    "LOCAL_CONNECTORS",
    "PRODUCT_ANALYTICS_CONNECTORS",
    "QuerySpec",
    "RELIABILITY_CONNECTORS",
    "ThresholdRule",
    "VALID_CATEGORIES",
    "VALID_SEVERITIES",
    "build_auth_headers",
    "classify_transport_error",
    "compute_signal_hash",
    "describe_connectors",
    "detect_observability_hints",
    "evaluate_threshold",
    "extract_dot_path",
    "infer_category_from_name",
    "make_signal",
    "normalize_log_line",
    "parse_query_entry",
    "parse_since_window",
    "request_json",
    "resolve_tls_and_proxy",
    "run_local_connector",
]

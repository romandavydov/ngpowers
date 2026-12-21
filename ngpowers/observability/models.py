#!/usr/bin/env python3
"""Shared domain models, threshold rules, hashing, and parsing helpers for observability connectors."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Dict, List, Mapping, Optional, Tuple

from ngpowers.core.execution_backend import GuardrailsMiddleware

VALID_CATEGORIES = frozenset({"value", "engagement", "quality", "reliability", "ux_friction", "tech_debt"})
VALID_SEVERITIES = frozenset({"critical", "high", "medium", "low", "info"})

RE_TS = re.compile(r"\b\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?\b")
RE_HEX_OR_NUM = re.compile(r"\b(?:0x[0-9a-fA-F]+|[0-9a-fA-F]{8}-[0-9a-fA-F-]{27}|\d{4,})\b")
RE_ERROR_LINE = re.compile(r"\b(ERROR|FATAL|PANIC|CRITICAL|Exception|OOMKilled|CrashLoopBackOff|50\d|429)\b", re.IGNORECASE)
RE_WINDOW = re.compile(r"^\s*(\d+)\s*([smhdw])\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class AuthConfig:
    """Normalized credential-free auth descriptor referencing ENV variables only."""

    auth_type: str = "none"  # none | bearer | basic | api_key | header
    token_env: str = ""
    user_env: str = ""
    password_env: str = ""
    header_name: str = ""
    header_prefix: str = ""
    extra_headers_env: Dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ThresholdRule:
    """Optional numeric severity thresholds for metric and aggregation signals."""

    warn_above: Optional[float] = None
    crit_above: Optional[float] = None
    warn_below: Optional[float] = None
    crit_below: Optional[float] = None

    @property
    def is_empty(self) -> bool:
        return (
            self.warn_above is None
            and self.crit_above is None
            and self.warn_below is None
            and self.crit_below is None
        )


@dataclass(frozen=True)
class QuerySpec:
    """Normalized query configuration parsed from either a raw string or a structured dict."""

    name: str
    query: str
    category: str = ""
    severity: str = ""
    index: str = ""
    dsl: Optional[Dict[str, Any]] = None
    aggs: Optional[Dict[str, Any]] = None
    threshold: Optional[ThresholdRule] = None


@dataclass
class ConnectorContext:
    """Runtime execution context shared across all observability connectors."""

    project_root: str
    db_path: Optional[str]
    service_id: str
    since_delta: timedelta
    since_str: str
    timeout: int
    guard: GuardrailsMiddleware
    obs_cfg: Dict[str, Any] = field(default_factory=dict)
    pslc_cfg: Dict[str, Any] = field(default_factory=dict)
    net_cfg: Dict[str, Any] = field(default_factory=dict)
    log_file: str = ""
    connector_name: str = ""

    @property
    def since_hours(self) -> int:
        return max(1, int(round(self.since_delta.total_seconds() / 3600.0)))

    @property
    def since_minutes(self) -> int:
        return max(1, int(round(self.since_delta.total_seconds() / 60.0)))


@dataclass
class ConnectorResult:
    """Normalized result emitted by a single connector adapter."""

    signals: List[Dict[str, Any]] = field(default_factory=list)
    status: Dict[str, Any] = field(default_factory=dict)
    raw_bytes: int = 0
    inventory: Optional[Dict[str, Any]] = None


def parse_since_window(since: str) -> timedelta:
    """Parse human window strings (`15m`, `2h`, `24h`, `7d`, `30d`); defaults to 24h."""
    raw = str(since or "24h").strip()
    m = RE_WINDOW.match(raw)
    if not m:
        return timedelta(hours=24)
    amount = max(1, int(m.group(1)))
    unit = m.group(2).lower()
    if unit == "s":
        return timedelta(seconds=amount)
    if unit == "m":
        return timedelta(minutes=amount)
    if unit == "h":
        return timedelta(hours=amount)
    if unit == "d":
        return timedelta(days=amount)
    if unit == "w":
        return timedelta(weeks=amount)
    return timedelta(hours=24)


def _to_optional_float(value: Any) -> Optional[float]:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_threshold_rule(raw: Mapping[str, Any]) -> Optional[ThresholdRule]:
    """Extract a `ThresholdRule` from a mapping, returning None if no bounds are defined."""
    rule = ThresholdRule(
        warn_above=_to_optional_float(raw.get("warn_above")),
        crit_above=_to_optional_float(raw.get("crit_above")),
        warn_below=_to_optional_float(raw.get("warn_below")),
        crit_below=_to_optional_float(raw.get("crit_below")),
    )
    return None if rule.is_empty else rule


def parse_query_entry(name: str, raw_entry: Any) -> QuerySpec:
    """Parse a configured query entry from either a string expression or a structured dict."""
    if isinstance(raw_entry, Mapping):
        dsl_val = raw_entry.get("dsl")
        aggs_val = raw_entry.get("aggs")
        return QuerySpec(
            name=str(name),
            query=str(raw_entry.get("query") or raw_entry.get("expr") or raw_entry.get("sql") or ""),
            category=str(raw_entry.get("category") or "").strip().lower(),
            severity=str(raw_entry.get("severity") or "").strip().lower(),
            index=str(raw_entry.get("index") or "").strip(),
            dsl=dict(dsl_val) if isinstance(dsl_val, Mapping) else None,
            aggs=dict(aggs_val) if isinstance(aggs_val, Mapping) else None,
            threshold=parse_threshold_rule(raw_entry),
        )
    return QuerySpec(name=str(name), query=str(raw_entry or ""))


def evaluate_threshold(
    value: Optional[float],
    rule: Optional[ThresholdRule],
    default: str = "medium",
) -> str:
    """Evaluate a numeric metric against optional warning/critical thresholds."""
    if value is None or rule is None or rule.is_empty:
        return default
    if rule.crit_above is not None and value >= rule.crit_above:
        return "critical"
    if rule.crit_below is not None and value <= rule.crit_below:
        return "critical"
    if rule.warn_above is not None and value >= rule.warn_above:
        return "high"
    if rule.warn_below is not None and value <= rule.warn_below:
        return "high"
    return "info"


def safe_float(value: Any) -> Optional[float]:
    """Best-effort float conversion returning None for non-numeric strings."""
    return _to_optional_float(value)


def normalize_log_line(line: str) -> str:
    """Strip timestamps, UUIDs, hex addresses, and long integers to group repeated log signatures."""
    norm = RE_TS.sub("<TS>", line.strip())
    norm = RE_HEX_OR_NUM.sub("<ID>", norm)
    return norm[:120]


def infer_category_from_name(name: str, default: str = "quality") -> str:
    """Infer PO/PSLC signal category from metric or alert name."""
    low = (name or "").lower()
    if any(k in low for k in ("retention", "dau", "wau", "mau", "engagement", "session", "active_user", "adoption")):
        return "engagement"
    if any(k in low for k in ("conversion", "revenue", "checkout", "activation", "funnel", "value", "orders")):
        return "value"
    if any(k in low for k in ("ux", "abandon", "bounce", "drop_off", "click", "friction", "4xx")):
        return "ux_friction"
    if any(k in low for k in ("slo", "error", "5xx", "latency", "p99", "timeout", "crash", "availability", "alert", "trace", "problem")):
        return "reliability"
    return default


def compute_signal_hash(
    source_type: str,
    service_id: str,
    metric_name: str,
    summary: str,
    evidence_ref: str,
) -> str:
    canonical = f"{source_type}|{service_id}|{metric_name}|{summary.strip().lower()[:180]}|{evidence_ref.strip().lower()}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


def make_signal(
    source_type: str,
    summary: str,
    service_id: str = "",
    category: str = "value",
    severity: str = "medium",
    metric_name: str = "",
    metric_value: str = "",
    evidence_ref: str = "",
    guard: Optional[GuardrailsMiddleware] = None,
) -> Dict[str, Any]:
    """Build a normalized, redacted, hash-deduplicated product/ops signal dict."""
    clean_summary = str(summary or "").strip()
    clean_ref = str(evidence_ref or "")
    clean_val = "" if metric_value is None else str(metric_value)
    if guard is not None:
        clean_summary = guard.redact_text(clean_summary)
        clean_ref = guard.redact_text(clean_ref)
        clean_val = guard.redact_text(clean_val)
    cat = category.strip().lower() if category and category.strip().lower() in VALID_CATEGORIES else "value"
    sev = severity.strip().lower() if severity and severity.strip().lower() in VALID_SEVERITIES else "medium"
    raw_hash = compute_signal_hash(source_type, service_id, metric_name, clean_summary, clean_ref)
    return {
        "signal_id": f"SIG-{raw_hash[:10].upper()}",
        "source_type": source_type,
        "service_id": service_id or "",
        "category": cat,
        "severity": sev,
        "metric_name": metric_name or "",
        "metric_value": clean_val,
        "summary": clean_summary[:300],
        "evidence_ref": clean_ref,
        "raw_hash": raw_hash,
    }


def extract_dot_path(obj: Any, path: str) -> Any:
    """Safely navigate nested dicts/lists using a dotted path like `data.items.0.value`."""
    if not path:
        return obj
    cur = obj
    for part in str(path).split("."):
        if not part:
            continue
        if isinstance(cur, Mapping):
            if part not in cur:
                return None
            cur = cur[part]
        elif isinstance(cur, (list, tuple)):
            try:
                idx = int(part)
                cur = cur[idx]
            except (ValueError, IndexError):
                return None
        else:
            return None
    return cur


def make_status(
    status: str,
    signal_count: int = 0,
    errors: Optional[List[str]] = None,
    error_codes: Optional[List[str]] = None,
    reason: str = "",
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Construct a consistent connector health/status dictionary."""
    out: Dict[str, Any] = {"status": status}
    if reason:
        out["reason"] = reason
    if status != "skipped":
        out["signal_count"] = signal_count
    if errors:
        out["errors"] = errors[:5]
    if error_codes:
        # Preserve order while deduplicating canonical codes
        seen: List[str] = []
        for code in error_codes:
            if code and code not in seen:
                seen.append(code)
        if seen:
            out["error_codes"] = seen[:5]
    if extra:
        out.update(extra)
    return out


def finalize_query_status(
    signals: List[Dict[str, Any]],
    errors: List[str],
    error_codes: List[str],
    *,
    has_other_data: bool = False,
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    status = "ok" if (signals or has_other_data or not errors) else "unreachable"
    return make_status(status, signal_count=len(signals), errors=errors, error_codes=error_codes, extra=extra)


def render_query_template(template: str, ctx: ConnectorContext) -> str:
    """Substitute standard safe placeholders (`{service}`, `{since}`, `{since_hours}`, `{since_minutes}`)."""
    return (
        str(template or "")
        .replace("{service}", ctx.service_id or "")
        .replace("{since}", ctx.since_str or "24h")
        .replace("{since_hours}", str(ctx.since_hours))
        .replace("{since_minutes}", str(ctx.since_minutes))
    )

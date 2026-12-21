#!/usr/bin/env python3
"""Logs, search, warehouse, and tracing connectors: Loki, OpenSearch/Elasticsearch/Kibana (PVS), ClickHouse, Tempo/Jaeger."""

from __future__ import annotations

import re
import urllib.parse
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping, Optional

from ngpowers.observability.models import (
    ConnectorContext,
    ConnectorResult,
    VALID_SEVERITIES,
    evaluate_threshold,
    finalize_query_status,
    infer_category_from_name,
    make_signal,
    make_status,
    normalize_log_line,
    parse_query_entry,
    render_query_template,
    safe_float,
)
from ngpowers.observability.transport import request_json

_RE_SQL_COMMENTS = re.compile(r"(--[^\n]*\n|/\*[\s\S]*?\*/)", re.MULTILINE)
_RE_SAFE_CLICKHOUSE_SQL = re.compile(r"^\s*(SELECT|WITH)\b", re.IGNORECASE)
_RE_FORBIDDEN_CLICKHOUSE_SQL = re.compile(
    r"\b(INTO\s+OUTFILE|INSERT|UPDATE|DELETE|ALTER|DROP|TRUNCATE|CREATE|RENAME|SYSTEM|KILL|GRANT|REVOKE)\b",
    re.IGNORECASE,
)


def query_loki(cfg: Mapping[str, Any], ctx: ConnectorContext) -> ConnectorResult:
    if not cfg.get("enabled") or not str(cfg.get("url") or "").strip():
        return ConnectorResult(status=make_status("skipped", reason="not configured"))

    base_url = str(cfg["url"]).rstrip("/")
    queries = cfg.get("queries") or {}
    if not isinstance(queries, Mapping) or not queries:
        return ConnectorResult(status=make_status("skipped", reason="no queries configured"))

    signals: List[Dict[str, Any]] = []
    errors: List[str] = []
    error_codes: List[str] = []
    raw_bytes = 0

    now_utc = datetime.now(timezone.utc)
    now_ns = int(now_utc.timestamp() * 1e9)
    start_ns = int((now_utc - ctx.since_delta).timestamp() * 1e9)

    for q_name, raw_entry in queries.items():
        qspec = parse_query_entry(str(q_name), raw_entry)
        expr = render_query_template(qspec.query, ctx)
        qs = urllib.parse.urlencode({"query": expr, "limit": 50, "start": start_ns, "end": now_ns})
        data, err, meta = request_json(
            f"{base_url}/loki/api/v1/query_range?{qs}",
            cfg=cfg,
            net_cfg=ctx.net_cfg,
            timeout=ctx.timeout,
        )
        raw_bytes += int(meta.get("raw_bytes") or 0)
        if err:
            errors.append(f"{q_name}: {err}")
            error_codes.append(str(meta.get("error_code") or ""))
            continue
        streams = ((data or {}).get("data") or {}).get("result") or [] if isinstance(data, dict) else []
        lines: List[str] = []
        for stream in streams:
            for pair in stream.get("values") or []:
                if isinstance(pair, list) and len(pair) >= 2:
                    lines.append(str(pair[1]))
        if not lines:
            continue
        sig_counts = Counter(normalize_log_line(ln) for ln in lines)
        top_sig, top_cnt = sig_counts.most_common(1)[0]
        cat = qspec.category or infer_category_from_name(str(q_name), default="reliability")
        default_sev = "high" if top_cnt >= 5 else "medium"
        sev = evaluate_threshold(float(len(lines)), qspec.threshold, default=qspec.severity or default_sev)
        signals.append(
            make_signal(
                source_type="loki",
                service_id=ctx.service_id,
                category=cat,
                severity=sev,
                metric_name=str(q_name),
                metric_value=str(len(lines)),
                summary=f"Loki [{q_name}] ({len(lines)} lines, top {top_cnt}x): {top_sig}",
                evidence_ref=f"loki://{q_name}",
                guard=ctx.guard,
            )
        )

    return ConnectorResult(
        signals=signals,
        status=finalize_query_status(signals, errors, error_codes),
        raw_bytes=raw_bytes,
    )


def _opensearch_target(
    base_url: str,
    api_path: str,
    mode: str,
    tenant: str,
    xsrf_header: str,
) -> tuple[str, Dict[str, str]]:
    clean_path = api_path.lstrip("/")
    headers: Dict[str, str] = {}
    if tenant:
        headers["securitytenant"] = tenant
    if mode in ("osd_bsearch", "kibana_bsearch"):
        xsrf = xsrf_header or ("kbn-xsrf" if mode == "kibana_bsearch" else "osd-xsrf")
        headers[xsrf] = "true"
        return f"{base_url}/internal/bsearch", headers
    if mode in ("kibana_proxy", "osd_proxy"):
        xsrf = xsrf_header or ("kbn-xsrf" if mode == "kibana_proxy" else "osd-xsrf")
        headers[xsrf] = "true"
        encoded = urllib.parse.quote(clean_path, safe="")
        return f"{base_url}/api/console/proxy?path={encoded}&method=POST", headers
    return f"{base_url}/{clean_path}", headers


def _extract_bucket_summary(aggs: Mapping[str, Any], prefix: str = "", depth: int = 0) -> List[tuple[str, int]]:
    out: List[tuple[str, int]] = []
    if depth > 2:
        return out
    for agg_name, agg_body in aggs.items():
        if not isinstance(agg_body, Mapping):
            continue
        label = f"{prefix}.{agg_name}" if prefix else str(agg_name)
        buckets = agg_body.get("buckets")
        if isinstance(buckets, list):
            for bucket in buckets[:5]:
                if not isinstance(bucket, Mapping):
                    continue
                raw_key = bucket.get("key_as_string") if "key_as_string" in bucket else bucket.get("key")
                if isinstance(raw_key, Mapping):
                    key = ",".join(f"{k}={v}" for k, v in list(raw_key.items())[:3])
                else:
                    key = str(raw_key if raw_key is not None else agg_name)
                cnt = int(bucket.get("doc_count") or 0)
                bucket_label = f"{label}:{key}"
                out.append((bucket_label, cnt))
                # Recurse into nested sub-aggregations (dicts containing `buckets` or `value`)
                nested = {
                    sk: sv for sk, sv in bucket.items()
                    if sk not in ("key", "key_as_string", "doc_count", "doc_count_error_upper_bound", "sum_other_doc_count")
                    and isinstance(sv, Mapping)
                    and ("buckets" in sv or "value" in sv)
                }
                if nested and depth < 2:
                    out.extend(_extract_bucket_summary(nested, prefix=bucket_label, depth=depth + 1))
        elif "value" in agg_body and agg_body["value"] is not None:
            out.append((label, int(round(safe_float(agg_body["value"]) or 0))))
    return out[:8]


def query_opensearch(cfg: Mapping[str, Any], ctx: ConnectorContext) -> ConnectorResult:
    """
    Vendor-neutral OpenSearch / Elasticsearch / Kibana / OpenSearch Dashboards connector
    (compatible with Platform V Search / PVS multi-tenant OSD proxy and direct REST `_search`).
    """
    if not cfg.get("enabled") or not str(cfg.get("url") or "").strip():
        return ConnectorResult(status=make_status("skipped", reason="not configured"))

    base_url = str(cfg["url"]).rstrip("/")
    mode = str(cfg.get("mode") or "direct").strip().lower()
    default_index = str(cfg.get("index") or "logs-*").strip()
    time_field = str(cfg.get("time_field") or "@timestamp").strip()
    tenant = str(cfg.get("tenant") or "").strip()
    xsrf_header = str(cfg.get("xsrf_header") or "").strip()
    include_alerts = bool(cfg.get("include_alerts", False))
    queries = cfg.get("queries") or {}

    if not isinstance(queries, Mapping) or (not queries and not include_alerts):
        return ConnectorResult(status=make_status("skipped", reason="no queries configured"))

    signals: List[Dict[str, Any]] = []
    errors: List[str] = []
    error_codes: List[str] = []
    raw_bytes = 0

    gte_expr = f"now-{ctx.since_minutes}m"

    for q_name, raw_entry in (queries.items() if isinstance(queries, Mapping) else []):
        qspec = parse_query_entry(str(q_name), raw_entry)
        index = qspec.index or default_index
        if qspec.dsl is not None:
            body: Dict[str, Any] = dict(qspec.dsl)
        else:
            q_str = render_query_template(qspec.query, ctx).strip() or "*"
            filters: List[Dict[str, Any]] = [
                {"range": {time_field: {"gte": gte_expr, "lte": "now"}}},
                {"query_string": {"query": q_str}},
            ]
            body = {
                "size": 0 if qspec.aggs else 25,
                "query": {"bool": {"filter": filters}},
                "sort": [{time_field: {"order": "desc"}}],
            }
            if qspec.aggs:
                body["aggs"] = qspec.aggs

        target_url, proxy_headers = _opensearch_target(base_url, f"{index}/_search", mode, tenant, xsrf_header)
        if mode in ("osd_bsearch", "kibana_bsearch"):
            bsearch_payload = {"batch": [{"request": {"params": {"index": index, "body": body}}}]}
            data, err, meta = request_json(
                target_url,
                method="POST",
                json_body=bsearch_payload,
                cfg=cfg,
                net_cfg=ctx.net_cfg,
                extra_headers=proxy_headers,
                timeout=ctx.timeout,
            )
            if not err and isinstance(data, dict):
                raw_resp = data.get("rawResponse")
                if not isinstance(raw_resp, dict):
                    resp_list = data.get("result") or data.get("responses") or []
                    if isinstance(resp_list, list) and resp_list and isinstance(resp_list[0], dict):
                        raw_resp = resp_list[0].get("rawResponse") or resp_list[0]
                if isinstance(raw_resp, dict):
                    data = raw_resp
        else:
            data, err, meta = request_json(
                target_url,
                method="POST",
                json_body=body,
                cfg=cfg,
                net_cfg=ctx.net_cfg,
                extra_headers=proxy_headers,
                timeout=ctx.timeout,
            )
        raw_bytes += int(meta.get("raw_bytes") or 0)
        if err:
            errors.append(f"{q_name}: {err}")
            error_codes.append(str(meta.get("error_code") or ""))
            continue
        if not isinstance(data, dict):
            errors.append(f"{q_name}: unexpected response")
            error_codes.append("connector_query_failed")
            continue

        cat = qspec.category or infer_category_from_name(str(q_name), default="reliability")
        hits_obj = data.get("hits") or {}
        total_raw = hits_obj.get("total")
        total_hits = int(total_raw.get("value", 0)) if isinstance(total_raw, dict) else int(total_raw or 0)

        aggs = data.get("aggregations")
        if isinstance(aggs, Mapping) and aggs:
            bucket_items = _extract_bucket_summary(aggs)
            top_val = float(bucket_items[0][1]) if bucket_items else float(total_hits)
            preview = ", ".join(f"{k}={v}" for k, v in bucket_items[:4]) or f"total={total_hits}"
            sev = evaluate_threshold(top_val, qspec.threshold, default=qspec.severity or ("high" if total_hits >= 10 else "medium"))
            signals.append(
                make_signal(
                    source_type="opensearch",
                    service_id=ctx.service_id,
                    category=cat,
                    severity=sev,
                    metric_name=str(q_name),
                    metric_value=str(total_hits),
                    summary=f"OpenSearch [{q_name}] (total={total_hits}): {preview}",
                    evidence_ref=f"opensearch://{index}/{q_name}",
                    guard=ctx.guard,
                )
            )
            continue

        hits = hits_obj.get("hits") or []
        messages: List[str] = []
        for hit in hits:
            src = (hit.get("_source") or {}) if isinstance(hit, dict) else {}
            msg = str(src.get("message") or src.get("error") or src.get("msg") or "")
            if msg:
                messages.append(msg)
        if not messages and total_hits == 0:
            continue
        if messages:
            sig_counts = Counter(normalize_log_line(m) for m in messages)
            top_sig, top_cnt = sig_counts.most_common(1)[0]
            summary = f"OpenSearch [{q_name}] (hits={total_hits}, top {top_cnt}x): {top_sig}"
        else:
            top_cnt = total_hits
            summary = f"OpenSearch [{q_name}] matched {total_hits} docs in {index}"
        default_sev = "high" if top_cnt >= 5 else "medium"
        sev = evaluate_threshold(float(total_hits), qspec.threshold, default=qspec.severity or default_sev)
        signals.append(
            make_signal(
                source_type="opensearch",
                service_id=ctx.service_id,
                category=cat,
                severity=sev,
                metric_name=str(q_name),
                metric_value=str(total_hits),
                summary=summary,
                evidence_ref=f"opensearch://{index}/{q_name}",
                guard=ctx.guard,
            )
        )

    if include_alerts:
        if mode == "kibana_bsearch":
            alert_headers: Dict[str, str] = {}
            if tenant:
                alert_headers["securitytenant"] = tenant
            alert_headers[xsrf_header or "kbn-xsrf"] = "true"
            a_data, a_err, a_meta = request_json(
                f"{base_url}/api/alerting/rules/_find?per_page=25",
                method="GET",
                cfg=cfg,
                net_cfg=ctx.net_cfg,
                extra_headers=alert_headers,
                timeout=ctx.timeout,
            )
            raw_bytes += int(a_meta.get("raw_bytes") or 0)
            if a_err:
                errors.append(f"alerting: {a_err}")
                error_codes.append(str(a_meta.get("error_code") or ""))
            elif isinstance(a_data, dict):
                for rule in a_data.get("data") or []:
                    if not isinstance(rule, dict) or not rule.get("enabled", True):
                        continue
                    r_name = str(rule.get("name") or rule.get("id") or "KibanaRule")
                    signals.append(
                        make_signal(
                            source_type="opensearch",
                            service_id=ctx.service_id,
                            category="reliability",
                            severity="high",
                            metric_name=f"kibana_rule:{r_name}",
                            metric_value="enabled",
                            summary=f"Kibana alerting rule: {r_name}",
                            evidence_ref=f"kibana://alerting/{rule.get('id', r_name)}",
                            guard=ctx.guard,
                        )
                    )
        else:
            if mode == "osd_bsearch":
                alert_headers = {}
                if tenant:
                    alert_headers["securitytenant"] = tenant
                alert_headers[xsrf_header or "osd-xsrf"] = "true"
                alert_url = f"{base_url}/api/alerting/monitors/_search"
            else:
                alert_url, alert_headers = _opensearch_target(
                    base_url,
                    "_plugins/_alerting/monitors/_search",
                    mode,
                    tenant,
                    xsrf_header,
                )
            a_data, a_err, a_meta = request_json(
                alert_url,
                method="POST",
                json_body={"size": 20, "query": {"match_all": {}}},
                cfg=cfg,
                net_cfg=ctx.net_cfg,
                extra_headers=alert_headers,
                timeout=ctx.timeout,
            )
            raw_bytes += int(a_meta.get("raw_bytes") or 0)
            if a_err:
                errors.append(f"alerting: {a_err}")
                error_codes.append(str(a_meta.get("error_code") or ""))
            elif isinstance(a_data, dict):
                for hit in (a_data.get("hits") or {}).get("hits") or []:
                    src = (hit.get("_source") or {}) if isinstance(hit, dict) else {}
                    if not src.get("enabled", True):
                        continue
                    name = str(src.get("name") or hit.get("_id") or "OpenSearchMonitor")
                    signals.append(
                        make_signal(
                            source_type="opensearch",
                            service_id=ctx.service_id,
                            category="reliability",
                            severity="high",
                            metric_name=f"monitor:{name}",
                            metric_value="enabled",
                            summary=f"OpenSearch alerting monitor: {name}",
                            evidence_ref=f"opensearch://alerting/{hit.get('_id', name)}",
                            guard=ctx.guard,
                        )
                    )

    return ConnectorResult(
        signals=signals,
        status=finalize_query_status(signals, errors, error_codes),
        raw_bytes=raw_bytes,
    )


def _is_readonly_clickhouse_sql(sql: str) -> bool:
    stripped = _RE_SQL_COMMENTS.sub(" ", sql or "").strip().rstrip(";").strip()
    if not stripped or ";" in stripped:
        return False
    if _RE_FORBIDDEN_CLICKHOUSE_SQL.search(stripped):
        return False
    return bool(_RE_SAFE_CLICKHOUSE_SQL.match(stripped))


def query_clickhouse(cfg: Mapping[str, Any], ctx: ConnectorContext) -> ConnectorResult:
    """ClickHouse read-only HTTP connector (`readonly=1`, `FORMAT JSON`, supports product analytics & logs)."""
    if not cfg.get("enabled") or not str(cfg.get("url") or "").strip():
        return ConnectorResult(status=make_status("skipped", reason="not configured"))

    base_url = str(cfg["url"]).rstrip("/")
    database = str(cfg.get("database") or "").strip()
    queries = cfg.get("queries") or {}
    if not isinstance(queries, Mapping) or not queries:
        return ConnectorResult(status=make_status("skipped", reason="no queries configured"))

    qs_dict: Dict[str, str] = {"readonly": "1"}
    if database:
        qs_dict["database"] = database
    endpoint = f"{base_url}/?{urllib.parse.urlencode(qs_dict)}"

    signals: List[Dict[str, Any]] = []
    errors: List[str] = []
    error_codes: List[str] = []
    raw_bytes = 0

    for q_name, raw_entry in queries.items():
        qspec = parse_query_entry(str(q_name), raw_entry)
        sql = render_query_template(qspec.query, ctx).strip().rstrip(";")
        if not _is_readonly_clickhouse_sql(sql):
            errors.append(f"{q_name}: blocked non-SELECT ClickHouse query")
            error_codes.append("connector_config_invalid")
            continue
        if not re.search(r"\bFORMAT\s+JSON\b", sql, re.IGNORECASE):
            sql = f"{sql} FORMAT JSON"

        data, err, meta = request_json(
            endpoint,
            method="POST",
            raw_body=sql.encode("utf-8"),
            cfg=cfg,
            net_cfg=ctx.net_cfg,
            extra_headers={"Content-Type": "text/plain; charset=utf-8"},
            timeout=ctx.timeout,
        )
        raw_bytes += int(meta.get("raw_bytes") or 0)
        if err:
            errors.append(f"{q_name}: {err}")
            error_codes.append(str(meta.get("error_code") or ""))
            continue
        rows = (data or {}).get("data") if isinstance(data, dict) else None
        if not isinstance(rows, list) or not rows:
            continue
        first_row = rows[0] if isinstance(rows[0], dict) else {}
        numeric_val: Optional[float] = None
        val_str = str(len(rows))
        if first_row:
            for k, v in first_row.items():
                fval = safe_float(v)
                if fval is not None:
                    numeric_val = fval
                    val_str = str(v)
                    break
        preview = ", ".join(f"{k}={v}" for k, v in list(first_row.items())[:4])
        cat = qspec.category or infer_category_from_name(str(q_name), default="value")
        default_sev = qspec.severity if qspec.severity in VALID_SEVERITIES else "medium"
        sev = evaluate_threshold(numeric_val, qspec.threshold, default=default_sev)
        signals.append(
            make_signal(
                source_type="clickhouse",
                service_id=ctx.service_id,
                category=cat,
                severity=sev,
                metric_name=str(q_name),
                metric_value=val_str,
                summary=f"ClickHouse [{q_name}] (rows={len(rows)}): {preview}",
                evidence_ref=f"clickhouse://{database or 'default'}/{q_name}",
                guard=ctx.guard,
            )
        )

    return ConnectorResult(
        signals=signals,
        status=finalize_query_status(signals, errors, error_codes),
        raw_bytes=raw_bytes,
    )


def query_traces(cfg: Mapping[str, Any], ctx: ConnectorContext) -> ConnectorResult:
    """Distributed tracing connector supporting Grafana Tempo and Jaeger HTTP APIs."""
    if not cfg.get("enabled") or not str(cfg.get("url") or "").strip():
        return ConnectorResult(status=make_status("skipped", reason="not configured"))

    base_url = str(cfg["url"]).rstrip("/")
    backend = str(cfg.get("backend") or "tempo").strip().lower()
    min_duration = str(cfg.get("min_duration") or "500ms").strip()

    if backend == "jaeger":
        params: Dict[str, str] = {"lookback": ctx.since_str or "24h", "limit": "20"}
        if ctx.service_id:
            params["service"] = ctx.service_id
        if min_duration:
            params["minDuration"] = min_duration
        url = f"{base_url}/api/traces?{urllib.parse.urlencode(params)}"
    else:
        now_s = int(datetime.now(timezone.utc).timestamp())
        start_s = now_s - int(ctx.since_delta.total_seconds())
        params = {"start": str(start_s), "end": str(now_s), "limit": "20"}
        tags = str(cfg.get("tags") or "").strip()
        if not tags and ctx.service_id:
            tags = f"service.name={ctx.service_id}"
        if tags:
            params["tags"] = tags
        if min_duration:
            params["minDuration"] = min_duration
        url = f"{base_url}/api/search?{urllib.parse.urlencode(params)}"

    data, err, meta = request_json(url, cfg=cfg, net_cfg=ctx.net_cfg, timeout=ctx.timeout)
    raw_bytes = int(meta.get("raw_bytes") or 0)
    if err:
        return ConnectorResult(
            status=make_status("unreachable", errors=[err], error_codes=[str(meta.get("error_code") or "")]),
            raw_bytes=raw_bytes,
        )

    signals: List[Dict[str, Any]] = []
    if backend == "jaeger":
        traces = (data or {}).get("data") if isinstance(data, dict) else []
        if isinstance(traces, list) and traces:
            max_dur_ms = 0.0
            for tr in traces:
                for sp in (tr.get("spans") or []) if isinstance(tr, dict) else []:
                    if isinstance(sp, dict):
                        dur_us = safe_float(sp.get("duration")) or 0.0
                        max_dur_ms = max(max_dur_ms, dur_us / 1000.0)
            signals.append(
                make_signal(
                    source_type="traces",
                    service_id=ctx.service_id,
                    category="reliability",
                    severity="high" if len(traces) >= 5 else "medium",
                    metric_name="jaeger_slow_traces",
                    metric_value=str(len(traces)),
                    summary=f"Jaeger slow traces: {len(traces)} (max={max_dur_ms:.0f}ms, min={min_duration})",
                    evidence_ref=f"jaeger://{ctx.service_id or 'all'}",
                    guard=ctx.guard,
                )
            )
    else:
        traces = (data or {}).get("traces") if isinstance(data, dict) else []
        if isinstance(traces, list) and traces:
            max_dur_ms = max((safe_float(t.get("durationMs")) or 0.0) for t in traces if isinstance(t, dict))
            top = traces[0] if isinstance(traces[0], dict) else {}
            root_name = str(top.get("rootTraceName") or top.get("traceID") or "trace")
            signals.append(
                make_signal(
                    source_type="traces",
                    service_id=ctx.service_id,
                    category="reliability",
                    severity="high" if len(traces) >= 5 else "medium",
                    metric_name="tempo_slow_traces",
                    metric_value=str(len(traces)),
                    summary=f"Tempo slow traces: {len(traces)} (max={max_dur_ms:.0f}ms, top={root_name})",
                    evidence_ref=f"tempo://{top.get('traceID', '')}",
                    guard=ctx.guard,
                )
            )

    return ConnectorResult(signals=signals, status=make_status("ok", signal_count=len(signals)), raw_bytes=raw_bytes)

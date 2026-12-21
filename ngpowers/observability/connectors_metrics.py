#!/usr/bin/env python3
"""Metrics and alerting connectors: Prometheus/VictoriaMetrics, Grafana, Alertmanager, Datadog, Zabbix."""

from __future__ import annotations

import os
import urllib.parse
from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping

from ngpowers.observability.models import (
    ConnectorContext,
    ConnectorResult,
    VALID_SEVERITIES,
    evaluate_threshold,
    finalize_query_status,
    infer_category_from_name,
    make_signal,
    make_status,
    parse_query_entry,
    render_query_template,
    safe_float,
)
from ngpowers.observability.transport import request_json


_ZABBIX_SEVERITY_MAP = {
    "0": "info",
    "1": "info",
    "2": "low",
    "3": "medium",
    "4": "high",
    "5": "critical",
}


def query_prometheus(cfg: Mapping[str, Any], ctx: ConnectorContext) -> ConnectorResult:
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

    for metric_key, raw_entry in queries.items():
        qspec = parse_query_entry(str(metric_key), raw_entry)
        expr = render_query_template(qspec.query, ctx)
        qs = urllib.parse.urlencode({"query": expr})
        data, err, meta = request_json(
            f"{base_url}/api/v1/query?{qs}",
            cfg=cfg,
            net_cfg=ctx.net_cfg,
            timeout=ctx.timeout,
        )
        raw_bytes += int(meta.get("raw_bytes") or 0)
        if err:
            errors.append(f"{metric_key}: {err}")
            error_codes.append(str(meta.get("error_code") or ""))
            continue
        if not isinstance(data, dict) or data.get("status") != "success":
            errors.append(f"{metric_key}: unexpected response status")
            error_codes.append("connector_query_failed")
            continue
        results = (data.get("data") or {}).get("result") or []
        if not results:
            continue
        first = results[0] if isinstance(results[0], dict) else {}
        val_pair = first.get("value") or []
        val_str = str(val_pair[1]) if len(val_pair) >= 2 else ""
        num_val = safe_float(val_str)
        cat = qspec.category or infer_category_from_name(str(metric_key), default="quality")
        default_sev = qspec.severity if qspec.severity in VALID_SEVERITIES else "medium"
        sev = evaluate_threshold(num_val, qspec.threshold, default=default_sev)
        signals.append(
            make_signal(
                source_type="prometheus",
                service_id=ctx.service_id,
                category=cat,
                severity=sev,
                metric_name=str(metric_key),
                metric_value=val_str,
                summary=f"Prometheus {metric_key}={val_str} (samples={len(results)})",
                evidence_ref=f"prometheus://{metric_key}",
                guard=ctx.guard,
            )
        )

    return ConnectorResult(
        signals=signals,
        status=finalize_query_status(signals, errors, error_codes),
        raw_bytes=raw_bytes,
    )


def query_grafana(cfg: Mapping[str, Any], ctx: ConnectorContext) -> ConnectorResult:
    if not cfg.get("enabled") or not str(cfg.get("url") or "").strip():
        return ConnectorResult(status=make_status("skipped", reason="not configured"))

    base_url = str(cfg["url"]).rstrip("/")
    signals: List[Dict[str, Any]] = []
    errors: List[str] = []
    error_codes: List[str] = []
    raw_bytes = 0

    alerts_data, err, meta = request_json(
        f"{base_url}/api/alertmanager/grafana/api/v2/alerts",
        cfg=cfg,
        net_cfg=ctx.net_cfg,
        default_token_env="GRAFANA_API_TOKEN",
        timeout=ctx.timeout,
    )
    raw_bytes += int(meta.get("raw_bytes") or 0)
    if err:
        errors.append(f"alerts: {err}")
        error_codes.append(str(meta.get("error_code") or ""))
    elif isinstance(alerts_data, list):
        for alert in alerts_data[:20]:
            if not isinstance(alert, dict):
                continue
            labels = alert.get("labels") or {}
            annotations = alert.get("annotations") or {}
            alert_svc = str(labels.get("service") or labels.get("app") or ctx.service_id or "")
            if ctx.service_id and alert_svc and alert_svc != ctx.service_id:
                continue
            alert_name = str(labels.get("alertname") or "GrafanaAlert")
            sev = str(labels.get("severity") or "high").lower()
            desc = str(annotations.get("summary") or annotations.get("description") or alert_name)
            signals.append(
                make_signal(
                    source_type="grafana",
                    service_id=alert_svc or ctx.service_id,
                    category="reliability",
                    severity=sev if sev in VALID_SEVERITIES else "high",
                    metric_name=alert_name,
                    metric_value=str((alert.get("status") or {}).get("state", "active")),
                    summary=f"Grafana alert [{alert_name}]: {desc}",
                    evidence_ref=f"grafana://alerts/{alert_name}",
                    guard=ctx.guard,
                )
            )

    dash_uids = cfg.get("dashboard_uids") or []
    dashboards_meta: List[Dict[str, Any]] = []
    for uid in dash_uids[:10]:
        d_data, d_err, d_meta = request_json(
            f"{base_url}/api/dashboards/uid/{urllib.parse.quote(str(uid))}",
            cfg=cfg,
            net_cfg=ctx.net_cfg,
            default_token_env="GRAFANA_API_TOKEN",
            timeout=ctx.timeout,
        )
        raw_bytes += int(d_meta.get("raw_bytes") or 0)
        if d_err:
            errors.append(f"dashboard:{uid}: {d_err}")
            error_codes.append(str(d_meta.get("error_code") or ""))
            continue
        dash = (d_data or {}).get("dashboard") if isinstance(d_data, dict) else None
        if isinstance(dash, dict):
            panels = [str(p.get("title") or "") for p in (dash.get("panels") or []) if isinstance(p, dict) and p.get("title")]
            dashboards_meta.append({"uid": str(uid), "title": str(dash.get("title") or uid), "panels": panels[:8]})

    return ConnectorResult(
        signals=signals,
        status=finalize_query_status(
            signals,
            errors,
            error_codes,
            has_other_data=bool(dashboards_meta),
            extra={"dashboards": dashboards_meta},
        ),
        raw_bytes=raw_bytes,
    )


def query_alertmanager(cfg: Mapping[str, Any], ctx: ConnectorContext) -> ConnectorResult:
    """Standalone Prometheus Alertmanager v2 active alerts connector."""
    if not cfg.get("enabled") or not str(cfg.get("url") or "").strip():
        return ConnectorResult(status=make_status("skipped", reason="not configured"))

    base_url = str(cfg["url"]).rstrip("/")
    data, err, meta = request_json(
        f"{base_url}/api/v2/alerts?active=true&silenced=false",
        cfg=cfg,
        net_cfg=ctx.net_cfg,
        timeout=ctx.timeout,
    )
    raw_bytes = int(meta.get("raw_bytes") or 0)
    if err:
        return ConnectorResult(
            status=make_status("unreachable", errors=[f"alerts: {err}"], error_codes=[str(meta.get("error_code") or "")]),
            raw_bytes=raw_bytes,
        )
    if not isinstance(data, list):
        return ConnectorResult(
            status=make_status("unreachable", errors=["unexpected alertmanager response"], error_codes=["connector_query_failed"]),
            raw_bytes=raw_bytes,
        )

    signals: List[Dict[str, Any]] = []
    for alert in data[:25]:
        if not isinstance(alert, dict):
            continue
        labels = alert.get("labels") or {}
        ann = alert.get("annotations") or {}
        alert_svc = str(labels.get("service") or labels.get("app") or labels.get("job") or ctx.service_id or "")
        if ctx.service_id and alert_svc and alert_svc != ctx.service_id:
            continue
        name = str(labels.get("alertname") or "AlertmanagerAlert")
        sev = str(labels.get("severity") or "high").lower()
        desc = str(ann.get("summary") or ann.get("description") or name)
        signals.append(
            make_signal(
                source_type="alertmanager",
                service_id=alert_svc or ctx.service_id,
                category="reliability",
                severity=sev if sev in VALID_SEVERITIES else "high",
                metric_name=name,
                metric_value=str((alert.get("status") or {}).get("state", "active")),
                summary=f"Alertmanager [{name}]: {desc}",
                evidence_ref=f"alertmanager://alerts/{name}",
                guard=ctx.guard,
            )
        )

    return ConnectorResult(signals=signals, status=make_status("ok", signal_count=len(signals)), raw_bytes=raw_bytes)


def query_datadog(cfg: Mapping[str, Any], ctx: ConnectorContext) -> ConnectorResult:
    """Datadog read-only monitors & metrics query connector (supports site or explicit URL override)."""
    site = str(cfg.get("site") or "datadoghq.com").strip()
    raw_url = str(cfg.get("url") or "").strip()
    if not cfg.get("enabled") or (not raw_url and not site):
        return ConnectorResult(status=make_status("skipped", reason="not configured"))

    base_url = raw_url.rstrip("/") if raw_url else f"https://api.{site.lstrip('api.')}"
    api_key_env = str(cfg.get("api_key_env") or "DD_API_KEY").strip()
    app_key_env = str(cfg.get("app_key_env") or "DD_APPLICATION_KEY").strip()
    extra_headers: Dict[str, str] = {}
    api_key = os.environ.get(api_key_env, "").strip()
    app_key = os.environ.get(app_key_env, "").strip()
    if api_key:
        extra_headers["DD-API-KEY"] = api_key
    if app_key:
        extra_headers["DD-APPLICATION-KEY"] = app_key

    signals: List[Dict[str, Any]] = []
    errors: List[str] = []
    error_codes: List[str] = []
    raw_bytes = 0

    mon_params: Dict[str, str] = {"group_states": "alert,warn"}
    tags = cfg.get("tags") or []
    tag_list = [str(t).strip() for t in tags if str(t).strip()] if isinstance(tags, list) else []
    if ctx.service_id and not any(t.startswith("service:") for t in tag_list):
        tag_list.append(f"service:{ctx.service_id}")
    if tag_list:
        mon_params["tags"] = ",".join(tag_list)

    monitors, err, meta = request_json(
        f"{base_url}/api/v1/monitor?{urllib.parse.urlencode(mon_params)}",
        cfg=cfg,
        net_cfg=ctx.net_cfg,
        extra_headers=extra_headers,
        default_token_env="",
        timeout=ctx.timeout,
    )
    raw_bytes += int(meta.get("raw_bytes") or 0)
    if err:
        errors.append(f"monitors: {err}")
        error_codes.append(str(meta.get("error_code") or ""))
    elif isinstance(monitors, list):
        for mon in monitors[:20]:
            if not isinstance(mon, dict):
                continue
            state = str(mon.get("overall_state") or "Alert").lower()
            name = str(mon.get("name") or f"Monitor-{mon.get('id', '')}")
            sev = "critical" if state == "alert" else "high"
            signals.append(
                make_signal(
                    source_type="datadog",
                    service_id=ctx.service_id,
                    category="reliability",
                    severity=sev,
                    metric_name=f"monitor:{mon.get('id', name)}",
                    metric_value=state,
                    summary=f"Datadog [{state.upper()}] {name}",
                    evidence_ref=f"datadog://monitor/{mon.get('id', '')}",
                    guard=ctx.guard,
                )
            )

    queries = cfg.get("queries") or {}
    if isinstance(queries, Mapping) and queries:
        now_s = int(datetime.now(timezone.utc).timestamp())
        from_s = now_s - int(ctx.since_delta.total_seconds())
        for q_name, raw_entry in queries.items():
            qspec = parse_query_entry(str(q_name), raw_entry)
            expr = render_query_template(qspec.query, ctx)
            qs = urllib.parse.urlencode({"from": str(from_s), "to": str(now_s), "query": expr})
            q_data, q_err, q_meta = request_json(
                f"{base_url}/api/v1/query?{qs}",
                cfg=cfg,
                net_cfg=ctx.net_cfg,
                extra_headers=extra_headers,
                default_token_env="",
                timeout=ctx.timeout,
            )
            raw_bytes += int(q_meta.get("raw_bytes") or 0)
            if q_err:
                errors.append(f"{q_name}: {q_err}")
                error_codes.append(str(q_meta.get("error_code") or ""))
                continue
            series = (q_data or {}).get("series") if isinstance(q_data, dict) else []
            if not series or not isinstance(series, list):
                continue
            pts = (series[0] or {}).get("pointlist") or []
            last_val = pts[-1][1] if pts and isinstance(pts[-1], (list, tuple)) and len(pts[-1]) >= 2 else None
            val_str = "" if last_val is None else str(last_val)
            num_val = safe_float(last_val)
            cat = qspec.category or infer_category_from_name(str(q_name), default="quality")
            sev = evaluate_threshold(num_val, qspec.threshold, default=qspec.severity or "medium")
            signals.append(
                make_signal(
                    source_type="datadog",
                    service_id=ctx.service_id,
                    category=cat,
                    severity=sev,
                    metric_name=str(q_name),
                    metric_value=val_str,
                    summary=f"Datadog {q_name}={val_str} (series={len(series)})",
                    evidence_ref=f"datadog://query/{q_name}",
                    guard=ctx.guard,
                )
            )

    return ConnectorResult(
        signals=signals,
        status=finalize_query_status(signals, errors, error_codes),
        raw_bytes=raw_bytes,
    )


def query_zabbix(cfg: Mapping[str, Any], ctx: ConnectorContext) -> ConnectorResult:
    """Zabbix JSON-RPC 2.0 read-only `problem.get` connector."""
    if not cfg.get("enabled") or not str(cfg.get("url") or "").strip():
        return ConnectorResult(status=make_status("skipped", reason="not configured"))

    raw_url = str(cfg["url"]).rstrip("/")
    endpoint = raw_url if raw_url.endswith(".php") else f"{raw_url}/api_jsonrpc.php"
    params: Dict[str, Any] = {
        "output": ["eventid", "name", "severity", "clock", "acknowledged"],
        "recent": True,
        "selectTags": "extend",
        "sortfield": ["eventid"],
        "sortorder": "DESC",
        "limit": 30,
    }
    group_ids = cfg.get("groupids")
    if isinstance(group_ids, list) and group_ids:
        params["groupids"] = group_ids
    min_sev = cfg.get("min_severity")
    if min_sev is not None:
        params["severities"] = [str(s) for s in range(int(min_sev), 6)]
    if ctx.service_id and cfg.get("filter_by_service_tag"):
        params["tags"] = [{"tag": "service", "value": ctx.service_id, "operator": 1}]

    rpc_body: Dict[str, Any] = {
        "jsonrpc": "2.0",
        "method": "problem.get",
        "params": params,
        "id": 1,
    }
    data, err, meta = request_json(
        endpoint,
        method="POST",
        json_body=rpc_body,
        cfg=cfg,
        net_cfg=ctx.net_cfg,
        default_token_env="ZABBIX_API_TOKEN",
        timeout=ctx.timeout,
    )
    raw_bytes = int(meta.get("raw_bytes") or 0)
    if err:
        return ConnectorResult(
            status=make_status("unreachable", errors=[err], error_codes=[str(meta.get("error_code") or "")]),
            raw_bytes=raw_bytes,
        )
    if not isinstance(data, dict) or data.get("error"):
        msg = str((data or {}).get("error") if isinstance(data, dict) else "invalid json-rpc response")
        return ConnectorResult(
            status=make_status("unreachable", errors=[msg[:160]], error_codes=["connector_query_failed"]),
            raw_bytes=raw_bytes,
        )

    problems = data.get("result") or []
    signals: List[Dict[str, Any]] = []
    for prob in problems[:25]:
        if not isinstance(prob, dict):
            continue
        sev = _ZABBIX_SEVERITY_MAP.get(str(prob.get("severity") or "3"), "medium")
        name = str(prob.get("name") or f"Problem-{prob.get('eventid', '')}")
        event_id = str(prob.get("eventid") or "")
        signals.append(
            make_signal(
                source_type="zabbix",
                service_id=ctx.service_id,
                category="reliability",
                severity=sev,
                metric_name=f"zabbix_problem:{event_id or name[:32]}",
                metric_value="active",
                summary=f"Zabbix problem [{sev}]: {name}",
                evidence_ref=f"zabbix://problem/{event_id}",
                guard=ctx.guard,
            )
        )

    return ConnectorResult(signals=signals, status=make_status("ok", signal_count=len(signals)), raw_bytes=raw_bytes)

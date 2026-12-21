#!/usr/bin/env python3
"""Product discovery & issue connectors: Sentry/GlitchTip, PostHog, and GitHub/GitLab/Jira/YouTrack trackers."""

from __future__ import annotations

import os
import urllib.parse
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


def _sentry_severity(level: str, user_count: int) -> str:
    lv = (level or "").strip().lower()
    if lv in ("fatal", "critical"):
        return "critical"
    if lv == "error" or user_count >= 10:
        return "high"
    if lv in VALID_SEVERITIES:
        return lv
    return "medium"


def query_sentry(cfg: Mapping[str, Any], ctx: ConnectorContext) -> ConnectorResult:
    """Sentry (SaaS or self-hosted) and GlitchTip read-only unresolved issues connector."""
    org = str(cfg.get("org") or "").strip()
    project = str(cfg.get("project") or ctx.service_id or "").strip()
    if not cfg.get("enabled") or not org or not project:
        return ConnectorResult(status=make_status("skipped", reason="not configured"))

    base_url = str(cfg.get("url") or "https://sentry.io").rstrip("/")
    query = str(cfg.get("query") or "is:unresolved").strip()
    stats_period = ctx.since_str if ctx.since_str in ("1h", "24h", "7d", "14d", "30d") else str(cfg.get("stats_period") or "24h")
    qs = urllib.parse.urlencode({"query": query, "statsPeriod": stats_period, "limit": "25"})
    url = f"{base_url}/api/0/projects/{urllib.parse.quote(org)}/{urllib.parse.quote(project)}/issues/?{qs}"

    data, err, meta = request_json(
        url,
        cfg=cfg,
        net_cfg=ctx.net_cfg,
        default_token_env="SENTRY_AUTH_TOKEN",
        timeout=ctx.timeout,
    )
    raw_bytes = int(meta.get("raw_bytes") or 0)
    if err:
        return ConnectorResult(
            status=make_status("unreachable", errors=[err], error_codes=[str(meta.get("error_code") or "")]),
            raw_bytes=raw_bytes,
        )
    if not isinstance(data, list):
        return ConnectorResult(
            status=make_status("unreachable", errors=["unexpected sentry response"], error_codes=["connector_query_failed"]),
            raw_bytes=raw_bytes,
        )

    signals: List[Dict[str, Any]] = []
    for issue in data[:25]:
        if not isinstance(issue, dict):
            continue
        short_id = str(issue.get("shortId") or issue.get("id") or "ISSUE")
        title = str(issue.get("title") or short_id)
        culprit = str(issue.get("culprit") or "")
        count = int(safe_float(issue.get("count")) or 0)
        users = int(safe_float(issue.get("userCount")) or 0)
        sev = _sentry_severity(str(issue.get("level") or "error"), users)
        permalink = str(issue.get("permalink") or f"sentry://{org}/{project}/{short_id}")
        detail = f" (culprit={culprit})" if culprit else ""
        signals.append(
            make_signal(
                source_type="sentry",
                service_id=ctx.service_id or project,
                category="reliability",
                severity=sev,
                metric_name=f"sentry:{short_id}",
                metric_value=f"events={count},users={users}",
                summary=f"Sentry [{short_id}] events={count} users={users}: {title}{detail}",
                evidence_ref=permalink,
                guard=ctx.guard,
            )
        )

    return ConnectorResult(signals=signals, status=make_status("ok", signal_count=len(signals)), raw_bytes=raw_bytes)


def query_posthog(cfg: Mapping[str, Any], ctx: ConnectorContext) -> ConnectorResult:
    """PostHog (Cloud or self-hosted) read-only HogQL & insights connector for PO Discovery."""
    project_id = str(cfg.get("project_id") or "").strip()
    if not cfg.get("enabled") or not project_id:
        return ConnectorResult(status=make_status("skipped", reason="not configured"))

    base_url = str(cfg.get("url") or "https://app.posthog.com").rstrip("/")
    queries = cfg.get("queries") or {}
    insight_ids = cfg.get("insight_ids") or []
    if not queries and not insight_ids:
        return ConnectorResult(status=make_status("skipped", reason="no queries or insight_ids configured"))

    signals: List[Dict[str, Any]] = []
    errors: List[str] = []
    error_codes: List[str] = []
    raw_bytes = 0

    if isinstance(queries, Mapping):
        for q_name, raw_entry in queries.items():
            qspec = parse_query_entry(str(q_name), raw_entry)
            hogql = render_query_template(qspec.query, ctx).strip()
            if not hogql:
                continue
            body = {"query": {"kind": "HogQLQuery", "query": hogql}}
            data, err, meta = request_json(
                f"{base_url}/api/projects/{urllib.parse.quote(project_id)}/query/",
                method="POST",
                json_body=body,
                cfg=cfg,
                net_cfg=ctx.net_cfg,
                default_token_env="POSTHOG_API_KEY",
                timeout=ctx.timeout,
            )
            raw_bytes += int(meta.get("raw_bytes") or 0)
            if err:
                errors.append(f"{q_name}: {err}")
                error_codes.append(str(meta.get("error_code") or ""))
                continue
            results = (data or {}).get("results") if isinstance(data, dict) else None
            if not isinstance(results, list) or not results:
                continue
            first_row = results[0] if isinstance(results[0], (list, tuple)) else [results[0]]
            num_val = next((safe_float(v) for v in first_row if safe_float(v) is not None), None)
            val_str = str(num_val if num_val is not None else len(results))
            cat = qspec.category or infer_category_from_name(str(q_name), default="engagement")
            sev = evaluate_threshold(num_val, qspec.threshold, default=qspec.severity or "medium")
            signals.append(
                make_signal(
                    source_type="posthog",
                    service_id=ctx.service_id,
                    category=cat,
                    severity=sev,
                    metric_name=str(q_name),
                    metric_value=val_str,
                    summary=f"PostHog [{q_name}]={val_str} (rows={len(results)})",
                    evidence_ref=f"posthog://project/{project_id}/query/{q_name}",
                    guard=ctx.guard,
                )
            )

    if isinstance(insight_ids, list):
        for iid in insight_ids[:10]:
            ins_id = str(iid).strip()
            if not ins_id:
                continue
            data, err, meta = request_json(
                f"{base_url}/api/projects/{urllib.parse.quote(project_id)}/insights/{urllib.parse.quote(ins_id)}/",
                cfg=cfg,
                net_cfg=ctx.net_cfg,
                default_token_env="POSTHOG_API_KEY",
                timeout=ctx.timeout,
            )
            raw_bytes += int(meta.get("raw_bytes") or 0)
            if err:
                errors.append(f"insight:{ins_id}: {err}")
                error_codes.append(str(meta.get("error_code") or ""))
                continue
            if not isinstance(data, dict):
                continue
            name = str(data.get("name") or data.get("derived_name") or f"Insight-{ins_id}")
            result_items = data.get("result") or []
            agg_val = ""
            if isinstance(result_items, list) and result_items and isinstance(result_items[0], dict):
                agg_val = str(result_items[0].get("aggregated_value") or result_items[0].get("count") or "")
            signals.append(
                make_signal(
                    source_type="posthog",
                    service_id=ctx.service_id,
                    category=infer_category_from_name(name, default="engagement"),
                    severity="medium",
                    metric_name=f"insight:{ins_id}",
                    metric_value=agg_val,
                    summary=f"PostHog insight [{name}]{f'={agg_val}' if agg_val else ''}",
                    evidence_ref=f"posthog://project/{project_id}/insights/{ins_id}",
                    guard=ctx.guard,
                )
            )

    return ConnectorResult(
        signals=signals,
        status=finalize_query_status(signals, errors, error_codes),
        raw_bytes=raw_bytes,
    )


def query_tracker(cfg: Mapping[str, Any], ctx: ConnectorContext) -> ConnectorResult:
    """Read-only issue tracker signal collector supporting GitHub, GitLab, Jira, and YouTrack."""
    if not cfg.get("enabled"):
        return ConnectorResult(status=make_status("skipped", reason="not configured"))

    provider = str(cfg.get("provider") or "github").strip().lower()
    signals: List[Dict[str, Any]] = []
    errors: List[str] = []
    error_codes: List[str] = []
    raw_bytes = 0

    if provider == "github":
        repo = str(cfg.get("repo") or "").strip()
        if not repo:
            return ConnectorResult(status=make_status("skipped", reason="missing repo"))
        api_url = str(cfg.get("url") or "https://api.github.com").rstrip("/")
        params: Dict[str, str] = {"state": "open", "per_page": "25"}
        labels = cfg.get("labels")
        if isinstance(labels, list) and labels:
            params["labels"] = ",".join(str(x) for x in labels if str(x).strip())
        data, err, meta = request_json(
            f"{api_url}/repos/{repo}/issues?{urllib.parse.urlencode(params)}",
            cfg=cfg,
            net_cfg=ctx.net_cfg,
            extra_headers={"Accept": "application/vnd.github+json"},
            default_token_env="GITHUB_TOKEN",
            timeout=ctx.timeout,
        )
        raw_bytes += int(meta.get("raw_bytes") or 0)
        if err:
            return ConnectorResult(
                status=make_status("unreachable", errors=[err], error_codes=[str(meta.get("error_code") or "")]),
                raw_bytes=raw_bytes,
            )
        if isinstance(data, list):
            for issue in data:
                if not isinstance(issue, dict) or "pull_request" in issue:
                    continue
                num = issue.get("number", "")
                title = str(issue.get("title") or "")
                comments = int(safe_float(issue.get("comments")) or 0)
                reactions = int(safe_float((issue.get("reactions") or {}).get("total_count")) or 0)
                score = comments + reactions
                signals.append(
                    make_signal(
                        source_type="tracker",
                        service_id=ctx.service_id,
                        category=infer_category_from_name(title, default="ux_friction"),
                        severity="high" if score >= 10 else "medium",
                        metric_name=f"github_issue:{num}",
                        metric_value=f"reactions={reactions},comments={comments}",
                        summary=f"GitHub #{num} (👍{reactions}/💬{comments}): {title}",
                        evidence_ref=str(issue.get("html_url") or f"github://{repo}/issues/{num}"),
                        guard=ctx.guard,
                    )
                )

    elif provider == "gitlab":
        base_url = str(cfg.get("url") or "https://gitlab.com").rstrip("/")
        project_id = str(cfg.get("project_id") or "").strip()
        if not project_id:
            return ConnectorResult(status=make_status("skipped", reason="missing project_id"))
        params = {"state": "opened", "per_page": "25"}
        labels = cfg.get("labels")
        if isinstance(labels, list) and labels:
            params["labels"] = ",".join(str(x) for x in labels if str(x).strip())
        tok_env = str(cfg.get("token_env") or "GITLAB_TOKEN").strip()
        extra_h: Dict[str, str] = {}
        if os.environ.get(tok_env, "").strip():
            extra_h["PRIVATE-TOKEN"] = os.environ[tok_env].strip()
        data, err, meta = request_json(
            f"{base_url}/api/v4/projects/{urllib.parse.quote(project_id, safe='')}/issues?{urllib.parse.urlencode(params)}",
            cfg=cfg,
            net_cfg=ctx.net_cfg,
            extra_headers=extra_h,
            default_token_env="",
            timeout=ctx.timeout,
        )
        raw_bytes += int(meta.get("raw_bytes") or 0)
        if err:
            return ConnectorResult(
                status=make_status("unreachable", errors=[err], error_codes=[str(meta.get("error_code") or "")]),
                raw_bytes=raw_bytes,
            )
        if isinstance(data, list):
            for issue in data[:25]:
                if not isinstance(issue, dict):
                    continue
                iid = issue.get("iid", "")
                title = str(issue.get("title") or "")
                upvotes = int(safe_float(issue.get("upvotes")) or 0)
                notes = int(safe_float(issue.get("user_notes_count")) or 0)
                signals.append(
                    make_signal(
                        source_type="tracker",
                        service_id=ctx.service_id,
                        category=infer_category_from_name(title, default="ux_friction"),
                        severity="high" if upvotes + notes >= 10 else "medium",
                        metric_name=f"gitlab_issue:{iid}",
                        metric_value=f"upvotes={upvotes},notes={notes}",
                        summary=f"GitLab #{iid} (👍{upvotes}/💬{notes}): {title}",
                        evidence_ref=str(issue.get("web_url") or f"gitlab://{project_id}/issues/{iid}"),
                        guard=ctx.guard,
                    )
                )

    elif provider == "jira":
        base_url = str(cfg.get("url") or "").rstrip("/")
        jql = render_query_template(str(cfg.get("query") or cfg.get("jql") or "resolution = Unresolved"), ctx)
        if not base_url:
            return ConnectorResult(status=make_status("skipped", reason="missing url"))
        qs = urllib.parse.urlencode({"jql": jql, "maxResults": "25", "fields": "summary,priority,issuetype"})
        data, err, meta = request_json(
            f"{base_url}/rest/api/2/search?{qs}",
            cfg=cfg,
            net_cfg=ctx.net_cfg,
            default_token_env="JIRA_API_TOKEN",
            timeout=ctx.timeout,
        )
        raw_bytes += int(meta.get("raw_bytes") or 0)
        if err:
            return ConnectorResult(
                status=make_status("unreachable", errors=[err], error_codes=[str(meta.get("error_code") or "")]),
                raw_bytes=raw_bytes,
            )
        issues = (data or {}).get("issues") if isinstance(data, dict) else []
        if isinstance(issues, list):
            for issue in issues[:25]:
                if not isinstance(issue, dict):
                    continue
                key = str(issue.get("key") or "")
                fields = issue.get("fields") or {}
                summary = str(fields.get("summary") or key)
                prio = str((fields.get("priority") or {}).get("name") or "medium").lower()
                sev = "critical" if "highest" in prio or "blocker" in prio else ("high" if "high" in prio else "medium")
                signals.append(
                    make_signal(
                        source_type="tracker",
                        service_id=ctx.service_id,
                        category=infer_category_from_name(summary, default="ux_friction"),
                        severity=sev,
                        metric_name=f"jira:{key}",
                        metric_value=prio,
                        summary=f"Jira [{key}] ({prio}): {summary}",
                        evidence_ref=f"{base_url}/browse/{key}",
                        guard=ctx.guard,
                    )
                )

    elif provider == "youtrack":
        base_url = str(cfg.get("url") or "").rstrip("/")
        query = render_query_template(str(cfg.get("query") or "State: Open"), ctx)
        if not base_url:
            return ConnectorResult(status=make_status("skipped", reason="missing url"))
        qs = urllib.parse.urlencode({"query": query, "fields": "idReadable,summary,votes,tags(name)", "$top": "25"})
        data, err, meta = request_json(
            f"{base_url}/api/issues?{qs}",
            cfg=cfg,
            net_cfg=ctx.net_cfg,
            default_token_env="YOUTRACK_TOKEN",
            timeout=ctx.timeout,
        )
        raw_bytes += int(meta.get("raw_bytes") or 0)
        if err:
            return ConnectorResult(
                status=make_status("unreachable", errors=[err], error_codes=[str(meta.get("error_code") or "")]),
                raw_bytes=raw_bytes,
            )
        if isinstance(data, list):
            for issue in data[:25]:
                if not isinstance(issue, dict):
                    continue
                key = str(issue.get("idReadable") or issue.get("id") or "")
                summary = str(issue.get("summary") or key)
                votes = int(safe_float(issue.get("votes")) or 0)
                signals.append(
                    make_signal(
                        source_type="tracker",
                        service_id=ctx.service_id,
                        category=infer_category_from_name(summary, default="ux_friction"),
                        severity="high" if votes >= 5 else "medium",
                        metric_name=f"youtrack:{key}",
                        metric_value=str(votes),
                        summary=f"YouTrack [{key}] (votes={votes}): {summary}",
                        evidence_ref=f"{base_url}/issue/{key}",
                        guard=ctx.guard,
                    )
                )
    else:
        errors.append(f"Unsupported tracker provider: {provider}")
        error_codes.append("connector_config_invalid")

    return ConnectorResult(
        signals=signals,
        status=finalize_query_status(signals, errors, error_codes),
        raw_bytes=raw_bytes,
    )

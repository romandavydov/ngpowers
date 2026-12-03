#!/usr/bin/env python3
"""
observability_connectors.py - Unified Read-Only Observability & Product Signal Connectors.
Feeds Product Owner (Continuous Discovery & Outcome Review), PDLC, and AI-PSLC from:
- Prometheus / VictoriaMetrics HTTP API (PromQL, read-only GET)
- Grafana HTTP API (alerts & dashboard metadata, read-only GET, token via ENV only)
- Loki HTTP API (LogQL, read-only GET)
- Local signal dumps (`docs/signals/*.csv|jsonl|json|md|log`)
- Whitelisted read-only local commands (`kubectl`, `docker logs`, `git log`, `gh issue list`)
- Internal NGPowers state (`state.db`, PSLC `ops_feedback_events` / `problems` / SLO, PDLC `defects` / `vulnerabilities`, `As-Is` specs)
Zero third-party HTTP dependencies (stdlib urllib.request only) with Guardrails redaction and graceful degradation.
"""

import argparse
import csv
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

_script_dir = os.path.dirname(os.path.realpath(__file__))
if _script_dir not in sys.path:
    sys.path.insert(0, _script_dir)

from execution_backend import GuardrailsMiddleware, get_execution_backend
from load_config import (
    bootstrap_framework_paths,
    ensure_within_root,
    get_observability_config,
    get_project_root,
    get_pslc_config,
)
from state_db import StateDB, resolve_db_path

bootstrap_framework_paths()

RE_SAFE_READONLY_CMD = re.compile(
    r"^(docker\s+logs|kubectl\s+(logs|get|describe)|journalctl|tail|cat|grep|git\s+log|gh\s+issue\s+list)\b",
    re.IGNORECASE,
)
RE_ERROR_LINE = re.compile(r"\b(ERROR|FATAL|PANIC|CRITICAL|Exception|OOMKilled|CrashLoopBackOff|50\d|429)\b", re.IGNORECASE)
RE_TS = re.compile(r"\b\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?\b")
RE_HEX_OR_NUM = re.compile(r"\b(?:0x[0-9a-fA-F]+|[0-9a-fA-F]{8}-[0-9a-fA-F-]{27}|\d{4,})\b")

VALID_CATEGORIES = {"value", "engagement", "quality", "reliability", "ux_friction", "tech_debt"}
VALID_SEVERITIES = {"critical", "high", "medium", "low", "info"}


def _compute_signal_hash(source_type: str, service_id: str, metric_name: str, summary: str, evidence_ref: str) -> str:
    canonical = f"{source_type}|{service_id}|{metric_name}|{summary.strip().lower()[:180]}|{evidence_ref.strip().lower()}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


def _make_signal(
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
    clean_summary = summary.strip()
    if guard:
        clean_summary = guard.redact_text(clean_summary)
        evidence_ref = guard.redact_text(str(evidence_ref or ""))
        metric_value = guard.redact_text(str(metric_value or ""))
    cat = category.strip().lower() if category and category.strip().lower() in VALID_CATEGORIES else "value"
    sev = severity.strip().lower() if severity and severity.strip().lower() in VALID_SEVERITIES else "medium"
    raw_hash = _compute_signal_hash(source_type, service_id, metric_name, clean_summary, evidence_ref)
    return {
        "signal_id": f"SIG-{raw_hash[:10].upper()}",
        "source_type": source_type,
        "service_id": service_id or "",
        "category": cat,
        "severity": sev,
        "metric_name": metric_name or "",
        "metric_value": str(metric_value) if metric_value is not None else "",
        "summary": clean_summary[:300],
        "evidence_ref": evidence_ref or "",
        "raw_hash": raw_hash,
    }


def _http_get_json(url: str, token_env: str = "", timeout: int = 10) -> Tuple[Optional[Any], Optional[str]]:
    """Executes a strict read-only HTTP GET returning parsed JSON or an error string."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None, f"Invalid URL scheme or host: {url}"

    headers = {"Accept": "application/json", "User-Agent": "NGPowers-Observability/2.0"}
    if token_env:
        token_val = os.environ.get(token_env, "").strip()
        if token_val:
            headers["Authorization"] = f"Bearer {token_val}"

    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=max(1, int(timeout))) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw), None
    except urllib.error.HTTPError as exc:
        return None, f"HTTP {exc.code}: {exc.reason}"
    except urllib.error.URLError as exc:
        return None, f"URL error: {exc.reason}"
    except (TimeoutError, OSError, json.JSONDecodeError) as exc:
        return None, f"Request failed: {exc}"


def _infer_category_from_name(name: str, default: str = "quality") -> str:
    low = (name or "").lower()
    if any(k in low for k in ("retention", "dau", "wau", "mau", "engagement", "session", "active_user", "adoption")):
        return "engagement"
    if any(k in low for k in ("conversion", "revenue", "checkout", "activation", "funnel", "value", "orders")):
        return "value"
    if any(k in low for k in ("ux", "abandon", "bounce", "drop_off", "click", "friction", "4xx")):
        return "ux_friction"
    if any(k in low for k in ("slo", "error", "5xx", "latency", "p99", "timeout", "crash", "availability", "alert")):
        return "reliability"
    return default


def _query_prometheus(
    prom_cfg: Dict[str, Any],
    service_id: str,
    timeout: int,
    guard: GuardrailsMiddleware,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    if not prom_cfg.get("enabled") or not str(prom_cfg.get("url") or "").strip():
        return [], {"status": "skipped", "reason": "not configured"}

    base_url = str(prom_cfg["url"]).rstrip("/")
    token_env = str(prom_cfg.get("token_env") or "").strip()
    queries = prom_cfg.get("queries") or {}
    if not isinstance(queries, dict) or not queries:
        return [], {"status": "skipped", "reason": "no queries configured"}

    signals: List[Dict[str, Any]] = []
    errors: List[str] = []
    for metric_key, raw_expr in queries.items():
        expr = str(raw_expr).replace("{service}", service_id or "")
        qs = urllib.parse.urlencode({"query": expr})
        data, err = _http_get_json(f"{base_url}/api/v1/query?{qs}", token_env=token_env, timeout=timeout)
        if err:
            errors.append(f"{metric_key}: {err}")
            continue
        if not isinstance(data, dict) or data.get("status") != "success":
            errors.append(f"{metric_key}: unexpected response status")
            continue
        results = (data.get("data") or {}).get("result") or []
        if not results:
            continue
        first = results[0]
        val_pair = first.get("value") or []
        val_str = str(val_pair[1]) if len(val_pair) >= 2 else ""
        cat = _infer_category_from_name(metric_key, default="quality")
        signals.append(_make_signal(
            source_type="prometheus",
            service_id=service_id,
            category=cat,
            severity="medium",
            metric_name=str(metric_key),
            metric_value=val_str,
            summary=f"Prometheus {metric_key}={val_str} (samples={len(results)})",
            evidence_ref=f"prometheus://{metric_key}",
            guard=guard,
        ))

    status = "ok" if signals or not errors else "unreachable"
    return signals, {"status": status, "signal_count": len(signals), "errors": errors[:5]}


def _query_grafana(
    graf_cfg: Dict[str, Any],
    service_id: str,
    timeout: int,
    guard: GuardrailsMiddleware,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    if not graf_cfg.get("enabled") or not str(graf_cfg.get("url") or "").strip():
        return [], {"status": "skipped", "reason": "not configured"}

    base_url = str(graf_cfg["url"]).rstrip("/")
    token_env = str(graf_cfg.get("token_env") or "GRAFANA_API_TOKEN").strip()
    signals: List[Dict[str, Any]] = []
    errors: List[str] = []

    alerts_data, err = _http_get_json(
        f"{base_url}/api/alertmanager/grafana/api/v2/alerts",
        token_env=token_env,
        timeout=timeout,
    )
    if err:
        errors.append(f"alerts: {err}")
    elif isinstance(alerts_data, list):
        for alert in alerts_data[:20]:
            if not isinstance(alert, dict):
                continue
            labels = alert.get("labels") or {}
            annotations = alert.get("annotations") or {}
            alert_svc = str(labels.get("service") or labels.get("app") or service_id or "")
            if service_id and alert_svc and alert_svc != service_id:
                continue
            alert_name = str(labels.get("alertname") or "GrafanaAlert")
            sev = str(labels.get("severity") or "high").lower()
            desc = str(annotations.get("summary") or annotations.get("description") or alert_name)
            signals.append(_make_signal(
                source_type="grafana",
                service_id=alert_svc or service_id,
                category="reliability",
                severity=sev if sev in VALID_SEVERITIES else "high",
                metric_name=alert_name,
                metric_value=str((alert.get("status") or {}).get("state", "active")),
                summary=f"Grafana alert [{alert_name}]: {desc}",
                evidence_ref=f"grafana://alerts/{alert_name}",
                guard=guard,
            ))

    dash_uids = graf_cfg.get("dashboard_uids") or []
    dashboards_meta: List[Dict[str, Any]] = []
    for uid in dash_uids[:10]:
        d_data, d_err = _http_get_json(f"{base_url}/api/dashboards/uid/{urllib.parse.quote(str(uid))}", token_env=token_env, timeout=timeout)
        if d_err:
            errors.append(f"dashboard:{uid}: {d_err}")
            continue
        dash = (d_data or {}).get("dashboard") if isinstance(d_data, dict) else None
        if isinstance(dash, dict):
            panels = [str(p.get("title") or "") for p in (dash.get("panels") or []) if isinstance(p, dict) and p.get("title")]
            dashboards_meta.append({"uid": str(uid), "title": str(dash.get("title") or uid), "panels": panels[:8]})

    status = "ok" if (signals or dashboards_meta or not errors) else "unreachable"
    return signals, {
        "status": status,
        "signal_count": len(signals),
        "dashboards": dashboards_meta,
        "errors": errors[:5],
    }


def _query_loki(
    loki_cfg: Dict[str, Any],
    service_id: str,
    timeout: int,
    guard: GuardrailsMiddleware,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    if not loki_cfg.get("enabled") or not str(loki_cfg.get("url") or "").strip():
        return [], {"status": "skipped", "reason": "not configured"}

    base_url = str(loki_cfg["url"]).rstrip("/")
    token_env = str(loki_cfg.get("token_env") or "").strip()
    queries = loki_cfg.get("queries") or {}
    if not isinstance(queries, dict) or not queries:
        return [], {"status": "skipped", "reason": "no queries configured"}

    signals: List[Dict[str, Any]] = []
    errors: List[str] = []
    now_ns = int(datetime.now(timezone.utc).timestamp() * 1e9)
    start_ns = int((datetime.now(timezone.utc) - timedelta(hours=24)).timestamp() * 1e9)

    for q_name, raw_expr in queries.items():
        expr = str(raw_expr).replace("{service}", service_id or "")
        qs = urllib.parse.urlencode({"query": expr, "limit": 50, "start": start_ns, "end": now_ns})
        data, err = _http_get_json(f"{base_url}/loki/api/v1/query_range?{qs}", token_env=token_env, timeout=timeout)
        if err:
            errors.append(f"{q_name}: {err}")
            continue
        streams = ((data or {}).get("data") or {}).get("result") or [] if isinstance(data, dict) else []
        lines: List[str] = []
        for stream in streams:
            for pair in (stream.get("values") or []):
                if isinstance(pair, list) and len(pair) >= 2:
                    lines.append(str(pair[1]))
        if not lines:
            continue
        sig_counts = Counter(_normalize_log_line(ln) for ln in lines)
        top_sig, top_cnt = sig_counts.most_common(1)[0]
        signals.append(_make_signal(
            source_type="loki",
            service_id=service_id,
            category=_infer_category_from_name(q_name, default="reliability"),
            severity="high" if top_cnt >= 5 else "medium",
            metric_name=str(q_name),
            metric_value=str(len(lines)),
            summary=f"Loki [{q_name}] ({len(lines)} lines, top {top_cnt}x): {top_sig}",
            evidence_ref=f"loki://{q_name}",
            guard=guard,
        ))

    status = "ok" if signals or not errors else "unreachable"
    return signals, {"status": status, "signal_count": len(signals), "errors": errors[:5]}


def _normalize_log_line(line: str) -> str:
    norm = RE_TS.sub("<TS>", line.strip())
    norm = RE_HEX_OR_NUM.sub("<ID>", norm)
    return norm[:120]


def _collect_local_signal_files(
    obs_cfg: Dict[str, Any],
    root: str,
    service_id: str,
    extra_log_file: str,
    guard: GuardrailsMiddleware,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    signals: List[Dict[str, Any]] = []
    scanned_files: List[str] = []

    rel_dir = str(obs_cfg.get("signals_dir") or "docs/signals")
    candidates: List[str] = []
    try:
        sig_dir = ensure_within_root(root, rel_dir, label="signals_dir")
        if os.path.isdir(sig_dir):
            for fn in sorted(os.listdir(sig_dir)):
                fp = os.path.join(sig_dir, fn)
                if os.path.isfile(fp) and os.path.splitext(fn)[1].lower() in (".csv", ".jsonl", ".json", ".md", ".log"):
                    candidates.append(fp)
    except ValueError:
        pass

    if extra_log_file:
        try:
            abs_log = extra_log_file if os.path.isabs(extra_log_file) else os.path.join(root, extra_log_file)
            if os.path.isfile(abs_log):
                candidates.append(abs_log)
        except OSError:
            pass

    for fp in candidates[:30]:
        rel_ref = os.path.relpath(fp, root).replace("\\", "/") if os.path.abspath(fp).startswith(os.path.abspath(root)) else fp
        ext = os.path.splitext(fp)[1].lower()
        scanned_files.append(rel_ref)
        try:
            if ext == ".csv":
                with open(fp, "r", encoding="utf-8", errors="replace", newline="") as f:
                    for idx, row in enumerate(csv.DictReader(f), start=2):
                        if idx > 60:
                            break
                        row_svc = (row.get("service_id") or row.get("service") or service_id or "").strip()
                        if service_id and row_svc and row_svc != service_id:
                            continue
                        summary = (row.get("summary") or row.get("title") or row.get("feedback") or row.get("message") or "").strip()
                        if not summary:
                            continue
                        signals.append(_make_signal(
                            source_type="feedback_file",
                            service_id=row_svc or service_id,
                            category=(row.get("category") or _infer_category_from_name(summary, "value")),
                            severity=(row.get("severity") or "medium"),
                            metric_name=(row.get("metric_name") or row.get("metric") or ""),
                            metric_value=(row.get("metric_value") or row.get("value") or ""),
                            summary=summary,
                            evidence_ref=f"{rel_ref}#L{idx}",
                            guard=guard,
                        ))
            elif ext in (".jsonl", ".json"):
                with open(fp, "r", encoding="utf-8", errors="replace") as f:
                    raw_text = f.read().strip()
                items: List[Any] = []
                if ext == ".jsonl":
                    for ln in raw_text.splitlines()[:60]:
                        if ln.strip():
                            try:
                                items.append(json.loads(ln))
                            except json.JSONDecodeError:
                                pass
                else:
                    parsed = json.loads(raw_text) if raw_text else []
                    items = parsed if isinstance(parsed, list) else [parsed]
                for idx, obj in enumerate(items[:60], start=1):
                    if not isinstance(obj, dict):
                        continue
                    row_svc = str(obj.get("service_id") or obj.get("service") or service_id or "").strip()
                    if service_id and row_svc and row_svc != service_id:
                        continue
                    summary = str(obj.get("summary") or obj.get("title") or obj.get("message") or obj.get("feedback") or "").strip()
                    if not summary:
                        continue
                    signals.append(_make_signal(
                        source_type="feedback_file",
                        service_id=row_svc or service_id,
                        category=str(obj.get("category") or _infer_category_from_name(summary, "value")),
                        severity=str(obj.get("severity") or "medium"),
                        metric_name=str(obj.get("metric_name") or obj.get("metric") or ""),
                        metric_value=str(obj.get("metric_value") or obj.get("value") or ""),
                        summary=summary,
                        evidence_ref=f"{rel_ref}#{idx}",
                        guard=guard,
                    ))
            elif ext == ".md":
                with open(fp, "r", encoding="utf-8", errors="replace") as f:
                    for idx, raw_ln in enumerate(f, start=1):
                        if idx > 120:
                            break
                        stripped = raw_ln.strip()
                        if stripped.startswith(("- ", "* ")) and len(stripped) > 12:
                            text = stripped[2:].strip()
                            signals.append(_make_signal(
                                source_type="feedback_file",
                                service_id=service_id,
                                category=_infer_category_from_name(text, "value"),
                                severity="medium",
                                summary=text,
                                evidence_ref=f"{rel_ref}#L{idx}",
                                guard=guard,
                            ))
            elif ext == ".log":
                with open(fp, "r", encoding="utf-8", errors="replace") as f:
                    err_lines = [ln for ln in f.read().splitlines() if RE_ERROR_LINE.search(ln)]
                if err_lines:
                    top_sigs = Counter(_normalize_log_line(ln) for ln in err_lines).most_common(5)
                    for sig_txt, cnt in top_sigs:
                        signals.append(_make_signal(
                            source_type="log_file",
                            service_id=service_id,
                            category="reliability",
                            severity="high" if cnt >= 3 else "medium",
                            metric_name="log_error_signature",
                            metric_value=str(cnt),
                            summary=f"Log error ({cnt}x): {sig_txt}",
                            evidence_ref=rel_ref,
                            guard=guard,
                        ))
        except (OSError, json.JSONDecodeError, csv.Error):
            continue

    status = "ok" if scanned_files else "skipped"
    return signals, {"status": status, "files_scanned": scanned_files, "signal_count": len(signals)}


def _collect_local_commands(
    obs_cfg: Dict[str, Any],
    pslc_cfg: Dict[str, Any],
    root: str,
    service_id: str,
    connector_name: str,
    guard: GuardrailsMiddleware,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    cmds: Dict[str, Any] = {}
    for src in ((pslc_cfg.get("context_connectors") or {}).get("local_commands"), obs_cfg.get("local_commands")):
        if isinstance(src, dict):
            cmds.update(src)

    if not cmds:
        return [], {"status": "skipped", "reason": "no local_commands configured"}

    target_keys = [connector_name] if connector_name and connector_name in cmds else list(cmds.keys())[:5]
    backend = get_execution_backend(root)
    signals: List[Dict[str, Any]] = []
    blocked: List[str] = []

    for key in target_keys:
        raw_cmd = str(cmds[key]).replace("{service}", service_id or "").strip()
        if not RE_SAFE_READONLY_CMD.match(raw_cmd):
            blocked.append(key)
            continue
        if os.name == "nt":
            res = backend.execute(raw_cmd, cwd=root, timeout=15, shell=True)
        else:
            res = backend.execute(["sh", "-c", raw_cmd], cwd=root, timeout=15)
        out = guard.redact_text(str(res.get("stdout", "")) + "\n" + str(res.get("stderr", "")))
        lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
        if not lines:
            continue
        err_lines = [ln for ln in lines if RE_ERROR_LINE.search(ln)]
        sample = (err_lines or lines)[0][:180]
        signals.append(_make_signal(
            source_type="local_command",
            service_id=service_id,
            category="reliability" if err_lines else _infer_category_from_name(key, "quality"),
            severity="high" if len(err_lines) >= 3 else "medium",
            metric_name=f"cmd:{key}",
            metric_value=str(len(err_lines) if err_lines else len(lines)),
            summary=f"Command [{key}] ({len(lines)} lines, {len(err_lines)} errors): {sample}",
            evidence_ref=f"cmd://{key}",
            guard=guard,
        ))

    return signals, {"status": "ok", "signal_count": len(signals), "blocked": blocked}


def _collect_internal_ngpowers_signals(
    root: str,
    db_path: Optional[str],
    service_id: str,
    guard: GuardrailsMiddleware,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any], Dict[str, Any]]:
    resolved_db = resolve_db_path(db_path, project_root=root)
    signals: List[Dict[str, Any]] = []
    specs_found: List[str] = []
    services_found: List[str] = []

    for candidate in ("SYSTEM_MAP.md", "service_spec.md", "frontend_spec.md", "docs/product/product_context.md"):
        if os.path.isfile(os.path.join(root, candidate)):
            specs_found.append(candidate)

    services_dir = os.path.join(root, "services")
    if os.path.isdir(services_dir):
        for entry in sorted(os.listdir(services_dir)):
            spec_p = os.path.join(services_dir, entry, "service_spec.md")
            if os.path.isfile(spec_p):
                specs_found.append(f"services/{entry}/service_spec.md")
                services_found.append(entry)

    if os.path.isfile(resolved_db):
        db = StateDB(resolved_db)

        # 1. Open PSLC operational feedback events
        if service_id:
            fb_rows = db.run_query(
                "SELECT event_id, incident_id, service_id, category, summary, generated_delta_path "
                "FROM ops_feedback_events WHERE status = 'open' AND service_id = ? ORDER BY created_at DESC LIMIT 20;",
                (service_id,),
                fetch_all=True,
            ) or []
        else:
            fb_rows = db.run_query(
                "SELECT event_id, incident_id, service_id, category, summary, generated_delta_path "
                "FROM ops_feedback_events WHERE status = 'open' ORDER BY created_at DESC LIMIT 20;",
                fetch_all=True,
            ) or []
        for eid, inc_id, svc, cat, summ, delta_p in fb_rows:
            signals.append(_make_signal(
                source_type="pslc_ops",
                service_id=svc,
                category="reliability",
                severity="high",
                metric_name=f"ops_feedback:{cat}",
                metric_value=inc_id or eid,
                summary=f"PSLC feedback [{inc_id or eid}] on {svc}: {summ or cat}",
                evidence_ref=delta_p or f"ops_feedback:{eid}",
                guard=guard,
            ))

        # 2. Chronic PSLC problems
        if service_id:
            prob_rows = db.run_query(
                "SELECT problem_id, service_id, title, recurrence_count FROM problems "
                "WHERE status != 'resolved' AND service_id = ? ORDER BY recurrence_count DESC LIMIT 10;",
                (service_id,),
                fetch_all=True,
            ) or []
        else:
            prob_rows = db.run_query(
                "SELECT problem_id, service_id, title, recurrence_count FROM problems "
                "WHERE status != 'resolved' ORDER BY recurrence_count DESC LIMIT 10;",
                fetch_all=True,
            ) or []
        for pid, svc, title, rec_cnt in prob_rows:
            signals.append(_make_signal(
                source_type="pslc_ops",
                service_id=svc,
                category="reliability",
                severity="critical" if int(rec_cnt or 1) >= 3 else "high",
                metric_name="chronic_problem_recurrence",
                metric_value=str(rec_cnt or 1),
                summary=f"Chronic PSLC problem [{pid}] ({rec_cnt}x) on {svc}: {title}",
                evidence_ref=f"problem:{pid}",
                guard=guard,
            ))

        # 3. Open PDLC defects & vulnerabilities
        def_rows = db.run_query(
            "SELECT task_id, file_path, description FROM defects WHERE status = 'open' ORDER BY created_at DESC LIMIT 15;",
            fetch_all=True,
        ) or []
        for tid, fp, desc in def_rows:
            signals.append(_make_signal(
                source_type="pdlc_quality",
                service_id=service_id,
                category="quality",
                severity="high",
                metric_name="open_qa_defect",
                metric_value=str(tid or ""),
                summary=f"Open QA defect ({tid}): {desc}",
                evidence_ref=fp or f"task:{tid}",
                guard=guard,
            ))

        vuln_rows = db.run_query(
            "SELECT task_id, severity, file_path, description FROM vulnerabilities WHERE status = 'open' ORDER BY created_at DESC LIMIT 15;",
            fetch_all=True,
        ) or []
        for tid, sev, fp, desc in vuln_rows:
            signals.append(_make_signal(
                source_type="pdlc_quality",
                service_id=service_id,
                category="quality",
                severity=str(sev or "high").lower(),
                metric_name="open_security_vulnerability",
                metric_value=str(tid or ""),
                summary=f"Open Security finding [{sev}] ({tid}): {desc}",
                evidence_ref=fp or f"task:{tid}",
                guard=guard,
            ))

        # 4. Registered services & SLO error budget burn
        svc_rows = db.run_query(
            "SELECT service_id, lifecycle_stage, orr_status FROM service_catalog WHERE lifecycle_stage != 'decommissioned';",
            fetch_all=True,
        ) or []
        for svc_id, stage, orr_st in svc_rows:
            if svc_id not in services_found:
                services_found.append(svc_id)
            if service_id and svc_id != service_id:
                continue
            try:
                from service_lifecycle import get_slo_status
                slo = get_slo_status(svc_id, project_root=root, db_path=resolved_db)
                burn_pct = float(slo.get("burn_pct", 0.0) or 0.0)
                if burn_pct >= 50.0 or slo.get("freeze_recommended"):
                    signals.append(_make_signal(
                        source_type="pslc_ops",
                        service_id=svc_id,
                        category="reliability",
                        severity="critical" if slo.get("freeze_recommended") else "high",
                        metric_name="slo_error_budget_burn_pct",
                        metric_value=str(burn_pct),
                        summary=f"SLO Error Budget burn on {svc_id}: {burn_pct}% (freeze={slo.get('freeze_recommended')})",
                        evidence_ref=f"slo:{svc_id}",
                        guard=guard,
                    ))
            except Exception:
                pass

    inventory = {"specs": sorted(set(specs_found)), "services": sorted(set(services_found))}
    return signals, {"status": "ok", "signal_count": len(signals)}, inventory


def collect_system_signals(
    service_id: str = "",
    sources: Optional[List[str]] = None,
    log_file: str = "",
    connector_name: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Collects compressed, read-only system and product signals across all configured connectors."""
    root = os.path.abspath(project_root or get_project_root())
    obs_cfg = get_observability_config(root) or {}
    pslc_cfg = get_pslc_config(root) or {}
    timeout = int(obs_cfg.get("timeout_seconds", 10) or 10)
    guard = GuardrailsMiddleware(project_root=root)

    enabled_sources = {s.strip().lower() for s in (sources or ["all"]) if s and s.strip()}
    run_all = "all" in enabled_sources

    all_signals: List[Dict[str, Any]] = []
    connector_status: Dict[str, Any] = {}
    inventory: Dict[str, Any] = {"specs": [], "services": []}

    if run_all or "prometheus" in enabled_sources:
        s, st = _query_prometheus(obs_cfg.get("prometheus") or {}, service_id, timeout, guard)
        all_signals.extend(s)
        connector_status["prometheus"] = st

    if run_all or "grafana" in enabled_sources:
        s, st = _query_grafana(obs_cfg.get("grafana") or {}, service_id, timeout, guard)
        all_signals.extend(s)
        connector_status["grafana"] = st

    if run_all or "loki" in enabled_sources:
        s, st = _query_loki(obs_cfg.get("loki") or {}, service_id, timeout, guard)
        all_signals.extend(s)
        connector_status["loki"] = st

    if run_all or "files" in enabled_sources:
        s, st = _collect_local_signal_files(obs_cfg, root, service_id, log_file, guard)
        all_signals.extend(s)
        connector_status["files"] = st

    if run_all or "commands" in enabled_sources or connector_name:
        s, st = _collect_local_commands(obs_cfg, pslc_cfg, root, service_id, connector_name, guard)
        all_signals.extend(s)
        connector_status["commands"] = st

    if run_all or "internal" in enabled_sources:
        s, st, inventory = _collect_internal_ngpowers_signals(root, db_path, service_id, guard)
        all_signals.extend(s)
        connector_status["internal"] = st

    # Deduplicate by raw_hash while preserving order
    deduped: List[Dict[str, Any]] = []
    seen_hashes = set()
    for sig in all_signals:
        h = sig["raw_hash"]
        if h not in seen_hashes:
            seen_hashes.add(h)
            deduped.append(sig)

    mcp_hints: Dict[str, str] = {}
    for k, v in (pslc_cfg.get("context_connectors") or {}).items():
        if k.endswith("_mcp") and isinstance(v, str) and v.strip():
            mcp_hints[k] = v.strip()
    for k, v in (obs_cfg.get("mcp_hints") or {}).items():
        if isinstance(v, str) and v.strip():
            mcp_hints[str(k)] = v.strip()

    by_category = dict(Counter(s["category"] for s in deduped))
    by_source = dict(Counter(s["source_type"] for s in deduped))

    digest_lines = [
        f"[Observe] service={service_id or 'all'} total_signals={len(deduped)} by_source={by_source} by_category={by_category}"
    ]
    for s in deduped[:25]:
        digest_lines.append(
            f"  - [{s['signal_id']}] ({s['source_type']}/{s['category']}/{s['severity']}) {s['summary']} [{s['evidence_ref']}]"
        )

    return {
        "service_id": service_id or "all",
        "collected_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "total_signals": len(deduped),
        "by_category": by_category,
        "by_source": by_source,
        "connector_status": connector_status,
        "as_is_inventory": inventory,
        "mcp_connector_hints": mcp_hints,
        "signals": deduped,
        "digest_lines": digest_lines[:40],
    }


def persist_signals(
    signals: List[Dict[str, Any]],
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Idempotently stores normalized signals in state.db -> product_signals."""
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))
    inserted = 0
    existing = 0

    for sig in signals:
        row = db.run_query(
            "SELECT signal_id FROM product_signals WHERE raw_hash = ?;",
            (sig["raw_hash"],),
            fetch_all=False,
        )
        if row:
            existing += 1
            continue
        db.run_query(
            """
            INSERT INTO product_signals (
                signal_id, source_type, service_id, category, severity,
                metric_name, metric_value, summary, evidence_ref, raw_hash, status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open');
            """,
            (
                sig["signal_id"],
                sig["source_type"],
                sig.get("service_id", ""),
                sig.get("category", "value"),
                sig.get("severity", "medium"),
                sig.get("metric_name", ""),
                str(sig.get("metric_value", "")),
                sig["summary"],
                sig.get("evidence_ref", ""),
                sig["raw_hash"],
            ),
            commit=True,
        )
        inserted += 1

    return {"inserted": inserted, "existing": existing, "total_processed": len(signals)}


def detect_observability_hints(project_root: Optional[str] = None) -> Dict[str, Any]:
    """Zero-touch scan detecting local/compose Prometheus, Grafana, Loki hints and product/signal paths."""
    root = os.path.abspath(project_root or get_project_root())
    obs_cfg = get_observability_config(root) or {}
    hints: Dict[str, Any] = {
        "prometheus": {"detected": False, "url_hint": ""},
        "grafana": {"detected": False, "url_hint": ""},
        "loki": {"detected": False, "url_hint": ""},
        "signals_dir_exists": os.path.isdir(os.path.join(root, str(obs_cfg.get("signals_dir") or "docs/signals"))),
        "evidence_files": [],
    }
    skip_dirs = {".git", "node_modules", "vendor", "target", "dist", "build", ".venv", "__pycache__", ".ngpowers"}
    url_patterns = {
        "prometheus": (re.compile(r"prometheus|victoriametrics", re.IGNORECASE), re.compile(r"https?://[^\s'\"`]+(?:9090|8428|prometheus)[^\s'\"`]*", re.IGNORECASE), "http://localhost:9090"),
        "grafana": (re.compile(r"\bgrafana\b", re.IGNORECASE), re.compile(r"https?://[^\s'\"`]+(?:3000|grafana)[^\s'\"`]*", re.IGNORECASE), "http://localhost:3000"),
        "loki": (re.compile(r"\bloki\b", re.IGNORECASE), re.compile(r"https?://[^\s'\"`]+(?:3100|loki)[^\s'\"`]*", re.IGNORECASE), "http://localhost:3100"),
    }

    for dirpath, dirnames, filenames in os.walk(root):
        rel = os.path.relpath(dirpath, root).replace("\\", "/") if dirpath != root else "."
        depth = 0 if rel == "." else rel.count("/") + 1
        dirnames[:] = [d for d in dirnames if d not in skip_dirs and not d.startswith(".")]
        if depth > 3:
            dirnames[:] = []
            continue
        for fn in sorted(filenames):
            low = fn.lower()
            if not (
                low.startswith(("docker-compose", "compose.", "prometheus", "grafana", "loki", ".env"))
                or low.endswith((".yml", ".yaml", ".env.example"))
            ):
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


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Read-Only Observability & Signal Collector")
    parser.add_argument("--service", default="", help="Optional target service ID")
    parser.add_argument(
        "--source",
        action="append",
        choices=["all", "prometheus", "grafana", "loki", "files", "commands", "internal"],
        help="Signal sources to query (repeatable, default: all)",
    )
    parser.add_argument("--log-file", default="", help="Optional extra local log file to analyze")
    parser.add_argument("--connector", default="", help="Optional named local_commands connector")
    parser.add_argument("--persist", action="store_true", help="Persist collected signals into state.db")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    res = collect_system_signals(
        service_id=args.service,
        sources=args.source or ["all"],
        log_file=args.log_file,
        connector_name=args.connector,
    )
    if args.persist:
        res["persistence"] = persist_signals(res["signals"])

    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        for ln in res["digest_lines"]:
            print(ln)
        if args.persist:
            p = res["persistence"]
            print(f"  Persisted: inserted={p['inserted']} existing={p['existing']}")


if __name__ == "__main__":
    main()

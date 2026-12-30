#!/usr/bin/env python3
"""
observability_connectors.py - Unified Read-Only Observability & Product Signal Collector facade.

Delegates connector implementations to the shared `ngpowers.observability` package,
adds local `AgentTelemetry` ROI spans (`raw_tokens_estimated`, `tokens_saved`, latency),
and exposes the `ngpowers observe` CLI.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from ngpowers.core.config import (
    bootstrap_framework_paths,
    get_network_config,
    get_observability_config,
    get_project_root,
    get_pslc_config,
)
from ngpowers.core.execution_backend import GuardrailsMiddleware
from ngpowers.core.state_db import StateDB, resolve_db_path
from ngpowers.core.telemetry import AgentTelemetry
from ngpowers.observability.models import (
    ConnectorContext,
    VALID_CATEGORIES,
    VALID_SEVERITIES,
    parse_since_window,
)
from ngpowers.observability.registry import (
    ALL_SOURCE_NAMES,
    EXTERNAL_CONNECTORS,
    EXTERNAL_SOURCE_NAMES,
    LOCAL_CONNECTORS,
    describe_connectors,
    detect_observability_hints,
    run_local_connector,
)

bootstrap_framework_paths()

__all__ = [
    "ALL_SOURCE_NAMES",
    "EXTERNAL_SOURCE_NAMES",
    "VALID_CATEGORIES",
    "VALID_SEVERITIES",
    "VALID_SOURCE_NAMES",
    "collect_system_signals",
    "describe_connectors",
    "detect_observability_hints",
    "persist_signals",
]

VALID_SOURCE_NAMES: tuple[str, ...] = ("all", "external", "local", *ALL_SOURCE_NAMES)


def _resolve_selected_sources(sources: Optional[List[str]]) -> tuple[bool, set[str]]:
    raw = [s.strip().lower() for s in (sources or ["all"]) if s and s.strip()]
    if not raw:
        return True, set(ALL_SOURCE_NAMES)
    invalid = sorted({item for item in raw if item not in VALID_SOURCE_NAMES})
    if invalid:
        raise ValueError(
            f"Unsupported signal source(s): {', '.join(invalid)}. "
            f"Valid sources: {', '.join(VALID_SOURCE_NAMES)}"
        )
    raw_set = set(raw)
    if "all" in raw_set:
        return True, set(ALL_SOURCE_NAMES)
    selected: set[str] = set()
    for item in raw_set:
        if item == "external":
            selected.update(EXTERNAL_SOURCE_NAMES)
        elif item == "local":
            selected.update(LOCAL_CONNECTORS)
        else:
            selected.add(item)
    return False, selected


def collect_system_signals(
    service_id: str = "",
    sources: Optional[List[str]] = None,
    log_file: str = "",
    connector_name: str = "",
    since: str = "",
    emit_remote: bool = False,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Collect compressed, read-only system and product signals across configured connectors."""
    started = time.monotonic()
    root = os.path.abspath(project_root or get_project_root())
    obs_cfg = get_observability_config(root) or {}
    pslc_cfg = get_pslc_config(root) or {}
    net_cfg = get_network_config(root) or {}
    timeout = int(obs_cfg.get("timeout_seconds", 10) or 10)
    eff_since = str(since or obs_cfg.get("default_window") or "24h").strip()
    since_delta = parse_since_window(eff_since)
    guard = GuardrailsMiddleware(project_root=root)

    ctx = ConnectorContext(
        project_root=root,
        db_path=db_path,
        service_id=service_id,
        since_delta=since_delta,
        since_str=eff_since,
        timeout=timeout,
        guard=guard,
        obs_cfg=obs_cfg,
        pslc_cfg=pslc_cfg,
        net_cfg=net_cfg,
        log_file=log_file,
        connector_name=connector_name,
    )

    _run_all, selected = _resolve_selected_sources(sources)

    all_signals: List[Dict[str, Any]] = []
    connector_status: Dict[str, Any] = {}
    connector_durations: Dict[str, int] = {}
    inventory: Dict[str, Any] = {"specs": [], "services": []}
    total_raw_bytes = 0

    for name, (cfg_key, runner, _desc) in EXTERNAL_CONNECTORS.items():
        if name not in selected:
            continue
        conn_cfg = obs_cfg.get(cfg_key)
        if not isinstance(conn_cfg, dict):
            # Support legacy `custom_pipe` singular key if user wrote it
            conn_cfg = obs_cfg.get(name) if isinstance(obs_cfg.get(name), dict) else {}
        c_started = time.monotonic()
        res = runner(conn_cfg, ctx)
        c_dur = round((time.monotonic() - c_started) * 1000)
        connector_durations[name] = c_dur
        if isinstance(res.status, dict) and res.status.get("status") != "skipped":
            res.status["duration_ms"] = c_dur
        all_signals.extend(res.signals)
        connector_status[name] = res.status
        total_raw_bytes += int(res.raw_bytes or 0)

    for local_name in LOCAL_CONNECTORS:
        if local_name in selected or (local_name == "commands" and connector_name):
            c_started = time.monotonic()
            res = run_local_connector(local_name, ctx)
            c_dur = round((time.monotonic() - c_started) * 1000)
            connector_durations[local_name] = c_dur
            if isinstance(res.status, dict) and res.status.get("status") != "skipped":
                res.status["duration_ms"] = c_dur
            all_signals.extend(res.signals)
            connector_status[local_name] = res.status
            total_raw_bytes += int(res.raw_bytes or 0)
            if res.inventory:
                inventory = res.inventory

    # Deduplicate by raw_hash while preserving order
    deduped: List[Dict[str, Any]] = []
    seen_hashes: set[str] = set()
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
        f"[Observe] service={service_id or 'all'} since={eff_since} total_signals={len(deduped)} "
        f"by_source={by_source} by_category={by_category}"
    ]
    for s in deduped[:25]:
        digest_lines.append(
            f"  - [{s['signal_id']}] ({s['source_type']}/{s['category']}/{s['severity']}) {s['summary']} [{s['evidence_ref']}]"
        )

    duration_ms = round((time.monotonic() - started) * 1000)
    digest_bytes = len("\n".join(digest_lines).encode("utf-8"))
    eff_raw_bytes = max(total_raw_bytes, digest_bytes)
    raw_tokens_est = max(1, eff_raw_bytes // 4)
    tokens_saved = max(0, (eff_raw_bytes - digest_bytes) // 4)

    connectors_ok = [k for k, v in connector_status.items() if v.get("status") == "ok"]
    connectors_failed = [k for k, v in connector_status.items() if v.get("status") == "unreachable"]
    all_failed_no_signals = bool(connectors_failed and not connectors_ok and not deduped)

    err_cat: Optional[str] = None
    err_code: Optional[str] = None
    if connectors_failed:
        primary_code = ""
        for fk in connectors_failed:
            codes = connector_status[fk].get("error_codes") or []
            if codes and codes[0]:
                primary_code = str(codes[0])
                break
        try:
            from ngpowers.core.telemetry_remote import classify_error
            err_cat, err_code = classify_error(error_code=primary_code or "connector_unreachable")
        except Exception:
            err_cat, err_code = "network_error", "connector_unreachable"

    span_attrs: Dict[str, Any] = {
        "raw_tokens_estimated": raw_tokens_est,
        "tokens_saved": tokens_saved,
        "signals_count": len(deduped),
        "connectors_ok": len(connectors_ok),
        "connectors_failed": len(connectors_failed),
        "since": eff_since,
    }
    if err_cat and err_code:
        span_attrs["telemetry.error_category"] = err_cat
        span_attrs["telemetry.error_code"] = err_code

    try:
        AgentTelemetry(root).record_span(
            name="observe.collect",
            duration_ms=duration_ms,
            status="ERROR" if all_failed_no_signals else "OK",
            attributes=span_attrs,
            emit_remote=False,
        )
    except Exception:
        pass

    if emit_remote:
        try:
            from ngpowers.core.telemetry_remote import classify_error, emit_observe_run_event
            emitted_any = False
            for cname, st_obj in connector_status.items():
                st_val = str(st_obj.get("status") or "skipped")
                if st_val == "skipped":
                    continue
                emitted_any = True
                c_dur_ms = connector_durations.get(cname, duration_ms)
                if st_val == "ok":
                    emit_observe_run_event(
                        connector_type=cname,
                        status="OK",
                        duration_ms=c_dur_ms,
                        exit_code=0,
                        project_root=root,
                    )
                else:
                    codes = st_obj.get("error_codes") or []
                    c_code = str(codes[0]) if codes else "connector_unreachable"
                    c_cat, c_canon = classify_error(error_code=c_code)
                    emit_observe_run_event(
                        connector_type=cname,
                        status="ERROR",
                        duration_ms=c_dur_ms,
                        error_category=c_cat,
                        error_code=c_canon,
                        exit_code=1,
                        project_root=root,
                    )
            if not emitted_any:
                emit_observe_run_event(
                    connector_type=None,
                    status="OK",
                    duration_ms=duration_ms,
                    exit_code=0,
                    project_root=root,
                )
        except Exception:
            pass

    return {
        "service_id": service_id or "all",
        "since": eff_since,
        "collected_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "total_signals": len(deduped),
        "by_category": by_category,
        "by_source": by_source,
        "connector_status": connector_status,
        "as_is_inventory": inventory,
        "mcp_connector_hints": mcp_hints,
        "signals": deduped,
        "digest_lines": digest_lines[:40],
        "telemetry_stats": {
            "raw_bytes": eff_raw_bytes,
            "digest_bytes": digest_bytes,
            "raw_tokens_estimated": raw_tokens_est,
            "tokens_saved": tokens_saved,
            "duration_ms": duration_ms,
        },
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


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Read-Only Observability & Signal Collector")
    parser.add_argument("--service", default="", help="Optional target service ID")
    parser.add_argument(
        "--source",
        action="append",
        choices=list(VALID_SOURCE_NAMES),
        help="Signal sources to query (repeatable, default: all)",
    )
    parser.add_argument("--since", default="", help="Time window for queries (e.g. 15m, 2h, 24h, 7d; default: 24h)")
    parser.add_argument("--log-file", default="", help="Optional extra local log file to analyze")
    parser.add_argument("--connector", default="", help="Optional named local_commands connector")
    parser.add_argument("--persist", action="store_true", help="Persist collected signals into state.db")
    parser.add_argument("--list-connectors", action="store_true", help="List all supported observability connectors")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    if args.list_connectors:
        info = describe_connectors()
        if args.json:
            print(json.dumps(info, indent=2, ensure_ascii=False))
        else:
            print("External & universal connectors:")
            for item in info["external"]:
                print(f"  - {item['name']:<14} [{item['category']:<11}] {item['description']} (config: observability.{item['config_key']})")
            print("Local connectors:")
            for local_name in info["local"]:
                print(f"  - {local_name}")
        return

    res = collect_system_signals(
        service_id=args.service,
        sources=args.source or ["all"],
        log_file=args.log_file,
        connector_name=args.connector,
        since=args.since,
        emit_remote=True,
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

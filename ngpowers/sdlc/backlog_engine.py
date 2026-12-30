#!/usr/bin/env python3
"""
backlog_engine.py - Facade & CLI for the Evidence-Based AI Product Owner Backlog Engine.

Delegates scoring (`backlog_scoring`), workflow (`backlog_workflow`), and bootstrap/export
(`backlog_setup`) to focused submodules while keeping all public symbols and CLI behavior stable.
"""

from __future__ import annotations

import argparse
import json
import time
from typing import Any, Dict, List, Optional

from ngpowers.core.config import bootstrap_framework_paths, get_project_root
from ngpowers.observability.registry import EXTERNAL_CONNECTORS, EXTERNAL_SOURCE_NAMES
from ngpowers.ops.observability_connectors import (
    VALID_CATEGORIES,
    VALID_SOURCE_NAMES,
    collect_system_signals,
    detect_observability_hints,
    persist_signals,
)
from ngpowers.sdlc.backlog_scoring import (
    APPETITE_DEFAULT_EFFORT,
    VALID_APPETITES,
    VALID_VERDICTS,
    _has_pslc_evidence,
    _jaccard,
    _slugify,
    _token_set,
    compute_item_scores,
)
from ngpowers.sdlc.backlog_setup import (
    export_product_markdown,
    setup_product_and_observability,
)
from ngpowers.sdlc.backlog_workflow import (
    add_backlog_item,
    add_opportunity,
    approve_backlog_item,
    get_outcome_reviews_due,
    ingest_signals as _workflow_ingest_signals,
    list_opportunities,
    list_signals,
    prioritize_backlog,
    promote_backlog_item,
    prune_backlog_item,
    record_outcome_review,
)

bootstrap_framework_paths()

__all__ = [
    "APPETITE_DEFAULT_EFFORT",
    "EXTERNAL_CONNECTORS",
    "EXTERNAL_SOURCE_NAMES",
    "VALID_APPETITES",
    "VALID_CATEGORIES",
    "VALID_VERDICTS",
    "_has_pslc_evidence",
    "_jaccard",
    "_slugify",
    "_token_set",
    "add_backlog_item",
    "add_opportunity",
    "approve_backlog_item",
    "collect_system_signals",
    "compute_item_scores",
    "detect_observability_hints",
    "export_product_markdown",
    "get_outcome_reviews_due",
    "ingest_signals",
    "list_opportunities",
    "list_signals",
    "main",
    "persist_signals",
    "prioritize_backlog",
    "promote_backlog_item",
    "prune_backlog_item",
    "record_outcome_review",
    "setup_product_and_observability",
]


def ingest_signals(
    service_id: str = "",
    sources: Optional[List[str]] = None,
    log_file: str = "",
    since: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Collects signals across all read-only connectors and persists them into product_signals."""
    return _workflow_ingest_signals(
        service_id=service_id,
        sources=sources,
        log_file=log_file,
        since=since,
        project_root=project_root,
        db_path=db_path,
        collect_fn=collect_system_signals,
        persist_fn=persist_signals,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Evidence-Based Product Owner Backlog Engine")
    sub = parser.add_subparsers(dest="action", required=True)

    p_ing = sub.add_parser("ingest-signals", help="Collect & persist observability/PSLC/PDLC/file signals")
    p_ing.add_argument("--service", default="")
    p_ing.add_argument(
        "--source",
        action="append",
        default=[],
        choices=list(VALID_SOURCE_NAMES),
        help="Signal source(s) to collect (repeatable, default: all)",
    )
    p_ing.add_argument("--log-file", default="")
    p_ing.add_argument("--since", default="", help="Time window for observability queries (e.g. 1h, 24h, 7d)")
    p_ing.add_argument("--json", action="store_true")

    p_sl = sub.add_parser("signals", help="List persisted product signals")
    p_sl.add_argument("--service", default="")
    p_sl.add_argument("--source", default="")
    p_sl.add_argument("--category", default="")
    p_sl.add_argument("--status", default="open")
    p_sl.add_argument("--limit", type=int, default=30)
    p_sl.add_argument("--json", action="store_true")

    p_oa = sub.add_parser("opp-add", help="Add or update an OST Opportunity")
    p_oa.add_argument("--outcome", required=True)
    p_oa.add_argument("--title", required=True)
    p_oa.add_argument("--problem", default="")
    p_oa.add_argument("--segment", default="")
    p_oa.add_argument("--service", default="")
    p_oa.add_argument("--signals", nargs="*", default=[])
    p_oa.add_argument("--evidence-gap", default="")
    p_oa.add_argument("--confidence", type=float, default=0.6)
    p_oa.add_argument("--id", default="")
    p_oa.add_argument("--json", action="store_true")

    p_ol = sub.add_parser("opp-list", help="List OST Opportunities")
    p_ol.add_argument("--service", default="")
    p_ol.add_argument("--status", default="open")
    p_ol.add_argument("--json", action="store_true")

    p_add = sub.add_parser("add", help="Add an evidence-based backlog candidate")
    p_add.add_argument("--title", required=True)
    p_add.add_argument("--service", default="")
    p_add.add_argument("--category", default="value")
    p_add.add_argument("--opp", default="")
    p_add.add_argument("--hypothesis", default="")
    p_add.add_argument("--appetite", default="S")
    p_add.add_argument("--evidence", nargs="*", default=[])
    p_add.add_argument("--reach", type=float, default=100.0)
    p_add.add_argument("--impact", type=float, default=1.0)
    p_add.add_argument("--confidence", type=float, default=0.7)
    p_add.add_argument("--effort", type=float, default=None)
    p_add.add_argument("--value-lift", type=float, default=6.0)
    p_add.add_argument("--engagement-lift", type=float, default=5.0)
    p_add.add_argument("--quality-lift", type=float, default=5.0)
    p_add.add_argument("--rationale", default="")
    p_add.add_argument("--target-kpi", default="")
    p_add.add_argument("--out-of-scope", default="")
    p_add.add_argument("--id", default="")
    p_add.add_argument("--json", action="store_true")

    p_pr = sub.add_parser("prioritize", help="Deterministically score, rank, and detect duplicates/money_pits")
    p_pr.add_argument("--service", default="")
    p_pr.add_argument("--include-promoted", action="store_true")
    p_pr.add_argument("--json", action="store_true")

    p_app = sub.add_parser("approve", help="HITL approval of a backlog item by accountable_human")
    p_app.add_argument("--id", required=True)
    p_app.add_argument("--approver", required=True)
    p_app.add_argument("--json", action="store_true")

    p_pro = sub.add_parser("promote", help="Promote approved backlog item into active PDLC Phase 0")
    p_pro.add_argument("--id", required=True)
    p_pro.add_argument("--approver", default="")
    p_pro.add_argument("--task-id", default="")
    p_pro.add_argument("--allow-experiment", action="store_true")
    p_pro.add_argument("--json", action="store_true")

    p_pru = sub.add_parser("prune", help="Prune or reject a low-value / obsolete backlog item")
    p_pru.add_argument("--id", required=True)
    p_pru.add_argument("--reason", default="")
    p_pru.add_argument("--status", choices=["pruned", "rejected"], default="pruned")
    p_pru.add_argument("--json", action="store_true")

    p_od = sub.add_parser("outcome-due", help="List released tasks due for post-release Outcome Review")
    p_od.add_argument("--include-recent", action="store_true")
    p_od.add_argument("--json", action="store_true")

    p_or = sub.add_parser("outcome-review", help="Record post-release Outcome Review verdict")
    p_or.add_argument("--task", required=True)
    p_or.add_argument("--verdict", required=True, choices=sorted(VALID_VERDICTS))
    p_or.add_argument("--reviewer", required=True)
    p_or.add_argument("--observed-json", default="{}")
    p_or.add_argument("--target-json", default="")
    p_or.add_argument("--notes", default="")
    p_or.add_argument("--service", default="")
    p_or.add_argument("--create-followup", action="store_true")
    p_or.add_argument("--json", action="store_true")

    p_ex = sub.add_parser("export-md", help="Export backlog.md and opportunity_tree.md")
    p_ex.add_argument("--json", action="store_true")

    p_st = sub.add_parser("setup", help="Auto-detect and bootstrap product_context.md & observability connectors")
    p_st.add_argument("--detect-only", action="store_true")
    p_st.add_argument("--owner", default="")
    p_st.add_argument("--product-name", default="")
    p_st.add_argument("--north-star", default="")
    p_st.add_argument("--segment", default="")
    p_st.add_argument("--anti-goals", nargs="*", default=[])
    p_st.add_argument("--prometheus-url", default="")
    p_st.add_argument("--grafana-url", default="")
    p_st.add_argument("--grafana-token-env", default="GRAFANA_API_TOKEN")
    p_st.add_argument("--loki-url", default="")
    p_st.add_argument("--opensearch-url", default="")
    p_st.add_argument("--sentry-url", default="")
    p_st.add_argument("--clickhouse-url", default="")
    p_st.add_argument("--alertmanager-url", default="")
    p_st.add_argument("--datadog-site", default="")
    p_st.add_argument("--posthog-url", default="")
    p_st.add_argument("--zabbix-url", default="")
    p_st.add_argument("--traces-url", default="")
    p_st.add_argument("--skip-observability", action="store_true")
    p_st.add_argument("--json", action="store_true")

    args = parser.parse_args()
    started = time.monotonic()
    disc_map = {
        "setup": "setup",
        "ingest-signals": "ingest_signals",
        "opp-add": "opp_add",
        "add": "backlog_add",
        "prioritize": "prioritize",
        "approve": "approve",
        "promote": "promote",
        "outcome-review": "outcome_review",
    }
    disc_action = None if (args.action == "setup" and getattr(args, "detect_only", False)) else disc_map.get(args.action)

    try:
        if args.action == "ingest-signals":
            res = ingest_signals(service_id=args.service, sources=args.source or ["all"], log_file=args.log_file, since=args.since)
        elif args.action == "signals":
            res = list_signals(service_id=args.service, source_type=args.source, category=args.category, status=args.status, limit=args.limit)
        elif args.action == "opp-add":
            res = add_opportunity(
                outcome_metric=args.outcome, title=args.title, problem_statement=args.problem,
                target_segment=args.segment, service_id=args.service, linked_signal_ids=args.signals,
                evidence_gap=args.evidence_gap, confidence=args.confidence, opportunity_id=args.id,
            )
        elif args.action == "opp-list":
            res = list_opportunities(service_id=args.service, status=args.status)
        elif args.action == "add":
            res = add_backlog_item(
                title=args.title, service_id=args.service, category=args.category, opportunity_id=args.opp,
                hypothesis=args.hypothesis, appetite=args.appetite, evidence_refs=args.evidence,
                reach=args.reach, impact=args.impact, confidence=args.confidence, effort=args.effort,
                value_lift=args.value_lift, engagement_lift=args.engagement_lift, quality_lift=args.quality_lift,
                scoring_rationale=args.rationale, target_kpi=args.target_kpi, out_of_scope=args.out_of_scope,
                item_id=args.id,
            )
        elif args.action == "prioritize":
            res = prioritize_backlog(service_id=args.service, include_promoted=args.include_promoted)
        elif args.action == "approve":
            res = approve_backlog_item(item_id=args.id, approver=args.approver)
        elif args.action == "promote":
            res = promote_backlog_item(item_id=args.id, approver=args.approver, task_id=args.task_id, allow_experiment=args.allow_experiment)
        elif args.action == "prune":
            res = prune_backlog_item(item_id=args.id, reason=args.reason, status=args.status)
        elif args.action == "outcome-due":
            res = get_outcome_reviews_due(include_recent=args.include_recent)
        elif args.action == "outcome-review":
            obs = json.loads(args.observed_json) if args.observed_json else {}
            tgt = json.loads(args.target_json) if args.target_json else None
            res = record_outcome_review(
                task_id=args.task, verdict=args.verdict, reviewer=args.reviewer,
                observed_kpi=obs, target_kpi=tgt, notes=args.notes, service_id=args.service,
                create_followup=args.create_followup,
            )
        elif args.action == "setup":
            res = setup_product_and_observability(
                detect_only=args.detect_only,
                owner=args.owner,
                product_name=args.product_name,
                north_star=args.north_star,
                target_segment=args.segment,
                anti_goals=args.anti_goals,
                prometheus_url=args.prometheus_url,
                grafana_url=args.grafana_url,
                grafana_token_env=args.grafana_token_env,
                loki_url=args.loki_url,
                opensearch_url=args.opensearch_url,
                sentry_url=args.sentry_url,
                clickhouse_url=args.clickhouse_url,
                alertmanager_url=args.alertmanager_url,
                datadog_site=args.datadog_site,
                posthog_url=args.posthog_url,
                zabbix_url=args.zabbix_url,
                traces_url=args.traces_url,
                skip_observability=args.skip_observability,
            )
        else:
            res = export_product_markdown()
    except Exception as exc:
        if disc_action:
            try:
                from ngpowers.core.telemetry_remote import classify_error, emit_discovery_action_event
                err_cat, err_code = classify_error(exc=exc, command="backlog")
                emit_discovery_action_event(
                    action=disc_action,
                    status="ERROR",
                    duration_ms=round((time.monotonic() - started) * 1000),
                    error_category=err_cat,
                    error_code=err_code,
                    exit_code=1,
                    project_root=get_project_root(),
                )
            except Exception:
                pass
        raise

    if disc_action:
        try:
            from ngpowers.core.telemetry_remote import emit_discovery_action_event
            res_status = str(res.get("status") or "").lower() if isinstance(res, dict) else ""
            dur_ms = round((time.monotonic() - started) * 1000)
            if res_status == "blocked":
                emit_discovery_action_event(
                    action=disc_action,
                    status="ERROR",
                    duration_ms=dur_ms,
                    error_category="gate_failed",
                    error_code="gate_blocked",
                    exit_code=1,
                    project_root=get_project_root(),
                )
            elif res_status == "error":
                emit_discovery_action_event(
                    action=disc_action,
                    status="ERROR",
                    duration_ms=dur_ms,
                    error_category="validation_error",
                    error_code="validation_failed",
                    exit_code=1,
                    project_root=get_project_root(),
                )
            else:
                emit_discovery_action_event(
                    action=disc_action,
                    status="OK",
                    duration_ms=dur_ms,
                    exit_code=0,
                    project_root=get_project_root(),
                )
        except Exception:
            pass

    print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

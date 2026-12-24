#!/usr/bin/env python3
"""
service_lifecycle.py - Thin stable facade & CLI for Day 0 & Day N Service Lifecycle Manager.
Delegates persistence to service_catalog_repo and gates/analytics to service_governance.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict

from ngpowers.core.config import bootstrap_framework_paths
from ngpowers.ops.service_catalog_repo import (
    ALLOWED_STAGE_TRANSITIONS,
    LIFECYCLE_STAGES,
    SERVICE_TIERS,
    SEVERITY_BUDGET_MINUTES,
    _load_passport_min_bus_factor,
    _load_service_row,
    _utc_now,
    _validate_doc_ref,
    build_dependency_graph,
    list_services,
    load_passport_min_bus_factor,
    sync_all_service_passports,
    sync_service_passport,
    transition_stage,
    upsert_service,
    validate_doc_ref,
)
from ngpowers.ops.service_governance import (
    _resolve_min_bus_factor,
    compute_slo_error_budget,
    decommission_service,
    deprecate_service,
    evaluate_orr,
)

bootstrap_framework_paths()

__all__ = [
    "ALLOWED_STAGE_TRANSITIONS",
    "LIFECYCLE_STAGES",
    "SERVICE_TIERS",
    "SEVERITY_BUDGET_MINUTES",
    "_load_passport_min_bus_factor",
    "_load_service_row",
    "_resolve_min_bus_factor",
    "_utc_now",
    "_validate_doc_ref",
    "build_dependency_graph",
    "compute_slo_error_budget",
    "decommission_service",
    "deprecate_service",
    "evaluate_orr",
    "list_services",
    "load_passport_min_bus_factor",
    "main",
    "sync_all_service_passports",
    "sync_service_passport",
    "transition_stage",
    "upsert_service",
    "validate_doc_ref",
]


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Day 0 & Day N Service Lifecycle Manager")
    parser.add_argument(
        "action",
        choices=["init", "sync", "orr", "graph", "slo-status", "transition", "deprecate", "decommission", "list"],
    )
    parser.add_argument("--service", default="", help="Service ID")
    parser.add_argument("--file", default="", help="Path to YAML service passport (for sync)")
    parser.add_argument("--owner", default=None, help="Accountable owner (pass '' to clear)")
    parser.add_argument("--tier", default="tier2_standard", choices=list(SERVICE_TIERS))
    parser.add_argument("--criticality", default="medium")
    parser.add_argument("--stage", default="incubating", choices=list(LIFECYCLE_STAGES))
    parser.add_argument("--rollback", default=None, help="Rollback plan ref (pass '' to clear)")
    parser.add_argument("--protected", nargs="*", default=[], help="Protected processes")
    parser.add_argument("--runbooks", nargs="*", default=[], help="Linked runbook IDs")
    parser.add_argument("--upstream", nargs="*", default=[], help="Upstream dependencies")
    parser.add_argument("--downstream", nargs="*", default=[], help="Downstream consumers")
    parser.add_argument("--health-endpoint", default="", help="Healthcheck endpoint")
    parser.add_argument("--alerts-ref", default="", help="Alerting config reference")
    parser.add_argument("--sunset-plan", default=None, help="Day N sunset plan reference")
    parser.add_argument("--strict", action="store_true", help="Strict ORR gate")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    res: Dict[str, Any]
    if args.action == "list":
        res = list_services()
    elif args.action == "sync":
        if args.file:
            res = sync_service_passport(args.file)
        else:
            res = sync_all_service_passports()
    elif args.action == "init":
        if not args.service:
            parser.error("init requires --service")
        obs: Dict[str, Any] = {}
        if args.health_endpoint:
            obs["health_endpoint"] = args.health_endpoint
        if args.alerts_ref:
            obs["alerts_ref"] = args.alerts_ref
        res = upsert_service(
            service_id=args.service,
            owner=args.owner,
            tier=args.tier,
            criticality=args.criticality,
            lifecycle_stage=args.stage,
            upstream_deps=args.upstream,
            downstream_consumers=args.downstream,
            protected_processes=args.protected,
            runbook_refs=args.runbooks,
            rollback_plan_ref=args.rollback,
            observability=obs,
            sunset_plan_ref=args.sunset_plan,
        )
    elif args.action == "orr":
        if not args.service:
            parser.error("orr requires --service")
        res = evaluate_orr(args.service, strict=args.strict)
    elif args.action == "graph":
        res = build_dependency_graph(args.service)
    elif args.action == "slo-status":
        if not args.service:
            parser.error("slo-status requires --service")
        res = compute_slo_error_budget(args.service)
    elif args.action == "transition":
        if not args.service:
            parser.error("transition requires --service and --stage")
        res = transition_stage(args.service, args.stage)
    elif args.action == "deprecate":
        if not args.service:
            parser.error("deprecate requires --service and --sunset-plan")
        res = deprecate_service(args.service, args.sunset_plan or "")
    else:
        if not args.service:
            parser.error("decommission requires --service")
        res = decommission_service(args.service)

    print(json.dumps(res, indent=2, ensure_ascii=False))
    if isinstance(res, dict) and (
        res.get("status") in ("error", "BLOCKED_DECOMMISSION") or res.get("passed") is False
    ):
        sys.exit(1)


if __name__ == "__main__":
    main()

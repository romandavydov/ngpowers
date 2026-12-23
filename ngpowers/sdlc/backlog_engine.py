#!/usr/bin/env python3
"""
backlog_engine.py - Evidence-Based AI Product Owner Backlog, OST & Outcome Review Engine.
Implements 2026 Continuous Product Discovery best practices without third-party dependencies:
- Multi-source signal ingestion (Observability + AI-PSLC + PDLC + local feedback dumps)
- Opportunity Solution Tree (OST) management
- Evidence-First Gate (POL-PROD-001: enforced in standard/strict, advisory in lite)
- Deterministic RICE / WSJF / Multi-Axis Value+Engagement+Quality scoring & quadrant pruning
- HITL approval & promotion into active PDLC (`docs/active/<TASK-ID>_<slug>/purpose.md` + `state.db`)
- Post-Release Outcome Review (`outcome_verified | iterate | sunset | inconclusive`)
"""

import argparse
import json
import os
import re
import sys
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from ngpowers.core.config import (
    bootstrap_framework_paths,
    ensure_within_root,
    get_docs_path,
    get_observability_config,
    get_product_config,
    get_project_root,
    load_config,
    load_profile,
    resolve_config_path,
    validate_safe_identifier,
)
from ngpowers.observability.registry import EXTERNAL_CONNECTORS, EXTERNAL_SOURCE_NAMES
from ngpowers.ops.observability_connectors import VALID_CATEGORIES, collect_system_signals, detect_observability_hints, persist_signals
from ngpowers.core.policy_engine import append_audit_event
from ngpowers.core.state_db import StateDB, resolve_db_path

bootstrap_framework_paths()

VALID_APPETITES = {"XS", "S", "M", "L"}
APPETITE_DEFAULT_EFFORT = {"XS": 0.5, "S": 1.0, "M": 3.0, "L": 6.0}
VALID_VERDICTS = {"outcome_verified", "iterate", "sunset", "inconclusive"}


def _slugify(text: str, max_words: int = 4) -> str:
    tokens = re.findall(r"[a-zA-Z0-9]+", (text or "").lower())
    if not tokens:
        return "product_item"
    return "_".join(tokens[:max_words])[:40]


def _token_set(text: str) -> set:
    return {w for w in re.findall(r"[a-zA-Zа-яА-ЯёЁ0-9]{3,}", (text or "").lower())}


from ngpowers.core.utils import parse_iso_dt as _parse_iso_dt


def _jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / float(len(a | b))


def compute_item_scores(
    reach: float,
    impact: float,
    confidence: float,
    effort: float,
    value_lift: float,
    engagement_lift: float,
    quality_lift: float,
    category: str,
    appetite: str,
    unvalidated_hypothesis: bool,
    has_pslc_evidence: bool = False,
    product_cfg: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Deterministic RICE, WSJF, Composite Score, and Portfolio Quadrant calculation."""
    cfg = product_cfg or {}
    weights = cfg.get("weights") or {"value": 0.4, "engagement": 0.3, "quality": 0.3}
    w_val = float(weights.get("value", 0.4))
    w_eng = float(weights.get("engagement", 0.3))
    w_qual = float(weights.get("quality", 0.3))
    w_sum = max(w_val + w_eng + w_qual, 0.01)
    w_val, w_eng, w_qual = w_val / w_sum, w_eng / w_sum, w_qual / w_sum

    eff_effort = max(float(effort or 1.0), 0.25)
    raw_conf = max(0.1, min(1.0, float(confidence or 0.5)))
    eff_conf = min(raw_conf, 0.5) if unvalidated_hypothesis else raw_conf

    clamped_impact = max(0.25, min(3.0, float(impact or 1.0)))
    clamped_reach = max(1.0, float(reach or 100.0))

    v_lift = max(1.0, min(10.0, float(value_lift or 5.0)))
    e_lift = max(1.0, min(10.0, float(engagement_lift or 5.0)))
    q_lift = max(1.0, min(10.0, float(quality_lift or 5.0)))

    rice_score = round((clamped_reach * clamped_impact * eff_conf) / eff_effort, 2)
    weighted_lift = w_val * v_lift + w_eng * e_lift + w_qual * q_lift
    urgency_mult = 1.35 if (category in ("reliability", "quality") or has_pslc_evidence) else 1.0
    wsjf_score = round((weighted_lift * eff_conf * urgency_mult) / eff_effort, 2)

    model = str(cfg.get("scoring_model", "hybrid")).lower()
    if model == "rice":
        composite_score = rice_score
    elif model == "wsjf":
        composite_score = wsjf_score
    else:
        composite_score = round(wsjf_score * 10.0 + min(rice_score, 500.0) * 0.2, 2)

    high_value = (weighted_lift >= 6.0 and eff_conf >= 0.45) or (composite_score >= 35.0)
    low_effort = eff_effort <= 2.0 or appetite in ("XS", "S")
    if high_value and low_effort:
        quadrant = "quick_win"
    elif high_value and not low_effort:
        quadrant = "big_bet"
    elif not high_value and low_effort:
        quadrant = "fill_in"
    else:
        quadrant = "money_pit"

    return {
        "effective_confidence": round(eff_conf, 2),
        "weighted_lift": round(weighted_lift, 2),
        "rice_score": rice_score,
        "wsjf_score": wsjf_score,
        "composite_score": composite_score,
        "quadrant": quadrant,
    }


def ingest_signals(
    service_id: str = "",
    sources: Optional[List[str]] = None,
    log_file: str = "",
    since: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Collects signals across all read-only connectors and persists them into product_signals."""
    root = os.path.abspath(project_root or get_project_root())
    collected = collect_system_signals(
        service_id=service_id,
        sources=sources or ["all"],
        log_file=log_file,
        since=since,
        project_root=root,
        db_path=db_path,
    )
    persisted = persist_signals(collected["signals"], project_root=root, db_path=db_path)

    evidence_gaps: List[str] = []
    if not collected["by_category"].get("engagement"):
        evidence_gaps.append("No engagement/retention signals detected: add PromQL queries or export analytics CSV/JSONL into docs/signals/.")
    if not collected["by_category"].get("value"):
        evidence_gaps.append("No conversion/value signals detected: document baseline metrics in docs/product/product_context.md or docs/signals/.")

    return {
        "service_id": service_id or "all",
        "total_collected": collected["total_signals"],
        "inserted": persisted["inserted"],
        "existing": persisted["existing"],
        "by_category": collected["by_category"],
        "by_source": collected["by_source"],
        "connector_status": collected["connector_status"],
        "as_is_inventory": collected["as_is_inventory"],
        "mcp_connector_hints": collected["mcp_connector_hints"],
        "evidence_gaps": evidence_gaps,
        "digest_lines": collected["digest_lines"],
    }


def list_signals(
    service_id: str = "",
    source_type: str = "",
    category: str = "",
    status: str = "open",
    limit: int = 30,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))
    clauses = []
    params: List[Any] = []
    if service_id:
        clauses.append("service_id = ?")
        params.append(service_id)
    if source_type:
        clauses.append("source_type = ?")
        params.append(source_type)
    if category:
        clauses.append("category = ?")
        params.append(category)
    if status and status != "all":
        clauses.append("status = ?")
        params.append(status)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(max(1, int(limit)))
    rows = db.run_query(
        f"SELECT signal_id, source_type, service_id, category, severity, metric_name, metric_value, summary, evidence_ref, status, created_at "
        f"FROM product_signals {where_sql} ORDER BY created_at DESC LIMIT ?;",
        tuple(params),
        fetch_all=True,
    ) or []
    items = [
        {
            "signal_id": r[0],
            "source_type": r[1],
            "service_id": r[2],
            "category": r[3],
            "severity": r[4],
            "metric_name": r[5],
            "metric_value": r[6],
            "summary": r[7],
            "evidence_ref": r[8],
            "status": r[9],
            "created_at": r[10],
        }
        for r in rows
    ]
    return {"count": len(items), "signals": items}


def add_opportunity(
    outcome_metric: str,
    title: str,
    problem_statement: str = "",
    target_segment: str = "",
    service_id: str = "",
    linked_signal_ids: Optional[List[str]] = None,
    evidence_gap: str = "",
    confidence: float = 0.6,
    opportunity_id: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))
    opp_id = validate_safe_identifier(opportunity_id, "opportunity_id") if opportunity_id else f"OPP-{uuid.uuid4().hex[:6].upper()}"
    sigs = [s.strip() for s in (linked_signal_ids or []) if s and s.strip()]
    eff_conf = max(0.1, min(1.0, float(confidence)))
    if not sigs:
        eff_conf = min(eff_conf, 0.4)
        if not evidence_gap:
            evidence_gap = "No linked signals yet: collect telemetry or customer feedback before committing to delivery."

    db.run_query(
        """
        INSERT INTO product_opportunities (
            opportunity_id, outcome_metric, title, problem_statement, target_segment,
            service_id, linked_signal_ids_json, evidence_gap, confidence, status, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', CURRENT_TIMESTAMP)
        ON CONFLICT(opportunity_id) DO UPDATE SET
            outcome_metric = excluded.outcome_metric,
            title = excluded.title,
            problem_statement = excluded.problem_statement,
            target_segment = excluded.target_segment,
            service_id = excluded.service_id,
            linked_signal_ids_json = excluded.linked_signal_ids_json,
            evidence_gap = excluded.evidence_gap,
            confidence = excluded.confidence,
            updated_at = CURRENT_TIMESTAMP;
        """,
        (opp_id, outcome_metric, title, problem_statement, target_segment, service_id, json.dumps(sigs), evidence_gap, eff_conf),
        commit=True,
    )
    return {
        "opportunity_id": opp_id,
        "outcome_metric": outcome_metric,
        "title": title,
        "linked_signal_ids": sigs,
        "evidence_gap": evidence_gap,
        "confidence": eff_conf,
        "status": "open",
    }


def list_opportunities(
    service_id: str = "",
    status: str = "open",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))
    clauses = []
    params: List[Any] = []
    if service_id:
        clauses.append("service_id = ?")
        params.append(service_id)
    if status and status != "all":
        clauses.append("status = ?")
        params.append(status)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = db.run_query(
        f"SELECT opportunity_id, outcome_metric, title, problem_statement, target_segment, service_id, "
        f"linked_signal_ids_json, evidence_gap, confidence, status FROM product_opportunities {where_sql} ORDER BY created_at DESC;",
        tuple(params),
        fetch_all=True,
    ) or []
    opps = [
        {
            "opportunity_id": r[0],
            "outcome_metric": r[1],
            "title": r[2],
            "problem_statement": r[3],
            "target_segment": r[4],
            "service_id": r[5],
            "linked_signal_ids": json.loads(r[6] or "[]"),
            "evidence_gap": r[7],
            "confidence": r[8],
            "status": r[9],
        }
        for r in rows
    ]
    return {"count": len(opps), "opportunities": opps}


def add_backlog_item(
    title: str,
    service_id: str = "",
    category: str = "value",
    opportunity_id: str = "",
    hypothesis: str = "",
    appetite: str = "S",
    evidence_refs: Optional[List[str]] = None,
    reach: float = 100.0,
    impact: float = 1.0,
    confidence: float = 0.7,
    effort: Optional[float] = None,
    value_lift: float = 6.0,
    engagement_lift: float = 5.0,
    quality_lift: float = 5.0,
    scoring_rationale: str = "",
    target_kpi: str = "",
    out_of_scope: str = "",
    item_id: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))
    prod_cfg = get_product_config(root)

    bl_id = validate_safe_identifier(item_id, "item_id") if item_id else f"BL-{uuid.uuid4().hex[:6].upper()}"
    cat = category.strip().lower() if category.strip().lower() in VALID_CATEGORIES else "value"
    app = appetite.strip().upper() if appetite.strip().upper() in VALID_APPETITES else "S"
    eff = float(effort) if effort is not None and effort > 0 else APPETITE_DEFAULT_EFFORT[app]

    refs = [r.strip() for r in (evidence_refs or []) if r and r.strip()]
    # Inherit linked signals from opportunity if present
    if opportunity_id:
        opp_row = db.run_query(
            "SELECT linked_signal_ids_json FROM product_opportunities WHERE opportunity_id = ?;",
            (opportunity_id,),
            fetch_all=False,
        )
        if opp_row and opp_row[0]:
            for sig_ref in json.loads(opp_row[0]):
                if sig_ref not in refs:
                    refs.append(sig_ref)

    has_pslc = any(r.upper().startswith(("INC-", "OPS-", "PROBLEM:")) for r in refs)
    if refs and not has_pslc:
        placeholders = ", ".join("?" for _ in refs)
        pslc_cnt = db.run_query(
            f"SELECT COUNT(*) FROM product_signals WHERE signal_id IN ({placeholders}) AND source_type = 'pslc_ops';",  # nosec: parameterized '?' placeholders only
            tuple(refs),
            fetch_all=False,
        )
        if pslc_cnt and int(pslc_cnt[0] or 0) > 0:
            has_pslc = True

    unvalidated = len(refs) == 0
    scores = compute_item_scores(
        reach=reach,
        impact=impact,
        confidence=confidence,
        effort=eff,
        value_lift=value_lift,
        engagement_lift=engagement_lift,
        quality_lift=quality_lift,
        category=cat,
        appetite=app,
        unvalidated_hypothesis=unvalidated,
        has_pslc_evidence=has_pslc,
        product_cfg=prod_cfg,
    )
    status = "needs_validation" if unvalidated else "proposed"

    db.run_query(
        """
        INSERT INTO backlog_items (
            item_id, opportunity_id, service_id, title, category, hypothesis, appetite,
            evidence_refs_json, evidence_count, unvalidated_hypothesis,
            reach, impact, confidence, effort, value_lift, engagement_lift, quality_lift,
            rice_score, wsjf_score, composite_score, quadrant, scoring_rationale,
            target_kpi, out_of_scope, status, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(item_id) DO UPDATE SET
            opportunity_id = excluded.opportunity_id,
            service_id = excluded.service_id,
            title = excluded.title,
            category = excluded.category,
            hypothesis = excluded.hypothesis,
            appetite = excluded.appetite,
            evidence_refs_json = excluded.evidence_refs_json,
            evidence_count = excluded.evidence_count,
            unvalidated_hypothesis = excluded.unvalidated_hypothesis,
            reach = excluded.reach,
            impact = excluded.impact,
            confidence = excluded.confidence,
            effort = excluded.effort,
            value_lift = excluded.value_lift,
            engagement_lift = excluded.engagement_lift,
            quality_lift = excluded.quality_lift,
            rice_score = excluded.rice_score,
            wsjf_score = excluded.wsjf_score,
            composite_score = excluded.composite_score,
            quadrant = excluded.quadrant,
            scoring_rationale = excluded.scoring_rationale,
            target_kpi = excluded.target_kpi,
            out_of_scope = excluded.out_of_scope,
            status = excluded.status,
            updated_at = CURRENT_TIMESTAMP;
        """,
        (
            bl_id, opportunity_id, service_id, title, cat, hypothesis, app,
            json.dumps(refs), len(refs), 1 if unvalidated else 0,
            reach, impact, scores["effective_confidence"], eff, value_lift, engagement_lift, quality_lift,
            scores["rice_score"], scores["wsjf_score"], scores["composite_score"], scores["quadrant"],
            scoring_rationale, target_kpi, out_of_scope, status,
        ),
        commit=True,
    )

    return {
        "item_id": bl_id,
        "title": title,
        "service_id": service_id,
        "category": cat,
        "opportunity_id": opportunity_id,
        "appetite": app,
        "status": status,
        "evidence_refs": refs,
        "evidence_count": len(refs),
        "unvalidated_hypothesis": unvalidated,
        "scores": scores,
    }


def prioritize_backlog(
    service_id: str = "",
    include_promoted: bool = False,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Re-scores active backlog items deterministically, detects duplicates and pruning candidates."""
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))
    prod_cfg = get_product_config(root)

    clauses = []
    params: List[Any] = []
    if service_id:
        clauses.append("service_id = ?")
        params.append(service_id)
    if not include_promoted:
        clauses.append("status NOT IN ('promoted', 'pruned', 'rejected')")
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    rows = db.run_query(
        f"SELECT item_id, opportunity_id, service_id, title, category, hypothesis, appetite, "
        f"evidence_refs_json, unvalidated_hypothesis, reach, impact, confidence, effort, "
        f"value_lift, engagement_lift, quality_lift, scoring_rationale, target_kpi, status, approved_by, promoted_task_id "
        f"FROM backlog_items {where_sql};",
        tuple(params),
        fetch_all=True,
    ) or []

    ranked: List[Dict[str, Any]] = []
    quadrant_counts = {"quick_win": 0, "big_bet": 0, "fill_in": 0, "money_pit": 0}
    pruning_candidates: List[Dict[str, Any]] = []

    for r in rows:
        refs = json.loads(r[7] or "[]")
        unval = bool(r[8]) or len(refs) == 0
        has_pslc = any(str(ref).upper().startswith(("INC-", "OPS-", "PROBLEM:")) for ref in refs)
        scores = compute_item_scores(
            reach=r[9],
            impact=r[10],
            confidence=r[11],
            effort=r[12],
            value_lift=r[13],
            engagement_lift=r[14],
            quality_lift=r[15],
            category=r[4],
            appetite=r[6],
            unvalidated_hypothesis=unval,
            has_pslc_evidence=has_pslc,
            product_cfg=prod_cfg,
        )
        db.run_query(
            """
            UPDATE backlog_items
            SET rice_score = ?, wsjf_score = ?, composite_score = ?, quadrant = ?, updated_at = CURRENT_TIMESTAMP
            WHERE item_id = ?;
            """,
            (scores["rice_score"], scores["wsjf_score"], scores["composite_score"], scores["quadrant"], r[0]),
            commit=True,
        )
        quadrant_counts[scores["quadrant"]] = quadrant_counts.get(scores["quadrant"], 0) + 1
        item = {
            "item_id": r[0],
            "opportunity_id": r[1],
            "service_id": r[2],
            "title": r[3],
            "category": r[4],
            "hypothesis": r[5],
            "appetite": r[6],
            "evidence_refs": refs,
            "evidence_count": len(refs),
            "unvalidated_hypothesis": unval,
            "rice_score": scores["rice_score"],
            "wsjf_score": scores["wsjf_score"],
            "composite_score": scores["composite_score"],
            "quadrant": scores["quadrant"],
            "scoring_rationale": r[16],
            "target_kpi": r[17],
            "status": r[18],
            "approved_by": r[19],
            "promoted_task_id": r[20],
        }
        ranked.append(item)
        if scores["quadrant"] == "money_pit":
            pruning_candidates.append({
                "item_id": r[0],
                "title": r[3],
                "reason": "money_pit (low composite value relative to high effort/appetite)",
            })

    ranked.sort(key=lambda x: (-x["composite_score"], -x["evidence_count"], x["item_id"]))

    # Duplicate / overlap detection via title token Jaccard
    duplicates: List[Dict[str, Any]] = []
    for i in range(len(ranked)):
        t_i = _token_set(ranked[i]["title"])
        for j in range(i + 1, len(ranked)):
            sim = _jaccard(t_i, _token_set(ranked[j]["title"]))
            if sim >= 0.65:
                duplicates.append({
                    "item_a": ranked[i]["item_id"],
                    "item_b": ranked[j]["item_id"],
                    "similarity": round(sim, 2),
                })

    return {
        "total_items": len(ranked),
        "scoring_model": prod_cfg.get("scoring_model", "hybrid"),
        "weights": prod_cfg.get("weights", {"value": 0.4, "engagement": 0.3, "quality": 0.3}),
        "quadrant_summary": quadrant_counts,
        "ranked_backlog": ranked,
        "pruning_candidates": pruning_candidates,
        "potential_duplicates": duplicates,
    }


def approve_backlog_item(
    item_id: str,
    approver: str,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """HITL approval gate: records accountable_human approval in DB and hash-chained audit.jsonl."""
    clean_approver = (approver or "").strip()
    if not clean_approver:
        raise ValueError("HITL approval requires non-empty --approver (accountable_human).")
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))
    row = db.run_query(
        "SELECT item_id, title, status, unvalidated_hypothesis FROM backlog_items WHERE item_id = ?;",
        (item_id,),
        fetch_all=False,
    )
    if not row:
        raise ValueError(f"Backlog item '{item_id}' not found.")

    db.run_query(
        "UPDATE backlog_items SET status = 'approved', approved_by = ?, updated_at = CURRENT_TIMESTAMP WHERE item_id = ?;",
        (clean_approver, item_id),
        commit=True,
    )
    append_audit_event(
        "backlog_item_approved",
        {"item_id": item_id, "title": row[1], "approver": clean_approver, "unvalidated_hypothesis": bool(row[3])},
        project_root=root,
    )
    return {
        "item_id": item_id,
        "title": row[1],
        "status": "approved",
        "approved_by": clean_approver,
        "unvalidated_hypothesis": bool(row[3]),
    }


def prune_backlog_item(
    item_id: str,
    reason: str = "",
    status: str = "pruned",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))
    new_st = "rejected" if status == "rejected" else "pruned"
    row = db.run_query("SELECT item_id, title FROM backlog_items WHERE item_id = ?;", (item_id,), fetch_all=False)
    if not row:
        raise ValueError(f"Backlog item '{item_id}' not found.")
    db.run_query(
        "UPDATE backlog_items SET status = ?, scoring_rationale = CASE WHEN ? != '' THEN ? ELSE scoring_rationale END, updated_at = CURRENT_TIMESTAMP WHERE item_id = ?;",
        (new_st, reason, reason, item_id),
        commit=True,
    )
    append_audit_event("backlog_item_pruned", {"item_id": item_id, "status": new_st, "reason": reason}, project_root=root)
    return {"item_id": item_id, "title": row[1], "status": new_st, "reason": reason}


def promote_backlog_item(
    item_id: str,
    approver: str = "",
    task_id: str = "",
    allow_experiment: bool = False,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Promotes an approved backlog item into active PDLC (Phase 0):
    - Enforces POL-PROD-001 Evidence Gate in standard/strict (advisory in lite)
    - Allocates TASK-ID, registers in state.db, and generates a valid purpose.md
    """
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    db = StateDB(resolved_db)
    prod_cfg = get_product_config(root)
    prof = load_profile(root)
    depth = str(prof.get("pdlc_depth", "standard")).lower()

    row = db.run_query(
        "SELECT item_id, opportunity_id, service_id, title, category, hypothesis, appetite, "
        "evidence_refs_json, unvalidated_hypothesis, scoring_rationale, target_kpi, out_of_scope, status, approved_by "
        "FROM backlog_items WHERE item_id = ?;",
        (item_id,),
        fetch_all=False,
    )
    if not row:
        raise ValueError(f"Backlog item '{item_id}' not found.")

    eff_approver = (approver or row[13] or "").strip()
    if not eff_approver:
        return {
            "status": "blocked",
            "policy_id": "POL-GOV-001",
            "item_id": item_id,
            "reason": "HITL approval required: pass --approver <accountable_human> or run 'ngpowers backlog approve' first.",
        }

    refs = json.loads(row[7] or "[]")
    unvalidated = bool(row[8]) or len(refs) == 0
    warnings: List[str] = []

    if unvalidated and prod_cfg.get("require_evidence_for_promotion", True):
        if depth in ("standard", "strict") and not allow_experiment:
            return {
                "status": "blocked",
                "policy_id": "POL-PROD-001",
                "item_id": item_id,
                "pdlc_depth": depth,
                "reason": (
                    "Evidence Gate blocked promotion of unvalidated_hypothesis in "
                    f"'{depth}' depth. Attach evidence signals or explicitly pass --allow-experiment."
                ),
            }
        if depth == "lite":
            warnings.append("POL-PROD-001 (advisory in lite): promoting unvalidated_hypothesis without linked evidence.")
        elif allow_experiment:
            warnings.append("POL-PROD-001: promoted explicitly as validated discovery experiment (--allow-experiment).")

    appetite_norm = str(row[6] or "").strip().upper()
    item_type = "epic" if appetite_norm in ("M", "L") else "task"
    svc_id = str(row[2] or "").strip()
    hypothesis_raw = str(row[5] or "").strip()
    kpi_raw = str(row[10] or "").strip()
    out_scope_raw = str(row[11] or "").strip()

    if task_id:
        allocated_task_id = validate_safe_identifier(task_id, "task_id")
    else:
        created = db.create_item(
            item_type=item_type,
            title=row[3],
            service_id=svc_id,
            status="active",
            track="lite" if (depth == "lite" or appetite_norm in ("XS", "S")) else "full",
            backlog_item_id=item_id,
            accountable_human=eff_approver,
            owner_role="ngpowers-product-owner",
            description=hypothesis_raw,
            constraints_text=out_scope_raw,
            acceptance_criteria=kpi_raw,
        )
        allocated_task_id = created["task_id"]
    slug = _slugify(row[3])
    active_base = get_docs_path("active", root)
    rel_active_base = os.path.relpath(active_base, root).replace("\\", "/")
    artifact_rel = f"{rel_active_base}/{allocated_task_id}_{slug}"
    artifact_abs = ensure_within_root(root, artifact_rel, label="artifact_dir")
    os.makedirs(artifact_abs, exist_ok=True)
    spec_rel = f"{artifact_rel}/purpose.md"

    branch_name = f"feat/{allocated_task_id}_{slug}"
    effective_track = "lite" if (depth == "lite" or appetite_norm in ("XS", "S")) else "full"
    db.init_task(
        task_id=allocated_task_id,
        branch_name=branch_name,
        track=effective_track,
        accountable_human=eff_approver,
        owner_role="ngpowers-product-owner",
        artifact_dir=artifact_rel,
        item_type=item_type,
        title=row[3],
        service_id=svc_id,
        spec_path=spec_rel,
        status="active",
    )
    db.run_query(
        """
        UPDATE tasks
        SET description = CASE WHEN COALESCE(description, '') = '' THEN ? ELSE description END,
            constraints_text = CASE WHEN COALESCE(constraints_text, '') = '' THEN ? ELSE constraints_text END,
            acceptance_criteria = CASE WHEN COALESCE(acceptance_criteria, '') = '' THEN ? ELSE acceptance_criteria END,
            spec_path = CASE WHEN COALESCE(spec_path, '') = '' THEN ? ELSE spec_path END,
            backlog_item_id = CASE WHEN COALESCE(backlog_item_id, '') = '' THEN ? ELSE backlog_item_id END,
            updated_at = CURRENT_TIMESTAMP
        WHERE task_id = ?;
        """,
        (hypothesis_raw, out_scope_raw, kpi_raw, spec_rel, item_id, allocated_task_id),
        commit=True,
    )

    from ngpowers.core.config import resolve_project_language
    lang = resolve_project_language(root)

    if lang == "ru":
        evidence_md = "\n".join(f"* `{ref}`" for ref in refs) if refs else "* Экспериментальная гипотеза (`--allow-experiment`)"
        kpi_text = row[10] or f"Измеримый рост по оси `{row[4]}` (проверяется через Outcome Review)"
        out_scope = row[11] or "Не изменять несвязанные модули и контракты вне согласованного Appetite."
        hypothesis_text = row[5] or f"Реализация '{row[3]}' устраняет подтверждённую проблему и повышает ценность/качество продукта."

        purpose_content = "\n".join([
            f"# Бизнес-цели и концепт: {allocated_task_id} — {row[3]}",
            "",
            f"* **Ответственный владелец (Accountable Human):** {eff_approver}",
            f"* **Источник бэклога:** `{item_id}` (OST: `{row[1] or 'N/A'}`, Appetite: `{row[6]}`, Сервис: `{row[2] or 'core'}`)",
            "",
            "## 1. Цели (Зачем и Для кого)",
            f"* **Проблематика и гипотеза:** {hypothesis_text}",
            f"* **Целевая аудитория:** Пользователи и операторы сервиса `{row[2] or 'core'}`.",
            f"* **Бизнес-ценность и приоритет:** Категория `{row[4]}`. {row[9] or 'Приоритизировано на основе доказательного скоринга RICE/WSJF.'}",
            "",
            "### 1.1. Доказательная база (Evidence Trail)",
            evidence_md,
            "",
            "### 1.2. Явные ограничения (Out-of-Scope)",
            f"* **Исключенный функционал:** {out_scope}",
            "",
            "## 2. Пользовательские сценарии (User Stories)",
            f"* **Сценарий А:** Как пользователь сервиса `{row[2] or 'core'}`, я хочу получить улучшение «{row[3]}», чтобы достичь целевого результата быстрее и надёжнее.",
            "",
            "## 3. Пользовательский опыт (UX) и нефункциональные требования",
            f"* **Ограничение сложности (Shape Up Appetite):** `{row[6]}`.",
            "* **Надёжность и наблюдаемость:** Изменение не должно ухудшать целевые SLO и должно эмитить события телеметрии для Outcome Review.",
            "",
            "## 4. Метрики успеха и аналитика",
            f"* **Ключевые метрики (KPI):** {kpi_text}",
            f"* **События аналитики:** Фиксация целевого KPI до и после выката для `ngpowers backlog outcome-review --task {allocated_task_id}`.",
            "",
            "## 5. Критерии приёмки бизнесом (Business Acceptance Criteria / Definition of Done)",
            f"* **Критерий 1:** Дано текущее состояние сервиса `{row[2] or 'core'}`, Когда реализовано изменение «{row[3]}», Тогда подтверждённый сценарий проходит автоматическую верификацию без регрессий.",
            f"* **Критерий 2:** Дано обновление выкачено в среду, Когда собираются метрики наблюдаемости, Тогда фиксируется прогресс по целевому KPI: {kpi_text}.",
            "",
        ])
    else:
        evidence_md = "\n".join(f"* `{ref}`" for ref in refs) if refs else "* Experimental hypothesis (`--allow-experiment`)"
        kpi_text = row[10] or f"Measurable gain along `{row[4]}` (verified via Outcome Review)"
        out_scope = row[11] or "Do not modify unrelated modules or contracts outside the agreed Appetite."
        hypothesis_text = row[5] or f"Shipping '{row[3]}' resolves a verified issue and improves product value or quality."

        purpose_content = "\n".join([
            f"# Business Goals & Concept: {allocated_task_id} — {row[3]}",
            "",
            f"* **Accountable Human:** {eff_approver}",
            f"* **Backlog Source:** `{item_id}` (OST: `{row[1] or 'N/A'}`, Appetite: `{row[6]}`, Service: `{row[2] or 'core'}`)",
            "",
            "## 1. Goals (Why & For Whom)",
            f"* **Problem Statement & Hypothesis:** {hypothesis_text}",
            f"* **Target Audience:** Users and operators of `{row[2] or 'core'}`.",
            f"* **Business Value & Priority:** Category `{row[4]}`. {row[9] or 'Prioritized via evidence-based RICE/WSJF scoring.'}",
            "",
            "### 1.1. Evidence Trail",
            evidence_md,
            "",
            "### 1.2. Explicit Exclusions (Out-of-Scope)",
            f"* **Excluded functionality:** {out_scope}",
            "",
            "## 2. User Stories",
            f"* **Story A:** As a user of `{row[2] or 'core'}`, I want '{row[3]}', so that I can achieve the target outcome faster and more reliably.",
            "",
            "## 3. User Experience (UX) & Non-Functional Requirements",
            f"* **Scope constraint (Shape Up Appetite):** `{row[6]}`.",
            "* **Reliability & Observability:** Change must not degrade target SLOs and should emit telemetry events for Outcome Review.",
            "",
            "## 4. Success Metrics & Analytics",
            f"* **Key Metrics (KPIs):** {kpi_text}",
            f"* **Analytics Events:** Capture target KPI before and after rollout for `ngpowers backlog outcome-review --task {allocated_task_id}`.",
            "",
            "## 5. Business Acceptance Criteria / Definition of Done",
            f"* **Criterion 1:** Given the current state of `{row[2] or 'core'}`, When '{row[3]}' is implemented, Then verified scenarios pass automated checks with zero regressions.",
            f"* **Criterion 2:** Given the update is rolled out, When observability metrics are collected, Then progress toward the target KPI is recorded: {kpi_text}.",
            "",
        ])
    purpose_path = os.path.join(artifact_abs, "purpose.md")
    with open(purpose_path, "w", encoding="utf-8") as f:
        f.write(purpose_content)

    db.run_query(
        "UPDATE backlog_items SET status = 'promoted', approved_by = ?, promoted_task_id = ?, updated_at = CURRENT_TIMESTAMP WHERE item_id = ?;",
        (eff_approver, allocated_task_id, item_id),
        commit=True,
    )
    append_audit_event(
        "backlog_item_promoted",
        {
            "item_id": item_id,
            "task_id": allocated_task_id,
            "approver": eff_approver,
            "appetite": row[6],
            "unvalidated_hypothesis": unvalidated,
            "allow_experiment": allow_experiment,
        },
        project_root=root,
    )

    next_skill = "ngpowers-decompose" if row[6] in ("M", "L") else "ngpowers-purpose"
    return {
        "status": "promoted",
        "item_id": item_id,
        "task_id": allocated_task_id,
        "item_type": item_type,
        "track": effective_track,
        "branch_name": branch_name,
        "artifact_dir": artifact_rel,
        "purpose_path": f"{artifact_rel}/purpose.md",
        "appetite": row[6],
        "approved_by": eff_approver,
        "recommended_next_skill": next_skill,
        "warnings": warnings,
    }


def get_outcome_reviews_due(
    include_recent: bool = False,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Lists released/completed tasks that have not yet received a post-release Outcome Review."""
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))
    after_days = int(get_product_config(root).get("outcome_review_after_days", 14) or 14)
    now_utc = datetime.now(timezone.utc)

    rows = db.run_query(
        """
        SELECT t.task_id, t.status, t.deployed_at, t.updated_at, t.accountable_human,
               b.item_id, b.title, b.service_id, b.target_kpi
        FROM tasks t
        LEFT JOIN backlog_items b ON b.promoted_task_id = t.task_id
        WHERE (t.deployed_at IS NOT NULL OR t.status IN ('completed', 'archived', 'merged'))
          AND NOT EXISTS (SELECT 1 FROM outcome_reviews r WHERE r.task_id = t.task_id)
        ORDER BY COALESCE(t.deployed_at, t.updated_at) ASC;
        """,
        fetch_all=True,
    ) or []

    due_items: List[Dict[str, Any]] = []
    for tid, st, dep_at, upd_at, owner, bl_id, bl_title, svc_id, kpi in rows:
        ref_dt = _parse_iso_dt(dep_at or upd_at)
        age_days = round((now_utc - ref_dt).total_seconds() / 86400.0, 1) if ref_dt else 0.0
        if include_recent or age_days >= after_days:
            due_items.append({
                "task_id": tid,
                "status": st,
                "deployed_at": dep_at or upd_at,
                "days_since_release": age_days,
                "accountable_human": owner or "",
                "backlog_item_id": bl_id or "",
                "title": bl_title or tid,
                "service_id": svc_id or "",
                "target_kpi": kpi or "",
            })

    return {"threshold_days": after_days, "due_count": len(due_items), "due_reviews": due_items}


def record_outcome_review(
    task_id: str,
    verdict: str,
    reviewer: str,
    observed_kpi: Optional[Dict[str, Any]] = None,
    target_kpi: Optional[Dict[str, Any]] = None,
    notes: str = "",
    service_id: str = "",
    create_followup: bool = False,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Records a Post-Release Outcome Review verdict and optionally spawns an iterate/sunset follow-up item."""
    v = verdict.strip().lower()
    if v not in VALID_VERDICTS:
        raise ValueError(f"Invalid verdict '{verdict}'. Must be one of: {', '.join(sorted(VALID_VERDICTS))}")
    if not (reviewer or "").strip():
        raise ValueError("Outcome review requires --reviewer (accountable_human).")

    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    db = StateDB(resolved_db)

    bl_row = db.run_query(
        "SELECT item_id, service_id, title, target_kpi, opportunity_id FROM backlog_items WHERE promoted_task_id = ?;",
        (task_id,),
        fetch_all=False,
    )
    bl_id = bl_row[0] if bl_row else ""
    eff_svc = service_id or (bl_row[1] if bl_row else "")
    eff_target = target_kpi if target_kpi is not None else ({"kpi": bl_row[3]} if bl_row and bl_row[3] else {})
    eff_observed = observed_kpi or {}

    review_id = f"OUT-{uuid.uuid4().hex[:6].upper()}"
    followup_id = ""

    if create_followup and v in ("iterate", "sunset"):
        action_prefix = "Iterate UX/Value" if v == "iterate" else "Sunset / Simplify"
        base_title = bl_row[2] if bl_row else task_id
        fu = add_backlog_item(
            title=f"{action_prefix}: {base_title}",
            service_id=eff_svc,
            category="engagement" if v == "iterate" else "tech_debt",
            opportunity_id=bl_row[4] if bl_row else "",
            hypothesis=notes or f"Follow-up from post-release Outcome Review {review_id} ({v}) for {task_id}.",
            appetite="S",
            evidence_refs=[f"outcome_review:{review_id}", f"task:{task_id}"],
            confidence=0.8,
            value_lift=7.0 if v == "iterate" else 5.0,
            engagement_lift=7.0 if v == "iterate" else 4.0,
            quality_lift=6.0 if v == "iterate" else 8.0,
            scoring_rationale=f"Auto-generated from Outcome Review {review_id} verdict={v}",
            project_root=root,
            db_path=resolved_db,
        )
        followup_id = fu["item_id"]

    db.run_query(
        """
        INSERT INTO outcome_reviews (
            review_id, task_id, backlog_item_id, service_id, target_kpi_json,
            observed_kpi_json, verdict, notes, follow_up_item_id, reviewed_by
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            review_id, task_id, bl_id, eff_svc,
            json.dumps(eff_target, ensure_ascii=False),
            json.dumps(eff_observed, ensure_ascii=False),
            v, notes, followup_id, reviewer.strip(),
        ),
        commit=True,
    )
    append_audit_event(
        "outcome_review_recorded",
        {"review_id": review_id, "task_id": task_id, "verdict": v, "reviewer": reviewer.strip(), "follow_up_item_id": followup_id},
        project_root=root,
    )
    return {
        "review_id": review_id,
        "task_id": task_id,
        "backlog_item_id": bl_id,
        "service_id": eff_svc,
        "verdict": v,
        "reviewed_by": reviewer.strip(),
        "follow_up_item_id": followup_id,
    }


def export_product_markdown(
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Exports human-readable backlog.md and opportunity_tree.md from state.db."""
    from ngpowers.core.config import resolve_project_language
    root = os.path.abspath(project_root or get_project_root())
    lang = resolve_project_language(root)
    prod_cfg = get_product_config(root)
    prio = prioritize_backlog(include_promoted=True, project_root=root, db_path=db_path)
    opps = list_opportunities(status="all", project_root=root, db_path=db_path)["opportunities"]

    backlog_rel = str(prod_cfg.get("backlog_file") or "docs/product/backlog.md")
    ost_rel = str(prod_cfg.get("ost_file") or "docs/product/opportunity_tree.md")
    backlog_abs = ensure_within_root(root, backlog_rel, label="backlog_file")
    ost_abs = ensure_within_root(root, ost_rel, label="ost_file")
    os.makedirs(os.path.dirname(backlog_abs), exist_ok=True)
    os.makedirs(os.path.dirname(ost_abs), exist_ok=True)

    if lang == "ru":
        bl_lines = [
            "# Продуктовый бэклог (Evidence-Based Backlog)",
            "",
            f"* **Модель скоринга:** `{prio['scoring_model']}` | **Веса:** `{prio['weights']}`",
            f"* **Квадранты:** {prio['quadrant_summary']}",
            "",
            "| ID | Название | Сервис | Категория | Appetite | Квадрант | Composite | RICE | WSJF | Evidence | Статус |",
            "| :--- | :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
        ]
    else:
        bl_lines = [
            "# Product Backlog (Evidence-Based)",
            "",
            f"* **Scoring Model:** `{prio['scoring_model']}` | **Weights:** `{prio['weights']}`",
            f"* **Quadrants:** {prio['quadrant_summary']}",
            "",
            "| ID | Title | Service | Category | Appetite | Quadrant | Composite | RICE | WSJF | Evidence | Status |",
            "| :--- | :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
        ]
    for it in prio["ranked_backlog"]:
        ev_label = f"{it['evidence_count']}✅" if not it["unvalidated_hypothesis"] else "0⚠️"
        bl_lines.append(
            f"| `{it['item_id']}` | {it['title']} | `{it['service_id'] or 'core'}` | `{it['category']}` | "
            f"`{it['appetite']}` | `{it['quadrant']}` | **{it['composite_score']}** | {it['rice_score']} | "
            f"{it['wsjf_score']} | {ev_label} | `{it['status']}` |"
        )
    if prio["pruning_candidates"]:
        bl_lines.extend(["", "## Кандидаты на очистку (Pruning / Money Pits)" if lang == "ru" else "## Pruning Candidates (Money Pits)"])
        for p in prio["pruning_candidates"]:
            bl_lines.append(f"* `{p['item_id']}` — {p['title']}: {p['reason']}")

    with open(backlog_abs, "w", encoding="utf-8") as f:
        f.write("\n".join(bl_lines) + "\n")

    if lang == "ru":
        ost_lines = [
            "# Дерево возможностей (Opportunity Solution Tree — OST)",
            "",
            f"* **Всего возможностей:** {len(opps)}",
            "",
        ]
        for op in opps:
            ost_lines.extend([
                f"## [{op['opportunity_id']}] {op['title']}",
                f"* **Целевой Outcome:** {op['outcome_metric']}",
                f"* **Сервис / Сегмент:** `{op['service_id'] or 'core'}` / {op['target_segment'] or 'Все пользователи'}",
                f"* **Уверенность (Confidence):** `{op['confidence']}` | **Статус:** `{op['status']}`",
                f"* **Связанные сигналы:** {', '.join(f'`{s}`' for s in op['linked_signal_ids']) or '_нет_'}",
                f"* **Пробел в данных (`evidence_gap`):** {op['evidence_gap'] or '_нет_'}",
                "",
            ])
    else:
        ost_lines = [
            "# Opportunity Solution Tree (OST)",
            "",
            f"* **Total Opportunities:** {len(opps)}",
            "",
        ]
        for op in opps:
            ost_lines.extend([
                f"## [{op['opportunity_id']}] {op['title']}",
                f"* **Target Outcome:** {op['outcome_metric']}",
                f"* **Service / Segment:** `{op['service_id'] or 'core'}` / {op['target_segment'] or 'All users'}",
                f"* **Confidence:** `{op['confidence']}` | **Status:** `{op['status']}`",
                f"* **Linked Signals:** {', '.join(f'`{s}`' for s in op['linked_signal_ids']) or '_none_'}",
                f"* **Evidence Gap (`evidence_gap`):** {op['evidence_gap'] or '_none_'}",
                "",
            ])
    with open(ost_abs, "w", encoding="utf-8") as f:
        f.write("\n".join(ost_lines) + "\n")

    return {"backlog_file": backlog_rel, "ost_file": ost_rel, "backlog_count": len(prio["ranked_backlog"]), "opportunities_count": len(opps)}


def setup_product_and_observability(
    detect_only: bool = False,
    owner: str = "",
    product_name: str = "",
    north_star: str = "",
    target_segment: str = "",
    anti_goals: Optional[List[str]] = None,
    prometheus_url: str = "",
    grafana_url: str = "",
    grafana_token_env: str = "GRAFANA_API_TOKEN",
    loki_url: str = "",
    opensearch_url: str = "",
    sentry_url: str = "",
    clickhouse_url: str = "",
    alertmanager_url: str = "",
    datadog_site: str = "",
    posthog_url: str = "",
    zabbix_url: str = "",
    traces_url: str = "",
    skip_observability: bool = False,
    project_root: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Zero-friction auto-bootstrap for Product Owner context and optional Observability connectors.
    - detect_only=True inspects readiness (product_context.md, observability config, auto-detected hints).
    - detect_only=False creates docs/product/product_context.md (if missing), docs/signals/, and
      non-destructively saves chosen observability connectors into .ngpowers/config.yml.
    """
    import yaml

    root = os.path.abspath(project_root or get_project_root())
    cfg = load_config(root)
    prod_cfg = get_product_config(root)
    obs_cfg = get_observability_config(root)

    ctx_rel = str(prod_cfg.get("context_file") or "docs/product/product_context.md")
    ctx_abs = ensure_within_root(root, ctx_rel, label="context_file")
    sig_rel = str(obs_cfg.get("signals_dir") or "docs/signals")
    sig_abs = ensure_within_root(root, sig_rel, label="signals_dir")

    ctx_exists = os.path.isfile(ctx_abs)
    obs_configured = bool(
        obs_cfg.get("configured")
        or any(
            isinstance(obs_cfg.get(cfg_key), dict) and obs_cfg[cfg_key].get("enabled")
            for cfg_key, _fn, _desc in EXTERNAL_CONNECTORS.values()
        )
    )
    hints = detect_observability_hints(root)

    if detect_only:
        return {
            "product_context_path": ctx_rel,
            "product_context_exists": ctx_exists,
            "signals_dir": sig_rel,
            "signals_dir_exists": os.path.isdir(sig_abs),
            "observability_configured": obs_configured,
            "detected_observability": hints,
            "needs_setup": (not ctx_exists) or (not obs_configured),
        }

    created_context = False
    if not ctx_exists:
        from ngpowers.core.config import resolve_project_language
        lang = resolve_project_language(root)
        os.makedirs(os.path.dirname(ctx_abs), exist_ok=True)
        proj_name = (product_name or (cfg.get("project") or {}).get("name") or os.path.basename(root) or "Product").strip()
        eff_owner = (owner or "Accountable Human").strip()
        eff_nsm = (north_star or "Weekly Active Users completing core scenario without errors").strip()
        eff_seg = (
            target_segment
            or ("Основные пользователи и операторы продукта" if lang == "ru" else "Primary product users and operators")
        ).strip()
        default_anti_goal = (
            "Не добавлять спекулятивный функционал без подтверждённых сигналов или явного экспериментального Appetite"
            if lang == "ru"
            else "Do not build speculative features without verified signals or an explicit experimental Appetite"
        )
        ag_list = [a.strip() for a in (anti_goals or []) if a and a.strip()] or [default_anti_goal]
        ag_md = "\n".join(f"* {a}" for a in ag_list)
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

        ctx_dir = os.path.dirname(ctx_abs)
        spec_links = []
        for cand in ("SYSTEM_MAP.md", "service_spec.md", "frontend_spec.md"):
            cand_abs = os.path.join(root, cand)
            if os.path.isfile(cand_abs):
                rel_link = os.path.relpath(cand_abs, ctx_dir).replace("\\", "/")
                spec_links.append(f"* [{cand}]({rel_link})")
        if not spec_links:
            spec_links.append(
                "* Спецификация сервиса: `service_spec.md` (создаётся через `/ngpowers-bootstrap`)"
                if lang == "ru"
                else "* Service specification: `service_spec.md` (generated via `/ngpowers-bootstrap`)"
            )

        sig_link = os.path.relpath(sig_abs, ctx_dir).replace("\\", "/")
        if not sig_link.endswith("/"):
            sig_link += "/"

        if lang == "ru":
            ctx_md = "\n".join([
                f"# Продуктовый контекст (Product Context): {proj_name}",
                "",
                f"* **Владелец продукта (Accountable Human):** {eff_owner}",
                f"* **Последнее обновление:** {today}",
                "* **Стадия продукта:** Growth / Active",
                "",
                "## 1. Миссия и North Star Metric",
                f"* **Ценностное предложение:** Развитие продукта «{proj_name}» с фокусом на измеримую бизнес-ценность, качество и вовлечённость.",
                f"* **North Star Metric (NSM):** {eff_nsm}",
                "",
                "## 2. Целевые сегменты и Jobs-to-be-Done (JTBD)",
                "| Сегмент / Роль | Ключевая задача (JTBD) | Главная текущая боль | Критерий успеха пользователя |",
                "| :--- | :--- | :--- | :--- |",
                f"| {eff_seg} | Выполнять целевой сценарий быстро, предсказуемо и без ошибок | Уточняется из сигналов `docs/signals/`, метрик и AI-PSLC | Рост {eff_nsm} |",
                "",
                "## 3. Ключевые метрики продукта (Value, Engagement, Quality)",
                "| Ось | Метрика | Источник |",
                "| :--- | :--- | :--- |",
                f"| **Value** | {eff_nsm} | ClickHouse / PostHog / Prometheus / `docs/signals/` |",
                "| **Engagement** | Retention / Feature Adoption / UX Drop-off | PostHog / ClickHouse / `docs/signals/` |",
                "| **Quality / Reliability** | SLO Availability, p99 Latency, Error Rate | Prometheus / Grafana / OpenSearch / Sentry / AI-PSLC |",
                "",
                "## 4. Жёсткие Anti-Goals (Чего продукт НЕ делает)",
                ag_md,
                "",
                "## 5. Карта ключевых возможностей (As-Is Links)",
                *spec_links,
                f"* [Локальные сигналы и фидбэк]({sig_link})",
                "",
            ])
        else:
            ctx_md = "\n".join([
                f"# Product Context: {proj_name}",
                "",
                f"* **Product Owner (Accountable Human):** {eff_owner}",
                f"* **Last Updated:** {today}",
                "* **Product Stage:** Growth / Active",
                "",
                "## 1. Mission & North Star Metric",
                f"* **Value Proposition:** Evolve '{proj_name}' around measurable business value, quality, and engagement.",
                f"* **North Star Metric (NSM):** {eff_nsm}",
                "",
                "## 2. Target Segments & Jobs-to-be-Done (JTBD)",
                "| Segment / Role | Core Job (JTBD) | Current Pain | User Success Criterion |",
                "| :--- | :--- | :--- | :--- |",
                f"| {eff_seg} | Complete the core workflow quickly, predictably, and without errors | Refined from `docs/signals/`, metrics, and AI-PSLC | Improve {eff_nsm} |",
                "",
                "## 3. Core Product Metrics (Value, Engagement, Quality)",
                "| Axis | Metric | Source |",
                "| :--- | :--- | :--- |",
                f"| **Value** | {eff_nsm} | ClickHouse / PostHog / Prometheus / `docs/signals/` |",
                "| **Engagement** | Retention / Feature Adoption / UX Drop-off | PostHog / ClickHouse / `docs/signals/` |",
                "| **Quality / Reliability** | SLO Availability, p99 Latency, Error Rate | Prometheus / Grafana / OpenSearch / Sentry / AI-PSLC |",
                "",
                "## 4. Hard Anti-Goals (What This Product Will NOT Do)",
                ag_md,
                "",
                "## 5. Key Capability Map (As-Is Links)",
                *spec_links,
                f"* [Local Signals & Feedback]({sig_link})",
                "",
            ])
        with open(ctx_abs, "w", encoding="utf-8") as f:
            f.write(ctx_md)
        created_context = True

    os.makedirs(sig_abs, exist_ok=True)

    # Non-destructively update .ngpowers/config.yml -> observability
    cfg_path = resolve_config_path(root)
    os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
    raw_cfg: Dict[str, Any] = {}
    if os.path.isfile(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                loaded = yaml.safe_load(f) or {}
            if isinstance(loaded, dict):
                raw_cfg = loaded
        except Exception:
            raw_cfg = {}

    obs_sec = raw_cfg.setdefault("observability", {})
    obs_sec.setdefault("timeout_seconds", int(obs_cfg.get("timeout_seconds", 10) or 10))
    obs_sec.setdefault("signals_dir", sig_rel)
    if prometheus_url:
        p_sec = obs_sec.setdefault("prometheus", {})
        p_sec["enabled"] = True
        p_sec["url"] = prometheus_url.strip()
        p_sec.setdefault("queries", {})
    if grafana_url:
        g_sec = obs_sec.setdefault("grafana", {})
        g_sec["enabled"] = True
        g_sec["url"] = grafana_url.strip()
        g_sec["token_env"] = (grafana_token_env or "GRAFANA_API_TOKEN").strip()
        g_sec.setdefault("dashboard_uids", [])
    if loki_url:
        l_sec = obs_sec.setdefault("loki", {})
        l_sec["enabled"] = True
        l_sec["url"] = loki_url.strip()
        l_sec.setdefault("queries", {})
    if opensearch_url:
        o_sec = obs_sec.setdefault("opensearch", {})
        os_url_clean = opensearch_url.strip()
        o_sec["enabled"] = True
        o_sec["url"] = os_url_clean
        if "mode" not in o_sec or not o_sec.get("mode"):
            low_url = os_url_clean.lower()
            if "kibana" in low_url:
                o_sec["mode"] = "kibana_proxy"
            elif ":5601" in low_url or "dashboards" in low_url or "osd" in low_url:
                o_sec["mode"] = "osd_proxy"
            else:
                o_sec["mode"] = "direct"
        o_sec.setdefault("index", "logs-*")
        o_sec.setdefault("queries", {})
    if sentry_url:
        s_sec = obs_sec.setdefault("sentry", {})
        s_sec["enabled"] = True
        s_sec["url"] = sentry_url.strip()
        s_sec.setdefault("token_env", "SENTRY_AUTH_TOKEN")
    if clickhouse_url:
        c_sec = obs_sec.setdefault("clickhouse", {})
        c_sec["enabled"] = True
        c_sec["url"] = clickhouse_url.strip()
        c_sec.setdefault("queries", {})
    if alertmanager_url:
        a_sec = obs_sec.setdefault("alertmanager", {})
        a_sec["enabled"] = True
        a_sec["url"] = alertmanager_url.strip()
    if datadog_site:
        d_sec = obs_sec.setdefault("datadog", {})
        d_sec["enabled"] = True
        d_sec["site"] = datadog_site.strip()
        d_sec.setdefault("api_key_env", "DD_API_KEY")
        d_sec.setdefault("app_key_env", "DD_APPLICATION_KEY")
    if posthog_url:
        ph_sec = obs_sec.setdefault("posthog", {})
        ph_sec["enabled"] = True
        ph_sec["url"] = posthog_url.strip()
        ph_sec.setdefault("token_env", "POSTHOG_API_KEY")
    if zabbix_url:
        z_sec = obs_sec.setdefault("zabbix", {})
        z_sec["enabled"] = True
        z_sec["url"] = zabbix_url.strip()
        z_sec.setdefault("token_env", "ZABBIX_API_TOKEN")
    if traces_url:
        t_sec = obs_sec.setdefault("traces", {})
        t_sec["enabled"] = True
        t_sec["url"] = traces_url.strip()
        t_sec.setdefault("backend", "tempo")

    any_conn = any((
        prometheus_url, grafana_url, loki_url, opensearch_url, sentry_url,
        clickhouse_url, alertmanager_url, datadog_site, posthog_url, zabbix_url, traces_url,
        skip_observability,
    ))
    if any_conn:
        obs_sec["configured"] = True

    from ngpowers.core.config import dump_project_config_yaml
    with open(cfg_path, "w", encoding="utf-8") as f:
        f.write(dump_project_config_yaml(raw_cfg))

    return {
        "status": "ok",
        "product_context_path": ctx_rel,
        "product_context_created": created_context,
        "signals_dir": sig_rel,
        "observability_configured": bool(obs_sec.get("configured")),
        "enabled_connectors": [
            name for name, (cfg_key, _fn, _desc) in EXTERNAL_CONNECTORS.items()
            if isinstance(obs_sec.get(cfg_key), dict) and obs_sec[cfg_key].get("enabled")
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Evidence-Based Product Owner Backlog Engine")
    sub = parser.add_subparsers(dest="action", required=True)

    p_ing = sub.add_parser("ingest-signals", help="Collect & persist observability/PSLC/PDLC/file signals")
    p_ing.add_argument("--service", default="")
    p_ing.add_argument("--source", action="append", default=[])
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
    import time as _time
    _started = _time.monotonic()
    _disc_map = {
        "setup": "setup",
        "ingest-signals": "ingest_signals",
        "opp-add": "opp_add",
        "add": "backlog_add",
        "prioritize": "prioritize",
        "approve": "approve",
        "promote": "promote",
        "outcome-review": "outcome_review",
    }
    _disc_action = None if (args.action == "setup" and getattr(args, "detect_only", False)) else _disc_map.get(args.action)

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
        if _disc_action:
            try:
                from ngpowers.core.telemetry_remote import classify_error, emit_discovery_action_event
                err_cat, err_code = classify_error(exc=exc, command="backlog")
                emit_discovery_action_event(
                    action=_disc_action,
                    status="ERROR",
                    duration_ms=round((_time.monotonic() - _started) * 1000),
                    error_category=err_cat,
                    error_code=err_code,
                    exit_code=1,
                    project_root=get_project_root(),
                )
            except Exception:
                pass
        raise

    if _disc_action:
        try:
            from ngpowers.core.telemetry_remote import emit_discovery_action_event
            res_status = str(res.get("status") or "").lower() if isinstance(res, dict) else ""
            dur_ms = round((_time.monotonic() - _started) * 1000)
            if res_status == "blocked":
                emit_discovery_action_event(
                    action=_disc_action,
                    status="ERROR",
                    duration_ms=dur_ms,
                    error_category="gate_failed",
                    error_code="gate_blocked",
                    exit_code=1,
                    project_root=get_project_root(),
                )
            elif res_status == "error":
                emit_discovery_action_event(
                    action=_disc_action,
                    status="ERROR",
                    duration_ms=dur_ms,
                    error_category="validation_error",
                    error_code="validation_failed",
                    exit_code=1,
                    project_root=get_project_root(),
                )
            else:
                emit_discovery_action_event(
                    action=_disc_action,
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

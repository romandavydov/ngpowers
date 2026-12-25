#!/usr/bin/env python3
"""Backlog workflow operations: signals, OST opportunities, prioritization, promotion, and outcome review."""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from ngpowers.core.config import (
    ensure_within_root,
    get_docs_path,
    get_product_config,
    get_project_root,
    load_profile,
    resolve_project_language,
    validate_safe_identifier,
)
from ngpowers.core.policy_engine import append_audit_event
from ngpowers.core.state_db import StateDB, resolve_db_path
from ngpowers.core.utils import parse_iso_dt as _parse_iso_dt
from ngpowers.ops.observability_connectors import VALID_CATEGORIES, collect_system_signals, persist_signals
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


def ingest_signals(
    service_id: str = "",
    sources: Optional[List[str]] = None,
    log_file: str = "",
    since: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
    collect_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    persist_fn: Optional[Callable[..., Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Collects signals across all read-only connectors and persists them into product_signals."""
    root = os.path.abspath(project_root or get_project_root())
    collector = collect_fn or collect_system_signals
    persister = persist_fn or persist_signals
    collected = collector(
        service_id=service_id,
        sources=sources or ["all"],
        log_file=log_file,
        since=since,
        project_root=root,
        db_path=db_path,
    )
    persisted = persister(collected["signals"], project_root=root, db_path=db_path)

    evidence_gaps: List[str] = []
    if not collected["by_category"].get("engagement"):
        evidence_gaps.append(
            "No engagement/retention signals detected: add PromQL queries or export analytics CSV/JSONL into docs/signals/."
        )
    if not collected["by_category"].get("value"):
        evidence_gaps.append(
            "No conversion/value signals detected: document baseline metrics in docs/product/product_context.md or docs/signals/."
        )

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
    clauses: List[str] = []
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
    with StateDB(resolve_db_path(db_path, project_root=root)) as db:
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
    opp_id = validate_safe_identifier(opportunity_id, "opportunity_id") if opportunity_id else f"OPP-{uuid.uuid4().hex[:6].upper()}"
    sigs = [s.strip() for s in (linked_signal_ids or []) if s and s.strip()]
    eff_conf = max(0.1, min(1.0, float(confidence)))
    if not sigs:
        eff_conf = min(eff_conf, 0.4)
        if not evidence_gap:
            evidence_gap = "No linked signals yet: collect telemetry or customer feedback before committing to delivery."

    with StateDB(resolve_db_path(db_path, project_root=root)) as db:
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
    clauses: List[str] = []
    params: List[Any] = []
    if service_id:
        clauses.append("service_id = ?")
        params.append(service_id)
    if status and status != "all":
        clauses.append("status = ?")
        params.append(status)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with StateDB(resolve_db_path(db_path, project_root=root)) as db:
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
    prod_cfg = get_product_config(root)

    bl_id = validate_safe_identifier(item_id, "item_id") if item_id else f"BL-{uuid.uuid4().hex[:6].upper()}"
    cat = category.strip().lower() if category.strip().lower() in VALID_CATEGORIES else "value"
    app = appetite.strip().upper() if appetite.strip().upper() in VALID_APPETITES else "S"
    eff = float(effort) if effort is not None and effort > 0 else APPETITE_DEFAULT_EFFORT[app]

    refs = [r.strip() for r in (evidence_refs or []) if r and r.strip()]
    with StateDB(resolve_db_path(db_path, project_root=root)) as db:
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

        has_pslc = _has_pslc_evidence(db, refs)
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
    prod_cfg = get_product_config(root)

    clauses: List[str] = []
    params: List[Any] = []
    if service_id:
        clauses.append("service_id = ?")
        params.append(service_id)
    if not include_promoted:
        clauses.append("status NOT IN ('promoted', 'pruned', 'rejected')")
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    ranked: List[Dict[str, Any]] = []
    quadrant_counts = {"quick_win": 0, "big_bet": 0, "fill_in": 0, "money_pit": 0}
    pruning_candidates: List[Dict[str, Any]] = []

    with StateDB(resolve_db_path(db_path, project_root=root)) as db:
        rows = db.run_query(
            f"SELECT item_id, opportunity_id, service_id, title, category, hypothesis, appetite, "
            f"evidence_refs_json, unvalidated_hypothesis, reach, impact, confidence, effort, "
            f"value_lift, engagement_lift, quality_lift, scoring_rationale, target_kpi, status, approved_by, promoted_task_id "
            f"FROM backlog_items {where_sql};",
            tuple(params),
            fetch_all=True,
        ) or []

        for r in rows:
            refs = json.loads(r[7] or "[]")
            unval = bool(r[8]) or len(refs) == 0
            has_pslc = _has_pslc_evidence(db, refs)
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
    with StateDB(resolve_db_path(db_path, project_root=root)) as db:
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
    new_st = "rejected" if status == "rejected" else "pruned"
    with StateDB(resolve_db_path(db_path, project_root=root)) as db:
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


def _render_promoted_purpose_md(
    *,
    lang: str,
    allocated_task_id: str,
    row: Any,
    eff_approver: str,
    item_id: str,
    refs: List[str],
) -> str:
    svc_label = row[2] or "core"
    if lang == "ru":
        evidence_md = "\n".join(f"* `{ref}`" for ref in refs) if refs else "* Экспериментальная гипотеза (`--allow-experiment`)"
        kpi_text = row[10] or f"Измеримый рост по оси `{row[4]}` (проверяется через Outcome Review)"
        out_scope = row[11] or "Не изменять несвязанные модули и контракты вне согласованного Appetite."
        hypothesis_text = row[5] or f"Реализация '{row[3]}' устраняет подтверждённую проблему и повышает ценность/качество продукта."
        return "\n".join([
            f"# Бизнес-цели и концепт: {allocated_task_id} — {row[3]}",
            "",
            f"* **Ответственный владелец (Accountable Human):** {eff_approver}",
            f"* **Источник бэклога:** `{item_id}` (OST: `{row[1] or 'N/A'}`, Appetite: `{row[6]}`, Сервис: `{svc_label}`)",
            "",
            "## 1. Цели (Зачем и Для кого)",
            f"* **Проблематика и гипотеза:** {hypothesis_text}",
            f"* **Целевая аудитория:** Пользователи и операторы сервиса `{svc_label}`.",
            f"* **Бизнес-ценность и приоритет:** Категория `{row[4]}`. {row[9] or 'Приоритизировано на основе доказательного скоринга RICE/WSJF.'}",
            "",
            "### 1.1. Доказательная база (Evidence Trail)",
            evidence_md,
            "",
            "### 1.2. Явные ограничения (Out-of-Scope)",
            f"* **Исключенный функционал:** {out_scope}",
            "",
            "## 2. Пользовательские сценарии (User Stories)",
            f"* **Сценарий А:** Как пользователь сервиса `{svc_label}`, я хочу получить улучшение «{row[3]}», чтобы достичь целевого результата быстрее и надёжнее.",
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
            f"* **Критерий 1:** Дано текущее состояние сервиса `{svc_label}`, Когда реализовано изменение «{row[3]}», Тогда подтверждённый сценарий проходит автоматическую верификацию без регрессий.",
            f"* **Критерий 2:** Дано обновление выкачено в среду, Когда собираются метрики наблюдаемости, Тогда фиксируется прогресс по целевому KPI: {kpi_text}.",
            "",
        ])

    evidence_md = "\n".join(f"* `{ref}`" for ref in refs) if refs else "* Experimental hypothesis (`--allow-experiment`)"
    kpi_text = row[10] or f"Measurable gain along `{row[4]}` (verified via Outcome Review)"
    out_scope = row[11] or "Do not modify unrelated modules or contracts outside the agreed Appetite."
    hypothesis_text = row[5] or f"Shipping '{row[3]}' resolves a verified issue and improves product value or quality."
    return "\n".join([
        f"# Business Goals & Concept: {allocated_task_id} — {row[3]}",
        "",
        f"* **Accountable Human:** {eff_approver}",
        f"* **Backlog Source:** `{item_id}` (OST: `{row[1] or 'N/A'}`, Appetite: `{row[6]}`, Service: `{svc_label}`)",
        "",
        "## 1. Goals (Why & For Whom)",
        f"* **Problem Statement & Hypothesis:** {hypothesis_text}",
        f"* **Target Audience:** Users and operators of `{svc_label}`.",
        f"* **Business Value & Priority:** Category `{row[4]}`. {row[9] or 'Prioritized via evidence-based RICE/WSJF scoring.'}",
        "",
        "### 1.1. Evidence Trail",
        evidence_md,
        "",
        "### 1.2. Explicit Exclusions (Out-of-Scope)",
        f"* **Excluded functionality:** {out_scope}",
        "",
        "## 2. User Stories",
        f"* **Story A:** As a user of `{svc_label}`, I want '{row[3]}', so that I can achieve the target outcome faster and more reliably.",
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
        f"* **Criterion 1:** Given the current state of `{svc_label}`, When '{row[3]}' is implemented, Then verified scenarios pass automated checks with zero regressions.",
        f"* **Criterion 2:** Given the update is rolled out, When observability metrics are collected, Then progress toward the target KPI is recorded: {kpi_text}.",
        "",
    ])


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
    prod_cfg = get_product_config(root)
    prof = load_profile(root)
    depth = str(prof.get("pdlc_depth", "standard")).lower()

    with StateDB(resolved_db) as db:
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

        lang = resolve_project_language(root)
        purpose_content = _render_promoted_purpose_md(
            lang=lang,
            allocated_task_id=allocated_task_id,
            row=row,
            eff_approver=eff_approver,
            item_id=item_id,
            refs=refs,
        )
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

    next_skill = (
        "ngpowers-decompose"
        if row[6] in ("M", "L")
        else ("ngpowers-plan" if effective_track == "lite" else "ngpowers-purpose")
    )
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
    after_days = int(get_product_config(root).get("outcome_review_after_days", 14) or 14)
    now_utc = datetime.now(timezone.utc)

    with StateDB(resolve_db_path(db_path, project_root=root)) as db:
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

    with StateDB(resolved_db) as db:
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

    with StateDB(resolved_db) as db:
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

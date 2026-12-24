#!/usr/bin/env python3
"""Deterministic RICE / WSJF scoring, quadrant classification, and PSLC evidence helpers."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from ngpowers.core.state_db import StateDB

VALID_APPETITES = {"XS", "S", "M", "L"}
APPETITE_DEFAULT_EFFORT = {"XS": 0.5, "S": 1.0, "M": 3.0, "L": 6.0}
VALID_VERDICTS = {"outcome_verified", "iterate", "sunset", "inconclusive"}


def _slugify(text: str, max_words: int = 4) -> str:
    tokens = re.findall(r"[a-zA-Z0-9]+", (text or "").lower())
    if not tokens:
        return "product_item"
    return "_".join(tokens[:max_words])[:40]


def _token_set(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-zA-Zа-яА-ЯёЁ0-9]{3,}", (text or "").lower())}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / float(len(a | b))


def _has_pslc_evidence(db: StateDB, refs: List[str]) -> bool:
    """Return True when any evidence ref is a PSLC incident/ops/problem ref or a pslc_ops signal."""
    if not refs:
        return False
    if any(str(r).upper().startswith(("INC-", "OPS-", "PROBLEM:")) for r in refs):
        return True
    placeholders = ", ".join("?" for _ in refs)
    pslc_cnt = db.run_query(
        f"SELECT COUNT(*) FROM product_signals WHERE signal_id IN ({placeholders}) AND source_type = 'pslc_ops';",  # nosec: parameterized '?' placeholders only
        tuple(refs),
        fetch_all=False,
    )
    return bool(pslc_cnt and int(pslc_cnt[0] or 0) > 0)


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

# Continuous Discovery, OST & Deterministic Scoring Reference

## 1. Opportunity Solution Tree (OST) Rules

1. **Outcome First:** Never propose a feature without naming the target metric (`Value`, `Engagement`, or `Quality/Reliability`) from `product.context_file` (default `docs/product/product_context.md`).
2. **Two-Step Synthesis:** Snapshot each raw signal source independently first (logs, metrics, tracker, PSLC, user feedback). Then cluster across sources by underlying user pain or operational failure mode, not literal keywords.
3. **Avoid Solution-in-Disguise:** Never frame a pre-selected feature as an Opportunity. State the observable problem or unmet need before branching into solutions.
4. **Compare >= 2 Solutions:** For every priority Opportunity, evaluate a lightweight experiment (`XS`/`S` Appetite) alongside any full capability (`M`/`L` Appetite).
5. **Assumption Mapping:** Identify the riskiest assumption across four dimensions before delivery:
   - *Desirability:* Do users actually experience this pain and want this outcome?
   - *Usability:* Can users complete the flow without friction or confusion?
   - *Feasibility:* Does `As-Is` architecture support it within Appetite without SLO regressions?
   - *Viability:* Does it fit business goals, infrastructure cost, and security/compliance policies?

## 2. Deterministic Scoring Formulas (`ngpowers backlog`)

- **Valid `--category` enum:** `value`, `engagement`, `quality`, `reliability`, `ux_friction`, `tech_debt` (unknown values silently fall back to `value`).
- **RICE:** `rice_score = round((max(reach, 1.0) * clamp(impact, 0.25, 3.0) * effective_confidence) / max(effort, 0.25), 2)`
  - `impact`: `0.25` (minimal), `0.5` (low), `1.0` (medium), `2.0` (high), `3.0` (massive).
  - `effective_confidence`: `clamp(confidence, 0.1, 1.0)`; automatically capped at `<= 0.5` when `unvalidated_hypothesis` is true.
- **Multi-Axis Lift (`1..10`):** normalized weights from `.ngpowers/config.yml -> product.weights` (defaults: `0.4 / 0.3 / 0.3`):
  - `weighted_lift = w_value * value_lift + w_engagement * engagement_lift + w_quality * quality_lift`
- **WSJF Proxy:** `wsjf_score = round((weighted_lift * effective_confidence * urgency_multiplier) / max(effort, 0.25), 2)`
  - `urgency_multiplier = 1.35` when `category in ("reliability", "quality")` OR linked to PSLC evidence (`INC-*`, `OPS-*`, `PROBLEM:*` refs, or `product_signals.source_type = 'pslc_ops'`). Otherwise `1.0`.
- **Composite Score (`product.scoring_model`):**
  - `rice`: `composite_score = rice_score`
  - `wsjf`: `composite_score = wsjf_score`
  - `hybrid` (default): `composite_score = round(wsjf_score * 10.0 + min(rice_score, 500.0) * 0.2, 2)`

## 3. Portfolio Quadrants & Pruning

Thresholds evaluated deterministically in `compute_item_scores`:
- `high_value = (weighted_lift >= 6.0 and effective_confidence >= 0.45) or (composite_score >= 35.0)`
- `low_effort = effective_effort <= 2.0 or appetite in ("XS", "S")`

| Quadrant | Criteria | Recommended PO Action |
| :--- | :--- | :--- |
| **`quick_win`** | `high_value` and `low_effort` | Fast-track HITL approval & promote to PDLC |
| **`big_bet`** | `high_value` and not `low_effort` | Validate riskiest assumption first; promote via `ngpowers-decompose` *(when enabled)* |
| **`fill_in`** | not `high_value` and `low_effort` | Batch into polish sprints when capacity permits |
| **`money_pit`** | not `high_value` and not `low_effort` | **Prune / Reject** (`ngpowers backlog prune`) or radically reduce Appetite |

## 4. Evidence Gate Policy (`POL-PROD-001`)

| `pdlc_depth` | `evidence_count == 0` on `backlog promote` | Behavior |
| :--- | :--- | :--- |
| **`lite`** | Advisory warning | Allows promotion with `unvalidated_hypothesis` warning logged |
| **`standard` / `strict`** | Enforced gate | Blocks promotion unless real `evidence_refs` are attached OR `--allow-experiment` is explicitly confirmed by `accountable_human` |

## 5. Anti-Synthetic-Persona & Anti-Gaming Guardrails

- **No Synthetic Persona Collapse:** LLM-generated user panels compress variance toward agreeable average viewpoints and miss skeptical edge cases. Never treat simulated interviews as evidence.
- **No Sycophancy Loops:** AI assistants naturally agree with embedded assumptions. Never accept AI praise or rephrasing as validation.
- **No Confidence Inflation:** Never raise `confidence` based on AI consensus. Anchor `confidence` strictly to empirical telemetry, incident counts, or verified past user behavior.
- **No RICE/WSJF Gaming:** Do not inflate `reach`, `impact`, or `value_lift` without naming the backing signal or baseline metric.
- **Missing Signals Protocol:** Mark `evidence_gap`, keep `confidence <= 0.4`, and propose either:
  1. Adding a missing analytics/Prometheus metric, OR
  2. Running 3–5 real Mom-Test user questions about past concrete behavior (never "Would you use X?").

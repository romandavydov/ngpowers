# Continuous Discovery, OST & Deterministic Scoring Reference (2026)

## 1. Opportunity Solution Tree (OST) Rules
1. **Outcome First:** Never propose a feature without naming the target metric (`Value`, `Engagement`, or `Quality/Reliability`) from `docs/product/product_context.md`.
2. **Problem Before Solution:** Cluster raw signals (`product_signals`) by underlying user intent or operational failure mode, not literal keywords.
3. **Compare >= 2 Solutions:** For every priority Opportunity, evaluate at least a lightweight experiment (`XS`/`S` Appetite) alongside any full-featured option (`M`/`L` Appetite).
4. **Assumption Mapping:** Identify the riskiest assumption across four dimensions before delivery:
   - *Desirability:* Do users actually experience this pain / want this outcome?
   - *Usability:* Can users complete the flow without friction or confusion?
   - *Feasibility:* Does `As-Is` architecture support it within Appetite without SLO regressions?
   - *Viability:* Does it fit business goals, infrastructure cost, and security/compliance policies?

## 2. Deterministic Scoring Formulas (`backlog_engine.py`)
- **RICE:** `rice = (reach * impact * confidence) / max(effort, 0.25)`
  - `impact`: `0.25` (minimal), `0.5` (low), `1.0` (medium), `2.0` (high), `3.0` (massive)
  - `confidence`: `0.1..1.0` (automatically capped at `<= 0.5` when `unvalidated_hypothesis = 1`)
- **Multi-Axis Lift (`1..10`):** weighted blend configurable in `.ngpowers/config.yml -> product.weights`:
  - `weighted_lift = w_value * value_lift + w_engagement * engagement_lift + w_quality * quality_lift` (defaults: `0.4 / 0.3 / 0.3`)
- **WSJF Proxy:** `wsjf = (weighted_lift * confidence * urgency_multiplier) / max(effort, 0.25)`
  - `urgency_multiplier = 1.35` when linked to open PSLC reliability risks or SLO Error Budget burn (`reliability` category or PSLC signals), else `1.0`.
- **Composite Score:** blends normalized RICE + WSJF so high-reliability PSLC fixes and high-engagement product bets compete fairly in a single prioritized queue.

## 3. Portfolio Quadrants & Pruning
| Quadrant | Criteria | Recommended PO Action |
| :--- | :--- | :--- |
| **`quick_win`** | High composite value, `effort <= 2.0` (`XS`/`S`) | Fast-track HITL approval & promote to PDLC |
| **`big_bet`** | High composite value, `effort > 2.0` (`M`/`L`) | Validate riskiest assumption first; promote via `ngpowers-decompose` |
| **`fill_in`** | Moderate value, `effort <= 2.0` | Batch into polish sprints when capacity permits |
| **`money_pit`** | Low composite value, `effort > 2.0` | **Prune / Reject** or radically reduce Appetite |

## 4. Evidence Gate Policy (`POL-PROD-001`)
| `pdlc_depth` | `evidence_count == 0` on `backlog promote` | Behavior |
| :--- | :--- | :--- |
| **`lite`** | Advisory warning | Allows promotion with `unvalidated_hypothesis` warning logged |
| **`standard` / `strict`** | Enforced gate | Blocks promotion unless real `evidence_refs` are attached OR `--allow-experiment` is explicitly confirmed by `accountable_human` |

## 5. Anti-Synthetic-Persona Guardrails
- Never invent fictional user quotes or pretend to run interviews with AI personas to raise `confidence`.
- When signals are missing, mark `evidence_gap`, keep `confidence <= 0.4`, and propose either:
  1. Adding a missing analytics/Prometheus metric, OR
  2. Running 3–5 real Mom-Test user questions (asking about past concrete behavior, never "Would you use X?").

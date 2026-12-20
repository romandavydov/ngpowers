# Backlog Item: [BL-ID] [Title]

* **Status:** `proposed` | `needs_validation` | `approved` | `promoted` | `pruned`
* **Linked Opportunity (OST):** `[OPP-ID]`
* **Service / Component:** `[service_id]`
* **Category:** `value` | `engagement` | `quality` | `reliability` | `ux_friction` | `tech_debt`
* **Shape Up Appetite:** `XS` | `S` | `M` | `L`
* **Portfolio Quadrant:** `quick_win` | `big_bet` | `fill_in` | `money_pit`
* **Accountable Human:** [Name]

---

## 1. Product Hypothesis
* **If we** [ship this concrete change],
* **for** [target user segment],
* **then** [target Value / Engagement / Quality metric] will improve by [expected delta],
* **because** [causal mechanism addressing the pain point].

## 2. Evidence Trail
> [!IMPORTANT]
> Without concrete evidence, the item is flagged `unvalidated_hypothesis = true` and blocked from `standard`/`strict` delivery unless explicitly promoted with `--allow-experiment`.

* `[SIG-...]` [Source: Prometheus / Grafana / Loki / `docs/signals/...` / PSLC `INC-...` / `service_spec.md`]

## 3. Deterministic Scoring (RICE / WSJF / Composite)
* **Reach:** `[number]` | **Impact:** `[0.25-3.0]` | **Confidence:** `[0.1-1.0]` | **Effort:** `[person-weeks / points]`
* **Impact Axes (1-10):** Value=`[N]`, Engagement=`[N]`, Quality/Reliability=`[N]`
* **RICE Score:** `[X]` | **WSJF Score:** `[Y]` | **Composite Score:** `[Z]`
* **Priority Rationale:** [Why this ranks above or below alternatives]

## 4. INVEST & Boundaries (Out-of-Scope)
* [ ] **Independent / Valuable / Estimable / Small (within Appetite) / Testable**
* **Out-of-Scope:** [Explicit exclusions]
* **Target KPI for Outcome Review (14 days post-release):** [Metric + measurement method]

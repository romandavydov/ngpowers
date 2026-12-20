# Opportunity Solution Tree (OST)

* **Period / Focus:** [YYYY-Q#]
* **Target Outcome (from `product_context.md`):** [Concrete metric and delta, e.g., raise Activation Rate from 34% to 45%]
* **Accountable Human:** [Name]

```mermaid
flowchart TD
    OUT["Outcome: Target product metric"]
    OPP1["OPP-1: Verified user pain / friction 1"]
    OPP2["OPP-2: Verified user pain / friction 2"]
    SOL1A["Option A: Minimal experiment (Appetite: S)"]
    SOL1B["Option B: Full feature (Appetite: M)"]
    EXP1["Validate riskiest assumption"]

    OUT --> OPP1
    OUT --> OPP2
    OPP1 --> SOL1A --> EXP1
    OPP1 --> SOL1B
```

---

## 1. Verified Opportunities

### [OPP-1] [User pain / barrier statement]
* **Segment:** [Target segment]
* **Evidence:**
  * `[SIG-...]` [Link to Grafana / Prometheus / Loki / PSLC / `docs/signals/` / `service_spec.md`]
* **Evidence Gaps (`evidence_gap`):** [Unmeasured signals, user questions, or missing instrumentation]

#### Alternative Solutions (minimum 2 options before committing)
| Option | Description | Appetite | Value / Engagement / Quality | Riskiest Assumptions | Cheap Experiment Pre-Build |
| :--- | :--- | :---: | :--- | :--- | :--- |
| **A (Minimal)** | [Short description] | `XS` / `S` | [Expected effect] | [Key assumption] | [1-3 day validation] |
| **B (Full)** | [Short description] | `M` / `L` | [Expected effect] | [Key assumption] | [Prototype / Feature Flag / Canary] |

---

## 2. Feature Pruning / Kill-List Candidates
| Feature / Module | Signal (low adoption / high maintenance / hotspots) | Recommended Action |
| :--- | :--- | :--- |
| [Module / Feature] | [Evidence from metrics / `state.db` / PSLC] | [Simplify / Merge / Deprecate] |

---
name: ngpowers-business-alignment
description: 'Align technical requirements (PRD) with business goals, user value, ROI, scope boundaries, and SLA metrics. Triggers: business alignment, prd review, roi check.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Business Alignment Review

Review protocol for `ngpowers-product-owner` (`.ngpowers/agents/ngpowers-product-owner.md`, or executed inline when omitted by `agent_roster: lean`) to validate that `purpose.md`, PRD, and architecture specifications deliver measurable user/business value with justified complexity and cross-artifact consistency.

## 1. Core Objectives

- **Value Verification:** Every technical requirement MUST map to a clear user benefit, engagement lift, quality/reliability gain, or business metric (e.g., lower transaction latency, higher activation/retention, reduced compute cost).
- **Evidence & Strategy Alignment:** Verify that the feature traces back to `docs/product/product_context.md` (North Star / quarterly bets), does not violate `Anti-Goals`, and carries real evidence (or an explicit experiment appetite).
- **Scope & Appetite Control:** Prevent scope creep; enforce KISS, Shape Up Appetite (`XS/S/M/L`), and prioritize minimal viable increments over speculative architecture.
- **Tech Debt & Quality Balance:** Weigh quick wins against long-term maintainability and open PSLC reliability risks (`ops_feedback_events`).

## 2. Evaluation Criteria

### A. Key Metrics Impact
- [ ] **Conversion & Business Outcomes:** Does this feature directly improve target product metrics, conversion, or core throughput?
- [ ] **SLA & Quality Compliance:** Does it improve availability, API latency, error rate, or address recurring PSLC incidents?
- [ ] **Engagement & UX Clarity:** Are user flows simple, accessible, and free of visual noise or redundant steps?

### B. Cross-Artifact Alignment Checklist (Pre-Coding Gate)
- [ ] **Product Context ↔ Purpose:** Goals and `Out-of-Scope` in `purpose.md` match `product_context.md` and `Anti-Goals`.
- [ ] **Purpose ↔ PRD / Delta Spec:** Every functional requirement and `SCN-*` scenario traces to a business goal or reliability invariant (no orphan gold-plating).
- [ ] **PRD ↔ Architecture & Appetite:** Chosen technical design fits the agreed Shape Up Appetite without hidden cross-service coupling.
- [ ] **Analytics & Outcome Readiness:** Target KPI and telemetry events are defined so Post-Release Outcome Review (`ngpowers backlog outcome-review`) can verify impact.

### C. Complexity & ROI
- [ ] **Complexity-to-Value Ratio:** Is engineering effort justified by business impact? (e.g., complex WebSocket infrastructure is justified only when real-time updates are strictly required).
- [ ] **Infrastructure Cost:** Avoid cost spikes (e.g., storing unrotated, uncompressed high-frequency logs in the primary transactional DB).

## 3. Business Alignment Report Format

```markdown
### Business Alignment Report

* **Feature Name**: [Name]
* **Metrics Impact**: [e.g., higher conversion, lower CPU usage]
* **Development Effort**: [Low / Medium / High]

#### Notes & Risks
1. *[Note 1]*
2. *[Note 2]*

#### Verdict
- **[ ] APPROVED**: Ready for implementation.
- **[ ] REVISION REQUIRED**: Over-engineered or unclear business value. Return to analyst.
```

## 4. Grill-Me Clarification Gate

When business goals or target metrics are ambiguous:
- Recommend running `/ngpowers-grill-me` to resolve open questions, OR
- Ask 3–4 focused chat questions covering goals, expected traffic, and SLA before approval.

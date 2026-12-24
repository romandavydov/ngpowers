---
incident_id: "{incident_id}"
service_id: "{service_id}"
severity: "{severity}"
env: "{env}"
commander: "{commander}"
status: "{status}"
created_at: "{created_at}"
mitigated_at: "{mitigated_at}"
approved_by: "{approved_by}"
---

# Blameless Postmortem: {incident_id} — {title}

> **Principle:** Focus on systemic causes, guardrails, and missing feedback loops — never on blaming individuals.

## 1. Executive Summary & Impact
- **Service:** `{service_id}` (`{env}`)
- **Severity:** `{severity}`
- **Customer / Business Impact:** {impact_summary}
- **Suspected Release / ChangePassport:** `{suspected_passport_id}`
- **Mitigation Runbook:** `{mitigation_runbook_id}`

## 2. Timeline (UTC)
{timeline_markdown}

## 3. Root Cause Analysis (5 Whys)
- **Root Cause:** {root_cause}
- **RCA Confidence:** High | Medium | Low | Inconclusive *(verify evidence; never guess)*
- **Observed Error Signatures:**
{signatures_markdown}
- **Affected Files / Components:**
{affected_files_markdown}

## 4. Contributing Factors
- **Detection:** How was the issue detected and why did it take that long?
- **Mitigation:** What slowed down or accelerated recovery?
- **Prevention:** What pre-deploy check, ORR item, or test was missing?

## 5. Action Items & PDLC Closure
- [ ] Lock regression scenario `SCN-OPS-{incident_id}` into Living BDD Spec (`ngpowers bridge emit-feedback`).
- [ ] Add automated regression test covering the exact failure mode.
- [ ] Update or promote Runbook and Knowledge Mesh documentation.

| Action Item | Type | Owner | Due Date | Task / Runbook ID | Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Add regression test / `SCN-OPS-{incident_id}` | Prevent | `@owner` | `YYYY-MM-DD` | `TASK-ID` | open |
| Update detection alert or runbook | Detect / Mitigate | `@owner` | `YYYY-MM-DD` | `RB-ID` | open |

---
name: ngpowers-pslc-incident
description: 'Day 2 incident FSM (SEV1-SEV4), mitigation-first recovery, 5 Whys postmortems, problems, and SCN-OPS-* closure. Triggers: incident, postmortem, инцидент, постмортем.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Day 2 Incident Command, Postmortems & Problem Management (`ngpowers-pslc-incident`)

End-to-end operational response protocol turning production disruptions into verified recovery, blameless organizational learning, and permanent regression guards in PDLC.

## 1. Severity Classification & Mitigation-First Rule

| Severity | Definition | Response Posture |
| :--- | :--- | :--- |
| **SEV1** | Complete outage or Tier-0 revenue/data-integrity impact | Immediate Mitigation-First (rollback / failover), dedicated Commander, mandatory Blameless Postmortem |
| **SEV2** | Major degradation or SLO breach affecting subset of users | Rapid triage + rollback/runbook mitigation, Blameless Postmortem |
| **SEV3** | Minor localized issue with workaround | Standard triage, track for recurrence (Problem Management) |
| **SEV4** | Cosmetic or non-urgent operational alert | Log and batch into backlog / Knowledge Mesh |

**Golden Rule:** During active SEV1/SEV2, **restore service first** (rollback, traffic shift, controlled restart) — perform deep root cause analysis *after* customer impact is mitigated.

## 2. Full Incident Lifecycle FSM

`open -> triaged -> mitigating -> mitigated -> postmortem_pending -> closed`

1. **Open Incident:**
   ```bash
   ngpowers incident open --service <svc> --severity sev2 --env prod --title "<symptom>" --commander <name> --json
   ```
2. **Multi-Source Triage (populates timeline, signatures, ChangePassport, Runbooks & Knowledge Mesh):**
   ```bash
   ngpowers incident triage --id <INC-ID> --log-file <path> --files <suspected_files...> --json
   ```
3. **ACP-Gated Mitigation (Runbook or Two-Phase Hotfix):**
   - Via Runbook (always dry-run first, then pass approved `--hitl-token` in prod):
     ```bash
     ngpowers incident mitigate --id <INC-ID> --runbook <rb_id> --env prod --dry-run --json
     ngpowers incident mitigate --id <INC-ID> --runbook <rb_id> --env prod --hitl-token <HITL-XXXX> --json
     ```
   - Via emergency code hotfix (two-phase, zero test bypass):
     `ngpowers hotfix --action start` -> fix + regression test -> `ngpowers hotfix --action close --test-cmd "..."`
4. **Blameless Postmortem (5 Whys & Systemic Action Items):**
   - Draft postmortem from `templates/postmortem.md` (auto-indexed into Knowledge Mesh):
     ```bash
     ngpowers incident postmortem --id <INC-ID> --root-cause "<systemic_cause>" --json
     ```
   - Review with team and record human approval (tracks Slide-19 incident-to-postmortem SLA):
     ```bash
     ngpowers incident postmortem --id <INC-ID> --approve --approver <lead> --json
     ```
5. **Close Incident & Lock Regression into PDLC:**
   ```bash
   ngpowers incident close --id <INC-ID> --category reliability_risk --json
   ```
   Automatically emits an `OpsFeedbackEvent` -> generates `[ADDED] SCN-OPS-<INC-ID>` Delta SDD spec -> registers Knowledge Mesh lineage -> runs Problem recurrence detection.

## 3. Problem Management (Eliminating Chronic Minor Defects)

Prevent "eternal minor defects" by clustering recurring incidents sharing signatures or affected files:
```bash
ngpowers problem detect --service <svc> --json
ngpowers problem problem-list --service <svc> --json
ngpowers problem problem-update --id <PRB-ID> --status known_error --runbook <workaround_rb> --task <PDLC-TASK> --json
ngpowers problem resolve --id <PRB-ID> --json
```
Any recurring problem (`recurrence_count >= 2`) **MUST** either have an approved workaround runbook or an active linked PDLC task before being deprioritized.

## 4. Guardrails & Failure Handling

- **MUST NOT** execute production mitigation runbooks without running `--dry-run` first and receiving an approved `--hitl-token`, and **MUST NOT** skip regression tests during emergency hotfixes.
- **Missing or failed inputs:** If incident ID, service name, or log files are missing, or any `ngpowers incident` / `ngpowers problem` command exits non-zero, stop and report the exact error before mutating state or closing the incident.

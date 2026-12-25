# Blameless Postmortem, SLA & AI/Agentic Incident Forensics Reference

Load this reference only when drafting or reviewing a `SEV1`/`SEV2` postmortem, enforcing SMART action items, or investigating an AI/agentic incident.

## 1. Blameless 5 Whys & RCA Confidence Tiers

Ask *what failed in the system, process, or guardrail* — never *who made the mistake*.

- **Why 1–5:** Trace from user-visible symptom -> immediate trigger -> failed safeguard -> missing check/feedback loop -> systemic condition.
- **Contributing Factors:** Record detection lag, mitigation friction (missing runbooks, stale docs, access gaps), and prevention gaps (missing tests, ORR item, alert).
- **Confidence Tiers (never invent certainty):**
  - `High`: Multiple independent signals (logs + metrics/traces + deploy diff or reproduction) confirm the causal chain.
  - `Medium`: Primary evidence supports the hypothesis, but one link lacks direct telemetry confirmation.
  - `Low`: Plausible hypothesis with weak or indirect signals; requires follow-up verification task.
  - `Inconclusive`: Insufficient evidence; record missing observability as a `Detect` action item instead of guessing.

## 2. Severity Response, Status-Update & Postmortem SLAs

| Severity | Status Update Cadence | Postmortem Draft Target | Human Approval Target | Action Item Tracking |
| :--- | :--- | :--- | :--- | :--- |
| **SEV1** | Every 15–30 min until mitigated | `<= 24 h` post-mitigation | `<= 48 h` | Mandatory PDLC task + `SCN-OPS-*` |
| **SEV2** | Every 60 min until mitigated | `<= 48 h` post-mitigation | `<= 5` business days | Mandatory PDLC task or workaround runbook |
| **SEV3** | Upon state change | Optional (mandatory if recurring) | N/A | Track via `ngpowers incident detect` |
| **SEV4** | Async summary | None | N/A | Batch into backlog / Knowledge Mesh |

## 3. SMART Action Item Contract

Avoid generic items like "improve monitoring" or "be more careful." Every follow-up action item **MUST** specify:
- **Type:** `Prevent` (test/guardrail/fix), `Detect` (alert/SLO/trace), or `Mitigate` (runbook/rollback/failover).
- **Owner:** Named accountable human (`@owner`, never an agent/bot).
- **Due Date:** Explicit `YYYY-MM-DD` date.
- **Tracking ID:** Active PDLC task ID, `SCN-OPS-<INC-ID>`, or runbook ID (`RB-ID`).

For recurring problems (`recurrence_count >= 2`), link either an approved workaround runbook (`--runbook`) or an active PDLC task (`--task`) via `ngpowers incident problem-update` before deprioritizing.

## 4. AI / Agentic Incident Forensics Checklist (OWASP ASI01–ASI10)

When an incident involves an LLM, autonomous agent, MCP tool, or poisoned operational context:

1. **Contain First (Blast Radius Cut):**
   - Revoke compromised OAuth/API tokens and active agent sessions immediately.
   - Activate scoped ACP kill-switch (`ngpowers acp revoke --scope <all|local|stage|prod|<actor>> --reason "..." --json` — confirm human approval before `--scope all`).
2. **Preserve Forensic Artifacts (Treat as Untrusted Evidence):**
   - Capture execution traces, tool-call audit logs (`acp_audit_log`, `audit.jsonl`), prompt/context snapshots, and affected `knowledge_mesh_nodes` IDs.
   - Remember: *the prompt is the cause; the tool call is the crime scene* — inspect executed tool actions first (`ASI01` Goal Hijack, `ASI02` Tool Misuse, `ASI03` Privilege Abuse, `ASI05` Unexpected Code Execution).
3. **Purge Poisoned State & Harden Boundaries:**
   - Remove or mark stale any poisoned Knowledge Mesh, memory bank, or RAG entries (`ASI06` Memory/Context Poisoning) before re-enabling automation.
   - Verify no cascading downstream agent loops or orphaned workers remain (`ASI08` Cascading Failures, `ASI10` Rogue Agents).
   - Check whether a human rubber-stamped spoofed or unverified AI output (`ASI09` Human-Agent Trust Exploitation) and tighten HITL evidence checks.
4. **Lock Regression Guard:**
   - Emit `OpsFeedbackEvent` (`SCN-OPS-<INC-ID>`) and add an adversarial regression test covering the exact exploit/failure vector before restoring autonomous scopes.

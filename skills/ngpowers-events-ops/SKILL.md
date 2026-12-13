---
name: ngpowers-events-ops
description: 'Work with the ngpowers-events backlog: review recommendation cards, run Event Doctor, and pick ide_inbox items into an isolated worktree. Triggers: events inbox, events review, events doctor.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Event-Driven Backlog & Doctor Operations

Use this skill when the developer asks to triage overnight alerts, inspect deduplicated event groups, approve or override agent recommendations, or investigate Event Doctor findings.

---

## 1. Morning Triage Workflow (Zero Noise)

1. Check daemon health, budget, and any crash/reboot notices:
   - MCP: `ngpowers_events(action="status")` or CLI: `ngpowers events status --json`.
2. Inspect the priority-ordered backlog (highest `priority_score` first, already compressed by burst coalescing and storm breaker):
   - MCP: `ngpowers_events(action="inbox")` or CLI: `ngpowers events inbox`.
3. Inspect pending **Agent Proposals (Recommendation Cards)** and precision stats (`P5`):
   - MCP: `ngpowers_events(action="proposals")` or CLI: `ngpowers events proposals --json` / `ngpowers events review`.
   - Present each proposal concisely to the human with its confidence, rationale, historical collision count (`0 collisions`), and recommended action before calling `ngpowers_events(action="decide", params=...)`. Never silently activate `SHADOW` dedup rules without explicit human confirmation.

---

## 2. Picking an Item for IDE Solving (`ide_inbox`)

1. Retrieve the compact brief, representative Reservoir samples, and recent `proposal_feedback`:
   - MCP: `ngpowers_events(action="pick", params={"target_id": "<GRP-ID or INB-ID>"})` or CLI: `ngpowers events pick <ID> --json`.
2. Start the fix in an isolated `git worktree` (never directly in a dirty main checkout), write a **failing reproduction test first (RED)**, implement the fix, run full verification (`test-honesty`, `owasp-scan`, `code-review`), and link the task/PR commit SHA back to the error group so Release-Aware deduplication suppresses old-version errors until deployment completes.

---

## 3. Running Episodic Event Doctor & Handling Alerts

Run `ngpowers_events(action="doctor")` or `ngpowers events doctor --json` whenever:
- A fix has been deployed to prod and you want to verify no **Post-Deploy Zombie** (`REGRESSION_OR_OVERDEDUP`) remains.
- You suspect over-deduplication (**Bucket Entropy** marks broad rules `SUSPECT` and proposes `rollback_dedup_rule`).
- A connector went quiet (**Dead-Man's Switch** detects `AUTH_EXPIRED` or `CONNECTOR_SILENT_ANOMALY`).
- A service lacks build-version publishing (**Release-Visibility Auto-Audit** creates an `observability_gap` PDLC proposal).

If an emergency occurs, trigger the global Kill-Switch immediately via `ngpowers acp revoke --scope all` or create `.ngpowers/STOP_DAEMON`.

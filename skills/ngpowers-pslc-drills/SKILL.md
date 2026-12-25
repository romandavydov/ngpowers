---
name: ngpowers-pslc-drills
description: 'Run No-AI GameDay drills and track manual task quotas against AI skill atrophy (AI-PSLC). Triggers: GameDay, No-AI drill, учения, анти-деградация.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# GameDays, No-AI Emergency Drills & Skill Retention (`ngpowers-pslc-drills`)

Prevent human skill degradation — both **deskilling** (senior atrophy) and **never-skilling** (junior gap) — as automation rises across ACP `R2–R5`. If the LLM, MCP layer, or automation plane fails during an outage, engineers **MUST** still diagnose and recover services manually.

## Preconditions
- `.ngpowers/state.db` is initialized and target `service_id` exists in `service_catalog`.
- A named human GameDay commander and participating engineer (`--engineer`, rotated across senior and junior engineers) are assigned.
- Target environment is isolated `stage` or tabletop mode, with `steady_state`, `blast_radius`, and `abort_condition` written down before any fault injection.

## 1. Anti-Degradation Policy & Compliance Status (`R0` Read-Only)

Thresholds live in `.ngpowers/config.yml -> pslc.anti_degradation`:
- `manual_task_quota_pct` (default `15%`): minimum share of manual tasks.
- `no_ai_drill_interval_days` (default `30`): maximum days between **passed** No-AI drills.

Inspect compliance and history (read-only):
```bash
ngpowers drill status [--service <svc>] [--window-days 30] --json
ngpowers drill list [--service <svc>] --limit 20 --json
```
Tracker semantics:
- `manual_task_pct` combines `manual_task` + `ai_assisted_task` entries plus non-cancelled `tasks` rows (counting `effort_mode='manual'`, settable via `ngpowers db init-task|create-item|update-phase --effort-mode manual`).
- When `has_task_data: false`, `manual_task_pct: 100.0` and `quota_met: true` represent a Day-0 baseline (not proven maturity), while `overdue_drill: true`.
- Only `no_ai_drill` rows with `--outcome passed` clear `overdue_drill`; `failed` or `partial` drills stay overdue.

## 2. Deterministic No-AI GameDay Procedure

### Phase 1 — Scenario Design & Safety Contract
Pick a `tier0_critical` or `tier1_high` service and define:
1. `steady_state` (baseline error rate, latency, health probe)
2. `blast_radius` (exact staging target; never `protected_processes`)
3. `abort_condition` (numeric threshold or time cap triggering immediate stop)

*Read [references/drill-scenarios.md](references/drill-scenarios.md) only when designing a new GameDay scenario (including AI/MCP outage, corrupted RCA, kill-switch MTTC, or `release_artifact` tabletop drills).*

### Phase 2 — Strict No-AI Execution (Human-Only, AI Offline)
1. Optionally isolate staging ACP (requires explicit human confirmation):
   ```bash
   ngpowers acp revoke --scope stage --reason "Scheduled No-AI GameDay drill" --json
   ```
   **Scope caveat:** `--scope stage` blocks `env=stage` ACP checks (`acp check`, `runbook exec --env stage`, `release` on `stage`) and mutating CLI/MCP calls passing `--env stage`. Calls without `--env stage` (including non-`stage` CLI commands, Kanban board, and event daemon) remain active. **MUST NOT** run `--scope all` without explicit human approval because it stops all parallel repo automation.
2. The participating engineer troubleshoots **without AI chat or executable YAML runbooks**:
   - Cluster/server runtimes (`kubernetes`, `docker_compose`, `docker_swarm`, `systemd`): native tools (`kubectl`, `docker`, `psql`, `curl`, raw logs/metrics, static runbooks).
   - `release_artifact` / `local_dev` runtimes: tabletop exercise, manual release rollback/checksum verification, and local log inspection.
3. Capture **TTD**, **TTM** (and **MTTC** for kill-switch drills), plus missing docs or permission gaps.
4. **Mandatory cleanup (human-only `acp restore`, execute even if the drill aborts or fails):**
   Ask the accountable human operator to run:
   ```bash
   ngpowers acp restore --scope stage --approver <human_name> --json
   ```
   Then verify:
   ```bash
   ngpowers acp status --json
   ```
   Verify `active_kill_switches` contains no leftover drill entry.

### Phase 3 — Post-Drill Recording & Gap Closure (Human-Confirmed)
1. Record the honest drill outcome (`passed | partial | failed`):
   ```bash
   ngpowers drill record --type no_ai_drill --engineer <name> --service <svc> \
     --scenario "<DRILL-ID>" --outcome <passed|partial|failed> \
     --notes "TTD=2m TTM=11m; redacted gaps" --json
   ```
2. Log both manual and AI-assisted routine ops tasks so quota ratios stay accurate:
   ```bash
   ngpowers drill record --type manual_task --engineer <name> --service <svc> \
     --scenario "<summary>" --outcome passed --json
   ngpowers drill record --type ai_assisted_task --engineer <name> --service <svc> \
     --scenario "<summary>" --outcome passed --json
   ```
3. Close stale runbook/doc gaps in Knowledge Mesh (always resolve `<KM-ID>` first):
   ```bash
   ngpowers knowledge stale --service <svc> --json
   ngpowers knowledge query --service <svc> --query "<topic>" --json
   ngpowers knowledge review --id <KM-ID> --reviewer <name> --notes "<DRILL-ID>" --json
   ```
4. Re-check compliance before finishing:
   ```bash
   ngpowers drill status --service <svc> --json
   ```

## 3. Output Contract (Bounded Scorecard, `<= 40` lines)
Report the drill result in Markdown with these fields only:
- **Drill ID / Service & Tier / Engineer / Runtime Mode**
- **Steady-State & Abort Condition**
- **Metrics:** `TTD`, `TTM`, `MTTC` (if kill-switch drill)
- **Outcome:** `passed | partial | failed`
- **ACP Cleanup Verified:** `yes` / `no` (from `ngpowers acp status --json`)
- **Gaps & Updated KM-IDs**
- **Post-Drill Status:** `overdue_drill`, `manual_task_pct`, `has_task_data`

## 4. Edge Cases & Failure Handling (Fail-Closed)
- **Abort condition breached:** stop fault injection immediately -> ask the accountable human to run `ngpowers acp restore --scope stage --approver <human_name> --json` -> verify via `ngpowers acp status --json` -> record `--outcome failed` (never `passed`) -> list gaps.
- **Non-zero CLI exit or missing `.ngpowers/state.db` / `service_catalog`:** stop and report the exact error; never fabricate compliance status.
- **ORR visibility:** `ngpowers service orr` emits a non-blocking advisory warning for `tier0_critical`/`tier1_high` services when `overdue_drill: true`; treat `overdue_drill: true` or `quota_met: false` as an operational risk item in sprint planning and ORR reviews.

## 5. Scope Boundaries & Safety (`MUST NOT`)
- **MUST NOT** inject faults in `prod` without explicit human commander sign-off, change window, steady-state baseline, and abort condition.
- **MUST NOT** target `protected_processes`, give troubleshooting hints during Phase 2, or record `no_ai_drill` without human confirmation.
- **MUST NOT** put secrets, tokens, or PII into `--notes`.
- **MUST NOT** call `ngpowers acp restore` on the agent's own authority or pass agent identities as `--approver`.
- **Delegate instead (profile-scoped, when enabled):** live `SEV1–SEV4` outages -> `ngpowers-pslc-incident` (when enabled); executable YAML runbooks and general ACP/HITL operations -> `ngpowers-pslc-runbooks` (when enabled); Knowledge Mesh SLA curation -> `ngpowers-pslc-knowledge` (when enabled); Day 0 ORR gate and Day N sunset -> `ngpowers-pslc-service-readiness` (when enabled); polyglot code resilience audits -> `ngpowers-architecture-resilience-audit` (profile-scoped, when enabled).

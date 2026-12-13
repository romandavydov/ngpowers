---
name: ngpowers-pslc-drills
description: 'Anti-Degradation, GameDays, and No-AI Emergency Drills (AI-PSLC): prevent human engineering skill atrophy under high AI autonomy via manual task quotas, structured No-AI fault drills, and fallback readiness audits.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# GameDays, No-AI Emergency Drills & Skill Retention (`ngpowers-pslc-drills`)

Operational resilience discipline preventing human skill degradation as AI autonomy increases (`R2 -> R5`). If the LLM, MCP layer, or automation plane fails during a major outage, engineers **MUST** still be able to diagnose and recover production systems manually.

## 1. Anti-Degradation Policy Thresholds

Configured in `.ngpowers/config.yml -> pslc.anti_degradation`:
- `manual_task_quota_pct` (default `15%`): minimum share of engineering/ops tasks solved manually without AI autopilot.
- `no_ai_drill_interval_days` (default `30` days): maximum allowed interval between recorded No-AI emergency drills.

Check live compliance anytime:
```bash
ngpowers drill status --json
```
(Or via MCP tool `ngpowers_ops(action="drill_status")`.)

## 2. Running a Structured No-AI Emergency Drill (GameDay)

### Phase 1 — Scenario Design (Staging or Tabletop)
Pick a realistic failure mode tied to a `tier0_critical` or `tier1_high` service:
- Primary DB connection pool saturation or lock storm
- Redis / cache failover or network partition
- Bad deployment rollout requiring manual rollback without AI triage
- Upstream dependency timeout cascade or expired TLS certificate

### Phase 2 — Execution Constraints (Strict No-AI)
1. Optionally activate ACP Kill-Switch on the staging scope to simulate full AI unavailability:
   ```bash
   ngpowers acp revoke --scope stage --reason "Scheduled No-AI GameDay drill" --json
   ```
2. The participating engineer diagnoses the failure using **only native tools** (`kubectl`, `docker`, `psql`, `curl`, raw logs/metrics, static runbooks) without AI chat or autonomous runbooks.
3. Measure time-to-detect (TTD), time-to-mitigate (TTM), and any undocumented gaps in runbooks or access permissions.
4. Restore staging ACP scope upon drill completion:
   ```bash
   ngpowers acp restore --scope stage --json
   ```

### Phase 3 — Record Outcome & Close Gaps
```bash
ngpowers drill record --type no_ai_drill --engineer <name> --service <svc> \
  --scenario "<DRILL-ID>" --outcome passed --notes "Mitigated manually in 11m; updated rollback doc" --json
```
For routine manual tasks contributing to the manual mastery quota:
```bash
ngpowers drill record --type manual_task --engineer <name> --service <svc> \
  --scenario "<task_summary>" --outcome passed --json
```

## 3. Drill Follow-Up Rules
- Every drill that uncovers stale docs or broken rollback steps **MUST** update the corresponding Knowledge Mesh node (`ngpowers knowledge review`) or Runbook before closing the GameDay.
- Treat `overdue_drill: true` or `quota_met: false` as an operational risk item during sprint planning and ORR reviews.

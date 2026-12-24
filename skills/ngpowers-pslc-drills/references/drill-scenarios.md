# No-AI GameDay Drill Scenario Catalog

Use these tool-agnostic templates only when designing a new GameDay scenario in Phase 1. Define concrete numeric thresholds for your target service (`orders-api`, `checkout-svc`, `web-ui`) before injecting any fault.

## Scenario Matrix

| Drill ID | Runtime | Steady-State | Fault | Abort Condition | Success Signal |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `DRILL-DB-POOL` | cluster / server | Error rate `< 0.5%`, DB active conns `< 70%`, p99 within SLO | Saturate staging DB pool or hold test row locks | Staging healthcheck fails `> 3m` or leaks to shared DB | Manual isolation + recovery with native DB/log tools; gap noted |
| `DRILL-CACHE-FAILOVER` | cluster / server | Cache hit ratio stable, p99 within SLO | Trigger primary cache failover or isolate replica in `stage` | Error rate `> 5%` for `> 2m` after failover window | Service recovers via failover/fallback without AI triage |
| `DRILL-MANUAL-ROLLBACK` | cluster / server | Latest green release passing smoke probes | Deploy known-bad config/version marker to `stage` | Smoke probe fails `> 5m` past planned TTM cap | Manual rollback restores baseline + verified health endpoint |
| `DRILL-TLS-CASCADE` | cluster / server | Upstream TLS valid, timeout rate `< 0.5%` | Inject upstream latency/timeout or staging expired test cert | Unintended upstream/shared service impact | Engineer isolates bottleneck, mitigates, logs cert/alert gaps |
| `DRILL-AI-PLANE-OUTAGE` | any (incl. tabletop) | Normal triage/runbook flow healthy | Disable LLM/MCP access for participant (offline chat + static runbooks) | Drill blocks scheduled team release window | Engineer diagnoses and mitigates from raw telemetry + static docs |
| `DRILL-CORRUPTED-RCA` | any (incl. tabletop) | Engineer cross-checks raw telemetry before acting | Inject a plausible but false RCA hint (OWASP `ASI09` check) | Not applicable (tabletop / read-only staging) | Engineer disconfirms false hint using raw logs/metrics |
| `DRILL-KILLSWITCH-MTTC` | any (incl. tabletop) | Agent scope active in isolated `stage` harness | Trigger simulated rogue-agent containment; measure **MTTC** | Containment affects non-target repo/service | All 4 primitives verified within target window (<= 60s goal) |

## Notes by Scenario Type

### Kill-Switch 4-Primitive Verification (`DRILL-KILLSWITCH-MTTC`)
Measure **Mean Time to Contain (MTTC)** across:
1. **Execution halt:** stop target agent process/automation runner.
2. **Token/credential revocation:** invalidate scoped agent/HITL tokens.
3. **Scope isolation:** verify blocked `stage` ACP actions (note: `acp revoke --scope stage` blocks `env=stage` ACP/runbook/release checks and mutating CLI/MCP calls passing `--env stage`; calls without `--env stage`, board, and daemon remain active).
4. **Queue & state check:** confirm no pending in-flight jobs execute post-revoke and preserve audit logs before restoring.

### `release_artifact` / `local_dev` Tabletop Adaptation
When `pslc.runtime.mode` is `release_artifact` or `local_dev`, skip container/cluster faults and run a bounded tabletop or local-sandbox drill:
- Manually verify release checksum/signature and execute documented artifact rollback steps.
- Inspect local logs/CLI diagnostics without LLM assistance or MCP tools.
- Verify offline access to static runbooks, credentials procedure, and rollback contacts.

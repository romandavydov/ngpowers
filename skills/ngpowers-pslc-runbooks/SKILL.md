---
name: ngpowers-pslc-runbooks
description: 'Executable YAML runbooks and ACP control plane: protected-process guard, AST conditions, HITL tokens, auto-rollback. Triggers: runbook, hitl token, ранбук, плейбук.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Executable YAML Runbooks & ACP Control Plane (`ngpowers-pslc-runbooks`)

Operational execution protocol for `.ngpowers/runbooks/{base,custom,dynamic}/` and framework templates (`templates/runbooks/`), enforced through **Agent Control Plane (ACP)** (`ngpowers acp`).

## 1. Built-In Base Runbook Library

Inspect available runbooks for a service:
```bash
ngpowers runbook list --service <service_id> --json
```
Standard templates shipped out of the box:
- `base-service-restart` — safe restart with protected-process check, Knowledge lookup, health verify & auto-rollback
- `base-release-rollback` — deployment rollback with post-rollback SLO verification
- `base-db-lock-diagnostics` — read-only (`R0`/`R1`) DB lock & pool diagnostics
- `base-container-diagnostics` — read-only (`R0`/`R1`) container/pod OOM & CrashLoop inspection
- `base-post-deploy-verify` — post-release smoke & SLO threshold verification

## 2. Graph Node Architecture

Runbooks are executable YAML graphs sharing runtime context `ctx`:
- `trigger` — records event origin and target service
- `context_fetch` — loads `service_catalog` metadata (`tier`, `owner`, `slo`, `lifecycle_stage`) and optional read-only command output into `ctx`
- `knowledge_lookup` — queries Knowledge Mesh for caveats/known errors into `ctx.knowledge_hits`
- `condition` — evaluates safe AST expressions (`==`, `!=`, `<`, `>`, `in`, `not in`, `and`, `or`) with `on_false: skip | fail | escalate`
- `acp_action` — enforces ACP `R0–R5` + `service_tier` + single-use HITL token; captures output and declares `rollback_cmd` + `auto_rollback: true`
- `post_verify` — validates actual recovery; if verification fails and `auto_rollback: true`, automatically executes `rollback_cmd` and records `rollback_status` in `acp_audit_log`
- `escalate` — escalates failed execution to `service_catalog.owner` / on-call SRE

## 3. Safe Execution & Single-Use HITL Token Protocol

1. **Always simulate first (`--dry-run`):**
   ```bash
   ngpowers runbook exec --id <runbook_id> --service <svc> --process <proc> --env prod --dry-run --json
   ```
2. **Request live execution (triggers `WAITING_HITL` in `prod` or for `tier0_critical`):**
   ```bash
   ngpowers runbook exec --id <runbook_id> --service <svc> --process <proc> --env prod --json
   ```
   The output contains a single-use `approval_token` (`HITL-...`) with configurable TTL (`pslc.hitl_token_ttl_minutes`).
3. **Human approval via ACP:**
   ```bash
   ngpowers acp approve --token HITL-XXXX --approver <human_name> --rollback-plan "<verified_plan>" --json
   ```
4. **Execute live with the approved token (strictly bound to `(resource, env)`, single-use, TTL-enforced):**
   ```bash
   ngpowers runbook exec --id <runbook_id> --service <svc> --process <proc> --env prod --hitl-token HITL-XXXX --json
   ```

## 4. Dynamic Runbook Promotion & Canary Circuit Breaker

1. **Propose (`CANDIDATE`):**
   ```bash
   ngpowers runbook propose --id dyn-<name> --service <svc> --cmd "<action>" --rollback "<rollback>" --verify-cmd "<health_check>" --json
   ```
2. **Validate via `--dry-run`** (mandatory; live execution returns `BLOCKED_CANDIDATE` until dry-run + human review).
3. **Human Promotion (`APPROVED`):**
   ```bash
   ngpowers runbook approve --id dyn-<name> --approver <service_owner> --json
   ```
4. **Canary Auto-Demotion:** 2 consecutive `verified_failed` / `DENY` records automatically demote the runbook to `DEMOTED_HITL`.
5. **Emergency Kill-Switch & Status:**
   ```bash
   ngpowers acp status --json
   ngpowers acp revoke --scope all --reason "Anomaly detected" --json
   ngpowers acp restore --scope all --json
   ```

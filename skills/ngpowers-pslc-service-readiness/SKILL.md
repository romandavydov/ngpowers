---
name: ngpowers-pslc-service-readiness
description: 'Day 0 Operational Readiness Review (ORR) and Day N Service Sunset lifecycle (AI-PSLC): Git-as-Code service passports, dependency/blast-radius graphs, SLO error budget governance, and safe service decommissioning gates.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Day 0 Operational Readiness Review (ORR) & Day N Sunset (`ngpowers-pslc-service-readiness`)

Operational lifecycle protocol governing a service from **Day 0** (entering production readiness) through **Day N** (error budget governance, deprecation, and safe decommissioning).

## 1. Service Lifecycle FSM

Every tracked service in `.ngpowers/state.db` (`service_catalog`) progresses through explicit stages:

`incubating -> ready -> active -> degraded -> deprecated -> decommissioned`

- A service **MUST NOT** transition to `active` until its Operational Readiness Review (`orr_status`) is `passed`.
- A service **MUST NOT** transition to `decommissioned` while active `downstream_consumers`, open `incidents`, or open `problems` remain.

## 2. Day 0: Service Passport & Operational Readiness Review (ORR)

### Step 1 — Define Service Passport as Code (or Auto-Bootstrap)
Bootstrap runtime connectors, tailored runbooks, and service passports in one command:
```bash
ngpowers pslc onboard --apply --json
```
Or author a Git-versioned YAML passport in `.ngpowers/services/<service_id>.yml` from `templates/service_passport.yml` (or `templates/service_passport_release_artifact.yml` for CLI/library/desktop projects) declaring:
- `owner` and `tier` (`tier0_critical` | `tier1_high` | `tier2_standard` | `tier3_internal`)
- `slo` (`availability_pct`, `latency_p99_ms`, `error_rate_pct`) and `error_budget_policy` (`window_days`, `burn_freeze_threshold_pct`)
- `dependencies.upstream` and `dependencies.downstream_consumers`
- `protected_processes` (stateful daemons never restarted automatically)
- `runbook_refs` (approved runtime-tailored YAML runbooks from `templates/runbooks/profiles/<runtime>/`, avoiding `base-*` stubs for `tier0`/`tier1` in cluster/server runtimes)
- `rollback_plan_ref` (must point to an existing runbook/doc)
- `observability` (`health_endpoint`, `metrics_endpoint`, `dashboard_ref`, `alerts_ref`)
- `disaster_recovery` (`rpo_minutes`, `rto_minutes`, `backup_verified_at` — mandatory for `tier0`/`tier1` in cluster/server runtimes)

Sync one or all passports into `state.db`:
```bash
ngpowers service sync --json                        # syncs all .ngpowers/services/*.yml
ngpowers service sync --file .ngpowers/services/api.yml --json
```

### Step 2 — Run Deterministic ORR Gate (7 Criteria)
```bash
ngpowers service orr --service <service_id> --strict --json
```
*(Or MCP tool `ngpowers_ops(action="orr")`.)*
The gate deterministically verifies:
1. **Ownership & Bus-Factor** (`bus_factor >= 2` for `tier0`/`tier1` in team modes; automatically relaxed to `>= 1` when `governance.org_mode: solo` or overridden via `pslc.orr.min_bus_factor` / passport `min_bus_factor`)
2. **SLO & Error Budget Policy**
3. **Rollback Plan Existence & DR (RPO/RTO)** *(DR relaxed for `pslc.runtime.mode: release_artifact` / `local_dev`)*
4. **Dependencies & Protected Processes**
5. **Approved Executable Runbooks** (all `runbook_refs` resolve and are `APPROVED`; warns when `tier0`/`tier1` links only `base-*` stubs on cluster/server runtimes)
6. **Observability Contract** (`health_endpoint` + `alerts_ref`/`dashboard_ref`; adapted for `release_artifact` / `local_dev`)
7. **Zero Unmitigated Critical Ops Debt** (no open SEV1 incidents or unresolved problems)

If `pslc.orr_enforcement` in `.ngpowers/config.yml` is unset (`""`), ask the operator to configure one of `strict_only | always | advisory | off` (or run `ngpowers reconfigure`).

### Step 3 — Inspect Dependency Topology & Blast Radius
```bash
ngpowers service graph --service <service_id> --json
```
*(Or MCP tool `ngpowers_ops(action="graph")`.)*
Always inspect `transitive_downstream_blast_radius` before approving architectural changes, maintenance windows, or deprecation timelines.

## 3. Day N: Error Budget Governance & Safe Sunset

### Error Budget Check
```bash
ngpowers service slo-status --service <service_id> --json
```
*(Or MCP tool `ngpowers_ops(action="slo")`.)*
- When `budget_exhausted: true`, enforce a **Release Freeze** on feature launches and prioritize reliability / problem remediation tasks.

### Deprecation & Decommissioning Protocol
1. Author a sunset migration plan document and declare deprecation:
   ```bash
   ngpowers service deprecate --service <service_id> --sunset-plan docs/sunset.md --json
   ```
2. Notify and migrate every consumer returned in `consumers_to_migrate`.
3. Verify zero open incidents/problems and clear downstream consumers from passports, then run the sunset gate:
   ```bash
   ngpowers service decommission --service <service_id> --json
   ```
   On pass, the service transitions to `decommissioned` and all linked Knowledge Mesh nodes are automatically archived.

## 4. Anti-Patterns to Block
- Promoting a `tier0_critical` service to `active` without `RPO`/`RTO` or with `bus_factor == 1`.
- Referencing non-existent rollback docs or `CANDIDATE` dynamic runbooks in production passports.
- Decommissioning a service without verifying downstream consumers via `ngpowers service graph`.

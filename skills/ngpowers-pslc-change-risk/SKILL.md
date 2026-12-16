---
name: ngpowers-pslc-change-risk
description: Day 1 pre-deploy 6-factor change risk scoring (tier, blast radius, incident hotspots, migrations, error budget) and SLO post-deploy verification.
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Day 1 Change Risk Assessment & Post-Deploy Verification (`ngpowers-pslc-change-risk`)

Pre-release risk analysis and post-deployment verification protocol preventing unsafe production rollouts and catching regressions immediately after deployment.

## 1. Pre-Deploy Change Risk Assessment (6 Deterministic Factors)

Run before merging or deploying any production or high-impact staging change (automatically detects changed files across both single-repo and polyrepo `components.*` workspaces):
```bash
ngpowers change assess --service <service_id> --base <target_branch> --env prod --rollback <ref> --json
```
Or run the composite **Day 1 Pre-Deploy Gate** (combines `bridge warnings` + `change assess` + deterministic CI exit codes: `0` allow/dry-run, `2` HITL unless `--allow-high-risk`, `3` hard `RELEASE_FREEZE`):
```bash
ngpowers change pre-deploy --service <service_id> --env prod --json
```
*(Or via MCP tool `ngpowers_ops(action="change_assess")`.)*
Before production deployment, execute enabled E2E contours at **L3 Release Gate** (`ngpowers triage-qa api-e2e --tier release` / `ngpowers triage-qa playwright --tier release` when enabled in `verify.testing_tiers`) so full regression runs at release without slowing feature PR cycles.

The engine computes a transparent `0–100` score across 6 operational dimensions:
1. **Service Tier (`tier0_critical` .. `tier3_internal`)**
2. **Transitive Downstream Blast Radius** (`service_catalog` dependency graph)
3. **Incident Hotspot Overlap** (changed files overlapping historical `ops_feedback_events` / `incidents`)
4. **High-Risk Change Patterns** (SQL DDL/migrations, Dockerfile/K8s/Helm/Terraform, auth/security/billing paths)
5. **Open Ops Debt & Error Budget Burn** (unresolved `problems` or exhausted SLO Error Budget)
6. **Safety-Net Deficit** (missing `rollback_plan`, unpassed `ORR`)

### Decision Matrix & Rollout Strategy

| Risk Level | Score | Recommended Gate | Required Rollout Discipline |
| :--- | :---: | :--- | :--- |
| **LOW** | `0–24` | `AUTO_ALLOW` | Standard rolling deploy + automated smoke probe |
| **MEDIUM** | `25–49` | `HOTL` / `HITL` (prod) | Progressive rollout + post-deploy log & SLO check |
| **HIGH** | `50–74` | `HITL` | Mandatory human sign-off, explicit rollback command, canary observation window |
| **CRITICAL** | `75–100` | `HITL` | Staged canary + on-call standby + verified DB backward-compatibility |
| **Budget Exhausted** | any (prod) | `RELEASE_FREEZE` | Block feature release; allow only reliability fixes / rollbacks / security patches |

## 2. Release Recording & Post-Deploy Verification Gate

Use the composite **Day 1 Post-Deploy Gate** (records deployment -> fetches connector logs if specified -> verifies SLO/health -> publishes `ChangePassport` without overwriting `service_catalog`):
```bash
ngpowers change post-deploy --service <service_id> --task <TASK-ID> --env prod \
  --connector <name> --verify-cmd "<health_probe_cmd>" --json
```
Or execute each step individually:
1. Record the deployment in telemetry:
   ```bash
   ngpowers metrics record-deploy --service <service_id> --task <TASK-ID> --env prod --status succeeded --json
   ```
2. Immediately validate post-deploy health, SLO metrics, and fresh logs:
   ```bash
   ngpowers change verify-deploy --service <service_id> --deployment-id <DEP-ID> \
     --verify-cmd "<health_probe_cmd>" --log-file <post_deploy.log> \
     --observed-error-rate 0.05 --observed-p99-ms 180 --json
   ```
   *(Or MCP tool `ngpowers_ops(action="verify_deploy")`.)*
3. **If `status == "DEGRADED"`:**
   - Do **not** wait or hope metrics self-correct when SLO limits are breached.
   - Follow `recommended_rollback` (dry-run -> ACP HITL approval -> execute) and open an incident via `ngpowers incident open`.
4. **Unified Deploy & Rollout Protocol (K8s/Talos, Compose/Swarm, Bare-Metal `systemd`, Jenkins/Bitbucket):** Follow [references/deploy-and-rollout-protocol.md](references/deploy-and-rollout-protocol.md) (mandatory Artifact Readiness Pre-Flight Gate before GitOps/symlink updates + automated rollback on `ErrImagePull`/`DEGRADED`). Ready-to-use CI snippets live in `templates/ci/` (`deploy-pslc-gate.ps1`, `deploy-pslc-gate.sh`, `makefile-pslc-gate.mk`, `github-actions-pslc.yml`, `gitlab-ci-pslc.yml`).

## 3. Anti-Patterns to Block
- Deploying changes that touch historical incident hotspot files without checking `ngpowers bridge warnings --service <svc>` (or MCP tool `ngpowers_ops(action="bridge_warnings")`).
- Shipping destructive SQL migrations without running `ngpowers triage-db` and verifying rollback compatibility.
- Skipping post-deploy verification after `HIGH`/`CRITICAL` releases.

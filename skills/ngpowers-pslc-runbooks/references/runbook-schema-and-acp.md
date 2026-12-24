# Runbook Schema, Profile Templates & ACP Reference

Load this reference only when authoring custom/dynamic runbooks, inspecting the 12 runtime profile templates, or debugging ACP/HITL error codes.

## 1. Template Library

### Built-In Base Stubs (`templates/runbooks/`)

All 5 base templates execute `echo` placeholders and exist for dry-run wiring and structural examples until runtime-specific templates are generated.

| `runbook_id` | Purpose | Action `op` (`R`-level) | `auto_rollback` |
| :--- | :--- | :--- | :--- |
| `base-service-restart` | Safe restart with protected check & health verify | `restart_service` (`R3`) | `true` |
| `base-release-rollback` | Deployment rollback with post-rollback verify | `rollback_release` (`R3`) | `false` |
| `base-db-lock-diagnostics` | Read-only DB lock & pool diagnostics | `diagnose_db_locks` (`R1`) | unset (`false`) |
| `base-container-diagnostics` | Read-only pod/container OOM & CrashLoop check | `read_container_events` (`R0`) | unset (`false`) |
| `base-post-deploy-verify` | Post-release smoke & health probe check | `read_health_probe` (`R0`) | unset (`false`) |

### Runtime Profile Templates (`templates/runbooks/profiles/`)

Rendered into `.ngpowers/runbooks/custom/` by `ngpowers pslc onboard --apply --json` (not returned by `runbook list` until rendered).

| Runtime Profile | Template File | Rendered Custom File |
| :--- | :--- | :--- |
| `kubernetes` | `kubernetes/k8s_service_restart.yml` | `{service}-restart.yml` |
| `kubernetes` | `kubernetes/k8s_release_rollback.yml` | `{service}-rollback.yml` |
| `kubernetes` | `kubernetes/k8s_post_deploy_verify.yml` | `{service}-verify.yml` |
| `docker_compose` | `docker_compose/compose_service_restart.yml` | `{service}-restart.yml` |
| `docker_compose` | `docker_compose/compose_release_rollback.yml` | `{service}-rollback.yml` |
| `docker_compose` | `docker_compose/compose_post_deploy_verify.yml` | `{service}-verify.yml` |
| `docker_swarm` | `docker_swarm/swarm_service_restart.yml` | `{service}-restart.yml` |
| `docker_swarm` | `docker_swarm/swarm_release_rollback.yml` | `{service}-rollback.yml` |
| `systemd` | `systemd/systemd_service_restart.yml` | `{service}-restart.yml` |
| `systemd` | `systemd/systemd_release_rollback.yml` | `{service}-rollback.yml` |
| `release_artifact` / `local_dev` | `release_artifact/artifact_release_verify.yml` | `{service}-verify.yml` |
| `release_artifact` / `local_dev` | `release_artifact/artifact_release_rollback.yml` | `{service}-rollback.yml` |

## 2. YAML Graph Nodes & Runtime Context (`ctx`)

| Node `type` | Behavior & Key Fields |
| :--- | :--- |
| `trigger` | Records event origin and target service (`service_id`). |
| `context_fetch` | Loads `service_catalog` into `ctx` (`service_owner`, `service_criticality`, `service_tier`, `service_slo`, `service_rollback_ref`, `lifecycle_stage`). Optional read-only `command` runs via `shell=False` and writes `{nid}_rc`, `{nid}_stdout` (redacted/sanitized, truncated to 300 chars). |
| `knowledge_lookup` | Queries Knowledge Mesh (limit 3) and stores sanitized nodes in `ctx.knowledge_hits` and count in `ctx.knowledge_count`. |
| `condition` | Safe AST evaluator (`eval_safe_condition`, no `eval()`). Supports `==`, `!=`, `<`, `<=`, `>`, `>=`, `in`, `not in`, `and`, `or`, `not`, dict attribute access (`ctx.key`), subscript access (`ctx['key']`), and list/tuple/set literals. `on_false: skip | fail | escalate`. |
| `acp_action` | Evaluates ACP `R0–R5` + `service_tier` + kill-switch + HITL token. `auto_rollback` defaults to **`false`**. Captures `{nid}_rc` and redacted `{nid}_stdout`. If `command` exits non-zero, execution stops immediately (`FAILED`) without running `post_verify` or `auto_rollback`. |
| `post_verify` | Runs `command` via `post_action_verify` (`shell=False`, output redacted and truncated to 400 chars). On failure, runs `rollback_cmd` if `auto_rollback: true` (node-level overrides `acp_action`) and records `rollback_status` in `acp_audit_log`. |
| `escalate` | Records escalation target (`ctx.service_owner` or `oncall-sre`) and `rollback_outcome` when `failed` is `True`. |

Additional `ctx` keys available in `condition` expressions: `runbook_id`, `service_id`, `target_process`, `target_env`, `dry_run`, `protected_processes`, `canary_demoted`, `params`.

## 3. ACP `R0–R5` Risk Mapping & Environment Defaults

Default keyword risk (`DEFAULT_ACTION_RISK` in `ngpowers/core/acp_gate.py`; `irreversible` always upgrades to `R5`; unknown ops default to `R2`):

- `R0`: `read`, `query`, `triage`
- `R1`: `diagnose`, `suggest`
- `R2`: `patch` (and unknown actions)
- `R3`: `restart`, `rollback`
- `R4`: `scale`, `deploy`
- `R5`: `migrate`, `delete`, `drop` (or any `reversibility: irreversible`)

Default `pslc.environments` (`templates/config.yml`):

| Env | `max_autonomy` | `hitl_required` | `require_rollback_plan` |
| :--- | :--- | :--- | :--- |
| `local` | `R5` | `false` | `false` |
| `stage` | `R4` | `false` | `false` |
| `prod` | `R2` | `true` | `true` |

Decision matrix (`evaluate_acp_action`):

- **`DENY`**: active kill-switch; OR `tier0_critical` in `prod` with `reversibility: irreversible`; OR `req_rank > max_rank` with `reversibility: irreversible` in `prod`.
- **`REQUIRE_HITL`**: `force_hitl=True` (e.g., canary demotion); OR `req_rank > max_rank`; OR `hitl_required` and `req_rank >= 2`; OR `tier0_critical` in `prod` and `req_rank >= 2`; OR `require_rollback_plan` with empty rollback plan and `req_rank >= 2`.
- **`ALLOW`**: all remaining requests within the environment autonomy ceiling.

## 4. `verify_hitl_token` Error Codes

| Code | Meaning | Recovery |
| :--- | :--- | :--- |
| `MISSING_TOKEN` | Empty `--hitl-token`. | Pass token returned by `WAITING_HITL`/`DEMOTED_HITL`. |
| `UNKNOWN_TOKEN` | Token not found in `acp_audit_log`. | Re-request live execution to mint a valid token. |
| `TOKEN_NOT_APPROVED` | Token exists but human has not approved yet. | Wait for human to run `ngpowers acp approve`. |
| `TOKEN_ALREADY_CONSUMED` | Single-use token already used. | Never replay; request a new token. |
| `TOKEN_EXPIRED` | Token exceeded `pslc.hitl_token_ttl_minutes`. | Re-request live execution and ask human to approve fresh token. |
| `TOKEN_SCOPE_MISMATCH` | `(resource, env)` does not match token scope. | Replay with exact original `--service`/`--process`/`--env`. |
| `TOKEN_ACTION_MISMATCH` | Runbook `op` does not match approved `action_name`. | Request approval for the exact runbook/action being executed. |
| `TOKEN_REF_MISMATCH` | Artifact digest or commit SHA mismatch (`release`). | Re-approve against the exact release ref. |

## 5. Direct ACP CLI Reference

Note: both `ngpowers acp` and `ngpowers runbook` live in CLI group `ops`.

```bash
# Dry-check autonomy decision without running a runbook
ngpowers acp check --actor agent --op restart_service --resource orders-api --env prod --rollback-plan "kubectl rollout undo deployment/orders-api" --json

# Record post-action verification directly against an action_id (shell=False)
ngpowers acp verify --action-id ACT-XXXXXXXX --verify-cmd "kubectl rollout status deployment/orders-api --timeout=120s" --json
```

[English](11-cicd-release-bridge-and-verdict.md) | [Русский](11-cicd-release-bridge-and-verdict.ru.md)

# Case 11: CI/CD Release Bridge (`ngpowers release`) & `ReleaseVerdict v1`

**Context:** A team ships services (for example `orders-api`, `web-ui`) through an external CI/CD system and wants AI agents to trigger promotions, wait for completion at **0 LLM tokens**, inspect `<= 2 KB` failure summaries, and roll back safely **without** direct cluster-admin access or local `docker build` fallbacks.

**Operating model:** **Thin Agent, Fat Deterministic Pipeline** + **Build Once, Promote by Digest**. Immutable artifacts (`sha256:...` OCI digests or checksum-verified packages) promote inside isolated CI fast-lane runners, while `ngpowers release` enforces pre-deploy risk scoring, ACP `R2` HITL tokens, zero-token waiting, CI log triage, and automatic `state.db` ingestion.

**Supported presets:** `pslc-supervised`, `pslc-autonomous`, `e2e-standard`, `e2e-strict` (CLI-first default, `0` Turn-0 MCP tools; exposed automatically under `mcp_mode: bridge`).

---

## Step 0. Install NGPowers, Configure Per-Env `runtime_mode` & Scoped CI Credentials

Install NGPowers and declare per-environment runtimes plus the CI provider in `.ngpowers/config.yml`. Store only the **ENV variable name** (`token_env`) — never literal tokens:

```bash
ngpowers install --dir . --preset e2e-standard --env antigravity cursor --non-interactive
export GITLAB_TOKEN="your-scoped-token"
```

```yaml
pslc:
  runtime:
    mode: "kubernetes"
    deploy_target: "ci"
  ci:
    provider: "gitlab_ci" # github_actions | gitea_actions (gitea/forgejo/gitverse) | gitlab_ci | jenkins | bitbucket_pipelines | custom_cli
    base_url: "https://ci.example.com"
    project: "demo-org/orders-api"
    default_workflow: "job_name:promote-to-prod" # omit or override to "" per service to trigger POST /pipeline
    default_ref: "main" # optional override; falls back to git.target_branch, then "main"
    batch_mode: "per_service" # per_service | single_pipeline
    batch_service: "" # optional orchestrator key under pslc.ci.services
    services_var: "" # optional alias env var alongside NGP_SERVICES (e.g. "SERVICES")
    token_env: "GITLAB_TOKEN"
    poll_interval_sec: 10
    watch_timeout_sec: 900
  environments:
    local:
      runtime_mode: "docker_compose"
      max_autonomy: "R5"
      hitl_required: false
    stage:
      runtime_mode: "kubernetes"
      max_autonomy: "R4"
      hitl_required: false
    prod:
      runtime_mode: "kubernetes"
      max_autonomy: "R2"
      hitl_required: true
      require_rollback_plan: true
```

Run the doctor check before triggering any release (`is_set` reports presence without printing secret values; `--check-remote` also populates `remote_check.capabilities`, including a non-fatal warning when GitLab Protected Environments API is unavailable on CE/Free tier):

```bash
ngpowers release doctor --check-remote --json
```

---

## Step 1. Wire a Zero-Install CI Template & `ReleaseVerdict v1`

Copy the matching reference template from `templates/ci/` into your repository. No template requires installing NGPowers inside CI containers — each emits `ReleaseVerdict v1` (`schema_version: "1.0"`) through `release-verdict.json` and/or the single-line stdout marker `NGP_RELEASE_VERDICT_V1:{...}`:

| Provider (`pslc.ci.provider`) | Reference Template | Trigger Mechanism | Verdict Channel |
| :--- | :--- | :--- | :--- |
| `github_actions` | `templates/ci/github-actions-pslc.yml` | `workflow_dispatch` | Zip artifact `release-verdict.json` + stdout marker |
| `gitea_actions` (`gitea`, `forgejo`, `gitverse`) | `templates/ci/gitea-gitverse-release.yml` | `workflow_dispatch` (`/api/v1`) | Stdout marker `NGP_RELEASE_VERDICT_V1` |
| `gitlab_ci` | `templates/ci/gitlab-ci-pslc.yml` | `POST /pipeline`, `job:<id>`, or `job_name:<name>` | Job artifact `release-verdict.json` + trace marker |
| `jenkins` | `templates/ci/jenkins-release-verdict.Jenkinsfile` | `buildWithParameters` + CSRF crumb | Archived `release-verdict.json` + console log |
| `bitbucket_pipelines` | `templates/ci/bitbucket-pipelines-release.yml` | Custom pipeline trigger | Step log marker `NGP_RELEASE_VERDICT_V1` |
| `custom_cli` (SourceCraft, Azure DevOps, enterprise CI) | `templates/ci/custom-cli-sourcecraft-azure.yml` | `shell=False` argv + `NGP_*` env vars | Stdout JSON or `verdict_path` |

**Contract budgets and batch support:**
* `mode: "single"` enforces `<= 2 KB` (`services[]` has 1 item); `mode: "batch"` supports multi-service release trains up to `16 KB` with deterministic `partial_failure` aggregation, while LLM summaries remain strictly `<= 2 KB`.
* For central GitOps/orchestrator repositories, set `batch_mode: single_pipeline` and `batch_service` (or pass `--orchestrator <key> --services svc-a svc-b`) to emit **one** CI trigger with `NGP_SERVICES` (plus optional `services_var` alias). Combining `--service` and `--services` is rejected.
* Always pass full 40-char `commit_sha` and `sha256:...` `artifact_digest` when available (prefix matching from 7+ hex chars is accepted on ingest).

---

## Step 2. Pre-Flight Risk Score & ACP `R2` HITL Gate

When the tested artifact digest is ready for production, the agent calls one command:

```bash
ngpowers release promote --service orders-api --env prod --digest sha256:0123456789abcdef --sha 0123456789abcdef0123456789abcdef01234567 --wait --json
```

Before touching the CI API, NGPowers enforces three deterministic gates:
1. **ACP Kill-Switch:** active kill-switch returns `DENY` (exit `1`).
2. **6-Factor Change Risk:** exhausted SLO Error Budget triggers `RELEASE_FREEZE` (exit `3`; feature promotes are blocked, while rollbacks stay permitted).
3. **Production HITL Brake (`R2`):** returns `WAITING_HITL` (exit `2`) with a single-use, TTL-bound `HITL-*` token scoped to `(action=deploy, service=orders-api, env=prod, digest=sha256:...)`.

A human reviews the risk score and approves the token:

```bash
ngpowers acp approve --token HITL-A1B2C3 --approver release-lead --json
```

**Security trust boundary:** local `HITL-*` tokens act as a pre-flight brake and audit correlation ID (`NGP_APPROVAL_ID`). Native CI protected environments, required reviewers, or manual approval jobs remain the **authoritative** production authorization gate. On Free-tier / self-hosted CI without Protected Environments (for example GitLab CE returning `404` on `/protected_environments`), apply the **4-layer Free-tier boundary**: protected default branch, isolated `ref_protected` fast-lane runner, fail-closed `ALLOWED_PROD_APPROVERS` checked against the server-authenticated actor (with caller variable override restricted), and ACP `HITL-*` correlation.

---

## Step 3. Trigger CI & Zero-Token Blocking Wait

The agent re-runs the command with `--hitl-token` and `--wait`:

```bash
ngpowers release promote --service orders-api --env prod --digest sha256:0123456789abcdef --sha 0123456789abcdef0123456789abcdef01234567 --hitl-token HITL-A1B2C3 --wait --json
```

What happens under the hood:
1. `verify_hitl_token()` validates scope, action, digest/SHA binding, and TTL with `consume=False`, and atomically consumes the token (`token_consumed_at`) only after `provider.trigger_*()` returns a valid run reference so pre-flight failures do not burn the approval.
2. For GitLab `default_workflow: "job_name:promote-to-prod"`, the adapter locates the pipeline matching `--sha`, finds the manual job by name, and calls `POST /jobs/{id}/play` with `NGP_APPROVAL_ID`, `NGP_RISK_SCORE`, and `NGP_ARTIFACT_DIGEST`.
3. The local Python watcher polls status with exponential backoff (`10s -> 15s -> 22.5s -> ... -> 60s` cap) up to `watch_timeout_sec`. **No LLM call occurs while polling (`0` tokens burned during wait).**

---

## Step 4. Automatic Verdict Ingest, `<= 2 KB` CI Log Triage & DORA / `EventDoctor` Sync

On terminal pipeline status, `ngpowers release watch` runs automatically inside the same CLI invocation and wakes the agent **once** with JSON strictly `<= 2 KB`:

* **Verdict fetch & honest ROI telemetry:** reads `release-verdict.json` from CI artifacts first, falling back to `NGP_RELEASE_VERDICT_V1` in job logs. Every `release.watch` span and JSON output records exact `verdict_source` (`artifact | log_marker | synthesized`), `verdict_tokens_estimated`, `summary_tokens_estimated`, and `polls_offloaded`. On the artifact path, an optional fail-soft `HEAD` probe (`Content-Length` on GitLab/Bitbucket/Gitea or `X-Text-Size` on Jenkins; skipped for compressed GitHub Actions zip logs) computes `raw_tokens_estimated` and `tokens_saved` without downloading raw logs. When `HEAD` returns `HTTP 200` with missing or `0` `Content-Length`, GitLab checks job `artifacts` trace metadata (`job_metadata`) first, and GitLab/Bitbucket/Gitea fall back to a 1-byte `Range: bytes=0-0` probe (`range_probe`).
* **CI Log Triage on failure:** caps the raw tail (`256 KB` / `500` lines), redacts CI secrets (`glpat-*`, `github_pat_*`, `ATBB*`, `PRIVATE-TOKEN`, `Bearer`, `Basic`), strips prompt-injection patterns, saves the redacted tail to `.ngpowers/logs/release-<run_id>.log`, returns at most **3 root-cause lines** (`<= 200` chars each), and records `tokens_saved` in `.ngpowers/telemetry.jsonl`.
* **Automatic `state.db` sync:** writes each `services[]` entry idempotently into `deployments` (keyed by `idempotency_key`), sets `tasks.deployed_at` on `succeeded` for DORA Lead Time, updates `EventDoctor` (`post_deploy_grace_minutes` and short/full SHA matching), and appends `release_verdict_ingested` to hash-chained `.ngpowers/audit.jsonl`.

To inspect status separately or ingest a verdict file generated offline:

```bash
ngpowers release status --service orders-api --env prod --run job:602 --json
ngpowers release ingest --file release-verdict.json --json
```

---

## Step 5. Deterministic Rollback, Kill-Switch & Audit Verification

Rollbacks stay allowed even under `RELEASE_FREEZE` and follow the same scoped ACP + CI path (git ref resolves as `--ref` -> `pslc.ci.services.<svc>.default_ref` -> `pslc.ci.default_ref` -> `git.target_branch` -> `"main"` without scanning local subdirectories):

```bash
ngpowers release rollback --service orders-api --env prod --to sha256:fedcba9876543210 --ref master --hitl-token HITL-RB1234 --wait --json
```

For immediate emergency stops, audit chain checks, and updated DORA metrics:

```bash
ngpowers acp revoke --scope all --reason "Emergency prod freeze" --json
ngpowers policy verify-audit --json
ngpowers metrics export --json
```

# Unified Deployment & Rollout Protocol (CI-Agnostic & Runtime-Agnostic)

Standardized 2-layer release, immutable artifact promotion, and automatic rollback workflow aligned with `pslc.environments.<env>.runtime_mode` (fallback: `pslc.runtime.mode`: `kubernetes`, `docker_compose`, `docker_swarm`, `systemd` / bare-metal, `release_artifact`). It works uniformly across pull-based GitOps (ArgoCD/Flux) and push-based CI/CD (GitHub Actions, Gitea/Forgejo/GitVerse Actions, GitLab CI, Jenkins, Bitbucket Pipelines, or `custom_cli` for SourceCraft / Azure DevOps / enterprise CI).

---

## Core Operating Model: Thin Agent, Fat Deterministic Pipeline

- **No direct prod mutations by AI agents:** Release mechanics (artifact promotion, GitOps/host apply, rollout watch, passive health verification, auto-rollback) execute **deterministically inside CI/CD**. Agents act strictly through `ngpowers release` with scoped CI credentials (never cluster-admin Kubernetes credentials or direct prod-branch write access).
- **Authoritative Trust Boundary:** Local `HITL-*` tokens act as a pre-flight brake and audit correlation ID (`NGP_APPROVAL_ID`). Native CI gates (protected environments, required human reviewers, manual jobs) remain the authoritative production authorization boundary.
- **Zero-Token Waiting & Honest ROI Telemetry:** `ngpowers release promote --wait` / `watch` polls externally with bounded backoff (`0` LLM tokens consumed while waiting, tracked as `polls_offloaded`), wakes the agent once with a compact `ReleaseVerdict v1` summary (`<= 2 KB`) or top-3 extracted failure lines, reports exact `verdict_source` (`artifact | log_marker | synthesized`), and uses optional fail-soft `HEAD` (`Content-Length` / `X-Text-Size`, never downloading raw logs on the artifact happy path or equating compressed zip archives to text tokens).
- **Deterministic Ref & Batch Modes:** Git ref resolves strictly as `--ref` -> `pslc.ci.services.<svc>.default_ref` -> `pslc.ci.default_ref` -> explicit `git.target_branch` -> `"main"` (for both `promote` and `rollback --ref`, without scanning local polyrepo subdirectories). Multi-service trains support `batch_mode: per_service` (default, N triggers) and `batch_mode: single_pipeline` (1 orchestrator trigger via `--orchestrator` or `pslc.ci.batch_service`, passing `NGP_SERVICES` plus optional `services_var` alias).

### Free-Tier / Self-Hosted 4-Layer Production Trust Boundary
When native Protected Environments or Required Reviewers are unavailable (for example GitLab CE/Free returning `404` on `/protected_environments`, GitHub Free private repos, Gitea/Forgejo/GitVerse, or self-hosted Jenkins), enforce all 4 layers in order:
1. **Protected default branch** (`main`/`master`, disallow direct pushes and force-pushes).
2. **Isolated fast-lane runner / queue** (non-privileged, minimal RBAC, `access_level=ref_protected`, `run_untagged=false`, or dedicated self-hosted runner group/label).
3. **Fail-closed server-authenticated approver allowlist** inside the release job: reject when `ALLOWED_PROD_APPROVERS` is empty or does not contain the CI server-authenticated actor. **Security invariant:** disable caller override of user-defined pipeline variables (e.g. GitLab `restrict_user_defined_variables` / `no_one_allowed`) or pin the allowlist on the protected branch so trigger callers cannot spoof `ALLOWED_PROD_APPROVERS`.
4. **Local NGPowers ACP `HITL-*` pre-flight brake** correlated via `NGP_APPROVAL_ID` and `NGP_RISK_SCORE` (optional `REQUIRE_NGP_APPROVAL_ID=true` enforces presence/format as an audit correlation control, not a cryptographic substitute for layers 1–3).

| CI Platform | Server-Authenticated Actor Variable | Hardening Note |
| :--- | :--- | :--- |
| GitLab CE / Free | `GITLAB_USER_LOGIN` | Restrict pipeline trigger variable overrides; use `ref_protected` runner |
| GitHub Free (private) | `GITHUB_ACTOR` | Keep inputs in `env:`; restrict self-hosted runner group to protected branch |
| Gitea / Forgejo / GitVerse | `GITHUB_ACTOR` / `GITEA_ACTOR` | Pin workflow on protected branch; verify runner access scope |
| Jenkins | `BUILD_USER_ID` / `input submitter:` | Use Build User Vars plugin + RBAC matrix on `submitter` list |
| Bitbucket Pipelines | `BITBUCKET_STEP_TRIGGERER_UUID` | Enforce branch restrictions and deployment variable lock |
| `custom_cli` | Server-side authenticated actor | Emit verified `approval.ci_approver` inside `ReleaseVerdict v1` |

---

## Layer 1: Universal 5-Stage Invariant Pipeline

Every production or staging rollout follows these 5 stages in exact order:

### Stage 1 — Clean VCS & Build Once, Promote by Digest
- Verify target component repositories have a clean working tree (`git status --porcelain` empty) and zero unpushed commits.
- **Build Once, Promote by Digest (no redundant rebuild-on-tag):**
  - Build and test immutable artifacts once (OCI image digest `sha256:...` or checksum-verified binary/archive).
  - Promote the already-tested digest/artifact (`crane`/`skopeo` for OCI images, SHA-256 verification for binaries/packages) using **isolated fast-lane release runners/queues** so urgent prod releases and rollbacks never queue behind heavy build jobs.
  - Release tags (`vX.Y.Z`) are optional metadata labels applied to already-promoted commits, never triggers for redundant full rebuilds.

### Stage 2 — Artifact Readiness & Provenance Pre-Flight Gate (CRITICAL INVARIANT)
- **MUST NOT** update GitOps manifests, symlink targets (`current`), or server unit configs until the target artifact digest or checksum is verified present in the registry/artifact store.
- When supply-chain attestations are enabled, verify SLSA provenance (`actions/attest@v4`) before promotion via `gh attestation verify` or `cosign verify-attestation` alongside `crane digest` / `skopeo inspect`.
- On missing digest/checksum or failed attestation verification, **STOP** immediately before mutating target state.

### Stage 3 — NGPowers Pre-Deploy Risk, Error Budget & ACP Gate
```bash
ngpowers change pre-deploy --service <service_id> --base <target_branch> --env prod --hitl-token HITL-... --json
# Or integrated directly via the CI release bridge:
ngpowers release promote --service <service_id> --base <target_branch> --env prod --digest sha256:... --sha <full_sha> --hitl-token HITL-... --wait --json
```
- Exit `3` (`RELEASE_FREEZE`): Error budget exhausted; block feature releases (allow only rollbacks, reliability fixes, or security patches).
- Exit `2` (`HITL`): High/Critical risk or prod policy requires explicit human approval token and verified rollback target.

### Stage 4 — Deterministic CI Runtime Apply & Bounded Rollout Watch
Execute the runtime driver from **Layer 2** **inside the CI/CD job** with a bounded timeout (e.g., `180s`), checking process/pod readiness and passive health endpoints (`/healthz`, `/readyz` — strictly `NO SYNTHETIC IN PROD`).
- Evaluate error rate and tail latency over a bounded soak window against the pre-release baseline; for low-traffic services, treat small request counts as inconclusive rather than forcing tight canary aborts. Automated rollbacks require expand-and-contract DB backward-compatibility.

### Stage 5 — `ReleaseVerdict v1` Emission, Auto-Ingest & Auto-Rollback
Every release job emits `ReleaseVerdict v1` (`schema_version: "1.0"`) with **zero mandatory NGPowers install inside CI containers**, using either or both channels:
1. **Artifact file:** `release-verdict.json` (`<= 2 KB` single-service, `<= 16 KB` batch/release-train).
2. **Structured log marker (universal fallback):** single stdout line `NGP_RELEASE_VERDICT_V1:{...}` (works on Bitbucket, Gitea/GitVerse, SourceCraft, and any `custom_cli`).

Canonical status values: `succeeded | partial_failure | failed | rolled_back | canceled | timed_out`.
On `DEGRADED`/failed rollout, CI executes Layer 2 rollback immediately, records `rollback_status: "succeeded" | "failed"`, and emits the verdict. `ngpowers release watch` / `ingest` automatically records deployments into `state.db` (`deployments`, `tasks.deployed_at`, `audit.jsonl`) so DORA metrics and `EventDoctor` stay accurate without manual steps.

---

## Layer 2: CI-Side Runtime Driver Matrix (`pslc.environments.<env>.runtime_mode`)

Implement the driver matching the target environment's effective `runtime_mode` **inside your CI job**:

### 1. `kubernetes` (K8s / ArgoCD / Flux GitOps)
- **Pre-Flight Artifact Gate:** `crane digest "<REGISTRY>/<SERVICE>@<DIGEST>"` (or `skopeo inspect` / `docker manifest inspect`).
- **Promote & Apply:** Retag/promote the verified immutable digest and update the GitOps manifest (`workloads.yaml` / Helm `values.yaml`).
- **Watch:** `kubectl rollout status deployment/<SERVICE> -n <NAMESPACE> --timeout=180s`.
- **Auto-Rollback:** On `ErrImagePull`, `ImagePullBackOff`, `CrashLoopBackOff`, or rollout timeout, revert the GitOps commit or promote `previous_digest` and run `kubectl rollout undo deployment/<SERVICE> -n <NAMESPACE>`.

### 2. `docker_compose` / `docker_swarm`
- **Pre-Flight Artifact Gate:** `docker manifest inspect "<IMAGE>@<DIGEST>" > /dev/null`.
- **Apply & Watch:**
  - Compose: `docker compose pull <SERVICE> && docker compose up -d --no-deps <SERVICE>` -> verify healthy state + `/healthz`.
  - Swarm: `docker stack deploy -c <compose.yml> <STACK>` -> `docker service ps <STACK>_<SERVICE>`.
- **Auto-Rollback:** Revert to `previous_digest` and recreate (`docker compose up -d --no-deps --force-recreate <SERVICE>` or `docker service rollback <STACK>_<SERVICE>`).

### 3. `systemd` / Bare-Metal (Ansible / SSH / Push CI)
- **Pre-Flight Artifact Gate:** Download built archive + `.sha256` from artifact store and verify `sha256sum -c`.
- **Apply & Watch (Atomic Symlink Swap):** Unpack to `/opt/<SERVICE>/releases/<TAG>`, atomically update `/opt/<SERVICE>/current`, restart unit, check `systemctl is-active` and passive `/healthz`.
- **Auto-Rollback:** Re-point `current` to `<PREV_TAG>`, restart unit, inspect `journalctl -u <SERVICE>.service -n 100 --no-pager`.

### 4. `release_artifact` (CLI / SDK / Desktop Binary / Package)
- **Pre-Flight Artifact Gate:** Verify signed package checksum and clean test matrix before publication.
- **Apply & Watch:** Publish release artifact; run clean-environment install + `--version` smoke check.
- **Auto-Rollback:** Yank/deprecate broken version or ship immediate hotfix release.

---

## Reference CI Templates (`templates/ci/`)
- `github-actions-pslc.yml` — Hardened `env:` inputs, protected environment, digest promote, zero-install `release-verdict.json` artifact + log marker.
- `gitea-gitverse-release.yml` — Gitea / Forgejo / GitVerse Actions workflow emitting `NGP_RELEASE_VERDICT_V1`.
- `gitlab-ci-pslc.yml` — Preferred fast-lane `.ngpowers_release_promote` (zero-install digest promotion); legacy `.ngpowers_pslc_*` jobs remain only for in-runner `ngpowers` gate setups.
- `jenkins-release-verdict.Jenkinsfile` — Parameterized promote/rollback pipeline archiving `release-verdict.json`.
- `bitbucket-pipelines-release.yml` — Custom pipeline emitting `NGP_RELEASE_VERDICT_V1` in step logs.
- `custom-cli-sourcecraft-azure.yml` — Shell-free `pslc.ci.custom_cli` configs for SourceCraft and Azure DevOps.
- `deploy-pslc-gate.sh`, `deploy-pslc-gate.ps1`, `makefile-pslc-gate.mk` — Optional in-pipeline gate wrappers when `ngpowers` is installed on runners.

# Unified Deployment & Rollout Protocol (CI-Agnostic & Runtime-Agnostic)

Standardized 2-layer release, immutable artifact promotion, and automatic rollback workflow aligned with `pslc.environments.<env>.runtime_mode` (with fallback to `pslc.runtime.mode`: `kubernetes`, `docker_compose`, `docker_swarm`, `systemd` / bare-metal, `release_artifact`). Works uniformly across pull-based GitOps (ArgoCD/Flux) and push-based CI/CD (GitHub Actions, Gitea/Forgejo/GitVerse Actions, GitLab CI, Jenkins, Bitbucket Pipelines, or `custom_cli` for SourceCraft / Azure DevOps / enterprise CI).

---

## Core Operating Model: Thin Agent, Fat Deterministic Pipeline

- **No direct prod mutations by AI agents:** Release mechanics (artifact promotion, GitOps/host apply, rollout watch, passive health verification, auto-rollback) execute **deterministically inside CI/CD**. Agents act strictly through `ngpowers release` with scoped CI credentials (never cluster-admin `kubeconfig` or direct prod-branch write access).
- **Authoritative Trust Boundary:** Local `HITL-*` tokens act as a pre-flight brake and audit correlation ID (`NGP_APPROVAL_ID`). Native CI gates (protected environments, required human reviewers, manual jobs) remain the authoritative production authorization boundary.
- **Zero-Token Waiting:** `ngpowers release promote --wait` / `watch` polls externally with bounded backoff (0 LLM tokens consumed while waiting) and wakes the agent once with a compact `ReleaseVerdict v1` summary (`<= 2 KB`) or top-3 extracted failure lines.

---

## Layer 1: Universal 5-Stage Invariant Pipeline

Every production or staging rollout follows these 5 stages in exact order:

### Stage 1 — Clean VCS & Build Once, Promote by Digest
- Verify target component repositories have a clean working tree (`git status --porcelain` empty) and zero unpushed commits.
- **Build Once, Promote by Digest (no redundant rebuild-on-tag):**
  - Build and test immutable artifacts once (OCI image digest `sha256:...` or checksum-verified binary/archive).
  - Promote the already-tested digest/artifact (`crane`/`skopeo` for OCI images, SHA-256 verification for binaries/packages) using **isolated fast-lane release runners/queues** so urgent prod releases and rollbacks never queue behind heavy build jobs.
  - Release tags (`vX.Y.Z`) are optional metadata labels applied to already-promoted commits, never triggers for redundant full rebuilds.

### Stage 2 — Artifact Readiness Pre-Flight Gate (CRITICAL INVARIANT)
- **MUST NOT** update GitOps manifests, symlink targets (`current`), or server unit configs until the target artifact digest or checksum is verified present in the registry/artifact store.
- On missing digest/checksum, **STOP** immediately before mutating target state.

### Stage 3 — NGPowers Pre-Deploy Risk, Error Budget & ACP Gate
```bash
ngpowers change pre-deploy --service <service_id> --env prod --hitl-token HITL-... --json
# Or integrated directly via the CI release bridge:
ngpowers release promote --service <service_id> --env prod --digest sha256:... --sha <full_sha> --hitl-token HITL-... --wait --json
```
- Exit `3` (`RELEASE_FREEZE`): Error budget exhausted; block feature releases (allow only rollbacks, reliability fixes, or security patches).
- Exit `2` (`HITL`): High/Critical risk or prod policy requires explicit human approval token and verified rollback target.

### Stage 4 — Deterministic CI Runtime Apply & Bounded Rollout Watch
Execute the runtime driver from **Layer 2** **inside the CI/CD job** with a bounded timeout (e.g., `180s`), checking process/pod readiness and passive health endpoints (`/healthz`, `/readyz` — strictly `NO SYNTHETIC IN PROD`).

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
- `gitlab-ci-pslc.yml` — Fast-lane `.ngpowers_release_promote` + legacy `.ngpowers_pslc_*` gate jobs.
- `jenkins-release-verdict.Jenkinsfile` — Parameterized promote/rollback pipeline archiving `release-verdict.json`.
- `bitbucket-pipelines-release.yml` — Custom pipeline emitting `NGP_RELEASE_VERDICT_V1` in step logs.
- `custom-cli-sourcecraft-azure.yml` — Shell-free `pslc.ci.custom_cli` configs for SourceCraft and Azure DevOps.
- `deploy-pslc-gate.sh`, `deploy-pslc-gate.ps1`, `makefile-pslc-gate.mk` — Optional in-pipeline gate wrappers when `ngpowers` is installed on runners.

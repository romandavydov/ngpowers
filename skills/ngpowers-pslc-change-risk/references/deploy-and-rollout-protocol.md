# Unified Deployment & Rollout Protocol (Runtime-Agnostic)

Standardized 2-layer release, artifact verification, and automatic rollback workflow aligned with `pslc.runtime.mode` (`kubernetes`, `docker_compose`, `docker_swarm`, `systemd` / bare-metal, `release_artifact`). Works uniformly across pull-based GitOps (ArgoCD/Flux on K8s/Talos) and push-based CI/CD (Jenkins, Bitbucket Pipelines, GitHub Actions, GitLab CI, Ansible/SSH).

---

## Layer 1: Universal 5-Stage Invariant Pipeline

Every production or staging rollout MUST follow these 5 stages in exact order, regardless of orchestrator or CI tool:

### Stage 1 — Clean VCS & Version Tag Gate
- Verify all target component repositories have a clean working tree (`git status --porcelain` empty) and zero unpushed commits (`git log @{u}..HEAD --oneline` empty).
- Tag strategy:
  - **Staging:** short commit SHA (`git rev-parse --short HEAD`) or staging tag.
  - **Production:** explicit SemVer tag (`vX.Y.Z`) pushed to `origin` (`git tag -a "vX.Y.Z" -m "Release vX.Y.Z" && git push origin "vX.Y.Z"`).

### Stage 2 — Artifact Readiness Pre-Flight Gate (CRITICAL INVARIANT)
- **MUST NOT** update GitOps manifests (`workloads.yaml`, Helm `values.yaml`), symlink targets (`current`), or server unit configs **until the target artifact or container image is physically built by CI and verified present in the registry/artifact store.**
- Violating this gate causes `ErrImagePull`/`ImagePullBackOff` in Kubernetes or broken symlinks on bare-metal servers.
- If the pre-flight probe fails (non-zero exit or missing digest/checksum), **STOP** the rollout immediately.

### Stage 3 — NGPowers Pre-Deploy Risk & Error Budget Gate
```bash
ngpowers change pre-deploy --service <service_id> --env prod --json
```
- Exit `3` (`RELEASE_FREEZE`): Error budget exhausted; block feature releases (allow only reliability fixes, rollbacks, or security patches).
- Exit `2` (`HITL`): High/Critical risk requires explicit human sign-off and verified rollback reference.

### Stage 4 — Runtime Driver Apply & Bounded Rollout Watch
Execute the runtime-specific apply command from **Layer 2** and watch rollout health within a bounded timeout (e.g., `180s`), checking both process/pod readiness and `/healthz`.

### Stage 5 — Post-Deploy Verify & Automatic Rollback Gate
```bash
ngpowers change post-deploy --service <service_id> --task <TASK-ID> --env prod \
  --connector <name> --verify-cmd "<health_probe_cmd>" --json
```
- If `status == "DEGRADED"`, health probe fails, or fatal runtime crash states appear, execute the Layer 2 rollback immediately and open an incident (`ngpowers incident open`).

---

## Layer 2: Runtime Driver Matrix (`pslc.runtime.mode`)

Select the driver matching `.ngpowers/config.yml -> pslc.runtime.mode`:

### 1. `kubernetes` (K8s / Talos / ArgoCD / Flux GitOps)
- **Pre-Flight Artifact Gate:**
  ```bash
  docker manifest inspect "<REGISTRY>/<NAMESPACE>/<SERVICE>:<TAG>" > /dev/null
  # Or OCI registry digest check (crane / skopeo):
  crane digest "<REGISTRY>/<NAMESPACE>/<SERVICE>:<TAG>"
  ```
- **Apply:** Update GitOps manifest (`workloads.yaml` / Helm values) with `<TAG>`, commit, and push.
- **Watch:**
  ```bash
  kubectl rollout status deployment/<SERVICE> -n <NAMESPACE> --timeout=180s
  kubectl get pods -n <NAMESPACE> -l app=<SERVICE>
  ```
- **Auto-Rollback Trigger & Action:** On `ErrImagePull`, `ImagePullBackOff`, `CrashLoopBackOff`, or rollout timeout:
  ```bash
  git revert HEAD --no-edit && git push origin HEAD
  kubectl rollout undo deployment/<SERVICE> -n <NAMESPACE>
  ```

### 2. `docker_compose` / `docker_swarm`
- **Pre-Flight Artifact Gate:** `docker manifest inspect "<IMAGE>:<TAG>" > /dev/null` (or local `docker image inspect` for single-host builds).
- **Apply & Watch:**
  - Compose: `docker compose pull <SERVICE> && docker compose up -d --no-deps <SERVICE>` -> verify `docker compose ps` (`healthy`) + `/healthz`.
  - Swarm: `docker stack deploy -c <compose.yml> <STACK>` -> `docker service ps <STACK>_<SERVICE>`.
- **Auto-Rollback:** Revert image tag in `.env`/compose manifest and run `docker compose up -d --no-deps --force-recreate <SERVICE>` (or `docker service rollback <STACK>_<SERVICE>`).

### 3. `systemd` / Bare-Metal (Jenkins / Bitbucket Pipelines / Ansible / SSH)
- **Pre-Flight Artifact Gate:** Verify built archive/binary and SHA-256 checksum exist in artifact repository (Nexus/Artifactory/Bitbucket Downloads/Jenkins archive) before touching target host state:
  ```bash
  curl -fsSL -O "<ARTIFACT_URL>/<SERVICE>-<TAG>.tar.gz"
  curl -fsSL -O "<ARTIFACT_URL>/<SERVICE>-<TAG>.tar.gz.sha256"
  sha256sum -c "<SERVICE>-<TAG>.tar.gz.sha256"
  ```
- **Apply & Watch (Atomic Symlink Swap):**
  ```bash
  mkdir -p "/opt/<SERVICE>/releases/<TAG>"
  tar -xzf "<SERVICE>-<TAG>.tar.gz" -C "/opt/<SERVICE>/releases/<TAG>"
  ln -sfn "/opt/<SERVICE>/releases/<TAG>" "/opt/<SERVICE>/current"
  systemctl restart "<SERVICE>.service"
  systemctl is-active --quiet "<SERVICE>.service"
  curl -fsS "http://127.0.0.1:<PORT>/healthz"
  ```
- **Auto-Rollback:** Keep the previous release directory under `releases/<PREV_TAG>`; on failed `is-active` or `/healthz`, atomically re-point `/opt/<SERVICE>/current` to `<PREV_TAG>`, run `systemctl restart "<SERVICE>.service"`, and inspect `journalctl -u <SERVICE>.service -n 100 --no-pager`.

### 4. `release_artifact` (CLI / SDK / Desktop Binary / Package)
- **Pre-Flight Artifact Gate:** Verify signed package/binary checksum and clean test matrix before publishing release notes/tag.
- **Apply & Watch:** Publish package/release; run clean-environment install + `--version` / smoke test.
- **Auto-Rollback:** Yank/deprecate broken version or ship immediate hotfix patch tag.

---

## GitOps Pull vs Push CI Integration (Jenkins / Bitbucket / GitHub Actions)

- **Pull-based GitOps (K8s / Talos):** Jenkins/Bitbucket/GHA builds & pushes the container image -> runs Stage 2 (`docker manifest inspect`) -> commits tag update to the GitOps repo -> ArgoCD/Flux syncs -> Stage 4/5 watch & verify.
- **Push-based Bare-Metal/VM (Jenkins / Bitbucket):** Jenkins/Bitbucket builds & uploads tarball + `.sha256` -> runs Stage 2 checksum verify on target host -> performs atomic `current` symlink swap + `systemctl restart` -> Stage 5 `ngpowers change post-deploy` verifies `/healthz` and logs.
- Ready-to-use CI wrappers are in `templates/ci/` (`deploy-pslc-gate.sh`, `deploy-pslc-gate.ps1`, `github-actions-pslc.yml`, `gitlab-ci-pslc.yml`).

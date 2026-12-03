# Security Invariants: DevOps / CI/CD / K8s / IaC (Agent Rules 2026)

**Auto-Triage:** `ngpowers triage-security trivy`, `ngpowers triage-security checkov`, `ngpowers triage-security hadolint`, `ngpowers triage-security owasp-scan`

| ID | Anti-Pattern / Sink (Flag in Diff) | Required Secure Pattern | Sev |
| :--- | :--- | :--- | :--- |
| `OPS-SEC-01` | `on: pull_request_target` + checkout `pull_request.head.sha` (`CICD-SEC-01`) | Use unprivileged `pull_request` without secrets; split PR builds from privileged jobs | CRIT |
| `OPS-SEC-02` | Inline `${{ github.event.* }}` directly inside workflow `run:` (`CWE-77`) | Pass untrusted PR/issue fields strictly via `env:` and double-quote `"$VAR"` | CRIT |
| `OPS-SEC-03` | Third-party Actions pinned to `@v4`/`@main` or broad `permissions:` (`CICD-SEC-08`) | Pin Actions to 40-char commit SHA (`@<sha>`) + least-privilege `permissions: contents: read` | HIGH |
| `OPS-SEC-04` | Shared mutable CI cache between PR and `main` or persistent runners (`CICD-SEC`) | Isolate cache scopes (PR read-only on `main`), use ephemeral runners + Protected Environments | HIGH |
| `OPS-SEC-05` | `FROM ...:latest`, unpinned `image: tag`, or `curl ... \| sh` (`OWASP A03:2025`) | Pin to `@sha256:...` digest + multi-stage `distroless`/`scratch` without shell or `curl` | CRIT |
| `OPS-SEC-06` | Deploying unsigned images without SBOM and admission control (`SLSA / A03:2025`) | Sign with **Sigstore Cosign** (keyless OIDC) + SBOM + **Kyverno/OPA** with `failurePolicy: Fail` | HIGH |
| `OPS-SEC-07` | Secrets in `Dockerfile` `ARG`/`ENV`/`COPY` layers or missing `.dockerignore` (`CWE-200`) | Use BuildKit `RUN --mount=type=secret,...` and exclude `.git`/`.env` in `.dockerignore` | CRIT |
| `OPS-SEC-08` | `runAsUser: 0`, `privileged: true`, `allowPrivilegeEscalation: true` in K8s (`A02:2025`) | PSS `restricted`: `runAsNonRoot: true`, `readOnlyRootFilesystem: true`, `capabilities.drop: ["ALL"]`, `RuntimeDefault` | HIGH |
| `OPS-SEC-09` | Default `automountServiceAccountToken: true` or RBAC wildcard `*` (`CWE-250`) | Set `automountServiceAccountToken: false`; least-privilege RBAC without `secrets`/`pods/exec` | HIGH |
| `OPS-SEC-10` | Missing `NetworkPolicy` or open egress to `169.254.169.254` (`CWE-918`) | Default-deny `NetworkPolicy` (Ingress/Egress) + explicit block on `169.254.169.254/32` and IMDSv2 hop=1 | HIGH |
| `OPS-SEC-11` | Static cloud/PAT keys in CI/K8s secrets or plaintext `kind: Secret` in Git (`NHI`) | **OIDC Workload Identity** / **SPIFFE**, External Secrets Operator + KMS v2 `etcd` encryption | CRIT |
| `OPS-SEC-12` | Unencrypted `terraform.tfstate`, ports `22`/`5432` open to `0.0.0.0/0` (`A02:2025`) | Encrypted remote state + lock; private network / Jump-Host+MFA only; enforce `checkov` gate | HIGH |
| `OPS-SEC-13` | TLS 1.0/1.1, missing mesh mTLS, exposed `/metrics`, or OTel secret leaks (`A04/A09`) | TLS 1.3 (`X25519MLKEM768` PQC) + mTLS, isolate `/metrics`/`/debug`, scrub sensitive headers in collector | HIGH |
| `OPS-SEC-14` | Running AI/MCP code-execution pods in standard containers with open egress (`ASI02/05`) | Isolate in **gVisor / Kata** microVM, strict egress allow-list, resource limits, and **Kill-Switch** | HIGH |

## PR / Verify Gate
- **BLOCKED if** `ngpowers triage-security checkov`, `hadolint`, `trivy`, or `owasp-scan` reports CRITICAL/HIGH findings.
- **BLOCKED if** CI workflow uses `pull_request_target` with fork checkout, unpinned Action without SHA, or inline `${{ github.event.* }}`.
- **BLOCKED if** K8s/Terraform manifests set `privileged: true`, `runAsUser: 0`, `failurePolicy: Ignore`, or `0.0.0.0/0` on DB/admin ports.

# Go Security Scanners, Taint Rules & Toolchain Baselines (2026)

Load this reference when triaging `gosec` or `govulncheck` findings, checking `os.Root` patch floors, or reviewing `#nosec`, `//nolint:gosec`, and `GODEBUG` TLS settings.

## 1. `gosec` v2.30+ AST & Taint Rules (`G101–G7xx`)

- **Core AST checks:**
  - `G104`: Unhandled errors. Verify every error return is checked or explicitly discarded with `_`; never discard auth, crypto, or DB errors.
  - `G204`: Subprocess execution. Forbid shell invocation wrappers and unvalidated user arguments in `exec.Command`; use direct binary exec, allow-lists, and `--` separators.
  - `G304`: File path traversal. Do **not** rely on `filepath.Clean` or `filepath.Join` alone as a security boundary; confine filesystem access via `os.OpenRoot` / `os.OpenInRoot` (Go 1.24+).
- **Taint-analysis rules (`G7xx` series):**
  - `G701`: SQL injection via taint flow.
  - `G702`: Command injection via taint flow.
  - `G703`: Path traversal via taint flow.
  - `G704`: Server-Side Request Forgery (SSRF) via taint flow.
  - `G705`: Cross-Site Scripting (XSS) via taint flow.
  - `G706`: Log injection via taint flow.
  - `G707`: SMTP command/header injection via taint flow.
- **Deep-dive CI/manual flags:**
  - Run `gosec -fmt=json -exclude-generated -track-suppressions ./...` when auditing suppression hygiene or noisy generated files (`-track-suppressions` records inline `#nosec` exclusions in JSON/SARIF output).
- **Suppression & generated-code audit:**
  - MUST inspect every `#nosec`, `//nolint:gosec`, and `// Code generated ... DO NOT EDIT.` header touched in the diff.
  - Reject bare `//nolint` or `#nosec` without a concrete rule ID and verified justification.

## 2. `govulncheck` Streaming JSON & Reachability Semantics

- **Wire format:** `govulncheck -json ./...` emits concatenated multi-line JSON objects (`protocol_version: "v1.0.0"`), not a single JSON root object. `ngpowers triage-security` decodes both single-line NDJSON and multi-line concatenated streams.
- **No CVSS scores:** Official `vuln.go.dev` entries omit CVSS/severity labels. Prioritize findings by call-graph **reachability tier**:
  - `symbol` (mapped to `high` by default): vulnerable function/position is reachable in the call graph.
  - `package` (mapped to `medium` by default): vulnerable package is imported, symbol call not proven.
  - `module` (mapped to `low` by default): vulnerable module is required in `go.mod`, package not imported.
- **Stdlib CVE lag caveat:** Newly disclosed Go standard library CVEs can temporarily lag behind in `vuln.go.dev`. Always cross-check the Go toolchain version in `go.mod`, `Dockerfile`, and compiled binaries (`go version -m <bin>` or `govulncheck -mode=binary <bin>`).
- **CI formats & Go 1.24+ tool pinning:** For CI code-scanning integration, use `-format sarif` or `-format openvex`. If binaries are missing globally, prefer pinned module tools (`go tool gosec ./...`, `go tool govulncheck ./...`) when declared in `go.mod`.

## 3. `os.Root` 2026 Patch Baselines & Go 1.27 Security Changes

- **`os.Root` confinement CVEs (2026):** `os.OpenRoot` / `os.OpenInRoot` only guarantee confinement on patched Go runtimes. Verify `go.mod` / container base image meets the patch floor:
  - `CVE-2026-27139` (`ReadDir` metadata leak outside root)
  - `CVE-2026-32282` (`Root.Chmod` symlink race via `fchmodat`)
  - `CVE-2026-39822` (trailing-slash symlink escape on Unix)
  - `CVE-2026-56857` (Windows `Root.Mkdir`/`Root.MkdirAll` junction escape)
  - **Required patch floor:** Go `1.25.12+`, `1.26.5+`, or `1.27.2+`. Flag older patch releases as supply-chain/runtime risks.
- **Go 1.27 security updates:**
  - **Removed legacy TLS/X.509 `GODEBUG` escape hatches:** `tlsunsafeekm`, `tlsrsakex`, `tls3des`, `tls10server`, `x509keypairleaf`, and `x509negativeserial`. Leaving legacy values in code, env, or container manifests crashes binaries on startup under Go 1.27.
  - **Post-quantum signatures:** Adds `crypto/mldsa` and TLS 1.3 `SignatureScheme` values (`MLDSA44`, `MLDSA65`, `MLDSA87`) alongside default `X25519MLKEM768`.
  - **Default `stdversion` check:** `go vet` and `go test` run `stdversion` by default, flagging stdlib symbols newer than the version declared in `go.mod`.

## 4. `golangci-lint` v2 & `go vet` Integration

- `ngpowers triage-go lint` runs embedded `gosec` **only** if `gosec` is explicitly enabled in `.golangci.yml` (v2 uses `version: "2"`). A green `golangci-lint` run MUST NOT replace `ngpowers triage-security auto`.
- Native `go vet` security-relevant analyzers to expect in Go audits: `copylocks` (mutex copy / race hazards), `printf` (format-string bugs), and `stdversion` (Go version mismatch).

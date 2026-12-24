# Security Invariants Index (Agent Layer 2026)

Load ONLY the stack file matching the modified files or PR scope during coding, code review, or CISO audit.

| Stack / File Scope | Agent Invariants | Auto-Triage Commands |
| :--- | :--- | :--- |
| **Go** (`*.go`, `go.mod`) | [go.md](./go.md) | `ngpowers triage-security gosec`, `govulncheck`, `owasp-scan` |
| **JS / TS / React / Next.js** (`*.ts`, `*.tsx`, `*.js`, `package.json`) | [js-ts-react.md](./js-ts-react.md) | `ngpowers triage-security auto`, `npm-audit`, `pnpm-audit`, `yarn-audit`, `owasp-scan` |
| **QA / E2E / API Tests** (`*.spec.ts`, `tests/`, Playwright) | [qa.md](./qa.md) | `ngpowers triage-qa playwright`, `ngpowers test-honesty`, `owasp-scan` |
| **DevOps / CI / K8s / Terraform** (`.github/workflows/`, `Dockerfile`, `*.tf`) | [devops.md](./devops.md) | `ngpowers triage-security trivy`, `checkov`, `hadolint`, `owasp-scan` |
| **Rust** (`*.rs`, `Cargo.toml`) | [rust.md](./rust.md) | `ngpowers triage-security cargo-audit`, `cargo-deny`, `owasp-scan` |
| **C# / .NET** (`*.cs`, `*.csproj`) | [csharp.md](./csharp.md) | `ngpowers triage-security dotnet-vuln`, `owasp-scan` |
| **Python / AI / MCP** (`*.py`, `pyproject.toml`) | [python.md](./python.md) | `ngpowers triage-security bandit`, `pip-audit`, `owasp-scan` |
| **SQL / DB / Search** (`*.sql`, `migrations/`, CQL, Typesense) | [sql.md](./sql.md) | `ngpowers triage-db`, `ngpowers triage-security owasp-scan` |
| **Messaging / Event-Driven** (Kafka, NATS JetStream, Outbox, DLQ) | [messaging.md](./messaging.md) | `ngpowers triage-security owasp-scan`, `ngpowers code-review` |
| **Caching / Hot-Data KV** (Redis, Valkey, NATS KV, locks) | [caching.md](./caching.md) | `ngpowers triage-security owasp-scan`, `ngpowers code-review` |

## Universal Gate (All Stacks)
- Run `ngpowers owasp-scan` (or `ngpowers triage-security owasp-scan`) before finishing Verify / Code Review.
- Enforce **OWASP Top 10:2025** (`A10:2025` fail-closed), **OWASP NHI Top 10** (no static long-lived keys), and **OWASP ASI01–ASI10** (Least Agency & HITL for destructive AI/MCP tools).

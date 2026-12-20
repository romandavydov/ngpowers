---
id: SPEC-SVC-001
service: service-name
version: 1.0.0
type: service
status: active
---

# Living Specification: [Service Name] ([service-name])

> [!IMPORTANT]
> Referential Living Specification for PSDD (Specification-Driven Development).
> Single source of truth for service architecture, package topology, and business invariants.
>
> **APPLICABILITY:** Backend microservices, APIs, CLI tools, workers, libraries, and SDKs (`go.mod`, `Cargo.toml`, `pyproject.toml`, `cmd/`, `services/`, `internal/`).
>
> **GROUND TRUTH RULES:**
> 1. **Do not duplicate** raw SQL DDL, Protobuf definitions, or long Go/TS structs. Link to source files (`file:///...`).
> 2. **Recursive granularity:** Document **all subpackages** and **key implementation files** (`main.go`, `config.go`, use cases, repositories, handlers). Skip tests (`*_test.go`), generated code (`*.pb.go`), mocks, and trivial DTOs.
> 3. **Read-Before-Describe:** Open and read shared workspace packages (`pkg/*`, `internal/common/*`) before describing their behavior.

---

## 1. Service Overview & Domain
* **Business Goal:** [What business problem does this service solve?]
* **Consumers & Dependencies:** [Upstream callers and downstream dependencies]
* **Core Entities:** [e.g., User, Card, Transaction]
* **Business Invariants:**
    - [Rule A: e.g., "Passwords are stored strictly as Argon2id / bcrypt hashes."]
    - [Rule B: e.g., "Access tokens expire within 15 minutes."]

---

## 2. Codebase Topology, Packages & Key Files
* **Architecture Style:** [Clean Architecture / Hexagonal / Layered / DDD]

### Packages, Subpackages & Key Modules

* **[cmd/app/main.go](file:///cmd/app/main.go)** — Application entrypoint, config loading, DB/broker wiring, server startup.
* **[internal/config/config.go](file:///internal/config/config.go)** — Environment-based configuration loader.
* **[internal/domain/](file:///internal/domain/)** — Domain entities and error definitions.
* **[internal/usecase/](file:///internal/usecase/)** — Business logic and application use cases.
    - **[internal/usecase/auth/](file:///internal/usecase/auth/)** — Authentication and authorization subpackage.
        - **[auth_usecase.go](file:///internal/usecase/auth/auth_usecase.go)** — Token issuance, password reset, and sessions.
* **[internal/repository/](file:///internal/repository/)** — Data access and storage adapters.
    - **[internal/repository/postgres/](file:///internal/repository/postgres/)** — PostgreSQL repository adapter.
        - **[postgres_repo.go](file:///internal/repository/postgres/postgres_repo.go)** — User and transaction queries.
* **[internal/handlers/](file:///internal/handlers/)** — Transport layer and API controllers.
    - **[internal/handlers/http/](file:///internal/handlers/http/)** — HTTP REST handlers.
        - **[routes.go](file:///internal/handlers/http/routes.go)** — REST API route registration.
* **[pkg/auth/](file:///pkg/auth/)** — Shared workspace auth package.
    - **[tls_config.go](file:///pkg/auth/tls_config.go)** — Inter-service mTLS configuration.

---

## 3. Data Storage & Schema Pointers
* **Storage:** [PostgreSQL (primary DB), Redis / KV Store (sessions), Object Storage (files)]
* **Schema Pointers (Ground Truth):**
    - [Migrations](file:///db/migrations/) — DDL scripts, tables, indexes.
    - [Domain models](file:///internal/domain/) — In-memory data structures.

---

## 4. API Contracts & Events
* **API Specifications (Ground Truth):**
    - [Protobuf contracts](file:///api/proto/) — gRPC/Buf schemas.
    - [REST endpoints](file:///internal/handlers/) — HTTP handlers.
* **Pub/Sub Events:**
    - **Subscribed:** `user.created` -> [event_handler.go](file:///internal/handlers/event_handler.go)
    - **Published:** `auth.login.failed`

---

## 5. Maintenance Rules
> [!IMPORTANT]
> **Current State Only (No in-spec changelog):**
> Keep this specification aligned with the current codebase:
> - Add new packages, endpoints, and scenarios in their respective sections.
> - Overwrite changed behavior in place.
> - Delete removed modules and scenarios.
> - **DO NOT** keep a `Delta Log` or changelog inside `service_spec.md` — Git tracks history, `Micro-ADR` (`docs/adr/`) records rationale, and `CHANGELOG.md` holds release notes.

---

## 6. System Behavior Scenarios (Living BDD Baseline) & Ops Readiness

*Synced automatically from `*.delta.md` on task archive and enriched by PSLC incident feedback (`SCN-OPS-*`).*

- **SLI / SLO Targets:** Latency p99 `< 200ms`, Error Rate `< 0.1%`, Healthchecks `/healthz` & `/readyz`.
- **Runbooks & Alerts:** See `.ngpowers/runbooks/` and `depends_on` metadata in frontmatter.

# Stack Routing & Scope Adaptation Reference (`profile-scoped`)

Load this reference on demand when mapping `.ngpowers/config.yml` (`profile.stacks`, `components.*.language`) to optional skills *(when enabled by profile)* or adapting mandatory PRD sections for stateless, non-DB, or AI-powered features.

## 1. Optional Stack & Domain Skills *(when enabled by profile)*

Apply only the skills matching the repository's detected layers and enabled profile packs:

| Detected Layer / Stack | Optional Skills *(when enabled by profile)* | PRD Sections Informed |
| :--- | :--- | :--- |
| **Go** (`go.mod`) | `ngpowers-go`, `ngpowers-go-optimization`, `ngpowers-go-security-scanner`, `ngpowers-architecture-resilience-audit` | §2 Topology, §3 API, §6 Resilience/Security, §7 QA |
| **Rust** (`Cargo.toml`) | `ngpowers-rust` | §2 Topology, §3 API, §7 QA |
| **C# / .NET** (`*.csproj`, `*.sln`) | `ngpowers-csharp` | §2 Topology, §3 API, §7 QA |
| **Python** (`pyproject.toml`, `requirements*.txt`) | `ngpowers-python` | §2 Topology, §3 API, §7 QA |
| **Frontend / Web** (`package.json`, React/Next.js/TS) | `ngpowers-frontend`, `ngpowers-bundle-optimizer`, `ngpowers-js-security-scanner`, `ngpowers-ui-ux-brandbook-testing`, `ngpowers-webapp-testing` | §2 Routes/State, §6 XSS/CSP, §7 UI/QA |
| **E2E Testing** (Playwright config/specs) | `ngpowers-playwright-e2e` | §7 `UI-E2E` placement & existing selectors |
| **SQL / Databases** (`migrations/`, `*.sql`) | `ngpowers-sql`, `ngpowers-db-migration-verifier` | §4 Schema, indexes, constraints, rollback |
| **Messaging / Brokers** (Kafka, RabbitMQ, NATS, etc.) | `ngpowers-messaging` | §2 Data flow, §3 Event schemas/idempotency |
| **Caching** (Redis, Valkey, Memcached, in-memory) | `ngpowers-caching` | §2 Topology, §4 TTL/invalidation invariants |
| **API Contracts** (`.proto`, OpenAPI, AsyncAPI) | `ngpowers-api-specs-builder` | §3 Contract delta links & compatibility |
| **Security (Shift-Left)** (auth, PII, external input) | `ngpowers-security-ciso` | §6 Trust boundaries, STRIDE, `[SCN-SEC-*]` |

Do **NOT** reference `ngpowers-agent-team` for stack selection; it governs Phase 3/4 multi-agent orchestration, not PRD drafting.

## 2. Adapting Mandatory Sections for Non-Backend / Stateless Scopes

`ngpowers validate-prd` checks all 7 section headings regardless of stack. Keep every required heading intact (or the active template pack equivalent) and state `N/A` explicitly instead of inventing fake endpoints, tables, or infrastructure:

| Feature Scope | Section to Keep | Exact Pattern to Write |
| :--- | :--- | :--- |
| Pure Frontend, CLI, or library (no DB) | `## 4. Database Schema & Indexes` | `N/A — stateless / no persistent database changes.` |
| Internal refactor or DB-only migration (no API) | `## 3. API Contracts & Schemas` | `N/A — internal domain/schema change only; no external API delta.` |
| Simple stateless CRUD or batch script | `## 5. Finite State Machine (FSM)` | Minimal state table if transitions exist; otherwise `N/A — stateless request/response.` |
| Infrastructure / CI-CD dependencies | `## 1. Specifications & Scope` or `## 2.` | List only tooling physically present in the repo (`.github/workflows/`, `Dockerfile`, `docker-compose*`, `charts/`); MUST NOT assume Helm, ArgoCD, or Docker. |

## 3. AI / Agent Feature Addendum

When the target feature itself calls LLMs or runs autonomous agent workflows, add these constraints inside `§6. Security & Threat Model` and `§7. Testing Invariants (QA)`:

| Requirement | Concrete Entry in PRD |
| :--- | :--- |
| **Forbidden Actions** | Explicit list of tool calls or writes the feature MUST NOT execute autonomously. |
| **Data & Tenant Isolation** | Allowed data sources, prompt/retrieval boundaries, PII redaction, and untrusted-content separation. |
| **HITL Approval Gates** | High-impact operations requiring explicit human confirmation before execution. |
| **Evaluation Thresholds** | Quantifiable pass-rate, grounding, or latency target (e.g., `eval pass rate >= 95%`, `p95 <= 800 ms`, or `TODO(metric):`). |

# Technical Design (PRD): [Feature ID / Feature Name]

* **Accountable Human:** [Name / Role]

> [!IMPORTANT]
> **Zero Spec Drift:**
> * **DO NOT** paste hundreds of lines of raw SQL DDL, Protobuf definitions, or full JSON schemas.
> * Summarize the delta and link to actual source files (Ground Truth), e.g., `[DDL Migration](file:///db/migrations/002_add_user_status.sql)`.

## 1. Specifications & Scope
* **In-Scope:** Technical components added or modified.
* **Out-of-Scope:** Explicitly excluded work.

### 1.1. Delta Specs
> *List strictly **one file per line** (functional package and key source changes via `file:///` or backtick paths; omit tests and mocks).*
- **[ADDED]** `[relative/path/to/new_file.go](file:///path/to/file.go)` — Short description of the added module or function.
- **[MODIFIED]** `[relative/path/to/changed_file.go](file:///path/to/file.go)` — Summary of behavioral changes.
- **[REMOVED]** `[relative/path/to/removed_file.go](file:///path/to/file.go)` — Reason for removal or deprecation.

## 2. System Architecture & Topology
* **Component Interaction:** Service boundaries and call graph (e.g., Frontend <-> Backend <-> Database / Message Bus).
* **Data Flow:** Request path from caller to storage and back.

```mermaid
flowchart LR
    Client["Client / Caller"] --> Service["Target Service"]
    Service --> DB[("Database / Store")]
```

## 3. API Contracts & Schemas
> *Document only new or changed endpoints. Full schemas live in [API Schemas](file:///api/)*

### REST API
* `POST /api/v1/...`
  * Request body schema (JSON)
  * Response body schema (JSON)
  * Status codes (200, 400, 401, 500)

### Protobuf / Message Bus Events
* Event payloads and gRPC / REST contract changes.

## 4. Database Schema & Indexes
> *Summarize column and index changes. Full DDL scripts live in [Migrations](file:///db/migrations/)*

* **Modified / New Tables:** Concise table and column overview.
* **Indexes:** Indexes added for query patterns (`EXPLAIN`).
* **Constraints:** `UNIQUE`, Foreign Key, and `CHECK` constraints.

## 5. Finite State Machine (FSM)
Entity lifecycle, allowed transitions, and forbidden states:
* **States:** `Draft` -> `Active` -> `Completed` / `Cancelled`
* **Forbidden transitions:** e.g., direct transition from `Cancelled` to `Active` is blocked.

## 6. Security & Threat Model
* **Authentication & Authorization:** Callers allowed to invoke each endpoint.
* **Validation Rules:** Sanitization, length bounds, rate limiting.
* **Sensitive Data:** Password hashing, token handling, PII protection.

## 7. Testing Invariants (QA)
> *Placement priority: `regression` (existing suite) -> `extend` (existing test) -> `push_down` (Unit/Component/API) -> `new` (new E2E only for new CUJ / cross-service seam / `[SCN-SEC-*]`). Keep table compact (<= 15 rows).*

| SCN-ID | Layer | Action | Target / Existing Test | Technique | Service Coverage |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `SCN-001` | `UI-E2E` | `extend` | `tests/e2e/checkout.spec.ts` | Happy Path + `422` | `DIRECT: web`, `TRANSITIVE: orders` |
| `SCN-002` | `Unit` | `new` | `internal/domain/rules_test.go` | BVA + Decision Table | `DIRECT: orders` |
| `SCN-SEC-01` | `API` | `new` | `tests/api/authz.spec.ts` | BOLA (`QA-SEC-01`) | `DIRECT: orders` |
| `SCN-003` | `UI-E2E` | `regression` | `@spec:SPEC-CHECKOUT` | Existing CJ | `TRANSITIVE: orders` |

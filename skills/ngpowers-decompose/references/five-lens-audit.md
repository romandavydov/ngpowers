# 5-Lens Multi-Role Audit Checklist

Use this reference during **Step 2** of `ngpowers-decompose` to audit requirements and existing code across all 5 engineering lenses without introducing stack lock-in.

## Lens 1: Product Owner (PO) — Value, Priorities & Pruning
- Define the concrete user/business problem and measurable success metric / Business DoD.
- State the minimal MVP boundary and an explicit `Non-Goals (Out-of-Scope)` list.
- Prune unrequested features, speculative abstractions, and unneeded backward compatibility (YAGNI).

## Lens 2: Business Analyst (BA) — Scenarios, FSM & Edge Cases
- **Actors & Happy Path:** enumerate every actor (human roles and external systems) and primary flow.
- **Finite State Machine (FSM):** list entity states, allowed transitions, terminal states, and **forbidden** transitions (write `Stateless / N/A` if none).
- **Edge-Case Radar:**
  - Duplicate submissions / double-clicks / retries (idempotency keys or unique constraints).
  - Concurrent updates to the same record (optimistic locking `version` or `SELECT ... FOR UPDATE`).
  - Empty lists, boundary limits, pagination cursors/caps, timezone/rounding rules, partial failures in batch operations.

## Lens 3: Systems Analyst (SA) & Architect — Contracts, Data & Shift-Left Security
- **Gap Analysis (`As-Is vs To-Be`):** separate reused existing modules, `[MODIFIED]` files, and `[ADDED]` files with verified repo links.
- **Database Contracts:** tables, types, `NOT NULL`, `UNIQUE`, foreign keys, **indexes aligned to actual `WHERE / ORDER BY` queries**, and reversible/zero-downtime migration notes.
- **API / Event Contracts:** exact REST/gRPC paths or event topics, Request/Response DTOs, error codes (`400/401/403/404/409/422/500`), broker payloads, and detected codegen tool (`oapi-codegen`, `protoc`, `buf`, `sqlc`, `orval`, `openapi-typescript`, Pydantic/OpenAPI).
- **Shift-Left Security & Reliability:**
  - Map Trust Boundaries and STRIDE threats (authN/authZ, RBAC, tenant isolation, IDOR/BOLA, SSRF, injection, secret handling via `*_env` vars).
  - When `ngpowers-security-ciso` *(when enabled)* applies (`security.require_negative_security_tests: true` default), attach at least one verifiable `[SCN-SEC-*]` negative scenario for every `CRITICAL`/`HIGH` STRIDE threat (e.g., cross-tenant access returns `403`/`404`, invalid signature rejected).
  - Specify timeouts, bounded retries, rate limits, and new configuration keys/env vars.

## Lens 4: Stack-Neutral Layer Hygiene (Backend & Frontend Leads)
Defer language-specific idioms to the matching stack skill (`ngpowers-<stack>` *(when enabled)*); enforce clean boundaries uniformly:
- **Backend (Go / Python / Rust / C#/.NET / Node/TS):**
  - Layering: `Transport/Handler/Controller` (parse, validate, status mapping) -> `UseCase/Service` (domain rules, transactions) -> `Repository/Adapter` (DB/external clients) -> `Domain` (entities, errors).
  - Prevent God-files (> 300–500 LOC): split cohesive handlers/services by sub-domain within the module/package.
- **Frontend (React / Next.js / Vue / TypeScript):**
  - FSD / Clean UI layering: `pages/app` (routing, SSR/CSR boundary) -> `widgets` -> `features` (actions, forms) -> `entities` (models, cards) -> `shared` (UI kit, API client, hooks).
  - MUST cover **4 Core + 5 Conditional UI states** (`Loading`, `Empty`, `Error`, `Success` + conditional `Submitting`, `Partial/Degraded`, `Forbidden/401`, `Validation/Dirty`, `Offline/Reconnecting` per `test-design-playbook.md`).
  - Keep HTTP calls and state management (Query/Store/Composables/Hooks) out of presentation templates.

## Lens 5: Team Lead — Delivery Readiness
- Confirm every non-Foundation slice delivers testable end-to-end value independently.
- Map inter-task dependencies as a cycle-free wave DAG (`Wave 0` -> `Wave 1..N`).
- Flag shared lockfiles, entrypoints, migrations, and registration files so parallel tasks in the same wave stay conflict-free in isolated Git Worktrees.

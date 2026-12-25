# Task Checklist: [Feature ID / Feature Name]

> [!NOTE]
> **Instructions for Coder Agent (`ngpowers-coder`):**
> * In **Phase 2**, break **Phase 3** down to **concrete target files and methods** (e.g., `- [ ] Implement internal/transport/http/user_handler.go:GetUserProfile`).
> * **Parallel development:** Mark independent subtasks with `[Parallel Subagent]` (e.g., `- [ ] [Parallel Subagent] Build UI component src/components/UserCard.tsx`) so work runs concurrently in isolated streams.
> * Progress is enforced by `ngpowers pre-commit-gate`. Mark completed items `[x]`.

## Implementation Preparation
* **Accountable Human:** [Name / Role]
* **Affected Services / Directories:** [Specify directories, e.g., services/catalog-svc, apps/web]
* **Dependencies:** [New external packages or 'None']
* **Rollback Strategy:** [Brief rollback steps for code and database changes]

## Execution Streams (Phase 3)
* **`Stream A [ngpowers-backend-dev | --stream backend]`:** `[backend files; exclude .sql/migrations/ when Stream D is active; empty if N/A]`
* **`Stream B [ngpowers-frontend-dev | --stream frontend]`:** `[frontend files; empty if N/A]`
* **`Stream C [ngpowers-qa | --stream tests | Red-TDD]`:** `[contract, integration, E2E, and [SCN-SEC-*] tests against frozen contracts]`
* **`Stream D [ngpowers-dba | --stream dba]`:** `[db/migration files; empty if N/A]`

---

## SDLC Phase Gates

- `[/]` Phase 0: Business Goals & Concept
    - `[x]` Draft `purpose.md`
    - `[x]` Confirm goals with the user
- `[/]` Phase 1: Architecture & Technical Design
    - `[ ]` Design database migrations (tables, indexes, constraints)
    - `[ ]` Design API contracts (REST/gRPC request and response schemas)
    - `[ ]` Draft `prd.md`
- `[ ]` Phase 2: Implementation Plan
    - `[ ]` List files to create or modify
    - `[ ]` Identify internal dependencies and packages
    - `[ ]` Detail concrete steps under Phase 3 below
- `[ ]` Phase 3: Local Implementation
    - `[ ]` Write DB migration DDL: `db/migrations/...sql`
    - `[ ]` Implement backend domain logic and repositories: `internal/...`
    - `[ ]` Implement HTTP/gRPC handlers: `internal/transport/...`
    - `[ ]` Build frontend UI components: `src/components/...`
    - `[ ]` Wire frontend API integration: `src/api/...`
- `[ ]` Phase 4: Verification & Testing
    - `[ ]` Verify build, compilation, and lint checks
    - `[ ]` Write and run unit tests
    - `[ ]` Run E2E suites per `verify.testing_tiers` and Test Placement matrix (regression / extend / new as applicable)
    - `[ ]` Run security and vulnerability checks (gosec, npm-audit, CISO triage)
    - `[ ]` Generate verification report `walkthrough.md`

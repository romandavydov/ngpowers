---
task_id: NGP-3
parent_id: NGP-1
item_type: task
wave: 1
external_key: ""
---
# Subtask Spec: [TASK-ID] — [Vertical PR Slice Title]

> [!NOTE]
> **Self-Contained PR Slice Specification:**
> Replaces `{proposal, prd, tasks}.md` with a single implementation-ready document.
> Holds 100% of the business context, contracts, file boundaries, and checklists needed to build and verify this PR in an isolated Git Worktree.

---

## 1. Slice Passport & Business Goal (PO & Team Lead Context)
* **Parent Epic:** `[EPIC-ID]` ([epic_decomposition.md](../epic_decomposition.md))
* **Wave & Dependencies:** `Wave [0|1|2]` | **Depends On:** `[None | NGP-2]` | **Mode:** `[Sequential | Parallel Subagent]`
* **Stack & Type:** `[Foundation | Backend Slice | Frontend Slice | Fullstack Slice]` | **Size:** `[S | M]`
* **Business Outcome:** [2-3 sentences explaining the concrete user or contract value delivered by this PR]

---

## 2. Technical Design, Contracts & Logic (SA + Back/Front Lens)

### 2.1. Interface Contracts (API / DB / Events / UI Props)
> *Fill only applicable subsections (mark UI = `N/A` for pure backend, SQL = `N/A` for pure frontend). Link to existing schemas instead of pasting large dumps.*

* **Input (Request DTO / Params / Event Payload / UI Props):**
  ```json
  {
    "field_name": "string (required, max=128)"
  }
  ```
* **Output & Status Codes (Response DTO / State Changes):**
  - `200 OK / 201 Created`: success response shape.
  - `400 Bad Request`: input validation errors.
  - `401 / 403 / 404 / 409 / 422`: domain and transport errors.
* **DB Queries / State & UI Views:**
  - *Backend:* tables, indexes, transaction boundaries (`BEGIN/COMMIT`), idempotency.
  - *Frontend:* store (Zustand / TanStack Query), routing, **4 UI states** (`Loading Skeleton`, `Empty State`, `Error State + Retry`, `Success View`).

### 2.2. Algorithm & Edge Cases
1. [Step 1: validate input DTO and check caller authorization]
2. [Step 2: invoke domain use case / repository transaction and handle uniqueness conflicts]
3. [Step 3: map domain errors to transport status codes / update client store]

---

## 3. Change Boundaries & Worktree Isolation (Delta Specs & Scope Guard)

### 3.1. IN-SCOPE: Allowed Files (`Delta Specs`)
> *Enforced by `ngpowers validate-delta` to prevent scope creep and merge conflicts.*
- **[ADDED]** `path/to/new_file.go` — [Module or component purpose] *(new files use backticks, not `file:///` links)*
- **[MODIFIED]** `[path/to/existing_file.go](file:///path/to/existing_file.go)` — [Functions or structs updated]

### 3.2. Execution Streams (Phase 3)
- **`Stream A [ngpowers-backend-dev | --stream backend]`:** `[backend files; exclude .sql/migrations/ when Stream D is active; N/A if unused]`
- **`Stream B [ngpowers-frontend-dev | --stream frontend]`:** `[frontend files; N/A if unused]`
- **`Stream C [ngpowers-qa | --stream tests | Red-TDD]`:** `[contract/E2E/[SCN-SEC-*] tests for M/L or cross-stack slices]`
- **`Stream D [ngpowers-dba | --stream dba]`:** `[db/migration files; N/A if unused]`

### 3.3. OUT-OF-SCOPE: Hard Prohibitions
- **FORBIDDEN** to implement or modify endpoints/components owned by sibling subtasks (`[list sibling TASK-IDs]`).
- **FORBIDDEN** to change DB migrations or base contracts outside `Task 0 (Foundation)`.
- **FORBIDDEN** to create monolithic God-files (>300-500 lines) or leave dead/commented code.

---

## 4. Implementation Checklist & Verification (Implementation & QA Plan)

### 4.1. Implementation Plan (Phase 3 Coder Checklist)
- [ ] **Data / API client layer:** Implement `[specific repository file & method / HTTP client]`
- [ ] **Domain / state layer:** Implement `[specific use case file & method / hook or store]`
- [ ] **Transport / UI layer:** Implement `[specific handler / UI widget or form]`
- [ ] **Unit & integration tests:** Cover happy path and error branches in `[test file path]`

### 4.2. Acceptance Scenarios (BDD QA Invariants — Given / When / Then)
| SCN-ID | Layer | Action | Target / Existing Test | Technique |
| :--- | :--- | :--- | :--- | :--- |
| `SCN-01` | `API` | `new` | `tests/api/orders.spec.ts` | Happy Path + FSM |
| `SCN-02` | `Unit` | `push_down` | `internal/usecase/orders_test.go` | BVA + Negative |
| `SCN-SEC-01` | `API` | `new` | `tests/security/orders_auth.spec.ts` | Negative Security (`CRITICAL`/`HIGH` STRIDE: IDOR/auth/injection) |

### [SCN-01] Successful operation (Happy Path)
- **Type:** API
- **Action:** new
- **Given:** [Initial DB/state and authorized caller]
- **When:** [API call / UI action]
- **Then:** [Expected status code, DB / UI state]

### [SCN-02] Error handling / Edge case
- **Type:** Unit
- **Action:** push_down
- **Given:** [Invalid input / duplicate / missing permission]
- **When:** [API call / form submission]
- **Then:** [Rejected with `4xx`; state remains consistent]

### 4.3. Verification Commands & Rollback Strategy
* **Build, lint, and test commands:**
  ```bash
  # Example: go test -v ./internal/... && golangci-lint run
  ```
* **Rollback Strategy:** [How to revert this PR safely if a regression occurs]

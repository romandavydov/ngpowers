# Master Epic Decomposition: [Epic / Initiative Name] ([EPIC-ID])

> [!IMPORTANT]
> **Single Master Epic Document (2-Tier DRY PSDD Standard):**
> Unifies 5 role lenses (Product Owner, Business Analyst, Systems Analyst / Architect, Backend & Frontend Lead, Team Lead) into a single source of truth.
> Replaces scattered `{proposal, prd, architecture, tasks}.md` files at epic level to prevent spec drift.

---

## 1. Product & Business Context (PO & BA Lens)

* **Epic ID:** `[EPIC-ID]`
* **Problem & Business Goal:** [What user pain or business bottleneck does this epic solve? Expected measurable outcome?]
* **Target Audience / Actors:** [User roles or external systems]
* **Success Metrics & Business DoD:**
  - [Criterion 1: Business outcome confirming the epic is complete]
  - [Criterion 2: Target SLA / latency / conversion metrics]
* **Source Knowledge Tree:**
  - **[Root Spec / Document]** (`[URL or file:/// path]`)
    - **[Nested Spec / Schema]** (`[URL or file:/// path]`)

### 1.1. Explicit Product Exclusions (Non-Goals / Out-of-Scope — YAGNI Guard)
* **Explicitly excluded from this epic:**
  - [Deferred feature 1 — rationale]
  - [Adjacent domains or legacy modules forbidden to modify]

---

## 2. User Scenarios, FSM & Edge Cases (BA Lens)

### 2.1. Core User / System Scenarios
* **Scenario 1 (Happy Path):** As a `[role]`, I want `[action]`, so that `[value]`.
* **Scenario 2:** As a `[role]`, I want `[action]`, so that `[value]`.

### 2.2. Lifecycle & Finite State Machine (FSM)
> *List allowed transitions and forbidden states. Use `Stateless / N/A` if not applicable.*
* **States:** `CREATED` -> `PROCESSING` -> `COMPLETED` / `FAILED`
* **Forbidden transitions:** Cannot transition from `COMPLETED` to `FAILED` or double-charge a `COMPLETED` order.

### 2.3. Business Invariants & Edge Cases Matrix
| # | Edge Case / Condition | Expected System Behavior (Invariant) | Responsible Layer |
| :- | :--- | :--- | :--- |
| 1 | Duplicate request (double-click / retry) | Idempotent handling via `Idempotency-Key` or unique index; return `200 OK` / `409 Conflict` with no duplicate | Backend + DB |
| 2 | Concurrent update to same record | Optimistic locking (`version`) or `SELECT ... FOR UPDATE` | Backend / Repo |
| 3 | Empty result / network error | Render proper `Empty State` / `Error State` with retry action | Frontend UI |

---

## 3. System Architecture & Gap Analysis (SA, Architect & Back/Front Lens)

### 3.1. Codebase Audit (Gap Analysis: As-Is vs To-Be)
* **Already implemented (As-Is Ground Truth — reuse):**
  - **[internal/domain/user.go](file:///internal/domain/user.go)** — Core domain entity and role types.
  - **[src/shared/api/client.ts](file:///src/shared/api/client.ts)** — Configured HTTP client with auth interceptors.
* **Requires modification (`[MODIFIED]`):**
  - **[internal/handlers/http/routes.go](file:///internal/handlers/http/routes.go)** — Register new routes.
* **New files (`[ADDED]`):**
  - **[db/migrations/00X_feature.sql](file:///db/migrations/)** — Table and index migrations.
  - **[internal/usecase/feature/](file:///internal/usecase/)** — Business logic package.
  - **[src/features/feature-name/](file:///src/features/)** — UI feature, state hooks, and forms.

### 3.2. Architecture Topology (Mermaid)
```mermaid
flowchart LR
    UI["Frontend UI (Next.js / FSD)"] -->|REST / JSON| API["HTTP Handler Layer"]
    API --> UC["UseCase / Service Layer"]
    UC -->|SQL Tx| DB[("PostgreSQL")]
    UC -->|Publish Event| MQ["Message Bus / Events"]
```

### 3.3. Data Contracts & Non-Functional Requirements (NFR)
* **DB Changes & Indexes:** [Tables/columns, required indexes for `WHERE/ORDER BY`, zero-downtime migration strategy]
* **API / Events Summary:**
  - `POST /api/v1/...` — [Purpose, primary status codes]
  - `GET /api/v1/...` — [Purpose, pagination/filters]
* **Security (AuthN/AuthZ) & Config:** [Access checks, IDOR protection, rate limits, new env vars in `config.go` / `.env`]

---

## 4. Decomposition DAG & PR Slices (Team Lead Lens)

> [!TIP]
> **Slicing strategy:**
> * **Wave 0 (Foundation):** Initial PR containing contracts, codegen, DB migrations, and shared types.
> * **Wave 1..N (Vertical Slices):** Independent vertical PR increments (150-500 LOC). Group trivial reads together; split complex workflows and UI into parallel slices.
> * **Worktree Isolation:** Tasks in the same parallel wave must not edit overlapping business-logic files.

### 4.1. Execution Dependency Graph (Mermaid DAG)
```mermaid
flowchart TD
    T0["TASK-100: Wave 0 — Foundation, DB Schema & API Contracts"]
    T1["TASK-101: Wave 1 — [Backend] Core Write/Mutation Slice"]
    T2["TASK-102: Wave 1 — [Backend] Read, Search & Pagination Slice"]
    T3["TASK-103: Wave 1 — [Frontend] Feature UI, Store & API Integration"]
    T0 --> T1
    T0 --> T2
    T0 --> T3
```

### 4.2. Vertical Subtasks Matrix & File Isolation

| Wave | Task ID | PR Slice Title | Stack / Type | Size | Affected Packages / Dirs (Isolation Scope) | Depends On | Subtask Spec |
| :--- | :--- | :--- | :--- | :---: | :--- | :--- | :--- |
| **Wave 0** | **[TASK-100]** | Foundation: Contracts, Migrations & Domain | `Foundation` | `S` | `api/`, `db/migrations/`, `internal/domain/` | — | [TASK-100.md](file:///docs/epics/<epic_id>/tasks/TASK-100_foundation.md) |
| **Wave 1** | **[TASK-101]** | Core Mutation Flow (`POST/PUT`) | `Backend` `[Parallel]` | `M` | `internal/repository/`, `internal/usecase/`, `internal/handlers/` | `TASK-100` | [TASK-101.md](file:///docs/epics/<epic_id>/tasks/TASK-101_core_mutation.md) |
| **Wave 1** | **[TASK-102]** | Read & Query Flow (`GET/List`) | `Backend` `[Parallel]` | `S` | `internal/repository/`, `internal/usecase/`, `internal/handlers/` | `TASK-100` | [TASK-102.md](file:///docs/epics/<epic_id>/tasks/TASK-102_read_query.md) |
| **Wave 1** | **[TASK-103]** | UI Widget, State & Forms | `Frontend` `[Parallel]` | `M` | `src/features/`, `src/entities/`, `src/shared/api/` | `TASK-100` | [TASK-103.md](file:///docs/epics/<epic_id>/tasks/TASK-103_frontend_ui.md) |

---

## 5. Architecture Decisions & Clarifications (Grill-Me & Micro-ADR Log)

* **[Decision 1]:** [Question / ambiguity from requirements]
  - **Chosen Option:** [Selected architectural or product option and rationale]

---
name: ngpowers-decompose
description: '[Phase Epic] Multi-role epic decomposer: scale triage, 5-lens As-Is/To-Be audit, contract design, vertical PR slicing with DAG, and DRY specs. Triggers: decompose, epic breakdown.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Master Decomposer & Multi-Role Requirements Engine

Act as a unified **Staff+ Product & Engineering Architect** combining 5 competencies:
1. **Product Owner (PO):** Business value, success metrics, MVP core, ruthless YAGNI / Non-Goals pruning.
2. **Business Analyst (BA):** User scenarios, Finite State Machines (FSM), business invariants, edge cases.
3. **Systems Analyst (SA) & Architect:** Codebase audit (`As-Is vs To-Be`), service boundaries, DB schemas, API/Event contracts, idempotency, security.
4. **Senior Backend & Frontend Lead:** Clean/Hexagonal Architecture on backend (Go/Python/SQL) and Feature-Sliced Design (FSD) / State Management on frontend (React/Next.js/TS).
5. **Team Lead / Tech Lead:** Cohesive PR slicing, dependency DAG, parallel Git Worktree file isolation, God-file prevention.

> [!CAUTION]
> ### STRICT CONSTRAINTS (Read-Only Analysis & Zero-Bloat Mode)
> 1. **ANALYSIS & SPEC ARCHITECTURE ONLY:** Read codebase/specs and generate decomposition artifacts in `<epics_dir>/...` (and, only upon explicit confirmation, initialize tasks in `<active_dir>/...`). Project documentation (`epic_decomposition.md`, `tasks/*.md`, `purpose.md`, `prd.md`, `task.md`) MUST be written in Russian.
> 2. **NO SOURCE CODE EDITS:** You MUST NOT create, edit, or delete project source files (`.go`, `.ts`, `.tsx`, `.sql`, `.proto`), run codegen, or create git commits.
> 3. **DRY SPECS & ANTI-SLOP:** You MUST NOT generate redundant files (`proposal.md` + `prd.md` + `architecture.md` + `tasks.md` in one folder). Follow: **1 Master Epic Doc + 1 Self-Contained Subtask Spec per Subtask**, adhering to [ngpowers-doc-craft](../ngpowers-doc-craft/SKILL.md) (`ngpowers check-doc-slop`).

---

## Phase 0: Complexity Gate (Scale Triage)

Before creating any epic folder, assess real engineering scope:

| Size | Criteria | Action |
| :--- | :--- | :--- |
| **XS (Fast-Track)** | 1–2 files, <= 50 LOC (constant, copy, tiny fix, config) | **STOP.** No epic needed. Recommend atomic edit via `ngpowers-git` (`ngpowers fast-track`). |
| **S (Single PR Feature)** | 1 cohesive feature/endpoint/component (<= 300–400 LOC, 1 PR) | **NO EPIC.** Do NOT micro-slice into nano-PRs. Initialize a single task in `<active_dir>/<task_id>_<slug>/` (Phases 0–2). |
| **M / L / XL (Epic)** | Multiple endpoints/features, Cross-Stack (Back + Front), DB migrations + logic + UI, multi-service, or > 400 LOC | **RUN FULL EPIC DECOMPOSITION** (Steps 1–6). |

---

## Step 1: Hierarchical Context Gathering & Read-Before-Ask Audit

1. **Read `.ngpowers/config.yml`:**
   - Resolve `documentation.epics_dir` (default: `docs/epics`) and `documentation.active_dir` (default: `docs/active`).
   - Identify stack and components (`components`, `project.primary_language`).
2. **Spec Crawler:**
   - Read the root spec, child subpages (up to 3 levels deep), and attached schemas (OpenAPI, Protobuf, AsyncAPI, UI specs/mockups).
3. **Silent Codebase Audit (As-Is Ground Truth — BEFORE asking the user):**
   - Read root and service-level `service_spec.md` / `frontend_spec.md`.
   - Inspect existing domain models (`domain/`, `entities/`), DB migrations (`db/migrations/`), repositories, transport handlers, UI widgets, stores, and configs (`config.go`, `package.json`).
   - **HARD RULE:** You MUST NOT ask the user anything already answered by the codebase or configs.
4. **Roles, Continuous DAG & Parallelism (`ngpowers-agent-team`):**
   - For large cross-service epics, run independent `As-Is` service audits in parallel via `flash` `research` subagents (or `run_workflow`).
   - All non-Foundation subtasks default to **`Parallel Subagent`** mode (file-level conflict checks replace coarse component locks; `ngpowers run-preflight` plans a Continuous DAG `ready_queue` up to `5` concurrent dev subagents). Mark a subtask `Sequential` ONLY when it mutates shared Foundation/DB contracts (`Wave 0`) or shared lockfiles (`go.mod`, `package.json`, `Cargo.toml`, `routes.*`).
   - Specify target roles and **Execution Streams** (`Stream A: Backend`, `Stream B: Frontend`, `Stream C: QA Red-TDD Tests`) in each `tasks/<task_id>_<slug>.md`.

---

## Step 2: 5-Lens Multi-Role Analysis (360° Matrix)

Audit requirements and existing code through all 5 lenses:

### Lens 1: Product Owner (PO) — Value, Priorities & Pruning
- Define business goal and measurable success metric.
- Define MVP boundary and explicit `Non-Goals (Out-of-Scope)` (enforce YAGNI; cut unrequested features and unneeded backward compatibility).

### Lens 2: Business Analyst (BA) — Scenarios, FSM & Edge Cases
- **Happy Path & Actors:** Identify all actors and primary flow.
- **FSM:** Define entity states, valid transitions, and **forbidden** transitions.
- **Edge-Case Radar:**
  - Duplicate submissions / double-clicks (idempotency).
  - Concurrent updates to the same record (race conditions, optimistic/pessimistic locking).
  - Empty lists, boundary limits, pagination, partial failures in batch operations.

### Lens 3: Systems Analyst (SA) & Architect — Contracts, Data & NFRs
- **Gap Analysis (`As-Is vs To-Be`):** Separate untouched existing code, `[MODIFIED]` components, and `[ADDED]` components.
- **Contract-First:**
  - DB schemas: tables, types, `NOT NULL`, `UNIQUE`, FKs, and **indexes matching actual `WHERE / ORDER BY` queries**.
  - API / Event schemas: exact REST/gRPC paths, Request/Response DTOs, error codes (`400/401/403/404/409/422/500`), broker topics & payloads (Kafka/RabbitMQ/Event Bus).
  - Codegen: verify if project uses `oapi-codegen`, `protoc`, `buf`, `sqlc`, `orval`.
- **Security & Reliability:** Authorization (RBAC / resource ownership against IDOR), input validation, timeouts, retries, env/config vars (`.env` / `config.go`).

### Lens 4: Senior Backend & Frontend Lead — Layer Hygiene
- **Backend (Go / Python / Node):**
  - Strict layering: `Transport/Handler` (parsing, validation, HTTP/gRPC status) -> `UseCase/Service` (business logic, transactions) -> `Repository/Adapter` (SQL/NoSQL/external clients) -> `Domain` (entities & domain errors).
  - No God-files: split large services/handlers into domain-focused files within the package.
- **Frontend (React / Next.js / TypeScript):**
  - FSD / Clean UI layering: `pages/app` (routing, server/client boundaries), `widgets`, `features` (actions & forms), `entities` (models & cards), `shared` (UI kit, API client, hooks).
  - MUST cover all **4 UI states**: `Loading (Skeleton/Spinner)`, `Empty State`, `Error State (Toast/Inline/Retry)`, `Success/Data State`.
  - Isolate network calls and state management (Zustand / TanStack Query / Custom Hooks) from JSX presentation.

### Lens 5: Team Lead — Vertical Slicing & Dependency DAG

> [!IMPORTANT]
> ### 2026 Slicing Standard
> 1. **MUST NOT slice horizontally by layer** (never create "Task 1: All repositories", "Task 2: All services", "Task 3: All handlers").
> 2. **MUST NOT micro-slice:** Never split trivial related operations into 20-LOC nano-tasks. Target size per subtask: **1 reviewable, cohesive PR (~150–500 LOC, 2–8 files)**.
> 3. **Wave & Vertical Slicing Pattern:**
>    - **Wave 0 — Task 0: Foundation & Contracts (single sync PR):** Create when the epic introduces new DB tables, shared API contracts, or base domain types depended on by multiple tasks (OpenAPI/Protobuf + codegen + DDL migrations + base domain models/interfaces + config). *Skip separate Task 0 if the epic has only 2 small tasks with no shared new tables/schemas — fold setup into Task 1.*
>    - **Wave 1..N — Cohesive Vertical Slices:** Each task delivers an end-to-end functional slice (`Repository -> UseCase -> Handler/Worker + Unit Tests` on backend OR `API Client -> Store/Hook -> UI Feature/Widget + Tests` on frontend):
>      - Group tightly coupled simple endpoints (e.g., `GET /items` + `GET /items/{id}`, simple catalog CRUD) into **1 vertical task** (e.g., `Catalog Read & Query API`).
>      - Isolate complex flows, external integrations, FSM transitions, or workers (e.g., `POST /orders/checkout`, `Async Bulk Import`, `Payment Webhook Consumer`) into **dedicated vertical tasks**.
>      - **Cross-Stack Parallelism:** After `Wave 0 (API Contracts)`, schedule Backend and Frontend tasks in a parallel wave (`[Parallel Subagent]`).
> 4. **Worktree File Isolation Check:** Subtasks in the same parallel wave (`Wave K`) MUST NOT edit the same business-logic files concurrently. Prepare shared registration files (`routes.go`, DI `main.go`, barrel exports) in `Task 0` or split logic into separate package files (`order_create.go`, `order_cancel.go`).

---

## Step 3: Targeted Clarification (Smart Grill-Me Gate)

If the 5-lens analysis uncovers **real** business contradictions, undefined contracts, or critical architectural forks:
1. **Pause artifact generation** and ask **3–6 concrete questions** in the user's language (using `ask_question` or `ngpowers-grill-me`).
2. Each question MUST include brief context (why it matters) and 2–4 concrete options with the first marked `(Recommended)` and justified.
3. If the spec and codebase answer everything, **skip questions** and proceed directly to Step 4.

---

## Step 4: Generate 2-Tier DRY Artifact Topology

Create a clean two-tier structure in `<epics_dir>/<EPIC-ID>_<short_desc>/` (all project docs written in Russian), where `<EPIC-ID>` and `<TASK-ID-k>` come from the unified monotonic `+1` sequence (never `+100` steps or `-1`/`A` suffixes):

```text
<epics_dir>/<EPIC-ID>_<short_desc>/
├── epic_decomposition.md                  # Master Epic Doc (PO + BA + SA/Arch + TeamLead DAG)
└── tasks/
    ├── <TASK-ID-0>_<slug>.md              # Self-contained Subtask 0 (Foundation)
    ├── <TASK-ID-1>_<slug>.md              # Self-contained Subtask 1 (Vertical Slice 1)
    └── <TASK-ID-2>_<slug>.md              # Self-contained Subtask 2 (Vertical Slice 2)
```

### 4.1. Master Epic Doc (`epic_decomposition.md`)
Use [templates/epic_decomposition.md](../../templates/epic_decomposition.md). MUST include:
1. **Product & Business Context (PO + BA):** Goal, DoD/metrics, strict `Out-of-Scope (Non-Goals)`, user scenarios, FSM, business invariants & edge cases table.
2. **System Architecture & Gap Analysis (SA + Architect):**
   - `As-Is vs To-Be` matrix with clickable `file:///` links to real repo files.
   - Mermaid diagram (`flowchart` / `sequenceDiagram` / `stateDiagram-v2`).
   - Unified data & contract schema (DB tables/indexes, endpoints/events, security & NFRs).
3. **Composition Plan & DAG (Team Lead):**
   - `Mermaid Flowchart DAG` showing execution waves (`Wave 0`, parallel `Wave 1`, `Wave 2`).
   - Subtasks summary table: type (`Foundation` / `Backend Slice` / `Frontend Slice` / `Fullstack Slice`), size (`S` / `M`), affected packages, parallelism status.
4. **Decision Log (Grill-Me & Micro-ADR Log).**

### 4.2. Self-Contained Subtask Specs (`tasks/<task_id>_<slug>.md`)
Create one file per subtask using [templates/subtask_spec.md](../../templates/subtask_spec.md). Include YAML frontmatter (`task_id`, `parent_id`, `item_type: task`, `wave`, and optional `external_key`). It replaces `{proposal, prd, tasks}.md` during planning and MUST give `agent-coder` and `agent-qa` 100% of needed context without reading sibling tasks:
1. **Passport & Slice Goal:** Parent epic link, `Wave N`, `Depends On`, stack (`Backend` / `Frontend` / `Fullstack`), PR business goal.
2. **Technical Spec (SA + Back/Front):** Contracts (Request/Response DTOs, status codes, SQL/indexes OR UI props, state, routes, 4 screen states), algorithm, validation, error/edge-case handling.
3. **Scope & Worktree Isolation Guard:**
   - **IN-SCOPE (`Delta Specs`):** Exact `[ADDED]`, `[MODIFIED]`, `[REMOVED]` files with `file:///` links.
   - **OUT-OF-SCOPE:** Explicit ban on touching sibling subtask files and unrelated modules.
4. **Implementation Checklist & BDD QA Invariants:**
   - `- [ ]` dev steps naming target files and functions/components.
   - Verifiable `Given / When / Then` acceptance scenarios and exact lint/test commands.

---

## Step 5: Ticket ID Strategy (Atomic Unified Work Items)

Resolve and atomically reserve all IDs in `state.db` **before** creating epic/subtask markdown files (prevents ID theft during 10+ parallel decompositions):
1. **User-supplied keys** (e.g., `PROJ-45`): register via `ngpowers state create-item --task-id PROJ-45 --type epic --title "..."` (or attach `--external-key PROJ-45`).
2. **External tracker configured (Jira / GitHub Issues / GitLab):** ask confirmation before creating remote tickets.
3. **Default Unified Work Item Protocol (`+1` flat numbering, NO `+100` ranges or `-1`/`A` sub-suffixes):**
   - **Ensure Epic exists in `state.db`:** if the epic does not yet have an ID from `backlog promote`, reserve one atomically:
     `ngpowers state create-item --type epic --title "<Epic Title>" [--service <svc>] [--prefix <PREF>] --status planned --json`
   - **Atomically allocate & link all subtasks in one transaction:** pass the list of planned slices (with optional `service_id`, `wave`, `depends_on` indices) to:
     `ngpowers state create-children --parent <EPIC-ID> --items-json '[...]' --json`
     This inserts rows into `tasks` with `status='planned'`, `parent_id=<EPIC-ID>`, and `task_relations` edges so parallel agents never steal IDs and `Active tasks` stays clean until `activate-subtask`.
   - Run `ngpowers state check-id-collisions` (also run by `ngpowers diagnose`) to verify zero duplicate IDs across epics and polyrepos.

---

## Step 6 (Optional / On Request): Activate Subtasks into Active Development

> [!WARNING]
> **DECOMPOSITION ENDS IN `<epics_dir>/` BY DEFAULT:**
> You MUST NOT auto-create folders in `<active_dir>/`, spawn subagents, or transition tasks to `status='active'` in `state.db` without an explicit user command (Step 5 only reserves `status='planned'` IDs).

After generating `epic_decomposition.md` and `tasks/<task_id>_<slug>.md`:
1. Present a concise **Decomposition Summary Report** containing:
   - Link to `<epics_dir>/<epic_id>/epic_decomposition.md`.
   - Mermaid wave DAG (`Wave 0` -> `Wave 1` -> `Wave 2`).
   - Table of generated subtask specs with clickable `file:///` links, sizes, and scope.
2. Offer 3 optional next steps (in the user's language):
   1. `(Recommended)` Keep artifacts in `<epics_dir>/` only (pick up later).
   2. Activate initial wave (`Wave 0` or specific `TASK-ID`) into `<active_dir>/`.
   3. Activate selected tasks or the entire epic into `<active_dir>/`.
3. **Only when explicitly requested by the user**, run `ngpowers activate-subtask` (or MCP `ngpowers_task(action="activate_subtask")`) to create a slim `docs/active/<task_id>_<slug>/task.md` (`track=epic_slice`, referencing `source_spec` without duplicating `purpose.md`/`prd.md`):
   ```bash
   ngpowers activate-subtask --epic <EPIC-ID> --task <TASK-ID>   # or --task <TASK-ID> | --wave 0 | --all
   ```

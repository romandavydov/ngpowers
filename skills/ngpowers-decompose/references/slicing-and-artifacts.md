# Vertical PR Slicing, Worktree Isolation & Artifact Guide

Use this reference during **Steps 2, 4, 5, and 6** of `ngpowers-decompose`.

## 1. 2026 Vertical PR Slicing Standard
1. **MUST NOT slice horizontally by layer** (never split into "All repos", "All services", "All handlers").
2. **MUST NOT micro-slice** trivial sibling operations into 20-LOC nano-tasks. Target size: **1 reviewable PR (`~150–500 LOC`, `2–8` files)**.
3. **Reviewer-Split Test:** split two changes into separate subtasks **only** if a reviewer could meaningfully reject one while approving the other. If both always merge or revert together, keep them in one slice.
4. **Wave Structure:**
   - **Wave 0 — Foundation & Contracts (single sync PR):** create when multiple tasks share new DB tables, API/event contracts, generated code, base domain types, or config registration. *Fold setup into Task 1 if the epic has only 2 small tasks without shared new tables/schemas.*
   - **Wave 1..N — Cohesive Vertical Slices:** deliver end-to-end behavior (`Repository -> UseCase -> Handler/Worker + Tests` or `API Client -> State/Hook -> UI Feature + Tests`).
     - Group tightly coupled simple endpoints (e.g., `GET /items` + `GET /items/{id}`, basic catalog CRUD) into **1 vertical task**.
     - Isolate complex workflows, FSM transitions, external webhooks, or background workers into **dedicated vertical tasks**.
     - **Cross-Stack Parallelism:** after `Wave 0` contracts freeze, schedule Backend and Frontend tasks in parallel (`[Parallel Subagent]`).

## 2. Worktree File Isolation & Shared Locks
- Subtasks in the same parallel wave (`Wave K`) MUST NOT edit the same business-logic files concurrently.
- Respect `parallelism.shared_lock_patterns` in `.ngpowers/config.yml` (e.g., `go.mod`, `Cargo.toml`, `package.json`, `pyproject.toml`, `*.csproj`, `routes.*`, `main.*`, `db/migrations/*`). Pre-wire shared registration/DI/barrel files in `Wave 0` or split logic into separate feature files inside the package.
- If a repository publishes `docs/` via Sphinx/ReadTheDocs/MkDocs, recommend setting a custom `documentation.epics_dir` outside the public site root to avoid leaking internal specs.

## 3. Delta Spec & Artifact Size Guardrails
- Keep `epic_decomposition.md` `<= 24 KB` (`documentation.size_budgets.epic_max_bytes: 24576`) and each `tasks/<TASK-ID>_<slug>.md` `<= 12 KB` (`documentation.size_budgets.subtask_spec_max_bytes: 12288`).
- Use **one file path per bullet line** under `Delta Specs` (`[ADDED]`, `[MODIFIED]`, `[REMOVED]`).
- **OpenSpec-style conciseness:** keep each `[MODIFIED]` requirement/delta description `<= 500` characters; link to the contract file instead of pasting large dumps.
- In subtask YAML frontmatter, always include `task_id`, `parent_id`, `item_type: task`, `wave`, and optional `external_key`. Keep the passport line `Wave N | Depends On: ...` in the first 35 lines without mentioning other `Wave M` numbers there.

## 4. Atomic `ngpowers db create-children` Payload Example
Pass `--items-json` (or `--items-file <path.json>`) to reserve IDs, set `spec_path`, and record `task_relations` edges in one SQLite transaction:

```json
[
  {
    "title": "Foundation: DB schema and OpenAPI contract",
    "wave": 0,
    "service_id": "orders-api",
    "spec_path": "docs/epics/NGP-1_subscriptions/tasks/NGP-2_foundation.md"
  },
  {
    "title": "Backend: subscription checkout API",
    "wave": 1,
    "service_id": "orders-api",
    "spec_path": "docs/epics/NGP-1_subscriptions/tasks/NGP-3_checkout_api.md",
    "depends_on": [0]
  },
  {
    "title": "Frontend: billing plan UI",
    "wave": 1,
    "service_id": "web-ui",
    "spec_path": "docs/epics/NGP-1_subscriptions/tasks/NGP-4_billing_ui.md",
    "depends_on": [0]
  }
]
```

*(Indices in `depends_on` are 0-based references within the same batch; existing `state.db` IDs are also accepted. If `spec_path` is unknown before IDs are allocated, update or fill it with the returned IDs consistently when writing markdown.)*

## 5. Step 6 Decomposition Summary Report Template (`<= 40` lines + table)
```markdown
### Epic Decomposition Ready: `<EPIC-ID>` — `<Title>`
- **Master doc:** [epic_decomposition.md](file:///...) (`X KB`, anti-slop `Y/100`)
- **Pre-flight DAG:** `ngpowers epic-plan --epic <EPIC-ID> --json` -> `<status>`
- **State DB:** `planned` (`<N>` subtasks linked; `check-id-collisions`: `0`)

```mermaid
flowchart TD
    T0["<ID-0>: Wave 0 — Foundation"] --> T1["<ID-1>: Wave 1 — Backend"]
    T0 --> T2["<ID-2>: Wave 1 — Frontend"]
```

| Wave | Task ID | Title | Stack / Mode | Size | Scope | Spec |
| :--- | :--- | :--- | :--- | :---: | :--- | :--- |
| Wave 0 | `<ID-0>` | ... | `Foundation` / `Sequential` | `S` | `api/`, `db/migrations/` | [spec](file:///...) |

Next step?
1. `(Recommended)` Keep artifacts in `<epics_dir>/` only.
2. Activate `Wave 0` (or one `TASK-ID`) into `<active_dir>/`.
3. Activate selected tasks or the entire epic (then execute via `ngpowers-run`).
```

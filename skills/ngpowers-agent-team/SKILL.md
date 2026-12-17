---
name: ngpowers-agent-team
description: 'Delegation-by-default multi-role orchestration (Thin Orchestrator, 5-role lean roster, dispatch handoffs, model tiering) for Phase 3 & Phase 4. Triggers: subagent, parallel team, orchestrate.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
optional_roles:
  - ngpowers-backend-dev
  - ngpowers-frontend-dev
  - ngpowers-qa
  - ngpowers-dba
  - ngpowers-architect
  - ngpowers-code-reviewer
  - ngpowers-security
---

# Multi-Agent Team Orchestration Protocol (Delegation-by-Default)

NGPowers enforces **Thin Orchestrator + Fresh Isolated Workers** with a mandatory single `accountable_human` per task/release.

## 0. Orchestration Modes (`profile.org_mode` & Track)

1. **`solo` (`org_mode: solo` or IDEs lacking native subagents):**
   - One lead agent switches **competence lenses** sequentially (`Product/Spec -> Implementation -> Verify/Security -> Ops`).
2. **`delegation_by_default` (`org_mode != solo`, standard/strict):**
   - **Context Isolation (`1 task = 1 worker`):** Even single-stack `lite` or `S` tasks MUST be delegated to 1 isolated Dev subagent via `ngpowers dispatch prepare` so the Orchestrator never pollutes its context with source dumps and compile/test retries.
   - **Parallel Fan-Out (`2–5 workers`):** Cross-stack `M/L/XL` tasks, multi-stream tasks (`backend` + `frontend` + `tests` Red-TDD), Continuous DAG `ready_queue` slices, and Phase 4 Verify (`QA + Code Reviewer + Security`) run **in parallel** (up to `circuit_breaker.max_parallel_dev_subagents`, default `5`).
   - **Micro exception:** Only `fast-track` 1-line/trivial edits (`<= 50` LOC) may execute inline or via a single `flash` worker.
3. **`regulated_review` (`pdlc_depth: strict` / critical changes / R2+ in `prod`):**
   - Strict separation between implementation authors and independent read-only verifiers (`ngpowers-code-reviewer`, `ngpowers-qa`, `ngpowers-security` *(when mounted; otherwise via `define_subagent`)*) plus strict `PreToolUse` delegation hooks (`ngpowers agy-hooks`) requiring an active `dispatched` handoff before worktree edits.

---

## 1. Thin Orchestrator Boundaries & Cross-IDE Routing

### 1.1. Strict Separation of Orchestrator and Executor
- **MUST NOT** read dozens of implementation files, debug multi-attempt compile loops, or implement backend/frontend/tests/reviews directly in the Orchestrator context when native subagents exist.
- **MUST** drive execution through `ngpowers flow` (`start`, `next`, `advance`) and `ngpowers dispatch` (`prepare`, `complete`, `status`).
- **MUST** spawn specialized subagents via the active IDE's native mechanism using role profiles synced from `agents/` (canonical prompts in `.ngpowers/agents/ngpowers-*.md`):

| Environment / IDE | Native Parallel Mechanism | Role Profile Path |
| :--- | :--- | :--- |
| **Google Antigravity** | `invoke_subagent` / `define_subagent` (multiple calls in one turn) | `.agents/agents/ngpowers-*.md` (`subagent: true`, `mainAgent: false`, role-scoped `tools:`) |
| **Claude Code** | `Agent` tool (parallel calls by subagent name) | `.claude/agents/ngpowers-*.md` |
| **Cursor** | Parallel Subagents / Background Agents | `.cursor/agents/ngpowers-*.md` |
| **OpenCode / Codex CLI** | Native delegation / Subagents | `.opencode/agents/ngpowers-*.md` |
| **Windsurf / Qwen / GigaCode / `org_mode: solo`** | Explicit sequential switching of competence lenses | `.ngpowers/agents/ngpowers-*.md` |

- **No Silent Inline Fallback:** If a specialist role (`architect`, `analyst`, `dba`, `product-owner`) is omitted from the `lean` roster, the Orchestrator MUST spawn it via `define_subagent` using `.ngpowers/agents/<role>.md` — NEVER fall back to inline execution unless `org_mode=solo` or explicit `--inline-override --reason "..."` is recorded.

### 1.2. Operational Role Pool & Lean Roster (profile-scoped)
The `lean` delivery roster (`static_agents_warn_count: 5`) mounts the roles used on **every** delivery run (spawn any role omitted by the active preset via `define_subagent`):
- **Fullstack `lean` (5 roles):** `ngpowers-backend-dev`, `ngpowers-frontend-dev`, `ngpowers-qa`, `ngpowers-code-reviewer`, `ngpowers-security`.
- **Single-stack `lean` (4 roles):** `ngpowers-backend-dev` (or `ngpowers-frontend-dev`), `ngpowers-qa`, `ngpowers-code-reviewer`, `ngpowers-security`.
- **Discovery `lean` (4 roles):** `ngpowers-product-owner`, `ngpowers-analyst`, `ngpowers-architect`, `ngpowers-security`.
- **On-Demand Specialists (`define_subagent` or `agent_roster: full`):** `ngpowers-product-owner`, `ngpowers-analyst`, `ngpowers-architect`, `ngpowers-dba`, plus native IDE `research` / `browser` subagents.

### 1.3. Bidirectional Typed Handoff Protocol (`ngpowers dispatch`)
1. **Dispatch (`ngpowers dispatch prepare`):** Orchestrator generates a minimal, role-scoped Dispatch Envelope (`handoff_id`, `worktree_path`, `branch`, `in_scope_files`, `out_of_scope_files`, `contracts_excerpt`, `bdd_scenarios`, `skills_to_load`, `security_card`, `verify_commands`, `model_tier`) and registers `status='dispatched'` in `state.db`.
2. **Return (`ngpowers dispatch complete`):** Subagents MUST drop transient noise and record a structured Return Envelope (`status`: `done | pass | fail | blocked | needs_contract_change`, `summary <= 200 words`, `changed_files`, `checks`, `commit_sha`).
3. **Contract Escalation (`NEEDS_CONTRACT_CHANGE`):** To prevent Coherence Traps across parallel streams, a dev subagent hitting an impossible/contradictory frozen contract MUST stop immediately and complete with `--status needs_contract_change --contract-diff "..."`. The Orchestrator pauses sibling streams, updates the contract, and re-dispatches.
4. **Range-Based Reading:** For files > 300 LOC, subagents MUST locate line numbers first and read targeted ranges (<= 150 lines per call).

### 1.4. Dynamic Tool Pruning (Least-Privilege Matrix, profile-scoped)
- **Writing & Test Roles (`ngpowers-backend-dev`, `ngpowers-frontend-dev`, `ngpowers-dba`, `ngpowers-qa`):**
  - *Antigravity `tools`:* `[read_file, edit_file, write_file, run_command, manage_task, search_web]`
- **Read-Only / Audit / Review / Discovery Roles (`ngpowers-product-owner`, `ngpowers-analyst`, `ngpowers-architect`, `ngpowers-code-reviewer`, `ngpowers-security`):**
  - *Antigravity `tools`:* `[read_file, run_command, manage_task, search_web]` (NO `edit_file`, NO `write_file`).

### 1.5. Native Orchestration & Model Tiering (profile-scoped)
- **Mechanism Selection:**
  - **Targeted Subagents (1–5 streams or Phase 4 Verify):** Antigravity `invoke_subagent` / `define_subagent`, Claude Code `Agent`, Cursor/OpenCode subagents.
  - **Code-Driven Fan-Out (5+ files, multi-service audits):** Antigravity `run_workflow` for programmatic fan-out and aggregation.
  - **Shared-Board Collaboration:** Use `/swarm` **only** when the user explicitly invokes `/swarm`.
- **Model Tiering (`handoff_dispatcher.resolve_model_tier`, launch omitted roles via `define_subagent`):**
  - `inherit` / `pro` (Reasoning Tier): Orchestrator, `ngpowers-architect`, `ngpowers-analyst`, `ngpowers-backend-dev`, `ngpowers-frontend-dev`, `ngpowers-dba`, `ngpowers-code-reviewer`, `ngpowers-security` (under `maximum` strictness).
  - `flash` (Fast Tier): Read-only `research`, `fast-track` micro patches, `ngpowers-qa` (Phase 3 Red-TDD & Phase 4 test/coverage/honesty/mutate execution), `service_spec.md`/`walkthrough.md` sync, browser UI checks, and `ngpowers-security` under `minimal`/`balanced` strictness.

---

## 2. Risk & Component-Based Routing *(when enabled by profile)*

| Component / Modified Paths | Active Subagents | Mandatory Quality Gates |
| :--- | :--- | :--- |
| **Fast-Track (micro <= 50 LOC):** `.md`, comments, trivial 1-file fix | `fast-track` (`flash` worker or inline 1-line) | Polyglot `fast_lint` + merge |
| **Backend (`Go` / `Rust` / `C#` / `Python`):** `services/*/`, `crates/*/`, `*.cs` | `ngpowers-backend-dev` (+ `ngpowers-qa` Red-TDD on M/L/XL) | `flow` + `merge-streams` + Verify 3-way |
| **Frontend:** `web/*/`, `apps/*/`, `src/*/` | `ngpowers-frontend-dev` (+ `ngpowers-qa` Red-TDD on M/L/XL) | `flow` + `merge-streams` + Verify 3-way |
| **Databases & SQL:** `.sql`, migrations | `ngpowers-dba` (`define_subagent`) + `ngpowers-backend-dev` + Verify 3-way | Gate 2 Migration Plan + `triage-db` |
| **API Contracts & Schemas:** `.proto`, OpenAPI, GraphQL | Freeze in Phase 1/Task 0 -> parallel streams -> `validate-api` | Contract diff gate |

---

## 3. Local SQLite State Ledger (`state.db`)

Persist all flow runs, task board states, stream worktrees, and typed dispatch handoffs in `.ngpowers/state.db`:
- **Flow:** `ngpowers flow start | next | advance | rework | status`
- **Dispatch:** `ngpowers dispatch prepare | complete | status`
- **Task Refinery:** `ngpowers worktree spawn --stream <name>` -> `ngpowers worktree merge-streams --task <ID>`

---

## 4. Circuit Breakers & Budgets

- **Dev Fan-Out Cap:** Max `5` parallel Dev subagents per component/repository (`circuit_breaker.max_parallel_dev_subagents: 5`).
- **Zero Busy-Polling:** NEVER poll `manage_task(status/list)` or `Get-Process`/`sleep` in a loop; set `NotificationTimeoutSeconds` and end the turn for reactive wakeup.
- **Edit & Triage Limits:** Max **5 consecutive file edits** without compile/lint; max **5 identical triage errors** before halting and escalating with `templates/handoffs/circuit_breaker.json` (`--status blocked`).

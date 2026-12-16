---
name: ngpowers-agent-team
description: 'Multi-role parallel subagent orchestration protocol (Architect, Dev, QA, Security) for M/L/XL tasks, cross-stack work, and Phase 4 Verify. Triggers: subagent, parallel team, orchestrate.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Multi-Agent Team Orchestration Protocol (Competence-Based)

NGPowers v2.0 uses an adaptive competence model with a **mandatory single `accountable_human`** per task/release.

## 0. Orchestration Modes (`profile.org_mode` & Task Complexity)

1. **`solo_or_tiny_unified` (`org_mode: solo` / teams of 2–6, `lite`/`standard` track):**
   - One lead agent switches **competence lenses** sequentially (`Product/Spec -> Implementation -> Verify/Security -> Ops`) without unnecessary subagent spawning.
2. **`parallel_slice` (Cross-service & multi-stack tasks):**
   - Orchestrator reads `components:` from `.ngpowers/config.yml` and spawns parallel subagents strictly per vertical slice/component (`services/<name>`, `apps/<name>`, `crates/<name>`), passing exact `get_component_scope()`.
3. **`regulated_review` (`pdlc_depth: strict` / critical changes / R2+ in `prod`):**
   - Mandatory separation between implementation author and independent verifiers (`ngpowers_security(action="guardian_check")`, `ngpowers_review(action="code_review")`, `ngpowers_security(action="acp_check")`) with explicit `accountable_human` in `tasks`, `purpose.md`, `prd.md`, `task.md`, and `handoffs/`.

---

## 1. Orchestrator Boundaries & Cross-IDE Role Routing

### 1.1. Strict Separation of Orchestrator and Executor
To avoid context bloat and maximize quality, the lead agent acts as **Orchestrator** (coordination, planning, gate verification) whenever work can be parallelized.
- **MUST NOT** implement backend, frontend, SQL migrations, tests, and security audits sequentially in one Orchestrator context when subagents are available and subtasks are independent (different stacks, services, or Phase 4 Verify).
- **MUST** spawn specialized subagents **in parallel** via the active IDE's native mechanism for cross-stack work (Go / Rust / C# / Python + Frontend + SQL), `[Parallel Subagent]` tasks, or Phase 4 (Verify), using IDE-adapted role profiles synced from `agents/` (canonical prompts in `.ngpowers/agents/ngpowers-*.md`):

| Environment / IDE | Native Parallel Mechanism | Role Profile Path |
| :--- | :--- | :--- |
| **Google Antigravity** | `invoke_subagent` / `define_subagent` (multiple calls in one turn) | `.agents/agents/ngpowers-*.md` (`subagent: true`, `mainAgent: false`, role-scoped `tools:`) |
| **Claude Code** | `Agent` tool (parallel calls by subagent name) | `.claude/agents/ngpowers-*.md` |
| **Cursor** | Parallel Subagents / Background Agents | `.cursor/agents/ngpowers-*.md` |
| **OpenCode / Codex CLI** | Native delegation / Subagents | `.opencode/agents/ngpowers-*.md` |
| **Windsurf / Qwen / GigaCode / `org_mode: solo`** | Explicit sequential switching of competence lenses | `.ngpowers/agents/ngpowers-*.md` |

- **MUST** maintain checklists, communicate with the user, inspect `git diff`/logs, and enforce phase quality gates.

### 1.2. Role Profiles & Subagent Skills (`.agents/agents/` & `.ngpowers/agents/`, profile-scoped)
Restrict each subagent to a focused skill set to reduce tool confusion and token usage. The role pool and skill bindings below are catalog references — invoke only roles and skills enabled in the active workspace profile; when `profile.agent_roster=lean` (`<= 4` mounted profiles) or a preset (`pdlc-lite`, `pdlc-discovery`, `pdlc-delivery`) omits a specialist role or skill, launch via `define_subagent`, switch lenses inline, or set `agent_roster: full` + `ngpowers update`.

#### 1.2.1. Core Role Pool (`agents/ngpowers-*.md`)
- **Product Owner (`ngpowers-product-owner`)** — `agents/ngpowers-product-owner.md`:
  - *Scope:* Phase -1 Continuous Product Discovery (`product_context.md`, Opportunity Solution Tree, evidence-based backlog generation, RICE/WSJF prioritization, cross-artifact alignment, post-release Outcome Review).
  - *Skills:* `ngpowers-product-discovery`, `ngpowers-business-alignment`, `ngpowers-grill-me`, `ngpowers-purpose`.
- **Systems & Business Analyst (`ngpowers-analyst`)** — `agents/ngpowers-analyst.md`:
  - *Scope:* Requirements & product alignment (`purpose.md`, `prd.md`, API/Event contracts, Grill-Me).
  - *Skills:* `ngpowers-business-alignment`, `ngpowers-prd-generator`, `ngpowers-api-specs-builder`.
- **Systems Architect (`ngpowers-architect`)** — `agents/ngpowers-architect.md`:
  - *Scope:* C4 topology, service boundaries, Impact Analysis, STRIDE threat model, resilience.
  - *Skills:* `ngpowers-design`, `ngpowers-architecture-resilience-audit`.
- **Backend & Systems Dev (`ngpowers-backend-dev`)** — `agents/ngpowers-backend-dev.md`:
  - *Scope:* Server/systems logic (Go, Rust, C#/.NET, Python), DB, SDK strictly inside Git Worktree.
  - *Skills:* `ngpowers-go`, `ngpowers-rust`, `ngpowers-csharp`, `ngpowers-python`, `ngpowers-sql`, `ngpowers-go-optimization`.
- **Frontend Dev (`ngpowers-frontend-dev`)** — `agents/ngpowers-frontend-dev.md`:
  - *Scope:* React / Next.js / TS UI, 4 UI states (`Loading / Empty / Error / Success`), state, API integration.
  - *Skills:* `ngpowers-frontend`, `ngpowers-bundle-optimizer`, `ngpowers-ui-ux-brandbook-testing`.
- **DBA & Migrations (`ngpowers-dba`)** — `agents/ngpowers-dba.md`:
  - *Scope:* Schemas, indexes, Zero-Downtime migrations, query verification.
  - *Skills:* `ngpowers-sql`, `ngpowers-db-migration-verifier`.
- **QA Engineer (`ngpowers-qa`)** — `agents/ngpowers-qa.md`:
  - *Scope:* Unit/Integration/Playwright E2E tests, >=80% coverage, Test Honesty, diff mutation.
  - *Skills:* `ngpowers-webapp-testing`, `ngpowers-playwright-e2e`, `ngpowers-mutation-testing`.
- **Independent Code Reviewer (`ngpowers-code-reviewer`)** — `agents/ngpowers-code-reviewer.md`:
  - *Scope:* Devil's-advocate `git diff` review, KISS/SOLID, dead-code removal, `service_spec.md` sync.
  - *Skills:* `ngpowers-code-review`.
- **Security Engineer (`ngpowers-security`)** — `agents/ngpowers-security.md`:
  - *Scope:* CISO audit, OWASP/secret scanning, STRIDE, SAST, dependency reachability.
  - *Skills:* `ngpowers-security-ciso`, `ngpowers-go-security-scanner`, `ngpowers-js-security-scanner`.

#### 1.2.2. On-Demand Specialist Roles
- **DevOps (`agent-devops`):** `ngpowers-git`, `ngpowers-changelog-generator`, `ngpowers-worktrees`.
- **SRE (`agent-sre`):** `ngpowers-pslc-triage`, `ngpowers-pslc-runbooks`, `ngpowers-pslc-incident`.
- **UI/UX Designer (`agent-ui-ux-designer`):** `ngpowers-ui-ux-brandbook-testing`.

### 1.3. Token & Context Efficiency Rules
- **Minimal Context:** MUST NOT pass full task history or archives to subagents; pass only target files and the live `service_spec.md`.
- **Compact Handoff:** Subagents MUST return summaries <= 200 words. Orchestrator inspects code via `git diff`.
- **Typed QA Handoff:** `ngpowers-qa` *(when enabled by profile)* emits structured JSON matching `templates/handoffs/qa_verdict_handoff.json` (`<= 1.5 KB`) via `state.db` rather than raw logs.
- **Range-Based Reading:** For files > 300 LOC, subagents MUST locate line numbers first and read targeted ranges (<= 100–150 lines per call).

### 1.4. Dynamic Tool Pruning (Least-Privilege Matrix, profile-scoped)
Orchestrator and installer (`install_agent_env.py` for Antigravity `.agents/agents/`) enforce least-privilege toolsets per role using only valid built-in Antigravity component names (MCP servers configured in `.agents/plugins/ngpowers-mcp/mcp_config.json` are inherited automatically — never list `call_mcp_tool` in `tools:`):
- **Writing & Test Execution Roles (`ngpowers-backend-dev`, `ngpowers-frontend-dev`, `ngpowers-dba`, `ngpowers-qa`):**
  - *Antigravity `tools`:* `[read_file, edit_file, write_file, run_command, manage_task, search_web]`
  - *Focused MCP/Skills:* stack skills + `ngpowers_context`, `ngpowers_memory`, `ngpowers_task`, `ngpowers_triage`, `ngpowers_verify`.
- **Read-Only / Audit / Discovery Roles (`ngpowers-product-owner`, `ngpowers-analyst`, `ngpowers-architect`, `ngpowers-code-reviewer`, `ngpowers-security`):**
  - *Antigravity `tools`:* `[read_file, run_command, manage_task, search_web]` (NO `edit_file`, NO `write_file` — read-only on production code).
  - *Focused MCP/Skills:*
    - `ngpowers-product-owner`: `ngpowers_backlog`, `ngpowers_ops(action="bridge_warnings")`.
    - `ngpowers-analyst` & `ngpowers-architect`: `ngpowers_spec(action="validate_api" | "reverse_spec")`, `ngpowers_review(action="refactor_impact")`, `ngpowers_context`.
    - `ngpowers-code-reviewer` & `ngpowers-security`: `ngpowers_spec(action="detect_drift")`, `ngpowers_security(action="triage_security" | "owasp_scan" | "surface_map" | "validate_audit")`, `ngpowers_review(action="code_review")`.
- **DevOps & SRE (`agent-devops`, `agent-sre`):** `git`, `ngpowers_task(action="hotfix" | "fast_track")`, `ngpowers_worktree(action="spawn" | "merge" | "conflicts")`, `ngpowers_ops(action="triage" | "runbook")`.

### 1.5. Native Orchestration Mechanisms & Model Routing
- **Mechanism Selection:**
  - **Targeted Subagents (1–3 slices or parallel Phase 4 Verify):** Antigravity `invoke_subagent` / `define_subagent`, Claude Code `Agent` tool, or Cursor/OpenCode parallel subagents.
  - **Code-Driven Fan-Out / Pipelines (many files, modules, or review angles):** Antigravity `run_workflow` or native IDE parallel batch/background agents aggregating results.
  - **Shared-Board Collaboration:** Use `/swarm` (Antigravity) **only** when the user explicitly requests `/swarm`.
- **Model Routing:** Assign reasoning-heavy roles (`Architect`, `Analyst`, `Code Reviewer`, `Security`) to the IDE's reasoning tier (e.g., Antigravity `inherit` or `pro`); assign mechanical triage, log aggregation, and browser UI checks to the fast/lightweight tier (e.g., Antigravity `flash` or `flash_lite`).
- **Static Roster Budget:** Keep static mounted profiles `<= 4` (`agent_roster: lean`); spawn extra specialists dynamically via runtime subagent definitions (e.g., `define_subagent` / `run_workflow` in Antigravity) or native IDE delegation.

---

## 2. Risk & Component-Based Routing *(when enabled by profile)*

Assemble the Task Force using only the roles and stack skills enabled in the active profile (when omitted by `lean` roster or `lite`/`discovery` preset, run via `define_subagent` or inline):

| Component / Modified Paths | Active Subagents | Mandatory Quality Gates |
| :--- | :--- | :--- |
| **Fast-Track (docs only):** `.md`, comments, `.gitignore` | Orchestrator + `agent-devops` | Gate 4 (merge into `target_branch` after review) |
| **Go Backend:** `services/*/`, `cmd/*/`, `internal/*/`, `pkg/*/` | Dev (`ngpowers-go`) + QA + Security | Gate 1 (PRD), Gate 2 (Checklist), Gate 3 (Code), Gate 4 (Verify/QA/Security) |
| **Rust Systems/Backend:** `crates/*/`, `Cargo.toml` | Dev (`ngpowers-rust`) + QA + Security | Gate 1 (PRD), Gate 2 (Checklist), Gate 3 (Code), Gate 4 (`triage-rust lint/test` + `cargo-audit`) |
| **C# Services/Libs:** `*.cs`, `*.csproj`, `*.sln` | Dev (`ngpowers-csharp`) + QA + Security | Gate 1 (PRD), Gate 2 (Checklist), Gate 3 (Code), Gate 4 (`triage-csharp test` + `dotnet-vuln`) |
| **Frontend:** `web/*/`, `apps/*/`, `src/*/` (React, Next.js, TSX) | Dev (`ngpowers-frontend`) + QA + Security | Gate 1 (PRD), Gate 2 (Checklist), Gate 3 (Code), Gate 4 (Verify/Playwright/Theme) |
| **Databases & SQL:** `.sql`, migrations, DB repos | Dev + DBA + QA + Security | Gate 1 (PRD), Gate 2 (Migration Plan), Gate 3 (Code), Gate 4 (`triage-db`) |
| **Security & Auth:** JWT, OAuth/OIDC, crypto, RBAC, CORS | Dev + QA + Security | Gate 1 (Threat Model in PRD), Gate 2 (Plan), Gate 3 (Code), Gate 4 (`owasp-scan`) |
| **API Contracts & Schemas:** `.proto`, OpenAPI/Swagger, GraphQL, HTTP routes | Analyst + Architect + Dev + QA + Security | Gate 1 (Contract compatibility), Gate 2 (Plan), Gate 3 (Code), Gate 4 (`validate-api-contract`) |
| **UI/UX Styling:** Tailwind, design tokens, CSS variables | Dev + UI/UX Designer + QA + Security | Gate 1 (PRD), Gate 2 (Plan), Gate 3 (Code), Gate 4 (Verify/Layout tests) |

---

## 3. SDLC Phase Gates *(profile-scoped; omit disabled phases/roles or run inline)*

*(Project docs `purpose.md`, `prd.md`, `task.md`, `walkthrough.md`, `service_spec.md` MUST stay in Russian.)*

### 3.1. Standard Track (M / L / XL)
- **Phase 0 (Purpose):** `ngpowers-analyst` creates `purpose.md`. If requirements are vague, run `/ngpowers-grill-me` (3–8 questions).
- **Phase 1 (PRD):** Analyst drafts `prd.md`; Architect, DBA, and Security approve threat models, DB schemas, and API contracts.
- **Phase 2 (Task Plan):** Dev builds `task.md` checklist.
- **Phase 3 (Implementation — WORKTREE MANDATORY):** Dev MUST spawn an isolated workspace via `ngpowers worktree spawn <branch>` and write all code strictly inside it.
- **Phase 4 (Verify & Merge):** QA runs tests; Security runs SAST and `ngpowers-security-ciso`; Reviewer runs `ngpowers-code-review`. Generate `walkthrough.md`, update `service_spec.md`, archive checklists, and merge via DevOps.

### 3.2. Simplified Track (S & Hotfixes)
- **Phases 0 & 1 skipped:** Do not create `purpose.md` or `prd.md`.
- **Phase 2 (Mandatory):** Minimal `task.md` checklist.
- **Phase 3 (WORKTREE MANDATORY):** `ngpowers worktree spawn <branch>` and code inside worktree.
- **Phase 4 (Mandatory):** Linters, tests, `walkthrough.md`, and `service_spec.md` sync.

---

## 4. Local SQLite State Manager

Persist all phase transitions, defects, vulnerabilities, and handoffs in `.ngpowers/state.db` (or `.agents/state.db`) via `state_db.py`:
- **Init:** `ngpowers state init-task --task <task_id> --branch <branch_name>`
- **Phase transition:** `ngpowers state update-phase --task <task_id> --phase <0-4>`
- **Handoff:** `ngpowers state write-handoff --task <task_id> --from-role <role> --to-role <role> --action <action> --payload <json_string_or_file>`
- **Defect:** `ngpowers state add-defect --task <task_id> --file <file_path> --line <line_num> --desc <description>`

---

## 5. Circuit Breakers & Token Budgets

### 5.1. Fan-Out Caps, Zero Busy-Polling & Model Routing
- **Dev Fan-Out Cap:** Spawn at most `3` parallel Dev subagents per component/repository (`circuit_breaker.max_parallel_dev_subagents`); execute `lite` or single-component small tasks directly without dev fan-out.
- **Zero Busy-Polling:** NEVER poll `manage_task(status/list)` or shell `Get-Process`/`sleep` in a loop for background commands; set `NotificationTimeoutSeconds` and wait for reactive wakeup (max 2 checks after timeout).
- **Model Routing:** Assign mechanical verification, lint/test aggregation, doc-slop checks, and browser checks to `flash`; reserve reasoning tier (`inherit`/`pro`) for architecture, complex implementation, and adversarial security audit.

### 5.2. Failure Limits
1. **Edit Limit:** MUST NOT exceed **5 consecutive file edits** without a passing compile and lint run.
2. **Triage Loop Limit:** MUST NOT exceed **5 consecutive triage runs** (`ngpowers triage-go`, `ngpowers triage-rust`, `ngpowers triage-csharp`, `ngpowers triage-frontend`) returning the identical error without code changes.

### 5.3. Stop Protocol
On exceeding failure limits, the subagent MUST halt, emit a `templates/handoffs/circuit_breaker.json` payload via `write-handoff`, and escalate to a human.

---

## 6. Hot-Reload of Rules & Specs

- **Pre-Spawn Check:** Before invoking subagents, Orchestrator checks modification timestamps of `rules/ngpowers/RULES.md` and `.ngpowers/skills/` and reloads updated context.
- **Subagent Grounding:** Before reading code, every subagent MUST load the latest `service_spec.md`.

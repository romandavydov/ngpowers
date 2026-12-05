---
name: ngpowers-agent-team
description: 'Multi-role parallel subagent orchestration protocol (Architect, Dev, QA, Security) for M/L/XL tasks, cross-stack work, and Phase 4 Verify. Triggers: subagent, parallel team, orchestrate.'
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
- **MUST** spawn specialized subagents **in parallel** via the active IDE's native mechanism for cross-stack work (Go / Rust / C# / Python + Frontend + SQL), `[Parallel Subagent]` tasks, or Phase 4 (Verify), using profiles in `.ngpowers/agents/ngpowers-*.md`:

| Environment / IDE | Native Parallel Mechanism | Role Profile Path |
| :--- | :--- | :--- |
| **Google Antigravity** | `invoke_subagent` / `define_subagent` (multiple calls in one turn) | `.agents/agents/ngpowers-*.md` (and `.ngpowers/agents/`) |
| **Claude Code** | `Agent` tool (parallel calls by subagent name) | `.claude/agents/ngpowers-*.md` |
| **Cursor** | Parallel Subagents / Background Agents | `.cursor/agents/ngpowers-*.md` |
| **OpenCode / Codex CLI** | Native delegation / Subagents | `.opencode/agents/ngpowers-*.md` |
| **Windsurf / Qwen / GigaCode / `org_mode: solo`** | Explicit sequential switching of competence lenses | `.ngpowers/agents/ngpowers-*.md` |

- **MUST** maintain checklists, communicate with the user, inspect `git diff`/logs, and enforce phase quality gates.

### 1.2. Role Profiles & Subagent Skills (`.ngpowers/agents/`)
Restrict each subagent to a focused skill set to reduce tool confusion and token usage.

#### 1.2.1. Core Role Pool (`.ngpowers/agents/`)
- **Product Owner (`ngpowers-product-owner`)** — [profile](file:///.ngpowers/agents/ngpowers-product-owner.md):
  - *Scope:* Phase -1 Continuous Product Discovery (`product_context.md`, Opportunity Solution Tree, evidence-based backlog generation, RICE/WSJF prioritization, cross-artifact alignment, post-release Outcome Review).
  - *Skills:* [product-discovery](file:///.ngpowers/skills/ngpowers-product-discovery/), [business-alignment](file:///.ngpowers/skills/ngpowers-business-alignment/), [grill-me](file:///.ngpowers/skills/ngpowers-grill-me/), [purpose](file:///.ngpowers/skills/ngpowers-purpose/).
- **Systems & Business Analyst (`ngpowers-analyst`)** — [profile](file:///.ngpowers/agents/ngpowers-analyst.md):
  - *Scope:* Requirements & product alignment (`purpose.md`, `prd.md`, API/Event contracts, Grill-Me).
  - *Skills:* [business-alignment](file:///.ngpowers/skills/ngpowers-business-alignment/), [prd-generator](file:///.ngpowers/skills/ngpowers-prd-generator/), [api-specs-builder](file:///.ngpowers/skills/ngpowers-api-specs-builder/).
- **Systems Architect (`ngpowers-architect`)** — [profile](file:///.ngpowers/agents/ngpowers-architect.md):
  - *Scope:* C4 topology, service boundaries, Impact Analysis, STRIDE threat model, resilience.
  - *Skills:* [design](file:///.ngpowers/skills/ngpowers-design/), [architecture-resilience-audit](file:///.ngpowers/skills/ngpowers-architecture-resilience-audit/).
- **Backend & Systems Dev (`ngpowers-backend-dev`)** — [profile](file:///.ngpowers/agents/ngpowers-backend-dev.md):
  - *Scope:* Server/systems logic (Go, Rust, C#/.NET, Python), DB, SDK strictly inside Git Worktree.
  - *Skills:* [go](file:///.ngpowers/skills/ngpowers-go/), [rust](file:///.ngpowers/skills/ngpowers-rust/), [csharp](file:///.ngpowers/skills/ngpowers-csharp/), [sql](file:///.ngpowers/skills/ngpowers-sql/), [go-optimization](file:///.ngpowers/skills/ngpowers-go-optimization/).
- **Frontend Dev (`ngpowers-frontend-dev`)** — [profile](file:///.ngpowers/agents/ngpowers-frontend-dev.md):
  - *Scope:* React / Next.js / TS UI, 4 UI states (`Loading / Empty / Error / Success`), state, API integration.
  - *Skills:* [frontend](file:///.ngpowers/skills/ngpowers-frontend/), [bundle-optimizer](file:///.ngpowers/skills/ngpowers-bundle-optimizer/), [ui-ux-brandbook-testing](file:///.ngpowers/skills/ngpowers-ui-ux-brandbook-testing/).
- **DBA & Migrations (`ngpowers-dba`)** — [profile](file:///.ngpowers/agents/ngpowers-dba.md):
  - *Scope:* Schemas, indexes, Zero-Downtime migrations, query verification.
  - *Skills:* [sql](file:///.ngpowers/skills/ngpowers-sql/), [db-migration-verifier](file:///.ngpowers/skills/ngpowers-db-migration-verifier/).
- **QA Engineer (`ngpowers-qa`)** — [profile](file:///.ngpowers/agents/ngpowers-qa.md):
  - *Scope:* Unit/Integration/Playwright E2E tests, >=80% coverage, Test Honesty, diff mutation.
  - *Skills:* [webapp-testing](file:///.ngpowers/skills/ngpowers-webapp-testing/), [playwright-e2e](file:///.ngpowers/skills/ngpowers-playwright-e2e/), [mutation-testing](file:///.ngpowers/skills/ngpowers-mutation-testing/).
- **Independent Code Reviewer (`ngpowers-code-reviewer`)** — [profile](file:///.ngpowers/agents/ngpowers-code-reviewer.md):
  - *Scope:* Devil's-advocate `git diff` review, KISS/SOLID, dead-code removal, `service_spec.md` sync.
  - *Skills:* [code-review](file:///.ngpowers/skills/ngpowers-code-review/).
- **Security Engineer (`ngpowers-security`)** — [profile](file:///.ngpowers/agents/ngpowers-security.md):
  - *Scope:* CISO audit, OWASP/secret scanning, STRIDE, SAST, dependency reachability.
  - *Skills:* [security-ciso](file:///.ngpowers/skills/ngpowers-security-ciso/), [go-security-scanner](file:///.ngpowers/skills/ngpowers-go-security-scanner/), [js-security-scanner](file:///.ngpowers/skills/ngpowers-js-security-scanner/).

#### 1.2.2. On-Demand Specialist Roles
- **DevOps (`agent-devops`):** [git](file:///.ngpowers/skills/ngpowers-git/), [changelog-generator](file:///.ngpowers/skills/ngpowers-changelog-generator/), [worktrees](file:///.ngpowers/skills/ngpowers-worktrees/).
- **SRE (`agent-sre`):** [pslc-triage](file:///.ngpowers/skills/ngpowers-pslc-triage/), [pslc-runbooks](file:///.ngpowers/skills/ngpowers-pslc-runbooks/), [pslc-incident](file:///.ngpowers/skills/ngpowers-pslc-incident/).
- **UI/UX Designer (`agent-ui-ux-designer`):** [ui-ux-brandbook-testing](file:///.ngpowers/skills/ngpowers-ui-ux-brandbook-testing/).

### 1.3. Token & Context Efficiency Rules
- **Minimal Context:** MUST NOT pass full task history or archives to subagents; pass only target files and the live `service_spec.md`.
- **Compact Handoff:** Subagents MUST return summaries <= 200 words. Orchestrator inspects code via `git diff`.
- **Range-Based Reading:** For files > 300 LOC, subagents MUST locate line numbers first and read targeted ranges (<= 100–150 lines per call).

### 1.4. Dynamic Tool Pruning
Orchestrator MUST restrict subagent toolsets to minimize schema overhead and tool misuse:
- **Product Owner:** `product-discovery`, `business-alignment`, `grill-me`, `purpose`, `ngpowers_backlog` (`observe_signals`, `sync_signals`, `list`/`create`/`prioritize`/`approve`, `promote`, `outcome_review`), `ngpowers_ops(action="bridge_warnings")`, `read_file`.
- **Analyst & Architect:** `prd-generator`, `business-alignment`, `api-specs-builder`, `ngpowers_spec(action="validate_api" | "reverse_spec")`, `ngpowers_review(action="refactor_impact")`, `read_file`.
- **Backend & Frontend Dev:** `go`, `rust`, `csharp`, `frontend`, `sql`, `ngpowers_context(action="compact" | "phase")`, `ngpowers_memory(action="read" | "update")`, `ngpowers_task(action="fast_track")`, `ngpowers_triage(action="go" | "rust" | "csharp" | "frontend")`, `write_file`, `read_file`.
- **DevOps & SRE:** `git`, `ngpowers_task(action="hotfix" | "fast_track")`, `ngpowers_worktree(action="spawn" | "merge" | "conflicts")`, `ngpowers_ops(action="triage" | "runbook")`.
- **QA & Security:** `webapp-testing`, `playwright-e2e`, `security-ciso`, `ngpowers_spec(action="detect_drift")`, `go-security-scanner`, `ngpowers_security(action="triage_security" | "owasp_scan" | "surface_map" | "validate_audit")`, `ngpowers_verify(action="triage_qa")`, `ngpowers_review(action="code_review")`, `read_file`.

---

## 2. Risk & Component-Based Routing

Assemble the Task Force based on modified paths and risk profile:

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

## 3. SDLC Phase Gates

*(Project docs `purpose.md`, `prd.md`, `task.md`, `walkthrough.md`, `service_spec.md` MUST stay in Russian.)*

### 3.1. Standard Track (M / L / XL)
- **Phase 0 (Purpose):** `agent-analyst` creates `purpose.md`. If requirements are vague, run `/ngpowers-grill-me` (3–8 questions).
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

### 5.1. Per-Phase Token Budgets
- **XS:** Dev 30k tokens | Verify: Skipped.
- **S:** Dev 60k tokens | Verify: 30k tokens.
- **M:** Dev 120k tokens | Verify: 60k tokens.
- **L:** Dev 250k tokens | Verify: 120k tokens.

### 5.2. Failure Limits
1. **Edit Limit:** MUST NOT exceed **5 consecutive file edits** without a passing compile and lint run.
2. **Triage Loop Limit:** MUST NOT exceed **5 consecutive triage runs** (`ngpowers triage-go`, `ngpowers triage-rust`, `ngpowers triage-csharp`, `ngpowers triage-frontend`) returning the identical error without code changes.

### 5.3. Stop Protocol
On exceeding token or failure limits, the subagent MUST:
1. Immediately halt tool calls and execution.
2. Generate a stop payload matching [circuit_breaker.json](file:///.ngpowers/templates/handoffs/circuit_breaker.json).
3. Record the halt via `write-handoff` and escalate to a human.

---

## 6. Hot-Reload of Rules & Specs

- **Pre-Spawn Check:** Before invoking subagents, Orchestrator checks modification timestamps of `rules/ngpowers/RULES.md` and `.ngpowers/skills/` and reloads updated context.
- **Subagent Grounding:** Before reading code, every subagent MUST load the latest `service_spec.md`.

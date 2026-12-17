# NGPowers Framework Rules

## 0. Framework Isolation & Language Policy

When `.ngpowers/config.yml` exists in the repository root, NGPowers is the **sole official engineering standard**:

1. **Strict Namespacing & Compact MCP Surface:**
   - All NGPowers skills are prefixed `ngpowers-*` (e.g., `ngpowers-coder`, `ngpowers-verify`, `ngpowers-git`).
   - All FastMCP tools are prefixed `ngpowers_*`. Default `mcp_mode: compact` exposes 11–13 domain facades accepting `action` + `params` (e.g., `ngpowers_worktree(action="spawn", params={...})`, `ngpowers_memory(action="read")`); `--mode full` exposes all granular tools.
2. **Framework Governance:**
   - External global process templates MUST NOT override NGPowers quality gates.
   - All phase artifacts and contracts MUST follow native NGPowers templates.
3. **Memory Bank Anchor:**
   - Every iteration relies on `.ngpowers/memory_bank/activeContext.md` anchored with `# NGPowers Governing Framework Active`.
4. **Language Policy (Token Efficiency vs Human Readability):**
   - **Agent Layer (English):** All skills, rules, agent role profiles, inter-agent handoffs, scratchpads, internal notes, CLI/MCP payloads, code, and code comments MUST be written in concise English.
   - **Human Layer (Russian / User's Language):** All chat replies to the user and human-facing project documentation (`README.md`, `docs/`, `purpose.md`, `prd.md`, `task.md`, `service_spec.md`, `epic_decomposition.md`, `walkthrough.md`) MUST be written in Russian (or match the user's active language).
5. **Anti-Slop Documentation Craft:**
   - Human-facing artifacts (`purpose.md`, `prd.md`, `task.md`, `walkthrough.md`, `service_spec.md`, `epic_decomposition.md`, `README.md`) and English `SKILL.md` files MUST follow [ngpowers-doc-craft](../../skills/ngpowers-doc-craft/SKILL.md) (no AI clichés, канцелярит, emoji-header spam, or unmeasured claims; check via `ngpowers check-doc-slop`).

---

## 1. Environment Isolation Protocol

Maintain strict separation between runtime environments:

1. **Local Environment:**
   - Used for fast local development, manual checks, and triage scripts (build, lint, unit tests).
   - Mock servers, local DB containers (SQLite, Docker PostgreSQL), and synthetic fixtures are allowed.
   - **FORBIDDEN:** Using production API keys, live DB connection strings, or real user credentials/PII.
2. **Staging / QA Environment:**
   - Used for integration testing, automated security scans, and chaos/fault-injection testing.
   - Configured strictly via CI/CD secret-managed environment variables.
3. **Production Environment:**
   - Direct AI agent access to production DBs, live server hot-patching, or bypassing standard pipelines is **STRICTLY FORBIDDEN** unless explicitly confirmed by the developer in chat.
   - Production deployments MUST run exclusively through automated build/deploy pipelines.

---

## 2. Destructive & Administrative Actions Protocol

1. **Explicit Authorization:** The developer may authorize administrative/destructive tasks (DB table cleanup, dropping test DBs, cache flush, service restart, clearing diagnostics) via an explicit chat request.
2. **No Reflexive Refusals:** Do not reflexively refuse cleanup/reset requests on test/local environments when the user explicitly confirms intent.
3. **Pre-Flight Scope & Environment Verification:** Before executing any destructive action, the agent MUST:
   - Identify the exact target scope (table names, DB name, Kubernetes namespace, or directory).
   - Verify the environment: block `production`/`stage` commands without backup + rollback plan; allow `local`/`dev` after validation.
   - Show the exact final command and wait for explicit user approval (`Proceed` / `да` / `действуй`).

---

## 3. Self-Contained Component Architecture (Living Specs)

To support both monorepos and multi-repo layouts, store component documentation **inside the component directory**:

- **Living Specification (`<component_dir>/service_spec.md`):** Domain scope, business invariants, FSMs, and component topology.
- **Task State (`<component_dir>/.ngpowers/`):** `state.db` and phase checklists.
- **Monorepo Master Index (`<PROJECT_ROOT>/service_spec.md`):** Global spec index linking directly to each component spec (e.g., `[Catalog Service](services/catalog-svc/service_spec.md)`).

### PSDD Spec Maintenance Protocol
1. **Sync on Archive / Commit:** When adding packages or key architectural modules (Phase 3 Coder / Phase 4 Verify / Git Commit), the agent MUST update `<component_dir>/service_spec.md`.
2. **Deep Recursive Topology:** Record all functional subpackages (e.g., `internal/repository/postgres/`, `internal/usecase/auth/`, `src/features/auth/ui/`) and key implementation files (`main.go`, `config.go`, Use Cases, Repositories, Handlers, Features, Widgets) with clickable `file:///...` links. Exclude generated code (`*.pb.go`), tests (`*_test.go`), mocks, and trivial DTOs.
3. **Read-Before-Describe (Ground Truth):** When a component imports a shared workspace package (e.g., `pkg/auth`, `libs/crypto`), NEVER guess protocols or algorithms. Read the actual source files on disk first.
4. **Current State Only (No In-Spec Changelog):** Living specs (`service_spec.md`, `frontend_spec.md`, `*.spec.md`) MUST reflect only the current state. Delta flags (`[ADDED]`, `[MODIFIED]`, `[REMOVED]`, sunset-only `[DEPRECATED]`) are mutation directives for updating the baseline spec in-place (`[REMOVED]` physically deletes the entry) — NEVER keep a change history, `Delta Log`, or changelog inside living specs (Git stores change history, `Micro-ADR` stores rationale, `CHANGELOG.md` stores release notes).

---

## 4. Git Repository & Worktree Isolation Protocol

1. **Per-Repo Git Operations (Multi-Repo):** Run `commit`, `tag`, and `push` strictly inside the component subdirectory containing its own `.git` directory.
2. **MANDATORY GIT WORKTREES FOR CODE:**
   - **STRICT RULE:** All source code development and bugfixes MUST run inside an isolated Git Worktree (`ngpowers worktree spawn <branch-name>`).
   - **FORBIDDEN:** Editing source code directly in the main working tree or on `git.target_branch` (`main`, `master`, `develop`).

---

## 5. Cross-Platform Compatibility (Windows, Linux, macOS)

1. **OS-Agnostic Scripts:** Prefer cross-platform Python scripts or provide both Windows (PowerShell/cmd) and POSIX (bash/sh) variants.
2. **Dependency Linking & Isolation in Worktrees:** Use Directory Junctions (`mklink /j`) on Windows and symbolic links (`ln -s`) on Unix/macOS for sibling `depends_on` links and plain CJS `node_modules`; for ESM/Vite/Vitest/Jest/Next.js packages (`worktrees.node_modules_mode: auto`), `ngpowers worktree spawn` isolates `node_modules` with a worktree-local `realpath` (CoW on macOS/Linux, hardlinks on Windows/ext4).
3. **Forward Slashes:** Always use `/` in specs, configs, and code paths.
4. **Environment Variables:** Resolve dynamically (`$HOME` on Unix, `%USERPROFILE%` on Windows).
5. **POSIX Executability:** Always set `chmod +x` on newly created shell scripts on Unix.

---

## 6. Onboarding & Spec Bootstrap Gate

- If initialized in a project or service lacking `service_spec.md`, the agent **MUST** stop and propose running `/ngpowers-bootstrap` (or `ngpowers_spec(action="reverse_spec")`).
- Do NOT edit code or assume architecture for an undocumented service before generating a baseline spec.

---

## 7. Brownfield & Refactoring Protocol

1. **Brownfield Import:** On undocumented legacy projects, run `ngpowers reverse-spec --dir <path> --type <service|frontend>` (MCP: `ngpowers_spec(action="reverse_spec")`).
2. **Refactor Impact Analysis:** Before changing existing types, interfaces, or functions, run `ngpowers check-refactor-impact --symbol <SymbolName>` (MCP: `ngpowers_review(action="refactor_impact")`) and list all affected call sites under `[MODIFIED]` in `prd.md`.
3. **Scope Creep Guard:** Phase 3 (`ngpowers validate-coder`) enforces delta compliance (`ngpowers validate-delta`). Editing files undeclared in `prd.md` is **FORBIDDEN**.

---

## 8. Token Efficiency Protocol

1. **Phase Context Slicing:** Before reading task docs for a phase, request `ngpowers context-slice --task <TASK_ID> --phase <N>` (MCP: `ngpowers_context(action="phase")`). Never dump full historical archives or unrelated logs into context.
2. **AST Summarization & Code Maps:** For files >300 lines, inspect via `ngpowers repo-skeletonizer <path>` (MCP: `ngpowers_context(action="skeleton" | "compact")`) and keep `.ngpowers/code_map/` fresh via `ngpowers code-map --component <name>`.
3. **Budget & Output Hygiene:** Heavy CLI commands (`triage-*`, `mutate`, `enforce-coverage`, `owasp-scan`) auto-compact output `> 4 KB` into `.ngpowers/logs/` (override with `--no-compact` / `--json`); wrap any other noisy command via `ngpowers run-compact -- <cmd>`. Rotate/prune stale logs and empty worktrees via `ngpowers hygiene`, and verify Turn-0 and artifact budgets (`documentation.size_budgets`: `purpose <= 8 KB`, `prd <= 18 KB`, `task <= 8 KB`, `walkthrough <= 8 KB`) via `ngpowers context-audit` and `ngpowers harness-selftest`.
4. **Zero-Duplication Tracks:** Use `track=epic_slice` (`ngpowers activate-subtask --task <ID>` / `/ngpowers-run <ID>`) for decomposed epic subtasks (never rewrite `purpose.md`/`prd.md`) and `track=lite` for small `XS`/`S` tasks.
5. **Circuit Breaker:** `ngpowers token-budget` logs phase attempts in `state.db`. After 5 consecutive unresolved errors on a phase, halt automatically and escalate to the human.

---

## 9. Delegation-by-Default, Parallel Streams & Flow Orchestration (`ngpowers-agent-team`)

1. **Thin Orchestrator & Delegation-by-Default:**
   - In non-`solo` profiles (`org_mode != solo`), the lead agent MUST act as a thin **Orchestrator** driven by `ngpowers flow` (`full-sdd`, `lite`, `epic-slice`, `fast-track`) and `ngpowers dispatch prepare/complete`, keeping source reads, test logs, and edit loops isolated inside subagent contexts.
   - **Default Execution Rule:** `1 task = minimum 1 isolated subagent` (no inline Phase 3 coding in the orchestrator context except `org_mode: solo`, `fast-track` 1-line edits, or explicit `--inline-override --reason`). For multi-stream `M/L/XL` or cross-stack tasks, freeze contracts first and fan out parallel `--stream` worktrees (`backend`, `frontend`, `tests` Red-TDD), then integrate via Task Refinery (`ngpowers worktree merge-streams --task <ID>`) before running Phase 4 Verify (`ngpowers-code-reviewer` + `ngpowers-qa` + `ngpowers-security`) in parallel.
   - If a specialist role (`architect`, `analyst`, `dba`, `product-owner`) is absent from the 5-role `lean` roster, spawn it dynamically via `define_subagent` using `.ngpowers/agents/<role>.md` — NEVER fall back to inline coding when native subagents are supported.
   - **Contract Conflict Guard (`NEEDS_CONTRACT_CHANGE`):** If frozen contracts are contradictory or impossible, subagents MUST stop and complete with `--status needs_contract_change` rather than silently altering shared APIs/schemas.
   - **Fan-Out Cap & Zero Busy-Polling:** Spawn at most `5` parallel Dev subagents per component/repository (`circuit_breaker.max_parallel_dev_subagents`, default `5`), scheduled via Continuous DAG `ready_queue` (`ngpowers run-preflight`). Subagents MUST NOT busy-poll `manage_task(status/list)` or `Get-Process`/`sleep` in a loop — use `NotificationTimeoutSeconds` + reactive wakeup.
2. **Worktree Spawn:** Start every feature with `ngpowers worktree spawn <branch> --task-id <ID> --title <Title>` (MCP: `ngpowers_worktree(action="spawn")`).
3. **Overlap Detection:** Before deep edits, run `ngpowers worktree overlaps` (MCP: `ngpowers_worktree(action="conflicts")`).
4. **Full-Cycle Merge:** After Phase 4 passes, merge strictly via `ngpowers worktree merge <branch>` (MCP: `ngpowers_worktree(action="merge")`).

---

## 10. Fast Track, API Contracts & Hotfix Protocols

1. **Fast Track (Two-Phase 1-Line / Micro Edits):** For typos, UI constants, or config tweaks, run `ngpowers fast-track --action start --desc "<description>" --file <file> --task FAST-<N>`, apply the edit in the spawned worktree, and finish with `ngpowers fast-track --action close --task FAST-<N>` (MCP: `ngpowers_task(action="fast_track")`) — atomic workflow without full PRD overhead.
2. **API Contract Gate:** On any REST OpenAPI or gRPC Protobuf change, run `ngpowers validate-api-contract` (MCP: `ngpowers_spec(action="validate_api")`).
3. **Config-Driven Hotfix (Two-Phase):** For critical production bugs, run `ngpowers hotfix --action start --desc "<bug>" --task HOTFIX-<N>`, apply the fix in the spawned worktree, and close with `ngpowers hotfix --action close --task HOTFIX-<N> --root-cause "<cause>" --resolution "<fix>"` (MCP: `ngpowers_task(action="hotfix")`), reading branch strategy from `.ngpowers/config.yml` and generating a postmortem in `docs/archive/`.

---

## 11. TDD Coverage, OWASP Security & Self-Healing

1. **TDD Coverage Gate:** In Phase 4 before merge, run `ngpowers enforce-coverage` (MCP: `ngpowers_verify(action="coverage")`). If below 80%, add missing unit tests.
2. **OWASP & Secret Scan:** Before merge, run `ngpowers owasp-scan` (MCP: `ngpowers_security(action="owasp_scan")`).
3. **Self-Healing Loop:** On build/test failures, run `ngpowers self-heal --cmd "<test_command>"` (MCP: `ngpowers_verify(action="self_heal")`).

---

## 12. Code Cleanliness, Architecture & Ambiguity Gate

1. **Dead Code Elimination & No Legacy Cruft:**
   - **No commented-out code:** NEVER leave commented legacy blocks (`// legacy`, `# old`).
   - **Ruthless cleanup:** Delete unused functions, types, parameters, and unrequested compatibility shims.
   - **Clean imports:** Remove unused imports, locals, and dead helper files in touched scope.
2. **KISS, SOLID & No God-Files:**
   - **KISS:** No over-engineering, factory-of-factories, or unnecessary abstraction layers.
   - **SOLID:** Single clear responsibility per module/class/component.
   - **No God-Files:** Split backend by layers/domains (Handlers, Use Cases/Services, Repositories, DTO/Entities); split frontend into UI components, hooks/stores, and API clients (no 1000+ line mega-components).
3. **Ambiguity Resolution Gate:** When requirements or `prd.md` are incomplete or contradictory, **HALT** architectural guessing and ask clarifying questions before writing code.

---

## 13. Testing Standard (Unit + Configurable API E2E / Playwright UI E2E)

Every service, library, SDK, and frontend passes configured quality tiers (`verify.testing_tiers` in `.ngpowers/config.yml`) before merging into `git.target_branch` (or `components.<name>.target_branch` in multi-repo):

1. **Tier 1 — Unit Tests (Mandatory, threshold `>= verify.min_test_coverage`, default 80%):**
   - **Rust:** `cargo llvm-cov --fail-under-lines 80` (`#[cfg(test)]`, checked arithmetic, boundary cases).
   - **Go:** `go test -race -coverprofile=coverage.out ./...` (table-driven `*_test.go`, `>= 80%`).
   - **Python:** `pytest --cov=<package> --cov-fail-under=80` or `python -m unittest`.
   - **C# / .NET:** `dotnet test` (`xUnit` / `NUnit` / `MSTest`) with coverage gate.
   - **TypeScript / Web / SDK:** `vitest run --coverage` / `jest --coverage` (`>= 80%` lines/branches/functions); native SDKs via `gradle test` / `swift test`.
2. **Tier 2 — Hermetic API E2E (`verify.testing_tiers.api_e2e.enabled: true`):**
   - Mandatory only when an API E2E suite/repo exists and is enabled in `.ngpowers/config.yml` (discovered or confirmed during `/ngpowers-bootstrap` / `ngpowers init`). **NEVER fabricate nonexistent E2E repos or block on disabled tiers (`enabled: false`).**
3. **Tier 3 — Playwright UI & Full-Stack E2E (`verify.testing_tiers.ui_e2e.enabled: true`):**
   - Mandatory for frontends with UI E2E enabled (`tests/e2e/ui/`, `<frontend>/e2e/`, `playwright.config.ts`, or configured external `verify.testing_tiers.ui_e2e.path`). Verifies core UI states and live backend integration. Skip if `enabled: false`.
4. **Anti-Flake & Test Honesty Gate (`ngpowers test-honesty`):**
   - **FORBIDDEN:** `sleep` / `page.waitForTimeout`, `if (await ...isVisible())` without `else`, mocking business APIs with fake `200 OK` (`page.route` + `fulfill` allowed ONLY with `// @fault-injection` for 4xx/5xx Error UI), swallowing `expect` in empty `try/catch`, `defer func() { recover() }()` in Go, or assertionless tests.
5. **Test Placement & E2E Anti-Bloat (`regression -> extend -> push_down -> new`):**
   - Inspect existing suites in `verify.testing_tiers.<tier>.path` (internal or external) first: use `regression` for refactors/internal fixes, `extend` existing journeys for incremental UI/API behavior, add `new` UI E2E only for new Critical User Journeys, cross-service seams, `[SCN-SEC-*]` UI flows, or `SCN-OPS-*` incidents, and push combinatorics/UI state matrices down to Unit/Component/API. Isolate edits to external `separate_repo` test directories in their own branch/worktree.
6. **UI States (4 Core + 5 Conditional) & QA Security:**
   - Enforce `Loading`, `Empty`, `Error`, `Success` on all async views plus conditional `Submitting`, `Partial/Degraded`, `Forbidden/401`, `Validation/Dirty`, `Offline/Reconnecting` (Component-first), and verify `templates/security/qa.md` (`QA-SEC-01..12`).

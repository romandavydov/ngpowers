---
name: ngpowers-coder
description: '[Phase 3] Implement task.md checklist strictly inside an isolated Git Worktree following local CODESTYLE.md and .ngpowers/config.yml. Triggers: implement, code, "реализуй", "напиши код".'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Phase 3: Implementation (Coder)

Executes `task.md` items in compliance with coding standards, parallel subagent orchestration, and quality gates.

> [!CRITICAL]
> **STRICT WORKTREE RULE:** Writing ANY project source code without spawning and switching into an isolated Git Worktree is strictly forbidden. Direct code edits in the main repository working tree are NOT allowed.

---

## 1. Phase 3 Pipeline

1. **Prerequisites & Hot-Reload:**
   - Retrieve `artifact_dir` from `state.db`:
     ```bash
     ngpowers state get-artifact-dir --task <feature_id>
     ```
   - Verify `task.md` exists; for `track=full` verify `purpose.md` and `prd.md`, and for `track=epic_slice` verify `source_spec` (in `task.md` frontmatter / `state.db`). If missing, complete prior phases or run `ngpowers activate-subtask --task <feature_id>`.
   - Load rules from `.ngpowers/config.yml` and `CODESTYLE.md` / `CONVENTIONS.md`.
   - **Shift-Left Security Invariants:** Before writing code, load the matching stack security card from `.ngpowers/templates/security/INDEX.md` (`go.md`, `js-ts-react.md`, `python.md`, `rust.md`, `csharp.md`, `devops.md`, `qa.md`) and enforce all invariants proactively (parameterized SQL, tenant/owner filtering, fail-closed errors, timeouts, SSRF IP checks, `[SCN-SEC-*]` negative tests).

2. **Micro-Edits (Two-Phase Fast Track Shortcut):**
   - For trivial 1-line edits (typo, button color, constant) without full PRD overhead, run `--action start`, apply the edit in the spawned worktree, then run `--action close`:
     ```bash
     ngpowers fast-track --action start --desc "<short_description>" --file <target_file> --task FAST-<N>
     # Edit file inside spawned worktree, then verify & merge:
     ngpowers fast-track --action close --task FAST-<N>
     ```
     *(or MCP: `ngpowers_task(action="fast_track")`)*.

3. **MANDATORY: Spawn & Enter Isolated Git Worktree:**
   - For full features, spawn an isolated workspace. In Multi-Repo projects (e.g., `services/<name>`), MUST pass `--repo-dir`:
     ```bash
     ngpowers worktree spawn <branch_name> --task-id <feature_id> --repo-dir <target_service_path>
     ```
   - **MUST NOT** silently fall back to `git checkout -b` in the root repo. If `.git` is not found, specify the service repo via `--repo-dir`.
   - Register active focus in Memory Bank:
     ```bash
     ngpowers memory-bank update --task <feature_id> --focus "<description>" --phase 3
     ```

4. **Context Slicing & File Compression:**
   - Request Phase 3 slice: `ngpowers context-slice --task <feature_id> --phase 3`.
   - For files > 300 LOC, inspect via AST skeletonizer (`ngpowers repo-skeletonizer <path>`) or compactor (`ngpowers compact-context --file <path>`).
   - Monitor spend via `ngpowers token-budget`.

5. **Parallel Subagents & Scope Creep Guard:**
   - > [!CRITICAL]
     > **MANDATORY PARALLEL SUBAGENTS (`ngpowers-agent-team`):**
     > For cross-stack tasks (Backend/Systems + Frontend + SQL) or when `task.md` has `[Parallel Subagent]` items, open [ngpowers-agent-team](../ngpowers-agent-team/SKILL.md) and launch matching enabled stack skills and independent subagents **in parallel** via the IDE's native mechanism (`invoke_subagent` in Antigravity using `.agents/agents/`, `Agent` in Claude Code using `.claude/agents/`, Subagents in Cursor `.cursor/agents/` or OpenCode/Codex `.opencode/agents/`, with canonical role prompts in `.ngpowers/agents/`; when `agent_roster: lean` omits a role, spawn via `define_subagent` or run inline):
     > - **`ngpowers-backend-dev`** (`.agents/agents/ngpowers-backend-dev.md` / `.ngpowers/agents/ngpowers-backend-dev.md` + `ngpowers-go` / `ngpowers-rust` / `ngpowers-csharp`) for `services/`, `crates/`, `*.csproj`.
     > - **`ngpowers-frontend-dev`** (`.agents/agents/ngpowers-frontend-dev.md` / `.ngpowers/agents/ngpowers-frontend-dev.md` + `ngpowers-frontend`) for `web/` / `apps/`.
     > - **`ngpowers-dba`** (`.agents/agents/ngpowers-dba.md` / `.ngpowers/agents/ngpowers-dba.md` + `ngpowers-sql`) for complex DB migrations.
     > If `profile.agent_roster=lean` omitted an optional specialist (e.g., `ngpowers-dba`), register it via `define_subagent` with full write/exec `tools` from `.ngpowers/agents/<role>.md` or switch `profile.agent_roster: full` + `ngpowers update`.
     > **MUST NOT** code independent backend and frontend streams sequentially in one Orchestrator context when parallel subagents are supported. In `org_mode: solo` or without subagents, switch competence lenses explicitly.
   - Edit strictly within the allowed `prd.md` file scope (`validate_delta_compliance.py`).
   - **Circuit Breaker:** MUST NOT exceed 5 file edits without running compile/lint.
   - **Defect Logging:** Log compile/test errors to `state.db`:
     ```bash
     ngpowers state add-defect --task <feature_id> --file <file_path> --line <line_num> --desc "<error_message>"
     ```
   - Mark completed items `[x]` in `task.md`.

6. **MANDATORY Spec Sync (PSDD Check):**
   > [!CRITICAL]
   > When new packages, services, or key architectural modules are created or modified, you MUST:
   > 1. Update (or create) `<service_path>/service_spec.md` (in Russian).
   > 2. Update `<PROJECT_ROOT>/service_spec.md` with new services/links (in Russian).

7. **Quality Gate:**
   - Verify build and Phase 3 completion:
     ```bash
     ngpowers validate-coder --task <feature_id>
     ```
   - Confirm pre-commit gates pass.

---

## 2. Optimization & Stack Skills *(when enabled by profile)*

Load only the stack/optimization skills matching the active workspace profile:
- `ngpowers-rust` — Cargo Workspace architecture, memory (`#[repr(C)]`, RingBuffers), `tokio`, `ngpowers triage-rust`.
- `ngpowers-csharp` — Clean Architecture C#/.NET, large-file decomposition, Zero-Allocation (`Span<T>`, `ArrayPool<T>`), `ngpowers triage-csharp`.
- `ngpowers-go-optimization` — Go memory (`sync.Pool`) and CPU optimization.
- `ngpowers-bundle-optimizer` — Frontend bundle optimization.
- `ngpowers-pgo-performance` — Go PGO builds.

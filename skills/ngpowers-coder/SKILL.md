---
name: ngpowers-coder
description: '[Phase 3] Implement task.md checklist strictly inside an isolated Git Worktree following local CODESTYLE.md and .ngpowers/config.yml. Triggers: implement, code, "реализуй", "напиши код".'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
depends_on:
  - ngpowers-agent-team
  - ngpowers-security-ciso
optional_roles:
  - ngpowers-backend-dev
  - ngpowers-frontend-dev
  - ngpowers-qa
  - ngpowers-dba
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
.

3. **MANDATORY: Spawn & Enter Isolated Git Worktree(s):**
   - For single-stream features, spawn 1 isolated workspace; for multi-stream (`backend` + `frontend` + `tests` Red-TDD), spawn separate `--stream` worktrees per stream:
     ```bash
     ngpowers worktree spawn <branch_name> --task-id <feature_id> --repo-dir <target_service_path> [--stream <backend|frontend|tests>] [--link-task <comp>=<dep>]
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

5. **Delegation-by-Default, Parallel Streams & Task Refinery:**
   - > [!CRITICAL]
     > **SUBAGENT DELEGATION (`ngpowers-agent-team` + `ngpowers dispatch`):**
     > In non-`solo` profiles, follow [ngpowers-agent-team](../ngpowers-agent-team/SKILL.md) for 3-tier role resolution, model tiering, circuit breakers, and fail-closed escalations (`1 task = minimum 1 isolated worker`).
     > Prepare typed briefs via `ngpowers dispatch prepare --task <feature_id> --role <role> --stream <stream> --json` and launch streams in parallel: `ngpowers-backend-dev` (`backend`), `ngpowers-frontend-dev` (`frontend`), `ngpowers-qa` (`tests`, Red-TDD on `M/L/XL`), `ngpowers-dba` (migrations). If a stream role is omitted by the active preset/`lean` roster, spawn it dynamically from the `prompt_brief` per `ngpowers-agent-team`.
     > Workers stay inside `IN-SCOPE` files, escalate frozen-contract conflicts via `--status needs_contract_change`, commit their branch, and return via `ngpowers dispatch complete --handoff-id <ID> --status done --summary "<=200w>"`.
     > **Task Refinery:** Integrate 2+ streams via `ngpowers worktree merge-streams --task <feature_id> --json` (use `--mode conflict-resolver` on merge conflicts) and confirm tests pass on the merged worktree. Inline edits are allowed only for `org_mode: solo`, `fast-track` micro edits, or audited `--inline-override --reason "..."`.
   - Edit strictly within the allowed `prd.md` file scope (`ngpowers validate-delta`).
   - **Circuit Breaker:** MUST NOT exceed 5 file edits without running compile/lint.
   - **Defect Logging:** Log compile/test errors to `state.db`:
     ```bash
     ngpowers state add-defect --task <feature_id> --file <file_path> --line <line_num> --desc "<error_message>"
     ```
   - Mark completed items `[x]` in `task.md`.

6. **MANDATORY Spec Sync (PSDD Check):**
   > [!CRITICAL]
   > When new packages, services, or key architectural modules are created or modified, you MUST:
   > 1. Update (or create) `<service_path>/service_spec.md` (in `profile.language`, English by default).
   > 2. Update `<PROJECT_ROOT>/service_spec.md` with new services/links (in `profile.language`, English by default).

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

---
name: ngpowers-coder
description: '[Phase 3] Implement task.md inside an isolated Git Worktree with subagent streams, CODESTYLE.md, and spec sync. Triggers: implement, code, реализуй, напиши код.'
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

Executes `task.md` items in compliance with project coding standards, parallel subagent orchestration, and quality gates.

> [!CRITICAL]
> **WORKTREE ISOLATION RULE:** When `worktrees.mandatory: true` in `.ngpowers/config.yml` (default), writing source code outside allowed non-worktree exceptions (`hooks.allow_non_worktree_prefixes` / `hooks.allow_non_worktree_exts`) without spawning and switching into an isolated Git Worktree is strictly forbidden.

---

## 1. Phase 3 Pipeline

1. **Prerequisites & Hot-Reload:**
   - Retrieve `artifact_dir` from `state.db`:
     ```bash
     ngpowers state get-artifact-dir --task <feature_id>
     ```
   - Verify `task.md` exists; for `track=full` verify `purpose.md` and `prd.md`, and for `track=epic_slice` verify `source_spec` (in `task.md` frontmatter / `state.db`). If missing, complete prior phases or run `ngpowers activate-subtask --task <feature_id>`.
   - Load rules from `.ngpowers/config.yml` and `CODESTYLE.md` / `CONVENTIONS.md`.
   - **Shift-Left Security Invariants:** Before writing code, load the matching stack security card from `.ngpowers/templates/security/INDEX.md` (`go.md`, `js-ts-react.md`, `python.md`, `rust.md`, `csharp.md`, `devops.md`, `qa.md`) and enforce parameterized SQL, tenant/owner filtering, fail-closed errors, timeouts, SSRF IP checks, and `[SCN-SEC-*]` negative tests.

2. **Micro-Edits (Two-Phase Fast Track Shortcut):**
   - For micro-edits (`<= 50` LOC, 1–2 files, non-security-critical) without full PRD overhead, run `--action start`, apply the edit in the spawned worktree, then run `--action close`:
     ```bash
     ngpowers fast-track --action start --desc "<short_description>" --file <target_file> [--repo-dir <path>] --task FAST-<N>
     # Edit file inside spawned worktree, then verify & merge:
     ngpowers fast-track --action close --task FAST-<N> [--repo-dir <path>]
     ```

3. **Spawn & Enter Isolated Git Worktree(s):**
   - For single-stream features, spawn 1 isolated workspace; for multi-stream (`backend` + `frontend` + `tests` Red-TDD), spawn separate `--stream` worktrees per stream:
     ```bash
     ngpowers worktree spawn <branch_name> --task-id <feature_id> --repo-dir <target_service_path> [--stream <backend|frontend|tests|dba>] [--link-task <comp>=<dep>]
     ```
   - **MUST NOT** silently fall back to editing the main repository working tree. If `.git` is not found, specify the service repo via `--repo-dir`.
   - Register active focus in Memory Bank:
     ```bash
     ngpowers memory-bank update --task <feature_id> --focus "<description>" --phase 3
     ```

4. **Context Slicing & File Compression:**
   - Request Phase 3 slice: `ngpowers context-slice --task <feature_id> --phase 3`.
   - For files > 300 LOC, inspect via AST skeletonizer (`ngpowers repo-skeletonizer --service <name>` or `--component <name>`) or compactor (`ngpowers compact-context --file <path>`).
   - Monitor spend via `ngpowers token-budget --task <feature_id> --phase 3`.

5. **Delegation-by-Default, Parallel Streams & Task Refinery:**
   - > [!CRITICAL]
     > **MANDATORY SUBAGENT DELEGATION (`ngpowers-agent-team` + `ngpowers dispatch`):**
     > In non-`solo` profiles, open [ngpowers-agent-team](../ngpowers-agent-team/SKILL.md) and delegate Phase 3 implementation (`1 task = minimum 1 isolated subagent`) rather than writing source code inline.
     > Prepare a typed brief per stream via `ngpowers dispatch prepare --task <feature_id> --role <role> --stream <stream> --json` and launch subagents via the IDE's native mechanism:
     > - **`ngpowers-backend-dev`** (`--stream backend`, `inherit` tier) for `services/`, `crates/`, `*.csproj`.
     > - **`ngpowers-frontend-dev`** (`--stream frontend`, `inherit` tier) for `web/` / `apps/`.
     > - **`ngpowers-qa`** (`--stream tests`, `flash` tier — Red-TDD stream for `M/L/XL` or cross-stack tasks once contracts are frozen) for contract/E2E/`[SCN-SEC-*]` tests.
     > - **`ngpowers-dba`** (via `define_subagent`, `inherit` tier) for complex DB migrations.
     > Each stream subagent works strictly within its `IN-SCOPE` files, obeys the 5-edit circuit breaker, escalates impossible contracts via `--status needs_contract_change`, commits its stream branch, and returns via `ngpowers dispatch complete --handoff-id <ID> --status done --summary "<=200w>"`.
     > **Task Refinery:** When 2+ streams complete, integrate them cleanly into `feat/<feature_id>` via `ngpowers worktree merge-streams --task <feature_id> --json` and verify Red-TDD + unit tests pass on the merged worktree.
     > Only `org_mode: solo`, `fast-track` micro-edits, or explicit `--inline-override` may run inline.
   - Edit strictly within the allowed `prd.md` file scope (`ngpowers validate-delta --task <feature_id>`).
   - **Circuit Breaker:** MUST NOT exceed 5 file edits without running compile/lint.
   - **Defect Logging:** Log compile/test errors to `state.db`:
     ```bash
     ngpowers state add-defect --task <feature_id> --file <file_path> --line <line_num> --desc "<error_message>"
     ```
   - Mark completed items `[x]` in `task.md`.

6. **MANDATORY Spec Sync (SDD 2.0 Check):**
   - When new packages, services, or key architectural modules are created or modified:
     1. Update (or create) `<service_path>/service_spec.md` (in `profile.language`, English by default).
     2. Update `<PROJECT_ROOT>/service_spec.md` with new services/links (in `profile.language`, English by default).

7. **Quality Gate:**
   - Verify build and Phase 3 completion:
     ```bash
     ngpowers validate-coder --task <feature_id>
     ```
   - Confirm pre-commit gates pass (`ngpowers-git` when enabled).

---

## 2. Failure Handling (Fail-Closed), Scope Boundaries & Output Contract

- **Circuit breaker (`>= 5` edits without check):** STOP editing and run targeted build/lint/tests before continuing.
- **`NEEDS_CONTRACT_CHANGE`:** STOP sibling streams, obtain explicit user/spec approval for the updated contract, and only then re-dispatch impacted streams.
- **`worktree spawn` / `validate-coder` / `validate-delta` failure:** STOP, inspect `ngpowers worktree list` or exact validator output; MUST NOT fall back to editing the main working tree when `worktrees.mandatory: true`.
- **Scope Boundaries:** edit only `IN-SCOPE` files in the approved `prd.md` delta (ask for confirmation before widening scope), keep `service_spec.md` synced for new modules/packages, and mark `task.md` items `[x]` only after verification.
- **Output Contract:** return active worktree/stream branch, modified files, targeted build/lint/test results, `service_spec.md` sync status, logged defects (if any), and `ngpowers validate-coder` verdict.

---

## 3. Optimization & Stack Skills *(when enabled by profile)*

Load only the stack/optimization skills matching the active workspace profile:
- `ngpowers-rust` — Cargo Workspace architecture, memory (`#[repr(C)]`, RingBuffers), `tokio`, `ngpowers triage-rust`.
- `ngpowers-csharp` — Clean Architecture C#/.NET, large-file decomposition, Zero-Allocation (`Span<T>`, `ArrayPool<T>`), `ngpowers triage-csharp`.
- `ngpowers-python` — Python 3.11+ Clean Architecture, `uv`/`pylock.toml`, typing, `asyncio` safety, `pytest` pyramid, `ngpowers triage-python`.
- `ngpowers-go-optimization` — Benchmark-driven Go hot-path optimization (`benchstat`, allocations, `sync.Pool`, HTTP transport, GC).
- `ngpowers-bundle-optimizer` — Frontend bundle optimization.
- `ngpowers-pgo-performance` — Go PGO builds.

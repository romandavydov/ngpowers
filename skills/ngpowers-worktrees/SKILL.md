---
name: ngpowers-worktrees
description: 'Manage Git worktree lifecycle (spawn, overlaps, merge-streams, merge-wave, stop, prune) for parallel tasks. Triggers: git worktree, spawn worktree, merge-wave, ворктри.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# NGPowers Git Worktrees (`ngpowers-worktrees`)

Isolate parallel tasks in dedicated Git worktrees under `.ngpowers/workspaces/` via the `ngpowers worktree` CLI so concurrent edits never collide on branch switching.

## Role & Preconditions

Before spawning or merging a worktree, verify:
1. Target path is a Git repository root (for polyrepo child repos, pass `--repo-dir <path>`).
2. Current `HEAD` matches the intended start point, or pass `--base-ref <target_branch>` explicitly.
3. Read `.ngpowers/config.yml` for `git.target_branch`, `git.use_pull_requests` (default `true`), `governance.fail_mode` (default `closed`), and `worktrees.*`.
4. Read [`references/apps.md`](./references/apps.md) **only if** the project uses `.env*` files or runs local servers / `docker compose`.

## CLI Commands (11 Subcommands)

| Subcommand | Purpose | Key Flags |
| :--- | :--- | :--- |
| `spawn <branch>` | Create worktree + init SQLite `task_worktrees` & FSM | `--task-id`, `--title`, `--repo-dir`, `--service`, `--sparse`, `--stream`, `--link-task`, `--base-ref`, `--node-modules-mode`, `--cargo-target-dir`, `--python-venv-mode` |
| `add <branch>` | Create raw isolated worktree without SQLite task init | Same layout/cache flags as `spawn` (no `--title`) |
| `list` | List active Git worktrees (single-repo or polyrepo) | `--repo-dir` |
| `dashboard` | Show phase/status matrix and overlap counts | `--repo-dir`, `--json`, `--watch`, `--interval` |
| `overlaps` | Detect concurrent file edits across active worktrees | `--repo-dir`, `--json` |
| `merge <branch>` | Verify -> PR push or local merge -> Delta sync -> Archive -> Teardown | `--repo-dir`, `--local-merge`, `--force` |
| `merge-wave` | Pre-flight and merge an ordered wave of lockstep tasks | `--tasks <ID1,ID2>` or `--epic <ID>`, `--local-merge`, `--force`, `--json` |
| `merge-streams` | Task Refinery: integrate parallel `--stream` worktrees for one task | `--task <ID>`, `--branch <integ>`, `--force`, `--json` |
| `stop <branch>` | Run `docker compose down` and inspect `.env*` ports | `--repo-dir`, `--json` |
| `remove <branch>` | Pre-archival gate + safe junction unlink + worktree removal | `--repo-dir`, `--stop-services`, `--force` |
| `prune` | Remove worktrees of completed/archived tasks and reconcile DB | `--repo-dir`, `--force` |

*(Read-only snapshot is also exposed via MCP resource `ngpowers://worktrees` when `mcp_mode` is `resources` or `bridge`.)*

## Deterministic Lifecycle Procedure

1. **Spawn Workspace (`spawn`):**
   ```bash
   # Single repo (pass --base-ref main if HEAD is not on target_branch)
   ngpowers worktree spawn feat/TASK-105 --task-id TASK-105 --title "User Auth Service" --base-ref main

   # Polyrepo / lockstep wave
   ngpowers worktree spawn feat/TASK-105 --task-id TASK-105 --repo-dir services/checkout-svc --link-task shared-sdk=TASK-104

   # Parallel streams for a single task (Task Refinery)
   ngpowers worktree spawn feat/TASK-105 --task-id TASK-105 --stream backend
   ngpowers worktree spawn feat/TASK-105 --task-id TASK-105 --stream tests
   ```
   - `spawn` skips `sparse-checkout` by default for polyrepo child repos unless `--sparse` matches existing subdirectories.
   - `spawn` copies gitignored `.env*` files across all stacks with collision-free TCP port offsets while preserving tracked templates (e.g., `.env.example`).
   - Protect long-lived background agent worktrees from accidental pruning with `git worktree lock --reason "<note>" <path>`.

2. **Inspect & Hygiene:**
   ```bash
   ngpowers worktree dashboard --json
   ngpowers worktree overlaps --json
   ngpowers hygiene --prune-empty-worktrees --stale-days 3
   ```
   - **MUST** run `overlaps --json` before `merge` when multiple worktrees are active.
   - Disk usage threshold is governed by `context_budget.worktrees_max_total_gb` (default `20.0`) and `worktree_stale_days` (default `3`).

3. **Integrate Parallel Streams (`merge-streams`):**
   ```bash
   ngpowers worktree merge-streams --task TASK-105 --json
   ```
   - Runs zero-mutation `git merge-tree` conflict preflight before creating the integration worktree.
   - Merges streams in deterministic order (`foundation -> dba -> backend -> frontend -> tests`), then safely unlinks internal junctions/symlinks before removing stream worktrees and deleting their merged stream branches.

4. **Complete & Merge (`merge` / `merge-wave`):**
   ```bash
   # PR mode (when git.use_pull_requests: true — framework default)
   ngpowers worktree merge feat/TASK-105

   # Explicit local merge + delta spec sync + archival + teardown
   ngpowers worktree merge feat/TASK-105 --local-merge

   # Lockstep multi-task wave
   ngpowers worktree merge-wave --tasks TASK-104,TASK-105 --local-merge --json
   ```
   - **PR Mode (`git.use_pull_requests: true`, default):** without `--local-merge`, `merge` pushes the branch to `origin`, prints PR metadata JSON, and **returns early** (no local merge, no `DeltaSpecSyncer`, no `archive`, no worktree removal).
   - **Local Merge (`--local-merge` or `use_pull_requests: false`):** checks Phase 4 `validate-verify` (skipped when `task_id` is absent, for `FAST-*`/`HOTFIX-*`/`fast_track`/`lite`/`hotfix`, or with `--force`; **fail-closed** on validator exceptions when `governance.fail_mode: closed`), merges into `target_branch` with `--no-ff`, runs `DeltaSpecSyncer`, runs `archive` (safe `git branch -d`; supports `--local-merge` / `--skip-push`), and removes the worktree cleanly.

5. **Stop & Remove (`stop` / `remove` / `prune`):**
   ```bash
   ngpowers worktree stop feat/TASK-105 --json
   ngpowers worktree remove feat/TASK-105 --stop-services
   ngpowers worktree prune
   ```
   - `stop` resolves single-repo, polyrepo (`<task-id>/<repo>`), and `--stream` worktree paths automatically.
   - On `already checked out` metadata errors, run `git worktree prune` and re-check `ngpowers worktree list`.

## Dependency Caches & Nested Tooling

| Stack / Tool | Default Behavior | Config / Flag & Divergence Rule |
| :--- | :--- | :--- |
| **JS / TS (`node_modules`)** | `auto`: isolates ESM/Vite/Vitest/Jest/Next.js/Playwright/`.pnpm` via CoW (`cp -cR` / `--reflink=always`) or hardlinks; junctions plain CJS | `worktrees.node_modules_mode` / `--node-modules-mode`: `auto\|isolate\|cow\|hardlink\|copy\|offline_install\|symlink\|skip` (`off`/`junction` accepted as config aliases) |
| **Rust (`target/`)** | `auto`: links shared `.ngpowers/cache/cargo-target/<slug>` (nested workspace slug: `<repo>__<rel>`) | `worktrees.cargo_target_dir` / `--cargo-target-dir`: `auto\|main\|off\|<path>`. Pass `off` and use `sccache` when parallel branches diverge on `Cargo.lock` |
| **Python (`.venv`/`venv`)** | `auto`: junction/symlink from main repo + `git info/exclude` | `worktrees.python_venv_mode` / `--python-venv-mode`: `auto\|symlink\|off` (`junction` alias). Pass `off` and run `uv sync` when branches diverge on `uv.lock` |
| **Go / .NET / JVM** | Package caches (`GOMODCACHE`/`GOCACHE`, NuGet, Gradle/Maven) are global | Per-worktree `obj/`/`bin/`/`build/`/`target/` stay isolated to prevent concurrent build corruption |

- **Nested Vitest / Jest `cwd`:** `cd <worktree>/app` and run `npm exec --no -- vitest run`; avoid `npm --prefix <worktree>/app run test` from the repo root.

## Output Contract

- Prefer `--json` for `dashboard`, `overlaps`, `merge-wave`, `merge-streams`, and `stop` when driving automation.
- Report only verified values from command output (`worktree_path`, `branch`, `task_id`, `overlaps`, `status`, `mode`); verify-before-claim.

## Failure Handling & Guardrails

- **Fail-closed on errors:** If `spawn` or `merge*` exits non-zero, **MUST** stop, inspect `ngpowers worktree list` and exact `stderr`, and report the blocker. **MUST NOT** fall back to editing source files directly in the main working tree when `worktrees.mandatory: true` (exceptions: `git.strategy == single_branch` and `hooks.allow_non_worktree_prefixes` / `hooks.allow_non_worktree_exts`).
- **Junction safety:** **MUST NOT** delete worktrees containing junctions/symlinks via raw `rm -rf` or raw `git worktree remove` (risk of deleting main `.venv`, shared Cargo cache, or root packages). Always use `ngpowers worktree remove` or `prune`.
- **HITL gate on overrides:** **MUST NOT** pass `--force` to `merge`, `merge-wave`, `merge-streams`, `remove`, or `prune` without explicit human approval.
- **Secrets & hooks:** **MUST NOT** commit `.env*` secrets or pass flags that bypass Git hooks.
- **Untrusted repos:** **MUST NOT** blindly trust symlinks or `.git/hooks` from untrusted repositories; inspect before executing setup. For movable workspace trees on Git 2.48+, consider `worktree.useRelativePaths = true`.

## Scope Boundaries

| Need | Delegate To |
| :--- | :--- |
| Orphan worktrees, `state.db` desync, stale `> 7d` cleanup | `ngpowers-diagnostics` (when enabled; or run `ngpowers diagnose`) |
| Commit format, one-commit-per-gate, branch naming, hotfix policy | `ngpowers-git` |
| Multi-role orchestration, handoffs, model tiering | `ngpowers-agent-team` |
| Phase 3 implementation inside an existing worktree | `ngpowers-coder` |
| Task/epic flow selection and DAG execution | `ngpowers-run` |
| Phase 4 verification gates and `walkthrough.md` | `ngpowers-verify` |

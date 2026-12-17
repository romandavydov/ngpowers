---
name: ngpowers-worktrees
description: 'Manage isolated parallel multi-agent development via Git Worktrees: spawn workspaces, inspect dashboards, detect overlaps, and auto-merge. Triggers: git worktree, spawn worktree.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# NGPowers Git Worktrees & Parallel Feature Development

Isolated multi-agent parallel workspaces under `.ngpowers/workspaces/<branch-name>`, avoiding branch-switching collisions (`git checkout`).

Managed via the `ngpowers worktree` CLI (`ngpowers worktree spawn`, `ngpowers worktree dashboard`, `ngpowers worktree merge`).

## Core Lifecycle Commands

### 1. Spawn Isolated Workspace (`spawn`)
Create a worktree and initialize its SQLite task state:
```bash
ngpowers worktree spawn <branch-name> --task-id TASK-105 --title "User Auth Service"
```
- **Multi-Repo / Microservices:** When the Git repo lives in a subdirectory (e.g., `services/notify-svc`), MUST pass `--repo-dir` (and `--link-task <dep>=<UPSTREAM-TASK-ID>` for lockstep polyrepo waves):
  ```bash
  ngpowers worktree spawn <branch-name> --task-id TASK-105 --repo-dir services/notify-svc --link-task quant-sdk=TASK-104
  ```
- **Shared Rust Cargo Cache:** `worktrees.cargo_target_dir` (`auto` by default, or `--cargo-target-dir`) links `target/` (both at repo root and in nested monorepo Cargo workspaces) to `.ngpowers/cache/cargo-target/<slug>`, preventing multi-GB `target/` duplication across worktrees.
- **Shared Python Virtualenv (`worktrees.python_venv_mode`):** `auto` by default (`--python-venv-mode auto|symlink|off`) links existing `.venv`/`venv` directories from the main repo into each worktree via junction/symlink, adds `git info/exclude` rules, and unlinks safely on teardown without deleting the main venv.
- **MCP:** `ngpowers_worktree(action="spawn", params={"branch": "feat/auth", "title": "User Auth"})`
- **Behavior:** Creates branch and worktree under `.ngpowers/workspaces/<branch-name>`, prepares `node_modules` safely across Windows, macOS, and Linux (`worktrees.node_modules_mode: auto` isolates ESM/Vite/Vitest/Jest/Next.js packages with a local `realpath` tree via CoW/hardlinks while keeping legacy junctions/symlinks for plain CJS packages), creates polyrepo `depends_on` sibling links next to the worktree, copies `.env` files with port offsets, preserves existing task phase/branch when spawning additional component worktrees, and registers each worktree in SQLite `task_worktrees` (skipping `sparse-checkout` when `--repo-dir` is already an isolated child repo).

### 2. Live Workspace Dashboard (`dashboard`)
Inspect all parallel tasks and SDLC phases:
```bash
ngpowers worktree dashboard
ngpowers worktree dashboard --watch --interval 3
```
- **MCP:** `ngpowers_worktree(action="dashboard", params={"as_json": True})`

### 3. Pre-Merge Overlap & Conflict Detection (`overlaps`)
Detect files edited concurrently across multiple worktrees before merging:
```bash
ngpowers worktree overlaps
```
- **MCP:** `ngpowers_worktree(action="conflicts")`

### 4. Seamless Feature Completion & Merge (`merge` / `merge-wave`)
```bash
ngpowers worktree merge <branch-name>
ngpowers worktree merge-wave --tasks TASK-104,TASK-105 --local-merge
```
- **MCP:** `ngpowers_worktree(action="merge", params={"branch": "feat/auth"})`
- **Automated steps:**
  1. Verifies Phase 4 gate (`ngpowers validate-verify`).
  2. Reads `target_branch` from `.ngpowers/config.yml` (e.g., `main`, `master`, or `develop`).
  3. Merges the feature branch into `target_branch`.
  4. Runs `ngpowers archive` to archive artifacts into `docs/archive/`.
  5. Safely removes the worktree and junctions.

### 5. Manual Removal & Pruning (`remove` / `prune`)
```bash
# Remove a specific worktree
ngpowers worktree remove <branch-name>

# Auto-prune completed/archived worktrees
ngpowers worktree prune
```

## Cross-Platform Safety, `node_modules` Isolation & Troubleshooting

1. **Isolated `node_modules` for ESM / Vite / Vitest / Jest / Next.js:** `worktrees.node_modules_mode` (default `auto`, configurable in `.ngpowers/config.yml` or via `--node-modules-mode`) automatically detects symlink-sensitive tooling (`vite`, `vitest`, `jest`, `next`, `playwright`, `type: module`, `.pnpm`) and materializes a worktree-local `node_modules` tree whose canonical `realpath` stays inside the worktree — using APFS `cp -cR` on macOS, Btrfs/XFS `cp --reflink=always` on Linux, or multithreaded hardlinks (`os.link` with per-file copy fallback) on Windows and Linux ext4. Plain CJS packages without those markers keep fast junctions/symlinks. Supported modes: `auto`, `isolate`, `cow`, `hardlink`, `copy`, `offline_install`, `symlink`, `skip`.
2. **Nested Frontend Test `cwd` (Vitest / Jest):** Run JS/TS test commands directly from the package directory containing `package.json` and `vitest.config.*` (e.g., `cd <worktree>/app` then `npx vitest run`), not via `npm --prefix <worktree>/app run test` from an outer repo root, because `npm --prefix` preserves the parent `process.cwd()` and prevents Vitest from loading its config.
3. **Safe Junction / Symlink & Worktree Cleanup:** Polyrepo sibling `depends_on` links use Windows Directory Junctions (or POSIX symlinks); `ngpowers worktree` unlinks internal junctions/symlinks safely without deleting root package contents, removes isolated worktree `node_modules` safely across Windows/macOS/Linux without traversing into external targets, and preserves shared sibling junctions while other worktrees exist in the same parent folder.
4. **Multi-Repo Archival:** `ngpowers archive --task <TASK_ID>` validates, merges, and pushes every active `task_worktrees` branch, then automatically removes the merged worktrees, deletes merged local branches, and marks `task_worktrees.status = 'removed'`.
5. **Git metadata cleanup:** On `already checked out` errors, run `git worktree prune`.
6. **Cross-platform ports & services:** `ngpowers worktree spawn` automatically scans for free TCP ports across Windows, macOS, and Linux and rewrites `.env*` (`PORT`, `SERVER_PORT`, `APP_PORT`, `SERVER_ADDRESS`); use `ngpowers worktree stop <branch>` (or `remove --stop-services`) for cross-platform `docker compose down` and port status verification.
7. **Cross-Stack Dependency Cache Matrix:** JS/TS `node_modules` uses CoW/hardlinks (or CJS junction); Rust uses shared `cargo_target_dir`; Python uses `.venv`/`venv` junction; Go (`GOMODCACHE`/`GOCACHE`) and NuGet/Gradle/Maven package caches are already global; `.NET` (`obj/`/`bin/`) and Gradle/Maven (`build/`/`target/`) stay isolated per worktree to prevent concurrent build corruption.

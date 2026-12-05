---
name: ngpowers-worktrees
description: 'Manage isolated parallel multi-agent development via Git Worktrees: spawn workspaces, inspect dashboards, detect overlaps, and auto-merge. Triggers: git worktree, spawn worktree.'
---

# NGPowers Git Worktrees & Parallel Feature Development

Isolated multi-agent parallel workspaces under `.ngpowers/workspaces/<branch-name>`, avoiding branch-switching collisions (`git checkout`).

Managed via **`scripts/manage_worktree.py`**, FastMCP server `scripts/mcp_server.py`, and dashboard `scripts/worktree_dashboard.py`.

## Core Lifecycle Commands

### 1. Spawn Isolated Workspace (`spawn`)
Create a worktree and initialize its SQLite task state:
```bash
ngpowers worktree spawn <branch-name> --task-id TASK-105 --title "User Auth Service"
```
- **Multi-Repo / Microservices:** When the Git repo lives in a subdirectory (e.g., `services/notify-svc`), MUST pass `--repo-dir`:
  ```bash
  ngpowers worktree spawn <branch-name> --task-id TASK-105 --repo-dir services/notify-svc
  ```
- **MCP:** `ngpowers_worktree(action="spawn", params={"branch": "feat/auth", "title": "User Auth"})`
- **Behavior:** Creates branch and worktree under `.ngpowers/workspaces/<branch-name>`, creates Directory Junctions (or POSIX symlinks) for `node_modules` and polyrepo `depends_on` siblings next to the worktree, copies `.env` files with port offsets, preserves existing task phase/branch when spawning additional component worktrees, and registers each worktree in SQLite `task_worktrees` (skipping `sparse-checkout` when `--repo-dir` is already an isolated child repo).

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

### 4. Seamless Feature Completion & Merge (`merge`)
```bash
ngpowers worktree merge <branch-name>
```
- **MCP:** `ngpowers_worktree(action="merge", params={"branch": "feat/auth"})`
- **Automated steps:**
  1. Verifies Phase 4 gate (`validate_verify.py`).
  2. Reads `target_branch` from `.ngpowers/config.yml` (e.g., `main`, `master`, or `develop`).
  3. Merges the feature branch into `target_branch`.
  4. Runs `archive_task.py` to archive artifacts into `docs/archive/`.
  5. Safely removes the worktree and junctions.

### 5. Manual Removal & Pruning (`remove` / `prune`)
```bash
# Remove a specific worktree
ngpowers worktree remove <branch-name>

# Auto-prune completed/archived worktrees
ngpowers worktree prune
```

## Windows Safety & Troubleshooting

1. **Safe Directory Junctions / Symlinks:** `node_modules` and polyrepo sibling `depends_on` links use Windows Directory Junctions (or POSIX symlinks); `manage_worktree.py` unlinks internal junctions safely without deleting root package contents and preserves shared sibling junctions while other worktrees exist in the same parent folder.
2. **Multi-Repo Archival:** `ngpowers archive --task <TASK_ID>` validates, merges, and pushes every active `task_worktrees` branch, then automatically removes the merged worktrees, deletes merged local branches, and marks `task_worktrees.status = 'removed'`.
3. **Git metadata cleanup:** On `already checked out` errors, run `git worktree prune`.
4. **Cross-platform ports & services:** `ngpowers worktree spawn` automatically applies `.env` port offsets on all OSes; optional helper scripts in `apps.md` (`allocate-ports.sh`, `shutdown-services.sh`) target POSIX environments (`lsof`/`kill`).

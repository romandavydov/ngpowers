# Worktrees for Applications with Services

This guide provides additional setup steps when working with worktrees for projects that run local servers, databases, or `docker-compose` services.

## When to Use This Guide

Use these instructions after running `ngpowers worktree spawn <branch>` in [SKILL.md](SKILL.md) **only if**:
- The project has `.env*` files in the main directory
- The project runs local HTTP/gRPC servers, workers, or `docker-compose` stacks that bind to host ports

If the project is a library or CLI tool without a `.env` file, skip these instructions entirely.

## 1. Automatic `.env` & Port Offset by `ngpowers worktree spawn`

By default, `ngpowers worktree spawn <branch>` (`scripts/manage_worktree.py`) automatically:
1. Copies `.env*` files from the main repository root into `.ngpowers/workspaces/<branch>/`;
2. Links `node_modules` via Directory Junctions (Windows) or symlinks (POSIX);
3. Offsets standard port variables (`PORT`, `SERVER_PORT`, `APP_PORT`) so multiple worktrees do not collide on the same local port.

## 2. Optional POSIX Port Allocation & Service Helper Scripts

For POSIX environments (`bash`/`zsh` on Linux/macOS) that need multiple dynamically scanned free ports (starting from `9090`), you can use the helper scripts included in `skills/ngpowers-worktrees/scripts/`:

```bash
# Find 4 available ports starting from 9090
ports=($(bash .ngpowers/skills/ngpowers-worktrees/scripts/allocate-ports.sh))

APP_PORT=${ports[1]}
API_PORT=${ports[2]}
DB_PORT=${ports[3]}
CACHE_PORT=${ports[4]}
```

Update the worktree's `.env` file with the allocated ports as needed by your project's environment schema (e.g., `PORT`, `SERVER_ADDRESS`, `BASE_URL`, `DB_PORT`).

## 3. Starting and Stopping Local Services in a Worktree

Inside `.ngpowers/workspaces/<branch-name>`:

```bash
cd .ngpowers/workspaces/<branch-name>

# Start docker-compose stack if present
docker compose up -d

# Start your project's dev server / watcher (using the command from .ngpowers/config.yml)
```

When finishing work in the worktree before running `ngpowers worktree merge <branch-name>`, stop any background containers or local processes locking files in `.ngpowers/workspaces/<branch-name>`:

```bash
cd .ngpowers/workspaces/<branch-name>
docker compose down
```

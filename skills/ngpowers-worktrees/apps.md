# Worktrees for Applications with Services

This guide provides additional setup steps when working with worktrees for projects that run local servers, databases, or `docker-compose` services.

## When to Use This Guide

Use these instructions after running `ngpowers worktree spawn <branch>` in [SKILL.md](SKILL.md) **only if**:
- The project has `.env*` files in the main directory
- The project runs local HTTP/gRPC servers, workers, or `docker-compose` stacks that bind to host ports

If the project is a library or CLI tool without a `.env` file, skip these instructions entirely.

## 1. Automatic `.env` & Port Offset by `ngpowers worktree spawn`

By default, `ngpowers worktree spawn <branch>` automatically:
1. Copies `.env*` files from the main repository root into `.ngpowers/workspaces/<branch>/`;
2. Prepares `node_modules` cross-platformly (`worktrees.node_modules_mode: auto`): isolates ESM/Vite/Vitest/Jest/Next.js dependencies into a worktree-local `realpath` tree (APFS CoW on macOS, Btrfs/XFS reflink on Linux, hardlinks on Windows/ext4) to prevent dual-instance Chai/React/Vitest failures, and uses Directory Junctions/symlinks for plain CJS packages;
3. Cross-platformly allocates collision-free ports (`socket` bind check across Windows, macOS, and Linux) for `PORT`, `SERVER_PORT`, `APP_PORT`, and `SERVER_ADDRESS` (`<host>:<port>`) so multiple worktrees and running host services never collide.

> **Nested Frontend Packages:** When `package.json` sits in a subdirectory (e.g., `<worktree>/app`), `cd` into that subdirectory before running `npm test` / `npm exec --no -- vitest run` rather than invoking `npm --prefix <worktree>/app run test` from the repository root (`npm --prefix` leaves `process.cwd()` at the outer root so Vitest cannot find `vitest.config.*`).

## 2. Starting and Stopping Local Services in a Worktree

Inside `.ngpowers/workspaces/<branch-name>`:

```bash
cd .ngpowers/workspaces/<branch-name>

# Start docker-compose stack if present
docker compose up -d

# Start your project's dev server / watcher (using the command from .ngpowers/config.yml)
```

When finishing work in the worktree before running `ngpowers worktree merge <branch-name>`, stop compose services and verify no `.env` ports remain busy via the cross-platform CLI:

```bash
ngpowers worktree stop <branch-name> --json
# Or stop services automatically as part of worktree removal:
ngpowers worktree remove <branch-name> --stop-services
```

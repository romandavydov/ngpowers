# Worktrees for Applications with Services

Additional lifecycle steps when a project runs local servers, databases, or `docker compose` stacks. Read this reference after `ngpowers worktree spawn` in [SKILL.md](../SKILL.md) **only if** the repository contains `.env*` files or binds local host ports.

## 1. Automatic `.env*` Copy & Port Offsets

`ngpowers worktree spawn <branch>` walks the target Git repository across all stacks (not only JS/TS packages) and automatically:
1. Copies gitignored `.env*` files into the matching subdirectory inside the worktree (skipping paths already checked out, such as tracked `.env.example` / `.env.template` files, and refusing symlinks pointing outside the repository root).
2. Allocates collision-free TCP ports (`socket` bind check across Windows, macOS, and Linux) for `PORT`, `SERVER_PORT`, `APP_PORT`, and `SERVER_ADDRESS` (`<host>:<port>`), persisting reservations across subdirectories within the same worktree.
3. Respects `--sparse` by skipping subdirectories not materialized in the sparse worktree.

> **Nested JS/TS Packages:** When `package.json` sits in a subdirectory (e.g., `<worktree>/app`), `cd` into that directory before running `npm test` or `npm exec --no -- vitest run`. Do **not** run `npm --prefix <worktree>/app run test` from the repo root, because `npm --prefix` leaves `process.cwd()` at the outer root and breaks config discovery.

## 2. Starting and Stopping Local Services

Inside `.ngpowers/workspaces/<branch-name>` (or `<task-id>/<repo>` for polyrepo checkouts):

```bash
cd <worktree-dir>
docker compose up -d
# Start the project dev server using the command from .ngpowers/config.yml
```

Before running `ngpowers worktree merge`, stop compose services and verify no configured `.env*` ports remain occupied:

```bash
# Single-repo, polyrepo (<task-id>/<repo>), and --stream layouts are resolved automatically
ngpowers worktree stop <branch-name> --json

# Or stop services automatically during removal
ngpowers worktree remove <branch-name> --stop-services
```

**MUST NOT** leave background compose containers holding `.env*` ports after teardown, and **MUST NOT** commit copied `.env*` files containing local credentials.

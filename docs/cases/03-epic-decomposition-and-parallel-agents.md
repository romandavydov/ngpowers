[English](03-epic-decomposition-and-parallel-agents.md) | [Русский](03-epic-decomposition-and-parallel-agents.ru.md)

# Case 3 (Large Epic & Parallel Agents): Decompose, Waves, Worktrees & Spec Store

**Team context:** Cross-service epic `EPIC-10` adding subscription billing in Go (`billing-svc`), a React portal (`web-portal`), and SQL migrations with multiple AI subagents (Backend, Frontend, QA) executing concurrently.

**Selected preset:** `pdlc-standard` + centralized `Spec Store` registry for shared capability locks.

---

## Step 1. Multi-Role Decomposition (`/ngpowers-decompose` + `/ngpowers-grill-me`)

1. Register the epic and atomically reserve linked subtask IDs in `state.db` (`ngpowers db create-item --type epic --title "Subscriptions" --status planned` and `ngpowers db create-children --parent EPIC-10 --items-json '[...]'`), then run `/ngpowers-grill-me` and `/ngpowers-decompose`. The agent inspects the spec from 5 roles (PO, BA, Architect, Backend/Frontend Lead, Team Lead) and writes a **two-tier** zero-duplication layout:
   * `docs/epics/EPIC-10_subscriptions/epic_decomposition.md` — wave dependency matrix (`Wave 0`: SQL + API contract; `Wave 1`: Go backend + React UI; `Wave 2`: E2E).
   * `docs/epics/EPIC-10_subscriptions/tasks/TASK-101_billing_api.md`
   * `docs/epics/EPIC-10_subscriptions/tasks/TASK-102_portal_ui.md`
   * `docs/epics/EPIC-10_subscriptions/tasks/TASK-103_e2e_suite.md`

2. Run Pre-Flight Reality Check (`/ngpowers-run` -> `ngpowers run-preflight`): checks broken file links, post-spec commits touching target files, and `--link-task` dependencies, assembling conflict-free batches capped at `circuit_breaker.max_parallel_dev_subagents` (default `5`). Activate the wave without duplicating `purpose.md`/`prd.md` — generating only a compact `docs/active/<TASK>/task.md` (`track=epic_slice`) pointing to `source_spec`:

```bash
ngpowers run-preflight --epic EPIC-10_subscriptions --json
ngpowers activate-subtask --epic EPIC-10_subscriptions --wave 1 --json
```

---

## Step 2. Isolated Subagents with Sparse-Checkout

Backend and Frontend subagents work in separate worktrees seeing only their service subdirectories (or linked `--link-task <comp>=<dep>` repos in polyrepo setups):

```bash
# Terminal / Agent 1 (Backend Go)
ngpowers worktree spawn feat/TASK-101 --task-id TASK-101 --title "Billing subscription API" --service services/billing-svc --sparse

# Terminal / Agent 2 (Frontend React)
ngpowers worktree spawn feat/TASK-102 --task-id TASK-102 --title "Portal subscription UI" --service apps/web-portal --sparse
```

Inside `.ngpowers/workspaces/feat/TASK-102`, `node_modules` isolates automatically under `worktrees.node_modules_mode: "auto"` (CoW or multi-threaded hardlinks with `.pnpm` relinking), Python `.venv`/`venv` and Rust `CARGO_TARGET_DIR` / `sccache` caches share across worktrees, and `.env` `PORT` values shift cleanly so services boot concurrently without port collisions.

> In Antigravity (`invoke_subagent`), synced `.agents/agents/ngpowers-*.md` profiles declare `subagent: true`, `mainAgent: false`, and role-scoped `tools:` so `ngpowers-backend-dev`, `ngpowers-frontend-dev`, `ngpowers-dba`, and `ngpowers-qa` get `edit_file`/`write_file`/`run_command` inside worktrees while reviewer, architect, and CISO stay read-only.

---

## Step 3. Collision Prevention via `Spec Store` Locks & `Overlaps`

Prevent Agent 1 and Agent 2 (or a sibling repo) from editing the shared `subscription-checkout` capability simultaneously:

```bash
# Register shared Spec Store once per team/workspace
ngpowers store register --name central --path ../platform-specs --desc "Shared SDD Store"

# Agent 1 acquires an exclusive capability lock
ngpowers store acquire-lock --task TASK-101 --service billing-svc --capability subscription-checkout --owner backend-agent --store central --json

# Any competing lock attempt returns status=conflict
ngpowers store list-locks --store central --json
```

Meanwhile, the lead coordinator (`ngpowers-agent-team`) tracks active worktrees via Git diff:

```bash
# Live matrix of active worktrees and SDLC phases
ngpowers worktree dashboard

# Early detection of same-file edits across parallel worktrees prior to merge
ngpowers worktree overlaps --json
```

---

## Step 4. Coordinated Wave Merge, Lock Release & Diagnostics

After `TASK-101` and `TASK-102` pass Phase 4:

```bash
ngpowers worktree merge-wave --tasks TASK-101,TASK-102
# (or single branch: ngpowers worktree merge feat/TASK-101 --local-merge)

# Capability locks release automatically on archive (or manually):
ngpowers store release-lock --task TASK-101 --store central

# Verify zero orphaned worktrees, TASK_ID_COLLISION, or state.db drift
ngpowers state check-id-collisions --json
ngpowers diagnose --fix-all --json
```

**Outcomes in this workflow:**
* Parallel subagents never overwrite each other's files or pollute the base branch.
* Sparse-checkout and CoW/hardlink `node_modules` isolation save disk space and prevent ESM/Vite/Next.js symlink leaks.
* `overlaps` radar plus `change_capability_locks` stop merge conflicts at coding time rather than PR review.

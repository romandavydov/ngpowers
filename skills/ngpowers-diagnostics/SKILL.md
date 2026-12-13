---
name: ngpowers-diagnostics
description: 'Diagnose and repair stalled tasks, dirty/orphan Git worktrees, and SQLite state.db desynchronizations. Triggers: ngpowers diagnose, orphan worktree, state.db desync.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# NGPowers SDLC Diagnostics & Troubleshooting Engine

Automatically detect and classify repository desynchronizations across Git Worktrees, `.ngpowers/state.db`, and `docs/archive/`.

## Anomaly Classification

1. **`BLOCKING_ERROR` (Pipeline Blockers):**
   - `ARCHIVED_WORKTREE_DIRTY`: Task artifacts are archived in `docs/archive/`, but the worktree directory remains due to uncommitted changes or file locks.
   - `CIRCUIT_BREAKER_TRIPPED`: Task is blocked on a phase due to unresolved defects or security findings.
   - `MERGED_BRANCH_ORPHAN`: Branch was merged into target branch directly via Git/GitHub without calling `ngpowers_worktree(action="merge")`.
2. **`ABANDONED_USER` (Stale Workspaces):**
   - `STALE_INACTIVE`: Clean workspace with no commits for `> 7` days.
   - `STALE_UNCOMMITTED`: Uncommitted local edits with no activity for `> 7` days.
3. **`DESYNC` (Infrastructure Desynchronization):**
   - `ORPHAN_DB_RECORD`: `state.db` marks task `active`, but the worktree directory no longer exists.
   - `ORPHAN_WORKTREE_DIR`: Worktree directory exists without a matching `state.db` record.

## Commands

```bash
# Full console diagnostics
ngpowers diagnose

# JSON output (for FastMCP / AI agents)
ngpowers diagnose --json

# Diagnose a single task
ngpowers diagnose --task TASK-105

# Override inactivity threshold (default: 7 days)
ngpowers diagnose --stale-days 14

# Safe auto-cleanup of orphan DB records and clean stale workspaces
ngpowers diagnose --fix-all

# Clean up a specific task
ngpowers diagnose --fix-task TASK-105

# Audit AI-PSLC Day 0/1/2 readiness completeness (pslc / e2e scopes)
ngpowers pslc doctor --json

# Auto-populate missing PSLC connectors, runtime runbooks, passports & Knowledge Mesh seeds
ngpowers pslc onboard --apply --json
```

## Agent Instructions

When the user reports stuck branches, unclosable worktrees, hollow PSLC setups, or out-of-sync task states:

1. Call MCP tool **`ngpowers_diagnose(action="diagnose")`** or run `ngpowers diagnose --json`.
2. Parse the returned `anomalies` array (and `pslc_readiness` when `lifecycle_scope` is `pslc` or `e2e`, or call **`ngpowers_ops(action="doctor")`** directly).
3. For each anomaly or PSLC readiness gap, report:
   - **Type & category** (`BLOCKING_ERROR` / `ABANDONED_USER` / `DESYNC` / `PSLC_GAP`).
   - **Root cause & timestamp** (last commit date, dirty files, open defects, or missing runtime connector/runbook/seed).
   - **Actionable fix** (`ngpowers diagnose --fix-task <id>`, `ngpowers worktree remove <branch> --force`, or `ngpowers pslc onboard --apply`).

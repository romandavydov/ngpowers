---
name: ngpowers-diagnostics
description: 'Diagnose stalled SDLC tasks, orphan Git worktrees, state.db desync, and PSLC gaps (read-only first). Triggers: ngpowers diagnose, orphan worktree, state.db, диагностика задач.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# NGPowers Diagnostics (SDLC & AI-PSLC)

Inspect and classify desynchronizations across Git worktrees, SQLite `state.db`, archive directories resolved via `get_docs_path("archive")`, task ID collisions, and AI-PSLC Day 0/1/2 readiness.

## Preconditions & Scope Boundaries (Profile-Scoped Routing)

- This skill is `pack: admin` (`include_admin_skills`); it is mounted only when enabled in project profile/config.
- Route requests to the right command/skill (do NOT handle out-of-scope domains here):

| Symptom / Request | Owner |
|---|---|
| Stalled tasks, `state.db` ↔ worktree desync, ID collisions, PSLC readiness summary | **`ngpowers diagnose`** (this skill) |
| Broken IDE links/junctions, ephemeral `uvx` paths, DB isolation, config migration | `ngpowers doctor [--fix]` (`ngpowers-agent-installer` / `ngpowers-update`, when enabled) |
| Routine worktree `spawn`, `dashboard`, `overlaps`, `merge`, `prune` | `ngpowers-worktrees` (when enabled) |
| Service passports, ORR scoring, error budgets, sunset governance | `ngpowers-pslc-service-readiness` (when enabled) |
| Event store health, deduplication, `ide_inbox` backlog | `ngpowers event-doctor` (`ngpowers-events-ops`, when enabled) |
| CI/CD Release Bridge config / live outage triage (logs, RED/USE) | `ngpowers release doctor` / `ngpowers-pslc-triage` (when enabled) |

## Anomaly & PSLC Readiness Reference

| Type | Category / Severity | Auto-fix (`--fix-all` / `--fix-task`) | Notes / Manual Action |
|---|---|---|---|
| `ARCHIVED_WORKTREE_DIRTY` | `BLOCKING_ERROR` / `CRITICAL` | Yes (real `task_id`) | Skips dirty/locked Git worktrees unless `--force`. |
| `MERGED_BRANCH_ORPHAN` | `BLOCKING_ERROR` / `CRITICAL` | Yes (real `task_id`) | Detects standard and squash-merged branches; runs `ngpowers worktree merge`. |
| `TASK_ID_COLLISION` | `BLOCKING_ERROR` / `CRITICAL` | No | `ngpowers state get-next-task-id`, then verify with `ngpowers state check-id-collisions`. |
| `CIRCUIT_BREAKER_TRIPPED` | `BLOCKING_ERROR` / `WARNING` | No | Inspect via `ngpowers state report --task <id>`. |
| `ORPHAN_DB_RECORD` | `DESYNC` / `WARNING` | Yes (real `task_id`) | Active per `is_task_active(status)` without worktree; purges `tasks` plus auxiliary tables (`task_worktrees`, `task_artifacts`, `test_runs`, `phase_attempts`, `episodic_memory`) and emits canonical `task_close` (`incomplete`). |
| `ORPHAN_WORKTREE_DIR` | `DESYNC` / `WARNING` | Yes (`UNKNOWN-<entry>`) | Skips dirty/locked Git worktrees unless `--force`; plain non-Git orphan dirs are removed. |
| `ORPHAN_DRAFT_ITEM` | `HYGIENE` / `WARNING` | No | Draft without `spec_path` > 24h; resolve via `ngpowers state cancel-item --task <id>`. |
| `STALE_INACTIVE` | `ABANDONED_USER` / `INFO` | No | Clean worktree inactive > `--stale-days` (default `7`); NOT touched by `--fix-all`. |
| `STALE_UNCOMMITTED` | `ABANDONED_USER` / `INFO` | No | Dirty worktree inactive > `--stale-days`; review diff before `ngpowers worktree remove`. |

When `lifecycle_scope` is `pslc` or `e2e`, `ngpowers diagnose --json` also embeds `pslc_readiness` (same schema as `ngpowers pslc doctor --json`). Each item in `pslc_readiness.gaps[*]` contains `code`, `severity`, `message`, and `recommended_fix` (no `category` field). Common codes: `PSLC_RUNTIME_UNSET`, `PSLC_NO_SERVICES_REGISTERED`, `PSLC_EMPTY_LOCAL_CONNECTORS`, `PSLC_INVALID_CONNECTOR`, `PSLC_EMPTY_KNOWLEDGE_MESH`, `PSLC_STALE_KNOWLEDGE_MESH`, `PSLC_STUB_RUNBOOKS_FOR_HIGH_TIER`, `PSLC_MISSING_ROLLBACK_FILE`, `PSLC_DEPLOY_HOOK_MISSING`, `PSLC_CI_CONFIG_INVALID`, `PSLC_CI_PROVIDER_UNSET`, `PSLC_DORMANT_IN_E2E`.

## Deterministic Procedure

### Phase 1 — Read-Only Inspection (`MUST` run first)

```bash
ngpowers diagnose --json
# Optional filters: --dir DIR --task ID --stale-days N --db PATH

# PSLC / E2E readiness (direct check if missing or omitted)
ngpowers pslc doctor --json
ngpowers pslc detect-runtime --json
```

Read [references/manual-checks.md](./references/manual-checks.md) only when `diagnose` misses a suspected squash/rebase merge, a worktree is `locked`/`prunable`/moved, or `state.db` reports lock or corruption errors.

### Phase 2 — Approved Targeted Repair (`MUST NOT` run automatically)

- `MUST NOT` run `--fix-all`, `--fix-task`, `--force`, `ngpowers worktree remove --force`, `ngpowers worktree merge`, or `ngpowers pslc onboard --apply` without first presenting Phase 1 findings and receiving explicit user confirmation.
- Before requesting `--force` on dirty or locked worktrees, `MUST` inspect `details.uncommitted_files` / `git status` (and `lock_reason` when locked) and warn about irreversible data loss.
- Before `ngpowers pslc onboard --apply --json`, `MUST` preview changes via `ngpowers pslc onboard --dry-run --json` (or `ngpowers pslc seed-knowledge --dry-run --json`).
- After any approved repair, `MUST` re-run `ngpowers diagnose --json` (and `ngpowers pslc doctor --json` if PSLC changed) to confirm zero remaining target anomalies.

```bash
# Preview only (safe read-only)
ngpowers pslc onboard --dry-run --json
ngpowers pslc seed-knowledge --dry-run --json

# Run ONLY after explicit user approval
ngpowers diagnose --fix-task TASK-105
ngpowers diagnose --fix-task UNKNOWN-<entry>
ngpowers diagnose --fix-all             # skips dirty/locked Git worktrees and STALE_*
ngpowers diagnose --fix-all --force     # destructive for dirty/locked Git worktrees
ngpowers pslc doctor --strict --json
ngpowers pslc onboard --apply --json
```

## Failure Handling (Fail-Closed)

- **Non-zero exit or malformed JSON:** STOP, report exact stderr/exit code, and do NOT proceed to repair.
- **Missing `.ngpowers/state.db`:** `diagnose --json` sets `db_exists: false`, emits a `warnings` entry, and skips DB-dependent `check_id_collisions` (without creating an empty DB). `--fix-all` / `--fix-task` skips `ORPHAN_WORKTREE_DIR` when `db_exists: false` unless `--force`. `MUST NOT` report the project healthy until DB path resolution is verified via `ngpowers doctor`.
- **Suppressed checker errors (`id_collisions_error` / `pslc_readiness_error`):** `diagnose --json` surfaces failures in `warnings`, `id_collisions_error`, and `pslc_readiness_error`. If `pslc_readiness` is omitted or errors in `pslc`/`e2e` scope, invoke `ngpowers pslc doctor --json` directly and report exact errors.

## Output Contract

- Lead with a 1-line summary: `total_tasks_in_db`, `total_worktrees_active`, `anomalies_count`, `target_branch`, and PSLC status (if applicable).
- Render a Markdown table: `Severity | Type/Code | Task/Branch | Evidence | Safe Next Step`, sorted `CRITICAL -> WARNING -> INFO`, capped at `25` rows (append overflow count if truncated).
- Output `N/A` for any JSON field absent for a given anomaly type (never fabricate commit timestamps, dirty file lists, or defect counts; note `uncommitted_files` is capped at `5` items by the CLI).

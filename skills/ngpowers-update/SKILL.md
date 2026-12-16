---
name: ngpowers-update
description: 'Non-destructively update and re-sync NGPowers configuration, Git hooks, worktrees, CISO rules, and PSDD specs to the latest framework version. Triggers: ngpowers update, sync environment.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# NGPowers Update & Re-Sync Engine

Perform a non-destructive upgrade of a project workspace to current NGPowers standards: config schema audit, worktree pruning, Git hooks sync, CISO checks, and PSDD spec refresh.

## Update Pipeline

### 1. Config Schema Drift Audit (`config.yml`)
- Load `.ngpowers/config.yml`. If missing, delegate to [ngpowers-bootstrap](../ngpowers-bootstrap/SKILL.md).
- Verify required keys (`git.target_branch: main/master`, `worktrees.mandatory`, `circuit_breaker`, `ciso_audit`, `governance`, `packs`, and for `pslc`/`e2e`: `pslc.runtime`, `pslc.orr`, `pslc.context_connectors`).
- Check `ngpowers doctor --qa --json` for `unconfirmed_tier_candidates` (empty `verify.testing_tiers` paths where API/UI E2E candidates were auto-detected, including UI E2E embedded in a frontend project) or `invalid_tier_frameworks` (e.g. a Vitest-only frontend wired as `ui_e2e`); verify any detected mismatch or candidate with the user before updating `verify.testing_tiers`.
- Append missing keys with safe defaults; MUST NOT overwrite custom user settings.

### 2. Stale Worktree Pruning & `state.db` Cleanup
- Remove orphaned directories in `.ngpowers/workspaces/*` whose branches were merged or deleted via `ngpowers diagnose --fix-all` and `git worktree prune`.
- Clean stale `.ngpowers/state.db` entries for tasks closed outside `archive_task.py`.

### 3. Sync Git Hooks & Automation Scripts
- Update Python scripts in `scripts/` (`manage_worktree.py`, `load_config.py`, `state_db.py`, `pre_commit_gate.py`, `traceability_engine.py`, `task_lifecycle.py`).
- Reinstall pre-commit hooks across workspace repositories and verify health:
  ```bash
  ngpowers setup-hooks
  ngpowers doctor --json
  ```

### 4. `.gitignore` Hygiene & CISO Secret Protection
- Verify each repository's `.gitignore` excludes internal artifacts (`.ngpowers/workspaces/`, `.ngpowers/state.db`, `.ngpowers/telemetry.jsonl`, `bin/`, `tmp/`).
- Refresh CISO scanner rules (`security_owasp_scan.py` and `run_code_review.py`) to block API key, JWT, and private token leaks.

### 5. Dependency & Runtime Health Audit
- **Go:** Run `go mod tidy` and validate `go.mod` across detected Go services (`services/*`, `cmd/*`).
- **Frontend:** Audit `package.json` and security checks across frontend apps (`apps/*`, `web/*`).
- **POSIX permissions:** Ensure executable bits (`chmod +x`) on utility scripts for Linux/macOS.

### 6. Incremental PSDD Codebase & Master Index Scan
- Scan `services/*`, `apps/*`, `pkg/*` for new submodules or entrypoints (`main.go`, `config.go`, `handler.go`) via `ngpowers detect-spec-drift`.
- Create or refresh living specs `<service_path>/service_spec.md` and capability specs `<service_path>/specs/<capability>.spec.md`.
- Update the root Master Index `service_spec.md` and its last-updated timestamp.

### 7. AI-PSLC Completeness Audit & Hydration (`pslc` / `e2e` scopes)
- If `lifecycle_scope` is `pslc` or `e2e`, hydrate Git-as-Code passports and Knowledge Mesh seeds, then audit Day 0/1/2 completeness:
  ```bash
  ngpowers hydrate-state
  ngpowers pslc doctor --json
  ```
- If gaps are detected (empty `local_commands`, empty Knowledge Mesh, `tier0`/`tier1` services bound only to `base-*` stub runbooks, or unintegrated deploy scripts), offer to run `ngpowers pslc onboard --apply --json` and propose opt-in Day 1 gate snippets from `templates/ci/`.

### 8. Executive Summary & Health Report
- Present a concise report listing updated components, pruned worktrees, verified target branches (`master`/`main`), and AI-PSLC readiness status.

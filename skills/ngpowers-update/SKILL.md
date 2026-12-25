---
name: ngpowers-update
description: 'Non-destructively upgrade NGPowers config, links, hooks, and SDD 2.0 health via doctor and drift checks. Triggers: ngpowers update, sync env, "обнови ngpowers", "синхронизируй".'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# NGPowers Update & Health Re-Sync Engine

## Role & Objective

Perform a non-destructive post-upgrade synchronization and health audit of an already-initialized NGPowers workspace: migrate config schema, refresh CLI/IDE links, verify Git hooks and managed `.gitignore`, inspect worktree/`state.db` health read-only, check polyglot dependencies, detect Living Specification (SDD 2.0) drift, and audit AI-PSLC readiness when enabled.

## Preconditions

- Confirm `.ngpowers/config.yml` exists and parses as valid YAML. If missing, **STOP** and delegate to [ngpowers-bootstrap](../ngpowers-bootstrap/SKILL.md).
- Confirm the `ngpowers` CLI is runnable (`ngpowers --version` or `python -m ngpowers --version`).

## Deterministic Update & Audit Procedure

Keep every audit step read-only by default. **MUST** obtain explicit user confirmation before any destructive cleanup, lockfile mutation, or pipeline change.

### 1. Framework Sync & Config Schema Migration
- Run:
  ```bash
  ngpowers update --dir . --json
  ```
  Append `--check-update` when the user asks to check remote releases via mirror failover.
- Note what `ngpowers update` already refreshes automatically: editable CLI (`--cli` default; pass `--no-cli` to skip), IDE links/rules/skills, managed `.gitignore` block (`# >>> NGPowers managed ignores` covering `.ngpowers/workspaces/`, `.ngpowers/cache/`, `.ngpowers/*.db`, `.ngpowers/*.db-*`, `.ngpowers/telemetry.jsonl`, `.ngpowers/skills/`, `.ngpowers/agents/`, `.ngpowers/rules/`, `.ngpowers/templates/`, `.ngpowers/.installed_manifest.json`), and Git hooks (`pre-commit`, `post-checkout`, `post-merge`).
- If `ngpowers doctor --json` still reports `config_schema_sync` drift, run `ngpowers doctor --fix` to non-destructively backfill missing sections (`profile`, `security`, `git`, `worktrees`, `circuit_breaker`, `governance`, `verify`, `pslc.*`). **MUST NOT** overwrite custom user values.

### 2. Environment, Ephemeral `uvx`, & QA Readiness Audit
- Run:
  ```bash
  ngpowers doctor --json
  ngpowers doctor --qa --json
  ```
- Inspect `agent_actions_required` and key check objects:
  - `framework_root` / `environment_links`: if `ephemeral_uvx` or `broken_links` are flagged, recommend persistent installation (`uv tool install ngpowers && ngpowers update --dir .`).
  - `qa_readiness`: review `unconfirmed_tier_candidates`, `invalid_tier_frameworks`, and `missing_tier_paths` (including UI E2E embedded inside a frontend app). **MUST** verify any mismatch or candidate with the user before editing `verify.testing_tiers`.
  - `security_readiness`, `product_discovery_readiness`, `network_mirror_readiness`, and `telemetry`.

### 3. Read-Only Worktree & `state.db` Diagnostics
- Run:
  ```bash
  ngpowers diagnose --json
  git worktree prune --dry-run --verbose
  ```
- **MUST NOT** run `ngpowers diagnose --fix-all` or `git worktree prune` automatically: without `--force`, `--fix-all` skips dirty/locked Git worktrees (and `ORPHAN_WORKTREE_DIR` when `db_exists: false`), but still deletes clean unlocked orphan worktrees, plain non-Git orphan dirs, and `ORPHAN_DB_RECORD` rows from `state.db` (passing `--force` removes dirty/locked ones).
- Report detected anomalies (`BLOCKING_ERROR`, `ABANDONED_USER`, `DESYNC`) and delegate remediation to [ngpowers-diagnostics](../ngpowers-diagnostics/SKILL.md) or ask for explicit confirmation.

### 4. Security Tooling, Hooks & Skill Integrity Check
- Offer opt-in `ngpowers hooks --with-pre-push` when pre-push skill-security and diff-mutation gating is desired.
- Check installed security scanners via `ngpowers triage-security check-tools` (from `security_readiness`).
- Optionally run read-only baseline scans: `ngpowers security-scan --dir . --json` (use `--diff-only` for changed files) and `ngpowers code-review --json`.
- If framework or custom skills were modified, verify lockfile integrity:
  ```bash
  ngpowers skill-audit --root . --all --verify-lock --scanners native
  ```

### 5. Polyglot Read-Only Dependency Health Audit
Scope strictly to stacks enabled in `profile.stacks` (skip absent stacks):
- **Go:** `go mod verify` and `go mod tidy -diff` (read-only; **MUST NOT** run mutating `go mod tidy` without explicit user approval).
- **Frontend (TS/JS):** `npm audit` (or `pnpm`/`yarn` audit) and `ngpowers triage-frontend --help`.
- **Python:** `uv pip check` (or `uv sync --locked` in locked repos) or `pip check`.
- **Rust / C# / SQL:** use read-only stack checks or `ngpowers triage-rust`, `ngpowers triage-csharp`, `ngpowers triage-db` (and `ngpowers triage-go` for Go).

### 6. Living Specifications (SDD 2.0) Drift Check
- Run read-only drift and validation checks:
  ```bash
  ngpowers detect-drift --full --json
  ngpowers validate-spec
  ```
- Do **NOT** claim `detect-drift` creates or updates specs. If drift or missing specs are found, propose refreshing via `ngpowers reverse-spec` / `ngpowers sync-spec` or delegating to `ngpowers-artifact-reverse-generator` (profile-scoped, when enabled).

### 7. AI-PSLC Hydration & Completeness Audit (`pslc` / `e2e` scopes only)
- Only when `profile.lifecycle_scope` is `pslc` or `e2e` in an initialized workspace:
  ```bash
  ngpowers hydrate
  ngpowers pslc doctor --json
  ```
  *(Note: `ngpowers hydrate` writes Git-as-Code task specs, service passports, and knowledge seeds into `.ngpowers/state.db`.)*
- Use `ngpowers pslc doctor --strict` when gating CI readiness. If gaps are reported, preview first with `ngpowers pslc onboard --dry-run --json`, then offer `ngpowers pslc onboard --apply --json` (or `ngpowers update --dir . --onboard-pslc`) and opt-in Day 1 gate snippets from `templates/ci/`.

## Failure Handling (Fail-Closed)

- Missing `.ngpowers/config.yml` -> **STOP** and delegate to [ngpowers-bootstrap](../ngpowers-bootstrap/SKILL.md).
- Corrupt/invalid YAML in `.ngpowers/config.yml`, locked `.ngpowers/state.db`, non-Git directory, or any CLI command exiting non-zero -> **STOP** on that step, report exact command, exit code, and stderr snippet. **MUST NOT** overwrite user config or report a healthy status on failed checks.
- Offline/unreachable mirrors during `--check-update` -> record the `network_mirror_readiness` warning and continue local checks.

## Scope Boundaries & Delegation

- **MUST NOT** execute destructive cleanups (`diagnose --fix-all`, `worktree remove --force`, `git worktree prune`), mutate lockfiles (`go mod tidy`, `npm install`), overwrite custom `.ngpowers/config.yml` values, or edit production CI/deploy pipelines without explicit user approval.
- Route adjacent requests cleanly:
  - Missing `config.yml` / initial project setup -> [ngpowers-bootstrap](../ngpowers-bootstrap/SKILL.md)
  - First-time install, IDE/preset/scope switching, `reconfigure`, `uninstall` -> [ngpowers-agent-installer](../ngpowers-agent-installer/SKILL.md)
  - Repairing stuck tasks, dirty/orphan worktrees, or `state.db` desync -> [ngpowers-diagnostics](../ngpowers-diagnostics/SKILL.md)
  - Active worktree lifecycle / merging -> `ngpowers-worktrees` (profile-scoped, when enabled)
  - Full adversarial CISO audit or PR diff review -> `ngpowers-security-ciso` / `ngpowers-code-review` (profile-scoped, when enabled)

## Output Contract

- **Verify-before-claim:** Every status MUST come directly from command output captured in the current run.
- Deliver one compact Markdown table (`<= 10` rows):
  `| Component | Status | Evidence / Key Metric | Next Action |`
  where `Status` is one of `OK`, `WARN`, `ERROR`, or `SKIPPED`.
- State the overall verdict (`HEALTHY`, `DEGRADED`, or `BLOCKED`) and list verbatim `agent_actions_required` items from `ngpowers doctor --json` (if any).

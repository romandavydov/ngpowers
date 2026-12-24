---
name: ngpowers-verify
description: '[Phase 4] Run tests, linters, parallel code/QA/CISO review, spec sync, walkthrough.md, and archive task. Triggers: verify, test, lint, проверь, верификация.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Phase 4: Verification, Spec Sync & Archiving

Executes the task-closing pipeline: tests, code review, CISO security audit, `walkthrough.md`, **mandatory spec delta sync** (`service_spec.md`), and task archival after Phase 4 verification passes.

---

## Phase 4 Execution Pipeline

Execute all 6 steps sequentially without skipping:

### Step 1. Prerequisites Check & State Registration
1. Fetch `artifact_dir`:
   ```bash
   ngpowers state get-artifact-dir --task <feature_id>
   ```
2. If unregistered in `state.db`, initialize and register it (or run `set-artifact-dir` if the task row already exists):
   ```bash
   ngpowers state init-task --task <feature_id> --artifact-dir <active_task_path>
   ```
3. Advance phase to 4:
   ```bash
   ngpowers state update-phase --task <feature_id> --phase 4
   ```
4. Verify prior artifacts exist: `purpose.md` (Phase 0), `prd.md` (Phase 1), `task.md` (Phase 2).

---

### Step 2. Parallel Multi-Role Verification (Default-FAIL, Mandatory in `standard`/`strict`)
> [!IMPORTANT]
> **PARALLEL ROLE VERIFICATION (`ngpowers-agent-team` + `ngpowers dispatch`):**
> In non-`solo` profiles, prepare typed briefs (`ngpowers dispatch prepare --task <feature_id> --role <role> --stream verify --json`) and run 3 independent read-only verifiers **in parallel** (starting from Default-FAIL):
> - **`ngpowers-code-reviewer` (`inherit` tier):** Two-Stage Review (Stage 1 Spec Compliance & Delta Scope -> Stage 2 Code Quality, KISS/SOLID, `ngpowers code-review`, `ngpowers detect-spec-drift`).
> - **`ngpowers-qa` (`flash` tier):** tests, `enforce-coverage`, `test-honesty`, `mutate --diff`, traceability.
> - **`ngpowers-security` (`risk_adaptive` tier):** OWASP/secrets (`ngpowers owasp-scan`), `security-surface`, 4-Hunter CISO audit, `[SCN-SEC-*]` check.
> Each verifier MUST record its verdict via `ngpowers dispatch complete --handoff-id <ID> --status <pass|fail|blocked> --summary "..."`.
> `ngpowers flow advance` and `ngpowers validate-verify` **block** when required verify handoffs are missing or failed (bypassed only for `org_mode=solo`, `fast_track`, or explicit `--inline-override --reason "..."`).

1. **Unit/Integration Tests (`ngpowers-qa`):** Run build, linters, and tests across all touched services (`ngpowers triage-go test --with-coverage`, `ngpowers triage-rust lint` / `ngpowers triage-rust test --with-coverage`, `ngpowers triage-csharp test --with-coverage`, `ngpowers triage-python test --with-coverage`, `npm test`, etc.).
2. **Execution Cadence (`L0–L3`):**
   - `L0 (Inner Loop, Phase 3)`: `fast-lint` + unit/component tests for the edited package only (`<15s`).
   - `L1 (PR Gate, Phase 4 default)`: run `ngpowers impact-analyzer --json` to execute affected unit/component suites, `enforce-coverage`, `test-honesty`, `validate-api --diff`, `mutate --diff --min-score 75`, targeted E2E (`ngpowers triage-qa api-e2e --tier pr` / `ngpowers triage-qa playwright --tier pr --grep "<tags>"` when enabled), and `ngpowers qa-verdict --task <feature_id> --write`.
   - `L2 (Integration / Nightly)`: full API E2E, contract checks, `@cuj`, `mutate --check-baseline`, and schema fuzzing.
   - `L3 (Release Gate)`: full regression (`--tier release`) before production deploy (`ngpowers-pslc-change-risk` *(when enabled by profile)*) or when `--tier release` is requested.
3. **Coverage, Honesty & Diff Mutation (`ngpowers-qa`):** Run `ngpowers enforce-coverage`, `ngpowers test-honesty` (diff-first by default; pass `--full` for whole-repo check), `ngpowers validate-api --diff`, `ngpowers mutate --diff --min-score 75`, and aggregate via `ngpowers qa-verdict --task <feature_id> --write`.
4. **Independent Code Review (`ngpowers-code-reviewer`):** Run `ngpowers code-review` and inspect diff for swallowed errors, dead code, `prd.md` scope violations, and architectural drift (`ngpowers detect-spec-drift`, diff-first by default; pass `--full` for whole-component scan).
5. **OWASP & CISO Audit (`ngpowers-security`):** Run `ngpowers owasp-scan --diff-only` / `ngpowers security-surface --diff` (Risk-Adaptive CISO selects `maximum` on auth/crypto/iam/sql/k8s/trading diffs and `balanced`/`minimal` on routine UI/docs diffs) and STRIDE check (Rust: `ngpowers triage-security cargo-audit`; C#/.NET: `ngpowers triage-security dotnet-vuln`; Python: `ngpowers triage-security bandit` / `pip-audit`).

---

### Step 3. MANDATORY Spec Delta Sync (SDD 2.0)
> [!CRITICAL]
> You MUST NOT close Phase 4 or archive the task without syncing local service specs and the Global Master Index. Project docs (`service_spec.md`, `walkthrough.md`) follow `profile.language` (English by default).

Inspect changed code and update:
1. **Local Service Specs (`<service_dir>/service_spec.md`):** add/update modified packages, key files, REST/gRPC endpoints, DTOs, and DB tables with relative links; delete removed entries.
2. **Global Workspace Master Index (`<PROJECT_ROOT>/service_spec.md`):** update the Mermaid C4 diagram, Workspace Component Tree, and single **Last Updated** date (`YYYY-MM-DD`) in-place. MUST NOT append a task changelog inside `service_spec.md`.

---

### Step 4. Generate `walkthrough.md`
1. Write `<artifact_dir>/walkthrough.md` (in `profile.language`, English by default) using [templates/walkthrough.md](../../templates/walkthrough.md) and [ngpowers-doc-craft](../ngpowers-doc-craft/SKILL.md) (verify via `ngpowers check-doc-slop`), covering changed components, test results, and CISO STRIDE assessment.
2. Mark remaining verified Phase 4 items in `task.md` as `[x]`.

---

### Step 5. Verification Quality Gate
> [!IMPORTANT]
> `ngpowers validate-verify` validates task artifacts (`purpose.md`/`prd.md`/`task.md`/`walkthrough.md`), closed `task.md` checkboxes, zero open defects/vulnerabilities in `state.db`, spec drift, `walkthrough.md` anti-slop/size budgets, and required verify handoffs. Uncommitted changes, local merge into `target_branch`, and remote push are enforced by the Pre-Archival Safety Gate during Step 6 (`ngpowers archive --task <feature_id> [--local-merge]`), so commit your changes before Step 6.

```bash
ngpowers validate-verify <feature_id>
```
*(Pass `--inline-override --reason "<why>"` only when IDE subagents are unavailable.)*
Confirm verdict: `SUCCESS: Verification Quality Gate PASSED`.

---

### Step 6. Confirmed Archival & Cleanup
Run archival only after `ngpowers validate-verify` passes and Phase 4 approval is confirmed:
```bash
ngpowers archive --task <feature_id> [--local-merge]
```
In single-repo and polyrepo multi-worktree tasks (`task_worktrees`), `ngpowers archive` runs the Pre-Archival Safety Gate (dirty check, merge into `target_branch`, push to `origin` unless `--local-merge` is passed), cleans up merged worktrees and local feature branches, and marks `task_worktrees.status = 'removed'`.

Then inspect learning signals:
```bash
ngpowers learn-context --task <feature_id> --json
```
If `recommend_learn` is `true`, recommend `/ngpowers-learn` at the end of your reply.

---

## Failure Handling (Fail-Closed) & Scope Boundaries

- **Gate/test/handoff failure (`BLOCKED_HANDOFFS`, non-zero lint/test/security, `validate-verify` fail, Pre-Archival Safety Gate block):** STOP immediately and report the exact failing check and stderr.
- **MUST NOT** mark `task.md` checkboxes `[x]` for unverified checks, fabricate PASS verdicts, or bypass gates without an explicit `--inline-override --reason "<why>"`.
- **MUST NOT** skip independent QA/reviewer/CISO handoffs in non-`solo` profiles, append changelogs inside `service_spec.md`, or archive a task with open defects or vulnerabilities in `state.db`.

## Output Contract

Return a concise Phase 4 summary covering:
- Changed components and `service_spec.md` sync status
- Test, coverage, honesty, diff-mutation, code-review, and CISO verdicts (with handoff IDs)
- `ngpowers validate-verify` verdict
- Archived path (e.g., `docs/archive/YYYY/QX/<feature_id>`) and `/ngpowers-learn` recommendation when `recommend_learn == true`

## Verification Tools Reference

- `ngpowers enforce-coverage` — test coverage gate.
- `ngpowers mutate --diff` — diff mutation testing (assertion strength).
- `ngpowers owasp-scan` — OWASP & secret leak scanner.
- `ngpowers detect-spec-drift` — architectural drift check.
- `ngpowers self-heal-runner --scenario <name> [--framework pytest|gotest|playwright]` — compact failure diagnostics.
- `ngpowers learn-context --task <feature_id>` — extract learning signals from `state.db`.
- `ngpowers archive --task <feature_id> [--local-merge]` — archive artifacts to `docs/archive/YYYY/QX/`.
- `ngpowers-changelog-generator` *(when enabled by profile)* — draft customer-facing release notes / `CHANGELOG.md` (distinct from `ngpowers-git` Phase 4 commit body).
- [references/test-design-playbook.md](references/test-design-playbook.md) — Test Placement (`regression | extend | new | push_down`), pre-code corner-case techniques, and UI state matrix.

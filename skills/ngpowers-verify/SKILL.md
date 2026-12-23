---
name: ngpowers-verify
description: '[Phase 4] Run tests, linters, independent code review, and CISO security audit, sync live service specs, generate walkthrough.md, and archive task. Triggers: verify, test, lint.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Phase 4: Verification, Spec Sync & Auto-Archiving

Executes the full task-closing pipeline: tests, code review, CISO security audit, `walkthrough.md`, **mandatory spec delta sync** (`service_spec.md`), and **auto-archiving**.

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
> In non-`solo` profiles, prepare typed briefs (`ngpowers dispatch prepare --task <feature_id> --role <role> --stream verify --json`) and run 3 independent read-only verifiers **in parallel** with fresh, non-forked contexts (Default-FAIL):
> - **`ngpowers-code-reviewer` (`inherit`):** Two-Stage Review (Spec Compliance & Delta Scope -> Code Quality, `ngpowers code-review`, `ngpowers detect-spec-drift`).
> - **`ngpowers-qa` (`flash`):** tests, `enforce-coverage`, `test-honesty`, `mutate --diff`, traceability.
> - **`ngpowers-security` (`risk_adaptive`):** OWASP/secrets (`ngpowers owasp-scan`), `security-surface`, 4-Hunter CISO audit, `[SCN-SEC-*]`.
> If any verifier role is omitted by the active preset (e.g., `pdlc-discovery`), spawn it dynamically from the `prompt_brief` per `ngpowers-agent-team` (read-only: `EnableWriteTools: false` where applicable). Each verifier MUST run `ngpowers dispatch complete --handoff-id <ID> --status <pass|fail|blocked> --summary "..."`.
> `ngpowers flow advance` and `ngpowers validate-verify` **block** when required handoffs are missing/failed (bypassed only for `org_mode=solo`, `fast_track`, `pdlc_depth: lite` without explicit blocking mode, or `--inline-override --reason "..."`).

1. **Unit/Integration Tests (`ngpowers-qa`):** Run build, linters, and tests across all touched services (`ngpowers triage-go test --with-coverage`, `ngpowers triage-rust lint` / `ngpowers triage-rust test --with-coverage`, `ngpowers triage-csharp test --with-coverage`, `npm test`, etc.).
2. **Automatic Execution Cadence (`L0–L3`, zero extra user prompts):**
   - `L0 (Inner Loop, Phase 3)`: `fast-lint` + unit/component tests for the edited package only (`<15s`).
   - `L1 (PR Gate, Phase 4 default)`: run `ngpowers impact --json` to execute affected unit/component suites, `enforce-coverage`, `test-honesty`, `validate-api --diff`, `mutate --diff --min-score 75`, targeted E2E (`ngpowers triage-qa api-e2e --tier pr` / `ngpowers triage-qa playwright --tier pr --grep "<tags>"` when enabled), and `ngpowers qa-verdict --task <feature_id> --write`.
   - `L2 (Integration / Nightly)`: full API E2E, contract checks, `@cuj`, `mutate --check-baseline`, and schema fuzzing.
   - `L3 (Release Gate)`: full regression (`--tier release`) triggered automatically before production deploy (`ngpowers-pslc-change-risk` *(when enabled by profile)*) or when `--tier release` is requested.
3. **Coverage, Honesty & Diff Mutation (`ngpowers-qa`):** Run `ngpowers enforce-coverage`, `ngpowers test-honesty` (diff-first by default; pass `--full` for whole-repo check), `ngpowers validate-api --diff`, `ngpowers mutate --diff --min-score 75`, and aggregate into a compact handoff via `ngpowers qa-verdict --task <feature_id> --write`.
4. **Independent Code Review (`ngpowers-code-reviewer`):** Run `ngpowers code-review` and inspect diff for swallowed errors, dead code, `prd.md` scope violations, and architectural drift (`ngpowers detect-spec-drift`, diff-first by default; pass `--full` for whole-component scan).
5. **OWASP & CISO Audit (`ngpowers-security`):** Run `ngpowers owasp-scan --diff-only` / `ngpowers security-surface --diff` (Risk-Adaptive CISO selects `maximum` on auth/crypto/iam/sql/k8s/trading diffs and `balanced`/`minimal` on routine UI/docs diffs) and STRIDE check (Rust: `ngpowers triage-security cargo-audit`; C#/.NET: `ngpowers triage-security dotnet-vuln`).

---

### Step 3. MANDATORY Spec Delta Sync (PSDD)

> [!CRITICAL]
> You MUST NOT close Phase 4 or archive the task without syncing local service specs and the Global Master Index! Project docs (`service_spec.md`, `walkthrough.md`) follow `profile.language` (English by default).

Inspect changed code and update:
1. **Local Service Specs (`<service_dir>/service_spec.md`):**
   - For EVERY created/modified service or app (e.g., `services/orders`, `services/auth`, `apps/web`), locate or create `<service_dir>/service_spec.md`.
   - Add added/modified packages, key source files (`main.go`, `handler.go`, `service.go`, `repository.go`), gRPC/REST endpoints, DTOs, and DB tables with clickable `file:///` links, update changed entries in-place, and delete removed ones.
2. **Global Workspace Master Index (`<PROJECT_ROOT>/service_spec.md`):**
   - Update the **Mermaid C4 diagram** of inter-service relations and data flows.
   - Update the **Workspace Component Tree** with clickable links to all service specs.
   - Overwrite the single **Last Updated** date (`YYYY-MM-DD`) in-place; MUST NOT append a task changelog or change history inside `service_spec.md` (Git stores history; `Micro-ADR` stores rationale).

---

### Step 4. Generate `walkthrough.md`
1. **Write `<artifact_dir>/walkthrough.md`** (in `profile.language`, English by default) using [templates/walkthrough.md](../../templates/walkthrough.md) and [ngpowers-doc-craft](../ngpowers-doc-craft/SKILL.md) (verify via `ngpowers check-doc-slop`), covering:
   - Component-by-component list of changes.
   - Test execution results.
   - CISO security assessment (STRIDE).
2. Mark all remaining Phase 4 items in `task.md` as `[x]`.

---

### Step 5. Verification Quality Gate
> [!CRITICAL]
> **NO UNCOMMITTED OR UNPUSHED CHANGES:**
> `ngpowers validate-verify` automatically blocks if any project Git repo has uncommitted files or unpushed commits. Commit and push all changes before running the validator.

Run:
```bash
ngpowers validate-verify <feature_id>
```
*(Pass `--inline-override --reason "<why>"` only when IDE subagents are unavailable.)*
Confirm verdict: `SUCCESS: Verification Quality Gate PASSED`.

---

### Step 6. Auto-Archiving
> [!IMPORTANT]
> The agent MUST execute the archive command itself before finishing `/ngpowers-verify`.

1. Run:
   ```bash
   ngpowers archive --task <feature_id>
   ```
   In single-repo and polyrepo multi-worktree tasks (`task_worktrees`), `archive` runs the Pre-Archival Safety Gate (merge into `target_branch` and push to `origin`) for every active worktree, automatically removes each merged worktree and local feature branch, and marks `task_worktrees.status = 'removed'`.
2. Report the archived path (e.g., `docs/archive/2026/Q3/<feature_id>`) and confirm release completion.
3. **Retrospective Learning Check:** Inspect learning signals:
   ```bash
   ngpowers learn-context --task <feature_id> --json
   ```
   If `recommend_learn` is `true` (phase retries >= 2, defects, vulnerabilities, policy violations, or discarded hypotheses), recommend `/ngpowers-learn` at the end of your reply to persist lessons in rules, skills, or Memory Bank.

---

## Verification Tools Reference

- `ngpowers enforce-coverage` — test coverage gate.
- `ngpowers mutate --diff` — diff mutation testing (assertion strength).
- `ngpowers owasp-scan` — OWASP & secret leak scanner.
- `ngpowers detect-spec-drift` — architectural drift check.
- `ngpowers self-heal-runner <target>` — compact failure diagnostics & auto-fix.
- `ngpowers learn-context --task <feature_id>` — extract learning signals from `state.db` for `/ngpowers-learn`.
- `ngpowers archive --task <feature_id>` — move artifacts to `docs/archive/YYYY/QX/`.
- `ngpowers-changelog-generator` *(when enabled by profile)* — generate release changelog prior to commit.
- [references/test-design-playbook.md](references/test-design-playbook.md) — Test Placement (`regression | extend | new | push_down`), pre-code corner-case techniques, and UI state matrix.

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

### Step 2. Parallel Multi-Role Verification (Tests, Code Review, CISO Audit — run omitted roles inline in lean roster)
> [!IMPORTANT]
> **PARALLEL ROLE VERIFICATION (`ngpowers-agent-team`):**
> For `M/L/XL` tasks, `pdlc_depth: strict`, or when IDE subagents are available, run 3 independent verification contours **in parallel** per [ngpowers-agent-team](../ngpowers-agent-team/SKILL.md) and `.ngpowers/agents/` *(when `agent_roster: lean` omits a specialist role, spawn via `define_subagent` or execute inline)*:
> - **`ngpowers-qa`:** tests, `enforce-coverage`, `test-honesty`, `mutate --diff`.
> - **`ngpowers-code-reviewer`:** Devil's-advocate `git diff` review (`ngpowers code-review`, KISS/SOLID, spec drift).
> - **`ngpowers-security`:** OWASP/secrets (`ngpowers owasp-scan`), STRIDE, dependency audit.
> In `org_mode: solo`, without subagents, or when `agent_roster: lean` omits a specialist profile, execute any unmounted roles sequentially inline with explicit lens switching.

1. **Unit/Integration Tests (`ngpowers-qa`):** Run build, linters, and tests across all touched services (`ngpowers triage-go test`, `ngpowers triage-rust lint` / `ngpowers triage-rust test`, `ngpowers triage-csharp test`, `npm test`, etc.).
2. **Coverage, Honesty & Diff Mutation (`ngpowers-qa`):** Run `ngpowers enforce-coverage`, `ngpowers test-honesty` (diff-first by default; pass `--full` for whole-repo check), and `ngpowers mutate --diff --min-score 75`.
3. **Independent Code Review (`ngpowers-code-reviewer`):** Run `ngpowers code-review` and inspect diff for swallowed errors, dead code, `prd.md` scope violations, and architectural drift (`ngpowers detect-spec-drift`, diff-first by default; pass `--full` for whole-component scan).
4. **OWASP & CISO Audit (`ngpowers-security`):** Run `ngpowers owasp-scan --diff-only` / `ngpowers security-surface --diff` (Risk-Adaptive CISO selects `maximum` on auth/crypto/iam/sql/k8s/trading diffs and `balanced`/`minimal` on routine UI/docs diffs) and STRIDE check (Rust: `ngpowers triage-security cargo-audit`; C#/.NET: `ngpowers triage-security dotnet-vuln`).

---

### Step 3. MANDATORY Spec Delta Sync (PSDD)

> [!CRITICAL]
> You MUST NOT close Phase 4 or archive the task without syncing local service specs and the Global Master Index! Project docs (`service_spec.md`, `walkthrough.md`) MUST be written in Russian.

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
1. Write `<artifact_dir>/walkthrough.md` (in Russian) using [templates/walkthrough.md](../../templates/walkthrough.md) and [ngpowers-doc-craft](../ngpowers-doc-craft/SKILL.md) (verify via `ngpowers check-doc-slop`), covering:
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

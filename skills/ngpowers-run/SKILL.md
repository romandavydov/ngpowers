---
name: ngpowers-run
description: 'Execute task or epic via leanest flow (epic-slice/lite/full-sdd/fast-track) with DAG ready-queue, dispatch handoffs, and Task Refinery. Triggers: run task, run epic, выполни задачу, выполни эпик.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
optional_roles:
  - ngpowers-backend-dev
  - ngpowers-frontend-dev
  - ngpowers-qa
  - ngpowers-code-reviewer
  - ngpowers-security
---

# Unified End-to-End Task & Epic DAG Runner

Drives any single task or decomposed epic through the leanest declarative YAML flow (`epic-slice`, `lite`, `full-sdd`, `fast-track`) under **Delegation-by-Default**: the lead agent acts as a **Thin Orchestrator** (`ngpowers flow` + `ngpowers dispatch`), while research, coding streams, and Phase 4 verification execute in isolated subagents.

---

## 1. Mode Detection & Pre-Flight Reality Check (Run First)

### Mode A — Epic / Continuous DAG Execution (`--epic`)
1. Run deterministic pre-flight and Continuous DAG planning:
   ```bash
   ngpowers run-preflight --epic <EPIC-ID> [--wave <N>] --json
   ```
2. Inspect `ready_queue` (cross-wave unblocked tasks free of file/shared-lock conflicts), `dispatch_slots_available` (respects `circuit_breaker.max_parallel_dev_subagents`, default `5`), `lockstep_links` (`--link-task`), and `preflight_status`.
3. Enforce the **Reality-Check Gate** below, activate ready tasks via `ngpowers activate-subtask`, and launch up to `dispatch_slots_available` parallel subagents (1 isolated subagent per task, or parallel `--stream` worktrees when a task splits across stacks). As each slot finishes, run `ngpowers run-preflight --epic <EPIC-ID> --json` and pull the next task from `ready_queue`.

### Mode B — Single Task Execution (`--task`)
1. **Micro edit (`<= 50` LOC, 1–2 files, non-security-critical):**
   - Run `ngpowers fast-track --action start --desc "<desc>" --file <file> --task FAST-<N>`, apply edit (or delegate to a `flash` worker if multi-file context is needed), and close via `ngpowers fast-track --action close --task FAST-<N>`.
2. **Epic subtask spec exists (`docs/epics/*/tasks/<TASK-ID>*.md`):**
   - Run `ngpowers run-preflight --task <TASK-ID> --json`, pass the Reality-Check Gate, activate (`ngpowers activate-subtask --task <TASK-ID> --json`), and start `epic-slice` flow:
     ```bash
     ngpowers flow start --flow epic-slice --task <TASK-ID> --json
     ```
3. **Existing `state.db` row or standalone task (`S` / `M` / `L`):**
   - **Small feature (`<= 300` LOC, 1 PR):** `ngpowers flow start --flow lite --task <TASK-ID> --json`.
   - **Complex feature (`> 300` LOC or cross-stack/security-critical):** `ngpowers flow start --flow full-sdd --task <TASK-ID> --json` (starts with parallel read-only `research` on `flash`, then `purpose.md` -> `prd.md` contract freeze -> `human_gate` approval -> `task.md` streams).

### Mandatory Reality-Check Gate (Before Phase 3)
- `preflight_status == "needs_spec_sync"`: **STOP before coding**. Inspect post-spec git commits and missing paths, and confirm a concise diff to `source_spec` / `epic_decomposition.md`.
- `preflight_status == "blocked_dependencies"`: report `unmet_deps` or confirm lockstep `--link-task`.
- `preflight_status == "ready"`: proceed to **Step 2**.

---

## 2. Flow-Driven Implementation & Task Refinery (`ngpowers-coder` when enabled in delivery scope)

1. Inspect the current flow node and required dispatches:
   ```bash
   ngpowers flow next --task <TASK-ID> --json
   ```
2. **Delegation-by-Default (`1 task = minimum 1 isolated subagent`):**
   - **Single-stream `S` task:** spawn 1 worktree (`ngpowers worktree spawn feat/<task> --task-id <TASK-ID>`), run `ngpowers dispatch prepare --task <TASK-ID> --role <role> --run <RUN-ID> --node <NODE-ID> --json`, and launch 1 isolated subagent with `prompt_brief`.
   - **Multi-stream `M/L/XL` or cross-stack task (after contract freeze):** spawn isolated `--stream` worktrees (`backend`, `frontend`, `tests` Red-TDD), prepare a typed brief per stream (`ngpowers dispatch prepare ... --stream <stream>`), and launch all stream subagents **in parallel** (up to `5` per component/repo).
   - **NEVER** poll in a loop while subagents run; wait for reactive wakeup.
   - If any dev subagent completes with `NEEDS_CONTRACT_CHANGE`, pause sibling streams, update the frozen contract with user/spec alignment, and re-dispatch impacted streams.
3. **Task Refinery (`merge-streams`) & Green Run:**
   - For multi-stream tasks, merge stream worktrees cleanly into `feat/<task_id>` via:
     ```bash
     ngpowers worktree merge-streams --task <TASK-ID> --json
     ```
   - Advance the flow (`ngpowers flow advance --task <TASK-ID> --summary "..." --json`) and verify Red-TDD + unit tests pass on the integrated branch.

---

## 3. Parallel Verification & Archival (`ngpowers-verify` when enabled in delivery scope)

1. At `verify_parallel`, run `ngpowers flow next --task <TASK-ID> --json` and dispatch **3 independent read-only verifiers in parallel** with fresh, non-forked contexts via `ngpowers dispatch prepare --task <TASK-ID> --role <role> --stream verify --run <RUN-ID> --node verify_parallel --json`:
   - `ngpowers-code-reviewer` (`inherit` tier): Two-Stage Review (Stage 1 Spec Compliance + Stage 2 Code Quality & Spec Sync).
   - `ngpowers-qa` (`flash` tier): test suites, `enforce-coverage`, `test-honesty`, `mutate --diff`.
   - `ngpowers-security` (`risk_adaptive` tier): OWASP/CISO audit & `[SCN-SEC-*]` verification.
   *(If the active preset/`lean` roster omits any verifier role — e.g., `pdlc-discovery` — use Tier 2 dynamic spawn from `prompt_brief` per `ngpowers-agent-team`, with `EnableWriteTools: false` where applicable.)*
2. Each verifier records its result via `ngpowers dispatch complete --handoff-id <ID> --status <pass|fail> --summary "..."`.
3. `ngpowers flow advance` and `ngpowers validate-verify` **block** (`BLOCKED_HANDOFFS`) if any verifier handoff is missing or failed (bypassed only for `org_mode=solo`, `fast_track`, `pdlc_depth: lite` without explicit blocking mode, or explicit `--inline-override --reason "..."`).
4. Write concise `walkthrough.md` (`<= 8 KB`), sync `<service>/service_spec.md` (`flash` worker or inline), run `ngpowers validate-verify --task <TASK-ID>`, close via `ngpowers archive --task <TASK-ID>`, or merge multi-task waves via `ngpowers worktree merge-wave --tasks <ID1>,<ID2>`.

---

## Guardrails & Edge Cases

- **Never skip pre-flight on epic slices:** Always check `run-preflight` before activating or spawning worktrees.
- **No inline coding in non-`solo` mode:** Except `fast-track` micro edits (`<= 50` LOC) or explicit `--inline-override --reason`, never write Phase 3 source code or self-verify in the orchestrator's own context.
- **No direct `master` edits:** On `worktree spawn` failure, diagnose with `ngpowers worktree list` instead of falling back to the main working tree.

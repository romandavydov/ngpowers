---
name: ngpowers-run
description: 'Execute task or epic wave via leanest track (epic_slice/lite/full) with pre-flight drift checks and parallel batches. Triggers: run task, run epic, execute wave, выполни задачу, выполни эпик.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Unified End-to-End Task & Epic Wave Runner

Routes a single task or an entire decomposed epic wave through the leanest valid SDLC track without spec duplication, performing a mandatory reality check before coding.

## 1. Mode Detection & Pre-Flight Reality Check (Run First)

### Mode A — Epic / Wave Execution (`--epic`)
1. Run deterministic pre-flight and wave planning:
   ```bash
   ngpowers run-preflight --epic <EPIC-ID> [--wave <N>] --json
   ```
2. Inspect `selected_wave`, `parallel_batches` (respects `circuit_breaker.max_parallel_dev_subagents`, default `3`, zero component/file overlap), `lockstep_links` (`--link-task`), and each task's `preflight_status`.
3. Enforce the **Reality-Check Gate** below before activating or spawning worktrees.

### Mode B — Single Task Execution (`--task`)
1. **Epic subtask spec exists** (`docs/epics/*/tasks/<TASK-ID>*.md`):
   - Run `ngpowers run-preflight --task <TASK-ID> --json` first to verify freshness and dependencies.
   - Pass the Reality-Check Gate, then activate with zero duplication (`track=epic_slice`; **MUST NOT** create `purpose.md` or `prd.md`):
     ```bash
     ngpowers activate-subtask --task <TASK-ID> --json
     ```
2. **Existing `state.db` row** (`ngpowers state get-status --task <TASK-ID>`):
   - `track == "lite"`: ensure concise `task.md`, run `ngpowers validate-plan --task <TASK-ID>`, proceed to **Step 2**.
   - `track == "epic_slice"`: skip Phases 0–2 and proceed to **Step 2**.
3. **New standalone task** (no epic spec, no `state.db` row):
   - **Micro edit (`<= 50` LOC, 1–2 files):** `ngpowers fast-track --action start ...` and close via `--action close`.
   - **Small feature (`<= 300` LOC, 1 PR):** `track=lite` (`purpose.md` + `task.md`, no `prd.md`).
   - **Complex feature (`> 300` LOC or cross-stack/security-critical):** run Phases 0 -> 1 -> 2 within `documentation.size_budgets` (`purpose <= 8 KB`, `prd <= 18 KB`, `task <= 8 KB`), pausing for human approval if `governance.require_human_spec_approval` is `true`.

### Mandatory Reality-Check Gate (Before Phase 3)
- `preflight_status == "needs_spec_sync"` (`missing_files` or `touched_spec_files_commits` non-empty): **STOP before coding**. Inspect post-spec git commits and missing paths, verify whether parts of the slice are already implemented or contracts shifted, and propose a concise diff to `source_spec` / `epic_decomposition.md` for user confirmation.
- `preflight_status == "blocked_dependencies"`: report `unmet_deps` and either execute the upstream wave first or confirm lockstep `--link-task`.
- `preflight_status == "ready"`: activate (`ngpowers activate-subtask --epic <EPIC-ID> --wave <N> --json` or `--task <TASK-ID>`) and proceed to **Step 2**.

---

## 2. Implementation (`ngpowers-coder` when enabled in delivery scope — Parallel Waves & Lockstep)

1. For each batch in `parallel_batches`:
   - Spawn isolated worktree(s) per disjoint task (strictly `<= circuit_breaker.max_parallel_dev_subagents`, default `3`):
     ```bash
     ngpowers state update-phase --task <TASK-ID> --phase 3
     ngpowers worktree spawn <branch> --task-id <TASK-ID> --repo-dir <component_path> [--link-task <comp>=<dep>]
     ```
   - Launch one subagent per disjoint task in the batch; **never** poll in a loop while subagents run.
2. Implement `task.md` strictly within `Delta Specs` (`source_spec` or `prd.md`), run `ngpowers validate-coder --task <TASK-ID>`, and commit worktree changes.
3. For multi-task or lockstep batches, integrate cleanly via `ngpowers worktree merge-wave --tasks <ID1>,<ID2>`.

---

## 3. Verification & Archival (`ngpowers-verify` when enabled in delivery scope)

1. Run `ngpowers state update-phase --task <TASK-ID> --phase 4`.
2. Execute verification per `ngpowers-verify` (`ngpowers-qa`, `ngpowers-code-reviewer`, `ngpowers-security` when mounted; otherwise via `define_subagent` or inline lenses).
3. Write concise `walkthrough.md` (`<= 8 KB`), sync `<service>/service_spec.md`, run `ngpowers validate-verify --task <TASK-ID>`, and close via `ngpowers archive --task <TASK-ID>`.

---

## Guardrails & Edge Cases

- **Never skip pre-flight on epic slices:** Do not assume Wave N+1 specs remain valid after earlier waves or hotfixes merged; always check `run-preflight` first.
- **Missing epic spec on `epic_slice`:** `validate-plan`, `validate-coder`, and `validate-verify` block automatically; restore or fix `source_spec` before continuing.
- **Scope expansion or drift:** If implementation requires files undeclared in `source_spec` / `prd.md`, stop and confirm the delta update with the user before editing.
- **No direct `master` edits:** On `worktree spawn` failure or missing `.git`, diagnose with `ngpowers worktree list` instead of falling back to the main working tree.

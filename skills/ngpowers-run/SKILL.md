---
name: ngpowers-run
description: 'Execute an SDLC task end-to-end via the leanest valid track (epic_slice, lite, or full) without duplicating specs. Triggers: ngpowers-run, run task, execute slice, "выполни задачу".'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Unified End-to-End Task Runner

Routes a task through the leanest valid SDLC track without redundant document rewriting or manual multi-prompt chaining.

## 1. Track Detection (Run First)

1. **Check for an existing epic subtask spec** (`docs/epics/*/tasks/<TASK-ID>*.md`):
   - If found, activate it directly as `track=epic_slice`:
     ```bash
     ngpowers activate-subtask --task <TASK-ID> --json
     ```
   - **MUST NOT** create `purpose.md` or `prd.md` — `source_spec` is already the Single Source of Truth.
   - Proceed directly to **Step 2 (Implementation)** using `docs/active/<TASK-ID>_*/task.md` and `source_spec`.
2. **Check existing `state.db` track** via `ngpowers state get-status --task <TASK-ID>`:
   - If `track == "lite"` (e.g. `XS`/`S` backlog items or `pdlc_depth: lite`): skip `prd.md`, ensure lean `task.md` exists, validate with `ngpowers validate-plan --task <TASK-ID>`, then proceed to **Step 2**.
   - If `track == "epic_slice"`: skip Phases 0–2 and proceed directly to **Step 2**.
3. **New standalone task (no epic spec, no `state.db` row):**
   - **Micro edit (`<= 50` LOC, 1–2 files):** run `ngpowers fast-track --action start ...` and close via `--action close`.
   - **Small standalone feature (`<= 300` LOC, 1 PR):** initialize with `track=lite` (concise `purpose.md` + `task.md`, no `prd.md`), then run **Steps 2–3**.
   - **Complex standalone feature (`> 300` LOC or cross-stack/security-critical):** run Phases 0 -> 1 -> 2 (`ngpowers-purpose` -> `ngpowers-design` -> `ngpowers-plan`) strictly within `documentation.size_budgets` (`purpose <= 8 KB`, `prd <= 18 KB`, `task <= 8 KB`), then pause for human spec approval if `governance.require_human_spec_approval` is `true` before **Step 2**.

---

## 2. Implementation (`ngpowers-coder`)

1. Advance phase and spawn isolated worktree(s):
   ```bash
   ngpowers state update-phase --task <TASK-ID> --phase 3
   ngpowers worktree spawn <branch> --task-id <TASK-ID> --repo-dir <target_service_path>
   ```
2. Implement `task.md` items inside the worktree strictly within `Delta Specs` scope (`source_spec` for `epic_slice`, `prd.md` for `full`).
3. Run `ngpowers validate-coder --task <TASK-ID>` and commit worktree changes.

---

## 3. Verification & Archival (`ngpowers-verify`)

1. Run `ngpowers state update-phase --task <TASK-ID> --phase 4`.
2. Execute parallel or sequential verification per `ngpowers-verify` (`ngpowers-qa`, `ngpowers-code-reviewer`, `ngpowers-security`).
3. Write concise `walkthrough.md` (`<= 8 KB`), sync `<service>/service_spec.md`, run `ngpowers validate-verify --task <TASK-ID>`, and close via `ngpowers archive --task <TASK-ID>`.

---

## Guardrails & Edge Cases

- **Missing epic spec on `epic_slice`:** `validate-plan`, `validate-coder`, and `validate-verify` block automatically; restore or fix `source_spec` before continuing.
- **Ambiguity or scope expansion:** If implementation requires files undeclared in `source_spec` / `prd.md`, stop and confirm the delta update with the user before editing.
- **No direct `master` edits:** On `worktree spawn` failure or missing `.git`, diagnose with `ngpowers worktree list` instead of falling back to the main working tree.

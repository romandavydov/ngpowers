---
name: ngpowers-plan
description: '[Phase 2] Create a step-by-step technical implementation plan and checklist in task.md with parallel subagent markers and rollback plan. Triggers: plan, task list, "составь план", "чек-лист задач".'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Phase 2: Technical Implementation Plan (`task.md`)

Produces a step-by-step implementation checklist in `task.md` (language follows `profile.language` — English by default).

## Phase 2 Pipeline

1. **Phases 0 & 1 Prerequisites Check:**
   - Retrieve `artifact_dir` from `state.db`:
     ```bash
     ngpowers state get-artifact-dir --task <feature_id>
     ```
   - For `track=epic_slice`, activate via `ngpowers activate-subtask --task <feature_id>` (creates slim `task.md` referencing `source_spec` without `purpose.md`/`prd.md`). For `track=lite`, `prd.md` is skipped. For `track=full`, verify `purpose.md` and `prd.md` exist in `<project_root>/<artifact_dir>/`.

2. **Update State & Memory Bank:**
   ```bash
   ngpowers state update-phase --task <feature_id> --phase 2
   ngpowers memory-bank update --task <feature_id> --focus "Planning & task decomposition" --phase 2
   ```

3. **Refactor Blast-Radius Analysis:**
   - If refactoring existing functions/types, map all call sites first:
     ```bash
     ngpowers check-refactor-impact --symbol <SymbolName>
     ```
.

4. **Generate `task.md` Checklist & Execution Streams (in `profile.language` — English by default):**
   - Use [templates/task.md](../../templates/task.md).
   - For Phase 3 subtasks, MUST specify **exact target files and symbols** (e.g., `internal/transport/http/user_handler.go:GetUserProfile`).
   - Group Phase 3 items into explicit **Execution Streams** (profile-scoped — if omitted by `lean` roster, use dynamic subagent spawn, e.g., `define_subagent` in Antigravity, from the dispatch brief) with disjoint file ownership:
     - `Stream A [ngpowers-backend-dev | --stream backend]`: backend/SQL files *(when enabled in profile or via dynamic spawn / `define_subagent`)*.
     - `Stream B [ngpowers-frontend-dev | --stream frontend]`: frontend UI/state/API files *(when enabled in profile or via dynamic spawn / `define_subagent`)*.
     - `Stream C [ngpowers-qa | --stream tests | Red-TDD]`: for `M/L/XL` and cross-stack tasks once contracts are frozen, contract/integration/Playwright E2E/`[SCN-SEC-*]` test files *(when enabled in profile or via dynamic spawn / `define_subagent`)*.
   - Tag parallelizable items with `[Parallel Subagent]` and target role from [ngpowers-agent-team](../ngpowers-agent-team/SKILL.md) (if an optional role is absent from the `lean` roster, launch via dynamic subagent spawn — e.g., `define_subagent` in Antigravity — rather than falling back to inline execution).
   - Include Rollback strategy, affected services list, and Phase 4 test commands.
   - Save as `<project_root>/<artifact_dir>/task.md`.

5. **Quality Gate:**
   - Follow [ngpowers-doc-craft](../ngpowers-doc-craft/SKILL.md) (crisp task phrasing in the configured `profile.language`; check via `ngpowers check-doc-slop --file <artifact_dir>/task.md`).
   - Validate plan structure and file paths:
     ```bash
     ngpowers validate-plan --file <artifact_dir>/task.md
     ```
   - Fix all validation issues before closing Phase 2.

---

## Git Workflow & Commit Enforcement

- `task.md` is enforced by the `ngpowers pre-commit-gate` hook, which blocks commits for incomplete phase tasks.
- Follow branching rules in [ngpowers-git](../ngpowers-git/SKILL.md).

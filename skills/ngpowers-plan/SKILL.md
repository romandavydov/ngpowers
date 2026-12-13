---
name: ngpowers-plan
description: '[Phase 2] Create a step-by-step technical implementation plan and checklist in task.md with parallel subagent markers and rollback plan. Triggers: plan, task list, "составь план", "чек-лист задач".'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Phase 2: Technical Implementation Plan (`task.md`)

Produces a step-by-step implementation checklist in `task.md` (written in Russian).

## Phase 2 Pipeline

1. **Phases 0 & 1 Prerequisites Check:**
   - Retrieve `artifact_dir` from `state.db`:
     ```bash
     ngpowers state get-artifact-dir --task <feature_id>
     ```
   - Verify `purpose.md` (Phase 0) and `prd.md` (Phase 1) exist and are complete in `<project_root>/<artifact_dir>/`.
   - If incomplete, direct execution of [ngpowers-purpose](file:///.ngpowers/skills/ngpowers-purpose/SKILL.md) or [ngpowers-design](file:///.ngpowers/skills/ngpowers-design/SKILL.md) first.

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
     *(or MCP: `ngpowers_review(action="refactor_impact")`)*.

4. **Generate `task.md` Checklist (in Russian):**
   - Use [templates/task.md](file:///.ngpowers/templates/task.md).
   - For Phase 3 subtasks, MUST specify **exact target files and symbols** (e.g., `internal/transport/http/user_handler.go:GetUserProfile`).
   - Tag independent parallelizable items with `[Parallel Subagent]` and target role from [ngpowers-agent-team](file:///.ngpowers/skills/ngpowers-agent-team/SKILL.md) / `.ngpowers/agents/ngpowers-*.md` (e.g., `- [ ] [Parallel Subagent][ngpowers-frontend-dev] Разработать UI-компонент...`, `- [ ] [Parallel Subagent][ngpowers-backend-dev] Реализовать REST-хэндлер...`) so Phase 3 executes without file conflicts.
   - Include Rollback strategy, affected services list, and Phase 4 test commands.
   - Save as `<project_root>/<artifact_dir>/task.md`.

5. **Quality Gate:**
   - Follow [ngpowers-doc-craft](file:///.ngpowers/skills/ngpowers-doc-craft/SKILL.md) (crisp Russian task phrasing; check via `ngpowers check-doc-slop --file <artifact_dir>/task.md`).
   - Validate plan structure and file paths:
     ```bash
     ngpowers validate-plan --file <artifact_dir>/task.md
     ```
   - Fix all validation issues before closing Phase 2.

---

## Git Workflow & Commit Enforcement

- `task.md` is enforced by [scripts/pre_commit_gate.py](file:///.ngpowers/scripts/pre_commit_gate.py), which blocks commits for incomplete phase tasks.
- Follow branching rules in [ngpowers-git](file:///.ngpowers/skills/ngpowers-git/SKILL.md).

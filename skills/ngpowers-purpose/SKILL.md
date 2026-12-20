---
name: ngpowers-purpose
description: '[Phase 0] Define business goals, feature concept, and acceptance criteria in purpose.md without writing code. Triggers: purpose, business purpose, "сформулируй цель", "зачем это нужно".'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Phase 0: Business Purpose & Concept

Formulates business goals, feature concept, and acceptance criteria in `purpose.md` (language follows `profile.language` — English by default). MUST NOT generate source code.

## Task Identifier (`feature_id`) Requirements

- **Epic-Slice Shortcut:** If `docs/epics/*/tasks/<feature_id>*.md` already exists, **STOP** — do NOT rewrite `purpose.md` or `prd.md`. Activate directly via `ngpowers activate-subtask --task <feature_id>` (or `/ngpowers-run <feature_id>`) to create a slim `epic_slice` `task.md` and jump to Phase 3.
- A `feature_id` is **mandatory** for commits, artifact directory naming, and SDLC tracking.
- If the user provides an external tracker key (Jira, Redmine, YouTrack, GitHub Issues, etc.), use it (e.g., `PROJ-543`, `GH-12`).
- If **no ticket key** is given:
  - Compute the next free local ID (automatically avoids IDs in `state.db`, `<active_dir>/`, `<epics_dir>/`, and `<archive_dir>/`; pass `--claim` during parallel runs):
    ```bash
    ngpowers state get-next-task-id
    ```
  - Use the returned `TASK-<N>` (present to the user for confirmation).

---

## Phase 0 Pipeline

1. **Analyze Request & Context:**
   - Extract the core problem statement from the prompt.
   - If a GitHub Issue key is provided, inspect it via `gh issue view <issue_id>`.
2. **Clarification Interview (Grill-Me Protocol):**
   - Select relevant prompts from [references/discovery_catalog.yml](references/discovery_catalog.yml) (product, platform, ops).
   - If business goals, target audience, or user stories are under-specified, you **MUST activate `ngpowers-grill-me`** *(when enabled by profile)* or `ask_question` to interview the user in their language.
3. **Resolve `artifact_dir`:**
   - Read `<active_dir>` from `.ngpowers/config.yml` (`documentation.active_dir` or `load_config.get_docs_path("active")`; default `docs/active`).
   - Generate an English `short_description` (3–5 words, `snake_case`).
   - Assemble `<active_dir>/<feature_id>_<short_description>/` relative to project root.
4. **Register Task in `state.db`:**
   ```bash
   ngpowers state init-task --task <feature_id> --artifact-dir <artifact_dir>
   ngpowers state update-phase --task <feature_id> --phase 0
   ```
   *(Note: `init-task` is idempotent and defaults `--branch` to `git.target_branch` when omitted; run `ngpowers state set-artifact-dir --task <feature_id> --dir <artifact_dir>` if updating the artifact directory of an already-initialized task.)*
5. **Generate `purpose.md` (in `profile.language` — English by default):**
   - Create `<project_root>/<artifact_dir>/` if missing.
   - Follow [templates/purpose.md](../../templates/purpose.md).
   - **MUST NOT** leave raw template placeholders (`[user role]`, `[action]`, `[outcome]`, `[Feature ID / Feature Name]`, `[роль пользователя]`, `[действие]`, `[результат]`, `[Название фичи]`). Populate every section with concrete content.
   - MUST complete section **5. Business Acceptance Criteria / Definition of Done** (or its localized equivalent in the active template pack).
6. **Quality Gate:**
   - Follow [ngpowers-doc-craft](../ngpowers-doc-craft/SKILL.md) (no AI clichés, filler, or unmeasured claims; verify via `ngpowers check-doc-slop --file <artifact_dir>/purpose.md`).
   - Validate the generated artifact:
     ```bash
     ngpowers validate-purpose --file <artifact_dir>/purpose.md
     ```
   - Fix all validation errors before closing Phase 0.

---

## Artifact Template

Reference template: [templates/purpose.md](../../templates/purpose.md).

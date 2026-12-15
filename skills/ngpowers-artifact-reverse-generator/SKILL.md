---
name: ngpowers-artifact-reverse-generator
description: 'Reverse-document existing code, Git diffs, or tracker tickets into SDLC artifacts (purpose.md, prd.md, task.md, walkthrough.md, service_spec.md). Triggers: reverse sdd, generate prd from code.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Artifact Reverse Generator (Reverse SDD)

Retrospectively reconstruct NGPowers SDLC artifacts (`purpose.md`, `prd.md`, `task.md`, `walkthrough.md`, `service_spec.md`) from existing code/diffs or bootstrap draft specs from a Jira/tracker ticket.

## When to Use

- User asks to reverse-document current changes or legacy code.
- User supplies a Jira/tracker ticket and asks to scaffold SDLC specs.
- Legacy modifications must be brought under NGPowers phase gates.

## Workflow A: Git Diff to Specifications

### 1. Extract Diff
```bash
# Staged changes
git diff --cached

# Branch diff against target branch
git diff origin/master
```

### 2. Analyze Code Changes
Identify:
- **Database changes:** New tables, column modifications, indexes.
- **API changes:** JSON payload fields, gRPC/Protobuf definitions, event topics.
- **FSM logic:** State transitions in domain models or handlers.
- **Touched paths:** Affected modules and services.

### 3. Generate & Register SDLC Artifacts
- Resolve `feature_id` from the Git branch or run `ngpowers state get-next-task-id`, compute `<active_dir>/<feature_id>_<short_description>/`, and initialize/register it in `state.db`:
  ```bash
  ngpowers state init-task --task <feature_id> --artifact-dir <artifact_dir>
  ```
  *(If the task already exists in `tasks` and you need to update its folder, run `ngpowers state set-artifact-dir --task <feature_id> --dir <artifact_dir>`.)*
- Populate artifacts (or run `ngpowers reverse-spec --dir <path>`):
  - **`purpose.md`**: Derive business goals and user impact from modified UI/API handlers.
  - **`prd.md`**: Document actual DB schemas, API contracts, FSM diagrams, and security controls implemented in code.
  - **`task.md`**: Record scope, new dependencies, rollback strategy, and mark completed items `[x]`.
  - **`walkthrough.md`**: Summarize verification and test evidence proving the diff works.
  - **`service_spec.md`**: Record new dependencies, build commands, and topology in `<service_path>/service_spec.md`; sync file trees via `ngpowers sync-spec --service <service_path>`.

### 4. Validate Reconstructed Artifacts
```bash
ngpowers validate-purpose --file <artifact_dir>/purpose.md
ngpowers validate-prd --file <artifact_dir>/prd.md
ngpowers validate-plan --file <artifact_dir>/task.md
ngpowers check-doc-slop --dir <artifact_dir>
```

## Workflow B: Tracker Ticket to Specifications

### 1. Parse Ticket Description
Extract:
- Business goals and user stories (Who, What, Why).
- Acceptance Criteria.
- Referenced databases, backend endpoints, or frontend UI mockups.

### 2. Draft Initial Specs
1. Populate **`purpose.md`** from business goals and user stories.
2. Draft technical specs in **`prd.md`** from Acceptance Criteria, highlighting DB schemas and API contracts for user review.
3. Prepare **`task.md`** with unchecked `[ ]` items for execution by `/coder`.

## Guardrails & Failure Handling
- **Evidence-only rule:** MUST NOT fabricate API endpoints, database schemas, or Acceptance Criteria absent from the inspected diff or tracker ticket.
- **Empty / Incomplete Input:** If `git diff` is empty or the ticket lacks clear Acceptance Criteria, stop and ask clarifying questions via `ngpowers-grill-me` *(or `ask_question` when omitted by profile)* before generating artifacts.

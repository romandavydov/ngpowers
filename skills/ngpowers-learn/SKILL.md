---
name: ngpowers-learn
description: 'Retrospective self-learning workflow: analyze corrections, failures, and state.db signals to persist reusable lessons via HITL proposals. Triggers: learn, retrospective, save rule.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Retrospective Self-Learning (`/ngpowers-learn`)

Extract reusable lessons from the current session and `.ngpowers/state.db` telemetry, then persist them into the exact target NGPowers layer through a mandatory Proposal-First (HITL) workflow.

## Step 1. Gather Signals & Identify Root Cause

1. Fetch objective task signals from `state.db` and inspect instruction line budgets:
   ```bash
   ngpowers learn-context --task <task_id>
   ngpowers context-audit --json
   ```
   *(If `task_id` is omitted, defaults to the latest task; MCP equivalent: `ngpowers_memory(action="learn_context")`. Run `ngpowers hygiene` when oversized logs or empty stale worktrees need cleanup.)*
2. Review recent user messages:
   - Explicit corrections and prohibitions ("no", "do it differently", "we don't do that here", "that failed").
   - Delta between failed attempts (`phase_attempts`, `defects`, `hypotheses`) and the working solution.
3. Isolate the **Root Cause** and scope (global, stack-specific, or project-specific).
4. **Necessity check:** If no new reusable knowledge or constraint exists, inform the user honestly and exit without edits.

## Step 2. Classify Into One of 4 NGPowers Layers

Choose **one** target layer:

| Layer | Target Path | When to Choose |
| :--- | :--- | :--- |
| **1. IDE Rule** | `AGENTS.md`, `GEMINI.md`, `CLAUDE.md`, `.cursor/rules/ngpowers.mdc` | Universal invariants, constraints, prohibitions, style/output rules |
| **2. Skill** | `skills/<name>/SKILL.md` (+ `references/` / `scripts/`) | Repeatable multi-step workflow, CLI command chain, complex flags, checklist |
| **3. Memory Bank / Micro-ADR** | `.ngpowers/memory_bank/systemPatterns.md`, `decisions.md` (`ngpowers memory-bank` / `task-lifecycle record-adr`) | Repo-specific pitfalls, project quirks, architectural trade-offs |
| **4. Living Spec / Runbook** | `service_spec.md`, `*.delta.md`, `runbooks/*.yml` | Missing service contract detail, DB invariant, or operational runbook step |

## Step 3. Update vs Create & Enforce Line Budgets

- **Prefer updating** an existing rule/skill when it was already in scope but outdated, broken, or missing an edge case.
- **Create a new file** only for a distinct domain or when splitting an oversized file (scaffold skill via `ngpowers init-skill <name> --path skills`).
- **Line-budget guard:** If `learn-context` flags the target file as `NEAR BUDGET` (`>= 160` lines for rules, `> 180` lines for `SKILL.md`), MUST NOT append blindly — propose condensing existing text or extracting details into `references/` or a scoped rule.

## Step 4. Mandatory Proposal-First (HITL)

> [!CRITICAL]
> MUST NOT silently modify rules, skills, specs, or Memory Bank before explicit user approval.

1. Draft a concise proposal using `references/proposal_template.md` (root cause, target layer, action `Update/Create/Condense & Split`, exact diff).
2. Request explicit user confirmation and wait for approval.
3. Apply changes **only after approval**:
   - Validate skill frontmatter and structure:
     ```bash
     ngpowers quick-validate skills/<skill-name>
     ```
   - When adding a new NGPowers skill, sync `skills/catalog.yml` and `plugin.json`.
   - For project architectural decisions, record via `ngpowers task-lifecycle record-adr` or `ngpowers memory-bank`.

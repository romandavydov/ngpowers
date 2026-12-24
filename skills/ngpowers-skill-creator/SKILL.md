---
name: ngpowers-skill-creator
description: 'Create and validate a new custom NGPowers skill (SKILL.md, references/). Triggers: create skill, new skill, "создай навык", "новый скилл".'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# NGPowers Skill Creator (`ngpowers-skill-creator`)

Scaffold, author, and validate NGPowers skills using adaptive authoring archetypes, context deduplication, and strict failure-mode boundaries.

## Workflow

1. **Gather Requirements & Classify Skill Archetype:**
   - Identify skill name (`ngpowers-<kebab-case>` or domain `<kebab-case>`), trigger conditions, and required CLI/MCP/file inputs.
   - Select the matching structural archetype (templates in [`references/authoring-checklist.md`](./references/authoring-checklist.md)):
     - **Technical / Operational Skill** (code, CLI, API, audit, analytics, runbooks): include Role/Objective, Deterministic Step-by-Step Procedure (`MUST` / `MUST NOT`), Explicit Output Contract (schema/bounds), Edge Cases & Failure Handling (empty/corrupt input, failed command, missing preconditions), and Scope Boundaries (forbidden actions / off-topic guardrails).
     - **Advisory / Communication / Role Skill** (interviews, reviews, reports, persona guides): include Context & Objective, Audience & Tone, Reasoning Sequence, and Structured Response Format.

2. **Scaffold the Declarative Skill Directory (`SKILL.md` + `references/`):**
   *(Built-in NGPowers skills under `skills/` MUST remain strictly declarative — `SKILL.md` + `references/` only, with executable CLI logic in `ngpowers/` and `ngpowers/cli/catalog.py`. `scripts/` is allowed only for standalone custom external user skills.)*
   ```bash
   ngpowers init-skill <skill-name> --path skills
   ```

3. **Author with Context Deduplication:**
   - **Language Policy:** Write `SKILL.md` and `references/` in concise, token-efficient **English** (`MUST` / `MUST NOT`). Include 2–4 compact Russian trigger keywords in `description` when helpful for Russian chat prompts.
   - **Deduplicate Global Rules:** Check project `AGENTS.md` and `RULES.md` first; omit already-declared global directives (language rules, generic KISS/SOLID, standard Git/worktree rules) so the skill carries only delta instructions.
   - **Progressive Disclosure:** Keep `SKILL.md` concise (`<= 180` lines) and `description <= 200 B` target (validator warns `> 250 B`; no `<` or `>` characters); offload heavy examples, checklists, and catalogs into `references/`.

4. **Pre-Save Self-Check & Validation:**
   - Confirm explicit handling for missing/empty/broken inputs and command failures.
   - Confirm bounded output contract (format, row/word limits) and zero conflict with global rules.
   - Validate and optionally package:
     ```bash
     ngpowers quick-validate skills/<skill-name> --strict
     ngpowers package-skill skills/<skill-name> ./dist
     ```
5. Report the created skill path. If shipped with NGPowers, register it in `plugin.json` and `skills/catalog.yml`, then refresh and verify the lockfile (`python -m ngpowers skill-audit --root . --all --update-lock --scanners native` and `--verify-lock`).

---
name: ngpowers-skill-creator
description: >
  Create and validate a new custom NGPowers skill (SKILL.md, references/, scripts/).
  Triggers: create skill, new skill, "создай навык", "новый скилл".
---

# NGPowers Skill Creator (`ngpowers-skill-creator`)

Scaffold, author, and validate new NGPowers skills following the Agent-EN / Human-RU language standard.

## Workflow

1. **Gather requirements from the user:**
   - Skill name (`ngpowers-<kebab-case>`)
   - Purpose & trigger conditions (when to activate)
   - Core instructions, CLI/MCP commands, and validation gates
2. **Scaffold the skill directory (`SKILL.md` + `references/` + `scripts/`):**
   ```bash
   ngpowers init-skill <skill-name> --path skills
   ```
3. **Author following NGPowers standards:**
   - **Language Policy:** Write `SKILL.md` and `references/` in concise, token-efficient **English** (imperative style, `MUST`/`MUST NOT`). Keep 2–4 compact Russian trigger keywords in `description` when helpful for Russian chat prompts.
   - **YAML frontmatter:** Required `name` (hyphen-case) and `description` (NO `<` or `>` characters).
   - **Progressive Disclosure:** Keep `SKILL.md` concise (`<= 180` lines); offload heavy examples, checklists, and catalogs into `references/`.
4. **Validate and optionally package:**
   ```bash
   ngpowers quick-validate skills/<skill-name>
   ngpowers package-skill skills/<skill-name> ./dist
   ```
5. Report the created skill path and remind to register it in `plugin.json` and `skills/catalog.yml` if shipped with NGPowers.

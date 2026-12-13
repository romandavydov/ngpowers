---
name: ngpowers-agent-installer
description: 'Install, update, and cleanly uninstall NGPowers skills, rules, and IDE MCP integrations across Antigravity, Cursor, Claude, and VS Code. Triggers: install ngpowers, setup agentenv, reconfigure.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# NGPowers Agent Installer

Deploy a clean NGPowers setup into a target project workspace without debug artifacts (`.ngpowers/`, `scratch/`, `.git/`), adapting instruction files to the selected AI IDE.

## Supported AI Environments

| AI Environment | Target Directory | Primary Rules File |
| :--- | :--- | :--- |
| **GigaCode** (`gigacode`) | `.gigacode/` | `GIGACODE.md` (links `rules/ngpowers/RULES.md`) |
| **Qwen** (`qwen`) | `.qwen/` | `QWEN.md` (links `rules/ngpowers/RULES.md`) |
| **Google Antigravity / Gemini 2.0** (`antigravity`) | `.agents/` | `GEMINI.md` (links `rules/ngpowers/RULES.md`) |
| **Claude Code** (`claude`) | `.claude/` | `CLAUDE.md` (links `rules/ngpowers/RULES.md`) |
| **Windsurf / Cascade** (`windsurf`) | `.windsurf/` | `cascade.md` (links `rules/ngpowers/RULES.md`) |
| **Cursor** (`cursor`) | `.cursor/` | `.cursor/rules/ngpowers.mdc` (auto-loaded rule) |
| **OpenCode / Codex** (`opencode`) | `.opencode/` | `AGENTS.md` (links `rules/ngpowers/RULES.md`) |
| **VS Code / GitHub Copilot** (`vscode`) | `.vscode/`, `.github/` | `.github/copilot-instructions.md` + `.vscode/mcp.json` |

## Lifecycle Commands (Init, Install, Reconfigure, Update, Uninstall)

1. **Interactive or preset installation (Multi-IDE & PDLC/PSLC Presets):**
   - Interactive 5-step wizard (contour `pdlc`/`pslc`/`e2e`, depth, stacks, scope, IDE):
     ```bash
     ngpowers init --dir <path_to_project>
     ```
   - Non-interactive preset installation with scope (`project` or `global`):
     ```bash
     ngpowers install --dir <path_to_project> --preset <pdlc-standard|pdlc-lite|pslc-supervised|e2e-standard|e2e-strict> --scope <project|global> --env <cursor|antigravity|claude|windsurf|opencode|qwen|vscode|gigacode>
     ```
     With `--scope global`, shared skills live in `$NGPOWERS_HOME/skills` without creating a local `.ngpowers/skills/` folder in the repo (the `ngpowers` CLI and MCP server operate directly).

2. **Reconfigure profile and IDE targets:**
   Switch active preset and prune symlinks of removed IDEs:
   ```bash
   ngpowers reconfigure --dir <path_to_project> --preset <preset> --env <ides...>
   ```

3. **Seamless update:**
   Refresh skills, rules, and FastMCP tools **without overwriting custom `.ngpowers/config.yml`**:
   ```bash
   ngpowers update --dir <path_to_project>
   ```

4. **Clean uninstall:**
   Remove installed hooks, managed `.gitignore` block, MCP configs, and IDE symlinks without touching source code:
   ```bash
   ngpowers uninstall --dir <path_to_project>
   ```

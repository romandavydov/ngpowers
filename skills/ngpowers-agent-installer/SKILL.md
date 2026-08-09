---
name: ngpowers-agent-installer
description: >
  Установить и сконфигурировать чистые симлинки NGPowers в целевом проекте/воркспейсе
  для выбранной ИИ-среды (Antigravity/Gemini 2.0, Claude Code, Windsurf, Cursor, OpenCode).
  Используй при запросах: «установи ngpowers в этот проект», «подключи скиллы ngpowers»,
  «настрой agentenv», «install ngpowers agent».
---

# Скилл установки NGPowers в целевой проект (Agent Installer)

Этот навык разворачивает изолированную конфигурацию NGPowers в целевой директории проекта без лишнего отладочного мусора (`.ngpowers/`, `scratch/`, `.git/`), с адаптацией названий главных инструкций под выбранную ИИ-среду.

---

## 🎯 Поддерживаемые среды ИИ

| Среда ИИ | Папка назначения | Главный файл правил |
| :--- | :--- | :--- |
| **GigaCode** (`gigacode`) | `.gigacode/` | `GIGACODE.md` (обогащается ссылкой на `rules/ngpowers/RULES.md`) |
| **Qwen** (`qwen`) | `.qwen/` | `QWEN.md` (обогащается ссылкой на `rules/ngpowers/RULES.md`) |
| **Google Antigravity / Gemini 2.0** (`antigravity`) | `.agents/` | `GEMINI.md` (обогащается ссылкой на `rules/ngpowers/RULES.md`) |
| **Claude Code** (`claude`) | `.claude/` | `CLAUDE.md` (обогащается ссылкой на `rules/ngpowers/RULES.md`) |
| **Windsurf / Cascade** (`windsurf`) | `.windsurf/` | `cascade.md` (обогащается ссылкой на `rules/ngpowers/RULES.md`) |
| **Cursor** (`cursor`) | `.cursor/` | `.cursor/rules/ngpowers.mdc` (авто-правило NGPowers) |
| **OpenCode / Codex** (`opencode`) | `.opencode/` | `AGENTS.md` (обогащается ссылкой на `rules/ngpowers/RULES.md`) |

---

## 🚀 Процесс управления жизненным циклом (Install, Update, Uninstall)

1. **Автоматическая установка (1-Click Multi-IDE Install):**
   * Детектирует установленные IDE в целевом проекте (Cursor, GigaCode, Windsurf, Claude Code, VS Code, Qwen) и настраивает под них правила, симлинки и `mcp.json`:
     ```bash
     python3 scripts/install_agent_env.py install --dir <path_to_project>
     ```

2. **Бесшовное обновление (Seamless Update):**
   * Обновляет версии скиллов, правил и FastMCP-инструментов, **не затрагивая пользовательский `.ngpowers/config.yml`**:
     ```bash
     python3 scripts/install_agent_env.py update --dir <path_to_project>
     ```

3. **Чистое удаление (Clean Uninstall):**
   * Аккуратно вычищает установленные хуки, MCP-конфиги и симлинки IDE, не повреждая файлы исходного кода:
     ```bash
     python3 scripts/install_agent_env.py uninstall --dir <path_to_project>
     ```

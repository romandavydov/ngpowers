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
| **Google Antigravity / Gemini 2.0** (`antigravity`) | `.agents/` | `GEMINI.md` (линкуется на `GIGACODE.md`) |
| **Claude Code** (`claude`) | `.claude/` | `CLAUDE.md` (линкуется на `GIGACODE.md`) |
| **Windsurf / Cascade** (`windsurf`) | `.windsurf/` | `cascade.md` (линкуется на `GIGACODE.md`) |
| **Cursor** (`cursor`) | `.cursor/` | `.cursorrules` (линкуется на `GIGACODE.md`) |
| **OpenCode / Codex** (`opencode`) | `.opencode/` | `AGENTS.md` (линкуется на `GIGACODE.md`) |

---

## 🚀 Процесс выполнения

1. Спроси пользователя (или определи по контексту), какую среду ИИ он использует (`antigravity`, `claude`, `windsurf`, `cursor`, `opencode`), а также целевую директорию проекта.
2. Выполни скрипт инсталлятора через Python:

```bash
python3 D:/workspace/davydov/NGPowers/scripts/install_agent_env.py --env <antigravity|claude|windsurf|cursor|opencode> --target-dir <путь_к_проекту>
```

3. Убедись, что созданы точечные симлинки/junctions на:
   - `skills/`
   - `workflows/`
   - `templates/`
   - `scripts/`
   - `plugin.json`
   - Главный файл правил (`GEMINI.md` / `CLAUDE.md` / `.cursorrules` / и т.д.)

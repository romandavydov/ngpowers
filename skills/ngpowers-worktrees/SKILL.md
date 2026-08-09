---
name: ngpowers-worktrees
description: Руководство по изолированной параллельной разработке через Git Worktrees, мультиагентному спавну, детекции конфликтов и авто-мерджу.
---

# NGPowers Git Worktrees & Parallel Feature Development (5⭐ Standard)

## Обзор

Этот навык обеспечивают полную поддержку **параллельной мультиагентной разработки** уровня 5⭐ по стандарту `spec-compare`. 
Каждый воркспейс в `.ngpowers/workspaces/<branch-name>` предоставляет полностью изолированную рабочую среду для ИИ-ассистентов и разработчиков без необходимости частых переключений веток (`git checkout`).

Автоматизация обеспечивается утилитой **`scripts/manage_worktree.py`**, FastMCP-сервером `scripts/mcp_server.py` и визуальным матричным дашбордом `scripts/worktree_dashboard.py`.

---

## 🛠️ Основные команды и жизненный цикл

### 1. Спавн нового изолированного воркспейса (`spawn`)
Для создания нового ворктри с автоматической инициализацией стейта задачи в SQLite:
```bash
python scripts/manage_worktree.py spawn <branch-name> --task-id TASK-105 --title "User Auth Service"
```
* **Для проектов Multi-Repo / Микросервисов:** Если Git-репозиторий находится в подкаталоге (например, `services/notify-svc`), обязательно укажите путь к репозиторию через `--repo-dir`:
  ```bash
  python scripts/manage_worktree.py spawn <branch-name> --task-id TASK-105 --repo-dir services/notify-svc
  ```
* **ИИ / MCP:** Вызывайте инструмент `ngpowers_spawn_worktree(branch="feat/auth", title="User Auth")`.
* **Что происходит:** Создается ветка, ворктри в `.ngpowers/workspaces/<branch-name>` (внутри целевого репозитория сервиса), создаются Directory Junctions для `node_modules`, копируются `.env` файлы и создается первичная запись задачи в SQLite `state.db`.

### 2. Просмотр живого дашборда воркспейсов (`dashboard`)
Для просмотра таблицы статусов всех параллельных задач и фаз SDLC:
```bash
python scripts/manage_worktree.py dashboard
```
* **Режим реального времени (Watch Mode):**
  ```bash
  python scripts/manage_worktree.py dashboard --watch --interval 3
  ```
* **ИИ / MCP:** Вызывайте инструмент `ngpowers_worktree_dashboard(as_json=True)`.

### 3. Детекция пересечений и конфликтов файлов (`overlaps`)
Для ранней проверки файла на модификацию в нескольких параллельных ворктри *до выполнения merge*:
```bash
python scripts/manage_worktree.py overlaps
```
* **ИИ / MCP:** Вызывайте инструмент `ngpowers_check_worktree_conflicts()`.
* **Результат:** Заранее предупреждает, если Агент А и Агент Б редактируют одни и те же исходники.

### 4. Бесшовное завершение и мердж (`merge`)
Полный жизненный цикл завершения фичи одной командой:
```bash
python scripts/manage_worktree.py merge <branch-name>
```
* **ИИ / MCP:** Вызывайте инструмент `ngpowers_merge_worktree(branch="feat/auth")`.
* **Автоматические этапы:**
  1. Проверяется прохождение гейта Фазы 4 (`validate_verify.py`).
  2. Считывается целевая ветка `target_branch` из `.ngpowers/config.yml` (например `main`, `master` или `develop`).
  3. Выполняется `git merge` ветки фичи в `target_branch`.
  4. Автоматически запускается `archive_task.py` для архивации артефактов в `docs/archive/`.
  5. Безопасно удаляется ворктри и линки.

### 5. Ручное удаление и очистка (`remove` / `prune`)
* Удаление конкретной рабочей области:
  ```bash
  python scripts/manage_worktree.py remove <branch-name>
  ```
* Авто-очистка воркспейсов завершенных/архивированных задач:
  ```bash
  python scripts/manage_worktree.py prune
  ```

---

## 🔒 Безопасность на Windows и устранение проблем

1. **Безопасные Directory Junctions:** Все ссылки на `node_modules` связываются через Windows Directory Junctions. Скрипт `manage_worktree.py` гарантирует безопасную разлинковку без удаления содержимого корневой библиотеки.
2. **Очистка метаданных Git:** При ошибках `already checked out` всегда запускайте `git worktree prune`.
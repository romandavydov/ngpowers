---
name: ngpowers-plan
description: >
  [Phase 2] Составить пошаговый технический план и чек-лист task.md.
  Активировать при запросах: «составь план», «plan», «task list», «чек-лист задач».
---

Скилл для составления детализированного пошагового плана разработки и чек-листа подзадач.

## Процесс работы (Phase 2 Pipeline)

1. **Проверка зависимостей Фаз 0 и 1 (Prerequisites Check):**
   - Получи `artifact_dir` из базы данных состояний:
     ```bash
     ngpowers state get-artifact-dir --task <feature_id>
     ```
   - Проверь наличие и полноту `purpose.md` (Фаза 0) и `prd.md` (Фаза 1) в `<project_root>/<artifact_dir>/`.
   - Если предфазы не завершены, предложи сначала выполнить [ngpowers-purpose](file:///.ngpowers/skills/ngpowers-purpose/SKILL.md) или [ngpowers-design](file:///.ngpowers/skills/ngpowers-design/SKILL.md).

2. **Регистрация перехода Фазы 2 в `state.db` и памяти:**
   ```bash
   ngpowers state update-phase --task <feature_id> --phase 2
   ngpowers memory-bank update --task <feature_id> --focus "Planning & task decomposition" --phase 2
   ```

3. **Анализ области поражения при рефакторинге:**
   - Если задача включает рефакторинг существующих функций/структур, определи все места вызовов в проекте:
     ```bash
     ngpowers check-refactor-impact --symbol <SymbolName>
     ```
     *(или MCP: `ngpowers_check_refactor_impact`)*.

4. **Формирование пошагового чек-листа `task.md`:**
   - Используй шаблон [templates/task.md](file:///.ngpowers/templates/task.md).
   - В разделе подзадач Фазы 3 указывай **конкретные целевые файлы и методы** (например, `internal/transport/http/user_handler.go:GetUserProfile`).
   - Для независимых задач добавляй маркер `[Parallel Subagent]` (например, `- [ ] [Parallel Subagent] Разработать UI-компонент...`), чтобы агент кодинга мог распараллелить работу.
   - Заполни стратегию отката (Rollback strategy), список затронутых сервисов и тестовые команды для Фазы 4.
   - Сохрани как `<project_root>/<artifact_dir>/task.md`.

5. **Проверка качества (Quality Gate):**
   - Выполни скрипт-валидатор для подтверждения корректности плана и наличия путей к файлам:
     ```bash
     ngpowers validate-plan --file <artifact_dir>/task.md
     ```
   - Если валидатор вернул ошибку, устрани замечания до завершения фазы.

---

## Git Workflow & Контроль коммитов

- Помни, что `task.md` используется скриптом [scripts/pre_commit_gate.py](file:///.ngpowers/scripts/pre_commit_gate.py), который автоматически блокирует коммиты невыполненных задач.
- Следуй правилам ветвления из `workflows/git.md`.
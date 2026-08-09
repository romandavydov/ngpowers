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
     python3 scripts/state_db.py get-artifact-dir --task <feature_id>
     ```
   - Проверь наличие и полноту `purpose.md` (Фаза 0) и `prd.md` (Фаза 1) в `<project_root>/<artifact_dir>/`.
   - Если предфазы не завершены, предложи сначала выполнить [ngpowers-purpose](file://../ngpowers-purpose/SKILL.md) или [ngpowers-design](file://../ngpowers-design/SKILL.md).

2. **Регистрация перехода Фазы 2 в `state.db` и памяти:**
   ```bash
   python3 scripts/state_db.py update-phase --task <feature_id> --phase 2
   python3 scripts/memory_bank.py update --task <feature_id> --focus "Planning & task decomposition" --phase 2
   ```

3. **Анализ области поражения при рефакторинге:**
   - Если задача включает рефакторинг существующих функций/структур, определи все места вызовов в проекте:
     ```bash
     python3 scripts/check_refactor_impact.py --symbol <SymbolName>
     ```
     *(или MCP: `ngpowers_check_refactor_impact`)*.

4. **Формирование пошагового чек-листа `task.md`:**
   - Используй шаблон [templates/task.md](file://../../templates/task.md).
   - В разделе подзадач Фазы 3 указывай **конкретные целевые файлы и методы** (например, `internal/transport/http/user_handler.go:GetUserProfile`).
   - Для независимых задач добавляй маркер `[Parallel Subagent]` (например, `- [ ] [Parallel Subagent] Разработать UI-компонент...`), чтобы агент кодинга мог распараллелить работу.
   - Заполни стратегию отката (Rollback strategy), список затронутых сервисов и тестовые команды для Фазы 4.
   - Сохрани как `<project_root>/<artifact_dir>/task.md`.

5. **Проверка качества (Quality Gate):**
   - Выполни скрипт-валидатор для подтверждения корректности плана и наличия путей к файлам:
     ```bash
     python3 scripts/validate_plan.py --file <artifact_dir>/task.md
     ```
   - Если валидатор вернул ошибку, устрани замечания до завершения фазы.

---

## Git Workflow & Контроль коммитов

- Помни, что `task.md` используется скриптом [scripts/pre_commit_gate.py](file://../../scripts/pre_commit_gate.py), который автоматически блокирует коммиты невыполненных задач.
- Следуй правилам ветвления из `workflows/git.md`.
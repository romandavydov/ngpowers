---
name: ngpowers-plan
description: >
  [Phase 2] Составить пошаговый технический план и чек-лист task.md.
  Активировать при запросах: «составь план», «plan», «task list», «чек-лист задач».
---

Скилл для составления пошагового технического плана.

## Процесс

1. Проанализируй `purpose.md` и `prd.md` (если есть) по `artifact_dir`
2. **Получи `artifact_dir`** из `state.db` (аналогично ngpowers-design):
   ```
   python3 <project_root>/.ngpowers/scripts/state_db.py      --db <project_root>/.ngpowers/state.db      get-artifact-dir --task <feature_id>
   ```
3. Исследуй существующую кодовую базу
4. Составь `task.md` с:
   - Список задач (порядок реализации)
   - Зависимости между задачами
   - Файлы, которые нужно изменить/создать
   - Тесты для каждой задачи
5. **Сохрани как `<project_root>/<artifact_dir>/task.md`**

## Git Workflow

- Следуй `workflows/git.md` (если есть)
- Учитывай политику ветвления проекта
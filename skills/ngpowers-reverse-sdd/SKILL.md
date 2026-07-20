---
name: ngpowers-reverse-sdd
description: >
  Сделать обратное документирование на основе Git Diff или задачи Jira.
  Активировать при запросах: «обратное документирование», «reverse sdd», «reverse engineering».
---

Скилл для обратного документирования.

## Процесс

1. Проанализируй Git Diff изменений
2. Или получи задачу из трекера (Jira, Redmine, YouTrack и т.п.)
3. **Определи `feature_id`**:
   - Из ветки: `git rev-parse --abbrev-ref HEAD` (например, `CIA-5433_get_policy_members`)
   - Или запроси у пользователя
4. **Вычисли `artifact_dir`** (аналогично ngpowers-purpose):
   - `docs/active/<feature_id>_<short_description>/`
   - `short_description` — сгенерируй из Git Diff или задачи
5. **Сохрани `artifact_dir` в `state.db`**:
   ```
   python3 <project_root>/.ngpowers/scripts/state_db.py      --db <project_root>/.ngpowers/state.db      set-artifact-dir --task <feature_id> --dir <artifact_dir>
   ```
6. Сгенерируй спецификации и чек-листы:
   - `purpose.md` — бизнес-цели
   - `prd.md` — технические требования
   - `task.md` — чек-лист задач
7. **Сохрани в `<project_root>/<artifact_dir>/`**
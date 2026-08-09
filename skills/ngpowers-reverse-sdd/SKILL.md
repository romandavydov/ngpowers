---
name: ngpowers-reverse-sdd
description: >
  Универсальный навык обратного документирования (Reverse Engineering & SDD) на основе готового кода, Git Diff или задачи в трекере.
  Активировать при запросах: «обратное документирование», «reverse sdd», «reverse engineering», «восстанови документацию», «сгенерируй prd по коду».
---

# Единый навык обратного документирования (Reverse Spec-Driven Development)

Этот навык выполняет полный цикл обратной генерации спецификаций (`purpose.md`, `prd.md`, `task.md`) и живых спецификаций (`service_spec.md`) по существующей кодовой базе или свежему `git diff`.

---

## 1. Процесс обратного документирования

1. **Анализ источника (Code / Git Diff / Task):**
   - Получи `git diff` текущих изменений или проанализируй существующую директорию компонента.
   - Извлеки бизнес-логику, эндпоинты, модели БД и схемы связей компонентов.

2. **Определение `feature_id` и `artifact_dir`:**
   - Если `feature_id` не передан, извлеки имя из ветки Git (`git rev-parse --abbrev-ref HEAD`) или запроси `python3 scripts/state_db.py get-next-task-id`.
   - Вычисли путь: `<active_dir>/<feature_id>_<short_description>/` (где `<active_dir>` извлекается из `.ngpowers/config.yml` через `load_config.get_docs_path("active")`).
   - Зарегистрируй директорию в SQLite `state.db`:
     ```bash
     python3 scripts/state_db.py set-artifact-dir --task <feature_id> --dir <artifact_dir>
     ```

3. **Генерация полного пакета артефактов (SDLC Artifact Package):**
   - **`purpose.md` (Бизнес-концепт):** Восстанови бизнес-цели, проблематику, User Stories и Business Acceptance Criteria по поведению эндпоинтов.
   - **`prd.md` (Техническая архитектура):** Сформируй топологию компонентов с визуальной диаграммой **Mermaid C4**, схемами API, моделями БД (Ground Truth ссылки `file:///...`), FSM и моделью угроз CISO.
   - **`task.md` (Чек-лист выполнения):** Восстанови пошаговые выполненные пункты (`[x]`) с указанием конкретных путей к файлам.

4. **Валидация созданных артефактов:**
   - Запусти валидаторы всех фаз:
     ```bash
     python3 scripts/validate_purpose.py --task <feature_id>
     python3 scripts/validate_prd.py --task <feature_id>
     python3 scripts/validate_plan.py --task <feature_id>
     ```

5. **Актуализация живых спецификаций (`service_spec.md`):**
   - Зафиксируй новые зависимости, команды сборки и топологию сервисов в `<service_path>/service_spec.md`.
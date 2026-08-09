---
name: ngpowers-coder
description: >
  [Phase 3] Реализовать задачи из чек-листа task.md с соблюдением локального CODESTYLE.md и настроек .ngpowers/config.yml.
  Активировать при запросах: «реализуй», «code», «implement», «напиши код».
---

# Скилл разработки кода (Phase 3: Coder)

Этот навык координирует реализацию задач из чек-листа `task.md` с соблюдением правил кодинга, параллельным исполнением независимых подзадач субагентами и контролем качества.

> [!CRITICAL]
> **СТРОГОЕ ПРАВИЛО:** Написание любого исходного кода проекта БЕЗ создания и перехода в изолированный Git Worktree СТРОГО ЗАПРЕЩЕНО. Прямое редактирование файлов кода в основном репозитории не допускается.

---

## 1. Процесс разработки (Phase 3 Pipeline)

1. **Проверка предфаз и подгрузка правил (Prerequisites & Hot-Reload):**
   - Получи `artifact_dir` из базы данных состояний:
     ```bash
     python3 scripts/state_db.py get-artifact-dir --task <feature_id>
     ```
   - Убедись в наличии артефактов `purpose.md` (Фаза 0), `prd.md` (Фаза 1) и `task.md` (Фаза 2). Если предфазы не завершены — заверши их через соответствующие скиллы.
   - Загрузи правила из `.ngpowers/config.yml` и `CODESTYLE.md` / `CONVENTIONS.md`.

2. **Микро-правки и 1-строчные изменения (Fast Track Shortcut):**
   - Для мелких правок (опечатка, цвет кнопки, константа) используй атомарный протокол в 1 клик без создания многостраничных документов PRD:
     ```bash
     python3 scripts/fast_track_change.py --desc "<short_description>" --file <target_file>
     ```
     *(или MCP: `ngpowers_fast_track`)*.

3. **ОБЯЗАТЕЛЬНО: Создание и переход в изолированный Git Worktree:**
   - Для полноценных фичей создай изолированную рабочую область. В случае многорепозиторных проектов (Multi-Repo, где код лежит в `services/<name>`) обязательно указывай флаг `--repo-dir`:
     ```bash
     python3 scripts/manage_worktree.py spawn <branch_name> --task-id <feature_id> --repo-dir <target_service_path>
     ```
   - **СТРОГИЙ ЗАПРЕТ:** Запрещено совершать silent fallback на обычный `git checkout -b` в основном каталоге. Если команда возвращает ошибку из-за отсутствия `.git`, укажите путь к репозиторию сервиса через `--repo-dir`.
   - Зарегистрируй активный контекст в памяти:
     ```bash
     python3 scripts/memory_bank.py update --task <feature_id> --focus "<description>" --phase 3
     ```

4. **Зачита контекста и сжатие файлов:**
   - Перед зачитай контекста запроси срез фазы: `python3 scripts/context_slice.py --task <feature_id> --phase 3`.
   - Файлы объемом более 300 строк читай через AST-сжиматель: `python3 scripts/compact_code_context.py --file <path>`.

5. **Мультиагентное параллельное исполнение и Scope Creep Guard:**
   - > [!CRITICAL]
     > **ОБЯЗАТЕЛЬНОЕ ИСПОЛЬЗОВАНИЕ СУБАГЕНТОВ (invoke_subagent):**
     > Если в `task.md` есть задачи с марком `[Parallel Subagent]` или раздельные подзадачи для Бэкенда (Go) и Фронтенда (JS/TS), Оркестратор **ОБЯЗАН** вызвать инструмент `invoke_subagent` для параллельного спавна специализированных субагентов:
     >   - **`agent-backend-dev`** (Role: "Go Backend Developer", Prompt: содержит задачу для бэкенда + скилл `ngpowers-go`).
     >   - **`agent-frontend-dev`** (Role: "Frontend Developer", Prompt: содержит задачу для фронтенда + скилл `ngpowers-frontend`).
     > **ЗАПРЕЩЕНО** писать бэкенд и фронтенд последовательно вручную в контексте Оркестратора, когда их можно запустить параллельно субагентами!
   - Выполняй правки строго в рамках разрешенного списка `prd.md`. Запрещено менять файлы вне спецификации (`validate_delta_compliance.py`).
   - **Circuit Breaker:** Не делайте более 5 редактирований файла без промежуточного прогона компилятора/линтера.
   - **Логирование дефектов:** При ошибках компиляции заноси дефекты в базу данных для аналитики:
     ```bash
     python3 scripts/state_db.py add-defect --task <feature_id> --file <file_path> --line <line_num> --desc "<error_message>"
     ```
   - Отмечай выполненные подпункты `[x]` в `task.md`.

6. **Актуализация спецификации (PSDD Check):**
   - Если в процессе разработки добавлены новые пакеты или ключевые файлы, обнови топологию компонентов в `<service_path>/service_spec.md`.

7. **Проверка качества (Quality Gate):**
   - Выполни скрипт-валидатор для подтверждения сборки и выполнения всех задач Фазы 3:
     ```bash
     python3 scripts/validate_coder.py --task <feature_id>
     ```
   - Убедись, что pre-commit гейты проходят успешно.

---

## 2. Оптимизация и инструменты

- `ngpowers-go-optimization` — для оптимизаций Go (память, `sync.Pool`, CPU).
- `ngpowers-bundle-optimizer` — для оптимизации фронтенд-бандлов.
- `ngpowers-pgo-performance` — для PGO-сборки Go.
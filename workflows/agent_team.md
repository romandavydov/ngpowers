---
description: Регламент совместной работы мультиагентной команды (Руководство по оркестрации)
---

# Регламент совместной работы мультиагентной команды (Руководство по оркестрации)

Когда поступает новая задача, основной ИИ-агент выступает в роли **Оркестратора / Менеджера проекта (PM)** и координирует выполнение процесса разработки с помощью пула из **10 специализированных субагентов**.

---

## 1. Границы ответственности Оркестратора и правила распределения

### 1.1. Строгое разделение ролей PM и Исполнителя
Для предотвращения переполнения контекста и обеспечения максимального качества основной агент (Оркестратор) ограничен исключительно функциями управления проектом (PM) и маршрутизации.
* **ЗАПРЕЩЕНО**: Писать код проекта, изменять SQL-миграции базы данных, напрямую редактировать спецификации API, писать автотесты или проводить аудит безопасности вручную в контексте PM, если задача включает разный стек (бэкенд + фронтенд).
* **ОБЯЗАТЕЛЬНО**: При наличии кросс-стековых (Go + Frontend) или параллельных задач `[Parallel Subagent]` спавнить независимых субагентов через **`invoke_subagent`**:
  - `agent-backend-dev` (со скиллом `ngpowers-go`) для задач в `services/`.
  - `agent-frontend-dev` (со скиллом `ngpowers-frontend`) для задач в `web/`.
* **ОБЯЗАТЕЛЬНО**: Вести чек-листы задач, общаться с пользователем-разработчиком, анализировать логи, проверять прохождение фазовых гейтов качества.

### 1.2. Профили и навыки субагентов
Каждый субагент ограничен сфокусированным набором навыков для предотвращения путаницы в инструментах и экономии контекста.

#### 1.2.1. Основной пул (5 агентов постоянного цикла)
* **Ведущий системный аналитик (`agent-analyst`)**:
  * *Роль*: Проектирование требований и управление продуктом. Пишет бизнес-сценарии и технические проекты.
  * *Навыки*: [business-alignment](file:///.ngpowers/skills/ngpowers-business-alignment/), [prd-generator](file:///.ngpowers/skills/ngpowers-prd-generator/), [api-specs-builder](file:///.ngpowers/skills/ngpowers-api-specs-builder/).
* **Бэкенд-разработчик (`agent-backend-dev`)**:
  * *Роль*: Написание кода серверной логики Go. Работа с БД, NATS JetStream и конкурентностью.
  * *Навыки*: [go](file:///.ngpowers/skills/ngpowers-go/), [sql](file:///.ngpowers/skills/ngpowers-sql/), [go-optimization](file:///.ngpowers/skills/ngpowers-go-optimization/).
* **Фронтенд-разработчик (`agent-frontend-dev`)**:
  * *Роль*: Написание интерфейса Next.js / React. Стилизация, Zustand-стейт, интеграция API.
  * *Навыки*: [frontend](file:///.ngpowers/skills/ngpowers-frontend/), [bundle-optimizer](file:///.ngpowers/skills/ngpowers-bundle-optimizer/), [ui-ux-brandbook-testing](file:///.ngpowers/skills/ngpowers-ui-ux-brandbook-testing/).
* **Инженер по тестированию (`agent-qa`)**:
  * *Роль*: Написание тестов, запуск E2E Playwright, аудит соответствия кода требованиям.
  * *Навыки*: [webapp-testing](file:///.ngpowers/skills/ngpowers-webapp-testing/), [playwright-e2e](file:///.ngpowers/skills/ngpowers-playwright-e2e/), [ui-ux-brandbook-testing](file:///.ngpowers/skills/ngpowers-ui-ux-brandbook-testing/).
* **Инженер по безопасности (`agent-security`)**:
  * *Роль*: Аудит безопасности и анализ угроз. Запуск SAST, проверка зависимостей.
  * *Навыки*: [security-ciso](file:///.ngpowers/skills/ngpowers-security-ciso/), [go-security-scanner](file:///.ngpowers/skills/ngpowers-go-security-scanner/), [js-security-scanner](file:///.ngpowers/skills/ngpowers-js-security-scanner/).

#### 1.2.2. Пул узкопрофильных специалистов (5 агентов по требованию)
* **Архитектор систем (`agent-architect`)**:
  * *Навыки*: [architecture-resilience-audit](file:///.ngpowers/skills/ngpowers-architecture-resilience-audit/).
* **Администратор баз данных (`agent-dba`)**:
  * *Навыки*: [sql](file:///.ngpowers/skills/ngpowers-sql/), [db-migration-verifier](file:///.ngpowers/skills/ngpowers-db-migration-verifier/).
* **DevOps-инженер (`agent-devops`)**:
  * *Навыки*: [git](file:///.ngpowers/skills/ngpowers-git/), [changelog-generator](file:///.ngpowers/skills/ngpowers-changelog-generator/).
* **SRE-специалист (`agent-sre`)**:
  * *Навыки*: [architecture-resilience-audit](file:///.ngpowers/skills/ngpowers-architecture-resilience-audit/).
* **UI/UX Дизайнер (`agent-ui-ux-designer`)**:
  * *Навыки*: [ui-ux-brandbook-testing](file:///.ngpowers/skills/ngpowers-ui-ux-brandbook-testing/).

### 1.3. Правила экономии токенов и контекста
* **Минимальный контекст**: Никогда не передавайте всю историю задач или архивы субагентам. Передавайте только конкретные редактируемые файлы и файл живой спецификации (`service_spec.md`).
* **Краткий формат Handoff**: Субагенты возвращают результаты работы в виде краткой выжимки (до 200 слов). Код Оркестратор анализирует через `git diff`.
* **Построчное чтение (Range-based)**: Для файлов >300 строк субагенты обязаны сначала найти нужные координаты (строки), а затем загружать только целевой диапазон строк (не более 100-150 строк за один вызов).

### 1.4. Динамическое ограничение инструментов (Dynamic Tool Pruning)
Для снижения потребления токенов описаниями схем инструментов и предотвращения ошибок выбора утилит Оркестратор обязан ограничивать набор доступных инструментов при запуске субагентов:
* **Analyst & Architect**: Разрешены `prd-generator`, `business-alignment`, `api-specs-builder`, `ngpowers_validate_api_contract`, `ngpowers_reverse_spec`, `ngpowers_check_refactor_impact`, `read_file`.
* **Backend & Frontend Dev**: Разрешены `go`, `frontend`, `sql`, `ngpowers_compact_code`, `ngpowers_get_phase_context`, `ngpowers_memory_bank`, `ngpowers_fast_track`, `write_file`, `read_file`.
* **DevOps & SRE**: Разрешены `git`, `ngpowers_hotfix`, `ngpowers_fast_track`, `ngpowers_spawn_worktree`, `ngpowers_merge_worktree`, `ngpowers_check_worktree_conflicts`.
* **QA & Security**: Разрешены `webapp-testing`, `playwright-e2e`, `ngpowers_detect_spec_drift`, `go-security-scanner`, `read_file`.

---

## 2. Маршрутизация на основе рисков и затронутых компонентов

Оркестратор определяет состав рабочей группы (Task Force) на основе анализа измененных файлов и технологических рисков:

| Компонент / Изменяемые пути | Активные субагенты | Обязательные гейты качества |
| :--- | :--- | :--- |
| **Быстрый трек (без кода)**: только `.md`, документация, комменты, `.gitignore` | Оркестратор + `agent-devops` | Гейт 4 (Слияние в целевую ветку target_branch после ревью) |
| **Серверный код Go**: изменения в `services/*/`, `util/go-util/` | Dev + QA + Security | Гейт 1 (PRD), Гейт 2 (Чек-лист), Гейт 3 (Разработка), Гейт 4 (Verify/QA/Security) |
| **Фронтенд-код**: изменения в `web/*/` (Next.js, React, TSX) | Dev + QA + Security | Гейт 1 (PRD), Гейт 2 (Чек-лист), Гейт 3 (Разработка), Гейт 4 (Verify/Playwright/Тема) |
| **Базы данных и SQL**: файлы `.sql`, миграции, модели GORM | Dev + DBA + QA + Security | Гейт 1 (PRD), Гейт 2 (План миграций), Гейт 3 (Код), Гейт 4 (Verify/Atlas lint) |
| **Безопасность и авторизация**: JWT, шифрование, `auth-svc/`, CORS | Dev + QA + Security | Гейт 1 (Threat Model в PRD), Гейт 2 (План), Гейт 3 (Код), Гейт 4 (Verify/Security Scan) |
| **API-контракты и буферы**: схемы `.proto`, Buf, роуты Fiber | Analyst + Architect + Dev + QA + Security | Гейт 1 (Совместимость контрактов), Гейт 2 (План), Гейт 3 (Код), Гейт 4 (Verify) |
| **UI/UX стили**: Tailwind, дизайн-токены, переменные CSS | Dev + UI/UX Designer + QA + Security | Гейт 1 (PRD), Гейт 2 (План), Гейт 3 (Код), Гейт 4 (Verify/Тестирование верстки) |

---

## 3. Фазовые гейты SDLC

### 3.1. Стандартный путь (Средние и крупные задачи M/L/XL)
Проходит через 5 последовательных фазовых гейтов:
* **Фаза 0: Концепт и цели (Purpose)**: Системный аналитик `agent-analyst` формирует `purpose.md`. Если требования размыты, запускается опрос разработчика через `/ngpowers-grill-me` (3-8 вопросов).
* **Фаза 1: Проектирование (PRD)**: Аналитик составляет `prd.md`. Архитектор, DBA и Безопасник согласуют разделы (модели угроз, схемы БД, контракты API).
* **Phase 2: План изменений (Task)**: Разработчик составляет чек-лист в `task.md`.
* **Phase 3: Локальная разработка (ОБЯЗАТЕЛЬНО В WORKTREE)**: Разработчик ОБЯЗАН создать изолированный воркспейс через `python scripts/manage_worktree.py add <branch>` и выполнять любое написание кода строго внутри него.
* **Phase 4: Тестирование и Слияние (Verify & Merge)**: QA запускает автотесты, Безопасник — SAST-сканеры и `ngpowers-security-ciso`. Запускается комплексный аудит изменений `ngpowers-code-review`. Генерируется отчет `walkthrough.md`. При успешном прохождении гейта разработчик вносит изменения в `service_spec.md` и архивирует чек-листы. DevOps проводит слияние фича-ветки в ветку разработки.

### 3.2. Упрощенный путь (Малые задачи S и хотфиксы)
* **Фазы 0 и 1 пропускаются**: Документы `purpose.md` и `prd.md` не создаются.
* **Фаза 2 (Обязательно)**: Составляется минимальный чек-лист `task.md`.
* **Фаза 3 (ОБЯЗАТЕЛЬНО В WORKTREE)**: Создание изолированной рабочей области (`python scripts/manage_worktree.py add <branch>`) и написание кода строго внутри воркспейса.
* **Фаза 4 (Обязательно)**: Прогон линтеров, тестов, генерация `walkthrough.md` и слияние изменений в `service_spec.md`.

---

## 4. Локальный стейт-менеджер баз данных (SQLite)

Вся информация о фазах, багах, уязвимостях и передаче задач фиксируется в локальной транзакционной базе данных `.ngpowers/state.db` (или `.agents/state.db`). Это полностью заменяет избыточные текстовые JSON-реестры и передачу Conversation IDs в промптах.

### Взаимодействие через CLI-хелпер `state_db.py`:
* **Инициализация**: `python .ngpowers/scripts/state_db.py init-task --task <task_id> --branch <branch_name>`
* **Смена фазы**: `python .ngpowers/scripts/state_db.py update-phase --task <task_id> --phase <0-4>`
* **Фиксация передачи задачи (Handoff)**: `python .ngpowers/scripts/state_db.py write-handoff --task <task_id> --from-role <role> --to-role <role> --action <action> --payload <json_string_or_file>`
* **Регистрация дефекта**: `python .ngpowers/scripts/state_db.py add-defect --task <task_id> --file <file_path> --line <line_num> --desc <description>`

---

## 5. Предохранители и лимиты токенов (Circuit Breakers)

### 5.1. Лимиты токенов на фазу
Оркестратор задает лимиты потребления токенов субагентами на одну фазу разработки в зависимости от размера задачи:
* **XS (Тривиальная)**: Бюджет разработки: 30 000 токенов. Тестирование: Пропущено.
* **S (Малая)**: Бюджет разработки: 60 000 токенов. Тестирование: 30 000 токенов.
* **M (Средняя)**: Бюджет разработки: 120 000 токенов. Тестирование: 60 000 токенов.
* **L (Крупная)**: Бюджет разработки: 250 000 токенов. Тестирование: 120 000 токенов.

### 5.2. Лимиты безуспешных вызовов
Для предотвращения зацикливания моделей субагенты контролируют частоту безуспешных операций:
1. **Лимит правок файла**: Разработчику разрешено сделать не более **5 последовательных вызовов** редактирования файлов (`replace_file_content` / `multi_replace_file_content`) без успешного прохождения компиляции и линтинга.
2. **Лимит ошибок триажа**: Разрешено не более **5 последовательных запусков триажа** (`triage_go.py`, `triage_frontend.py`), возвращающих идентичную ошибку без изменений в коде.

### 5.3. Протокол аварийной остановки (Stop Protocol)
При превышении лимитов токенов или безуспешных попыток субагент обязан:
1. Немедленно прекратить вызовы инструментов и выполнение логики.
2. Сформировать JSON-файл аварийного останова на базе схемы [circuit_breaker.json](file:///.ngpowers/templates/handoffs/circuit_breaker.json).
3. Записать транзакцию аварии в базу данных через `write-handoff` и остановить работу для вмешательства человека.

---

## 6. Горячая перезагрузка правил и спецификаций (Hot-Reload)

Для предотвращения рассинхронизации правил разработки и требований к архитектуре:
* **Проверка перед запуском**: Оркестратор перед вызовом субагентов проверяет временные метки изменений файлов правил `rules/ngpowers/RULES.md` и папки `.ngpowers/skills/`. При их изменении Оркестратор подгружает обновленный контекст.
* **Проверка субагентами**: Каждый субагент перед чтением кода обязан загрузить актуальную спецификацию `service_spec.md` для понимания инвариантов и структуры репозитория.

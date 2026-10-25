---
name: ngpowers-project-bootstrapper
description: Инициализирует NGPowers на новом проекте, микросервисе или монорепозитории. Сканирует структуру, выявляет CodeStyle, генерирует config.yml, service_spec.md и Git-хуки.
---

# Инициализатор проектов и сервисов (Project & Service Bootstrapper)

Этот навык позволяет ИИ-агенту быстро онбордиться в любой незадокументированный проект (одиночный бэкенд/фронтенд, библиотеку, монорепозиторий или воркспейс VSCode), сформировать манифест `.ngpowers/config.yml`, живые спецификации компонентов (`<service_path>/service_spec.md`), визуальную диаграмму архитектуры, мастер-индекс воркспейса и настроить гейты качества.

---

## Процесс: Инициализация проекта/сервиса

### Шаг 1: Автоматическое определение топологии, стека и правил (Zero-Touch Inspection)

Перед началом опроса проведите молчаливое сканирование репозитория:

1. **Определение типа архитектуры проекта:**
   * **Monorepo / Workspace / Multi-Service**: 
     - Наличие `go.work`, `turbo.json`, `pnpm-workspace.yaml`, `lerna.json`, файла `*.code-workspace` или папок `services/`, `apps/`, `packages/`.
     - Наличие в Go-проекте нескольких исполняемых точек входа в папке `cmd/` (например, `cmd/api`, `cmd/worker`, `cmd/migrator`), каждая из которых собирается в отдельный бинарник и работает со своими или общими `internal/` пакетами.
   * **Single Backend Service**: Наличие одного главного файла точки входа (`main.go` в корне или единственного `cmd/app`) при одном `go.mod`, `Cargo.toml`, `pom.xml`, `pyproject.toml` или `requirements.txt`.
   * **Single Frontend App**: Наличие в корне `package.json` с зависимостями `next`, `react`, `vite`, `vue`, `angular`, `svelte`.
   * **Library / SDK**: Репозиторий представляет собой переиспользуемый пакет/библиотеку.
2. **Анализ файлов воркспейса (`*.code-workspace`) и иерархии папок:**
   * При наличии файла `*.code-workspace` прочитать секцию `folders` и проанализировать компоненты воркспейса.
   * Проверить структуру `cmd/*` и `services/*` на предмет наличия нескольких исполняемых модулей.
3. **Авто-детекция правил Git (Zero-Touch Git Heuristics):**
   * Выполнить `git log -n 30 --oneline` и `git branch -a`.
   * Автоматически извлечь регулярное выражение ключей задач (`issueKeyRegex`, например `[A-Z]+-\d+` или `TASK-\d+`), формат коммитов (`commitPattern`) и целевую ветку (`mainBranch`: `master`/`main`/`develop`).
4. **Поиск правил кодинга:**
   * Проверить наличие `CODESTYLE.md`, `CONVENTIONS.md`, `CONTRIBUTING.md`, `.editorconfig`, `GIGACODE.md`.

---

### Шаг 2: Уточняющее интервью и подтверждение топологии (Протокол Grill-Me)

ОБЯЗАТЕЛЬНО проведите опрос пользователя перед генерацией:
1. **Генерация спецификаций:** Спросите: *"Нужно ли генерировать спецификации прямо сейчас?"*
   - **(A) Да, провести полный аудит и сгенерировать спецификации (Рекомендуется)**.
   - **(B) Нет, только инициализировать конфигурацию (.ngpowers/config.yml), правила и хуки** (Шаг 3 пропускается, спецификации будут созданы позже).
2. **Гранулярность спецификаций (если выбрана генерация):**
   - **(A) Capability-based (Рекомендуется)**: декомпозировать функционал на отдельные спецификации бизнес-возможностей (`<service>/specs/<capability>.spec.md`) по стандарту [specs_topology.md](file:///.ngpowers/templates/specs_topology.md). Позволяет параллельным субагентам работать без конфликтов и переполнения контекста.
   - **(B) Service-monolith**: один общий файл `service_spec.md` на сервис.
3. **Топология размещения (для Monorepo / Multi-Service):**
   - **(A) Co-located (Рекомендуется)**: распределенное хранение внутри каждого сервиса (`services/<service>/specs/` + мастер-индекс в корне).
   - **(B) Centralized**: централизованное хранение в общей папке `specs/<service>/`.
4. **Обнаружение нескольких сервисов/точек входа:** Если в репозитории найдено несколько `cmd/*` папок, сервисов в `services/` или подпроектов, выведите их список пользователю и подтвердите границы каждого сервиса.
5. **Хранение документации задач:** Выбор пути (`docs/` vs `.ngpowers/docs/`) и режима Git (`local` vs `separate_repo`).

---

### Шаг 3: Мультиагентное формирование спецификаций компонентов (Fan-Out Protocol)

*(Если на Шаге 2 выбрано «Не генерировать спецификации», данный шаг пропускается).*

1. **Запуск субагентов по протоколу Fan-Out (Настоящий параллельный вызов инструмента N=5):**
   * Для каждого подтвержденного компонента родительский агент запускает отдельного субагента.
   * **СИНТАКСИС ПАРАЛЛЕЛЬНОГО ВЫЗОВА (CRITICAL):** Запускайте до 5 субагентов одновременно **в рамках ЕДИНОГО инструментального вызова `invoke_subagent`**, передавая массив объектов в параметр `Subagents: [...]`:
     ```json
     invoke_subagent({
       "Subagents": [
         {"TypeName": "self", "Role": "Auth Service Auditor", "Prompt": "Проведи аудит services/auth-svc..."},
         {"TypeName": "self", "Role": "Catalog Service Auditor", "Prompt": "Проведи аудит services/catalog-svc..."}
       ]
     })
     ```
   * Не вызывайте `invoke_subagent` по одному последовательно! Группируйте компоненты батчами до 5 штук на один инструментальный вызов.

2. **Матрица выбора шаблона спецификации (Template Decision Matrix):**
   * **`templates/workspace_master_spec.md`**: Используется **только** для глобального корневого мастер-индекса монорепозитория (`<PROJECT_ROOT>/service_spec.md`).
   * **`templates/frontend_spec.md`**: Используется для веб/мобильных интерфейсов (`package.json` с `react`, `next`, `vue`, `vite`, `angular`, `svelte`, `react-native`, `tailwind` или структуры `src/app`, `src/pages`, `src/widgets`, `src/features`).
   * **`templates/service_spec.md`**: Используется для бэкенд микросервисов, API, CLI-утилит, фоновых воркеров, библиотек и SDK (`go.mod`, `Cargo.toml`, `pyproject.toml`, `cmd/`, `services/`, `internal/`).
   * **`templates/capability_spec.md`**: Используется для детальных спецификаций бизнес-возможностей сервиса (`<service_path>/specs/<capability>.spec.md`) при выборе Capability-based гранулярности.

3. **Правила глубокого аудита субагента (Subagent Directives):**
   * **Протокол глубокого рекурсивного обхода (Deep Recursive Scan Protocol):** 
     - Субагент обязан выполнить рекурсивный обход всех поддиректорий и подпакетов внутри `<service_path>`.
     - В Секции 2 спецификации `service_spec.md` заносятся **ВСЕ функциональные подпакеты** (например, `internal/repository/postgres/`, `internal/usecase/auth/`, `pkg/auth/jwt/`, `src/features/auth/ui/`) и ключевые файлы реализации (`main.go`, Use Cases, Repositories, Handlers, Widgets) с кликабельными markdown-ссылками (`file:///...`) и фактологическим описанием их роли в 1 строку.
     - Тестовые файлы (`*_test.go`), сгенерированный код (`*.pb.go`), моки и служебные DTO в спецификацию не заносятся.
   * **Протокол обязательного чтения внешних пакетов workspace (Read-Before-Describe Protocol):**
     - Если компонент импортирует общий пакет воркспейса вне своей папки (например, `pkg/auth`, `internal/common`), субагенту **КАТЕГОРИЧЕСКИ ЗАПРЕЩЕНО** додумывать его устройство.
     - Субагент **ОБЯЗАН** зайти в директорию этого общего пакета на диске, открыть реальные файлы и зафиксировать точные факты (например, mTLS vs JWT, PostgreSQL vs Redis).
   * **Zero Hallucinated Links (100% валидация ссылок):** Каждая markdown-ссылка `file:///...` должна вести на существующий на диске файл.
   * **Zero-Touch детекция команд:** Субагент выявляет точные команды `build_cmd`, `lint_cmd`, `test_cmd` из файлов сборки.
   * **Сохранение спецификации:** Файл сохраняется строго по пути `<service_path>/service_spec.md`.

4. **Расширенный JSON-контракт возврата субагента:**
   ```json
   {
     "name": "Auth Service",
     "path": "services/auth-svc",
     "type": "backend",
     "template_used": "templates/service_spec.md",
     "language": "go",
     "description": "Регистрация, аутентификация, mTLS токены, 2FA и управление сессиями.",
     "tech_stack": ["Go 1.22", "PostgreSQL", "NATS JetStream KV", "S3"],
     "dependencies": ["nats-kv", "postgres", "s3", "pkg/auth"],
     "build_cmd": "go build ./...",
     "lint_cmd": "golangci-lint run",
     "test_cmd": "go test ./...",
     "spec_path": "services/auth-svc/service_spec.md",
     "status": "SUCCESS"
   }
   ```

---

### Шаг 4: Агрегация, визуальная диаграмма и манифест (Fan-In Aggregator)

1. **Ожидание завершения (Fan-In):** Родительский агент дожидается ответов от всех субагентов.
2. **Авто-генерация Mermaid-диаграммы и мастер-индекса:**
   * Родительский агент формирует глобальный `service_spec.md` в корне на базе `templates/workspace_master_spec.md`.
   * Автоматически строит Mermaid-диаграмму межсервисных связей и хранилищ на основе полученных полей `dependencies`.
   * Составляет древовидную карту компонентов со ссылками на `<service_path>/service_spec.md`.
3. **Генерация манифеста `.ngpowers/config.yml`:**
   * Формирует `.ngpowers/config.yml`, внося топологию хранения документации (`documentation.root_dir`, `active_dir`, `epics_dir`, `archive_dir`, `mode`, `repo_url`) и точные `buildCmd`, `lintCmd`, `testCmd` для каждого компонента.
4. **Валидация ссылок:** Проверяет отсутствие битых ссылок во всех созданных `.md` файлах.

---

### Шаг 5: Настройка хуков и Итоговый Отчет (Executive Summary Report)

1. **Правила и хуки:** Выполнить неразрушающее обогащение документа правил проекта (`rules/ngpowers/RULES.md`) и выполнить `ngpowers setup-hooks`.
2. **Итоговый отчёт в чате (Compact Tree Summary):** Выдать визуально компактный отчет с интерактивным древом компонентов, начинающимся с мастер-индекса:

```markdown
# 🚀 NGPowers Bootstrap Completed

> [!TIP]
> Инициализация проекта успешно завершена! Сформирована референтная живая спецификация (PSDD) и гейты качества.

### 🧭 Карта архитектуры и спецификаций
* 🏠 **[Workspace Master Index](file:///service_spec.md)**
  ├─ 🛠️ **Бэкенд микросервисы**
  │  ├─ 🔹 **[Auth Service](file:///services/auth-svc/service_spec.md)** `Go` • `NATS KV` • `Postgres`
  │  └─ 🔹 **[Catalog Service](file:///services/catalog-svc/service_spec.md)** `Go` • `Postgres`
  ├─ 💻 **Пользовательские интерфейсы**
  │  └─ 🔹 **[CardMate UI](file:///web/cardmate-ui/service_spec.md)** `Next.js` • `FSD` • `Tailwind`
  └─ 📚 **Библиотеки**
     └─ 🔹 **[Go Util](file:///util/go-util/service_spec.md)** `Go`

---

### ⚙️ Конфигурация и гейты качества
- 📄 **Манифест:** [.ngpowers/config.yml](file:///.ngpowers/config.yml)
- 📜 **Кодекс правил:** [NGPowers Rules](file:///rules/ngpowers/RULES.md)
- 🛡️ **Git-хуки:** Pre-commit хук активирован
```
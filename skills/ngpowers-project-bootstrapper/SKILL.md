---
name: ngpowers-project-bootstrapper
description: Инициализирует NGPowers на новом проекте, микросервисе или монорепозитории. Сканирует структуру, выявляет CodeStyle, генерирует config.json, service_spec.md и Git-хуки.
---

# Инициализатор проектов и сервисов (Project & Service Bootstrapper)

Этот навык позволяет ИИ-агенту быстро онбордиться в любой незадокументированный проект (одиночный бэкенд/фронтенд, библиотеку, монорепозиторий или воркспейс VSCode), сформировать манифест `.ngpowers/config.json`, живые спецификации компонентов (`<service_path>/service_spec.md`), визуальную диаграмму архитектуры, мастер-индекс воркспейса и настроить гейты качества.

---

## Процесс: Инициализация проекта/сервиса

### Шаг 1: Автоматическое определение топологии, стека и правил (Zero-Touch Inspection)

Перед началом опроса проведите молчаливое сканирование репозитория:

1. **Определение типа архитектуры проекта:**
   * **Monorepo / Workspace**: Наличие `go.work`, `turbo.json`, `pnpm-workspace.yaml`, `lerna.json`, файла `*.code-workspace` или папок `services/`, `apps/`, `packages/` с несколькими независимыми сборками.
   * **Single Backend Service**: Наличие в корне одного `go.mod`, `Cargo.toml`, `pom.xml`, `pyproject.toml` или `requirements.txt`.
   * **Single Frontend App**: Наличие в корне `package.json` с зависимостями `next`, `react`, `vite`, `vue`, `angular`, `svelte`.
   * **Library / SDK**: Репозиторий представляет собой переиспользуемый пакет/библиотеку.
2. **Анализ файлов воркспейса (`*.code-workspace`) и иерархии папок:**
   * При наличии файла `*.code-workspace` прочитать секцию `folders` и проанализировать компоненты воркспейса.
3. **Авто-детекция правил Git (Zero-Touch Git Heuristics):**
   * Выполнить `git log -n 30 --oneline` и `git branch -a`.
   * Автоматически извлечь регулярное выражение ключей задач (`issueKeyRegex`, например `[A-Z]+-\d+` или `TASK-\d+`), формат коммитов (`commitPattern`) и целевую ветку (`mainBranch`: `master`/`main`/`develop`).
4. **Поиск правил кодинга:**
   * Проверить наличие `CODESTYLE.md`, `CONVENTIONS.md`, `CONTRIBUTING.md`, `.editorconfig`, `GIGACODE.md`.

---

### Шаг 2: Уточняющее интервью (Протокол Grill-Me)

Задайте разработчику **только те минимальные вопросы**, которые не удалось на 100% подтвердить при авто-сканировании:
1. Подтверждение списка обнаруженных компонентов.
2. Подтверждение перегенерации спецификаций (если в проекте уже были `service_spec.md`).

---

### Шаг 3: Мультиагентное формирование спецификаций компонентов (Fan-Out Protocol)

1. **Запуск субагентов по протоколу Fan-Out:**
   * Для каждого подлежащего обновлению компонента родительский агент запускает отдельного субагента через `invoke_subagent`.
   * Каждому субагенту передается задача провести глубокий код-аудит **строго внутри `<service_path>`**.

2. **Правила субагента (Subagent Directives):**
   * **Zero-Guessing (Запрет додумывания):** Инфраструктура и зависимости фиксируются **ТОЛЬКО** при наличии импортов/конфигов в коде.
   * **Zero Hallucinated Links (100% валидация ссылок):** Каждая markdown-ссылка `file:///...` должна вести на реальный найденный при сканировании файл.
   * **Zero-Touch детекция команд:** Субагент анализирует `package.json` (`scripts`), `Makefile`, `go.mod`, `Cargo.toml`, `pyproject.toml` и выявляет точные команды `build_cmd`, `lint_cmd`, `test_cmd`.
   * **Сохранение спецификации:** Файл сохраняется по пути `<service_path>/service_spec.md` (для фронтенда по шаблону `templates/frontend_spec.md`, для бэкенда/библиотек — `templates/service_spec.md`).

3. **Расширенный JSON-контракт возврата субагента:**
   ```json
   {
     "name": "Auth Service",
     "path": "services/auth-svc",
     "type": "backend",
     "language": "go",
     "description": "Регистрация, аутентификация, JWT токены, 2FA и управление сессиями.",
     "tech_stack": ["Go 1.22", "PostgreSQL", "NATS JetStream KV", "S3"],
     "dependencies": ["nats-kv", "postgres", "s3", "gamification-svc"],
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
3. **Генерация манифеста `.ngpowers/config.json`:**
   * Формирует `.ngpowers/config.json`, внося точные `buildCmd`, `lintCmd`, `testCmd` для каждого компонента.
4. **Валидация ссылок:** Проверяет отсутствие битых ссылок во всех созданных `.md` файлах.

---

### Шаг 5: Настройка хуков и Итоговый Отчет (Executive Summary Report)

1. **Правила и хуки:** Скопировать `GIGACODE.md` в корень и выполнить `python3 scripts/setup_hooks.py`.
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
- 📄 **Манифест:** [.ngpowers/config.json](file:///.ngpowers/config.json)
- 📜 **Кодекс правил:** [GIGACODE.md](file:///GIGACODE.md)
- 🛡️ **Git-хуки:** Pre-commit хук активирован
```
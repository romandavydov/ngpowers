---
name: ngpowers-project-bootstrapper
description: Инициализирует NGPowers на новом проекте, микросервисе или монорепозитории. Сканирует структуру, выявляет CodeStyle, генерирует config.json, service_spec.md и Git-хуки.
---

# Инициализатор проектов и сервисов (Project & Service Bootstrapper)

Этот навык позволяет ИИ-агенту быстро онбордиться в любой незадокументированный проект (одиночный бэкенд/фронтенд, библиотеку, монорепозиторий или воркспейс VSCode), сформировать манифест `.ngpowers/config.json`, живую спецификацию (`service_spec.md`) и настроить гейты качества.

---

## Процесс: Инициализация проекта/сервиса

### Шаг 1: Автоматическое определение топологии, стека и правил (Zero-Touch Inspection)

Перед началом опроса проведите молчаливое сканирование репозитория:

1. **Определение типа архитектуры проекта:**
   * **Monorepo / Workspace**: Наличие `go.work`, `turbo.json`, `pnpm-workspace.yaml`, `lerna.json` или папок `services/`, `apps/`, `packages/` с несколькими независимыми сборками.
   * **Single Backend Service**: Наличие в корне одного `go.mod`, `Cargo.toml`, `pom.xml`, `pyproject.toml` или `requirements.txt`.
   * **Single Frontend App**: Наличие в корне `package.json` с зависимостями `next`, `react`, `vite`, `vue`, `angular`, `svelte`.
   * **Library / SDK**: Репозиторий представляет собой переиспользуемый пакет/библиотеку.
2. **Поиск файлов правил кодинга команды:**
   * Проверьте наличие файлов: `CODESTYLE.md`, `CONVENTIONS.md`, `CONTRIBUTING.md`, `.editorconfig`, `GIGACODE.md`.
   * Если найден `CODESTYLE.md` или `CONVENTIONS.md`, зафиксируйте его относительный путь для конфигурации.
3. **Эвристический анализ Git:**
   * Выполните `git log -n 10 --oneline` и `git branch -a`.
   * Определите формат коммитов (например, `PROJ-123: msg` или `feat(scope): msg`) и именование основных веток (`master` / `main` / `develop`).

---

### Шаг 2: Уточняющее интервью (Протокол Grill-Me)

Задайте разработчику **только те вопросы**, которые не удалось выявить при автоматическом сканировании:

1. *"Какая ветка является целевой для слияния фич (например, `develop`, `master` или `main`)?"*
2. *"Какой паттерн коммитов и именования веток принят в команде: с ключом задачи (`PROJ-123: desc`) или Conventional Commits (`feat(scope): desc`)?"*
3. *"Если в проекте нет `CODESTYLE.md`, хотите ли вы сформировать его на основе анализа текущего кода?"*

---

### Шаг 3: Сохранение манифеста `.ngpowers/config.json`

Создайте директорию `.ngpowers/` и сформируйте файл конфигурации `.ngpowers/config.json`:

```json
{
  "version": "1.0.0",
  "projectStructure": "monorepo",
  "git": {
    "mainBranch": "master",
    "branchPattern": "{issueKey}_{shortDescription}",
    "commitPattern": "{issueKey}: {description}",
    "issueKeyRegex": "[A-Z]+-\\d+|TASK-\\d+"
  },
  "codestyle": {
    "docFile": "CODESTYLE.md",
    "buildCmd": "make build",
    "lintCmd": "golangci-lint run",
    "testCmd": "make test"
  },
  "components": [
    {
      "name": "catalog-svc",
      "path": "services/catalog-svc",
      "type": "backend",
      "language": "go",
      "specPath": "services/catalog-svc/service_spec.md"
    }
  ]
}
```

---

### Шаг 4: Формирование спецификаций (`service_spec.md`)

* **Для одиночных проектов:** Создайте референтный `service_spec.md` в корне.
* **Для монорепозитория:** 
  - В корне создайте `service_spec.md` как **Глобальный индекс спецификаций**.
  - Для каждого компонента создайте локальный `service_spec.md` по шаблону из `templates/service_spec.md` или `templates/frontend_spec.md`.

---

### Шаг 5: Настройка хуков и окружения

1. **Скопируйте системные правила:** Скопируйте `.ngpowers/GIGACODE.md` в корень репозитория как `GIGACODE.md`.
2. **Установите пре-коммит хук:**
   ```bash
   python3 scripts/setup_hooks.py
   ```
# NGPowers (Next Generation Powers)
> **Мультиагентный SDLC-фреймворк и инфраструктура гейтов качества нового поколения для ИИ-ассистентов разработчика**

[![Python](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](#)
[![Protocol](https://img.shields.io/badge/Protocol-FastMCP%20%7C%20GitOps-green.svg)](#)
[![Architecture](https://img.shields.io/badge/Architecture-Clean%20%26%20PSDD-purple.svg)](#)
[![License](https://img.shields.io/badge/License-MIT-orange.svg)](#)

**NGPowers** — это универсальный мульти-IDE модульный фреймворк жизненного цикла разработки (SDLC) и оркестрации. Он переводит процесс ИИ-разработки от неструктурированной генерации кода («vibe coding») к дисциплинированному, многофазному конвейеру ПО, управляемому гейтами качества, прагматичными спецификациями (PSDD), изолированными Git Worktree и экономией токенов.

---

## 🌟 Ключевые преимущества и технические достоинства

```mermaid
graph TD
    A[Идея / Задача] --> B[Фаза 0: Business Alignment]
    B --> C[Фаза 1: Pragmatic PRD & Architecture]
    C --> D[Фаза 2: Task Decomposition & Worktree Spawn]
    D --> E[Фаза 3: Parallel Coding & AST Context Slicing]
    E --> F[Фаза 4: QA, TDD Coverage & OWASP Security Gate]
    F --> G[Full Lifecycle Merge & Auto Archival]
```

### 1. 🚀 Изолированная параллельная разработка (Parallel Feature Dev)
* **Изоляция в Git Worktrees:** Каждая задача разворачивается в чистом воркспейсе `.ngpowers/workspaces/<branch>`, полностью исключая конфликты в основном репозитории.
* **Матричный дашборд и `--watch` режим:** Живой консольный дашборд статусов задач, фаз и модифицированных файлов с непрерывным мониторингом.
* **Детекция пересечений (Overlaps Check):** Предупреждает о модификации одних и тех же файлов несколькими агентами *до* выполнения merge.
* **Бесконфликтная архитектура спецификаций (Conflict-Free Specs):** ТЗ задач хранятся в изолированных папках (`docs/active/<task_id>/`), а дельта-агрегатор `sync_service_spec.py` автоматически объединяет Ground Truth ссылки при мердже без Git-конфликтов.
* **Автоматический авто-мердж (Full Lifecycle Merge):** Одной командой считывает целевую ветку из `config.yml`, валидирует Фазу 4, выполняет `git merge` и архивирует задачу.

### 2. ⚡ Экономия токенов и дозирование контекста (Token Efficiency)
* **Волновой срез контекста (Context Slicing):** Формирует сжатый фазовый промпт под текущий шаг (Phase 0..4), передавая агентам только необходимый контекст без лишних логов прошлых сессий.
* **AST-сжиматель кодовой базы (AST Summarization):** Удаляет внутреннюю реализацию методов из исходных файлов, оставляя лишь сигнатуры, типы и интерфейсы (сокращает размер крупных исходников на 60–85%).
* **Подсистема памяти Memory Bank:** Ведёт локальную операционную память в `.ngpowers/memory_bank/activeContext.md`, позволяя ИИ мгновенно возобновлять работу из компактного контекстного файла.
* **Предохранитель (Circuit Breaker):** Отслеживает неудачные попытки прохождения фаз в SQLite `state.db` и блокирует зацикливание при 5 ошибках подряд.

### 3. 🛠️ Рефакторинг и Brownfield-проекты (Brownfield Suite)
* **Реверс-генератор спецификаций (Reverse Spec Gen):** Сканирует старую кодовую базу с 0 документации (Go, TS, Py) и выстраивает `service_spec.md` с кликабельными ссылками.
* **Анализ радиуса поражения (Blast Radius Impact):** Определяет все места вызовов функции или структуры в проекте перед рефакторингом.
* **Защита от Scope Creep:** Предотвращает неконтролируемое разрастание рамок ТЗ, автоматически разрешая писать тесты, авто-моки и декомпозировать файлы внутри целевых компонентов.
* **Детектор архитектурного дрейфа (Spec Drift Detector):** Анализирует Git-историю коммитов и семантическое покрытие Ground Truth поинтеров, предупреждая о появившихся модулях без спеки.

### 4. 🛡️ Безопасность и TDD качество (Quality & Security Suite)
* **Контроль покрытия тестами (TDD Coverage Gate):** Измеряет покрытие тестами и требует >80% покрытия для новых модулей.
* **Сканер уязвимостей OWASP:** Ищет утечки секретов (AWS/JWT keys), SQL-инъекции и XSS перед мерджем.
* **Петля самоисправления (Self-Healing Loop):** При падении тестов автоматически локализует ошибку и выполняет до 3 попыток исправления.

### 5. ⚙️ Конфигурируемые Git-стратегии и экспресс-протоколы
* **Декларативный конфиг (`.ngpowers/config.yml`):** Полная поддержка любых Git-стратегий (`tracker_based`, `github_flow`, `gitflow`, `single_branch`) без жесткого хардкода веток.
* **Fast Track Protocol:** Выполнение микро-правок 1 строки/константы за 1 атомарный шаг без многостраничных PRD.
* **Emergency Hotfix Protocol:** Срочные аварийные заплаты по правилам репозитория с автоматической выгрузкой отчета Постмортем в `docs/archive/`.

---

## ⚖️ Сравнение методологий

| Возможность / Параметр | Традиционный SDD (Heavy Specs) | Парадигма Superpowers | **NGPowers (Pragmatic PSDD)** |
| :--- | :---: | :---: | :---: |
| **Подход к спецификациям** | Тяжелые дублирующие тексты | Без проектирования («vibe coding») | **PSDD (Pragmatic Pointer-based Specs)** с кликабельными поинтерами (`file:///`) |
| **Расход токенов на контекст** | Очень высокий (дрейф спек) | Высокий (загрузка истории чата) | **Минимальный** (Волновые срезы + AST-сжатие + Memory Bank) |
| **Изоляция кода** | Основная ветка репозитория | Ручной `git checkout` | **Изолированные Git Worktrees** + Портовый оффсет + Overlaps check |
| **Микро-правки (1 строка)** | Сложный фазовый цикл | Без контроля качества | **Fast Track Protocol** (1 атомарный шаг) |
| **Детекция расхождения спек** | Ручная | Отсутствует | **Architectural Spec Drift Detector** |
| **Безопасность и TDD** | Внешняя | Ручная | **Встроенный OWASP Scanner + TDD Coverage Gate (>80%)** |

---

## 🌐 Мульти-IDE совместимость и установка

NGPowers не привязан к одной IDE. Он снабжен универсальным менеджером жизненного цикла [install_agent_env.py](file:///scripts/install_agent_env.py):

```bash
# 1. Автоматическая установка под любую IDE (Cursor, GigaCode, Windsurf, Claude Code, VSCode):
python scripts/install_agent_env.py install

# 2. Бесшовное обновление навыков и правил (сохраняет пользовательский config.yml):
python scripts/install_agent_env.py update

# 3. Полное чистое удаление (без повреждения файлов проекта):
python scripts/install_agent_env.py uninstall
```

---

## 🔌 Инструменты FastMCP и Слеш-команды

NGPowers поставляется с единым сервером **FastMCP** ([mcp_server.py](file:///scripts/mcp_server.py)) и готовыми слеш-командами:

| FastMCP Tool | Назначение | Слеш-команда IDE |
| :--- | :--- | :--- |
| `ngpowers_spawn_worktree` | Спавн изолированного воркспейса и таски | `/ngpowers-worktree` |
| `ngpowers_merge_worktree` | Авто-мердж ветки в целевую из `config.yml` | `/ngpowers-worktree` |
| `ngpowers_fast_track` | Атомарная микро-правка 1 строки | `/ngpowers-fast-track` |
| `ngpowers_hotfix` | Срочный аварийный заплат и Постмортем | `/ngpowers-hotfix` |
| `ngpowers_validate_api_contract` | Сверка OpenAPI/Protobuf с роутами | `/ngpowers-api-contract` |
| `ngpowers_reverse_spec` | Реверс-сканирование легаси-кода | `/ngpowers-bootstrap` |
| `ngpowers_check_refactor_impact` | Оценка радиуса поражения рефакторинга | `/ngpowers-design` |
| `ngpowers_memory_bank` | Сверхлегкое возобновление памяти (~150 токенов) | `/ngpowers-plan` |
| `ngpowers_get_phase_context` | Волновой контекстный срез фазы SDLC | `/ngpowers-coder` |
| `ngpowers_compact_code` | AST-сжатие исходного кода (85% токенов) | `/ngpowers-coder` |
| `ngpowers_enforce_test_coverage` | Контроль покрытия тестами (>80%) | `/ngpowers-verify` |
| `ngpowers_security_owasp_scan` | Сканер уязвимостей и утечек секретов | `/ngpowers-verify` |
| `ngpowers_self_heal_loop` | Петля авто-исправления сбоев сборки | `/ngpowers-verify` |

---

## 📁 Идеальная чистота структуры папок

Кодовая база NGPowers организована по принципам **Clean Architecture**:
* **Корневой каталог `/scripts`:** Содержит ключевые утилиты ядра системы:
  * [mcp_server.py](file:///scripts/mcp_server.py) — Единый FastMCP сервер.
  * [load_config.py](file:///scripts/load_config.py) — Загрузчик конфигурации `.ngpowers/config.yml`.
  * [state_db.py](file:///scripts/state_db.py) — SQLite база состояния задач и предохранителей (Circuit Breaker).
  * [manage_worktree.py](file:///scripts/manage_worktree.py) — Диспетчер Git Worktree и авто-мерджа.
  * [pre_commit_gate.py](file:///scripts/pre_commit_gate.py) — Контекстный пре-коммит хук Git.
  * [setup_hooks.py](file:///scripts/setup_hooks.py) — Рекурсивный установщик Git-хуков.
  * [archive_task.py](file:///scripts/archive_task.py) — Архиватор завершенных задач.
  * [install_agent_env.py](file:///scripts/install_agent_env.py) — Менеджер установки и обновления фреймворка под любую IDE.
* **Каталог `rules/`:** Содержит локализованный протокол обогащения правил ([RULES.md](file:///rules/ngpowers/RULES.md) и [ngpowers.mdc](file:///rules/ngpowers.mdc)).
* **Каталог `skills/`:** Содержит **35 автономных навыков**, каждый из которых хранит свои узкопрофильные скрипты внутри собственной папки `skills/<skill_name>/scripts/`.

---

## 📄 Лицензия

MIT License © 2026 Roman Davydov <roman@ngpowers.dev>.

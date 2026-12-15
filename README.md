# NGPowers (`v2.0.0`) — Модульный фреймворк Agentic PDLC & AI-PSLC

**NGPowers** — вендоро- и проектонезависимый инженерный фреймворк и единый CLI (`ngpowers` / `ngp`) на архитектуре **Micro-Kernel + Composable Domain Packs** для управления полным жизненным циклом разработки (PDLC) и эксплуатации (AI-PSLC) с участием ИИ-агентов.

Подходит как для одиночных сервисов и стартапов (`Lite` трек / `Solo`), так и для мультистековых команд и многорепозиторных платформ (`Standard` / `Strict` + `NGPowers Spec Store` + `Portfolio Radar`).

Поддерживаемые среды и редакторы: **Cursor**, **Claude Code**, **Google Antigravity (Gemini)**, **Windsurf**, **OpenCode / Codex CLI**, **Qwen**, **VS Code** (а также опциональный адаптер **GigaCode**).

> [!TIP]
> **Документация, разбор плюсов и реальные кейсы (`docs/`):**
> * [docs/README.md](docs/README.md) — главный навигатор документации и карта сценариев
> * [docs/benefits-and-architecture.md](docs/benefits-and-architecture.md) — плюсы фреймворка в деталях, цифры экономии контекста и внутренняя механика работы
> * [docs/adoption-modes.md](docs/adoption-modes.md) — частичное (`PDLC` / `PSLC`) vs полное (`E2E`) внедрение и выбор из 10 пресетов
> * [docs/README.md#практические-кейсы-использования](docs/README.md#практические-кейсы-использования) — 10 пошаговых кейсов (от Solo Lite и AI PO до CISO v3.0, Events и Lean Harness)

---

## Модульные пакеты и пресеты установки (`Profile Manager`)

При подключении к проекту (`ngpowers init` / `ngpowers install --preset <name>`) пользователь выбирает контур, уровень строгости, область установки (`project` vs `global`) и стеки:

| Пакет / Слой | Назначение | Основные компоненты |
| :--- | :--- | :--- |
| **`core` (Микроядро)** | Конфигурация `v2.0`, адаптивный инсталлятор, `Flow Engine`, встроенный `Policy/ACP Engine`, `Guardrails`, `State DB` (`WAL`) & `Audit Chain`, Lean Harness (`Hooks`, `Context Audit`, `Hygiene`, `Harness Eval`) | `load_config.py`, `profile_manager.py`, `flow_engine.py`, `policy_engine.py`, `acp_gate.py`, `execution_backend.py`, `mcp_server.py`, `agy_hooks.py`, `context_audit.py`, `hygiene.py`, `harness_eval.py`, `run_compact.py` |
| **`pdlc` (Разработка)** | Живые и дельта-спецификации SDD 2.0 (`validate-spec`, `spec-diff`, `Spec Store`), `Intent-lite`, `Worktrees`, `Context Slice`, `Traceability`, `Test Honesty` | `validate_spec.py`, `spec_diff.py`, `spec_store.py`, `manage_worktree.py`, `traceability_engine.py`, `validate_test_honesty.py` |
| **`pslc` (Эксплуатация)** | Операционный триаж `<40` строк, исполняемые YAML Runbooks, Canary-брейкер, `Knowledge Mesh`, No-AI учения | `ops_triage.py`, `runbook_engine.py`, `drill_tracker.py`, 7 навыков `ngpowers-pslc-*` |
| **`bridge` (Бесшовный мост)** | Двусторонний контракт: `OpsReadinessPackage` (PDLC -> PSLC) и `OpsFeedbackEvent -> [ADDED] SCN-OPS-*` (PSLC -> PDLC) | `pslc_bridge.py` (транспорты `local_db`, `file_exchange`, `spec_store`) |
| **`stacks/*` & `org`** | Чистые языковые паки (`go`, `rust`, `csharp`, `frontend`, `python`, `sql`, `playwright-e2e`), opt-in аддоны, `ONTOLOGY.yml`, DORA/Bus-Factor & `Portfolio Radar` | `triage_*.py`, `metrics_exporter.py`, `semantic_context.py`, `portfolio_radar.py` |
| **`addons: events`** | Ортогональный событийный аддон (`--events on\|off`): Tier 2 Pull-First демон без автозапуска ОС, `builtin_analyzer`, дашборд бэклога (`P4`), дедупликация, `Event Doctor` и `NO SYNTHETIC IN PROD` | `event_config.py`, `event_store.py`, `event_dedup.py`, `event_doctor.py`, `event_connectors.py`, `event_daemon.py`, `event_analyzer.py`, `event_dashboard.py`, `event_cli.py`, 2 навыка `ngpowers-events-*` |

### 10 готовых пресетов (`53` навыка, `7–13` compact / до `76` full MCP-инструментов)

| Пресет | Контур | Глубина / Уровень ACP | Навыков | Профиль MCP (compact / full) | Когда выбирать |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `pdlc-lite` | `pdlc` | `lite` | 10 | `pdlc` (11 / 53) | Стартап, пет-проект, `Intent-Lite`, `Fast Track`, `Hotfix`, `ngpowers-run` + Risk-Adaptive CISO |
| `pdlc-discovery` | `pdlc` | `standard` (`discovery`) | 14 | `pdlc` (11 / 53) | AI Product Owner (`Phase -1`), декомпозиция, `Purpose`, `Design`, CISO Threat Model, `ngpowers-audit` |
| `pdlc-delivery` | `pdlc` | `standard` (`delivery`) | 18 | `pdlc` (11 / 53) | Реализация и верификация по уже готовым спецификациям (`ngpowers-run`) + CISO v3.0 + `ngpowers-audit` |
| `pdlc-standard` | `pdlc` | `standard` | 24 | `pdlc` (11 / 53) | Сбалансированный полный PDLC (Фазы -1..4) + CISO Maximum by Default + `ngpowers-audit` |
| `pdlc-strict` | `pdlc` | `strict` | 25 | `pdlc` (11 / 53) | Строгие гейты SDD, RFC-2119, Evidence Gate, обязательный `accountable_human` |
| `pslc-advisory` | `pslc` | `R1` | 10 | `pslc` (7 / 34) | Read-only триаж инцидентов и анализ runbook без изменений |
| `pslc-supervised` | `pslc` | `R2` | 11 | `pslc` (7 / 34) | Runbooks и операции с обязательным HITL-подтверждением |
| `pslc-autonomous` | `pslc` | `R4` | 11 | `pslc` (7 / 34) | Доверенная автономия Ops-действий с canary-демоцией и Kill-Switch |
| `e2e-standard` | `e2e` | `standard` / `R2` | 31 | `e2e` (12 / 70; +events: 13 / 76) | Полная связка Product Discovery + PDLC + CISO v3.0 + AI-PSLC + `bridge` (+ опц. `events`) |
| `e2e-strict` | `e2e` | `strict` / `R3` | 32 | `e2e` (12 / 70; +events: 13 / 76) | Enterprise E2E со строгим Policy Engine, `Spec Store` и OTel (+ опц. `events`) |

> По умолчанию `include_admin_skills: false` скрывает `5` редких мета-навыков (`pack: admin`: `bootstrap`, `update`, `agent-installer`, `diagnostics`, `skill-creator`), `agent_roster: lean` монтирует `≤ 4` релевантных ролевых субагентов (во всех IDE; `full` — все `9`), а `mcp_mode: compact` сжимает поверхность MCP до `7–13` фасадов (`pslc=7`, `pdlc=11`, `e2e=12`, `+1` с `--events on`). При `--mode full` доступны профили `pdlc` (53), `pslc` (34) и `e2e` (70; `76` с `--events on`). Подробнее о выборе пресета и поэтапном внедрении — в [docs/adoption-modes.md](docs/adoption-modes.md).

---

## Содержание

1. [Архитектура путей и принцип работы (`FRAMEWORK_ROOT` и `PROJECT_ROOT`)](#1-архитектура-путей-и-принцип-работы-framework_root-и-project_root)
2. [Установка и подключение к проекту](#2-установка-и-подключение-к-проекту)
3. [Рабочий цикл разработки (SDLC Lifecycle)](#3-рабочий-цикл-разработки-sdlc-lifecycle)
4. [Ключевые возможности, улучшения и за счет чего они достигаются](#4-ключевые-возможности-улучшения-и-за-счет-чего-они-достигаются)
5. [Справочник команд CLI (`ngpowers` / `ngp`)](#5-справочник-команд-cli-ngpowers--ngp)
6. [Инструменты сервера FastMCP](#6-инструменты-сервера-fastmcp)
7. [Структура фреймворка и целевого проекта](#7-структура-фреймворка-и-целевого-проекта)

---

## 1. Архитектура путей и принцип работы (`FRAMEWORK_ROOT` и `PROJECT_ROOT`)

Фреймворк спроектирован так, чтобы его можно было склонировать в одну произвольную директорию на диске, а устанавливать и использовать — в любых проектах с любой глубиной вложенности папок без конфликтов импортов и относительных путей:

* **`FRAMEWORK_ROOT` (Путь до фреймворка):** директория, где расположен сам NGPowers (`scripts/`, `skills/`, `rules/`, `templates/`). Определяется автоматически через `FRAMEWORK_ROOT` / `NGPOWERS_ROOT`, при локальной разработке из git-клона, а при не-editable установке (`pip install .`) — через `share/ngpowers` в `sys.prefix` / `sys.base_prefix` / `site.getuserbase()`.
* **`PROJECT_ROOT` (Путь к целевому проекту):** корневая директория разрабатываемого проекта, в которой размещены `.ngpowers/config.yml` и база состояния `.ngpowers/state.db`. Определяется двухпроходным поиском вверх от `cwd` (или явно через `--dir` / `PROJECT_ROOT`). При этом глобальные домашние каталоги `$HOME/.ngpowers` и `$NGPOWERS_HOME` намеренно игнорируются, чтобы глобальная установка (`--scope global`) никогда не перехватывала вложенные Git-репозитории. Вызов из подпапок сервисов или из `Git Worktree` всегда корректно находит общий `state.db` проекта.
* **Безопасность путей и имён (`validate_safe_identifier`, `ensure_within_root`):** все `task_id`, `runbook_id`, артефакты и имена Git-веток проходят проверку от Path Traversal и инъекций команд до файловых и Git-операций.
* **Изоляция пространств имен:** все навыки фреймворка имеют префикс `ngpowers-*`, а инструменты MCP — префикс `ngpowers_*`. Это исключает пересечения с глобальными плагинами или сторонними правилами в IDE.

```mermaid
flowchart LR
    subgraph FW["FRAMEWORK_ROOT (Репозиторий NGPowers)"]
        CLI["CLI: ngpowers / ngp"]
        MCP["FastMCP Server"]
        CORE["scripts/*.py + skills/*/scripts/*.py"]
         ASSETS["skills/ • rules/ • templates/"]
    end

    subgraph PRJ["PROJECT_ROOT (Целевой проект на любой глубине папок)"]
        CFG[".ngpowers/config.yml"]
        DB[".ngpowers/state.db"]
        MEM[".ngpowers/memory_bank/"]
        WT[".ngpowers/workspaces/<branch>/"]
        SPECS["service_spec.md • specs/*.spec.md"]
        DOCS["docs/epics/ • docs/active/ • docs/archive/"]
    end

    CLI -->|FRAMEWORK_ROOT + PROJECT_ROOT| CORE
    MCP -->|FRAMEWORK_ROOT + PROJECT_ROOT| CORE
    ASSETS -.->|Симлинки / Junctions| PRJ
    CORE -->|Чтение / Запись| DB
    CORE -->|Управление| WT
```

---

## 2. Установка и подключение к проекту

### Шаг 1. Установка CLI фреймворка (один раз в систему)

Склонируйте репозиторий NGPowers и установите CLI-пакет (обычной установкой или в editable-режиме; для реального stdio-транспорта FastMCP добавьте опциональную зависимость `[mcp]`, а для внешнего гибридного аудита навыков — `[audit]`):

```bash
git clone <repo-url> NGPowers
cd NGPowers

# Рекомендуемый вариант для разработки/обновлений из git-клона (+ FastMCP SDK; опционально [mcp,audit])
pip install -e ".[mcp]"

# Или автономный wheel без -e (все ассеты skills/rules/templates попадают в share/ngpowers/)
pip install ".[mcp]"

# Проверка версии CLI
ngpowers --version
```

После этого в любом терминале станут доступны команды `ngpowers` и короткий алиас `ngp`.

### Шаг 2. Подключение NGPowers к целевому проекту

Перейдите в папку вашего проекта или укажите путь к ней через `--dir`:

```bash
# 7-шаговый интерактивный мастер (контур, глубина, scope/команда, стеки/аддоны, IDE, тестирование, PO/observability)
ngpowers init --dir /path/to/your/project

# Неинтерактивная установка пресетом (project или global scope в ~/.ngpowers / NGPOWERS_HOME)
ngpowers install --dir /path/to/your/project --preset e2e-standard --scope global --env cursor antigravity --non-interactive

# Переключение пресета / состава IDE без потери config.yml и state.db
ngpowers reconfigure --dir /path/to/your/project --preset pdlc-standard --env cursor vscode
```

При установке инсталлятор:
1. Создает структуру `.ngpowers/` (`config.yml`, `profile.yml`, `state.db` в `WAL`-режиме, `memory_bank`, `workspaces`, `reports`).
2. Монтирует **селективные Directory Junctions по каждому включенному навыку** из `skills/catalog.yml` (в `--scope global` складывает их в `$NGPOWERS_HOME/skills` и `~/.agents/skills`), чистит отключённые ссылки при `update`/`reconfigure` и монтирует `agent_roster: lean` (`≤ 4` ролевых субагентов под активный стек по умолчанию для всех IDE). Для `--env antigravity` профили субагентов в `.agents/agents/ngpowers-*.md` (и `~/.agents/agents/` при `--scope global`) генерируются с явным frontmatter (`subagent: true`, `mainAgent: false` и least-privilege `tools:` — с правами записи/запуска для `backend-dev`, `frontend-dev`, `dba`, `qa` и без `edit_file`/`write_file` для ролей аудита и аналитики), тогда как `.ngpowers/agents/` и другие IDE сохраняют канонический формат.
3. Обновляет управляемый блок маршрутизации `Требование -> Компонент -> Команда проверки` в корневой точке входа выбранной IDE (`AGENTS.md`, `GEMINI.md`, `CLAUDE.md` и др.) и управляемый блок `# >>> NGPowers managed ignores` в `.gitignore`.
4. Генерирует `.vscode/mcp.json` с обоими стандартными ключами (`"mcpServers"` + `"servers"`) под выбранный профиль (`pdlc` / `pslc` / `e2e`), для Antigravity (`--env antigravity`) дополнительно создаёт `.agents/plugins/ngpowers-mcp/mcp_config.json` (`--mode compact` по умолчанию) и `.agents/plugins/ngpowers-mcp/hooks.json` (`SessionStart` + `PreToolUse`, управляется через `hooks.enabled`), сохраняя пользовательские MCP-серверы, и ставит Git-хуки (`pre-commit`, `post-checkout`, `post-merge`).

### Шаг 3. Первичная инициализация проекта (`/ngpowers-bootstrap`)

В чате с ИИ-агентом вызовите навык `/ngpowers-bootstrap` (или для быстрого сканирования из консоли выполните `ngpowers reverse-spec --dir .`). Агент проанализирует структуру репозитория, определит стек, команды сборки и стратегию ветвления Git, уточнит желаемую детализацию спецификаций, сгенерирует живые спецификации (`service_spec.md`) и активирует Git-хуки (`ngpowers setup-hooks`).

### Обслуживание окружения

```bash
# Проверка целостности установки, путей, БД и симлинков
ngpowers doctor --dir /path/to/your/project

# Безопасное обновление ссылок, хуков и MCP без перезаписи пользовательского config.yml
ngpowers update --dir /path/to/your/project

# Чистое удаление интеграции NGPowers (сохраняет код, state.db, кастомные .gitignore/.vscode/mcp.json)
ngpowers uninstall --dir /path/to/your/project
```

---

## 3. Рабочий цикл разработки (SDLC Lifecycle)

NGPowers адаптирует глубину процесса под масштаб задачи, чтобы не создавать лишней документации на простых правках и обеспечивать строгий контроль на крупных изменениях.

```mermaid
flowchart TD
    REQ["Входящая задача / ТЗ"] --> TRIAGE{"Оценка масштаба"}
    
    TRIAGE -->|"<= 50 LOC, 1-2 файла"| FT["Fast Track (ngpowers fast-track)"]
    TRIAGE -->|"Аварийный сбой"| HF["Hotfix + Postmortem (ngpowers hotfix)"]
    TRIAGE -->|"Эпик / крупное ТЗ"| DEC["Декомпозиция (/ngpowers-decompose)"]
    TRIAGE -->|"Одиночная фича (Lite / Standard)"| RUN["Единый раннер (/ngpowers-run) или Фаза 0"]

    DEC -->|"Нарезка на вертикальные срезы + DAG волн"| SUB["Автономные спеки подзадач (docs/epics/...)"]
    SUB -->|"run-preflight + activate-subtask (track=epic_slice)"| P3

    RUN -->|"Lite: purpose.md + task.md / Standard: Фазы 0-2"| P0["Фаза 0: Purpose (/ngpowers-purpose)"]
    P0 -->|"purpose.md + Grill-Me опрос"| P1["Фаза 1: Design (/ngpowers-design)"]
    P1 -->|"prd.md + API/DB контракты + Delta Spec"| P2["Фаза 2: Plan (/ngpowers-plan)"]
    P2 -->|"task.md + Impact Analysis + Worktree Spawn"| P3["Фаза 3: Coder (/ngpowers-coder)"]
    P3 -->|"Код в Worktree + Fast-Lint + Scratchpad/ADR"| P4["Фаза 4: Verify (/ngpowers-verify)"]
    P4 -->|"Diff-First Verify + Traceability + Review + Security + Spec Sync"| ARCH["Слияние волны/ветки и Архивация (docs/archive/)"]
```

### Декомпозиция крупных задач, волны и единый раннер (`/ngpowers-decompose`, `/ngpowers-run`)
* **Мультиролевой анализ:** ТЗ и текущая кодовая база (`As-Is vs To-Be`) анализируются с 5 сторон: Product Owner (отсечение лишнего, метрики), Business Analyst (сценарии, конечные автоматы FSM, краевые случаи), Systems Analyst / Architect (контракты API, таблицы и индексы БД, идемпотентность), Backend/Frontend Lead (разделение слоев, состояния UI), Team Lead (нарезка на PR-инкременты).
* **Разрешение серых зон (`/ngpowers-grill-me`):** если в требованиях есть противоречия или неопределенность, агент задает 3–6 предметных вопросов с вариантами решений до начала генерации файлов. Вопросы о том, что уже видно в коде репозитория, не задаются.
* **Двухуровневая структура без дублирования (`track=epic_slice`):** создается один мастер-документ эпика (`epic_decomposition.md` с графом зависимостей волн `Wave 0 -> Wave 1 -> Wave N`) и самодостаточные файлы подзадач (`tasks/<TASK-ID>_<slug>.md`). При активации (`ngpowers activate-subtask --epic <EPIC-ID> --task <TASK-ID>`) создаётся только компактный `task.md` со ссылкой `source_spec` на спеку эпика без переписывания `purpose.md` и `prd.md`, а для артефактов всех фаз задаются бюджеты размера `documentation.size_budgets` (`purpose <= 8 KB`, `prd <= 18 KB`, `task <= 8 KB`, `walkthrough <= 8 KB`).
* **Планировщик волн и Pre-Flight сверка реальности (`/ngpowers-run`):** перед стартом подзадачи или волны команда `ngpowers run-preflight` (`--epic <E> [--wave <N>]` или `--task <T>`) проверяет актуальность ссылок (`missing_files`), коммиты по целевым файлам после создания спека (`touched_spec_files_commits`), активные lockstep-зависимости (`--link-task`) и собирает бесконфликтные параллельные батчи с учётом лимита `circuit_breaker.max_parallel_dev_subagents` (по умолчанию `3`).

### Стандартный цикл (Фазы 0–4)
1. **Фаза 0 — Концепт и бизнес-цели (`/ngpowers-purpose`):**
   Формируется `purpose.md` с описанием проблемы, пользовательских сценариев, ограничений (`Out-of-Scope`) и критериев приемки (`Definition of Done`). Проверяется валидатором `ngpowers validate-purpose`.
2. **Фаза 1 — Архитектура и технический проект (`/ngpowers-design`):**
   Формируется `prd.md` с диаграммой топологии Mermaid C4, контрактами REST/gRPC/Event, изменениями схемы БД, конечным автоматом (FSM), моделью угроз STRIDE и секцией дельты спецификаций (`[ADDED] / [MODIFIED] / [REMOVED]`). Все ссылки на существующие файлы проверяются на физическое наличие на диске (`ngpowers validate-prd`).
3. **Фаза 2 — Планирование и анализ затронутого кода (`/ngpowers-plan`):**
   При изменении существующих функций или структур запускается `ngpowers check-refactor-impact --symbol <Name>`. Формируется чек-лист `task.md` с указанием целевых файлов и маркеров `[Parallel Subagent]` для независимых задач бэкенда и фронтенда (`ngpowers validate-plan`).
4. **Фаза 3 — Разработка в изолированном воркспейсе (`/ngpowers-coder`):**
   * Создается изолированное рабочее дерево Git: `ngpowers worktree spawn <branch> --task-id <ID>`.
   * Агент запрашивает только релевантный срез контекста (`ngpowers context-slice --task <ID> --phase 3`) и читает крупные файлы (> 300 строк) через скелетонизатор (`ngpowers repo-skeletonizer <file>`).
   * После сохранения файлов выполняется быстрая проверка синтаксиса и компиляции (`ngpowers fast-lint <file>`).
   * Промежуточные заметки сохраняются в черновик задачи (`ngpowers scratchpad`), а принятые технические решения — в журнал `Micro-ADR` (`ngpowers task-lifecycle record-adr`).
   * Валидатор `ngpowers validate-coder` проверяет, что изменения не вышли за рамки заявленных в `prd.md` файлов (`validate-delta-compliance`).
5. **Фаза 4 — Верификация, синхронизация спецификаций и архивация (`/ngpowers-verify`):**
   * Проверяется прохождение тестов, TDD-покрытие (`ngpowers enforce-coverage`) и матрица трассируемости требований (`ngpowers traceability --specs-dir <dir> --tests-dir <dir>`).
   * Запускается автоматизированное ревью диффа (`ngpowers code-review`) и сканирование безопасности (`ngpowers owasp-scan`).
   * Дельта спецификаций накатывается в живую документацию сервиса (`ngpowers sync-delta-spec` и обновление `service_spec.md`).
   * Генерируется итоговый отчет `walkthrough.md`, проверяется гейт `ngpowers validate-verify`, ветка сливается в целевую (`ngpowers worktree merge <branch>`), а артефакты задачи переносятся в квартальный архив `docs/archive/YYYY/QX/` (`ngpowers archive --task <ID>`).

### Ускоренные режимы (Fast Track и Hotfix)
* **Fast Track (двухфазный `--action start | close`):** для правок `<= 50` LOC (1–2 файла: опечатка, константа, конфиг) без `purpose.md` и `prd.md`, включая polyrepo-проекты с автовыводом целевого репозитория по `--file` или явным `--repo-dir`:
  `ngpowers fast-track --action start --desc "..." --file <path> [--repo-dir <comp>] --task FAST-1` -> правка -> `ngpowers fast-track --action close --task FAST-1` (авто-проверка синтаксиса, авто-коммит, слияние и удаление worktree без `--force`).
* **Hotfix (двухфазный `--action start | close`):** для экстренного исправления бага с автогенерацией постмортема и обратной связью в `OpsFeedbackEvent`:
  `ngpowers hotfix --action start --desc "..." --task HOTFIX-1` -> патч -> `ngpowers hotfix --action close --task HOTFIX-1 --root-cause "..." --resolution "..."`.

Подробнее о каждом сценарии — в каталоге практических кейсов [docs/cases/](docs/README.md#практические-кейсы-использования).

---

## 4. Ключевые возможности, улучшения и за счет чего они достигаются

### 4.1. Экономия токенов и защита контекстного окна от переполнения
Вместо загрузки в промпт всей документации проекта и многостраничных логов компилятора в NGPowers применяется четырехуровневая фильтрация контекста:
* **Фазовый и ролевой срез (`context_slice.py`):** при переходе на новую фазу скрипт извлекает из `purpose.md`, `prd.md` и `task.md` только те разделы, которые нужны текущей роли (например, фронтенд-субагент получает UI-контракты и маршруты API, но не получает DDL-миграции БД).
* **AST-скелетонизация кода (`repo_skeletonizer.py` и `compact_code_context.py`):** для файлов размером более 300 строк парсер (на базе `ast` для Python и структурных анализаторов для Go, Rust и TypeScript/JS) оставляет только импорты, определения типов/интерфейсов/трейтов и сигнатуры функций с докстрингами, скрывая тела методов. Это сокращает объем читаемого файла на 70–85%.
* **Скрипты триажа вывода (`triage_go.py`, `triage_rust.py`, `triage_frontend.py`, `triage_qa.py`, `triage_db.py`, `triage_security.py`):** запускают сборку, линтеры и тесты в фоновом режиме, отбрасывают успешные строки и возвращают в контекст агента компактный JSON только с первыми 3 критическими ошибками (`файл -> строка -> сообщение`).
* **Транзакционная передача состояния через SQLite (`WAL` в `.ngpowers/state.db`):** субагенты передают результаты работы (`handoffs`), дефекты, уязвимости и попытки фаз (`phase_attempts`) через SQLite с единой схемой и `busy_timeout=30000`, не пересылая друг другу историю диалога.

> Подробный разбор всех 9 инженерных преимуществ и таблица экономии токенов — в [docs/benefits-and-architecture.md](docs/benefits-and-architecture.md).

### 4.2. Живые спецификации (Living & Capability Specs) и отсутствие рассинхронизации с кодом
Документация в проекте поддерживается в актуальном состоянии как часть процесса сдачи кода:
* **Гибкая топология спецификаций:** поддерживается как единый файл `service_spec.md` на сервис, так и модульная декомпозиция по бизнес-возможностям (`<service>/specs/<capability>.spec.md`) с корневым мастер-индексом и Mermaid-диаграммой связей.
* **Механизм Delta Specs (`sync_delta_spec.py`) и режим Current State Only:** в процессе задачи агент не переписывает глобальную спецификацию целиком, а описывает дельту (`[ADDED]`, `[MODIFIED]`, `[REMOVED]`, либо `[DEPRECATED]` только на время sunset-окна). Эти флаги — **директивы обновления** базовой спеки, а не записи ченджлога: при закрытии задачи `sync_delta_spec.py` добавляет новое, перезаписывает изменённое на месте и физически удаляет `[REMOVED]`-сценарии, а `sync_service_spec.py` обновляет или удаляет строки топологии в `service_spec.md`. История изменений внутри живой спеки не ведётся (историю хранит Git, обоснование решений — `Micro-ADR`, релизные заметки — `CHANGELOG.md`).
* **Контроль ссылок, дрейфа и анти-слоп (`detect_spec_drift.py`, `validate_prd.py`, `check_doc_slop.py`):** валидаторы проверяют, что каждая ссылка `file:///...` в документации указывает на реально существующий файл, отслеживают появление новых пакетов или эндпоинтов, не отраженных в `service_spec.md`, и проверяют артефакты (`ngpowers check-doc-slop`, навык `ngpowers-doc-craft`) на канцелярит, кальки и голословные утверждения.
* **Обратное документирование (`reverse_spec_gen.py` и `/ngpowers-artifact-reverse-generator`):** позволяет автоматически построить первичные спецификации по уже написанному коду или `git diff` при подключении к легаси-проекту.

### 4.3. Изолированная параллельная разработка в Git Worktrees
* **Полная изоляция веток и polyrepo-гарды (`manage_worktree.py`):** каждая задача выполняется в отдельном каталоге `.ngpowers/workspaces/<branch>`. В polyrepo-воркспейсах гарды не допускают случайного спавна от корневого репо мимо целевого сервиса (`--repo-dir`), а lockstep-зависимости передаются через `--link-task <comp>=<dep>`.
* **Автоматическая подготовка среды и общие кэши:** при создании ворктри скрипт изолирует `node_modules` согласно `worktrees.node_modules_mode` (по умолчанию `"auto"` — CoW / многопоточные hardlinks с fallback на копирование), пробрасывает Python `.venv`/`venv` и Go `vendor` через Directory Junctions/симлинки, настраивает общие кэши сборки Rust (`CARGO_TARGET_DIR` / `sccache`, включая вложенные Cargo workspace монорепозиториев) и копирует локальные `.env`-файлы со смещением портов.
* **Поддержка монорепозиториев, Sparse-Checkout и волнового слияния:** флаги `--service <name> --sparse` при `worktree spawn` разворачивают только нужные подкаталоги сервиса, а `ngpowers worktree merge-wave --tasks <ID1,ID2>` координирует пакетное слияние и очистку параллельной волны.
* **Раннее обнаружение конфликтов (`ngpowers worktree overlaps`):** скрипт сопоставляет `git diff` всех активных ворктри и заранее предупреждает, если две параллельные задачи изменяют одни и те же файлы.

### 4.4. Двухконтурная память и сохранение архитектурного контекста
* **Долговременный контур проекта (`memory_bank.py` & `task_lifecycle.py`):** хранит текущий фокус в `.ngpowers/memory_bank/activeContext.md`, а принятые архитектурные решения — в журнале `decisions.md` / `docs/adr/` (Micro-ADR: проблема, выбранное решение, последствия). Это позволяет новому агенту в следующей сессии понимать, почему код устроен именно так.
* **Кратковременный черновик задачи (`scratchpad_manager.py`):** предоставляет каждой задаче изолированный файл заметок (гипотезы, промежуточные результаты отладки), который автоматически очищается при архивации задачи и не загрязняет общую память проекта.

### 4.5. Многоступенчатый контроль качества, TDD и безопасность
* **Двунаправленная матрица трассируемости (`traceability_engine.py`):** связывает требования из `purpose.md` и `prd.md` с конкретными файлами реализации и тестовыми функциями (`test_*`, `Test*`, `it(...)`), выявляя требования без тестов и файлы, измененные вне рамок ТЗ (Scope Creep).
* **Контроль TDD, покрытия и честности тестов (`enforce_test_coverage.py` + `validate_test_honesty.py`):** проверяет наличие модульных тестов, порог покрытия и отсутствие фейковых антипаттернов (`Skip`, тесты без ассертов), а красный тест до реализации фиксируется через `ngpowers_verify_red_test`.
* **Декларативные политики, ACP `R0–R5` и Guardrails (`policy_engine.py`, `acp_gate.py`, `execution_backend.py`):** 6 встроенных политик (`POL-SEC/ARCH/QUAL/GOV/OPS/PROD-001`), валидация ISO-даты `YYYY-MM-DD` в `risk_acceptance`, тампер-очевидная хэш-цепь `.ngpowers/audit.jsonl`, `GuardrailsMiddleware` и единый ACP Kill-Switch (`acp revoke --scope all`) на всех CLI и MCP-инструментах.
* **Генерация каркасов E2E-тестов (`e2e_generator.py`):** преобразует сценарии `Given / When / Then` из `prd.md` в готовые шаблоны тестов Playwright (`.spec.ts`).
* **Независимое ревью в режиме «Адвокат дьявола» (`run_code_review.py`):** анализирует `git diff` перед слиянием на предмет проглатывания ошибок (`_ = err`, пустые `catch`), отсутствия таймаутов контекста, удаления существующих тестов или добавления необоснованных директив `nolint`.
* **Встроенный сканер безопасности (`security_owasp_scan.py`):** проверяет код на утечки API-ключей, токенов, приватных ключей и номеров карт (с проверкой алгоритмом Луна), SQL/LDAP/Command-инъекции, отключение проверки TLS (`InsecureSkipVerify`), небезопасные настройки JWT и использование `:latest` в `Dockerfile`, распознаёт тестовые модули Rust (`tests.rs`, `*_test.rs`), безопасно маскирует встроенные `#[cfg(test)]` блоки и корректно сканирует внутри `.ngpowers/workspaces/*` worktree.
* **AST Diff-Mutation Testing (`mutation_runner.py`):** мутирует только изменённые строки с AST-сужением импортируемых тестов, автоподхватом `.ngpowers/mutation.yml`, лимитами `--baseline-timeout` / `--max-duration` и поддержкой ratchet-бейзлайна.
* **Diff-First верификация и Risk-Adaptive CISO (`security.risk_adaptive: true`):** `validate-verify`, `test-honesty` и `detect-spec-drift` в первую очередь проверяют изменённые файлы из `git diff` задачи (ускоряя фидбек и исключая шум по легаси-коду), а CISO-контур автоматически масштабирует глубину аудита: `maximum` (ASVS L3 6 фаз) на высокорисковых диффах (`high_risk_path_patterns`: auth/iam/crypto/sql/k8s/trading/удалённые проверки) и `balanced`/`minimal` на низкорисковых правках UI/документации.
* **Гибридный аудит безопасности и качества навыков (`skill_audit.py`):** объединяет встроенный движок `SPEC/ERR/HON/SEC` и внешние сканеры (`SkillSpector`, `cisco-skill-scanner`), контролирует целостность по SHA-256 lockfile (`skills/skill-audit-lock.json`), исключает пользовательские каталоги `data/` в локальных скиллах и встраивается в опциональный `.githooks/pre-push` гейт.
* **Предохранитель от зацикливания (Circuit Breaker) и самоисправление (`self_heal_runner.py`):** все попытки прогона тестов и правок фиксируются в `state.db`. Если агент совершает 5 безуспешных попыток подряд с одной и той же ошибкой, срабатывает предохранитель, останавливающий бесконечный цикл правок и формирующий сводку для разработчика.

### 4.6. Самодиагностика и аналитика процесса (SDLC Diagnostics & Analytics)
* **Детектор рассинхронизаций (`diagnose_sdlc.py`):** находит зависшие или брошенные ворктри, задачи, заархивированные без удаления рабочей папки, и осиротевшие записи в `state.db`, предлагая безопасное автоисправление (`ngpowers diagnose --fix-all`).
* **Локальные HTML-отчеты и дашборд (`state_db.py` + `agent_telemetry.py`):** генерирует автономные HTML-отчеты по отдельной фиче (`sdlc_report_<task_id>.html`) для прикрепления к PR/MR, а также общий дашборд проекта (`sdlc_dashboard.html`) с таймлайном фаз, статистикой дефектов и рейтингом наиболее часто ломающихся файлов (Hotspot File Radar).

### 4.7. Lean Harness (`v2.0.0`): Turn-0 бюджет, хуки Antigravity, гигиена и Harness Eval
* **Сверхлёгкий Turn-0 профиль (`mcp_mode: compact`, `agent_roster: lean`, `include_admin_skills: false`):** снижает накладные расходы стартового контекста за счёт `7–13` доменных MCP-фасадов со строгим `Literal` enum `action`, `≤ 4` стековых профилей субагентов во всех IDE и скрытия `5` редких `admin`-навыков по умолчанию.
* **Детерминированные хуки Antigravity и анти-поллинг (`agy_hooks.py`):** `.agents/plugins/ngpowers-mcp/hooks.json` (`SessionStart` и `PreToolUse`) выдаёт сжатую сводку активных задач/ворктри, перехватывает шумные тестовые/сборочные команды гардом под `run-compact` (чтобы длинные логи не раздували контекст), блокирует прямые правки кода мимо worktree и деструктивные команды, а профили субагентов ограничивают одновременный fan-out по `circuit_breaker.max_parallel_dev_subagents` (по умолчанию `3`) с запретом циклов опроса.
* **Постоянный индекс и расширенная гигиена (`code-map`, `run-compact`, `context-audit`, `hygiene`):** `ngpowers code-map` формирует и автоматически обновляет кэш символов `.ngpowers/code_map/`, `ngpowers run-compact` сжимает шумные логи в `.ngpowers/logs/`, `ngpowers context-audit` / `prune-context` контролируют пороги `context_budget:` и аудит раздувания (worktrees / skills / artifacts), а `ngpowers hygiene` ротирует `.jsonl` > `5 MB` в `.gz` и чистит пустые/устаревшие worktree.
* **Автопроверка харнеса и `context_health` (`harness-selftest` / `harness-eval`):** проверяет 8 встроенных инвариантов (бюджеты Turn-0, контракт MCP-фасадов, хуки) и проектные сценарии из `.ngpowers/evals/*.yml`, а `ngpowers metrics export` включает метрики `context_health`. Подробнее — в [Кейсе 10](docs/cases/10-lean-harness-context-budget-and-hooks.md).

---

## 5. Справочник команд CLI (`ngpowers` / `ngp`)

Все утилиты фреймворка доступны через единый интерфейс `ngpowers <команда>` (или `ngp <команда>`), поддерживающий унифицированные флаги `--project-root`/`--root`/`--dir`, `--json`, позиционные пути и подсказки при опечатках в подкомандах `state`. При вызове из любой подпапки проекта CLI автоматически определяет `FRAMEWORK_ROOT` и `PROJECT_ROOT`.

### Управление профилями, спеками SDD 2.0, Flow/Policy/ACP и AI-PSLC
| Команда | Описание |
| :--- | :--- |
| `ngpowers profile <detect\|show\|resolve-skills\|apply-preset>` | Авто-скан репозитория, просмотр профиля и фильтрация навыков из `skills/catalog.yml` |
| `ngpowers validate-spec [<path>] [--strict] [--rfc2119]` | Строгая нативная валидация `service_spec.md`, `*.spec.md`, `*.delta.md` и YAML frontmatter |
| `ngpowers spec-diff [<task>] \| status --all` | Предпросмотр диффа `.delta.md` до слияния и сводный статус активных задач и блокировок |
| `ngpowers store <register\|list\|doctor\|acquire-lock\|release-lock>` | Реестр централизованных `NGPowers Spec Store` и блокировки `change_capability_locks` |
| `ngpowers flow <start\|advance\|rework\|takeover\|resume\|status>` | Декларативный YAML Flow Engine с петлями доработки и Run Console (`.ngpowers/runs/`) |
| `ngpowers policy <list\|prevent\|guardian\|evaluate\|resolve\|verify-audit>` | Политики (PREVENT/DETECT/ENFORCE), 3 развилки и проверка хэш-цепочки `.ngpowers/audit.jsonl` |
| `ngpowers acp <check\|approve\|verify\|revoke\|restore>` | Gate автономии `R0–R5`, выдача HITL-токенов, post-verify и экстренный Kill-Switch |
| `ngpowers pslc <onboard\|doctor\|seed-knowledge\|detect-runtime>` | Автодетект рантайма (K8s/Compose/Swarm/systemd/local), онбординг Day 0/1/2 и аудит полноты PSLC |
| `ngpowers change <assess\|pre-deploy\|post-deploy\|verify-deploy>` | 6-факторная оценка риска (включая polyrepo) и композитные Day 1 гейты деплоя |
| `ngpowers runbook <exec\|propose\|approve> --id <id>` | Исполняемые Runbooks, защита `protected_processes`, dynamic promotion и canary-демоция |
| `ngpowers ops-triage --service <svc> [--log-file <path> \| --connector <name\|all>]` | Компрессор логов и `ChangePassport` в дайджест `<40` строк с дисклеймером ИИ |
| `ngpowers bridge <publish-readiness\|emit-feedback\|warnings\|ingest>` | Двусторонний контракт PDLC <-> PSLC и генерация `[ADDED] SCN-OPS-*` дельт |
| `ngpowers drill <record\|status>` | Учёт ручных задач и периодических No-AI аварийных учений |
| `ngpowers metrics export --format <json\|html\|otel>` | Экспорт DORA, SDD Coverage и Bus-Factor/SPOF метрик |
| `ngpowers ontology <validate\|query>` / `ngpowers portfolio status` | Семантическая онтология `ONTOLOGY.yml` и месрепозиторный радар блокеров |
| `ngpowers events <init\|validate\|inbox\|proposals\|review\|doctor\|dashboard\|simulate\|compile-ci>` | Ортогональный событийный аддон: `grill-me` мастер, бэклог, HITL-рекомендации, Эпизодический Доктор и локальный Web Cockpit |
| `ngpowers daemon <start\|stop\|resume\|status\|run-once\|print-service-template>` | Tier 2 Pull-First демон с Crash Recovery и Zero-Autostart Wakeup (без записи в автозапуск ОС) |
| `ngpowers test-honesty [--root <dir>]` | Статический аудит антипаттернов нечестных Go и E2E тестов (`validate_test_honesty.py`) |
| `ngpowers audit [--project-root <dir>] [--stacks <list>] [--json]` | Полиглотный 7-столповый Read-Only аудит кодовой базы (`codebase_audit.py` / `ngpowers-audit`: God-файлы, покрытие, архитектура, CISO, E2E/load-пробелы, гигиена) |

### Управление окружением и диагностика
| Команда | Описание |
| :--- | :--- |
| `ngpowers init [--dir <path>]` | 7-шаговый интерактивный мастер выбора контура, пресета, скоупа, стеков, IDE, тестирования и PO/observability |
| `ngpowers install [--dir <path>] [--preset <name>] [--scope <project\|global>] [--env <ides...>] [--org-mode <solo\|small_team\|platform_enabling>] [--agent-roster <lean\|full>] [--include-admin-skills\|--no-include-admin-skills]` | Установка NGPowers в целевой проект (селективные junctions/симлинки навыков, правила IDE, `.vscode/mcp.json`, `.gitignore`, `state.db`; явные флаги сохраняются поверх `--preset`) |
| `ngpowers reconfigure [--dir <path>] [--preset <name>] [--env <ides...>] [--org-mode ...] [--agent-roster ...] [--include-admin-skills\|--no-include-admin-skills]` | Смена пресета, состава IDE или параметров профиля с очисткой снятых окружений без потери `config.yml` и `state.db` |
| `ngpowers update [--dir <path>] [--org-mode ...] [--agent-roster ...] [--include-admin-skills\|--no-include-admin-skills]` | Безопасное обновление ссылок, хуков и MCP без перезаписи пользовательского `.ngpowers/config.yml` |
| `ngpowers uninstall [--dir <path>]` | Чистое удаление интеграции NGPowers из целевого проекта (с сохранением пользовательских конфигов и `state.db`) |
| `ngpowers doctor [--dir <path>] [--fix] [--json]` | Проверка целостности путей `FRAMEWORK_ROOT` / `PROJECT_ROOT`, БД `state.db`, схемы конфига, сканеров безопасности и симлинков |
| `ngpowers diagnose [--fix-all]` | Поиск и автоисправление рассинхронизаций между Git Worktrees, `state.db` и архивом задач, включая `TASK_ID_COLLISION` и polyrepo orphan-детекцию |
| `ngpowers setup-hooks [--with-pre-push]` | Установка Git `pre-commit`, `post-checkout` и `post-merge` хуков (с `--with-pre-push` — также 2-ступенчатый `pre-push`: `skill-audit` + diff-mutation с `NGPOWERS_MUTATION_MAX_DURATION=90`) |
| `ngpowers agy-hooks --event <SessionStart\|PreToolUse\|PostToolUse\|Stop>` | Детерминистичный обработчик жизненных хуков Antigravity (настраивается через `hooks:` в `config.yml`) |
| `ngpowers context-audit [--strict] [--json]` | Аудит Turn-0 бюджета (`AGENTS.md`/`GEMINI.md`), правил `.agents/rules/*.md`, битых ссылок (включая `context_overlays`), bloat-проверки worktrees/skills/артефактов, памяти и MCP-тулов |
| `ngpowers prune-context [--dry-run\|--apply] [--json]` | Выявление и очистка раздутого контекста, пустых worktree и старых логов |
| `ngpowers hygiene [--rotate-logs] [--prune-empty-worktrees] [--max-mb 5.0] [--json]` | Ротация `.jsonl` > порога (`5.0 MB` по умолчанию) в `.gz`, аудит раздутых артефактов и очистка пустых директорий |
| `ngpowers skill-audit [--since <ref>\|--all] [--scanners auto\|native\|all] [--verify-lock\|--update-lock] [--fail-on high\|medium]` | Гибридный аудит безопасности и качества навыков (`SPEC/ERR/HON/SEC` + внешние сканеры + SHA-256 lockfile; алиас `audit-skills`) |
| `ngpowers quick-validate <skill_dir> [--strict]` | Строгая валидация структуры и метаданных `SKILL.md` (включая проверку описаний и word-boundary guardrails) |
| `ngpowers harness-selftest` / `ngpowers harness-eval [--json]` | Самодиагностика контрактов харнеса (Turn-0, MCP compact, хуки) и прогон проектных evals из `.ngpowers/evals/*.yml` |
| `ngpowers --version` / `-V` / `ngpowers list` / `ngpowers mcp --profile <pdlc\|pslc\|e2e> [--mode compact\|full]` | Проверка версии CLI (`2.0.0`), список скриптов (`run <script>`) и запуск FastMCP-сервера |

### Управление задачами, памятью и изолированными воркспейсами
| Команда | Описание |
| :--- | :--- |
| `ngpowers worktree spawn <branch> --task-id <ID> [--repo-dir <path>] [--link-task <comp>=<dep>] [--service <svc> --sparse]` | Создание изолированного Git Worktree с общими кэшами Rust/Python, lockstep-зависимостями, изоляцией `node_modules` и регистрацией в `state.db` |
| `ngpowers worktree dashboard [--watch]` | Таблица активных воркспейсов, текущих фаз SDLC и статусов задач |
| `ngpowers worktree overlaps` | Проверка пересечения измененных файлов между параллельными ворктри до слияния |
| `ngpowers worktree merge <branch>` / `merge-wave --tasks <ID1,ID2>` | Проверка гейта Фазы 4, одиночное или волновое слияние веток в `target_branch`, архивация и удаление ворктри |
| `ngpowers state <action> [args]` | Прямое управление `state.db` (`init-task`, `update-phase`, `get-next-task-id [--count N --claim]`, `check-id-collisions`, `add-defect`, `add-vulnerability`, `report`, `export-feature-report`, `export-dashboard`) |
| `ngpowers task-lifecycle <init\|status\|transition\|record-adr\|archive-adrs>` | Оркестратор конечного автомата задачи и Micro-ADR |
| `ngpowers run-preflight [--epic <E> [--wave <N>] \| --task <T>] [--json]` | Pre-Flight Reality Check (проверка дрейфа файлов и пост-спек коммитов) и планировщик бесконфликтных параллельных волн эпика (алиас `epic-plan`) |
| `ngpowers activate-subtask --epic <E> [--task <T> \| --wave <N>]` | Создание компактного `docs/active/<TASK>/task.md` (`track=epic_slice`) со ссылкой `source_spec` без дублирования `purpose.md`/`prd.md` |
| `ngpowers memory-bank <init\|read\|update>` | Управление файлами контекста `.ngpowers/memory_bank/` (`activeContext.md`, `progress.md`, `systemPatterns.md`) |
| `ngpowers scratchpad --task <ID> [--objective "..."] [--add-fact "..."] [--add-hypo "..."] [--next-action "..."] [--compact]` | Работа с изолированным черновиком активной задачи |
| `ngpowers archive --task <ID>` | Архивация завершенной задачи в `docs/archive/YYYY/QX/` и очистка временного черновика |

### Контекст, спецификации и быстрые протоколы
| Команда | Описание |
| :--- | :--- |
| `ngpowers context-slice --task <ID> --phase <0-4> [--max-tokens 8000]` | Извлечение сжатого фазового и ролевого среза спецификаций для экономии токенов |
| `ngpowers code-map [--component <name>] [--max-lines <N>] [--json]` | Генерация компактного индекса символов в `.ngpowers/code_map/<component>.md` |
| `ngpowers run-compact [--max-error-lines 30] -- <cmd>` | Запуск шумных команд с сохранением полного лога в `.ngpowers/logs/` и выводом только последних 30 строк ошибок |
| `ngpowers repo-skeletonizer <path>` | AST-сжатие файла или директории до сигнатур публичных структур, интерфейсов и методов |
| `ngpowers compact-code <file>` | Сжатие файла исходного кода с удалением тел приватных функций |
| `ngpowers check-refactor-impact --symbol <Name>` | Поиск всех мест использования типа, интерфейса или функции перед рефакторингом |
| `ngpowers impact-analyzer` | Построение графа зависимостей и расчет радиуса поражения по текущему `git diff` |
| `ngpowers reverse-spec --dir <path>` | Реверс-инжиниринг существующего кода с генерацией черновика `service_spec.md` |
| `ngpowers sync-spec --service <path>` | Синхронизация дерева файлов и пакетов в `service_spec.md` |
| `ngpowers sync-delta-spec --delta <file> [--baseline <file>]` | Применение директив `[ADDED]/[MODIFIED]/[REMOVED]/[DEPRECATED]` из `.delta.md` к живой спецификации (Current State Only) |
| `ngpowers detect-spec-drift` | Проверка расхождений между реальной структурой кода и `service_spec.md` |
| `ngpowers check-doc-slop --file <path> [--profile <kind>] [--mode advisory\|strict]` | Детерминированный анти-слоп линтер RU/EN документации (`ngpowers-doc-craft`; алиасы `deslop`, `doc-craft`) |
| `ngpowers fast-track --action <start\|close> [--desc "..."] [--file <path>] [--repo-dir <comp>] [--task <ID>]` | Двухфазный атомарный протокол мелких правок без создания полного PRD (с автовыводом `--repo-dir` в polyrepo) |
| `ngpowers hotfix --action <start\|close> [--desc "..."] [--task <ID>] [--root-cause "..."] [--resolution "..."]` | Двухфазное срочное исправление с автогенерацией постмортема и `OpsFeedbackEvent` |

### Гейты качества, тестирование, триаж и безопасность
| Команда | Описание |
| :--- | :--- |
| `ngpowers validate-purpose --file <path>` | Валидация полноты документа бизнес-целей `purpose.md` (Фаза 0) |
| `ngpowers validate-prd --file <path>` | Валидация архитектуры `prd.md`, наличия Mermaid-диаграмм и существования всех `file:///` ссылок (Фаза 1) |
| `ngpowers validate-plan --file <path>` | Валидация пошагового плана `task.md` (Фаза 2) |
| `ngpowers validate-coder --task <ID>` | Валидация завершения разработки и соблюдения границ файлов из `prd.md` (Фаза 3) |
| `ngpowers validate-verify <ID>` | Финальный гейт верификации перед закрытием задачи (Фаза 4) |
| `ngpowers fast-lint <file>` | Мгновенная проверка синтаксиса, форматирования и компиляции после сохранения файла |
| `ngpowers traceability --specs-dir <dir> --tests-dir <dir>` | Построение двунаправленной матрицы трассируемости (`PRD <-> Код <-> Тесты`) |
| `ngpowers code-review [--diff-target <ref>]` | Автоматический аудит `git diff` по 4 направлениям (качество, безопасность, отказоустойчивость, тесты) |
| `ngpowers owasp-scan [--task <ID>] [--strict]` | Сканирование кода на уязвимости OWASP, утечки секретов, инъекции и ошибки конфигурации TLS/JWT |
| `ngpowers enforce-coverage` | Проверка покрытия модульными тестами и соблюдения цикла TDD Red-Green |
| `ngpowers mutate [--diff\|--staged\|--since <ref>\|--config .ngpowers/mutation.yml] [--max-mutants N] [--max-duration SEC] [--baseline-timeout SEC] [--min-score PCT\|--advisory]` | Локальный AST diff-mutation раннер с сужением импортируемых тестов и бюджетом времени (алиас `mutation-test`) |
| `ngpowers validate-api-contract` | Проверка соответствия OpenAPI / Protobuf схем реальным маршрутам в коде |
| `ngpowers e2e-gen --spec <delta.md> [--scenario <ID>]` | Генерация шаблонов E2E-тестов Playwright из сценариев `### [SCN-*]` дельта-спецификации |
| `ngpowers self-heal-runner <target>` | Запуск тестов со сжатым выводом ошибок для цикла автоматического исправления |
| `ngpowers triage-go <build\|lint\|test>` | Триаж сборки, линтера и тестов Go со сжатым JSON-отчетом (топ-3 ошибки) |
| `ngpowers triage-rust <check\|build\|lint\|test>` | Триаж `cargo check`, сборки, `clippy` и тестов Rust со сжатым JSON-отчетом (топ-3 ошибки) |
| `ngpowers triage-csharp <check\|build\|lint\|test>` | Триаж сборки, анализаторов Roslyn и тестов C# / .NET (`dotnet` / `csc.exe` / `MSBuild`) со сжатым JSON-отчетом |
| `ngpowers triage-frontend <build\|lint\|typecheck>` | Триаж сборки, ESLint и TypeScript для фронтенда со сжатым JSON-отчетом |
| `ngpowers triage-qa <playwright\|go-test>` | Триаж E2E и интеграционных тестов |
| `ngpowers triage-db <dir>` | Статический анализ SQL-миграций на блокирующие DDL-операции и идемпотентность |
| `ngpowers triage-security <gosec\|govulncheck\|cargo-audit\|cargo-deny\|dotnet-vuln\|npm-audit\|trivy\|owasp-scan>` | Триаж сканеров безопасности и анализ достижимости CVE в зависимостях |
| `ngpowers telemetry --summary [--task <ID>] [--json]` | Просмотр OpenTelemetry-совместимой телеметрии прохождения фаз и срабатываний гейтов |

---

## 6. Инструменты сервера FastMCP

При подключении `.vscode/mcp.json` / `.agents/plugins/ngpowers-mcp/mcp_config.json` (или запуске `ngpowers mcp --profile <pdlc|pslc|e2e> [--mode compact|full]`, требует пакет `mcp>=1.0.0` через `pip install ".[mcp]"`) поддерживаются два режима поверхности инструментов:
- **`mcp_mode: compact` (по умолчанию):** регистрирует **7–13 компактных доменных фасадов** (`pslc`: `7`, `pdlc`: `11`, `e2e`: `12`; `+1` фасад `ngpowers_events` при `addons: events`). Каждый фасад принимает `action` (строгий `Literal` enum в JSON-схеме) и `params` (`dict`), снижая накладные расходы схем Turn-0 в 3–4×.
- **`mcp_mode: full` (`--mode full`):** регистрирует все гранулярные инструменты напрямую (`pslc`: `34`, `pdlc`: `53`, `e2e`: `70`; `+6` ортогональных инструментов `events` подключаются через `--events on`, итого до `76`). Аналогично, профиль позволяет задавать `agent_roster: lean|full` (по умолчанию `lean`: `≤ 4` ролевых субагентов под активный стек во всех IDE) и `include_admin_skills: false|true`, а секции `hooks:` и `context_budget:` в `config.yml` управляют поведением хуков и порогами аудита.

**Компактные фасады (`mcp_mode: compact`):**

| Фасад | Скоуп | Доступные `action` (`Literal` enum) |
| :--- | :---: | :--- |
| `ngpowers_task` | `core` | `begin`, `transition`, `activate_subtask`, `checkpoint`, `record_adr`, `fast_track`, `hotfix`, `flow_status` |
| `ngpowers_context` | `core` | `phase`, `unified`, `skeleton`, `compact`, `telemetry` |
| `ngpowers_security` | `core` | `owasp_scan`, `triage_security`, `surface_map`, `validate_audit`, `get_policies`, `acp_check`, `guardian_check` |
| `ngpowers_memory` | `core` | `init`, `read`, `update`, `update_scratchpad`, `get_scratchpad`, `learn_context` |
| `ngpowers_diagnose` | `core` | `diagnose`, `repair` |
| `ngpowers_backlog` | `core` | `observe_signals`, `sync_signals`, `detect_setup`, `setup`, `list`, `create`, `prioritize`, `approve`, `promote`, `outcome_review` |
| `ngpowers_worktree` | `pdlc` | `spawn`, `dashboard`, `conflicts`, `merge`, `manage` |
| `ngpowers_verify` | `pdlc` | `coverage`, `red_test`, `self_heal`, `test_matrix`, `e2e_gen`, `fast_lint`, `triage_qa` |
| `ngpowers_review` | `pdlc` | `code_review`, `impact_analysis`, `refactor_impact` |
| `ngpowers_triage` | `pdlc` | `auto`, `go`, `rust`, `csharp`, `frontend`, `qa`, `security` |
| `ngpowers_spec` | `pdlc` | `reverse_spec`, `detect_drift`, `validate_api`, `sync_delta` |
| `ngpowers_ops` | `pslc` | `triage`, `runbook`, `orr`, `graph`, `slo`, `change_assess`, `verify_deploy`, `incident`, `problem`, `knowledge_query`, `knowledge_stale`, `publish_readiness`, `emit_feedback`, `bridge_warnings`, `drill_status`, `doctor`, `onboard` |
| `ngpowers_events` | `events` | `inbox`, `proposals`, `decide`, `pick`, `doctor`, `status` |

Все инструменты (включая прямые Python-вызовы `ngpowers_begin_task`, `ngpowers_checkpoint` и `ngpowers_get_unified_context`) защищены `GuardrailsMiddleware` и единым ACP Kill-Switch (`acp revoke --scope all`). Ниже перечислены гранулярные инструменты режима `--mode full`:

* **Профилированные инструменты триажа и worktree (`--profile` фильтрует доступные схемы):**
  * `ngpowers_triage_go`, `ngpowers_triage_rust`, `ngpowers_triage_csharp`, `ngpowers_triage_frontend`, `ngpowers_triage_security`, `ngpowers_triage_qa`, `ngpowers_manage_worktree`.
* **Управление воркспейсами и жизненным циклом:**
  * `ngpowers_spawn_worktree` — создание изолированного Git Worktree с инициализацией задачи в SQLite и поддержкой `sparse`.
  * `ngpowers_worktree_dashboard` — получение состояния всех параллельных воркспейсов и фаз.
  * `ngpowers_check_worktree_conflicts` — ранняя детекция пересечений измененных файлов между параллельными ветками.
  * `ngpowers_merge_worktree` — проверка гейта (и PR push при `use_pull_requests: true`), слияние, архивация и очистка ворктри.
  * `ngpowers_task_transition`, `ngpowers_checkpoint`, `ngpowers_activate_subtask` — управление FSM и активация подзадач.
  * `ngpowers_diagnose_system`, `ngpowers_get_unified_context`, `ngpowers_code_skeleton`, `ngpowers_learn_context` — диагностика, единый снимок контекста, AST-скелет кода и сигналы ретроспективного обучения.
* **Контекст, память, Flow, Policy & ACP:**
  * `ngpowers_get_phase_context`, `ngpowers_compact_code`, `ngpowers_memory_bank`, `ngpowers_update_scratchpad`, `ngpowers_get_scratchpad`.
  * `ngpowers_check_refactor_impact`, `ngpowers_impact_analysis` — анализ затронутого кода.
  * `ngpowers_get_policies`, `ngpowers_guardian_check`, `ngpowers_acp_check`, `ngpowers_flow_status`.
* **Спецификации, верификация, AI-PSLC v2.0 & Bridge:**
  * `ngpowers_reverse_spec`, `ngpowers_sync_delta_spec`, `ngpowers_detect_spec_drift`, `ngpowers_record_adr`.
  * `ngpowers_fast_lint`, `ngpowers_test_matrix`, `ngpowers_code_review`, `ngpowers_security_owasp_scan`, `ngpowers_security_surface_map`, `ngpowers_validate_security_audit`.
  * `ngpowers_enforce_test_coverage`, `ngpowers_validate_api_contract`, `ngpowers_e2e_gen`, `ngpowers_verify_red_test`, `ngpowers_self_heal_loop` (с лимитом `max_lines`).
  * `ngpowers_fast_track`, `ngpowers_hotfix` (двухфазные `--action start|close`; `fast_track` поддерживает `repo_dir` для polyrepo), `ngpowers_telemetry_report`, `ngpowers_begin_task`.
  * `ngpowers_service_orr`, `ngpowers_service_graph`, `ngpowers_service_slo_status`, `ngpowers_change_assess`, `ngpowers_change_verify_deploy`.
  * `ngpowers_ops_triage`, `ngpowers_runbook_exec`, `ngpowers_incident_lifecycle`, `ngpowers_problem_detect`, `ngpowers_knowledge_query`, `ngpowers_knowledge_stale`, `ngpowers_drill_status`, `ngpowers_pslc_doctor`, `ngpowers_pslc_onboard`.
  * `ngpowers_pslc_publish_readiness`, `ngpowers_pslc_emit_feedback`, `ngpowers_bridge_warnings`.
* **AI Product Owner (`Phase -1`), Observability & Outcome Review:**
  * `ngpowers_observe_signals` — read-only сбор дайджеста сигналов (Prometheus, Grafana, Loki, `docs/signals/`, локальные логи/команды, `state.db`).
  * `ngpowers_backlog_sync_signals`, `ngpowers_backlog_manage`, `ngpowers_backlog_promote`, `ngpowers_outcome_review` — OST, доказательный скоринг RICE/WSJF, HITL-промоция с Evidence Gate (`POL-PROD-001`) и проверка бизнес-эффекта после релиза.
* **Event-Driven Automation (`addons: events`, подключаются ортогонально через `--events on`):**
  * `ngpowers_events_inbox`, `ngpowers_events_proposals`, `ngpowers_events_decide_proposal`, `ngpowers_events_pick_for_ide`, `ngpowers_events_doctor`, `ngpowers_events_status` — приоритетный бэклог, утверждение Recommendation Cards с `P5`-фидбеком, перенос задач в IDE и 6 проверок Эпизодического Доктора.

---

## 7. Структура фреймворка и целевого проекта

### Репозиторий фреймворка (`FRAMEWORK_ROOT`)
```text
NGPowers/
├── pyproject.toml               # Конфигурация пакета, [mcp] extras и CLI (ngpowers, ngp)
├── setup.py                     # Упаковка ассетов (scripts/skills/rules/templates/agents/.githooks) в share/ngpowers
├── plugin.json                  # Манифест плагина и список 53 навыков
├── agents/                      # 9 декларативных ролевых профилей субагентов (ngpowers-*.md, включая PO)
├── scripts/                     # Ядро автоматизации, CLI, Flow/Policy/ACP, PO/Observability, AI-PSLC v2, Bridge, Events, FastMCP и state_db.py
├── skills/                      # Каталог 53 модульных навыков (catalog.yml + ngpowers-*, pslc-*, events-*)
├── rules/                       # Базовые правила фреймворка и Language Policy (RULES.md, ngpowers.mdc)
├── templates/                   # Шаблоны спецификаций, product-контекст/OST/backlog, events_config.yml, security/, YAML flows, policies, runbooks, ONTOLOGY.yml
├── .githooks/                   # Git-хуки (pre-commit, post-checkout, post-merge, опциональный 2-ступенчатый pre-push: skill-audit + diff-mutation)
├── docs/                        # Документация на русском, режимы внедрения, отчёт skill-audit-report.md и 10 кейсов (cases/)
└── tests/                       # Набор модульных и регрессионных тестов (389 автотестов)
```

### Директория `.ngpowers/` в целевом проекте (`PROJECT_ROOT`)
```text
<PROJECT_ROOT>/
├── .ngpowers/
│   ├── config.yml               # Манифест проекта (пути framework_root/project_root, стек, ветки Git)
│   ├── profile.yml              # Активный пресет, скоуп (project|global), стек и уровень автономии
│   ├── state.db                 # Локальная база SQLite (WAL: задачи, фазы, дефекты, уязвимости, locks, drills)
│   ├── audit.jsonl              # Криптографическая хэш-цепь событий Policy Engine и Runbooks
│   ├── memory_bank/             # Долговременная память (activeContext.md, progress.md, systemPatterns.md)
│   ├── code_map/                # Кэшированные AST-индексы символов (ngpowers code-map)
│   ├── evals/                   # Проектные сценарии автопроверки харнеса (*.yml для harness-eval)
│   ├── logs/                    # Полные логи команд из run-compact
│   ├── runs/                    # Журналы узлов Declarative Flow Engine (Run Console)
│   ├── runbooks/                # Локальные и динамические YAML Runbooks (dynamic/ | custom/)
│   ├── services/                # Git-as-Code паспорта сервисов (.ngpowers/services/*.yml)
│   ├── knowledge/               # Git-as-Code карточки Knowledge Mesh (.ngpowers/knowledge/seed.yml)
│   ├── workspaces/              # Изолированные рабочие области Git Worktree (.ngpowers/workspaces/<branch>)
│   ├── reports/                 # HTML-отчеты по фичам и общий дашборд проекта
│   └── skills/ • rules/ ...     # Ссылки на ассеты при --scope project (при --scope global лежат в $NGPOWERS_HOME)
├── service_spec.md              # Глобальный мастер-индекс живых спецификаций проекта
└── docs/
    ├── epics/                   # Декомпозированные эпики и автономные спецификации подзадач
    ├── active/                  # Активные задачи в разработке (purpose.md, prd.md, task.md, *.delta.md)
    └── archive/                 # Архив завершенных задач по годам и кварталам (YYYY/QX/)
```

[English](README.md) | [Русский](README.ru.md)

# NGPowers (`v2.3.0`)

[![GitHub](https://img.shields.io/badge/GitHub-romandavydov%2Fngpowers-181717?logo=github)](https://github.com/romandavydov/ngpowers)
[![PyPI](https://img.shields.io/badge/PyPI-ngpowers-3775A9?logo=pypi&logoColor=white)](https://pypi.org/project/ngpowers/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python >= 3.9](https://img.shields.io/badge/Python-%3E%3D3.9-blue.svg)](pyproject.toml)
[![MCP 2.0: off](https://img.shields.io/badge/MCP%202.0-off%20(CLI--first)-0EA5E9)](#6-сервер-mcp-20-off-по-умолчанию-не-дублирующий-слой)
[![ngpowers.dev](https://img.shields.io/badge/Docs-ngpowers.dev-0F172A)](https://docs.ngpowers.dev)
[![llms.txt](https://img.shields.io/badge/Agents-llms.txt-10B981)](https://ngpowers.dev/llms.txt)

**CLI-first, zero-MCP-by-default инженерный харнес для spec-driven AI PDLC и AI-PSLC — переводит ИИ-агентов на детерминированный конвейер разработки и эксплуатации через Git Worktrees, живые спеки, CISO-аудит и SRE-ранбуки.**

Работает в **Cursor**, **Claude Code**, **Google Antigravity (Gemini)**, **Windsurf**, **OpenCode / Codex CLI**, **Qwen**, **VS Code** и **GigaCode**, масштабируясь от одиночных сервисов (`pdlc-lite`) до многорепозиторных платформ (`e2e-strict` + `Spec Store` + `Portfolio Radar`).

---

## Демо CLI за 25 секунд (`init` -> `worktree` -> `context-slice` -> `triage`)

![NGPowers 25s CLI Demo](docs/demo/quickstart.svg)

```bash
# 1. Установка CLI-first харнеса (0 MCP-тулов на Turn-0, селективные навыки и Git-хуки)
ngpowers init --preset pdlc-lite --env cursor --non-interactive

# 2. Изолированный Git Worktree + SQLite WAL (основная ветка остаётся чистой)
ngpowers worktree spawn feat/NGP-1_rate-limit --task-id NGP-1 --title "Rate limiter"

# 3. Срез контекста только для Фазы 3 (чек-лист и дельта-спека)
ngpowers context-slice --task NGP-1 --phase 3

# 4. Запуск тестов в фоне и вывод топ-3 ошибок в компактном JSON
ngpowers triage-go test
```

> Воспроизводимые записи: [`docs/demo/quickstart.tape`](docs/demo/quickstart.tape) (`vhs docs/demo/quickstart.tape`) · [`docs/demo/quickstart.cast`](docs/demo/quickstart.cast) (`asciinema play docs/demo/quickstart.cast`).

---

## Установка в 2 строки

```bash
uv tool install ngpowers
ngpowers init --preset pdlc-lite
```

<details>
<summary>Опциональные модули (<code>[mcp]</code>, <code>[audit]</code>) и установка из исходников GitHub (<code>master</code>)</summary>

```bash
# Опциональный stdio-транспорт FastMCP (`resources` / `bridge`) и внешние сканеры навыков
uv tool install "ngpowers[mcp,audit]"

# Или editable-установка из GitHub (ветка `master`)
git clone -b master https://github.com/romandavydov/ngpowers.git
cd ngpowers && pip install -e ".[mcp]"

# Проверка версии CLI (`ngpowers` или короткий алиас `ngp`)
ngpowers --version
```

</details>

---

## Попроси своего AI-агента установить и настроить NGPowers

Отдайте агенту ссылку **[`https://ngpowers.dev/llms.txt`](https://ngpowers.dev/llms.txt)** или скопируйте этот промпт:

```text
Прочитай https://ngpowers.dev/llms.txt (или изучи `ngpowers --help` после установки).
1. Установи NGPowers CLI через `uv tool install ngpowers` (или `pip install ngpowers`).
2. Выполни `ngpowers profile detect --dir . --json`, чтобы определить стеки, ветки Git и IDE.
3. Порекомендуй подходящий пресет (`pdlc-lite`, `pdlc-standard`, `pslc-supervised` или `e2e-standard`) и согласуй со мной.
4. Запусти `ngpowers init --dir . --preset <chosen> --env <ide> --non-interactive` и проверь установку через `ngpowers doctor --json`.
```

---

## До и после внедрения NGPowers

| Метрика | Без харнеса (Обычный агент) | С NGPowers (`v2.3.0`) |
| :--- | :--- | :--- |
| **Нагрузка MCP на Turn-0** | `53–76` сырых схем MCP-тулов в каждом промпте | **`0` MCP-инструментов** (`mcp_mode: off` по умолчанию); опционально `resources` (`5` URI) или `bridge` (`1` динамический мост `ngpowers_cli` `<= 1500 B`) |
| **Крупный код и логи** | Целые файлы `>300` строк и логи по `3000` строк забивают окно | **`-70–85%` токенов** через AST `ngpowers repo-skeletonizer`, `code-map`, `context-slice` и `triage-*` топ-3 JSON-дайджесты |
| **Агентный слой инструкций** | Длинные не-английские промпты и раздутый ростер | **`-41%` токенов (~56.7k экономии)** за счёт EN Agent Layer (`54` `SKILL.md` + `RULES.md`) и `agent_roster: lean` (`<= 5` субагентов) |
| **Синхронизация спек** | Статичные `docs/` быстро отстают от коммитов кода | **Zero Spec Drift** — дельты `.delta.md` (Current State Only через `sync-delta-spec`), проверка `file:///` (`validate-prd`/`validate-spec`), `detect-spec-drift`, `check-doc-slop` |
| **Тесты и безопасность** | Пропущенные ассерты, проглоченные ошибки, формальное ревью | **Test Honesty (`<0.5s` скан)**, матрица `traceability`, AST diff-`mutate`, Risk-Adaptive CISO v3.0 и `Circuit Breaker` (`5` попыток) |

> [!TIP]
> **Документация и сайты ([`docs.ngpowers.dev`](https://docs.ngpowers.dev) · [`ngpowers.dev/llms.txt`](https://ngpowers.dev/llms.txt) · [`ngpowers.ru`](https://ngpowers.ru) зеркало):**
> * [docs/README.ru.md](docs/README.ru.md) — главный навигатор документации и карта сценариев
> * [docs/benefits-and-architecture.ru.md](docs/benefits-and-architecture.ru.md) — 9 инженерных механизмов и замеры экономии контекста
> * [docs/adoption-modes.ru.md](docs/adoption-modes.ru.md) — частичное (`PDLC` / `PSLC`) vs полное (`E2E`) внедрение и все 10 пресетов
> * [docs/README.ru.md#практические-кейсы-использования](docs/README.ru.md#практические-кейсы-использования) — 10 пошаговых кейсов (от Solo Lite и AI PO до CISO v3.0, Events и Lean Harness)

---

## Модульные пакеты и 10 пресетов (`Profile Manager`)

При подключении к проекту (`ngpowers init` / `ngpowers install --preset <name>`) вы выбираете контур, уровень строгости, область установки (`project` vs `global`) и стеки:

| Пакет / Слой | Назначение | Основные компоненты |
| :--- | :--- | :--- |
| **`core` (Микроядро)** | Конфиг `v2.0`, адаптивный инсталлятор, `Flow Engine`, `Policy/ACP Engine`, `Guardrails`, `State DB` (`WAL`) & `Audit Chain`, Lean Harness (`Hooks`, `Context Audit`, `Hygiene`, `Harness Eval`) | `ngpowers/core/` (`config`, `state_db`, `policy_engine`, `acp_gate`, `telemetry`, `utils`), `ngpowers/cli/` (`main`, `catalog`, `installer`, `agy_hooks`, `run_compact`) |
| **`pdlc` (Разработка)** | Живые и дельта-спеки SDD 2.0 (`validate-spec`, `spec-diff`, `Spec Store`), `Intent-lite`, `Worktrees`, `Context Slice`, `Traceability`, `Test Honesty` | `ngpowers/sdlc/` (`worktree`, `flow_engine`, `handoff_dispatcher`, `activate_subtask`, `preflight_run`), `ngpowers/specs/` (`validate_spec`, `spec_diff`, `spec_store`, `traceability_engine`) |
| **`pslc` (Эксплуатация)** | Операционный триаж `<40` строк, исполняемые YAML Runbooks, canary-демоция, `Knowledge Mesh`, No-AI учения | `ngpowers/ops/` (`ops_triage`, `runbook_engine`, `drill_tracker`, `service_lifecycle`, `incident_manager`), `7` навыков `ngpowers-pslc-*` |
| **`bridge` (Замкнутый цикл)** | Двусторонний контракт: `OpsReadinessPackage` (`PDLC -> PSLC`) и `OpsFeedbackEvent -> [ADDED] SCN-OPS-*` (`PSLC -> PDLC`) | `ngpowers/ops/pslc_bridge.py` (транспорты `local_db`, `file_exchange`, `spec_store`) |
| **`stacks/*` & `org`** | Языковые паки (`go`, `rust`, `csharp`, `frontend`, `python`, `sql`, `playwright-e2e`), opt-in аддоны, `ONTOLOGY.yml`, DORA/Bus-Factor и `Portfolio Radar` | `ngpowers/quality/triage_*`, `ngpowers/ops/` (`metrics_exporter`, `semantic_context`, `portfolio_radar`) |
| **`addons: events`** | Ортогональный событийный аддон (`--events on\|off`): Tier 2 Pull-First демон без автозапуска ОС, `builtin_analyzer`, дашборд бэклога (`P4`), дедупликация, `Event Doctor`, `NO SYNTHETIC IN PROD` | `ngpowers/events/` (`config`, `store`, `dedup`, `doctor`, `connectors`, `daemon`, `analyzer`, `dashboard`, `cli`), `2` навыка `ngpowers-events-*` |

### 10 готовых пресетов (`54` навыка, CLI-First + MCP 2.0 `off` по умолчанию / `5` ресурсов / `1` мост)

| Пресет | Контур | Глубина / Уровень ACP | Навыков | MCP 2.0 (`off` \| `resources` \| `bridge`) | Когда выбирать |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `pdlc-lite` | `pdlc` | `lite` | **10** | `off` (0) / `resources` (5 URI) / `bridge` (1 тул) | Стартап, пет-проект, `Intent-Lite`, `Fast Track`, `Hotfix`, `ngpowers-run` + Risk-Adaptive CISO |
| `pdlc-discovery` | `pdlc` | `standard` (`discovery`) | **14** | `off` (0) / `resources` (5 URI) / `bridge` (1 тул) | AI Product Owner (`Phase -1`), декомпозиция, `Purpose`, `Design`, CISO Threat Model, `ngpowers-audit` |
| `pdlc-delivery` | `pdlc` | `standard` (`delivery`) | **18** | `off` (0) / `resources` (5 URI) / `bridge` (1 тул) | Реализация и верификация по уже готовым спецификациям (`ngpowers-run`) + CISO v3.0 + `ngpowers-audit` |
| `pdlc-standard` | `pdlc` | `standard` | **24** | `off` (0) / `resources` (5 URI) / `bridge` (1 тул) | Сбалансированный полный PDLC (`Фазы -1..4`) + CISO Maximum by Default + `ngpowers-audit` |
| `pdlc-strict` | `pdlc` | `strict` | **25** | `off` (0) / `resources` (5 URI) / `bridge` (1 тул) | Строгие гейты SDD, RFC-2119, Evidence Gate, обязательный `accountable_human` |
| `pslc-advisory` | `pslc` | `R1` | **10** | `off` (0) / `resources` (5 URI) / `bridge` (1 тул) | Read-only триаж инцидентов и анализ runbook без мутаций |
| `pslc-supervised` | `pslc` | `R2` | **11** | `off` (0) / `resources` (5 URI) / `bridge` (1 тул) | Исполняемые YAML runbooks и операции с обязательным HITL-подтверждением |
| `pslc-autonomous` | `pslc` | `R4` | **11** | `off` (0) / `resources` (5 URI) / `bridge` (1 тул) | Доверенная автономия Ops-действий с canary-демоцией и Kill-Switch |
| `e2e-standard` | `e2e` | `standard` / `R2` | **31** | `off` (0) / `resources` (5 URI) / `bridge` (1 тул) | Полная связка Product Discovery + PDLC + CISO v3.0 + AI-PSLC + `bridge` (+ опц. `events`) |
| `e2e-strict` | `e2e` | `strict` / `R3` | **32** | `off` (0) / `resources` (5 URI) / `bridge` (1 тул) | Enterprise E2E со строгим Policy Engine, `Spec Store` и OTel (+ опц. `events`) |

> По умолчанию `include_admin_skills: false` скрывает `5` редких мета-навыков (`pack: admin`: `bootstrap`, `update`, `agent-installer`, `diagnostics`, `skill-creator`), `agent_roster: lean` монтирует `<= 5` операционных субагентов во всех IDE (`full` — все `9`), а **`mcp_mode: off`** оставляет `0` MCP-инструментов в Turn-0 промптах (guardrails и ACP Kill-Switch встроены напрямую в `ngpowers` CLI). Для read-only доступа в IDE используйте `--mode resources` (`5` URI `ngpowers://`, `0` инструментов), а для клиентов без shell — `--mode bridge` (`5` URI + `1` динамический мост `ngpowers_cli`). Подробнее — в [docs/adoption-modes.ru.md](docs/adoption-modes.ru.md).

---

## Содержание

1. [Архитектура путей (`FRAMEWORK_ROOT` и `PROJECT_ROOT`)](#1-архитектура-путей-framework_root-и-project_root)
2. [Установка и подключение к проекту](#2-установка-и-подключение-к-проекту)
3. [Рабочий цикл разработки (SDLC Lifecycle)](#3-рабочий-цикл-разработки-sdlc-lifecycle)
4. [Ключевые возможности и инженерные механизмы](#4-ключевые-возможности-и-инженерные-механизмы)
5. [Справочник команд CLI (`ngpowers` / `ngp`)](#5-справочник-команд-cli-ngpowers--ngp)
6. [Сервер MCP 2.0 (`off` по умолчанию, не-дублирующий слой)](#6-сервер-mcp-20-off-по-умолчанию-не-дублирующий-слой)
7. [Структура репозитория и целевого проекта](#7-структура-репозитория-и-целевого-проекта)
8. [Приватность, телеметрия и лицензия](#8-приватность-телеметрия-и-лицензия)

---

## 1. Архитектура путей (`FRAMEWORK_ROOT` и `PROJECT_ROOT`)

NGPowers отделяет установку фреймворка от целевых репозиториев, поэтому работает на любой глубине вложенности папок без конфликтов импортов и битых относительных путей:

* **`FRAMEWORK_ROOT`:** каталог расположения NGPowers (`ngpowers/`, `skills/`, `rules/`, `templates/`). Определяется автоматически через `FRAMEWORK_ROOT` / `NGPOWERS_ROOT`, при editable-клоне Git или через `share/ngpowers` в `sys.prefix` / `sys.base_prefix` / `site.getuserbase()` при установке wheel (`uv tool install ngpowers`, `pip install .`).
* **`PROJECT_ROOT`:** корень целевого репозитория с `.ngpowers/config.yml` и `.ngpowers/state.db`. Находится поиском вверх от `cwd` (или через `--dir` / `PROJECT_ROOT`), при этом `$HOME/.ngpowers` и `$NGPOWERS_HOME` исключаются, чтобы `--scope global` не перехватывал вложенные Git-репозитории. Вызовы из подпапок или Git Worktrees всегда находят общий `state.db` проекта.
* **Безопасность путей и имён (`validate_safe_identifier`, `ensure_within_root`):** `task_id`, `runbook_id`, пути артефактов и имена веток Git проходят проверку от Path Traversal и инъекций до операций с диском и Git.
* **Изоляция пространств имён:** навыки фреймворка используют префикс `ngpowers-*`, а поверхности MCP — `ngpowers_*` / `ngpowers://`, что исключает пересечения со сторонними плагинами в IDE.

```mermaid
flowchart LR
    subgraph FW["FRAMEWORK_ROOT (Пакет / Репозиторий NGPowers)"]
        CLI["CLI: ngpowers / ngp"]
        MCP["FastMCP Server"]
        CORE["ngpowers/ (cli, core, sdlc, specs, quality, security, ops, events)"]
        ASSETS["skills/ • rules/ • templates/"]
    end

    subgraph PRJ["PROJECT_ROOT (Целевой проект на любой глубине)"]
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

### Шаг 1. Глобальная установка CLI (один раз)

```bash
# Рекомендуемая изолированная установка из PyPI
uv tool install ngpowers

# Или с опциональным транспортом FastMCP и внешними сканерами навыков
uv tool install "ngpowers[mcp,audit]"

# Или editable-клон из GitHub (ветка master)
git clone -b master https://github.com/romandavydov/ngpowers.git
cd ngpowers && pip install -e ".[mcp]"

# Проверка версии CLI
ngpowers --version
```

В терминале становятся доступны команды `ngpowers` и короткий алиас `ngp`.

> [!NOTE]
> **Постоянный `uv tool install` vs. эфемерный `uvx`:** используйте `uv tool install ngpowers` как основной способ (обновление: `uv tool upgrade ngpowers && ngpowers update`). При разовом запуске `uvx ngpowers init` инсталлятор определяет временный кэш `uv`, выводит предупреждение и копирует навыки, шаблоны и правила локально вместо junctions/симлинков, чтобы `uv cache clean` не сломал проект.

### Шаг 2. Подключение NGPowers к целевому репозиторию

```bash
# 7-шаговый интерактивный мастер (контур, глубина, scope/язык/пакет шаблонов, стеки/аддоны, IDE, тестирование, PO/observability)
ngpowers init --dir /path/to/your/project

# Неинтерактивная установка пресетом (по умолчанию язык: en; для русского передайте --lang ru)
ngpowers install --dir /path/to/your/project --preset e2e-standard --scope global --env cursor antigravity --lang en --non-interactive

# Форк и кастомизация переиспользуемого пакета шаблонов (скопируйте и переименуйте папку в .ngpowers/template-packs/ или ~/.ngpowers/template-packs/)
ngpowers templates fork en acme-team --scope global
ngpowers init --dir /path/to/your/project --template-pack acme-team --non-interactive

# Смена пресета или набора IDE без потери config.yml и state.db
ngpowers reconfigure --dir /path/to/your/project --preset pdlc-standard --env cursor vscode
```

При установке инсталлятор:
1. Создаёт `.ngpowers/` (`config.yml`, `profile.yml`, `state.db` в `WAL`-режиме, `memory_bank`, `workspaces`, `reports`).
2. Монтирует **селективные Directory Junctions / симлинки по каждому включённому навыку** из `skills/catalog.yml` (для `--scope global` — в `$NGPOWERS_HOME/skills` и `~/.agents/skills`), чистит снятые навыки при `update`/`reconfigure` и ставит `agent_roster: lean` (`<= 5` субагентов под стек для всех IDE). Для `--env antigravity` профили в `.agents/agents/ngpowers-*.md` получают явный frontmatter (`subagent: true`, `mainAgent: false` и least-privilege `tools:` — права записи/запуска для `backend-dev`, `frontend-dev`, `dba`, `qa`; read-only для аудита и аналитики).
3. Обновляет управляемый блок маршрутизации `Requirement -> Implementation -> Verify` в точке входа IDE (`AGENTS.md`, `GEMINI.md`, `CLAUDE.md` и др.) и `# >>> NGPowers managed ignores` в `.gitignore`.
4. Настраивает хуки Antigravity (`.agents/plugins/ngpowers-mcp/plugin.json` + `hooks.json`), Claude Code (`.claude/settings.json`) и Cursor (`.cursor/hooks.json`) (`SessionStart` + `PreToolUse`, управляется `hooks.enabled`), сохраняет пользовательские MCP-серверы и ставит Git-хуки (`pre-commit`, `post-checkout`, `post-merge`). При `--mcp-mode resources|bridge` генерируются `.vscode/mcp.json` и `.agents/plugins/ngpowers-mcp/mcp_config.json`.

При постоянной установке Git-хуки по очереди ищут `ngpowers`, Python активного виртуального окружения, интерпретатор, которым установили хуки, и Python из `PATH`. После переноса окружения обновите хуки командой `ngpowers setup-hooks` из нового окружения.

### Шаг 3. Первичная инициализация спецификаций (`/ngpowers-bootstrap`)

Вызовите `/ngpowers-bootstrap` в чате с ИИ-агентом (или выполните `ngpowers reverse-spec --dir .`). Агент просканирует структуру репозитория, определит команды сборки/тестов и ветки Git, сгенерирует базовые живые спеки (`service_spec.md`) и активирует Git-хуки (`ngpowers setup-hooks`).

### Обслуживание окружения

```bash
# Проверка путей, изоляции SQLite WAL, схемы конфига, сканеров и ссылок
ngpowers doctor --dir /path/to/your/project

# Обновление ссылок навыков, хуков IDE и MCP-конфига без перезаписи config.yml
ngpowers update --dir /path/to/your/project

# Чистое удаление ссылок и хуков NGPowers с сохранением кода, state.db и пользовательских конфигов
ngpowers uninstall --dir /path/to/your/project
```

---

## 3. Рабочий цикл разработки (SDLC Lifecycle)

NGPowers подбирает глубину процесса под масштаб задачи: простые правки не обрастают лишними бумагами, а крупные эпики получают строгую декомпозицию и гейты.

```mermaid
flowchart TD
    REQ["Входящая задача / ТЗ"] --> TRIAGE{"Оценка масштаба"}

    TRIAGE -->|"<= 50 LOC, 1-2 файла"| FT["Fast Track (ngpowers fast-track)"]
    TRIAGE -->|"Аварийный сбой"| HF["Hotfix + Postmortem (ngpowers hotfix)"]
    TRIAGE -->|"Эпик / крупное ТЗ"| DEC["Декомпозиция (/ngpowers-decompose)"]
    TRIAGE -->|"Одиночная фича (Lite / Standard)"| RUN["Единый раннер (/ngpowers-run) или Фаза 0"]

    DEC -->|"Вертикальные срезы + DAG волн"| SUB["Автономные спеки подзадач (docs/epics/...)"]
    SUB -->|"run-preflight + activate-subtask (track=epic_slice)"| P3

    RUN -->|"Lite: purpose.md + task.md / Standard: Фазы 0-2"| P0["Фаза 0: Purpose (/ngpowers-purpose)"]
    P0 -->|"purpose.md + Grill-Me опрос"| P1["Фаза 1: Design (/ngpowers-design)"]
    P1 -->|"prd.md + API/DB контракты + Delta Spec"| P2["Фаза 2: Plan (/ngpowers-plan)"]
    P2 -->|"task.md + Impact Analysis + Worktree Spawn"| P3["Фаза 3: Coder (/ngpowers-coder)"]
    P3 -->|"Код в Worktree + Fast-Lint + Scratchpad/ADR"| P4["Фаза 4: Verify (/ngpowers-verify)"]
    P4 -->|"Diff-First Verify + Traceability + Review + Security + Spec Sync"| ARCH["Слияние волны/ветки и Архивация (docs/archive/)"]
```

### Декомпозиция эпиков, волны и единый раннер (`/ngpowers-decompose`, `/ngpowers-run`)
* **Мультиролевой анализ:** ТЗ и текущая кодовая база (`As-Is vs To-Be`) разбираются с 5 перспектив: Product Owner, Business Analyst, Systems Architect, Backend/Frontend Lead и Team Lead.
* **Разрешение серых зон (`/ngpowers-grill-me`):** до генерации документов агент задаёт 3–6 конкретных вопросов с вариантами решений, не спрашивая то, что уже видно в коде.
* **Двухуровневая структура `epic_slice` без дублей:** создаётся один мастер-документ `epic_decomposition.md` с графом волн (`Wave 0 -> Wave 1 -> Wave N`) и самодостаточные файлы `tasks/<TASK-ID>_<slug>.md`. Команда `ngpowers activate-subtask --epic <EPIC-ID> --task <TASK-ID>` формирует компактный `task.md` со ссылкой `source_spec` без переписывания `purpose.md` и `prd.md`, соблюдая `documentation.size_budgets` (`purpose <= 8 KB`, `prd <= 18 KB`, `task <= 8 KB`, `walkthrough <= 8 KB`).
* **Планировщик волн и Pre-Flight сверка (`/ngpowers-run`):** `ngpowers run-preflight` (`--epic <E> [--wave <N>]` или `--task <T>`) проверяет `missing_files`, пост-спек коммиты (`touched_spec_files_commits`) и `--link-task` зависимости, формируя бесконфликтные батчи в пределах `circuit_breaker.max_parallel_dev_subagents` (по умолчанию `5`).

### Стандартный цикл (Фазы 0–4)
1. **Фаза 0 — Концепт и границы (`/ngpowers-purpose`):** формируется `purpose.md` (проблема, сценарии, `Out-of-Scope`, `Definition of Done`), проверяется `ngpowers validate-purpose`.
2. **Фаза 1 — Архитектура и Delta Spec (`/ngpowers-design`):** создаётся `prd.md` с C4 Mermaid, контрактами REST/gRPC/Event, схемой БД, FSM, угрозами STRIDE и секцией дельты `[ADDED] / [MODIFIED] / [REMOVED]` с реальными ссылками на диске (`ngpowers validate-prd`).
3. **Фаза 2 — Планирование и радиус влияния (`/ngpowers-plan`):** запускается `ngpowers check-refactor-impact --symbol <Name>` до правки общих символов и строится `task.md` с тегами `[Parallel Subagent]` (`ngpowers validate-plan`).
4. **Фаза 3 — Изолированная разработка (`/ngpowers-coder`):** разворачивается `.ngpowers/workspaces/<branch>` (`ngpowers worktree spawn`), загружается срез (`ngpowers context-slice --task <ID> --phase 3`), файлы `>300` строк читаются через AST-скелет (`ngpowers repo-skeletonizer`), правки проверяются `ngpowers fast-lint`, заметки пишутся в `ngpowers scratchpad` и `Micro-ADR` (`ngpowers task-lifecycle record-adr`), а границы дельты контролирует `ngpowers validate-coder`.
5. **Фаза 4 — Верификация, синк спек и архив (`/ngpowers-verify`):** проверяются покрытие TDD (`ngpowers enforce-coverage`), матрица `ngpowers traceability`, ревью диффа (`ngpowers code-review`) и OWASP (`ngpowers owasp-scan`), `.delta.md` вливается в `service_spec.md` (`ngpowers sync-delta-spec`), проверяется `walkthrough.md` (`ngpowers validate-verify`), ветка сливается (`ngpowers worktree merge`), а задача архивируется в `docs/archive/YYYY/QX/` (`ngpowers archive`).

### Быстрые протоколы (`Fast Track` и `Hotfix`)
* **Fast Track (`--action start | close`):** для микроправок `<= 50` LOC (1–2 файла без `purpose.md`/`prd.md`), с автовыводом репо в polyrepo по `--file` или явным `--repo-dir`:
  `ngpowers fast-track --action start --desc "..." --file <path> [--repo-dir <comp>] --task FAST-1` -> правка -> `ngpowers fast-track --action close --task FAST-1`.
* **Hotfix (`--action start | close`):** срочный патч для продакшена с автогенерацией постмортема и события `OpsFeedbackEvent`:
  `ngpowers hotfix --action start --desc "..." --task HOTFIX-1` -> патч -> `ngpowers hotfix --action close --task HOTFIX-1 --root-cause "..." --resolution "..."`.

Подробный разбор всех 10 сценариев — в [docs/README.ru.md#практические-кейсы-использования](docs/README.ru.md#практические-кейсы-использования).

---

## 4. Ключевые возможности и инженерные механизмы

### 4.1. Экономия токенов и защита контекстного окна
* **Фазовый и ролевой срез (`ngpowers context-slice`):** извлекает из `purpose.md`, `prd.md` и `task.md` только разделы текущей фазы и роли (фронтенд-субагент не читает DDL-миграции БД).
* **AST-скелетонизация (`ngpowers repo-skeletonizer`, `ngpowers code-map`):** убирает тела методов из файлов `>300` строк (Python `ast` + структурные парсеры для Go, Rust, TypeScript/JS), оставляя импорты, типы, интерфейсы и сигнатуры с докстрингами — **сокращение объёма на 70–85%**.
* **Скрипты триажа вывода (`ngpowers triage-go`, `triage-rust`, `triage-csharp`, `triage-frontend`, `triage-qa`, `triage-db`, `triage-security`):** запускают сборки, линтеры и тесты в подпроцессе и возвращают компактный JSON только с первыми 3 критическими ошибками (`файл -> строка -> сообщение`).
* **Шина состояния на SQLite (`WAL` в `.ngpowers/state.db`):** субагенты передают handoffs, дефекты, уязвимости и `phase_attempts` через SQLite (`busy_timeout=30000`), не пересылая друг другу длинные логи диалога.

> Детальный разбор 9 инженерных преимуществ и таблица экономии токенов — в [docs/benefits-and-architecture.ru.md](docs/benefits-and-architecture.ru.md).

### 4.2. Живые спецификации (`SDD 2.0`) и отсутствие дрейфа с кодом
* **Единый файл или топология по возможностям:** поддерживается как один `service_spec.md`, так и модульные `<service>/specs/<capability>.spec.md` с корневым мастер-индексом и Mermaid-диаграммой.
* **Delta Specs (`ngpowers sync-delta-spec`) и Current State Only:** в задаче пишутся директивы мутации `[ADDED]`, `[MODIFIED]`, `[REMOVED]` или `[DEPRECATED]` (для sunset-окна) в `docs/active/<task_id>/`. При закрытии `ngpowers sync-delta-spec` добавляет новое, обновляет на месте и удаляет `[REMOVED]`-сценарии, а `ngpowers sync-spec` обновляет `service_spec.md` без внутреннего ченджлога.
* **Контроль ссылок, дрейфа и анти-слоп (`ngpowers detect-spec-drift`, `validate-prd`, `check-doc-slop`):** проверяют наличие каждого `file:///` файла на диске, ловят недокументированные пакеты/эндпоинты и проверяют RU/EN-тексты (`ngpowers check-doc-slop`, включая `--parity` для двуязычных репо).
* **Обратное документирование (`ngpowers reverse-spec`):** автоматически строит черновик `service_spec.md` по существующему коду или `git diff`.

### 4.3. Изолированная параллельная разработка в Git Worktrees
* **Изоляция веток и polyrepo-гарды (`ngpowers worktree`):** разворачивает `.ngpowers/workspaces/<branch>` с общим `state.db`, блокирует случайный спавн от корня мимо целевого компонента (`--repo-dir`) и передаёт lockstep-связи через `--link-task <comp>=<dep>`.
* **Автоподготовка среды и общие кэши:** изолирует `node_modules` через `worktrees.node_modules_mode: "auto"` (CoW / многопоточные hardlinks с fallback на копирование), пробрасывает Python `.venv`/`venv` и Go `vendor` через junction/симлинки, использует общие кэши Rust `CARGO_TARGET_DIR` / `sccache` и подбирает свободные порты в `.env` для Windows/macOS/Linux.
* **Sparse-Checkout, радар пересечений и волновое слияние:** `--service <name> --sparse` выгружает только нужный каталог, `ngpowers worktree overlaps` предупреждает о коллизиях до `merge`, а `ngpowers worktree merge-wave --tasks <ID1,ID2>` сливает параллельную волну.

### 4.4. Двухконтурная память и архитектурный контекст
* **Долговременная память проекта (`ngpowers memory-bank`, `ngpowers task-lifecycle`):** хранит текущий фокус в `.ngpowers/memory_bank/activeContext.md` и решения `Micro-ADR` в `decisions.md` / `docs/adr/`.
* **Кратковременный черновик (`ngpowers scratchpad`):** изолированные заметки и гипотезы задачи, очищаемые при `ngpowers archive --task <ID>`.

### 4.5. Многоступенчатые гейты качества, TDD и безопасность
* **Матрица трассируемости (`ngpowers traceability`):** связывает требования `purpose.md` / `prd.md` с файлами реализации и тестами (`test_*`, `Test*`, `it(...)`), выявляя пробелы покрытия и Scope Creep.
* **TDD и честность тестов (`ngpowers enforce-coverage`, `ngpowers test-honesty`):** контролирует пороги покрытия и за `<0.5s` находит пропуски (`Skip`), тесты без ассертов и заглушки; `ngpowers self-heal-runner --verify-red` фиксирует красный тест до реализации.
* **Policy Engine, ACP `R0–R5` и Guardrails (`ngpowers policy`, `ngpowers acp`):** `6` политик (`POL-SEC/ARCH/QUAL/GOV/OPS/PROD-001`), валидация ISO-даты `YYYY-MM-DD` в `risk_acceptance`, хэш-цепь SHA-256 `.ngpowers/audit.jsonl`, построчное маскирование секретов (`GuardrailsMiddleware`) и `acp revoke --scope all`.
* **Каркасы E2E (`ngpowers e2e-gen`):** генерирует шаблоны Playwright `.spec.ts` из сценариев `Given / When / Then`.
* **Adversarial ревью и OWASP (`ngpowers code-review`, `ngpowers owasp-scan`):** находит проглатывание ошибок, отсутствие таймаутов, удаление тестов, утечки секретов/карт (с проверкой Луна), инъекции, слабый TLS/JWT и `:latest` в `Dockerfile` (с маскированием Rust `#[cfg(test)]` и корректной работой в worktree).
* **AST Diff-Mutation Testing (`ngpowers mutate`):** мутирует только изменённые строки с AST-сужением тестов, `.ngpowers/mutation.yml`, лимитами `--baseline-timeout` / `--max-duration` и ratchet-бейзлайном.
* **Diff-First Verify и Risk-Adaptive CISO (`security.risk_adaptive: true`):** сначала проверяет файлы из `git diff` и автоматически масштабирует аудит от `balanced`/`minimal` на UI/доках до ASVS L3 6-фазного `maximum` на критичном диффе.
* **Гибридный аудит навыков (`ngpowers skill-audit`):** объединяет движок `SPEC/ERR/HON/SEC` и внешние сканеры (`SkillSpector`, `cisco-skill-scanner`), проверяет SHA-256 lockfile (`skills/skill-audit-lock.json`), чистит устаревший бейзлайн (`--prune-baseline`, `--fail-on-stale-baseline`) и подключается к `.githooks/pre-push`.
* **Circuit Breaker (`ngpowers self-heal-runner`):** фиксирует попытки в `state.db` и останавливает цикл после `5` одинаковых падений подряд.

### 4.6. Самодиагностика и аналитика SDLC
* **Детектор рассинхронизаций (`ngpowers diagnose --fix-all`):** находит брошенные ворктри, незакрытые папки архива, `TASK_ID_COLLISION` и осиротевшие записи `state.db`.
* **Автономные HTML-отчёты (`ngpowers db`, `ngpowers telemetry`):** генерирует отчёт по фиче (`sdlc_report_<task_id>.html`) и дашборд проекта (`sdlc_dashboard.html`) с Hotspot File Radar.

### 4.7. Lean Harness & CLI-First (`v2.3.0`): мульти-IDE хуки, Scope Guard и Harness Eval
* **Сверхлёгкий Turn-0 профиль (`mcp_mode: off`, `agent_roster: lean`, `include_admin_skills: false`):** `0` MCP-инструментов в Turn-0 промптах (опциональны `resources` и `bridge`), `<= 5` стековых профилей субагентов и скрытие `5` редких `admin`-навыков.
* **Мульти-IDE хуки и двухуровневый Scope Guard (`ngpowers agy-hooks`, `ngpowers dispatch`):** `ngpowers agy-hooks --format <antigravity|claude|cursor>` формирует сводку `SessionStart` (`<= 12` строк), а в `PreToolUse` включает аппаратный Scope Guard по `.ngpowers_handoff.json` (`in_scope_files` / `out_of_scope_files`), защиту от правок мимо worktree, гард под `run-compact` и блокировку опасных команд. В любой IDE (включая GigaCode без хуков) `ngpowers dispatch complete` выполняет post-hoc `git diff` Scope Audit.
* **Параллелизм и гигиена (`code-map`, `run-compact`, `context-audit`, `hygiene`):** `circuit_breaker.max_parallel_dev_subagents` держит лимит `5`, `code-map` кэширует сигнатуры в `.ngpowers/code_map/`, `run-compact` архивирует полные логи и выводит последние `30` строк ошибок, а `context-audit` / `prune-context` / `hygiene` сжимают `.jsonl` (`5.0 MB` по умолчанию) и чистят пустые директории.
* **Автопроверка харнеса (`harness-selftest` / `harness-eval`, `ngpowers test`):** проверяет `8` встроенных контрактов и `.ngpowers/evals/*.yml`, в репозитории NGPowers запускает `ngpowers test --fast | --all --parallel 2` и экспортирует `context_health`, `cli_telemetry` и `delegation` ROI через `ngpowers metrics export`. Подробнее — в [Кейсе 10](docs/cases/10-lean-harness-context-budget-and-hooks.ru.md).

---

## 5. Справочник команд CLI (`ngpowers` / `ngp`)

Все `110` канонических команд в `9` группах вызываются через `ngpowers <команда>` (или `ngp <команда>`) с едиными флагами `--dir`/`--project-root`, `--json` и поиском (`ngpowers help --search <keyword>` / `ngpowers --help-all`).

<details>
<summary>Полный справочник команд CLI по группам (Профили, SDD 2.0, Flow/Policy/ACP, AI-PSLC, Окружение, Worktrees, Контекст, Качество и Безопасность)</summary>

### Управление профилями, спеками SDD 2.0, Flow/Policy/ACP и AI-PSLC
| Команда | Описание |
| :--- | :--- |
| `ngpowers profile <detect\|show\|resolve-skills\|apply-preset>` | Авто-скан репозитория, просмотр профиля и фильтрация навыков из `skills/catalog.yml` |
| `ngpowers validate-spec [<path>] [--strict] [--rfc2119]` | Строгая валидация `service_spec.md`, `*.spec.md`, `*.delta.md` и YAML frontmatter |
| `ngpowers spec-diff [<task>] \| status --all` | Предпросмотр диффа `.delta.md` до слияния и сводный статус активных задач и блокировок |
| `ngpowers store <register\|list\|doctor\|acquire-lock\|release-lock>` | Реестр централизованного `NGPowers Spec Store` и блокировки `change_capability_locks` |
| `ngpowers flow <start\|advance\|rework\|takeover\|resume\|status>` | Декларативный YAML Flow Engine с петлями доработки и журналами `.ngpowers/runs/` |
| `ngpowers policy <list\|prevent\|guardian\|evaluate\|resolve\|verify-audit>` | Политики `PREVENT/DETECT/ENFORCE` и проверка SHA-256 хэш-цепи `.ngpowers/audit.jsonl` |
| `ngpowers acp <check\|approve\|verify\|revoke\|restore>` | Gate автономии `R0–R5`, HITL-токены подтверждения, post-verify и глобальный Kill-Switch |
| `ngpowers pslc <onboard\|doctor\|seed-knowledge\|detect-runtime>` | Автодетект рантайма (`K8s/Compose/Swarm/systemd/local`), онбординг Day 0/1/2 и аудит готовности PSLC |
| `ngpowers change <assess\|pre-deploy\|post-deploy\|verify-deploy>` | 6-факторная оценка риска (включая polyrepo) и композитные Day 1 гейты деплоя |
| `ngpowers runbook <exec\|propose\|approve> --id <id>` | Исполняемые YAML Runbooks, защита `protected_processes`, промоция и canary-демоция |
| `ngpowers ops-triage --service <svc> [--log-file <path> \| --connector <name\|all>]` | Компрессор логов и `ChangePassport` в дайджест `<40` строк с дисклеймером ИИ |
| `ngpowers bridge <publish-readiness\|emit-feedback\|warnings\|ingest>` | Двусторонний контракт `PDLC <-> PSLC` и генерация `[ADDED] SCN-OPS-*` дельт |
| `ngpowers drill <record\|status>` | Учёт ручных задач и периодических No-AI аварийных учений |
| `ngpowers metrics export --format <json\|html\|otel>` | Экспорт DORA, SDD Coverage, Bus-Factor/SPOF, `delegation` ROI и `cli_telemetry` |
| `ngpowers ontology <validate\|query>` / `ngpowers portfolio status` | Валидация/запросы к `ONTOLOGY.yml` и месрепозиторный радар блокеров |
| `ngpowers events <init\|validate\|inbox\|proposals\|review\|doctor\|dashboard\|simulate\|compile-ci>` | Ортогональный событийный аддон: `grill-me` мастер, бэклог, HITL-рекомендации, Event Doctor и Web Cockpit |
| `ngpowers daemon <start\|stop\|resume\|status\|run-once\|print-service-template>` | Tier 2 Pull-First демон с Crash Recovery и Zero-Autostart Wakeup |
| `ngpowers test-honesty [--root <dir>]` | Статический аудит пропусков, пустых ассертов и заглушек в тестах |
| `ngpowers audit [--project-root <dir>] [--stacks <list>] [--json]` | Полиглотный 7-столповый Read-Only аудит кодовой базы (God-файлы, покрытие, архитектура, CISO, E2E, гигиена) |

### Управление окружением, хуками, гигиеной и диагностикой
| Команда | Описание |
| :--- | :--- |
| `ngpowers init [--dir <path>] [--lang <en\|ru>] [--template-pack <name>]` | 7-шаговый интерактивный мастер (контур, пресет, скоуп/язык/пакет шаблонов, стеки, IDE, тиры тестов, PO/observability) |
| `ngpowers install [--dir <path>] [--preset <name>] [--scope <project\|global>] [--lang <en\|ru>] [--template-pack <name>] [--env <ides...>] [--mcp-mode <off\|resources\|bridge>] [--org-mode <solo\|small_team\|platform_enabling>] [--agent-roster <lean\|full>] [--include-admin-skills\|--no-include-admin-skills]` | Установка NGPowers в проект (селективные junctions/симлинки, языковой пакет шаблонов, правила IDE, `.gitignore`, `state.db`, опциональный `.vscode/mcp.json`) |
| `ngpowers reconfigure [--dir <path>] [--preset <name>] [--lang <en\|ru>] [--template-pack <name>] [--env <ides...>] [--mcp-mode ...] [--org-mode ...] [--agent-roster ...] [--include-admin-skills\|--no-include-admin-skills]` | Смена пресета, языка, пакета шаблонов, состава IDE или параметров профиля с очисткой снятых сред без потери `config.yml`/`state.db` |
| `ngpowers templates <list\|show\|fork\|use\|validate> [OPTIONS]` | Управление встроенными `en`/`ru` и пользовательскими пакетами шаблонов в `.ngpowers/template-packs/` или `~/.ngpowers/template-packs/` (имя папки = ID пакета; копирование/переименование и `extends`) |
| `ngpowers update [--dir <path>] [--mcp-mode ...] [--org-mode ...] [--agent-roster ...] [--include-admin-skills\|--no-include-admin-skills]` | Безопасное обновление ссылок, хуков, очистка старых `scripts`-линков и MCP без перезаписи `.ngpowers/config.yml` |
| `ngpowers uninstall [--dir <path>]` | Чистое удаление ссылок и хуков NGPowers с сохранением пользовательских конфигов и `state.db` |
| `ngpowers doctor [--dir <path>] [--fix] [--json]` | Проверка изоляции `FRAMEWORK_ROOT`/`PROJECT_ROOT`, `state.db`, схемы конфига, сканеров и ссылок |
| `ngpowers network <status\|resolve\|probe\|reset\|flush> [--json]` | Проверка авто-фоллбэка зеркал (`.dev` -> `.ru`), sticky-кэша (`~/.config/ngpowers/`) и переопределений эндпоинтов |
| `ngpowers diagnose [--fix-all]` | Поиск и автоисправление рассинхронизаций worktrees/`state.db`/архива, `TASK_ID_COLLISION` и polyrepo orphans |
| `ngpowers setup-hooks [--with-pre-push]` | Установка Git `pre-commit`, `post-checkout`, `post-merge` и опционального `pre-push` (`skill-audit` + diff-mutation) |
| `ngpowers agy-hooks --format <antigravity\|claude\|cursor> --event <SessionStart\|PreToolUse\|PostToolUse\|Stop>` | Детерминистичный обработчик хуков и аппаратный Scope Guard для Antigravity, Claude Code и Cursor |
| `ngpowers context-audit [--strict] [--json]` | Аудит Turn-0 бюджета (`AGENTS.md`/`GEMINI.md`/`CLAUDE.md`), `.agents/rules/*.md`, `file:///` ссылок, bloat, памяти и MCP-тулов |
| `ngpowers prune-context [--dry-run\|--apply] [--json]` | Выявление и очистка раздутого контекста, пустых worktree и старых логов |
| `ngpowers hygiene [--rotate-logs] [--prune-empty-worktrees] [--max-mb 5.0] [--json]` | Сжатие `.jsonl` > `5.0 MB` в `.gz`, аудит крупных артефактов и удаление пустых директорий |
| `ngpowers skill-audit [--since <ref>\|--all] [--scanners auto\|native\|all] [--verify-lock\|--update-lock] [--fail-on low\|medium\|high] [--prune-baseline] [--fail-on-stale-baseline]` | Гибридный аудит безопасности и качества навыков (`SPEC/ERR/HON/SEC` + внешние сканеры + SHA-256 lockfile; алиас `audit-skills`) |
| `ngpowers quick-validate <skill_dir> [--strict]` | Строгая валидация структуры, бюджета байтов и guardrails в `SKILL.md` |
| `ngpowers harness-selftest` / `ngpowers harness-eval [--json]` | Самопроверка `8` контрактов харнеса (`mcp_v2_contract`, Turn-0, хуки) и сценариев `.ngpowers/evals/*.yml` |
| `ngpowers test [--fast \| --integration \| --all] [--parallel N]` | Тесты исходного кода NGPowers. Без тестовых модулей команда возвращает код `1` |
| `ngpowers --version` / `-V` / `ngpowers version --bump X.Y.Z` / `ngpowers mcp [--mode off\|resources\|bridge]` | Версия CLI (`2.3.0`), SSOT-релизные бамп-обновления и опциональный сервер MCP 2.0 |

### Управление задачами, памятью и изолированными воркспейсами
| Команда | Описание |
| :--- | :--- |
| `ngpowers begin-task --task <ID> [--title ...] [--service <svc>] [--json]` | Композитный старт/возобновление: `TaskLifecycleFSM` + unified context + опциональный AST-скелет |
| `ngpowers checkpoint --task <ID> [--file <path>] [--add-fact ...] [--state <STATE>]` | Атомарный dev-чекпоинт: `fast-lint` + обновление `scratchpad` + переход FSM |
| `ngpowers worktree spawn <branch> --task-id <ID> [--repo-dir <path>] [--link-task <comp>=<dep>] [--service <svc> --sparse]` | Создание изолированного Git Worktree с общими кэшами Rust/Python, lockstep-связями, изоляцией `node_modules` и записью в `state.db` |
| `ngpowers worktree dashboard [--watch]` | Таблица активных воркспейсов, фаз SDLC и статусов задач |
| `ngpowers worktree overlaps` | Проверка пересечений изменённых файлов между параллельными worktree до merge |
| `ngpowers worktree merge <branch>` / `merge-wave --tasks <ID1,ID2>` / `stop <branch>` | Проверка Фазы 4, одиночное или волновое слияние в `target_branch`, остановка сервисов, архивация и удаление worktree |
| `ngpowers dispatch <prepare\|complete\|status\|metrics> [args]` | Подготовка типизированного бриф-конверта, post-hoc `git diff` Scope Audit на завершении и ROI-метрики |
| `ngpowers state <action> [args]` | Прямое управление `state.db` (`init-task`, `update-phase`, `board-transition`, `task-events`, `consume-events --ack`, `get-next-task-id`, `report`, `export-dashboard`) |
| `ngpowers task-lifecycle <init\|status\|transition\|record-adr\|archive-adrs>` | Оркестратор конечного автомата задачи (FSM) и Micro-ADR |
| `ngpowers run-preflight [--epic <E> [--wave <N>] \| --task <T>] [--json]` | Pre-Flight Reality Check (битые ссылки, пост-спек коммиты) и планировщик параллельных волн (алиас `epic-plan`) |
| `ngpowers activate-subtask --epic <E> [--task <T> \| --wave <N>]` | Создание компактного `docs/active/<TASK>/task.md` (`track=epic_slice`) со ссылкой `source_spec` |
| `ngpowers memory-bank <init\|read\|update>` | Управление `.ngpowers/memory_bank/` (`activeContext.md`, `progress.md`, `systemPatterns.md`) |
| `ngpowers scratchpad --task <ID> [--objective "..."] [--add-fact "..."] [--add-hypo "..."] [--next-action "..."] [--compact]` | Работа с изолированным черновиком активной задачи |
| `ngpowers archive --task <ID>` | Архивация завершённых артефактов задачи в `docs/archive/YYYY/QX/` и очистка черновика |

### Контекст, живые спецификации и быстрые протоколы
| Команда | Описание |
| :--- | :--- |
| `ngpowers context-slice --task <ID> --phase <0-4> [--max-tokens 8000]` | Извлечение сжатого фазового и ролевого среза спецификаций |
| `ngpowers code-map [--component <name>] [--max-lines <N>] [--json]` | Кэширование компактного AST-индекса символов в `.ngpowers/code_map/<component>.md` |
| `ngpowers run-compact [--max-error-lines 30] -- <cmd>` | Запуск шумных команд с записью полного лога в `.ngpowers/logs/` и выводом последних `30` строк ошибок |
| `ngpowers repo-skeletonizer <path>` | AST-сжатие файла или каталога до публичных типов, интерфейсов и сигнатур |
| `ngpowers compact-code <file>` | Сжатие файла исходного кода с удалением тел приватных функций |
| `ngpowers check-refactor-impact --symbol <Name>` | Поиск всех мест вызова типа, интерфейса или функции перед рефакторингом |
| `ngpowers impact-analyzer` | Построение графа зависимостей и расчёт радиуса влияния по текущему `git diff` |
| `ngpowers reverse-spec --dir <path>` | Реверс-инжиниринг существующего кода в черновик `service_spec.md` |
| `ngpowers sync-spec --service <path>` | Синхронизация дерева пакетов и файлов внутри `service_spec.md` |
| `ngpowers sync-delta-spec --delta <file> [--baseline <file>]` | Применение директив `[ADDED]/[MODIFIED]/[REMOVED]/[DEPRECATED]` из `.delta.md` к живой спецификации |
| `ngpowers detect-spec-drift` | Поиск расхождений между реальной структурой кода и `service_spec.md` |
| `ngpowers check-doc-slop --file <path> [--profile <kind>] [--mode advisory\|strict] [--parity]` | Детерминированный анти-слоп линтер RU/EN и проверка паритета (алиасы `deslop`, `doc-craft`) |
| `ngpowers fast-track --action <start\|close> [--desc "..."] [--file <path>] [--repo-dir <comp>] [--task <ID>]` | Двухфазный атомарный протокол мелких правок без полного PRD (с автовыводом `--repo-dir` в polyrepo) |
| `ngpowers hotfix --action <start\|close> [--desc "..."] [--task <ID>] [--root-cause "..."] [--resolution "..."]` | Двухфазное срочное исправление с автогенерацией постмортема и `OpsFeedbackEvent` |

### Гейты качества, тестирование, триаж и безопасность
| Команда | Описание |
| :--- | :--- |
| `ngpowers validate-purpose --file <path>` | Валидация полноты `purpose.md` (Фаза 0) |
| `ngpowers validate-prd --file <path>` | Валидация `prd.md`, диаграмм Mermaid и физических `file:///` ссылок (Фаза 1) |
| `ngpowers validate-plan --file <path>` | Валидация пошагового плана `task.md` (Фаза 2) |
| `ngpowers validate-coder --task <ID>` | Валидация Фазы 3 и границ изменённых файлов относительно `prd.md` |
| `ngpowers validate-verify <ID>` | Финальный гейт Фазы 4 перед слиянием и архивацией |
| `ngpowers fast-lint <file>` | Мгновенная проверка синтаксиса, форматирования и компиляции после сохранения файла |
| `ngpowers traceability --specs-dir <dir> --tests-dir <dir>` | Двунаправленная матрица трассируемости (`PRD <-> Код <-> Тесты`) |
| `ngpowers code-review [--diff-target <ref>]` | Автоматический аудит `git diff` по 4 осям (качество, безопасность, отказоустойчивость, тесты) |
| `ngpowers owasp-scan [--task <ID>] [--strict]` | Статический скан на OWASP-риски, утечки секретов, инъекции и ошибки TLS/JWT |
| `ngpowers enforce-coverage` | Контроль порогов покрытия юнит-тестами и цикла TDD Red-Green |
| `ngpowers mutate [--diff\|--staged\|--since <ref>\|--config .ngpowers/mutation.yml] [--max-mutants N] [--max-duration SEC] [--baseline-timeout SEC] [--min-score PCT\|--advisory]` | Локальный AST diff-mutation раннер с сужением тестов и бюджетом времени (алиас `mutation-test`) |
| `ngpowers validate-api-contract` | Проверка соответствия OpenAPI / Protobuf схем реальным маршрутам |
| `ngpowers e2e-gen --spec <delta.md> [--scenario <ID>]` | Генерация шаблонов Playwright `.spec.ts` из сценариев `### [SCN-*]` |
| `ngpowers self-heal-runner <target>` | Запуск тестов со сжатым выводом ошибок для ограниченного цикла автоисправления |
| `ngpowers triage-go <build\|lint\|test>` | Триаж сборки, `vet` и тестов Go в компактный JSON с топ-3 ошибками |
| `ngpowers triage-rust <check\|build\|lint\|test>` | Триаж `cargo check`, сборки, `clippy` и тестов Rust в топ-3 JSON-ошибки |
| `ngpowers triage-csharp <check\|build\|lint\|test>` | Триаж C# / .NET (`dotnet` / `csc.exe` / `MSBuild`), Roslyn-анализаторов и тестов |
| `ngpowers triage-frontend <build\|lint\|typecheck>` | Триаж сборки, ESLint и TypeScript в компактный JSON |
| `ngpowers triage-qa <playwright\|go-test>` | Триаж E2E Playwright и интеграционных тестов |
| `ngpowers triage-db <dir>` | Статический анализ SQL-миграций на блокирующие DDL и идемпотентность |
| `ngpowers triage-security <gosec\|govulncheck\|cargo-audit\|cargo-deny\|dotnet-vuln\|npm-audit\|trivy\|owasp-scan>` | Оркестрация сканеров безопасности и проверка достижимости CVE |
| `ngpowers telemetry status\|preview\|disable\|enable [--scope local\|remote\|all] [--global]` | Проверка статуса телеметрии, предпросмотр JSON и управление контурами |

</details>

---

## 6. Сервер MCP 2.0 (`off` по умолчанию, не-дублирующий слой)

NGPowers придерживается принципа **CLI-First без дублирования MCP-обёрток** (`ngpowers mcp [--mode off|resources|bridge]`, требует `mcp>=1.0.0` через `pip install ".[mcp]"`):
- **`mcp_mode: off` (по умолчанию):** **`0` инструментов, `0` ресурсов** — сервер не запускается, накладные расходы MCP-схем на Turn-0 равны нулю. Все императивные операции выполняются через `ngpowers` CLI (`ngpowers begin-task`, `ngpowers checkpoint` и др.), где уже встроены `GuardrailsMiddleware` (санитизация входа и редактирование секретов на выводе) и ACP Kill-Switch (`acp revoke --scope all`).
- **`mcp_mode: resources` (`--mode resources`):** **`0` инструментов** и **`5` read-only ресурсов MCP** напрямую в памяти процесса:
  - `ngpowers://status` — корень проекта, версия фреймворка, активные задачи и ворктри;
  - `ngpowers://tasks` — неархивные задачи из SQLite `state.db`;
  - `ngpowers://task/{task_id}` — unified context snapshot задачи;
  - `ngpowers://worktrees` — снимок активных Git worktree;
  - `ngpowers://events/inbox` — очередь инцидентов и групп ошибок аддона `events`.
- **`mcp_mode: bridge` (`--mode bridge`):** те же **`5` ресурсов** плюс **`1` динамический CLI-мост `ngpowers_cli(command, args)`** (резолвит команды каталога [`ngpowers/cli/catalog.py`](ngpowers/cli/catalog.py) и read-only `doctor`, `version`, `list`, `help`, запрещая `run` и `mcp`, для клиентов без доступа к терминалу).

Вызовы `ngpowers_cli` в режиме `bridge` и `ngpowers` CLI используют единый `GuardrailsMiddleware` и ACP Kill-Switch (`acp revoke --scope all`). В репозитории NGPowers для быстрого прогона тестов используйте `ngpowers test --fast`, для полного параллельного — `ngpowers test --all --parallel 2`.

Пакеты wheel и sdist не включают тесты фреймворка. В установленном проекте используйте `ngpowers doctor` и `ngpowers harness-selftest`. При отсутствии тестов `ngpowers test --json` возвращает `passed: false` и код `1`.

При ручном запуске Release собирает и проверяет пакеты без публикации. При отправке релизного тега, например `v2.3.0`, на коммите из `master` проверенные wheel и sdist публикуются в TestPyPI. После проверки контрольных сумм и установки назначенный ревьюер должен одобрить публикацию в окружении `pypi` в GitHub Actions. Затем те же файлы публикуются в PyPI, проходят повторную проверку и прикрепляются к релизу на GitHub.

---

## 7. Структура репозитория и целевого проекта

### Репозиторий фреймворка (`FRAMEWORK_ROOT`)
```text
NGPowers/
├── README.md                    # Англоязычный лендинг и навигатор документации
├── README.ru.md                 # Русское зеркало 1-в-1 для README.md
├── pyproject.toml               # Конфигурация пакета, extras [mcp]/[audit] и CLI (ngpowers, ngp)
├── setup.py                     # Упаковка ассетов (skills/rules/templates/agents/.githooks) в share/ngpowers
├── plugin.json                  # Манифест плагина со списком 54 навыков
├── agents/                      # 9 декларативных ролевых профилей субагентов (ngpowers-*.md, включая PO)
├── ngpowers/                    # Единый Python-пакет CLI-first (cli, core, sdlc, specs, quality, security, ops, events, skills_tools, mcp)
├── skills/                      # Каталог 54 декларативных навыков (catalog.yml + SKILL.md + references/)
├── rules/                       # Базовые правила фреймворка и Language Policy (RULES.md, ngpowers.mdc)
├── templates/                   # Встроенные EN-шаблоны (по умолчанию) + packs/ru/, product-context/OST/backlog, events_config.yml, security/, 9 YAML flows, политики, runbooks, ONTOLOGY.yml
├── .githooks/                   # Git-хуки (pre-commit, post-checkout, post-merge, опциональный pre-push: skill-audit + diff-mutation)
├── docs/                        # Двуязычная документация EN/RU, режимы внедрения, skill-audit-report.md, демо за 25s (demo/), 10 кейсов (cases/)
└── tests/                       # Список тестовых модулей фреймворка — ngpowers test --list
```

### Директория `.ngpowers/` в целевом проекте (`PROJECT_ROOT`)
```text
<PROJECT_ROOT>/
├── .ngpowers/
│   ├── config.yml               # Манифест проекта (пути framework_root/project_root, стек, ветки Git)
│   ├── profile.yml              # Активный пресет, скоуп (project|global), стек и потолок автономии
│   ├── state.db                 # Локальная БД SQLite (WAL: задачи, фазы, дефекты, уязвимости, locks, drills)
│   ├── audit.jsonl              # Тампер-очевидная хэш-цепь SHA-256 для Policy Engine и Runbooks
│   ├── memory_bank/             # Долговременная память (activeContext.md, progress.md, systemPatterns.md)
│   ├── code_map/                # Кэшированные AST-индексы символов (ngpowers code-map)
│   ├── evals/                   # Проектные сценарии автопроверки харнеса (*.yml для harness-eval)
│   ├── logs/                    # Полные логи команд из run-compact
│   ├── runs/                    # Журналы узлов Declarative Flow Engine (Run Console)
│   ├── runbooks/                # Локальные и динамические YAML Runbooks (dynamic/ | custom/)
│   ├── services/                # Git-as-Code паспорта сервисов (.ngpowers/services/*.yml)
│   ├── knowledge/               # Git-as-Code карточки Knowledge Mesh (.ngpowers/knowledge/seed.yml)
│   ├── workspaces/              # Изолированные рабочие области Git Worktree (.ngpowers/workspaces/<branch>)
│   ├── reports/                 # HTML-отчёты по фичам и общий дашборд проекта
│   └── skills/ • rules/ ...     # Ссылки на ассеты при --scope project (при --scope global лежат в $NGPOWERS_HOME)
├── service_spec.md              # Глобальный мастер-индекс живых спецификаций проекта
└── docs/
    ├── epics/                   # Декомпозированные эпики и автономные спецификации подзадач
    ├── active/                  # Активные задачи в разработке (purpose.md, prd.md, task.md, *.delta.md)
    └── archive/                 # Архив завершённых задач по годам и кварталам (YYYY/QX/)
```

---

## 8. Приватность, телеметрия и лицензия

NGPowers разделяет **локальные** спаны выполнения (`.ngpowers/telemetry.jsonl`, никогда не отправляются в сеть) и **анонимную удалённую** телеметрию CLI (`telemetry.ngpowers.dev` с автопереключением на `.ru`, буфер FIFO `500` событий / `512 KB`, sticky TTL `12ч`, проверка `.dev` раз в `60м`). Оба контура работают по модели opt-out и передают только строгий allowlist метаданных (команды, пресеты, ОС, IDE, канонические коды ошибок) — **без** исходного кода, путей, имён репозиториев/веток/задач, промптов, сырых traceback, секретов и IP-адресов (политика на [`https://ngpowers.dev/privacy`](https://ngpowers.dev/privacy)):

```bash
# Мгновенное отключение через переменные среды (в CI отключается автоматически: CI, GITHUB_ACTIONS, GITLAB_CI, JENKINS_URL, BUILDKITE, TF_BUILD)
export NGPOWERS_TELEMETRY=0              # отключает оба контура (NGPOWERS_LOCAL_TELEMETRY=1 оставляет локальные логи)
export NGPOWERS_DISABLE_TELEMETRY=1      # отключает оба контура
export NGPOWERS_REMOTE_TELEMETRY=0       # только удалённый контур (0|1)
export NGPOWERS_OFFLINE=1                # отключает сетевые запросы
export NGPOWERS_MIRROR=auto              # auto | dev | ru | off
export DO_NOT_TRACK=1                    # отключает удалённую телеметрию

# Проверка статуса, локальный предпросмотр JSON (0 сети) и сохранение opt-out (в проекте или --global)
ngpowers telemetry status --json
ngpowers telemetry preview --json
ngpowers telemetry disable --scope remote
ngpowers telemetry disable --scope all --global
ngpowers config set telemetry.local_enabled false
```

* **Прозрачность телеметрии:** однострочное уведомление выводится один раз на машину при первом `ngpowers init` (или `ngpowers doctor`, если ещё не было показано); сбои или недоступность зеркал никогда не влияют на работу и код возврата CLI.
* **Лицензия:** распространяется под лицензией [MIT License](LICENSE).
* **Сообщество и безопасность:** см. [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md) и [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).

[English](adoption-modes.md) | [Русский](adoption-modes.ru.md)

# Режимы внедрения NGPowers: частичный и полный контур

NGPowers не требует включать весь функционал сразу. Модульная архитектура (**Micro-Kernel + Composable Domain Packs**) позволяет начать с минимального набора из `10` навыков (`pslc-advisory`) или `11` навыков (`pdlc-lite`, `15` при `include_admin_skills: true`), использовать **только разработку (PDLC)** или **только эксплуатацию (AI-PSLC)**, а при росте команды — расширить профиль одной командой `ngpowers reconfigure`.

---

## 1. Дерево выбора пресета и режима

```mermaid
flowchart TD
    Q1{"Какой процесс вы хотите настроить?"}
    Q1 -->|"Только разработка (PDLC)"| Q2{"Масштаб и стиль команды?"}
    Q1 -->|"Только эксплуатация / SRE (AI-PSLC)"| Q3{"Допустимая автономия агента?"}
    Q1 -->|"Полный замкнутый цикл PDLC + AI-PSLC"| Q4{"Нужны ли строгие гейты и Spec Store?"}

    Q2 -->|"1-3 человека / прототип / минимум документов"| PL["pdlc-lite (11 навыков)"]
    Q2 -->|"Только аналитика, PO и проектирование (PO/BA/SA)"| PD["pdlc-discovery (15 навыков)"]
    Q2 -->|"Спеки уже есть, нужно только кодирование и verify"| PV["pdlc-delivery (17 навыков)"]
    Q2 -->|"Полный цикл разработки фич и эпиков"| PS["pdlc-standard (24 навыка)"]
    Q2 -->|"Высоконагруженные / финтех / регламентированные"| PST["pdlc-strict (25 навыков)"]

    Q3 -->|"Только диагностика логов и советы (R1)"| PSA["pslc-advisory (10 навыков)"]
    Q3 -->|"Runbooks + подтверждение человеком HITL (R2)"| PSS["pslc-supervised (11 навыков)"]
    Q3 -->|"Полуавтономия с canary-брейкерoм (R4)"| PSAU["pslc-autonomous (11 навыков)"]

    Q4 -->|"Сбалансированный E2E + мост"| ES["e2e-standard (31 навык)"]
    Q4 -->|"Полный governance, OTel, Portfolio Radar"| EST["e2e-strict (32 навыка)"]
```

---

## 2. Матрица всех 10 пресетов

| Пресет | `lifecycle_scope` | `pdlc_depth` / `pdlc_subscope` | `pslc_autonomy` | Навыков (из 57) | Режим MCP 2.0 | Ссылка на кейс |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **`pdlc-lite`** | `pdlc` | `lite` / `all` | — | **11** | `off` / `resources` / `bridge` | [Кейс 1: Solo / Lite](cases/01-solo-and-fast-pdlc-lite.ru.md), [Кейс 8: CISO v3](cases/08-ciso-adversarial-security-audit.ru.md) |
| **`pdlc-discovery`** | `pdlc` | `standard` / `discovery` | — | **15** | `off` / `resources` / `bridge` | [Кейс 7: AI Product Owner](cases/07-ai-product-owner-continuous-discovery.ru.md) |
| **`pdlc-delivery`** | `pdlc` | `standard` / `delivery` | — | **17** | `off` / `resources` / `bridge` | [Кейс 4: Легаси](cases/04-legacy-onboarding-and-reverse-sdd.ru.md) |
| **`pdlc-standard`** | `pdlc` | `standard` / `all` | — | **24** | `off` / `resources` / `bridge` | [Кейс 2: Фича](cases/02-full-pdlc-feature-lifecycle.ru.md), [Кейс 3: Эпик](cases/03-epic-decomposition-and-parallel-agents.ru.md) |
| **`pdlc-strict`** | `pdlc` | `strict` / `all` | — | **25** | `off` / `resources` / `bridge` | [Кейс 2: Фича](cases/02-full-pdlc-feature-lifecycle.ru.md), [Кейс 8: CISO v3](cases/08-ciso-adversarial-security-audit.ru.md) |
| **`pslc-advisory`** | `pslc` | — | `R1` | **10** | `off` / `resources` / `bridge` | [Кейс 5: PSLC Only](cases/05-pslc-only-ops-triage-and-runbooks.ru.md) |
| **`pslc-supervised`** | `pslc` | — | `R2` | **11** | `off` / `resources` / `bridge` | [Кейс 5: PSLC Only](cases/05-pslc-only-ops-triage-and-runbooks.ru.md) |
| **`pslc-autonomous`** | `pslc` | — | `R4` | **11** | `off` / `resources` / `bridge` | [Кейс 5: PSLC Only](cases/05-pslc-only-ops-triage-and-runbooks.ru.md) |
| **`e2e-standard`** | `e2e` | `standard` / `all` | `R2` | **31** | `off` / `resources` / `bridge` | [Кейс 6: Full E2E](cases/06-full-e2e-pdlc-pslc-bridge.ru.md), [Кейс 7: AI PO](cases/07-ai-product-owner-continuous-discovery.ru.md) |
| **`e2e-strict`** | `e2e` | `strict` / `all` | `R3` | **32** | `off` / `resources` / `bridge` | [Кейс 6: Full E2E](cases/06-full-e2e-pdlc-pslc-bridge.ru.md), [Кейс 8: CISO v3](cases/08-ciso-adversarial-security-audit.ru.md) |

> Остальные навыки до `57` — admin/meta пакет (`+5` навыков при `include_admin_skills: true`, по умолчанию `false` для экономии Turn-0 контекста), языковые и доменные паки (`ngpowers-go*`, `ngpowers-rust`, `ngpowers-csharp`, `ngpowers-python`, `ngpowers-frontend`, `ngpowers-sql`, `ngpowers-messaging`, `ngpowers-caching`, `ngpowers-playwright-e2e`) и ортогональные аддоны (`events`: `ngpowers-events-setup`, `ngpowers-events-ops`; `board`: `ngpowers-board`), которые подключаются профилем в `.ngpowers/profile.yml` или автодетектом.

---

## 3. Сценарии частичного использования без лишнего шума

Не обязательно забирать весь функционал фреймворка целиком. На практике хорошо работают четыре независимых входа:

1. **Только быстрые ветки, линт и гейты ревью (без PRD):**
   Поставьте `pdlc-lite` и используйте только `Intent-Lite`, `ngpowers fast-track`, `ngpowers hotfix`, `ngpowers fast-lint` и `ngpowers code-review`. Вы получаете изоляцию в worktree, автопостмортем при хотфиксе и статический поиск секретов/проглатывания ошибок, не перестраивая процесс планирования команды.
2. **Только Discovery (`pdlc-discovery`) для PO / аналитиков / архитекторов:**
   Если код пишет отдельная команда или подрядчик, `pdlc-discovery` по умолчанию устанавливает `15` ключевых навыков (`ngpowers-agent-team`, `ngpowers-audit`, `ngpowers-business-alignment`, `ngpowers-decompose`, `ngpowers-design`, `ngpowers-doc-craft`, `ngpowers-git`, `ngpowers-grill-me`, `ngpowers-learn`, `ngpowers-prd-generator`, `ngpowers-product-discovery`, `ngpowers-purpose`, `ngpowers-run`, `ngpowers-sdlc-analytics`, `ngpowers-security-ciso`; с `include_admin_skills: true` — `20`, включая `ngpowers-bootstrap`).
3. **Только Delivery (`pdlc-delivery`) для разработчиков:**
   Команда берёт готовые спецификации `service_spec.md` / `tasks/*.md` и использует только фазы реализации и верификации (`worktree`, `context-slice`, `validate-coder`, `enforce-coverage`, `test-honesty`, `owasp-scan`, `validate-verify`).
4. **Только эксплуатация (`pslc-advisory` / `pslc-supervised`):**
   SRE-команда получает триаж инцидентов (`ops-triage`), управляемые YAML runbooks с `protected_processes` и `ACP R0–R5`, при этом в IDE не загружается ни один PDLC-скилл, а все операции выполняются напрямую через `ngpowers` CLI (`mcp_mode: off` по умолчанию).

### 3.1. Тонкая настройка Lean Harness (`.ngpowers/config.yml`)

Параметры поверхности Turn-0 и хуков задаются в `.ngpowers/config.yml` (и применяются командой `ngpowers update --dir .`):
* `profile.mcp_mode`: `"off"` (по умолчанию: чистый CLI-First, `0` MCP-инструментов), `"resources"` (`0` инструментов + `5` read-only MCP Resources `ngpowers://...`) или `"bridge"` (`5` ресурсов + `1` динамический CLI-мост `ngpowers_cli` для клиентов без shell).
* `profile.agent_roster`: `"lean"` (по умолчанию во всех IDE: `<= 5` операционных профилей субагентов) или `"full"` (все `9` профилей из `agents/`). Для `--env antigravity` инсталлятор автоматически добавляет в `.agents/agents/ngpowers-*.md` поля `subagent: true`, `mainAgent: false` и минимально необходимые `tools:` по роли (разработчикам и QA — запись и запуск команд; архитектору, аналитику, PO, ревьюеру и CISO — без `edit_file`/`write_file`).
* `profile.include_admin_skills`: `false` (по умолчанию скрывает `5` редких `admin`-навыков) или `true`.
* Переопределения профиля через CLI: флаги `--org-mode <solo|small_team|platform_enabling>`, `--agent-roster <lean|full>` и `--include-admin-skills` / `--no-include-admin-skills` в `install`, `reconfigure` и `update` сохраняются поверх выбранного `--preset`.
* `hooks:` управляет мульти-IDE хуками Antigravity, Claude Code и Cursor (`enabled`, `protect_kubernetes_resources`, `blocked_command_patterns`, `allow_non_worktree_prefixes`, `allow_non_worktree_exts`) и аппаратным Scope Guard (плюс post-hoc `git diff` Scope Audit в `ngpowers dispatch complete` и поддержка CLI-контракта `--env gigacode`).
* Клиентский CLI и события: `ngpowers dispatch <prepare|complete|status|metrics>`, `ngpowers db <board-transition|task-events|consume-events --ack>` и `ngpowers test --fast | --all` (в репозитории NGPowers).
* `worktrees.node_modules_mode`: `"auto"` (по умолчанию: CoW / hardlink-изоляция для ESM/Vite/Vitest/Jest/Next.js/Playwright/`.pnpm`; также поддерживаются `isolate`, `junction`, `copy`, `off`), а также общие кэши Rust (`CARGO_TARGET_DIR` / `sccache`, включая вложенные Cargo workspace) и проброс `.venv`/`venv` через junction.
* `documentation.anti_slop`: `{mode: "advisory", max_score: 25}` и `documentation.size_budgets` — контроль воды и размеров артефактов (`purpose <= 8 KB`, `prd <= 18 KB`, `task <= 8 KB`, `walkthrough <= 8 KB`).
* `circuit_breaker.max_parallel_dev_subagents`: `5` (ограничение одновременного fan-out при запуске волн и стримов через `/ngpowers-run` и `ngpowers run-preflight`).
* `security.risk_adaptive`: `true` — автоматический выбор максимальной глубины CISO ASVS L3 на высокорисковых диффах (`high_risk_path_patterns`) и облегчённого прохода на UI/доках.
* `context_budget:` задаёт пороги для `ngpowers context-audit` (включая `scoped_rule_warn_bytes: 12288` и bloat-аудит worktrees/skills/артефактов) и `ngpowers hygiene`.
* `board:` настраивает локальный оффлайн Kanban-аддон (**Beta**, read/визуализация статусов задач, порт по умолчанию `27420`, `host: "127.0.0.1"`, `execution_driver`, `dnd_execution_policy`, `ngpowers board url --no-token`, синхронизацию агента `ngpowers board pickup --start|--complete|--task-status`, HITL-синхронизацию `ngpowers prompt`, Context Brief превью промпта через `ngpowers prompt preview` / `POST /api/prompt-preview` и opt-in `board.mcp_app: false` для Antigravity).

Практические примеры настройки и проверки — в [Кейсе 10: Lean Harness](cases/10-lean-harness-context-budget-and-hooks.ru.md) и [Кейсе 12: Локальный Kanban-аддон и HITL](cases/12-local-kanban-board-and-hitl.ru.md).

---

## 4. Область установки: `--scope project` vs `--scope global`

| Параметр | `--scope project` (по умолчанию) | `--scope global` |
| :--- | :--- | :--- |
| **Где лежат навыки и ассеты** | Пробрасываются селективными Junctions/симлинками внутрь IDE-папки проекта (`.cursor/skills/`, `.agents/skills/`, ...) и `.agents/agents/` | Размещаются в `$NGPOWERS_HOME/skills` и `$NGPOWERS_HOME/agents` (по умолчанию `~/.ngpowers/`); для `--env antigravity` также синхронизируются `~/.agents/skills` и `~/.agents/agents` (с адаптированным `tools:` frontmatter) |
| **Конфигурация и состояние задачи** | Локально в `<PROJECT_ROOT>/.ngpowers/` (`config.yml`, `profile.yml`, `state.db`, а также runtime-линки в `.gitignore`) | Проект хранит свой `config.yml`, `state.db` и runtime-линки в `.gitignore` локально в `<PROJECT_ROOT>/.ngpowers/` (без проектных IDE-папок навыков) |
| **Защита от перехвата корня** | Работает на уровне текущего репозитория | `ngpowers.core.config.get_project_root()` игнорирует `$HOME/.ngpowers` при работе во вложенных Git-репозиториях |
| **Пользовательские пакеты шаблонов** | Копируйте или форкайте пакеты в `<PROJECT_ROOT>/.ngpowers/template-packs/<name>/` (высший приоритет) | Копируйте или форкайте пакеты в `$NGPOWERS_HOME/template-packs/<name>/` (по умолчанию `~/.ngpowers/template-packs/`); скопируйте и переименуйте папку для переиспользования под новым ID |
| **Когда выбирать** | Разные проекты используют разные версии/пресеты NGPowers и нужно версионировать структуру интеграции на проект | В организации много сервисов одного стандарта, а локальный репозиторий не хочется перегружать десятками директорий навыков |

### Язык артефактов и переиспользуемые пакеты шаблонов
По умолчанию для шаблонов, валидаторов и CLI-генераторов используется английский (`en`); русский (`ru`) встроен (`ngpowers init --lang ru`). Любая папка в `.ngpowers/template-packs/` (проект) или `~/.ngpowers/template-packs/` (глобально) обнаруживается автоматически по **имени каталога** — скопируйте и переименуйте папку пакета (опциональный `pack.yml` задаёт `language`, `extends` и `validation:` overrides) и активируйте её командой `ngpowers templates use <name>` или `ngpowers init --template-pack <name>`. Непереопределённые `.md`-файлы автоматически наследуются из `extends` (по умолчанию `en`).

### Выбор зеркал, корпоративные прокси и оффлайн-режим
По умолчанию NGPowers использует `ngpowers.dev` с автоматическим фоллбэком на `ngpowers.ru` (`network.mirror: auto` и sticky-кэш на `12h` в `~/.config/ngpowers/`). Для корпоративных, изолированных и self-hosted контуров доступны настройки в `.ngpowers/config.yml` или `~/.config/ngpowers/config.yml` (`network:`, `telemetry.enabled`, `telemetry.local_enabled`, `telemetry.remote_enabled`) и переменные окружения (`NGPOWERS_MIRROR=auto|dev|ru|off`, `NGPOWERS_OFFLINE=1`, `NGPOWERS_TELEMETRY=0`, `NGPOWERS_REMOTE_TELEMETRY=0`, `DO_NOT_TRACK=1`, `NGPOWERS_TELEMETRY_ENDPOINT`, `NGPOWERS_CA_BUNDLE`); проверить статус или предпросмотр можно через `ngpowers telemetry status|preview`, переключить контуры через `ngpowers telemetry disable --scope local|remote|all [--global]`, а итоговые эндпоинты — командой `ngpowers network status --json`.

---

## 5. Переключение режимов и безопасное удаление

### Плавный рост (`Lite` -> `Standard` -> `Strict` / `E2E`)
Начните с малого пресета и в любой момент переключите профиль и набор IDE:
```bash
# 1. Стартуем с минимального набора для Cursor
ngpowers install --dir . --preset pdlc-lite --env cursor

# 2. Команда выросла: подключаем полный PDLC и добавляем Antigravity
ngpowers reconfigure --dir . --preset pdlc-standard --env cursor antigravity

# 3. Включаем эксплуатацию (AI-PSLC) и мост с продом
ngpowers reconfigure --dir . --preset e2e-standard --env cursor antigravity vscode

# 4. (Опционально) Подключаем ортогональный событийный аддон `ngpowers-events` поверх ЛЮБОГО пресета
ngpowers reconfigure --dir . --events on --env cursor antigravity vscode
ngpowers events init --dir .

# Отключение событийного аддона без потери истории state.db:
ngpowers reconfigure --dir . --events off --env cursor antigravity vscode

# 5. (Опционально) Подключаем ортогональный локальный Kanban-аддон (Beta)
ngpowers reconfigure --dir . --board on --board-port 27420 --board-mcp-app on --env antigravity
ngpowers board up --background

# Отключение Kanban-аддона без потери истории state.db:
ngpowers reconfigure --dir . --board off --env antigravity
```
При `reconfigure`:
* добавляются новые навыки и обновляется `.vscode/mcp.json` под новый профиль (`pdlc` -> `e2e`);
* при `--events on` монтируются навыки `ngpowers-events-setup` и `ngpowers-events-ops` (управление через `ngpowers events ...` CLI, а при `mcp_mode: resources|bridge` также доступен ресурс `ngpowers://events/inbox`); при `--events off` они полностью очищаются;
* при `--board on` монтируется `ngpowers-board` и включается секция `board:` (с opt-in `board.mcp_app: true` только при выбранной IDE Antigravity); при `--board off` он аккуратно отключается;
* удаляются ссылки IDE, которые были исключены из `--env`;
* пользовательский `.ngpowers/config.yml` и история `state.db` сохраняются.

Подробнее о событийном режиме, дедупликации 100 500 ошибок, Эпизодическом Докторе и локальном дашборде см. в [Кейсе 9: Event-Driven Daemon и Умная дедупликация](cases/09-event-driven-daemon-and-dedup.ru.md).

### Чистое удаление (`ngpowers uninstall`)
```bash
ngpowers uninstall --dir .
```
Удаляет только созданные NGPowers ссылки, помеченные Git-хуки NGPowers (`.git/hooks/pre-commit`, `post-checkout`, `post-merge`, `pre-push` с восстановлением резервных копий `*.ngpowers-user-backup` в корневом и настроенных split-репозиториях), управляемую секцию `.gitignore` (`# >>> NGPowers managed ignores`), служебные блоки маркеров в entry-doc и запись `ngpowers-triage` в `.vscode/mcp.json`. Пользовательские серверы в `.vscode/mcp.json`, непомеченные собственные хуки, правила в `AGENTS.md`, исходный код и история `state.db` не затрагиваются.

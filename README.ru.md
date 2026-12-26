[English](README.md) | [Русский](README.ru.md)

# NGPowers (`v2.4.0`)

[![GitHub](https://img.shields.io/badge/GitHub-romandavydov%2Fngpowers-181717?logo=github)](https://github.com/romandavydov/ngpowers)
[![PyPI](https://img.shields.io/badge/PyPI-ngpowers-3775A9?logo=pypi&logoColor=white)](https://pypi.org/project/ngpowers/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python >= 3.9](https://img.shields.io/badge/Python-%3E%3D3.9-blue.svg)](pyproject.toml)
[![Website](https://img.shields.io/badge/Website-ngpowers.dev-0F172A)](https://ngpowers.dev)
[![Docs](https://img.shields.io/badge/Docs-ngpowers.dev%2Fdocs-0EA5E9)](https://ngpowers.dev/docs)
[![Changelog](https://img.shields.io/badge/Changelog-releases-6366F1)](https://ngpowers.dev/changelog)
[![llms.txt](https://img.shields.io/badge/Agents-llms.txt-10B981)](https://ngpowers.dev/llms.txt)
[![Telegram EN](https://img.shields.io/badge/Telegram-EN-26A5E4?logo=telegram&logoColor=white)](https://t.me/ngpowers)
[![Telegram RU](https://img.shields.io/badge/Telegram-RU-26A5E4?logo=telegram&logoColor=white)](https://t.me/ngpowers_ru)
[![MAX](https://img.shields.io/badge/MAX-NGPowers-7C3AED)](https://max.ru/channel_ngpowers)

**CLI-first, zero-MCP-by-default инженерный харнес для spec-driven AI PDLC и AI-PSLC.**

NGPowers превращает ИИ-агентов разработки в детерминированный конвейер доставки и эксплуатации с изолированными Git Worktrees, живыми delta-спецификациями, состоянием задач в SQLite (`WAL`), риск-адаптивными проверками CISO и исполняемыми SRE-ранбуками. Работает в **Cursor**, **Claude Code**, **Google Antigravity (Gemini)**, **Windsurf**, **OpenCode / Codex CLI**, **Qwen**, **VS Code** и **GigaCode** — масштабируется от solo-репозиториев (`pdlc-lite`) до мультирепо-платформ (`e2e-strict`).

> **Портал:** [ngpowers.dev](https://ngpowers.dev) (зеркало [ngpowers.ru](https://ngpowers.ru)) · **Документация:** [ngpowers.dev/docs](https://ngpowers.dev/docs) ([ngpowers.ru/docs](https://ngpowers.ru/docs)) · **Изменения:** [ngpowers.dev/changelog](https://ngpowers.dev/changelog) · **Для ИИ-агентов:** [ngpowers.dev/llms.txt](https://ngpowers.dev/llms.txt) · **Сообщество:** [Telegram (EN)](https://t.me/ngpowers) · [Telegram (RU)](https://t.me/ngpowers_ru) · [MAX](https://max.ru/channel_ngpowers)

---

## Демо CLI за 25 секунд

![Демо CLI NGPowers за 25 секунд](docs/demo/quickstart.svg)

```bash
# 1. Установка CLI-first харнеса (0 Turn-0 MCP-тулов, выборочные навыки и Git-хуки)
ngpowers init --preset pdlc-lite --env cursor --non-interactive

# 2. Создание изолированного Git Worktree + состояния задачи в SQLite WAL (master остаётся чистым)
ngpowers worktree spawn feat/NGP-1_rate-limit --task-id NGP-1 --title "Rate limiter"

# 3. Вырезка только чеклиста Фазы 3 и целей из Delta Spec
ngpowers context-slice --task NGP-1 --phase 3

# 4. Запуск тестов вне промпта и вывод только топ-3 ошибок в компактном JSON
ngpowers triage-go test
```

> Воспроизводимые записи: [`docs/demo/quickstart.tape`](docs/demo/quickstart.tape) (`vhs docs/demo/quickstart.tape`) · [`docs/demo/quickstart.cast`](docs/demo/quickstart.cast) (`asciinema play docs/demo/quickstart.cast`).

---

## Быстрый старт и установка

```bash
uv tool install ngpowers
ngpowers init --preset pdlc-lite
```

<details>
<summary>Опциональные модули (<code>[mcp]</code>, <code>[audit]</code>), установка из исходников и обслуживание</summary>

```bash
# Опциональный FastMCP stdio транспорт (`resources` / `bridge`) и внешние сканеры навыков
uv tool install "ngpowers[mcp,audit]"

# Редактируемый клон с GitHub (ветка `master`)
git clone -b master https://github.com/romandavydov/ngpowers.git
cd ngpowers && pip install -e ".[mcp]"

# Переиспользуемые пакеты шаблонов (встроенные en|ru или свои папки)
ngpowers templates fork en acme-team --scope global
ngpowers init --dir /path/to/repo --template-pack acme-team --non-interactive

# Смена пресета/IDE, диагностика, обновление ссылок и чистое удаление
ngpowers reconfigure --dir /path/to/repo --preset pdlc-standard --env cursor vscode
ngpowers doctor --dir /path/to/repo --json
ngpowers update --dir /path/to/repo
ngpowers uninstall --dir /path/to/repo
```

Используйте `uv tool install ngpowers` как основной постоянный способ установки. Разовый `uvx ngpowers init` автоматически переключается в режим копирования, чтобы `uv cache clean` не сломал ссылки в проекте. Подробный гайд: [ngpowers.dev/docs/guides/quickstart](https://ngpowers.dev/docs/guides/quickstart/).

</details>

**Попросите вашего ИИ-агента установить и настроить NGPowers:**

```text
Read https://ngpowers.dev/llms.txt (or inspect `ngpowers --help` after installation).
1. Install NGPowers CLI via `uv tool install ngpowers` (or `pip install ngpowers`).
2. Run `ngpowers profile detect --dir . --json` to inspect stacks, Git branches, and IDEs.
3. Recommend the best-fit preset (`pdlc-lite`, `pdlc-standard`, `pslc-supervised`, or `e2e-standard`) and confirm with me.
4. Run `ngpowers init --dir . --preset <chosen> --env <ide> --non-interactive` and verify with `ngpowers doctor --json`.
```

---

## Зачем NGPowers (До и после)

| Параметр | Без харнеса (база) | С NGPowers (`v2.4.0`) |
| :--- | :--- | :--- |
| **Turn-0 накладные MCP** | Сырые схемы MCP-тулов грузятся в каждый промпт | **`0` MCP-тулов** (`mcp_mode: off` по умолчанию); опционально `resources` (`5` URI) или `bridge` (`1` тул `ngpowers_cli` `<= 1500 B`) |
| **Крупные файлы и логи** | Файлы `>300` строк и логи сборок забивают контекст | **`-70–85%` токенов** за счёт AST `ngpowers repo-skeletonizer`, `code-map`, `context-slice` и `triage-*` дайджестов |
| **Слой инструкций** | Длинные промпты и раздутый штат агентов | **`-41%` токенов** за счёт EN Agent Layer (`57` `SKILL.md` + `RULES.md`) и `agent_roster: lean` (`<= 5` субагентов) |
| **Синхронизация спецификаций** | Статичные `docs/` тихо устаревают после коммитов | **Zero Spec Drift** через слияние `.delta.md` (`sync-delta-spec`), `detect-spec-drift` и `check-doc-slop --parity` |
| **Тесты и безопасность** | Пропущенные ассерты, слабые проверки, тихие ошибки | **Test Honesty (`<0.5s`)**, `traceability`, diff-`mutate`, Risk-Adaptive CISO (до ASVS `L3`) и `Circuit Breaker` (`5` попыток) |
| **Эксплуатация** | Хаотичный дебаг и небезопасные правки прода | **AI-PSLC** (`R0–R5` ACP-гейты), `<40`-строчный `ops-triage`, YAML-ранбуки и `Kill-Switch` |

> Подробный разбор 9 инженерных механизмов: **[ngpowers.dev/docs/guides/benefits-and-architecture](https://ngpowers.dev/docs/guides/benefits-and-architecture/)** · локально [docs/benefits-and-architecture.ru.md](docs/benefits-and-architecture.ru.md).

---

## Треки внедрения и 10 пресетов

Начните с трека под вашу команду и плавно расширяйте режим без переписывания конфигов и истории:

| Трек | Пресет | Что внутри | Гайд |
| :--- | :--- | :--- | :--- |
| **Solo за 10 минут** | `pdlc-lite` | Изолированные worktree, быстрые правки, проверки секретов и линта без лишней церемонии | [Сайт](https://ngpowers.dev/docs/tracks/solo-10-min/) · [Кейс 01](docs/cases/01-solo-and-fast-pdlc-lite.ru.md) |
| **Командный SDD 2.0** | `pdlc-standard` | Фазы `0–4`, живые `.delta.md`-спецификации, параллельные волны и полные гейты | [Сайт](https://ngpowers.dev/docs/tracks/team-sdd-2/) · [Кейс 02](docs/cases/02-full-pdlc-feature-lifecycle.ru.md) |
| **Ops и CISO-контроль** | `pslc-supervised` | `R2` HITL-одобрения, YAML-ранбуки, ops-триаж и модель угроз CISO | [Сайт](https://ngpowers.dev/docs/tracks/ops-ciso-guardrails/) · [Кейс 05](docs/cases/05-pslc-only-ops-triage-and-runbooks.ru.md) |

### Все 10 пресетов (`57` навыков, MCP 2.0 `off` по умолчанию)

| Пресет | Контур | Глубина / ACP | Навыки | MCP 2.0 (`off` \| `resources` \| `bridge`) | Для чего лучше |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `pdlc-lite` | `pdlc` | `lite` | **11** | `off` (0) / `resources` (5 URI) / `bridge` (1 тул) | Соло-разработка, `Intent-Lite`, `Fast Track`, `Hotfix` |
| `pdlc-discovery` | `pdlc` | `standard` | **15** | `off` (0) / `resources` (5 URI) / `bridge` (1 тул) | AI Product Owner, декомпозиция, модель угроз |
| `pdlc-delivery` | `pdlc` | `standard` | **17** | `off` (0) / `resources` (5 URI) / `bridge` (1 тул) | Реализация и верификация по готовым спекам |
| `pdlc-standard` | `pdlc` | `standard` | **24** | `off` (0) / `resources` (5 URI) / `bridge` (1 тул) | Полный PDLC (`Фазы -1..4`) + CISO + аудит |
| `pdlc-strict` | `pdlc` | `strict` | **25** | `off` (0) / `resources` (5 URI) / `bridge` (1 тул) | Строгие SDD-гейты, RFC-2119, Evidence Gate |
| `pslc-advisory` | `pslc` | `R1` | **10** | `off` (0) / `resources` (5 URI) / `bridge` (1 тул) | Read-only триаж инцидентов и инспекция |
| `pslc-supervised` | `pslc` | `R2` | **11** | `off` (0) / `resources` (5 URI) / `bridge` (1 тул) | Исполняемые YAML-ранбуки с HITL-подтверждением |
| `pslc-autonomous` | `pslc` | `R4` | **11** | `off` (0) / `resources` (5 URI) / `bridge` (1 тул) | Доверенная Ops-автономия с канареечным откатом |
| `e2e-standard` | `e2e` | `standard` / `R2` | **31** | `off` (0) / `resources` (5 URI) / `bridge` (1 тул) | Полный PDLC + AI-PSLC + замкнутый `bridge` |
| `e2e-strict` | `e2e` | `strict` / `R3` | **32** | `off` (0) / `resources` (5 URI) / `bridge` (1 тул) | Enterprise E2E, `Spec Store`, Policy Engine |

> Подробная матрица и частичное внедрение: **[ngpowers.dev/docs/guides/adoption-modes](https://ngpowers.dev/docs/guides/adoption-modes/)** · локально [docs/adoption-modes.ru.md](docs/adoption-modes.ru.md).

---

## Как это работает (архитектура и возможности)

```mermaid
flowchart LR
    REQ["Спека / Задача / Инцидент"] --> WT["Git Worktree + state.db (WAL)"]
    WT --> SL["Context Slice + AST Skeleton + Triage"]
    SL --> CODE["Работа агента + Multi-IDE Hooks"]
    CODE --> GATE["Verify • Traceability • Test Honesty • CISO"]
    GATE --> SYNC["Слияние Delta Spec и архив"]
    SYNC --> OPS["AI-PSLC ранбуки и обратная связь"]
```

* **Изолированные Git Worktrees (`ngpowers worktree`):** сохраняют `master` чистым, поддерживают полирепо `--repo-dir` и `--sparse`, переиспользуют кэши Rust/Python, ловят пересечения файлов до мержа и сливают волны через `merge-wave`.
* **Живые спецификации и анти-дрейф (`ngpowers validate-spec`, `sync-delta-spec`, `detect-spec-drift`):** держат `service_spec.md` в актуальном состоянии с проверкой `file:///` ссылок и двуязычного паритета (`check-doc-slop --parity`).
* **Lean Harness и Multi-IDE хуки (`ngpowers agy-hooks`, `dispatch`, `context-audit`):** контролируют бюджет Turn-0, `in_scope_files` Scope Guard, редакцию секретов, сжатие логов `run-compact` и самотесты `harness-eval`.
* **Качество, TDD и безопасность (`ngpowers test-honesty`, `enforce-coverage`, `owasp-scan`, `mutate`):** diff-first верификация, `6` декларативных политик (`PREVENT/DETECT/ENFORCE`), SHA-256 цепочка `audit.jsonl` и lockfile-аудит `skill-audit`.
* **CI-независимый релизный мост (`ngpowers release`):** запускает, ожидает без траты LLM-токенов, сжимает упавшие логи CI (`<= 2 KB`) и откатывает релизы в GitHub Actions, Gitea/Forgejo/GitVerse, GitLab CI, Jenkins, Bitbucket Pipelines и `custom_cli` по контракту `ReleaseVerdict v1` (`release-verdict.json` / `NGP_RELEASE_VERDICT_V1`).
* **CLI-first и опциональный MCP 2.0 (`113` команд, `9` групп):** используйте `ngpowers --help` или `ngpowers help --search <keyword>` (короткий алиас `ngp`). MCP по умолчанию `off` (`0` тулов); при необходимости включите `--mcp-mode resources` (`5` read-only `ngpowers://` URI) или `--mcp-mode bridge` (`1` динамический тул `ngpowers_cli`).
* **Ортогональные аддоны (`events`, `board`, `templates`):** опциональный Pull-First демон событий (`--events on|off`) с дедупом и веб-кокпитом, опциональный локальный Kanban-аддон (**Beta**, read/визуализация статусов задач, `--board on|off`, порт по умолчанию `27420`, синхронизация агента `ngpowers board pickup --start|--complete|--task-status`, HITL-синхронизация `ngpowers prompt`, Context Brief превью промпта (`ngpowers prompt preview`) и opt-in Antigravity `board.mcp_app: true`), а также пакеты шаблонов EN/RU/custom (`ngpowers templates`).

---

## Документация и практические кейсы

| Гайд / Кейс | Портал | Локальный файл |
| :--- | :--- | :--- |
| Хаб документации и карта сценариев | [ngpowers.dev/docs](https://ngpowers.dev/docs) | [docs/README.ru.md](docs/README.ru.md) |
| 9 инженерных механизмов и экономия токенов | [benefits-and-architecture](https://ngpowers.dev/docs/guides/benefits-and-architecture/) | [docs/benefits-and-architecture.ru.md](docs/benefits-and-architecture.ru.md) |
| Режимы внедрения и матрица пресетов | [adoption-modes](https://ngpowers.dev/docs/guides/adoption-modes/) | [docs/adoption-modes.ru.md](docs/adoption-modes.ru.md) |
| Кейс 01 — Solo и быстрый PDLC Lite | [01-solo-and-fast-pdlc-lite](https://ngpowers.dev/docs/cases/01-solo-and-fast-pdlc-lite/) | [docs/cases/01-solo-and-fast-pdlc-lite.ru.md](docs/cases/01-solo-and-fast-pdlc-lite.ru.md) |
| Кейс 02 — Полный цикл фичи PDLC | [02-full-pdlc-feature-lifecycle](https://ngpowers.dev/docs/cases/02-full-pdlc-feature-lifecycle/) | [docs/cases/02-full-pdlc-feature-lifecycle.ru.md](docs/cases/02-full-pdlc-feature-lifecycle.ru.md) |
| Кейс 03 — Декомпозиция эпиков и параллельные агенты | [03-epic-decomposition](https://ngpowers.dev/docs/cases/03-epic-decomposition-and-parallel-agents/) | [docs/cases/03-epic-decomposition-and-parallel-agents.ru.md](docs/cases/03-epic-decomposition-and-parallel-agents.ru.md) |
| Кейс 04 — Онбординг легаси и Reverse SDD | [04-legacy-onboarding](https://ngpowers.dev/docs/cases/04-legacy-onboarding-and-reverse-sdd/) | [docs/cases/04-legacy-onboarding-and-reverse-sdd.ru.md](docs/cases/04-legacy-onboarding-and-reverse-sdd.ru.md) |
| Кейс 05 — PSLC ops-триаж и ранбуки | [05-pslc-only-ops-triage](https://ngpowers.dev/docs/cases/05-pslc-only-ops-triage-and-runbooks/) | [docs/cases/05-pslc-only-ops-triage-and-runbooks.ru.md](docs/cases/05-pslc-only-ops-triage-and-runbooks.ru.md) |
| Кейс 06 — Полный E2E PDLC ↔ PSLC мост | [06-full-e2e-bridge](https://ngpowers.dev/docs/cases/06-full-e2e-pdlc-pslc-bridge/) | [docs/cases/06-full-e2e-pdlc-pslc-bridge.ru.md](docs/cases/06-full-e2e-pdlc-pslc-bridge.ru.md) |
| Кейс 07 — Непрерывное discovery AI Product Owner | [07-ai-product-owner](https://ngpowers.dev/docs/cases/07-ai-product-owner-continuous-discovery/) | [docs/cases/07-ai-product-owner-continuous-discovery.ru.md](docs/cases/07-ai-product-owner-continuous-discovery.ru.md) |
| Кейс 08 — Адверсариальный аудит безопасности CISO | [08-ciso-security-audit](https://ngpowers.dev/docs/cases/08-ciso-adversarial-security-audit/) | [docs/cases/08-ciso-adversarial-security-audit.ru.md](docs/cases/08-ciso-adversarial-security-audit.ru.md) |
| Кейс 09 — Событийный демон и дедупликация | [09-event-driven-daemon](https://ngpowers.dev/docs/cases/09-event-driven-daemon-and-dedup/) | [docs/cases/09-event-driven-daemon-and-dedup.ru.md](docs/cases/09-event-driven-daemon-and-dedup.ru.md) |
| Кейс 10 — Lean Harness, бюджет контекста и хуки | [10-lean-harness](https://ngpowers.dev/docs/cases/10-lean-harness-context-budget-and-hooks/) | [docs/cases/10-lean-harness-context-budget-and-hooks.ru.md](docs/cases/10-lean-harness-context-budget-and-hooks.ru.md) |
| Кейс 11 — CI/CD Release Bridge и ReleaseVerdict v1 | [11-cicd-release-bridge](https://ngpowers.dev/docs/cases/11-cicd-release-bridge-and-verdict/) | [docs/cases/11-cicd-release-bridge-and-verdict.ru.md](docs/cases/11-cicd-release-bridge-and-verdict.ru.md) |
| Кейс 12 — Локальный Kanban-аддон, HITL и Antigravity MCP App (Beta) | [12-local-kanban-board](https://ngpowers.dev/docs/cases/12-local-kanban-board-and-hitl/) | [docs/cases/12-local-kanban-board-and-hitl.ru.md](docs/cases/12-local-kanban-board-and-hitl.ru.md) |

---

## Приватность, телеметрия и лицензия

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

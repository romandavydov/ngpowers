[English](README.md) | [Русский](README.ru.md)

# Документация NGPowers (`v2.3.0`)

Этот раздел объединяет подробное описание архитектуры, доказанных инженерных преимуществ фреймворка, матрицу режимов внедрения (от минимального `PDLC Lite` до связки `PDLC + AI-PSLC`) и 12 пошаговых практических кейсов с рабочими командами CLI и MCP.

---

## Навигатор: что открыть под вашу задачу

| Ваша задача | Рекомендуемый документ | Подходящий пресет |
| :--- | :--- | :--- |
| Понять, **как устроен NGPowers внутри** и за счёт чего экономятся токены, защищаются гейты и удерживается качество кода | [benefits-and-architecture.ru.md](benefits-and-architecture.ru.md) | — |
| Решить, ставить **только PDLC**, **только PSLC** или **полный E2E**, выбрать `--scope project` или `--scope global` | [adoption-modes.ru.md](adoption-modes.ru.md) | Любой из `10` пресетов |
| Стартап / пет-проект: минимум церемоний, быстрые правки `Fast Track` и `Hotfix` | [01-solo-and-fast-pdlc-lite.ru.md](cases/01-solo-and-fast-pdlc-lite.ru.md) | `pdlc-lite` (`11` навыков) |
| Разработать фичу по полному циклу **Фаз 0–4** с живыми и дельта-спеками SDD 2.0, TDD и изолированным worktree | [02-full-pdlc-feature-lifecycle.ru.md](cases/02-full-pdlc-feature-lifecycle.ru.md) | `pdlc-standard` / `pdlc-strict` |
| Разбить крупный эпик на волны подзадач, сверить дрейф (`run-preflight`) и запустить **параллельных субагентов** | [03-epic-decomposition-and-parallel-agents.ru.md](cases/03-epic-decomposition-and-parallel-agents.ru.md) | `pdlc-standard` + `Spec Store` |
| Подключить NGPowers к **легаси-проекту без документации**: Reverse-SDD, поиск дрейфа и нечестных тестов | [04-legacy-onboarding-and-reverse-sdd.ru.md](cases/04-legacy-onboarding-and-reverse-sdd.ru.md) | `pdlc-standard` / `pdlc-delivery` |
| Использовать **только AI-PSLC** для SRE / эксплуатации: триаж логов, YAML Runbooks, ACP `R0–R5`, Kill-Switch и No-AI учения | [05-pslc-only-ops-triage-and-runbooks.ru.md](cases/05-pslc-only-ops-triage-and-runbooks.ru.md) | `pslc-advisory` / `pslc-supervised` / `pslc-autonomous` |
| Запустить **полный контур E2E**: мост `PDLC <-> PSLC`, Policy Engine, `ONTOLOGY.yml`, DORA/OTel и `Portfolio Radar` | [06-full-e2e-pdlc-pslc-bridge.ru.md](cases/06-full-e2e-pdlc-pslc-bridge.ru.md) | `e2e-standard` / `e2e-strict` |
| Запустить **AI Product Owner (`Phase -1`)**: сбор сигналов OpenSearch/Sentry/ClickHouse/Grafana/Prometheus/PSLC, OST, доказательный бэклог и Outcome Review | [07-ai-product-owner-continuous-discovery.ru.md](cases/07-ai-product-owner-continuous-discovery.ru.md) | `pdlc-discovery` / `e2e-standard` |
| Провести **CISO Adversarial Security Audit** (Maximum by Default, Zero Theater, Coverage Ledger, 4 Hunters, FP-Check, Variant Analysis) | [08-ciso-adversarial-security-audit.ru.md](cases/08-ciso-adversarial-security-audit.ru.md) | Любой пресет (`security.strictness: maximum`) |
| Подключить **Event-Driven Continuous AI (Pull-First Daemon, Dedup + Event Doctor, 3-канальный бэклог)** поверх PDLC/PSLC | [09-event-driven-daemon-and-dedup.ru.md](cases/09-event-driven-daemon-and-dedup.ru.md) | Любой пресет + `--events on` (`addon: events`) |
| Оптимизировать **Turn-0 бюджет, CLI-First (`mcp_mode: off`), мульти-IDE хуки и Harness Eval** | [10-lean-harness-context-budget-and-hooks.ru.md](cases/10-lean-harness-context-budget-and-hooks.ru.md) | Любой пресет (`mcp_mode: off \| resources \| bridge`, `agent_roster: lean`) |
| Запускать, ждать за **0 LLM-токенов**, триажить и откатывать **внешние CI/CD-релизы (`ReleaseVerdict v1`)** | [11-cicd-release-bridge-and-verdict.ru.md](cases/11-cicd-release-bridge-and-verdict.ru.md) | `pslc-supervised` / `e2e-standard` / `e2e-strict` |
| Запустить **оффлайн Kanban-доску (Beta, `ngpowers board`)**, HITL-синхронизацию `ngpowers prompt` и opt-in Antigravity MCP App | [12-local-kanban-board-and-hitl.ru.md](cases/12-local-kanban-board-and-hitl.ru.md) | Любой пресет + `--board on` (`addon: board`) |
| Проверить **безопасность, честность и целостность навыков (`ngpowers skill-audit`)** | [skill-audit-report.md](skill-audit-report.md) | Все `57` навыков + SHA-256 lockfile |
| Провести Security / Code Review с привязкой к стандартам **CWE / OWASP Top 10:2025 / AI AppSec 2026** | [../templates/security/INDEX.md](../templates/security/INDEX.md) | `triage-security auto` / `security-surface` |

---

## Карта архитектуры и документации

```mermaid
flowchart LR
    HUB["docs/README.ru.md"] --> ARCH["benefits-and-architecture.ru.md<br/>Механика и плюсы в деталях"]
    HUB --> MODES["adoption-modes.ru.md<br/>Частичное vs Полное внедрение"]
    HUB --> SEC["../templates/security/INDEX.md<br/>Агентные инварианты безопасности (10 стеков)"]

    MODES -->|"Частичный PDLC"| C1["01: Solo & PDLC Lite"]
    MODES -->|"Полный PDLC"| C2["02: Фича (Фазы 0-4)"]
    MODES -->|"Эпики & Store"| C3["03: Параллельные агенты"]
    MODES -->|"Brownfield"| C4["04: Легаси & Reverse-SDD"]
    MODES -->|"Только AI-PSLC"| C5["05: Ops Triage, Runbooks, ACP"]
    MODES -->|"Полный E2E"| C6["06: PDLC <-> PSLC Bridge & Policy"]
    MODES -->|"AI Product Owner"| C7["07: Continuous Discovery & Backlog"]
    MODES -->|"CISO"| C8["08: Adversarial Security Audit"]
    MODES -->|"Addon --events on"| C9["09: Event-Driven Daemon & Dedup"]
    MODES -->|"Lean Harness"| C10["10: Turn-0, Hooks & Harness Eval"]
    MODES -->|"CI/CD Bridge"| C11["11: Release Bridge & Verdict v1"]
    MODES -->|"Addon --board on"| C12["12: Локальный Kanban (Beta)"]
```

---

## Структура разделов `docs/`

### Базовые руководства
* **[benefits-and-architecture.ru.md](benefits-and-architecture.ru.md)** — подробный разбор 9 ключевых инженерных механизмов NGPowers:
  1. 4-уровневая фильтрация контекста и экономия токенов (`70–85%` сокращения на больших файлах и логах).
  2. Живые спецификации SDD 2.0, `.delta.md` и защита от рассинхронизации с кодом.
  3. Изоляция параллельных задач в Git Worktrees + `--sparse` и поиск пересечений.
  4. Детерминированные гейты качества (`Test Honesty`, `Traceability`, `Code Review`, `OWASP`, Circuit Breaker).
  5. `Flow Engine` + декларативный `Policy Engine` + `Agent Control Plane (ACP R0–R5)`.
  6. Двусторонний контракт `PDLC <-> AI-PSLC` и защита от деградации навыков (`No-AI Drills`).
  7. Внутренняя безопасность фреймворка (Guardrails, Kill-Switch, защита от Path Traversal и Command Injection, SQLite `WAL`, ограниченный по таймауту фоллбэк зеркал `.dev` -> `.ru` через `ngpowers network`, non-editable wheel).
  8. Наблюдаемость (`DORA`, `SDD Ratio`, `Bus-Factor/SPOF`, `Delegation ROI`, `CLI Friction`, OpenTelemetry, `ONTOLOGY.yml`, `Portfolio Radar`).
  9. Lean Harness & CLI-First: `mcp_mode: off` (`0` MCP-инструментов по умолчанию, плюс `resources` на `5` read-only URI и `bridge` с `1` мостом `ngpowers_cli`), `agent_roster: lean`, мульти-IDE хуки `ngpowers agy-hooks` (Antigravity, Claude Code, Cursor) + поддержка GigaCode, аппаратный и post-hoc `git diff` Scope Guard (`in_scope_files` / `out_of_scope_files`), `max_parallel_dev_subagents`, авто-evals и `ngpowers test` (в репозитории NGPowers).
* **[adoption-modes.ru.md](adoption-modes.ru.md)** — практическое руководство по выбору степени интеграции: матрица всех `10` пресетов (`10–32` базовых навыков при `include_admin_skills: false`, до `37` с `admin` и до `57` со стеками/events/board), сравнение `--scope project` и `--scope global`, режимы MCP 2.0 (`off`: `0`, `resources`: `0` тулов / `5` read-only URI, `bridge`: `1` тул `ngpowers_cli` / `5` URI), `agent_roster: lean | full`, мульти-IDE цели (`antigravity`, `claude`, `cursor`, `opencode`, `gigacode`), сценарии апгрейда и отключения.
* **[skill-audit-report.md](skill-audit-report.md)** — итоговый отчёт гибридного аудита всех `57` навыков (`ngpowers skill-audit`: встроенный движок `SPEC/ERR/HON/SEC` + `SkillSpector` + `cisco-ai-skill-scanner`, `--fail-on low` с `0` активных замечаний, контроль устаревшего бейзлайна `--prune-baseline`/`--fail-on-stale-baseline`, исключения пользовательских `data/`) и эталонная проверка по SHA-256 lockfile.

### Практические кейсы использования
1. **[01-solo-and-fast-pdlc-lite.ru.md](cases/01-solo-and-fast-pdlc-lite.ru.md)** — минимизация рутины в маленькой команде: `pdlc-lite`, `Intent-Lite`, двухфазный `Fast Track` (включая polyrepo `--repo-dir` и автовывод репо по `--file`) и экстренный `Hotfix` с автопостмортемом.
2. **[02-full-pdlc-feature-lifecycle.ru.md](cases/02-full-pdlc-feature-lifecycle.ru.md)** — сквозная разработка фичи по Фазам `0 -> 4` в режиме `pdlc-standard` с валидаторами, `scratchpad`, `Micro-ADR` и вливанием `.delta.md`.
3. **[03-epic-decomposition-and-parallel-agents.ru.md](cases/03-epic-decomposition-and-parallel-agents.ru.md)** — декомпозиция эпика на волны (`Wave 0..N`), планировщик `/ngpowers-run` + `ngpowers run-preflight` (сверка дрейфа и бесконфликтные батчи), нулевое дублирование `epic_slice` через `activate-subtask`, общие кэши Rust/Python, `--link-task`, `worktree merge-wave` и `Spec Store`.
4. **[04-legacy-onboarding-and-reverse-sdd.ru.md](cases/04-legacy-onboarding-and-reverse-sdd.ru.md)** — быстрое введение в legacy-репозиторий: автоопределение стека, `reverse-spec`, поиск дрейфа документации (`detect-spec-drift`), AST-карты кода (`repo-skeletonizer`) и отлов фейковых тестов (`test-honesty`).
5. **[05-pslc-only-ops-triage-and-runbooks.ru.md](cases/05-pslc-only-ops-triage-and-runbooks.ru.md)** — изолированный эксплуатационный контур без PDLC: сжатие логов (`ops-triage`), цикл динамических runbook (`CANDIDATE -> dry-run -> approve -> exec`), защита критических процессов (`protected_processes`), матрица `ACP` и экстренный Kill-Switch.
6. **[06-full-e2e-pdlc-pslc-bridge.ru.md](cases/06-full-e2e-pdlc-pslc-bridge.ru.md)** — полный замкнутый контур `e2e-strict`: политики с криптографическим аудитом, передача `OpsReadinessPackage` на релизе, обратная связь инцидентов в `[ADDED] SCN-OPS-*` дельты, `ONTOLOGY.yml`, экспорт метрик и портфельный радар.
7. **[07-ai-product-owner-continuous-discovery.ru.md](cases/07-ai-product-owner-continuous-discovery.ru.md)** — контур AI Product Owner (`Phase -1`): read-only сбор сигналов из 14 внешних/универсальных коннекторов (Prometheus, Grafana, Loki, OpenSearch/Kibana/PVS, Sentry, ClickHouse, Alertmanager, Datadog, PostHog, Zabbix, Tempo/Jaeger, трекеры, `http_json`, `custom_pipe`), локальных логов и AI-PSLC, дерево возможностей OST, доказательный скоринг RICE/WSJF с Evidence Gate (`POL-PROD-001`), HITL-промоция в PDLC и Post-Release Outcome Review.
8. **[08-ciso-adversarial-security-audit.ru.md](cases/08-ciso-adversarial-security-audit.ru.md)** — контур CISO (Maximum Security by Default, Zero Theater): честный мульти-сканер `triage-security auto`, карта поверхности атаки и удалённых проверок `security-surface`, 4 Hunters + Skeptic FP-Check + Variant Analysis, Anti-Rubber-Stamp гейт `validate-security-audit` и мост в PO-бэклог.
9. **[09-event-driven-daemon-and-dedup.ru.md](cases/09-event-driven-daemon-and-dedup.ru.md)** — ортогональный модуль Event-Driven Continuous AI (`--events on`): Pull-First демон без ОС-автозапуска (`auto_respawn_on_ide`), 2-уровневая дедупликация с `Event Doctor`, 3-канальный бэклог рекомендаций (`Cockpit`/`CLI`/`MCP`), L1–L5 политики и строгое правило `NO SYNTHETIC IN PROD`.
10. **[10-lean-harness-context-budget-and-hooks.ru.md](cases/10-lean-harness-context-budget-and-hooks.ru.md)** — тонкая настройка Lean Harness & CLI-First: `mcp_mode: off | resources | bridge`, `agent_roster: lean`, `include_admin_skills: false`, мульти-IDE хуки (`ngpowers agy-hooks --format <antigravity|claude|cursor>` + `run-compact` guard), аппаратный Scope Guard, лимит `max_parallel_dev_subagents`, авто-обновление `code-map`, bloat-аудиты (`context-audit`/`hygiene`) и автопроверка `harness-eval`.
11. **[11-cicd-release-bridge-and-verdict.ru.md](cases/11-cicd-release-bridge-and-verdict.ru.md)** — сквозной **CI/CD Release Bridge (`ngpowers release`)**: шаги `0 -> 5` от установки и настройки ограниченных `token_env` для 6 провайдеров (`github_actions`, `gitea_actions` / Gitea / Forgejo / GitVerse, `gitlab_ci` вкл. `job_name:`, `jenkins`, `bitbucket_pipelines`, `custom_cli`), zero-install `ReleaseVerdict v1`, HITL `R2` подтверждения, ожидания за 0 токенов, триажа логов `<= 2 KB`, авто-инжеста в `state.db` / `EventDoctor` и отката.
12. **[12-local-kanban-board-and-hitl.ru.md](cases/12-local-kanban-board-and-hitl.ru.md)** — оффлайн **Kanban-доска (Beta, `ngpowers board`)**, read/визуализация статусов задач, HITL-синхронизация `ngpowers prompt` (`409` first-writer-wins), пресет-зависимый Drag & Drop, обратная связь `board pickup --start|--complete|--task-status`, `4` драйвера исполнения и opt-in Antigravity MCP App под тройным гейтом.

### Агентные инварианты безопасности (Стандарт 2026)
* **[../templates/security/INDEX.md](../templates/security/INDEX.md)** — компактные проверочные карточки инвариантов безопасности для ИИ-агентов (**Go**, **JS/TS/React**, **Python**, **Rust**, **C#**, **SQL/DB**, **Messaging**, **Caching/KV**, **DevOps/CI/K8s** и **QA/AppSec**).

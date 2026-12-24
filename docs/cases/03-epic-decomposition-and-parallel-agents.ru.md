[English](03-epic-decomposition-and-parallel-agents.md) | [Русский](03-epic-decomposition-and-parallel-agents.ru.md)

# Кейс 3 (Крупный эпик и параллельные агенты): Decompose, волны, Worktrees и Spec Store

**Контекст команды:** кросс-сервисный эпик `EPIC-10` — добавление подписки с биллингом на Go (`billing-svc`), личным кабинетом на React (`web-portal`) и SQL-миграцией. Над эпиком одновременно работают несколько ИИ-субагентов (Backend, Frontend, QA).

**Выбранный режим:** `pdlc-standard` + централизованный реестр `Spec Store` для общих блокировок возможностей.

---

## Шаг 1. Мультиролевая декомпозиция эпика (`/ngpowers-decompose` + `/ngpowers-grill-me`)

1. Зарегистрируйте эпик и атомарно зарезервируйте связанные ID подзадач в `state.db` (`ngpowers db create-item --type epic --title "Subscriptions" --status planned` и `ngpowers db create-children --parent EPIC-10 --items-json '[...]'`), а затем запустите `/ngpowers-grill-me` и `/ngpowers-decompose`: агент анализирует ТЗ с 5 перспектив (PO, BA, Architect, Backend/Frontend Lead, Team Lead) и создаёт **двухуровневую** структуру без дублирования:
   * `docs/epics/EPIC-10_subscriptions/epic_decomposition.md` — единая матрица волн (`Wave 0`: SQL + API-контракт; `Wave 1`: Go backend + React UI; `Wave 2`: E2E).
   * `docs/epics/EPIC-10_subscriptions/tasks/TASK-101_billing_api.md`
   * `docs/epics/EPIC-10_subscriptions/tasks/TASK-102_portal_ui.md`
   * `docs/epics/EPIC-10_subscriptions/tasks/TASK-103_e2e_suite.md`

2. Запускаем Pre-Flight сверку реальности (`/ngpowers-run` -> `ngpowers run-preflight`): скрипт проверяет дрейф ссылок, пост-спек коммиты по целевым файлам, активные lockstep-зависимости (`--link-task`) и собирает бесконфликтные параллельные батчи (с учётом `circuit_breaker.max_parallel_dev_subagents`, по умолчанию `5`). После проверки активируем волну без дублирования `purpose.md`/`prd.md` — создаётся только компактный `docs/active/<TASK>/task.md` (`track=epic_slice`) со ссылкой `source_spec`:

```bash
ngpowers run-preflight --epic EPIC-10_subscriptions --json
ngpowers activate-subtask --epic EPIC-10_subscriptions --wave 1 --json
```

---

## Шаг 2. Изолированный запуск агентов со Sparse-Checkout

Backend- и Frontend-агенты работают параллельно в разных worktree, видя только свои директории в монорепозитории (или связанные `--link-task <comp>=<dep>` репо в polyrepo):

```bash
# Терминал / Агент 1 (Backend Go)
ngpowers worktree spawn feat/TASK-101 --task-id TASK-101 --title "Billing subscription API" --service services/billing-svc --sparse

# Терминал / Агент 2 (Frontend React)
ngpowers worktree spawn feat/TASK-102 --task-id TASK-102 --title "Portal subscription UI" --service apps/web-portal --sparse
```

Внутри `.ngpowers/workspaces/feat/TASK-102` автоматически изолируется `node_modules` по политике `worktrees.node_modules_mode: "auto"` (CoW или многопоточные hardlinks с безопасной перепривязкой `.pnpm`), пробрасываются Python `.venv`/`venv` и общие кэши сборки Rust (`CARGO_TARGET_DIR` / `sccache`, включая вложенные Cargo workspace), а в `.env` смещается `PORT`, чтобы оба сервиса можно было поднять одновременно без конфликта портов.

> При работе в Antigravity (`invoke_subagent`) синхронизированные профили `.agents/agents/ngpowers-*.md` содержат явный frontmatter (`subagent: true`, `mainAgent: false`, ролевой список `tools:`), поэтому `ngpowers-backend-dev`, `ngpowers-frontend-dev`, `ngpowers-dba` и `ngpowers-qa` получают `edit_file`/`write_file`/`run_command` для работы в worktree и прогона тестов, а ревьюер, архитектор и CISO остаются без прав записи в код.

---

## Шаг 3. Предотвращение коллизий через `Spec Store` Locks и `Overlaps`

Чтобы Агент 1 и Агент 2 (или соседний репозиторий) не начали менять общую бизнес-возможность `subscription-checkout` одновременно:

```bash
# Регистрация общего хранилища спецификаций (один раз на команду/монорепо)
ngpowers store register --name central --path ../platform-specs --desc "Shared SDD Store"

# Агент 1 захватывает эксклюзивный lock на capability
ngpowers store acquire-lock --task TASK-101 --service billing-svc --capability subscription-checkout --owner backend-agent --store central --json

# Попытка другого агента взять ту же capability вернёт status=conflict!
ngpowers store list-locks --store central --json
```

Параллельно тимлид или координатор (`ngpowers-agent-team`) контролирует реальные изменения по Git diff:

```bash
# Живая матрица всех активных веток и фаз
ngpowers worktree dashboard

# Ранняя детекция редактирования одного файла в двух worktree до merge
ngpowers worktree overlaps --json
```

---

## Шаг 4. Скоординированное слияние, освобождение блокировок и диагностика

После закрытия подзадач `TASK-101` и `TASK-102`:

```bash
ngpowers worktree merge-wave --tasks TASK-101,TASK-102
# (или по одной ветке: ngpowers worktree merge feat/TASK-101 --local-merge)

# При архивации блокировки release-lock снимаются автоматически (или вручную):
ngpowers store release-lock --task TASK-101 --store central

# Проверка отсутствия зависших worktree, TASK_ID_COLLISION или рассинхронизаций в state.db
ngpowers state check-id-collisions --json
ngpowers diagnose --fix-all --json
```

**Что даёт NGPowers в этом кейсе:**
* Параллельные субагенты не перезаписывают друг другу файлы и не ломают текущую ветку.
* Sparse-checkout и CoW/hardlink-изоляция `node_modules` экономят место и исключают коллизии ESM/Vite/Next.js при параллельных сборках.
* Радар пересечений `overlaps` + `change_capability_locks` устраняют дорогостоящие merge-конфликты на этапе кода, а не в PR.

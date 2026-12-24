[English](12-local-kanban-board-and-hitl.md) | [Русский](12-local-kanban-board-and-hitl.ru.md)

# Кейс 12: Локальный Kanban-аддон, HITL-промпты и Antigravity MCP App (Beta)

> [!NOTE]
> **Статус: Beta.** Сейчас доска ориентирована в первую очередь на **read/визуальный мониторинг** статусов задач, эпиков, ревизию бэклога и быструю передачу промптов. Интерактивные уточнения с агентом идут в чате IDE (доска обновляется вживую через `board pickup`), а автономный запуск с доски требует явно настроенного `cli_runner` или `builtin_llm`.

**Контекст:** продакт-овнерам и разработчикам нужна быстрая оффлайн Kanban-доска поверх `.ngpowers/state.db` и `docs/` с живым обновлением, структурированными подтверждениями `waiting_human`, строгим пресет-зависимым Drag & Drop и передачей задач в чат в один клик — без установки Node.js и без лишних MCP-тулов в остальных IDE.

**Модель работы:** stdlib HTTP/SSE-сервер без Node (`127.0.0.1:27420`), независимый от аддона `events`. Каждое перемещение проверяет FSM активного пресета, оптимистичную блокировку `tasks.version`, зависимости и гейт доказательств `POL-PROD-001`.

**Поддерживаемые пресеты:** все `10` пресетов через `--board on` (аддон `board`); opt-in `board.mcp_app: true` включается строго для Antigravity IDE.

---

## Шаг 0. Включение аддона, выбор порта и фоллбэк для нескольких проектов

Включите аддон при установке или настройте существующий репозиторий (порт по умолчанию `27420`, автоматический перебор `27420..27439` при одновременной работе нескольких проектов):

```bash
ngpowers install --dir . --preset e2e-standard --board on --env antigravity --non-interactive
ngpowers board init --port 27420 --driver auto --dnd-policy pickup_modal --mcp-app on
ngpowers board up --background
ngpowers board status --json
```

Соответствующие параметры `.ngpowers/config.yml`:

```yaml
board:
  enabled: true
  host: "127.0.0.1"
  port: 27420
  port_fallback: true
  port_range_end: 27439
  launch_mode: "on_demand"        # on_demand | auto_on_ide
  execution_driver: "auto"        # auto | antigravity | cli_runner | builtin_llm | ide_pickup
  dnd_execution_policy: "pickup_modal" # pickup_modal | require_autonomous
  mcp_app: false                  # opt-in true только для Antigravity
```

Команда `ngpowers board url` печатает активный URL (`--no-token` скрывает сессионный токен), а `ngpowers board down` корректно останавливает фоновый сервер.

---

## Шаг 1. CUJ 1 — От гипотезы к PO и обратная связь агента с доской

1. Откройте доску и создайте гипотезу (`BL-*`) или задачу со структурированными полями Context Brief (`description`, `constraints_text`, `acceptance_criteria` и отфильтрованный по профилю `owner_role`).
2. Нажмите **«Отдать PO»** (`po_refine`) — в браузерном режиме создаётся бриф `.ngpowers/inbox/board_CMD-*.md`; в Antigravity MCP App скомпилированный промпт отправляется прямо в чат в один клик.
3. Агент в IDE синхронизирует живой статус на доске через `ngpowers board pickup`:

```bash
ngpowers board pickup CMD-12345678 --start
ngpowers board pickup CMD-12345678 --complete --task-status waiting_human
ngpowers board pickup CMD-12345678 --complete --task-status planned
```

4. `--start` переводит команду в `RUNNING`. Когда агент задаёт уточняющие вопросы в чате (без отдельной формы), `--complete --task-status waiting_human` снимает бейдж ожидания подхвата и переносит карточку в **«Ждут ответа»** (`actor_source="cli"`). Наличие задачи проверяется до мутации `board_commands`, а `--error` принимается только вместе с `--fail`.
5. Промоут `BL-* -> TASK-*` переносит `hypothesis`, `out_of_scope` и `target_kpi` в запись задачи (с read-only fallback для старых промоутированных задач в снапшоте, брифе и превью промпта) и проверяет `POL-PROD-001` (в `standard`/`strict` требуется `allow_experiment: true`).

---

## Шаг 2. CUJ 2 — Адаптация под пресет и строгий Drag & Drop

Доска вычисляет видимые колонки, вкладки, роли и разрешённые переходы из `.ngpowers/config.yml` (`ngpowers/board/workflow.py`):

| Пример пресета | Видимые колонки Канбана | Прямой `in_progress -> done` | Дополнительные вкладки и правила |
| :--- | :--- | :--- | :--- |
| `pdlc-lite` | `discovery`, `ready`, `in_progress`, `waiting_human`, `verify`, `done` | Разрешён | Рекомендательный `POL-PROD-001` |
| `pdlc-delivery` | `ready`, `in_progress`, `waiting_human`, `verify`, `done` | Запрещён (нужен `verify`) | `discovery` скрыт; роль PO исключается при отсутствии в профиле |
| `pdlc-discovery` | `discovery`, `ready`, `waiting_human` | Запрещён | Фокус на гипотезах и очереди PO |
| `e2e-strict` | Все `6` колонок | Запрещён (нужен `verify`) | Вкладки **Эксплуатация**, **События** (если включены), строгий `POL-PROD-001` |
| `pslc-advisory` | Открывается сразу на **Эксплуатации** | Неприменимо | Сервисы, паспорта изменений, инциденты и фидбэк |

Ключевые защиты Drag & Drop:
* Ручной перенос **в `waiting_human`** запрещён во всех пресетах (статус ставит только агент или `FlowEngine`).
* Возврат карточки на исходную колонку подсвечивается нейтрально (без ложной ошибки).
* При перетаскивании из `verify` или `pdlc-lite` `in_progress` внутри **«Завершено»** появляется встроенная зона выбора завершения/отмены (в дополнение к Quick-Drop Dock).

---

## Шаг 3. CUJ 3 — Структурированные HITL-промпты (`ngpowers prompt`) и защита `409`

Для фоновых запусков (`cli_runner`, параллельные задачи, гейты `FlowEngine`) создавайте структурированные запросы, привязанные к `tasks`, и отвечайте на них из доски или CLI:

```bash
ngpowers prompt create --task NGP-1 --kind gate_approval --payload-json '{"title":"Approve design"}' --json
ngpowers prompt list --status PENDING --json
ngpowers prompt answer --id PRM-12345678 --decision approve --via cli --json
ngpowers prompt cancel --id PRM-12345678 --json
ngpowers prompt preview --task NGP-1 --json
```

* Атомарная семантика **first-writer-wins** возвращает `409 ALREADY_ANSWERED` (exit `4` в CLI) при повторном ответе из веб-доски, чата IDE или CLI.
* При ответе, отмене или истечении TTL поле `payload_json` очищается, чтобы `.ngpowers/state.db` оставалась компактной.

---

## Шаг 4. CUJ 4 — Драйверы исполнения и механизмы безопасности

Доска работает независимо от аддона `events` и поддерживает четыре драйвера:

| Драйвер | Автономный запуск | Для чего подходит | Фоллбэк и особенности |
| :--- | :--- | :--- | :--- |
| `ide_pickup` | Нет (`pickup_only`) | Универсальный подхват в любой IDE (Cursor, VS Code, Windsurf, GigaCode) | Пишет бриф в `.ngpowers/inbox/` и показывает окно подхвата |
| `antigravity` | Нет (`pickup_only`) | Чат и хуки Antigravity IDE | В паре с `board.mcp_app: true` отправляет промпт в чат в 1 клик |
| `cli_runner` | Да (если бинарник/шаблон готов) | Headless `claude -p`, `codex exec`, `opencode run`, `gemini -p` или свой argv | Строго `shell=False`, таймаут с завершением процесса, редакция секретов |
| `builtin_llm` | Только PO/декомпозиция | Локальный Ollama/OpenAI-совместимый `po_refine` и `decompose_epic` | Для остальных команд откатывается к `ide_pickup` |

* `run_full_cycle` поддерживает режимы `guided` (checkpoint-and-resume на `waiting_human`) и `autopilot` (с фиксацией `worktrees.mandatory` и гейтов Phase 4 в брифе).
* `run_epic_dag` строит топологический план по связям `depends_on` и явно подсвечивает циклы зависимостей.
* Политика `dnd_execution_policy: require_autonomous` блокирует запуск через DnD кодом `422 AUTONOMOUS_DRIVER_REQUIRED`, если автономный драйвер не настроен.
* Активный ACP Kill-Switch (`ngpowers acp revoke --scope all`) блокирует все запуски ответом `HTTP 423`.

---

## Шаг 5. CUJ 5 — Opt-in Antigravity MCP App и контур безопасности

Нативная боковая панель Antigravity (`ui://ngpowers-board/app.html`) монтируется только при выполнении **тройного гейта**:
1. `"board"` присутствует в `profile.addons` И `board.enabled: true`.
2. `board.mcp_app: true` (по умолчанию `false`).
3. `NGPOWERS_IDE=antigravity` (или `profile.ides == ["antigravity"]`, если переменная окружения не задана).

Остальные IDE (`cursor`, `vscode`, `claude`, `opencode`, `gigacode`) получают `0` дополнительных MCP-тулов, сохраняя режимы MCP 2.0 `off` (`0` тулов), `resources` (`5` read-only URI) и `bridge` (`1` тул `ngpowers_cli`).

Гарантии безопасности:
* Привязка строго к loopback (`127.0.0.1`), проверка `Host` от DNS rebinding, проверка `Origin` от CSRF, сессионный токен + заголовок `X-NGP-Token` для `POST`-мутаций и allowlist чтения артефактов (`docs/`).
* Полностью оффлайн однофайловый HTML MCP App (`<= 200 KB`, без внешних URL) с проверкой SHA-256 вендорного `brand.css`.
* Анонимная телеметрия SSOT v1 без PII (`board_up`, `board_create_task`, `board_create_hypothesis`, `board_move_task`, `board_bulk_transition`, `board_prompt_answer`, `board_dispatch`, `board_pickup`, `board_mcp_app_open`).

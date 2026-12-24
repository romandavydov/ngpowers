[English](09-event-driven-daemon-and-dedup.md) | [Русский](09-event-driven-daemon-and-dedup.ru.md)

# Кейс 9: Модульный `ngpowers-events` (Tier 2 Daemon, Встроенный анализатор, Дашборд, Умная дедупликация и Доктор)

**Контекст:** разработчик или команда на большом проекте подключает потоки данных в локальное окружение (логи файлов/Docker/K8s/Loki/OpenSearch/Elasticsearch/PVS proxy и `bsearch`, ошибки Sentry, алерты и метрики Prometheus/Grafana/Alertmanager/Datadog/Zabbix, почту IMAP, GitHub issues или `custom_pipe` скрипт). Это защищает от шторма в `100500` однотипных `ERROR`, работает **без зоопарка сторонних CLI-агентов** и позволяет безопасно управлять рекомендациями через локальный дашборд.

**Особенность:** аддон `events` полностью **ортогонален** `pdlc`, `pslc` и `e2e` — включается и выключается одной командой без следов и **без записи в автозапуск ОС**.

---

## Шаг 1. Включение аддона и `grill-me` настройка

```bash
# Подключить аддон поверх любого текущего пресета (pdlc-lite, pdlc-standard, pslc-*, e2e-*)
ngpowers reconfigure --dir . --events on --env cursor antigravity

# Запустить 7-шаговый интерактивный мастер с автодетектом, Release-Visibility Audit и Dry-Run симуляцией
ngpowers events init --dir .
```

Что делает мастер `ngpowers events init`:
1. Автоматически проверяет локальную `Ollama`, переменные окружения и **проводит Release-Visibility Audit** (если в сервисе нет публикации `commit_sha`/`version` в логах и `/healthz`, автоматически создаёт PDLC-предложение `observability_gap`).
2. Включает безопасный стартовый **`shadow_mode: true`** (3–7 дней 0 внешних мутаций — только наполнение дашборда).
3. Выбирает `wake_policy: auto_respawn_on_ide` (самовосстановление после перезагрузки ПК при открытии IDE **без автозапуска ОС**).
4. Генерирует валидированную секцию `events:` в `.ngpowers/config.yml` и чистый `.ngpowers/.env.example` (без секретов).
5. Прогоняет Dry-Run симуляцию (`ngpowers events simulate --burst 1000`), подтверждая, что 1000 ошибок схлопнулись в 1 группу, prompt injection заблокирован, а Доктор поймал Post-Deploy Zombie.

---

## Шаг 2. Запуск демона и утренний разбор в Дашборде

```bash
# Один детерминированный тик для проверки
ngpowers daemon run-once

# Или запуск фонового Tier 2 демона
ngpowers daemon start

# Открыть локальный защищённый Web Cockpit (127.0.0.1:8788, 256-bit session token + CSRF/DNS-Rebinding shield)
ngpowers events dashboard

# Или выгрузить статический автономный HTML-отчёт без открытия порта
ngpowers events dashboard --static
```

В Дашборде или через `ngpowers events review` / `ngpowers events proposals` в CLI (при `mcp_mode: resources|bridge` очередь также доступна по read-only ресурсу `ngpowers://events/inbox`):
* **Backlog (Inbox):** приоритетная очередь групп (с резервом **30% бюджета LLM строго под P0/CRITICAL**), счётчик сжатия и статус относительно деплоев (`FIX_MERGED_PENDING_DEPLOY`, `DEPLOYED_AWAITING_NATURAL_TRAFFIC`, `FIX_ROLLED_BACK`). Привязка исправлений через `ngpowers events link <GRP-ID> --commit <SHA>` включает Release-Aware подавление.
* **Agent Proposals (HITL):** рекомендации от встроенного `builtin_analyzer` — рекомендуемый статус группы, предложенные правила дедупликации в `SHADOW` (прошедшие ReDoS-фильтр и `0 collisions` по истории) и PDLC-задачи. Любое решение (`Approve` / `Override` / `Reject`) записывается в `proposal_feedback`, улучшая будущие рекомендации.
* **Doctor & Sources:** read-only `ngpowers events doctor --dry-run` (или с сохранением `ngpowers events doctor`) для всех 6 базовых проверок (Post-Deploy Zombie, Stale Pending Deploy, Bucket Entropy против пере-дедупликации, Volume Spike, Flapping, Connector Dead-Man's Switch) и Release-Visibility Auto-Audit.

---

## Шаг 3. Строгие правила деплоя (`L4`/`L5`) и экстренная остановка

* Для `L4_deploy_nonprod` и `L5_deploy_prod` валидатор `ngpowers events validate` **Fail-Closed** требует `deploy_cmd`, `verify_cmd` и `rollback_cmd` (плюс `accountable_human` и `canary_watch` для `L5`).
* **Запрет синтетики в проде (`NO SYNTHETIC IN PROD`):** в `L5_deploy_prod` разрешены только пассивные проверки готовности деплоя (`kubectl rollout status`, `docker inspect`, `systemctl is-active`, read-only `GET /healthz|/version`) и пассивное наблюдение реального трафика. Любые `pytest`/`playwright`/`k6`/`curl -X POST` жёстко блокируются.
* **Экстренная остановка:** кнопка **EMERGENCY KILL-SWITCH** в шапке дашборда, `ngpowers acp revoke --scope all`, `ngpowers daemon stop` (ставит `desired_state = STOPPED`, так что `auto_respawn_on_ide` не поднимет демон вопреки вашей воле) или файл `.ngpowers/STOP_DAEMON`.
* **24/7 на сервере (по желанию):** `ngpowers daemon print-service-template --target docker` (печатает шаблон в `stdout`, никогда не меняя системные файлы ОС).

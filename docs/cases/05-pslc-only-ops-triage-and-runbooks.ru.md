[English](05-pslc-only-ops-triage-and-runbooks.md) | [Русский](05-pslc-only-ops-triage-and-runbooks.ru.md)

# Кейс 5 (Только AI-PSLC): Полный жизненный цикл сервиса Day 0 – Day N

**Контекст команды:** SRE / Дежурная команда эксплуатации (`checkout-svc`), отвечающая за эксплуатационную готовность, безопасные релизы, инциденты, проблемы, Knowledge Mesh и вывод сервисов из эксплуатации. Разработка может жить по своему процессу без установки PDLC-скиллов.

**Выбранный режим:** только AI-PSLC: `pslc-advisory` (`R1`, `10` навыков) -> `pslc-supervised` (`R2`, `11` навыков) -> `pslc-autonomous` (`R4`, `11` навыков); MCP 2.0 `off` (`0` инструментов, CLI-First по умолчанию), либо опциональные `resources` (`5` read-only URI) / `bridge` (`1` динамический мост `ngpowers_cli`).

---

## Шаг 1. Установка только эксплуатационного профиля (`--preset pslc-*`)

```bash
cd checkout-ops-repo

# Старт с supervised-режима (0 навыков PDLC, CLI-First по умолчанию mcp_mode=off)
ngpowers install --dir . --preset pslc-supervised --env cursor --non-interactive
```

В `.ngpowers/config.yml -> pslc.orr_enforcement` настраивается строгость ORR-гейта (`strict_only | always | advisory | off`, также спрашивается в интерактивном `ngpowers init`).

---

## Шаг 2. Day 0 — Паспорт сервиса, Граф Blast Radius и ORR-гейт

```bash
# Синхронизация Git-as-Code паспорта сервиса (templates/service_passport.yml)
ngpowers service sync --file service_passport.yml --json

# Детерминированная проверка Operational Readiness Review (7 критериев)
ngpowers service orr --service checkout-svc --strict --json

# Проверка транзитивного графа зависимостей и Blast Radius
ngpowers service graph --service checkout-svc --json

# Проверка остатка SLO Error Budget
ngpowers service slo-status --service checkout-svc --json
```

---

## Шаг 3. Day 1 — Pre-Deploy Change Risk Assessment и Post-Deploy Verify

```bash
# 6-факторная оценка риска изменения до выката (tier, blast radius, hotspots, миграции/IaC, error budget, rollback/ORR)
ngpowers change assess --service checkout-svc --base main --env prod --rollback docs/rollback.md --json

# После выката — автоматическая проверка здоровья, SLO-порогов и свежих логов
ngpowers change verify-deploy --service checkout-svc --deployment-id DEP-1234 \
  --verify-cmd "curl -sf http://localhost:8080/healthz" --observed-error-rate 0.04 --observed-p99-ms 190 --json
```

---

## Шаг 4. Day 2 — Инцидентный FSM, Multi-Source Triage, Runbooks с HITL-токеном и Problem Management

```bash
# 1. Открытие инцидента и multi-source триаж (JSON-логи, stacktrace, временная корреляция деплоев, подбор Runbooks/KM и все включённые внешние коннекторы наблюдаемости через `sources=["external"]`, `since="2h"`)
ngpowers incident open --service checkout-svc --severity sev2 --env prod --title "502 burst on Redis timeout" --commander alice --json
ngpowers incident triage --id INC-100 --log-file ./logs/incident_502.log --files services/checkout/retry.py --json

# 2. Симуляция и выполнение Runbook с реальным одноразовым HITL-токеном с TTL
ngpowers runbook list --service checkout-svc --json
ngpowers runbook exec --id base-release-rollback --service checkout-svc --env prod --dry-run --json
ngpowers runbook exec --id base-release-rollback --service checkout-svc --env prod --json   # вернёт WAITING_HITL + HITL-...
ngpowers acp approve --token HITL-XXXX --approver sre-lead --rollback-plan "kubectl rollout undo deploy/checkout" --json
ngpowers incident mitigate --id INC-100 --runbook base-release-rollback --env prod --hitl-token HITL-XXXX --json

# 3. Blameless Postmortem, закрытие с обратной связью SCN-OPS-* и кластеризация хронических проблем
ngpowers incident postmortem --id INC-100 --root-cause "Missing Redis retry budget" --approve --approver sre-lead --json
ngpowers incident close --id INC-100 --category reliability_risk --json
ngpowers problem detect --service checkout-svc --json
```

**Экстренный Kill-Switch и статус ACP:**
```bash
ngpowers acp status --json
ngpowers acp revoke --scope all --reason "Latency anomaly on checkout-svc" --json
ngpowers acp restore --scope all --json
```

---

## Шаг 5. Day 2/N — Живой Knowledge Mesh, No-AI Drills, Метрики PSLC и Sunset

```bash
# Поиск инструкций, контроль просрочки SLA и пересмотр знаний
ngpowers knowledge query --service checkout-svc --query "redis timeout" --json
ngpowers knowledge stale --service checkout-svc --json
ngpowers knowledge review --id KM-INC-100 --reviewer alice --json

# Анти-деградация навыков (No-AI учения) и экспорт метрик PSLC + DORA
ngpowers drill record --type no_ai_drill --engineer alice --service checkout-svc --scenario DRILL-REDIS-FAILOVER --outcome passed --json
ngpowers drill status --json
ngpowers drill list --service checkout-svc --limit 10 --json
ngpowers metrics export --format html --output .ngpowers/reports/pslc_dora.html

# Day N: безопасный вывод сервиса из эксплуатации (блокируется при наличии потребителей или открытых инцидентов)
ngpowers service deprecate --service checkout-svc --sunset-plan docs/sunset.md --json
ngpowers service decommission --service checkout-svc --json
```

Навык: `ngpowers-pslc-drills` — No-AI учения GameDay, steady-state/abort-контракты и квоты ручных задач.

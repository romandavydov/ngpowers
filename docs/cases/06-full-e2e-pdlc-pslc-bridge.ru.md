[English](06-full-e2e-pdlc-pslc-bridge.md) | [Русский](06-full-e2e-pdlc-pslc-bridge.ru.md)

# Кейс 6 (Полный контур E2E `e2e-strict`): Мост `PDLC <-> AI-PSLC`, Policy Engine и Portfolio Radar

**Контекст команды:** зрелая инженерная организация с несколькими сервисами (`checkout-svc`, `payments-svc`), едиными требованиями комплаенса (`strict` governance), общим `Spec Store`, регулярными деплоями и желанием автоматически превращать боевые инциденты в регрессионные сценарии и тесты.

**Выбранный режим:** `e2e-strict` (`32` навыка по умолчанию / `37` с `include_admin_skills: true`; MCP 2.0 `off` по умолчанию / `resources` на `5` URI / `bridge` с `1` тулом `ngpowers_cli`; `--events on` добавляет `2` навыка и `ngpowers://events/inbox`; `--scope global` для чистоты репозиториев).

---

## Шаг 1. Глобальная установка `e2e-strict`

```bash
ngpowers install --dir . --preset e2e-strict --scope global --env cursor vscode --non-interactive
```

Навыки монтируются в `$NGPOWERS_HOME/skills`, при этом `.ngpowers/config.yml`, `profile.yml`, `state.db` и `audit.jsonl` остаются изолированными внутри репозитория. При `--mcp-mode resources|bridge` в `.vscode/mcp.json` записываются оба ключа `"mcpServers"` и `"servers"`.

---

## Шаг 2. Declarative YAML Flow Engine и Governance Policy Engine

```bash
# 1. Запускаем оркестратор полного SDD-графа (Run Console в .ngpowers/runs/)
ngpowers flow start --flow full-sdd --task TASK-200 --json

# 2. PREVENT: какие политики действуют на стадии design в strict-треке?
ngpowers policy prevent --stage design --component checkout-svc --track strict --json

# 3. DETECT (Guardian Check без смещения автора):
#    если у TASK-200 не назначен accountable_human, нет rollback_plan_ref в каталоге сервисов
#    или есть открытый QA-дефект/уязвимость — Guardian вернёт status=blocked (POL-GOV-001 / POL-QUAL-001 / POL-SEC-001 / POL-OPS-001)
ngpowers policy guardian --task TASK-200 --json
```

Если временное исключение согласовано с риск-оунером, оно оформляется только с валидной датой истечения `YYYY-MM-DD` (строки вроде `"never"` отклоняются) и попадает в тампер-очевидную хэш-цепь:

```bash
ngpowers policy resolve --policy POL-QUAL-001 --task TASK-200 --fork risk_acceptance --owner delivery-lead --justification "Non-blocking UI cosmetic fix scheduled for next sprint" --expires 2027-01-31 --json

# Криптографическая проверка целостности всей цепочки SHA-256 в .ngpowers/audit.jsonl
ngpowers policy verify-audit --json
```

---

## Шаг 3. Прямой контракт моста (`PDLC -> AI-PSLC`) при релизе

На этапе релиза PDLC формирует эксплуатационный пакет готовности (`OpsReadinessPackage` + `ChangePassport`) со списком изменённых файлов, защищённых процессов и плана отката:

```bash
ngpowers bridge publish-readiness --task TASK-200 --service checkout-svc --protected postgres redis-server --rollback "kubectl rollout undo deploy/checkout" --json
```

Теперь при любом сбое после деплоя `ops-triage` и `runbook_engine` видят контекст недавнего изменения и запрещённые к перезапуску процессы.

---

## Шаг 4. Обратный контракт моста (`AI-PSLC -> PDLC`) после инцидента

В проде произошёл retry-шторм при таймауте Redis (`INC-77`). Эксплуатация эмитит событие обратной связи:

```bash
ngpowers bridge emit-feedback --incident INC-77 --service checkout-svc --category reliability_risk --summary "Checkout retry storm on Redis timeout" --files services/checkout/retry.py --json
```

**Что происходит автоматически без ручного копирования из тикетов:**
1. Создаётся артефакт `docs/active/OPS-INC-77/ops_inc-77.delta.md` с готовой секцией `### [ADDED] [SCN-OPS-INC-77]` (`Given / When / Then`), которая проходит `ngpowers validate-spec --strict`.
2. Обновляется узел в таблице `knowledge_mesh_nodes` со SLA на ревью (события `knowledge_node_upserted` автоматически дедуплицируются по content hash, а прагматичные PSLC-хуки подсказывают незакрытые gaps без лишнего шума).
3. Когда разработчик начинает следующую задачу по `checkout-svc`, команда предупреждений заранее напоминает о незакрытом инцидентном сценарии:
   ```bash
   ngpowers bridge warnings --service checkout-svc --json
   ```

---

## Шаг 5. Онтология, DORA/OTel-метрики и Portfolio Radar

```bash
# 1. Семантическая онтология сервисов и ограничений предметной области
ngpowers ontology validate --file templates/ONTOLOGY.yml --json
ngpowers ontology query --file templates/ONTOLOGY.yml --entity Service --json

# 2. Фиксация деплоя или промоут через CI Release Bridge (GitHub/Gitea/GitVerse/GitLab/Jenkins/Bitbucket/custom_cli)
ngpowers release promote --service checkout-svc --env prod --digest sha256:0123456789abcdef --hitl-token HITL-A1B2C3 --wait --json
ngpowers metrics record-deploy --service checkout-svc --task TASK-200 --env prod --status succeeded --json
ngpowers metrics export --format otel --json
ngpowers metrics export --format html --output .ngpowers/reports/dora.html

# 3. Портфельный радар сразу по нескольким репозиториям организации
ngpowers portfolio status --repos . ../payments-svc --json
```

---

## Итог полного цикла E2E

* **Замкнутая петля обратной связи:** каждый боевой инцидент превращается в проверяемый BDD-сценарий и регрессионный E2E/unit-тест в следующем цикле разработки.
* **Доказуемый комплаенс:** каждое решение политик, исключение рисков и автономное действие агента подписано хэш-цепочкой SHA-256 и экспортируется в DORA / OTel.
* **Масштабирование:** модель легко переносится с одного репозитория на весь портфель сервисов через `--scope global`, `Spec Store` и `Portfolio Radar`.

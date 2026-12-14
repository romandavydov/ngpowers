# Кейс 7 (AI Product Owner / Phase -1): Continuous Product Discovery, Evidence-Based Backlog и Outcome Review

**Контекст команды:** продуктовая команда (`checkout-svc`), которая хочет генерировать бэклог **не от балды**, а на основе реальных данных о системе: живых метрик и алертов из **Grafana / Prometheus / Loki**, локальных выгрузок фидбэка/аналитики (`docs/signals/`), эксплуатационных сигналов из **AI-PSLC** (`ops_feedback_events`, хронические проблемы, SLO Error Budget) и текущего состояния `As-Is` спецификаций (`service_spec.md`).

**Выбранный режим:** `pdlc-discovery` (`12` навыков по умолчанию / `17` с `include_admin_skills: true`; MCP `pdlc`: `11` compact фасадов / `53` full) для аналитиков/PO или `e2e-standard` (`29` / `34`) / `e2e-strict` (`30` навыков по умолчанию / `35` с `admin`; MCP `e2e`: `12` compact фасадов / `70` full; `+1` / `+6` с `--events on`) для полного замкнутого цикла `Product Discovery <-> PDLC <-> AI-PSLC`.

---

## Шаг 1. Автоматическая инициализация (`Zero Manual Setup`)

Настраивать YAML руками **не обязательно** — онбординг PO и `observability` работает автоматически в трёх точках (по аналогии с AI-PSLC):
1. **При первом обращении к PO-агенту** (например, *«У меня есть идея…»* или *«Сгенерируй бэклог»*): скилл `ngpowers-product-discovery` сам вызывает `ngpowers backlog setup --detect-only --json`, сканирует репозиторий на наличие Prometheus/Grafana/Loki и через короткий `grill-me` (2–4 вопроса) предлагает черновик `docs/product/product_context.md` и спрашивает, нужно ли подключать Grafana/Prometheus/Loki.
2. **В интерактивном мастере** `ngpowers init` / `ngpowers reconfigure` (**Step 7**).
3. **В `/ngpowers-bootstrap`** (**Шаг 2.7** интервью).

При желании настройки можно задать командой или скорректировать в `.ngpowers/config.yml` (токены читаются строго из ENV):

```bash
# Автодетект готовности и подсказок Grafana / Prometheus / Loki
ngpowers backlog setup --detect-only --json

# Применение (создаёт docs/product/product_context.md, docs/signals/ и обновляет config.yml)
ngpowers backlog setup --owner alice-po --north-star "Checkout Conversion >= 62%" \
  --prometheus-url http://prometheus.internal:9090 \
  --grafana-url http://grafana.internal:3000 --grafana-token-env GRAFANA_API_TOKEN \
  --loki-url http://loki.internal:3100 --json
```

*(Если внешняя наблюдаемость не нужна, передаётся `--skip-observability` — PO работает локально на коде, `state.db`, AI-PSLC и файлах `docs/signals/*.csv|jsonl|md|log`.)*

---

## Шаг 2. Сбор и сжатие сигналов со всех контуров (`Phase -1`)

```bash
# Read-only просмотр сжатого дайджеста (<40 строк) без записи в БД
ngpowers observe --service checkout-svc --json

# Сохранение нормализованных сигналов в state.db -> product_signals (с дедупликацией по raw_hash)
ngpowers backlog ingest-signals --service checkout-svc --json
```

Команда автоматически объединяет:
1. Живые метрики и алерты **Prometheus / Grafana / Loki** (при недоступности — graceful degradation без сбоя);
2. Локальные файлы фидбэка и логов из `docs/signals/`;
3. Инциденты, хронические проблемы и выгорание Error Budget из **AI-PSLC** (`pslc_bridge`);
4. Открытые QA-дефекты, уязвимости безопасности и карту `As-Is` спецификаций (`service_spec.md`).

---

## Шаг 3. Построение Opportunity Solution Tree (OST) и доказательного бэклога

Агент [`ngpowers-product-owner`](../../agents/ngpowers-product-owner.md) (скилл [`ngpowers-product-discovery`](../../skills/ngpowers-product-discovery/SKILL.md)) не генерирует фичи напрямую — сначала связывает сигналы с целевым Outcome из `docs/product/product_context.md`:

```bash
# 1. Фиксируем подтверждённую возможность (Opportunity)
ngpowers backlog opp-add \
  --outcome "Checkout Conversion Rate +8%" \
  --title "Устранить таймауты подтверждения и трение на шаге адреса" \
  --service checkout-svc \
  --signals SIG-A1B2C3D4E5 SIG-F6E5D4C3B2 --json

# 2. Добавляем доказательного кандидата (наследует Evidence от OPP) с Shape Up Appetite
ngpowers backlog add \
  --title "Автоподсказка адреса и идемпотентный retry оплаты" \
  --service checkout-svc --category value --opp OPP-XXXXXX --appetite S \
  --reach 500 --impact 2.0 --confidence 0.85 --effort 1.0 \
  --value-lift 9 --engagement-lift 8 --quality-lift 8 \
  --target-kpi "Conversion >= 62%, p99 < 250ms" \
  --rationale "Устраняет 42% drop-off на адресе и инцидент INC-77" --json

# 3. Детерминированный скоринг (RICE + WSJF + Composite), квадранты, поиск дублей и Money Pits
ngpowers backlog prioritize --service checkout-svc --json
ngpowers backlog export-md
```

В результате генерируются человекочитаемые файлы `docs/product/backlog.md` и `docs/product/opportunity_tree.md`, а идеи без реальных сигналов автоматически получают флаг `unvalidated_hypothesis` (`status: needs_validation`, ограничение `confidence <= 0.5`).

---

## Шаг 4. HITL-утверждение и перевод в активный PDLC (`Phase 0`)

В режимах `standard` и `strict` действует **Evidence Gate (`POL-PROD-001`)**: перевести `unvalidated_hypothesis` в разработку без явного `--allow-experiment` невозможно (в `lite` — рекомендательное предупреждение).

```bash
# 1. Явное HITL-утверждение ответственным человеком (пишется в SHA-256 audit.jsonl)
ngpowers backlog approve --id BL-XXXXXX --approver alice-po --json

# 2. Перевод в активную PDLC-задачу: создаёт TASK-<N>, ветку и валидный docs/active/<TASK-ID>_.../purpose.md
ngpowers backlog promote --id BL-XXXXXX --json
```

* Для `Appetite: XS/S` промоция автоматически назначает `track=lite` (без тяжёлого `prd.md`, задача сразу готова к `/ngpowers-run` -> `ngpowers-purpose` / `task.md`).
* Для `Appetite: M/L` промоция идёт в стандартный контур, а команда рекомендует вертикальную декомпозицию через `/ngpowers-decompose`.

---

## Шаг 5. Post-Release Outcome Review (`outcome_verified`)

Через `outcome_review_after_days` (по умолчанию 14 дней) после выката PO-агент проверяет фактический бизнес- и качественный эффект:

```bash
# Список релизнутых задач, ожидающих проверки бизнес-эффекта
ngpowers backlog outcome-due --json

# Фиксация вердикта (outcome_verified | iterate | sunset | inconclusive)
# При verdict=iterate или sunset флаг --create-followup автоматически создаёт следующую итерацию в бэклоге
ngpowers backlog outcome-review \
  --task TASK-201 --verdict iterate --reviewer alice-po \
  --observed-json '{"conversion_pct": 58.2, "p99_ms": 195}' \
  --notes "Latency в норме, но мобильная клавиатура перекрывает подсказки адреса" \
  --create-followup --json
```

Метрики `open_signals_count`, `active_backlog_count`, `quick_wins_count` и `outcome_verified_pct` автоматически попадают в `ngpowers metrics export` и `ngpowers portfolio status`.

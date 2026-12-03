# Кандидат в бэклог: [BL-ID] [Название]

* **Статус:** `proposed` | `needs_validation` | `approved` | `promoted` | `pruned`
* **Связанная возможность (OST):** `[OPP-ID]`
* **Сервис / Компонент:** `[service_id]`
* **Категория:** `value` | `engagement` | `quality` | `reliability` | `ux_friction` | `tech_debt`
* **Shape Up Appetite:** `XS` | `S` | `M` | `L`
* **Квадрант портфеля:** `quick_win` | `big_bet` | `fill_in` | `money_pit`
* **Ответственный за утверждение (Accountable Human):** [Имя]

---

## 1. Продуктовая гипотеза
* **Если мы** [сделаем конкретное изменение],
* **для** [целевого сегмента],
* **то** [целевая метрика Value / Engagement / Quality] вырастет на [ожидаемый сдвиг],
* **потому что** [механизм устранения боли].

## 2. Доказательная база (Evidence Trail)
> [!IMPORTANT]
> Без реальных доказательств элемент помечается `unvalidated_hypothesis = true` и не допускается в `standard`/`strict` разработку без явного флага эксперимента (`--allow-experiment`).

* `[SIG-...]` [Источник: Prometheus / Grafana / Loki / `docs/signals/...` / PSLC `INC-...` / `service_spec.md`]

## 3. Детерминированный скоринг (RICE / WSJF / Composite)
* **Reach:** `[число]` | **Impact:** `[0.25–3.0]` | **Confidence:** `[0.1–1.0]` | **Effort:** `[чел-нед / очки]`
* **Оси влияния (1–10):** Value=`[N]`, Engagement=`[N]`, Quality/Reliability=`[N]`
* **RICE Score:** `[X]` | **WSJF Score:** `[Y]` | **Composite Score:** `[Z]`
* **Обоснование приоритета (Chain-of-Thought):** [Почему этот элемент выше/ниже альтернатив]

## 4. INVEST и границы (Out-of-Scope)
* [ ] **Independent / Valuable / Estimable / Small (в пределах Appetite) / Testable**
* **Не делаем (Out-of-Scope):** [Явные ограничения]
* **Целевой KPI для Outcome Review (через 14 дней после релиза):** [Метрика + способ измерения]

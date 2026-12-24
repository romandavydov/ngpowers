[English](02-full-pdlc-feature-lifecycle.md) | [Русский](02-full-pdlc-feature-lifecycle.ru.md)

# Кейс 2 (Полный PDLC Standard / Strict): разработка фичи по Фазам `0 -> 4`

**Контекст команды:** продуктовая команда (`orders-svc` на Go/Python), добавляется механизм промокодов с лимитами применений. Требуются согласованная архитектура, строгий TDD, отсутствие Scope Creep и автоматическое обновление живых спецификаций после релиза.

**Выбранный режим:** `pdlc-standard` (`24` навыка по умолчанию / `29` с `include_admin_skills: true`) или `pdlc-strict` (`25` навыков / `30` с `admin` и обязательным `accountable_human`).

---

## Шаг 0. Инициализация и базовый срез

```bash
ngpowers install --dir . --preset pdlc-standard --env cursor antigravity
ngpowers task-lifecycle init TASK-42 --title "Promo code discount engine" --json
ngpowers state init-task --task TASK-42 --branch feat/TASK-42 --track standard --artifact-dir docs/active/TASK-42_promo_codes
```

---

## Фаза 0 (`/ngpowers-purpose`): Зачем и границы

Агент (при необходимости с опросом `/ngpowers-grill-me`) формирует `docs/active/TASK-42_promo_codes/purpose.md` с пользовательскими сценариями, метрикой и `Out-of-Scope`:

```bash
ngpowers validate-purpose --task TASK-42
```

---

## Фаза 1 (`/ngpowers-design`): Архитектура, контракты и Delta Spec

Агент создаёт:
1. `docs/active/TASK-42_promo_codes/prd.md` — диаграмма Mermaid (`flowchart`/`C4Context`), контракты API, изменения таблиц БД, FSM промокода, модель угроз и секция `1.1 Дельта-спецификация изменений` со ссылками `file:///...`.
2. Дельта-спецификацию `docs/active/TASK-42_promo_codes/promo.delta.md` с YAML frontmatter (`target_spec: services/orders/service_spec.md`) и BDD-сценариями `### [SCN-ORD-PROMO-01]` (`Given / When / Then`).

Проверяем валидаторами до написания первой строчки кода:

```bash
# Проверка PRD (секции, Mermaid, существование всех file:/// ссылок)
ngpowers validate-prd --task TASK-42

# Строгая SDD 2.0 проверка дельты и предпросмотр изменений живой спецификации
ngpowers validate-spec docs/active/TASK-42_promo_codes/promo.delta.md --strict --rfc2119 --json
ngpowers spec-diff --task TASK-42 --json
```

---

## Фаза 2 (`/ngpowers-plan`): Влияние рефакторинга и план

Перед изменением существующего сервиса `ApplyDiscount` оцениваем радиус поражения и фиксируем пошаговый `task.md`:

```bash
ngpowers check-refactor-impact --symbol ApplyDiscount --dir services/orders --json
ngpowers validate-plan --task TASK-42
```

---

## Фаза 3 (`/ngpowers-coder`): Изолированный Worktree, контекст-срезы и Fast-Lint

```bash
# 1. Создаём изолированный worktree (artifact_dir docs/active/TASK-42_promo_codes сохраняется!)
ngpowers worktree spawn feat/TASK-42 --task-id TASK-42 --title "Promo code engine"

# 2. Агент забирает только срез Фазы 3 (без лишнего шума Фазы 0)
ngpowers context-slice --task TASK-42 --phase 3 --json

# 3. Если есть крупный файл >300 строк, агент читает сначала его AST-скелет или постоянный индекс code-map
ngpowers repo-skeletonizer services/orders/internal/usecase/order.py --max-lines 150
ngpowers code-map --component orders

# 4. TDD Red: фиксируем падение теста ДО реализации
# (через `ngpowers self-heal-runner --verify-red` или `ngpowers begin-task --task TASK-42`)
# Редактируем код в .ngpowers/workspaces/feat/TASK-42/ ...

# 5. Мгновенная проверка синтаксиса, сжатый прогон тестов, запись фактов и архитектурного решения (Micro-ADR)
ngpowers fast-lint .ngpowers/workspaces/feat/TASK-42/services/orders/internal/usecase/promo.py
ngpowers run-compact -- pytest tests/
ngpowers scratchpad --task TASK-42 --add-fact "Discount capped at 90% in PromoValidator" --next-action "Run phase 4 verify"
ngpowers task-lifecycle record-adr TASK-42 --title "Idempotent promo redemption" --context "Concurrent checkouts" --decision "Use UNIQUE(order_id, promo_id)" --consequences "Requires migration index"

# 6. Валидация Фазы 3: отсутствие Scope Creep (изменены только файлы из prd.md)
ngpowers validate-coder --task TASK-42
```

---

## Фаза 4 (`/ngpowers-verify`): Качество, безопасность, слияние и архив

```bash
# 1. Генерация шаблона E2E-теста по сценарию дельты (при необходимости)
ngpowers e2e-gen --spec docs/active/TASK-42_promo_codes/promo.delta.md --output tests/e2e/promo.spec.ts

# 2. Проверка покрытия, анти-фейковый сканер тестов и трассируемость
ngpowers enforce-coverage --json
ngpowers test-honesty --root . --json
ngpowers traceability --specs-dir docs/active/TASK-42_promo_codes --tests-dir tests --json

# 3. Независимое ревью диффа, сканер секретов/OWASP и опциональные проверки (anti-slop / diff-mutation)
ngpowers code-review --task TASK-42 --fail-on-empty --json
ngpowers owasp-scan --task TASK-42 --strict --json
ngpowers check-doc-slop --file docs/active/TASK-42_promo_codes/walkthrough.md --mode advisory
ngpowers mutate --diff --advisory

# 4. Валидация Фазы 4 (проверяет walkthrough.md по templates/walkthrough.md, отсутствие open дефектов/уязвимостей)
ngpowers validate-verify --task TASK-42

# 5. Слияние ветки, накат promo.delta.md в service_spec.md и квартальная архивация docs/archive/
ngpowers worktree merge feat/TASK-42 --local-merge

# 6. Генерация автономного HTML-отчета фичи для прикрепления к PR
ngpowers state export-feature-report --task TASK-42 --output .ngpowers/reports/TASK-42.html
```

**Измеримые плюсы на этом цикле:**
* Агент не переписывает весь `service_spec.md`, а применяет директивы `promo.delta.md` (`[ADDED]`/`[MODIFIED]`/`[REMOVED]`) при закрытии задачи, поддерживая живую спеку в актуальном состоянии без внутреннего ченджлога.
* Любой обход рамок ТЗ или удаление теста перехватываются до коммита и до `merge`.
* `scratchpad.md`, `.lifecycle.json`, `decisions.md` и история в `state.db` не вызывают ложных срабатываний `validate-coder`.

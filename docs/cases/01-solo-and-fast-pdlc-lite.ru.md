[English](01-solo-and-fast-pdlc-lite.md) | [Русский](01-solo-and-fast-pdlc-lite.ru.md)

# Кейс 1 (Частичный PDLC): Solo-разработка, `pdlc-lite`, `Intent-Lite`, Fast Track и Hotfix

**Контекст команды:** 1–3 разработчика, небольшой SaaS-сервис (`billing-api` на Python/TypeScript). Полный цикл из пяти документов на каждую правку избыточен, но команде нужны изоляция правок от основной ветки, автопроверка синтаксиса/секретов и фиксация срочных багфиксов в постмортем.

**Выбранный режим:** `pdlc-lite` (`11` базовых навыков по умолчанию при `include_admin_skills: false` или `15` при `include_admin_skills: true`; режим MCP 2.0: `off` по умолчанию — чистый CLI-First, либо опциональные `resources` / `bridge`).

---

## Шаг 1. Подключение только нужного минимума

```bash
cd billing-api
ngpowers install --dir . --preset pdlc-lite --env cursor --non-interactive
ngpowers doctor --json
```

Инсталлятор развернёт только `11` облегчённых базовых навыков (`ngpowers-agent-team`, `ngpowers-coder`, `ngpowers-doc-craft`, `ngpowers-git`, `ngpowers-grill-me`, `ngpowers-learn`, `ngpowers-purpose`, `ngpowers-run`, `ngpowers-security-ciso`, `ngpowers-verify`, `ngpowers-worktrees`), оставит редкие `admin`-навыки (`ngpowers-bootstrap`, `ngpowers-diagnostics` и др.) скрытыми (`include_admin_skills: false`) для экономии Turn-0 контекста, не добавит корпоративных регламентов или AI-PSLC и создаст `.ngpowers/profile.yml` и управляемый блок `.gitignore` (`mcp_mode: off`).

---

## Шаг 2. Быстрая гипотеза через `Intent-Lite`

Для новой продуктовой гипотезы не создаётся тяжёлый `prd.md` на 7 секций — используется лёгкий шаблон [templates/intent_lite.md](../../templates/intent_lite.md) с YAML frontmatter (`type: intent_lite`, `outcome_verified: false`):

```bash
# Проверка заполненного intent_lite.md перед работой
ngpowers validate-purpose --file docs/active/INTENT-12/intent_lite.md
```

---

## Шаг 3. Атомарная микроправка через `Fast Track` (`--action start | close`)

Нужно поправить формулу округления НДС в одном файле без переключения веток в основном рабочем каталоге:

```bash
# 1. Старт: создаётся ветка и worktree в .ngpowers/workspaces/, трек фиксируется как fast_track
#    (в polyrepo целевой репозиторий можно задать через --repo-dir <comp> или он выведется из --file)
ngpowers fast-track --action start --desc "round vat calculation to cents" --file app/vat.py --task FAST-12 --json

# 2. Разработчик или ИИ-агент правит .ngpowers/workspaces/FAST-12_.../app/vat.py
#    и проверяет файл локальным линтером
ngpowers fast-lint .ngpowers/workspaces/FAST-12_round-vat-calculation-to-cents/app/vat.py

# 3. Закрытие: --desc указывать не нужно, достаточно --task FAST-12.
#    Скрипт сам прогонит py_compile/gofmt, почистит __pycache__, сделает commit,
#    сольёт ветку в main/master и удалит worktree без --force
ngpowers fast-track --action close --task FAST-12 --json
```

**Что даёт NGPowers в этом кейсе:**
* Основная рабочая папка не «пачкается» во время эксперимента.
* Нельзя случайно закрыть пустой `fast-track` или сломанный Python-файл (`py_compile` проверяется автоматически).
* Кастомный `--task` сохраняет трек `fast_track` в `state.db`, поэтому слияние не требует `purpose.md`/`prd.md`.

---

## Шаг 4. Аварийный продакшен-фикс через `Hotfix` + автоматический постмортем

На проде сломался webhook-подписчик. Нужно быстро выкатить фикс и не потерять причину сбоя:

```bash
# 1. Изолированный worktree для хотфикса
ngpowers hotfix --action start --desc "fix webhook hmac verification" --task HOTFIX-9 --json

# 2. После исправления закрываем хотфикс с обязательным прогоном теста
ngpowers hotfix --action close --task HOTFIX-9 --test-cmd "python -m unittest tests/test_webhook.py" --root-cause "Hex digest case mismatch" --resolution "Use hmac.compare_digest on lowercased digest" --json
```

При `--action close` NGPowers:
1. Выполнит `--test-cmd` внутри worktree (при падении теста слияние отменяется).
2. Сольёт фикс в целевую ветку и удалит worktree.
3. Создаст `docs/archive/YYYY/QX/HOTFIX-9_postmortem/postmortem.md` с причиной и решением.
4. Зафиксирует событие обратной связи `OpsFeedbackEvent`, чтобы проблема не потерялась в чатах.

---

## Итог для команды

* Минимум документов (нет принудительного C4 PRD на каждую правку).
* Нулевое замусоривание истории коммитов временными артефактами (`__pycache__`, `.ngpowers_task.json`).
* При росте продукта переход на полный PDLC выполняется одной командой: `ngpowers reconfigure --dir . --preset pdlc-standard`.

[English](04-legacy-onboarding-and-reverse-sdd.md) | [Русский](04-legacy-onboarding-and-reverse-sdd.ru.md)

# Кейс 4 (Brownfield / Legacy Onboarding): Reverse-SDD, Spec Drift и аудит тестов

**Контекст команды:** достался рабочий монорепозиторий (`services/payments` на Go + `apps/admin` на TypeScript + SQL-миграции) почти без документации и с нестабильными тестами. Нужно быстро понять архитектуру, не сжигая контекст модели, завести живые спецификации и выявить скрытый техдолг.

**Выбранный режим:** `pdlc-standard` (или `pdlc-delivery`, если постановку ведёт внешний трекер).

---

## Шаг 1. Автоопределение стека и подключение фреймворка

```bash
cd legacy-monorepo
ngpowers profile detect --dir . --json
ngpowers install --dir . --preset pdlc-standard --env cursor --non-interactive
ngpowers setup-hooks
```

---

## Шаг 2. Автогенерация черновиков спецификаций (`Reverse-SDD`)

Вместо ручного переписывания структуры всех пакетов запускаем реверс-сканирование кода и синхронизацию дерева файлов:

```bash
# Генерация базового service_spec.md (или frontend_spec.md) из кода
ngpowers reverse-spec --dir services/payments --type service --json

# Применение дельта-спецификаций из PRD задачи в секцию 2 service_spec.md
ngpowers sync-spec --task TASK-101 --service services/payments --json
```

После проверки и дополнения бизнес-инвариантов командой (живая спека фиксирует только текущее состояние без внутреннего `Delta Log` / ченджлога — историю хранит Git) проверяем, что спецификация проходит нативный валидатор SDD 2.0 (frontmatter + ссылки `file:///`):

```bash
ngpowers validate-spec services/payments/service_spec.md --strict --json
```

---

## Шаг 3. Безопасное изучение крупного легаси-кода без перерасхода токенов

До того как ИИ-агент начнёт менять старый модуль обработки платежей (`>500` строк):

```bash
# 1. Получаем только публичные интерфейсы, структуры и сигнатуры (экономия 70–85% токенов)
ngpowers repo-skeletonizer services/payments --max-lines 250

# 1a. Сохраняем постоянный компактный индекс символов в .ngpowers/code_map/payments.md
ngpowers code-map --component payments

# 2. Проверяем все места вызова критической функции перед рефакторингом
ngpowers check-refactor-impact --symbol ProcessPayment --dir . --json

# 3. Проверяем радиус влияния текущих правок в Git diff
ngpowers impact-analyzer --json
```

---

## Шаг 4. Поиск дрейфа документации, фейковых тестов и уязвимостей

В legacy-проектах особенно опасны две иллюзии: «документация вроде есть» и «CI зелёный». NGPowers вскрывает обе проблемы статически:

```bash
# 1. Детектор расхождения между временем коммитов кода и service_spec.md + битые ссылки
ngpowers detect-spec-drift --json

# 2. Анти-фейковый сканер тестов за <0.5s (t.Skip, тесты без assert/expect, обход БД)
ngpowers test-honesty --root . --json

# 3. Статический CISO-сканер секретов, SQLi/XSS, InsecureSkipVerify, слабого JWT
ngpowers owasp-scan --dir . --strict --json

# 4. Проверка SQL-миграций на блокирующие DDL и неиндексированные FK (--fail-on-empty защищает от ложнозелёного прохода)
ngpowers triage-db db/migrations --fail-on-empty
```

Рекомендации и проверочные инварианты по разбору найденных в CISO-скане проблем на Go/TS/Python/Rust/C#/SQL/Messaging/Caching собраны в [индексе агентных инвариантов безопасности](../../templates/security/INDEX.md).

---

## Итог для команды

* Первая карта сервисов и контрактов появляется за минуты, а не недели.
* Команда получает объективный список нечестных тестов и «ослепших» спецификаций до начала рефакторинга.
* Установленный `pre-commit` хук не даст новым изменениям тихо разорвать синхронизацию документации и кода.

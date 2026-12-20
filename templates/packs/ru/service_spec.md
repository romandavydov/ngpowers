---
id: SPEC-SVC-001
service: service-name
version: 1.0.0
type: service
status: active
---

# Living Specification: [Название Сервиса] ([service-name])

> [!IMPORTANT]
> Это референтная живая спецификация (Referential Living Specification) для PSDD (Specification-Driven Development).
> Единый источник правды о высокоуровневой архитектуре сервиса, точной топологии пакетов/файлов и бизнес-инвариантах.
> 
> **ПРИМЕНИМОСТЬ ШАБЛОНА:** Используется для бэкенд-микросервисов, API, CLI-утилит, фоновых воркеров, библиотек и SDK (`go.mod`, `Cargo.toml`, `pyproject.toml`, `cmd/`, `services/`, `internal/`).
> 
> **ПРАВИЛА ГЛУБОКОГО ОБХОДА И GROUND TRUTH:**
> 1. **Не копируйте** сюда сырые схемы SQL DDL, Protobuf-определения или длинные Go/TS-структуры. Используйте markdown-ссылки на исходные файлы в репозитории (`file:///...`).
> 2. **Правило глубокой рекурсивной гранулярности:** Описывайте **все подпакеты (директории)** и **все ключевые реализационные файлы** (`main.go`, `config.go`, доменные Use Cases, Repositories, Handlers). Проходите по всем вложенным подкаталогам (`internal/repository/postgres/`, `internal/usecase/auth/`, `pkg/auth/jwt/`). НЕ включайте тестовые файлы (`*_test.go`), сгенерированный код (`*.pb.go`), моки и мелкие DTO.
> 3. **Запрет додумывания (Read-Before-Describe):** При упоминании общих пакетов workspace (`pkg/*`, `internal/common/*`) ОБЯЗАТЕЛЬНО откройте и прочитайте реальный код целевого пакета на диске. НЕ выдумывайте неверные алгоритмы или протоколы.

---

## 1. Обзор сервиса и предметная область
* **Бизнес-цель:** [Какую бизнес-задачу решает этот сервис?]
* **Ключевые потребители и зависимости:** [Какие сервисы или клиенты зависят от этого сервиса?]
* **Основные доменные сущности (Entities):** [Основные доменные модели, например: User, Card, Transaction]
* **Ключевые бизнес-инварианты:** 
    - [Правило А: например, "Пароли хранятся исключительно в виде хэшей Argon2id / bcrypt."]
    - [Правило Б: например, "Токен доступа имеет короткий срок жизни (15 мин)."]

---

## 2. Топология кодовой базы, пакеты и ключевые файлы
* **Архитектурный стиль:** [Clean Architecture / Hexagonal / Layered / DDD]

### Полная структура пакетов, подпакетов и ключевых модулей

* **[cmd/app/main.go](file:///cmd/app/main.go)** — Точка входа приложения. Инициализация конфигурации, подключения к БД/брокеру сообщений и запуск серверов.
* **[internal/config/config.go](file:///internal/config/config.go)** — Загрузка конфигурации из переменных окружения.
* **[internal/domain/](file:///internal/domain/)** — Доменная модель, структуры сущностей и ошибки домена.
* **[internal/usecase/](file:///internal/usecase/)** — Бизнес-логика и сценарии использования (Use Cases).
    - **[internal/usecase/auth/](file:///internal/usecase/auth/)** — Подпакет сценариев авторизации и аутентификации.
        - **[auth_usecase.go](file:///internal/usecase/auth/auth_usecase.go)** — Генерация токенов, сброс паролей и сессии.
* **[internal/repository/](file:///internal/repository/)** — Доступ к данным и адаптеры хранения.
    - **[internal/repository/postgres/](file:///internal/repository/postgres/)** — Адаптер доступа к PostgreSQL.
        - **[postgres_repo.go](file:///internal/repository/postgres/postgres_repo.go)** — Запросы к таблицам пользователей и транзакций.
* **[internal/handlers/](file:///internal/handlers/)** — Транспортный слой и контроллеры API.
    - **[internal/handlers/http/](file:///internal/handlers/http/)** — HTTP REST контроллеры.
        - **[routes.go](file:///internal/handlers/http/routes.go)** — Регистрация маршрутов REST API.
* **[pkg/auth/](file:///pkg/auth/)** — Переиспользуемый пакет авторизации воркспейса.
    - **[tls_config.go](file:///pkg/auth/tls_config.go)** — Настройки mTLS-шифрования межсервисного взаимодействия.

---

## 3. Хранение данных и указатели на схемы
* **СУБД/Хранилище:** [PostgreSQL (БД), Redis / KV Store (сессии), Object Storage (файлы)]
* **Указатели на схемы данных (Ground Truth):**
    - [Папка миграций](file:///db/migrations/) — DDL скрипты, таблицы, индексы.
    - [Доменные структуры](file:///internal/domain/) — Структуры данных в памяти.

---

## 4. Контракты API и события
* **Спецификации API (Ground Truth):**
    - [Protobuf-контракты](file:///api/proto/) — gRPC/Buf схемы.
    - [REST-эндпоинты](file:///internal/handlers/) — Обработчики HTTP.
* **Событийное взаимодействие (Pub/Sub):**
    - **Подписки (Subscribed):** `user.created` -> [event_handler.go](file:///internal/handlers/event_handler.go)
    - **Публикации (Published):** `auth.login.failed`

---

## 5. Правила актуализации спецификации при изменениях
> [!IMPORTANT]
> **Current State Only (Без истории изменений внутри спеки):**
> Живая спецификация отражает только актуальное состояние кода на текущий момент:
> - При добавлении пакетов, эндпоинтов или сценариев — добавляйте их в соответствующие секции.
> - При изменении поведения — перезаписывайте описание на месте.
> - При удалении модулей или сценариев — физически удаляйте их из спецификации.
> - **НЕ ведите** ченджлог / `Delta Log` / «Историю изменений» внутри `service_spec.md`: историю хранит Git, обоснование решений — `Micro-ADR` (`docs/adr/`), а релизные заметки — отдельный `CHANGELOG.md`.

---

## 6. Сценарии поведения системы (Living BDD Baseline) и Ops Readiness

*Синхронизируется автоматически из `*.delta.md` при архивации задачи и пополняется обратными событиями инцидентов из PSLC (`SCN-OPS-*`).*

- **SLI / SLO целевые метрики:** Latency p99 `< 200ms`, Error Rate `< 0.1%`, Healthcheck `/healthz` & `/readyz`.
- **Runbooks и алерты:** См. `.ngpowers/runbooks/` и блок зависимостей `depends_on` в шапке.


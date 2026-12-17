---
id: SPEC-SVC-CAP-001
service: sample-service
capability: sample-capability
version: 1.0.0
type: capability
status: active
target_service_spec: ../service_spec.md
---

# Capability Spec: [Название Возможности / Модуля] ([SPEC-SVC-CAP-001])

> [!IMPORTANT]
> **Спецификация функциональной возможности (Capability-Based PSDD):**
> Документирует одну конкретную бизнес-возможность или изолированный функциональный домен сервиса.
> Позволяет изолировать контекст, снизить расход токенов и вести разработку параллельными субагентами без конфликтов.

---

## 1. Обзор возможности и границы ответственности (Scope)
* **Назначение возможности:** [Какую бизнес-задачу решает данная возможность?]
* **Ответственный сервис:** `[sample-service](file:///services/sample-service/service_spec.md)`
* **Границы реализации (In-Scope):**
  - [Что входит в ответственность данного capability?]
* **Вне рамок (Out-of-Scope):**
  - [Что делегировано другим capability или внешним сервисам?]
* **Смежные Capabilities сервиса:**
  - `[auth-session](file:///services/sample-service/specs/auth_session.spec.md)` — управление сессиями.

---

## 2. Топология файлов и интерфейсы реализации (Ground Truth)
> *Укажите только функциональные файлы, относящиеся к данной возможности. Тесты и моки не включаются.*

* **[internal/usecase/capability_usecase.go](file:///internal/usecase/capability_usecase.go)** — Основная бизнес-логика возможности.
* **[internal/handlers/http/capability_handler.go](file:///internal/handlers/http/capability_handler.go)** — REST API контроллеры.
* **[internal/repository/postgres/capability_repo.go](file:///internal/repository/postgres/capability_repo.go)** — Запросы к БД и персистентность.

---

## 3. Контракты API и события
* **REST Эндпоинты:**
  - `POST /api/v1/sample` -> [handler.go](file:///internal/handlers/http/capability_handler.go)
* **События шины (Pub/Sub):**
  - **Published:** `sample.event.completed`
  - **Subscribed:** `sample.trigger.requested`

---

## 4. Сценарии поведения системы (Living BDD Baseline)
> [!NOTE]
> Актуальные поведенческие сценарии в текущем состоянии (Current State Only, без истории изменений внутри файла).
> `ngpowers sync-delta-spec` добавляет `[ADDED]` и перезаписывает `[MODIFIED]` на месте как `[ACTIVE]`, удаляет `[REMOVED]` и оставляет `[DEPRECATED]` только на время sunset-окна.
> Каждый сценарий содержит уникальный `SCN-ID`, тип проверки (`Type`) и ревизию (`Revision`).

### [SCN-CAP-001] Успешное выполнение базового сценария [ACTIVE]
- **Type:** Integration
- **Revision:** 1.0.0
- **Given** входные параметры запроса валидны и сервис находится в активном состоянии
- **When** клиент вызывает метод API данного capability
- **Then** система возвращает статус `200 OK`
- **And** фиксирует успешный результат в базе данных

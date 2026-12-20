# Топология системы и карта сервисов (SYSTEM_MAP)

> **Живой индекс архитектуры:** Единая точка входа для ИИ-агентов в мультисервисных монорепозиториях. Держите документ компактным (<150 строк) со ссылками `file:///` на реальный код (Ground Truth).

---

## 1. Архитектурная топология

```mermaid
graph TD
    Gateway["api-gateway"] --> AuthSvc["auth-svc"]
    Gateway --> OrderSvc["order-svc"]
    OrderSvc --> BillingSvc["billing-svc"]
    AuthSvc -.-> CommonPkg["pkg/common"]
    OrderSvc -.-> ProtoContracts["proto/v1"]
```

---

## 2. Реестр сервисов и компонентов

| Компонент / Сервис | Домен / Ответственность | Путь | Живая спецификация | Зависимости (`depends_on`) | Основной API |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `api-gateway` | Reverse proxy, rate limiting, маршрутизация auth | `services/gateway` | [Gateway Spec](file:///services/gateway/service_spec.md) | `pkg/common`, `proto/v1` | REST, HTTP/2 |
| `auth-svc` | Аутентификация, выпуск JWT, потоки OAuth2 | `services/auth` | [Auth Spec](file:///services/auth/service_spec.md) | `pkg/common`, `pkg/crypto` | gRPC, REST |
| `order-svc` | Создание заказов, FSM жизненного цикла, checkout | `services/order` | [Order Spec](file:///services/order/service_spec.md) | `pkg/common`, `proto/v1` | gRPC, Kafka |
| `billing-svc` | Платежи, журнал проводок, выдача чеков | `services/billing` | [Billing Spec](file:///services/billing/service_spec.md) | `pkg/common` | gRPC |
| `frontend-web` | Клиентский портал (Next.js / TypeScript) | `apps/web` | [Frontend Spec](file:///apps/web/frontend_spec.md) | `services/gateway` | REST, SSE |

---

## 3. Общие контракты и схемы

| Модуль контракта | Тип | Путь | Потребители |
| :--- | :--- | :--- | :--- |
| `proto/v1` | Схемы gRPC Protobuf | `proto/v1` | `auth-svc`, `order-svc`, `billing-svc` |
| `api/openapi` | Спецификации REST OpenAPI 3.1 | `api/openapi` | `api-gateway`, `frontend-web` |
| `pkg/common` | Общие утилиты Go/TS и ошибки | `pkg/common` | Все backend-сервисы |

---

## 4. Архитектурные решения (Индекс Micro-ADR)

* [ADR-001: gRPC для внутренних межсервисных вызовов](file:///docs/adr/001-grpc-internal-rpc.md)
* [ADR-002: Паттерн PostgreSQL Outbox для надёжной публикации событий](file:///docs/adr/002-outbox-event-publishing.md)
* [ADR-003: Миграции БД без простоя (expand-and-contract)](file:///docs/adr/003-zero-downtime-migrations.md)

---

## 5. Правила для разработчиков и агентов
1. **Не дублируйте сигнатуры кода в спеках:** Ссылайтесь на код кликабельными ссылками `[Entity](file:///path/to/file.go#L15-L35)`.
2. **Изолируйте рабочие копии:** Создавайте worktree через `ngpowers worktree spawn <branch> --service <target-svc>`.
3. **Проверяйте контракты:** При изменении контрактов запускайте `ngpowers validate-api` и проверку влияния на зависимые сервисы.

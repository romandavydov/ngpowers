---
id: SPEC-WORKSPACE-001
type: workspace_index
version: 1.0.0
status: active
---

# Мастер-спецификация платформы: [Название Проекта / Воркспейса]

> [!IMPORTANT]
> Это Глобальный индекс спецификаций рабочей области (Workspace Master Specification).
> Содержит карту всех подсистем, сервисов и библиотек платформы, а также общесистемные архитектурные стандарты.
> Дата последнего обновления: **[YYYY-MM-DD]**

---

## 🧭 Карта компонентов и спецификаций воркспейса

```mermaid
graph TD
    Root["🏠 Workspace Master Index"]
    
    subgraph Backend ["🛠️ Бэкенд микросервисы"]
        Auth["Auth Service"]
        Catalog["Catalog Service"]
    end
    
    subgraph Frontend ["💻 Пользовательские интерфейсы"]
        UI["Frontend Web App"]
    end
    
    subgraph Storage ["🗄️ Базы данных & Инфраструктура"]
        PG[(PostgreSQL)]
        MQ[(Message Bus & KV)]
        S3[(Object Storage)]
    end
    
    Root --> Backend
    Root --> Frontend
    
    UI -->|REST/WS| Auth
    UI -->|REST| Catalog
    Auth -->|SQL| PG
    Auth -->|KV| MQ
    Auth -->|Assets| S3
```

---

## 📚 Дерево компонентов воркспейса

* 🏠 **[Workspace Master Index](file:///service_spec.md)**
  ├─ 🛠️ **Бэкенд микросервисы**
  │  ├─ 🔹 **[Auth Service](file:///<service_path>/service_spec.md)** — Регистрация, аутентификация, JWT/mTLS, 2FA, распределенные сессии.
  │  └─ 🔹 **[Catalog Service](file:///<service_path>/service_spec.md)** — Доменные каталоги, коллекции, ревизии.
  ├─ 💻 **Пользовательские интерфейсы (Frontend)**
  │  └─ 🔹 **[Frontend Web App](file:///<frontend_path>/service_spec.md)** — Пользовательский интерфейс (React / Next.js / FSD).
  └─ 📚 **Переиспользуемые библиотеки**
     └─ 🔹 **[Shared Util](file:///<library_path>/service_spec.md)** — Общие утилиты, логгирование, метрики.

---

## 🎯 Архитектурный стиль и платформенные стандарты

- **Архитектурный шаблон:** Clean Architecture / Microservices / Feature-Sliced Design (Frontend)
- **Межсервисный транспорт:** gRPC / REST API / Event Bus (Kafka / NATS / RabbitMQ)
- **Основная СУБД:** PostgreSQL / NoSQL / Time-Series DB
- **Кэширование & KV:** Redis / JetStream KV
- **Поисковый движок:** Full-Text / Vector Search (при наличии)

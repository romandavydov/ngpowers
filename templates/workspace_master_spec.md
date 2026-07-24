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
        UI["CardMate UI"]
    end
    
    subgraph Storage ["🗄️ Базы данных & Инфраструктура"]
        PG[(PostgreSQL)]
        NATS[(NATS JetStream & KV)]
        S3[(S3 Storage)]
    end
    
    Root --> Backend
    Root --> Frontend
    
    UI -->|REST/WS| Auth
    UI -->|REST| Catalog
    Auth -->|SQL| PG
    Auth -->|KV| NATS
    Auth -->|Avatars| S3
```

---

## 📚 Дерево компонентов воркспейса

* 🏠 **[Workspace Master Index](file:///service_spec.md)**
  ├─ 🛠️ **Бэкенд микросервисы**
  │  ├─ 🔹 **[Auth Service](file:///<service_path>/service_spec.md)** — Регистрация, аутентификация, JWT, 2FA, сессии NATS KV.
  │  └─ 🔹 **[Catalog Service](file:///<service_path>/service_spec.md)** — Каталоги карточек, коллекции, ревизии чеклистов.
  ├─ 💻 **Пользовательские интерфейсы (Frontend)**
  │  └─ 🔹 **[CardMate UI](file:///<frontend_path>/service_spec.md)** — Пользовательский интерфейс (Next.js / FSD).
  └─ 📚 **Переиспользуемые библиотеки**
     └─ 🔹 **[Go Util](file:///<library_path>/service_spec.md)** — Общие утилиты, логгирование, метрики.

---

## 🎯 Архитектурный стиль и платформенные стандарты

- **Архитектурный шаблон:** Clean Architecture / Microservices / Feature-Sliced Design (Frontend)
- **Межсервисный транспорт:** NATS JetStream / gRPC / REST API
- **Основная СУБД:** PostgreSQL, ScyllaDB, TimescaleDB
- **Кэширование & KV:** NATS JetStream KV / Redis
- **Поисковый движок:** Typesense

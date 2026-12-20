---
id: SPEC-WORKSPACE-001
type: workspace_index
version: 1.0.0
status: active
---

# Workspace Master Specification: [Project / Workspace Name]

> [!IMPORTANT]
> Global specification index for this workspace (Workspace Master Specification).
> Maps all subsystems, services, shared libraries, and platform-wide architecture standards.
> Last updated: **[YYYY-MM-DD]**

---

## Component & Specification Map

```mermaid
graph TD
    Root["Workspace Master Index"]

    subgraph Backend ["Backend Microservices"]
        Auth["Auth Service"]
        Catalog["Catalog Service"]
    end

    subgraph Frontend ["User Interfaces"]
        UI["Frontend Web App"]
    end

    subgraph Storage ["Databases & Infrastructure"]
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

## Workspace Component Tree

* **[Workspace Master Index](file:///service_spec.md)**
  ├─ **Backend Microservices**
  │  ├─ **[Auth Service](file:///<service_path>/service_spec.md)** — Sign-up, authentication, JWT/mTLS, 2FA, distributed sessions.
  │  └─ **[Catalog Service](file:///<service_path>/service_spec.md)** — Domain catalogs, collections, revisions.
  ├─ **User Interfaces (Frontend)**
  │  └─ **[Frontend Web App](file:///<frontend_path>/service_spec.md)** — Web UI (React / Next.js / FSD).
  └─ **Shared Libraries**
     └─ **[Shared Util](file:///<library_path>/service_spec.md)** — Common utilities, logging, metrics.

---

## Architecture Style & Platform Standards

- **Architecture Pattern:** Clean Architecture / Microservices / Feature-Sliced Design (Frontend)
- **Inter-Service Transport:** gRPC / REST API / Event Bus (Kafka / NATS / RabbitMQ)
- **Primary Database:** PostgreSQL / NoSQL / Time-Series DB
- **Caching & KV:** Redis / JetStream KV
- **Search Engine:** Full-Text / Vector Search (if applicable)

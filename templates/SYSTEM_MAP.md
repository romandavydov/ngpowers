# System Topology & Service Map (SYSTEM_MAP)

> **Living Architecture Index:** Single entrypoint for AI agents navigating multi-service monorepos. Keep concise (<150 lines) with Ground Truth `file:///` links.

---

## 🗺️ 1. Architecture Topology

```mermaid
graph TD
    Gateway["api-gateway"] --> AuthSvc["auth-svc"]
    Gateway --> OrderSvc["order-svc"]
    OrderSvc --> BillingSvc["billing-svc"]
    AuthSvc -.-> CommonPkg["pkg/common"]
    OrderSvc -.-> ProtoContracts["proto/v1"]
```

---

## 📦 2. Service & Component Registry

| Component / Service | Domain / Responsibility | Path | Living Spec | Dependencies (`depends_on`) | Primary API |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `api-gateway` | Reverse proxy, rate limiting, auth routing | `services/gateway` | [Gateway Spec](file:///services/gateway/service_spec.md) | `pkg/common`, `proto/v1` | REST, HTTP/2 |
| `auth-svc` | Identity, JWT issuance, OAuth2 flows | `services/auth` | [Auth Spec](file:///services/auth/service_spec.md) | `pkg/common`, `pkg/crypto` | gRPC, REST |
| `order-svc` | Order creation, lifecycle FSM, checkout | `services/order` | [Order Spec](file:///services/order/service_spec.md) | `pkg/common`, `proto/v1` | gRPC, Kafka |
| `billing-svc` | Payments, ledger, receipt emission | `services/billing` | [Billing Spec](file:///services/billing/service_spec.md) | `pkg/common` | gRPC |
| `frontend-web` | Customer portal (Next.js / TypeScript) | `apps/web` | [Frontend Spec](file:///apps/web/frontend_spec.md) | `services/gateway` | REST, SSE |

---

## 📜 3. Shared Contracts & Schemas

| Contract Module | Type | Path | Downstream Consumers |
| :--- | :--- | :--- | :--- |
| `proto/v1` | gRPC Protobuf Schemas | `proto/v1` | `auth-svc`, `order-svc`, `billing-svc` |
| `api/openapi` | REST OpenAPI 3.1 Specs | `api/openapi` | `api-gateway`, `frontend-web` |
| `pkg/common` | Shared Go/TS utilities & errors | `pkg/common` | All backend services |

---

## 🏛️ 4. Architecture Decisions (Micro-ADR Index)

* [ADR-001: gRPC for internal inter-service RPC](file:///docs/adr/001-grpc-internal-rpc.md)
* [ADR-002: PostgreSQL Outbox pattern for reliable event publishing](file:///docs/adr/002-outbox-event-publishing.md)
* [ADR-003: Expand-and-contract zero-downtime DB migrations](file:///docs/adr/003-zero-downtime-migrations.md)

---

## 🧭 5. Developer & Agent Guidelines
1. **Never duplicate code signatures in specs:** Always reference code via clickable links `[Entity](file:///path/to/file.go#L15-L35)`.
2. **Isolate workspaces:** Always spawn worktrees via `ngpowers worktree spawn <branch> --service <target-svc>`.
3. **Verify contracts:** On contract modification, run `ngpowers validate-api` and `ngpowers check-refactor-impact` to check affected downstream services.

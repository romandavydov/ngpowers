---
id: SPEC-SVC-CAP-001
service: sample-service
capability: sample-capability
version: 1.0.0
type: capability
status: active
target_service_spec: ../service_spec.md
---

# Capability Spec: [Capability / Module Name] ([SPEC-SVC-CAP-001])

> [!IMPORTANT]
> **Capability Specification (Capability-Based PSDD):**
> Documents a single business capability or isolated functional domain inside a service.
> Keeps agent context focused and enables conflict-free parallel subagent execution.

---

## 1. Capability Overview & Scope
* **Purpose:** [What business problem does this capability solve?]
* **Owning Service:** `[sample-service](file:///services/sample-service/service_spec.md)`
* **In-Scope:**
  - [Responsibilities owned by this capability]
* **Out-of-Scope:**
  - [Responsibilities delegated to other capabilities or external services]
* **Adjacent Capabilities:**
  - `[auth-session](file:///services/sample-service/specs/auth_session.spec.md)` — session management.

---

## 2. File Topology & Implementation Pointers (Ground Truth)
> *List only functional files belonging to this capability. Omit tests and mocks.*

* **[internal/usecase/capability_usecase.go](file:///internal/usecase/capability_usecase.go)** — Core capability business logic.
* **[internal/handlers/http/capability_handler.go](file:///internal/handlers/http/capability_handler.go)** — REST API controllers.
* **[internal/repository/postgres/capability_repo.go](file:///internal/repository/postgres/capability_repo.go)** — DB queries and persistence.

---

## 3. API Contracts & Events
* **REST Endpoints:**
  - `POST /api/v1/sample` -> [handler.go](file:///internal/handlers/http/capability_handler.go)
* **Pub/Sub Events:**
  - **Published:** `sample.event.completed`
  - **Subscribed:** `sample.trigger.requested`

---

## 4. System Behavior Scenarios (Living BDD Baseline)
> [!NOTE]
> Current-state behavioral scenarios (no in-file changelog).
> `ngpowers sync-delta-spec` inserts `[ADDED]` and overwrites `[MODIFIED]` in place as `[ACTIVE]`, removes `[REMOVED]`, and retains `[DEPRECATED]` only during the sunset window.
> Every scenario requires a unique `SCN-ID`, check `Type`, and `Revision`.

### [SCN-CAP-001] Successful baseline execution [ACTIVE]
- **Type:** Integration
- **Revision:** 1.0.0
- **Given** valid request input and an active service
- **When** the caller invokes the capability API method
- **Then** the system returns `200 OK`
- **And** persists the result in the database

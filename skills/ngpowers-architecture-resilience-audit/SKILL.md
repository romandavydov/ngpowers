---
name: ngpowers-architecture-resilience-audit
description: 'Audit Go microservices for resilience patterns: context propagation, deadlines, retries with jitter, circuit breakers, idempotency, and graceful shutdown. Triggers: resilience audit, circuit breaker.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Architecture Resilience Audit

Audit checklist for `agent-architect` verifying Go microservice reliability and fault-tolerance standards.

## 1. Resilience Patterns

Every backend code change MUST satisfy the following invariants:

### A. Context Propagation & Deadlines
- All network calls (HTTP, gRPC, message broker) and SQL queries MUST propagate `context.Context` with an explicit deadline.
- Verify DB calls use `db.WithContext(ctx)`, HTTP calls use `http.NewRequestWithContext`, and `singleflight.Do` uses `context.WithoutCancel(r.Context())`.
- Enforce bounded timeouts:
  - Database queries: `<= 3s`
  - External network calls: `<= 5s`

### B. Retries with Exponential Backoff & Jitter
- MUST NOT implement unbounded or fixed-interval retry loops.
- Verify retries use exponential backoff (e.g., `100ms -> 200ms -> 400ms`) with randomized jitter to prevent thundering-herd cascades.

### C. Circuit Breakers & Idempotency
- Critical third-party integrations MUST be wrapped in a Circuit Breaker.
- Message broker consumers and webhook handlers MUST be idempotent under *at-least-once* delivery.
- Verify circuit breaker state thresholds and duplicate-execution guards (`processed_events`, `ON CONFLICT DO NOTHING`, status checks in `WHERE`).

### D. Honest Multi-Phase Graceful Shutdown
- Catch termination signals (`SIGTERM`, `SIGINT`) in a **single** entrypoint (no duplicate `signal.Notify`).
- MUST execute this exact **5-phase teardown order**:
  1. Mark readiness probe unhealthy via `SetReady(false)` (stop new load-balancer traffic).
  2. Stop accepting new HTTP/gRPC requests (`srv.Shutdown(ctx)` / `grpcServer.GracefulStop()`) and await in-flight requests.
  3. Gracefully drain broker queues/subscriptions (`nc.Drain()`); MUST NOT drop connections mid-message.
  4. Cancel contexts of all background workers, tickers (`time.NewTicker`), Outbox relays, and batch flushers (`workerCancel()`), await completion (`wg.Wait()` / `<-done`), and flush buffered batches.
  5. Close DB pools (`sqlDB.Close()`, NoSQL, Redis) and telemetry exporters **strictly last** (after HTTP and background workers have exited).

## 2. Resilience Audit Report Format

```markdown
### Resilience Audit Report

* **Merge Request ID**: [MR ID]
* **Target Service**: [Service name]

#### Checklist
- [ ] Explicit timeouts on all external calls
- [ ] Context propagation and cancellation handled
- [ ] Network retries use exponential backoff and jitter
- [ ] Honest 5-phase Graceful Shutdown (HTTP/gRPC + `nc.Drain()` + background workers/tickers `wg.Wait()` + DB pools closed last)

#### Findings
* *[List defects or write "No issues found"]*

#### Verdict
- **[ ] APPROVED**
- **[ ] REJECTED** (Fixes required to prevent resource leaks or cascading failures)
```

---
name: ngpowers-architecture-resilience-audit
description: 'Audit backend microservices for resilience: deadlines, jittered retries, circuit breakers, idempotency, and graceful shutdown. Triggers: resilience audit, circuit breaker.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Architecture Resilience Audit

Audit checklist for `ngpowers-architect` *(when enabled by profile)* verifying backend microservice reliability and fault-tolerance standards (Go, Rust, Python, C#/.NET, Node/TS).

## 1. Resilience Patterns

Every backend code change MUST satisfy the following invariants:

### A. Context Propagation & Deadlines
- All network calls (HTTP, gRPC, message broker) and database queries MUST propagate a request cancellation/deadline token (`context.Context` in Go, `CancellationToken` in .NET, `asyncio.timeout` in Python, `AbortSignal` in Node/TS, or bounded futures in Rust).
- Verify DB calls bind context/timeout (e.g., `db.WithContext(ctx)`), HTTP calls attach request context (`http.NewRequestWithContext`), and coalesced lookups like `singleflight.Do` detach request cancellation safely (`context.WithoutCancel(r.Context())`).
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
- For broker/Outbox/DLQ implementation rules, consult `ngpowers-messaging` *(when enabled by profile)*; for Redis/Valkey/NATS KV TTL, stampede, and lock rules, consult `ngpowers-caching` *(when enabled by profile)*.

### D. Honest Multi-Phase Graceful Shutdown
- Catch termination signals (`SIGTERM`, `SIGINT`) in a **single** entrypoint (no duplicate signal handlers).
- MUST execute this exact **5-phase teardown order**:
  1. Mark readiness probe unhealthy via `SetReady(false)` (stop new load-balancer traffic).
  2. Stop accepting new HTTP/gRPC requests (e.g., `srv.Shutdown(ctx)` / `grpcServer.GracefulStop()`) and await in-flight requests.
  3. Gracefully drain broker queues/subscriptions (e.g., `nc.Drain()` or Kafka pause-commit-flush); MUST NOT drop connections mid-message.
  4. Cancel background workers, tickers, Outbox relays, and batch flushers, await completion (`wg.Wait()` / task join), and flush buffered batches.
  5. Close DB pools, NoSQL/Redis clients, and telemetry exporters **strictly last** (after HTTP and background workers have exited).

## 2. Resilience Audit Report Format

```markdown
### Resilience Audit Report

* **Merge Request ID**: [MR ID]
* **Target Service**: [Service name]

#### Checklist
- [ ] Explicit timeouts on all external calls
- [ ] Context/cancellation propagation handled
- [ ] Network retries use exponential backoff and jitter
- [ ] Honest 5-phase Graceful Shutdown (HTTP/gRPC + broker drain + background workers/Outbox flushed + DB/cache pools closed last)

#### Findings
* *[List defects or write "No issues found"]*

#### Verdict
- **[ ] APPROVED**
- **[ ] REJECTED** (Fixes required to prevent resource leaks or cascading failures)
```

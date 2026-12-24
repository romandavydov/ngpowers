# NATS & JetStream Reference

Load this reference ONLY when targeting NATS Core or NATS JetStream. Clearly separate ephemeral messaging from durable streams.

## 1. Core NATS vs JetStream

- **Core NATS (`at-most-once`):** Ephemeral pub/sub and request-reply with no persistence. Use ONLY for transient signals, live UI fan-out, or RPC where dropped messages are acceptable.
- **JetStream (`at-least-once`):** Persistent streams with acks, replay, and deduplication. MUST use JetStream for billing, order lifecycle, audit events, and background job queues.

## 2. Subjects, Streams & Retention

- **Subject hierarchy:** Use clear, versioned dot-delimited tokens: `<domain>.<entity>.<event>.v1` (e.g., `orders.order.created.v1`). Scope ACLs tightly to specific subject prefixes - never grant wildcard `*` / `>` publish/subscribe across tenants.
- **Retention policy:** Choose `WorkQueue` (delete after ack by one queue consumer) for job queues, or `Limits` for event logs supporting multiple independent durable consumers.
- **Bounded storage & HA:** Always declare explicit `MaxBytes`, `MaxAge`, `MaxMsgs`, `Storage` (`File` for durability, `Memory` only for ephemeral workloads), and `Replicas: 3` in production.

## 3. Durable Pull Consumers & Backpressure

- **Pull consumers by default:** Prefer **durable Pull Consumers** (`Fetch` / `Consume` iterators) over Push consumers for explicit backpressure and straightforward horizontal scaling.
- **Explicit ack limits:** Always set:
  - `MaxAckPending` (bounded in-flight messages per consumer - prevents memory spikes and slow-consumer stalls).
  - `AckWait` (processing deadline before broker redelivery).
  - `MaxDeliver` (hard cap on delivery attempts before routing poison pills).
- **Ack semantics:**
  - `Ack()` strictly **after** the durable side-effect completes.
  - `InProgress()` to extend `AckWait` on legitimately long-running jobs.
  - `NakWithDelay(backoff)` with exponential backoff + jitter for transient failures.
  - `Term()` for unrecoverable malformed payloads (after copying/logging to DLQ).
- **DLQ & advisories:** Subscribe/alert on `$JS.EVENT.ADVISORY.CONSUMER.MAX_DELIVERIES.<stream>.<consumer>` or route exhausted messages to a dedicated DLQ subject.

## 4. Deduplication & Graceful Drain

- **Server-side publish dedup:** Set the `Nats-Msg-Id` header on every JetStream publish (matched inside the stream `Duplicates` window) AND enforce consumer-side idempotency by `event_id`.
- **Graceful shutdown:** MUST call `nc.Drain()` (stops new deliveries, lets in-flight handlers finish and ack, flushes outbound buffers) **before** closing DB pools or exiting.
- **Auth & TLS:** Enforce TLS and NKey / JWT decentralized auth (`*.creds` loaded from env/secret mount, never committed to Git).

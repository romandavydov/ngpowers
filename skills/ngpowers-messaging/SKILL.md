---
name: ngpowers-messaging
description: 'Event-driven messaging standard for Kafka, NATS JetStream, Transactional Outbox, DLQ, and idempotent consumers. Triggers: kafka, nats, jetstream, outbox, брокер.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Event-Driven Messaging (`ngpowers-messaging`)

Engineering standard for reliable asynchronous messaging, event contracts, consumers, and shutdown behavior across **Apache Kafka** and **NATS / JetStream**.

## Preconditions (Read-Before-Assume)

Before authoring producers, consumers, or stream configs, **MUST** inspect:
1. Broker engine **and major version** (`Kafka`, `NATS Core` vs `JetStream`), client SDK, and serialization format (`Protobuf`, `Avro`, `JSON`).
2. Required delivery semantics (`at-most-once` vs `at-least-once`), ordering key scope, and existing Outbox/DLQ/subject conventions.

## Engine Routing (Progressive Disclosure)

Read **ONLY** the reference file matching the target broker before writing broker-specific code or configs:

| Target Broker | Reference Guide | Load When |
|---|---|---|
| **Apache Kafka** (`KRaft`) | [references/kafka.md](references/kafka.md) | Partition keys, `enable.idempotence`, manual offset commit, `CooperativeStickyAssignor`, Schema Registry |
| **NATS / JetStream** | [references/nats-jetstream.md](references/nats-jetstream.md) | Core vs JetStream, durable pull consumers, `MaxAckPending`, `Nats-Msg-Id`, `nc.Drain()` |

## 1. Universal Event-Driven Rules

- **No dual-write (Transactional Outbox):** MUST NOT mutate a database and publish to a broker directly in the same request handler as two uncoordinated writes. Write domain state + outbox row in one DB transaction and relay asynchronously (worker or CDC).
- **Idempotent consumers (`at-least-once`):** Assume every event can be delivered more than once. Deduplicate using a unique `event_id` / idempotency key (`processed_events`, `ON CONFLICT DO NOTHING`, or guarded FSM transition) inside the consumer transaction.
- **Ack/commit strictly after side-effect:** Never commit Kafka offsets or send JetStream `Ack()` before durable writes succeed.
- **Ordering, backpressure & DLQ:** Define the partition/subject key explicitly for ordering. Bound in-flight concurrency, retry transient errors with exponential backoff + jitter, and route unrecoverable / poison-pill messages to a **DLQ** instead of retrying indefinitely.
- **Schema evolution & tracing:** Version topics/subjects (`v1`, `v2`), make payloads backward-compatible (additive optional fields), and propagate `event_id`, `correlation_id`, and `traceparent` headers.

## 2. Security & Execution Guardrails

- **Security card:** MUST follow [Messaging security invariants](../../templates/security/messaging.md).
- **Transport & least-privilege ACLs:** Require TLS and broker authentication (SASL/SCRAM, mTLS, or NKeys/JWT via `*_env` / mounted creds). Scope topic/subject ACLs per service and tenant (no wildcard `*` / `>` grants across tenants).
- **No PII/secrets in headers/logs:** Never place raw tokens, passwords, or unmasked PII in event headers, DLQ dumps, or error logs.
- **Graceful teardown order:** Drain/stop consumers (JetStream `consumeCtx.Drain()` or Kafka poll stop + commit) and Outbox/producer workers first, then flush broker connections (`nc.Drain()` / producer flush) and telemetry exporters, closing DB pools strictly last.

## 3. Verification, Boundaries & Failure Handling (Fail-Closed)

- **Scope Boundaries:**
  - For hot-data caching, Redis/Valkey, and NATS KV state, delegate to `ngpowers-caching` *(when enabled by profile)*.
  - For database schemas and Outbox table DDL, follow `ngpowers-sql` *(when enabled by profile)*.
  - For backend microservice timeout/retry/shutdown audits, run `ngpowers-architecture-resilience-audit` *(when enabled by profile)*.
- **Failure Handling (Fail-Closed):**
  - If broker engine, delivery guarantee, or ordering key is unspecified, **STOP** and ask before writing producer/consumer code.
  - If no live broker or integration test environment is available, **MUST NOT** fabricate throughput, lag, or redelivery verification results - report the gap explicitly.
- **Output Contract:** State (1) target broker and version, (2) topic/subject, key, and retention design, (3) Outbox/idempotency/DLQ path, and (4) verification output or exact blocker.

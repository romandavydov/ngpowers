# Apache Kafka Reference (KRaft Architecture)

Load this reference ONLY when targeting Apache Kafka (or Kafka-compatible brokers). Assume **KRaft** metadata mode (ZooKeeper is deprecated/removed in modern deployments).

## 1. Topics, Keys & Ordering

- **Partition key = ordering scope:** Messages sharing a partition key are strictly ordered within one partition. MUST NOT assume cross-partition ordering. Pick keys that balance throughput without creating hot partitions (e.g., `tenant_id:order_id`).
- **Explicit retention & sizing:** Always configure `retention.ms`, `retention.bytes`, `cleanup.policy` (`delete` vs `compact`), and `replication.factor` (>= `3` in production with `min.insync.replicas=2`).
- **Naming:** Use consistent, versioned topic names (e.g., `orders.order-events.v1`).

## 2. Producer Reliability

- **Idempotent durable writes:** Configure `enable.idempotence=true` and `acks=all` (default in modern clients, still declare explicitly for clarity) to avoid silent data loss or duplicate retries inside the broker.
- **Bounded delivery & batching:** Set explicit `delivery.timeout.ms` and `request.timeout.ms`; tune `compression.type=zstd` (or `lz4`), `linger.ms`, and `batch.size` for throughput.
- **No dual-write:** MUST write domain changes and an outbox row in the same database transaction and publish asynchronously via an Outbox relay or CDC (Debezium).

## 3. Consumer Reliability, Rebalancing & DLQ

- **Manual offset commit after side-effect:** Disable blind periodic auto-commit (`enable.auto.commit=false`). Commit offsets strictly **after** durable DB writes / external side-effects succeed.
- **Cooperative rebalancing:** Prefer `CooperativeStickyAssignor` (or KIP-848 consumer protocol where supported) to prevent stop-the-world rebalance pauses.
- **Bounded polls:** Tune `max.poll.records` and `max.poll.interval.ms` so processing never exceeds the poll timeout and triggers rebalance loops.
- **Retry topics & DLQ:** Never retry a poison-pill message infinitely inside the main partition. Route transient errors to bounded delayed retry topics with exponential backoff + jitter, and unrecoverable errors (deserialization, schema mismatch, exhausted attempts) to a **Dead Letter Queue (DLQ)** topic with error metadata headers and alerting.
- **Consumer idempotency:** Expect *at-least-once* delivery; deduplicate by `event_id` (unique constraint or `processed_events` table) inside the consumer transaction.

## 4. Schema Evolution & Shutdown

- **Schema Registry:** Use Protobuf or Avro with a Schema Registry enforcing `BACKWARD` (or `FULL`) compatibility. Never remove required fields or reuse field numbers/names in place.
- **Graceful shutdown:** Pause/stop polling, finish in-flight messages, commit final offsets, flush producer buffers (`flush(timeout)`), and close broker clients **before** closing database pools.

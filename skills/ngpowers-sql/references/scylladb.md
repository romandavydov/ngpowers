# ScyllaDB Reference (CQL / Wide-Column NoSQL)

Load this reference ONLY when targeting ScyllaDB (shard-per-core Seastar architecture). Do NOT apply relational OLTP normalization, joins, or foreign keys.

## 1. Architecture & Tablets

- **Tablets over legacy vNodes:** For new clusters/keyspaces, embrace **Tablets** (Raft-backed dynamic metadata balancing that splits, merges, and rebalances chunks automatically across nodes and shards). Do not build manual token-range balancing hacks.
- **Query-first modeling:** Design one table per distinct read query pattern. Duplicate denormalized data on write when multiple lookup paths are required.

## 2. Partition Keys & Clustering Keys

- **Partition key (distribution):** Pick a high-cardinality key that distributes traffic evenly across all shards and avoids hot partitions. MUST NOT use low-cardinality fields (booleans, `status`, global constants) as a standalone partition key.
- **Bound partition size:** Keep individual partitions manageable (well below multi-GB / millions of rows). For time-series or append-heavy data, add a time bucket to the partition key:
  ```sql
  CREATE TABLE device_events (
      tenant_id uuid,
      day_bucket date,
      ts timestamp,
      event_id timeuuid,
      payload text,
      PRIMARY KEY ((tenant_id, day_bucket), ts, event_id)
  ) WITH CLUSTERING ORDER BY (ts DESC, event_id DESC);
  ```
- **Clustering order:** Query along the defined `CLUSTERING ORDER` to avoid costly in-memory sort reversals.

## 3. Tombstones, `ALLOW FILTERING` & LWT

- **Ban `ALLOW FILTERING`:** MUST NOT use `ALLOW FILTERING` in production queries (triggers unpredictable full-table/partition scans across shards). Create a dedicated query table or carefully evaluated secondary index/materialized view instead.
- **Minimize tombstones:** Overwriting cells with `null` or issuing frequent `DELETE`s writes tombstone markers that degrade reads and trigger `ReadTimeoutException`. Prefer immutable appends and **native TTLs** (`USING TTL <seconds>`) for expiring data so compaction drops dead data cleanly.
- **Lightweight Transactions (LWT):** Paxos-based conditional writes (`IF NOT EXISTS`, `IF status = 'pending'`) add multiple replica round-trips. Avoid LWTs on high-throughput hot paths unless strict linearizable uniqueness/CAS semantics are required.

## 4. Driver & Security Rules

- **Prepared statements (mandatory):** MUST execute all production queries via driver **Prepared Statements** with bound parameters. Enables token-aware shard routing (lower latency, no coordinator parsing overhead) and prevents CQL injection. Zero raw string-interpolated CQL in application code.
- **Bounded reads:** Always specify partition keys and an explicit `LIMIT` on range reads; never run unbounded `SELECT *` scans in request paths.

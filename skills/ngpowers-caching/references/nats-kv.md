# NATS JetStream KV Reference

Load this reference ONLY when targeting NATS JetStream Key-Value (`KV_<bucket>`). NATS KV is a Raft-replicated JetStream stream wrapper, **not a drop-in replacement for Redis**.

## 1. Workload Fit (When to Use vs Avoid)

- **Ideal fit:** Runtime configuration, feature flags, service discovery, leader leases, small distributed state objects, and reactive live updates via `Watch()` / `WatchAll()` (eliminating DB polling) when NATS is already deployed.
- **Poor fit (use Redis/Valkey or SQL instead):** Millions of high-churn volatile cache keys, complex data structures (`ZSET`, HyperLogLog, sorted leaderboards, Lua multi-key scripts), or large binary payloads.

## 2. Bucket Configuration & Limits

Always declare explicit bounds when creating or managing buckets:

- **`History`:** Keep low (typically `1-5` revisions per key). High or unbounded history rapidly inflates JetStream disk usage.
- **`TTL`:** Set explicit key-expiration TTL for ephemeral state/leases.
- **`MaxValueSize` & `MaxBytes`:** Cap per-value size and total bucket storage to prevent unbounded disk growth.
- **`Replicas` & `Storage`:** Use `Replicas: 3` and `Storage: File` for durable production config/state; use `Memory` only for strictly ephemeral state.
- **Key naming:** Use dot-separated, tenant-scoped hierarchical keys matching the Redis convention (`<service>.<tenant_id>.<domain>.<entity_id>.v1`; version suffix may be omitted for runtime config flags) so wildcard `Watch()` filters and NATS subject ACLs map cleanly.

## 3. Concurrency Control (CAS)

- **Avoid blind `Put()`** when multiple writers can update the same key concurrently.
- Use optimistic concurrency:
  - `Create(key, value)` for insert-only / create-if-not-exists semantics.
  - `Update(key, value, lastRevision)` to enforce compare-and-swap (retry on revision conflict by re-reading and re-applying).

## 4. Delete vs Purge & Watchers

- **`Delete(key)`:** Appends a tombstone marker so active `Watch()`ers observe the deletion event.
- **`Purge(key)`:** Marks deleted and compacts prior revisions for that key to reclaim space (use carefully when history/audit or slow watchers matter).
- **Watcher hygiene:** Handle reconnects cleanly, use `IgnoreDeletes` / `UpdatesOnly` when full snapshot replay is unnecessary, and avoid blocking callbacks inside watcher loops.

## 5. Security & Graceful Shutdown

- Scope NATS credentials (NKeys/JWT via `*_env`/secret mounts) to exact `$KV.<bucket>.>` read/write ACLs (read-only for config consumers).
- Enforce TLS and call `nc.Drain()` during graceful shutdown so watchers and pending writes terminate cleanly.

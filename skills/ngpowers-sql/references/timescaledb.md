# TimescaleDB Reference (PostgreSQL Time-Series Extension)

Load this reference alongside [postgresql.md](postgresql.md) ONLY when targeting TimescaleDB hypertables or continuous aggregates.

## 1. Hypertables & `chunk_time_interval`

- **Avoid blindly keeping the 7-day default:** Size chunks so active uncompressed chunks fit comfortably in RAM (`work_mem` / shared buffers) - typically around **~25 million rows per chunk**:
  - Formula: `chunk_interval = target_rows_per_chunk / ingest_rows_per_sec`.
- **Too small vs too large:** Tiny intervals spawn thousands of chunks and bloat PostgreSQL catalog/planner overhead; oversized intervals slow compression and block clean retention drops.
- **Space dimension:** Add a space partitioning key (e.g., `device_id`) only for large multi-node/multi-disk deployments with balanced cardinality; avoid unnecessary extra dimensions on single-node deployments.

## 2. Columnstore Compression

Convert older cold chunks from rowstore to columnstore (commonly 90%+ storage savings):

```sql
ALTER TABLE metrics SET (
  timescaledb.compress,
  timescaledb.compress_segmentby = 'tenant_id, device_id',
  timescaledb.compress_orderby = 'time DESC'
);
SELECT add_compression_policy('metrics', INTERVAL '7 days');
```

- **`compress_segmentby`:** Use low-to-medium cardinality columns frequently used in `WHERE` / `GROUP BY`. MUST NOT put unique timestamps or random UUID primary keys in `segmentby`.
- **`compress_orderby`:** Sort by time descending (`time DESC`) so recent-range scans skip irrelevant blocks.
- **Automate:** Always attach `add_compression_policy(...)` with a lag matching your active backfill/mutation window.

## 3. Continuous Aggregates (C-Aggs)

- **Selective use:** Create C-Aggs only for heavy, repetitive rollup queries (dashboards, SLA summaries). Too many C-Aggs add background worker load and extra chunk metadata.
- **Hierarchical C-Aggs:** For multi-range rollups, stack tiers (`raw -> 15m -> 1h -> 1d`) instead of computing long yearly rollups straight from raw chunks.
- **Chunk & refresh alignment:** Align continuous aggregate `chunk_time_interval` (defaults to 10x parent) with refresh policies and retention windows.

## 4. Time-Series Query & Lifecycle Rules

- **Time type:** MUST use `TIMESTAMPTZ` (never naive `TIMESTAMP`) to avoid DST/timezone corruption in `time_bucket(...)` windows.
- **Half-open ranges:** Prefer `WHERE time >= $1 AND time < $2` over `BETWEEN` for exact chunk boundary matching.
- **Chunk exclusion:** Always include the time partitioning column in `WHERE` predicates.
- **Retention over `DELETE`:** MUST use `add_retention_policy('metrics', INTERVAL '90 days')` to drop whole chunks at the metadata layer instead of slow row-by-row `DELETE`s that cause bloat and locking.
- **Pushdown hyperfunctions:** Aggregate inside the DB with `time_bucket()`, `first()`, `last()`, or downsampling functions (e.g., `lttb`) instead of streaming raw points to application memory.

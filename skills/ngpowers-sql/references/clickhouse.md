# ClickHouse Reference (ClickHouse 26.8 LTS+)

Load this reference ONLY when targeting ClickHouse (columnar OLAP). Do NOT apply OLTP relational assumptions (`FOREIGN KEY`, `CHECK` integrity, single-row transactions, `FOR UPDATE`).

## 1. Parameterization & Security

- **Typed placeholders:** MUST use ClickHouse parameter syntax `{name:Type}` (never `$1`, `?`, or string interpolation):
  ```sql
  SELECT tenant_id, count() AS total
  FROM events
  WHERE tenant_id = {tenant_id:String}
    AND ts >= {from_ts:DateTime64(3, 'UTC')}
  GROUP BY tenant_id
  ORDER BY total DESC
  LIMIT {limit:UInt32}
  ```
- **Dynamic identifiers:** Validate dynamic table/column names against a strict allow-list, and bind them with `{col:Identifier}` (passed via `param_<name>` in the HTTP interface, `--param_<name>` in `clickhouse-client`, or driver `parameters` map).
- **Explicit column selection:** Columnar engines pay I/O strictly proportional to selected columns. `MUST NOT` run `SELECT *` in production queries.

## 2. `MergeTree` Schema & Data Types

- **Primary / sorting key (`ORDER BY`):** Order columns from **low to high cardinality** matching primary query filter prefixes (e.g., `ORDER BY (tenant_id, toDate(ts), event_type)`). The sparse primary index only accelerates leading-key filters effectively.
- **Partitioning:** Partition modestly (e.g., monthly `toYYYYMM(ts)`) to keep part counts low (avoid over-partitioning by high-cardinality keys like `user_id` or raw timestamps).
- **Cardinality & compression:** Use `LowCardinality(String)` for bounded enum-like string columns (`tenant_tier`, `status`, `country`, `event_type`). Use exact numeric types (`UInt64`, `Int64`, `Decimal(p, s)`, or integer minor units for money) and `DateTime64(3, 'UTC')` for UTC timestamps.
- **Native `JSON` type (ClickHouse 26.x):** Use native `JSON` only when actively filtering or aggregating subfields (`JSONExtract` supports native `JSON` in 26.3+; skip indexes such as `bloom_filter`, `tokenbf_v1`, `ngrambf_v1` work on JSON paths via `JSONAllPaths`/`JSONAllValues` in 26.4+). If payloads are only stored and fetched whole, keep them as `String`.
- **No OLTP constraints:** Do NOT rely on `FOREIGN KEY` or row-level `UNIQUE` / `CHECK` enforcement in `MergeTree`. Handle deduplication/uniqueness explicitly via `ReplacingMergeTree` (with `FINAL` awareness) or ingestion-time keys.

## 3. Ingestion & Mutations Lifecycle

- **No single-row synchronous inserts:** MUST NOT execute unbatched single-row `INSERT`s from services (creates tiny parts and triggers "Too many parts").
  - Prefer client-side batches (10k-100k+ rows, loosely pre-sorted by `ORDER BY` key when feasible).
  - When services emit sporadic small payloads, enable server-side async inserts: `SET async_insert = 1; SET wait_for_async_insert = 1;` (unified insert deduplication hash across sync/async paths in **ClickHouse 26.8 LTS+**).
- **Deletes & updates:** Avoid heavy background `ALTER TABLE ... UPDATE/DELETE` mutations on hot tables.
  - Use **lightweight deletes** (`DELETE FROM events WHERE ...`), which mask rows via `_row_exists` (asynchronous unless `mutations_sync = 1`).
  - On **ClickHouse 26.8 LTS+**, use v2 **lightweight updates** (`LIGHTWEIGHT UPDATE`) backed by bounded-memory patch parts instead of full part rewrites.
- **Merge hygiene:** Do NOT schedule frequent manual `OPTIMIZE TABLE ... FINAL` calls; let background merges compact parts naturally.

## 4. Verification & Resource Guards

- Always enforce `max_execution_time`, `max_memory_usage`, and `max_rows_to_read` on ad-hoc, user-facing, or agentic queries.
- Inspect pruning and granule reads via `EXPLAIN indexes = 1 SELECT ...;`.

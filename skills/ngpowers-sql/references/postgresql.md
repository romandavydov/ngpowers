# PostgreSQL Reference (PG 14-19)

Load this reference ONLY when targeting PostgreSQL. Verify the server major version before using version-gated features (`18+`, `19+`).

## 1. Primary Keys & Data Types

- **Integer PK:** Use `BIGINT GENERATED ALWAYS AS IDENTITY`. MUST NOT use legacy `SERIAL` / `BIGSERIAL` pseudo-types (awkward sequence ownership and privilege handling).
- **UUID PK:** On **PostgreSQL 18+**, use native `uuidv7()` for time-ordered B-Tree locality (`id UUID PRIMARY KEY DEFAULT uuidv7()`). On PG <= 17, generate UUIDv7 in the application layer. Avoid random `UUIDv4` in write-heavy PK indexes.
- **Strings:** Use `TEXT` for variable-length strings (add `CHECK (char_length(col) <= N)` only when a business limit applies). Avoid arbitrary `VARCHAR(n)` and MUST NOT use space-padded `CHAR(n)`.
- **Time:** Use `TIMESTAMPTZ NOT NULL DEFAULT NOW()` for all absolute instants. MUST NOT use plain `TIMESTAMP` (without time zone) for events/audit timestamps, and avoid `TIMESTAMPTZ(0)` truncation unless required.
- **Money:** Use `NUMERIC(precision, scale)` or `BIGINT` minor units paired with an ISO-4217 `currency_code` column (`CHECK (currency_code ~ '^[A-Z]{3}$')`). MUST NOT use `REAL` / `DOUBLE PRECISION`.
- **Generated columns (PG 18+):** Prefer `VIRTUAL` generated columns when avoiding write/storage overhead; use `STORED` when indexing or heavy read reuse is needed.

## 2. Indexing & Query Planning

- **Composite indexes:** Order columns by leftmost-prefix matching equality predicates, then range/sort columns. *PG 18+ nuance:* B-Tree **Skip Scan** can satisfy trailing-column filters when leading column cardinality is low, but leftmost-prefix remains the primary design rule.
- **Partial & covering indexes:** Use partial indexes (`CREATE INDEX ... ON orders (created_at) WHERE status = 'pending'`) for hot subsets. Use `INCLUDE (...)` for covering indexes - note that `Index-Only Scans` require clean visibility-map pages (healthy `VACUUM`).
- **Foreign keys:** MUST create an index on every referencing `FOREIGN KEY` column to avoid sequential scans during parent `DELETE` / `UPDATE`.
- **Keyset pagination:** Back cursor pagination with a matching composite index (e.g., `(created_at DESC, id DESC)`) and use row-value comparison: `WHERE (created_at, id) < ($1, $2) ORDER BY created_at DESC, id DESC LIMIT $3`.
- **CTEs:** Since PG 12, non-recursive single-use CTEs inline by default; specify `MATERIALIZED` / `NOT MATERIALIZED` only after verifying `EXPLAIN (ANALYZE, BUFFERS)`.

## 3. Concurrency, Zero-Downtime DDL & Maintenance

- **Job queues:** Use `SELECT id, payload FROM jobs WHERE status = 'queued' ORDER BY run_at LIMIT $1 FOR UPDATE SKIP LOCKED`.
- **Idempotent writes:** Use `INSERT INTO ... VALUES (...) ON CONFLICT (...) DO NOTHING` or `DO UPDATE SET ...`.
- **Partitioning:** Partition high-volume append-mostly tables via `PARTITION BY RANGE (created_at)` and include the partition key in operational `WHERE` predicates for partition pruning.
- **Zero-downtime constraints (PG 18+):** Prefer `ALTER TABLE t ADD CONSTRAINT t_col_not_null NOT NULL col NOT VALID;` followed by `VALIDATE CONSTRAINT t_col_not_null;` (`SHARE UPDATE EXCLUSIVE`) instead of a blocking full-table scan. On PG <= 17, use `CHECK (col IS NOT NULL) NOT VALID` -> `VALIDATE CONSTRAINT`.
- **Online indexes:** On live tables, use `CREATE INDEX CONCURRENTLY` (outside an explicit transaction block).
- **Table bloat reclamation (PG 19+):** Prefer `REPACK (CONCURRENTLY)` over blocking `VACUUM FULL`.

## 4. Security, Pooling & Timeouts

- **Multi-tenant RLS:** Enable `ALTER TABLE ... ENABLE ROW LEVEL SECURITY` on tenant-scoped tables. Wrap session/auth lookups in a scalar subquery (`USING (tenant_id = (SELECT current_setting('app.tenant_id', true)::uuid))`) so Postgres evaluates it once per statement instead of per row. Index policy columns.
- **Timeouts:** Set explicit `SET LOCAL lock_timeout = '3s';` and `SET LOCAL statement_timeout = '30s';` inside transactional migrations (for non-transactional statements like `CREATE INDEX CONCURRENTLY`, use session-scoped `SET` and `RESET` afterwards).
- **Pooling:** Always run application traffic behind a connection pool (e.g., PgBouncer in transaction mode or bounded app pool). Avoid idle-in-transaction sessions; keep transactions short with zero external HTTP calls inside them.

# DBMS Zero-Downtime DDL & Query Plan Reference

Load this reference **ONLY** for the target DBMS before approving engine-specific DDL, backfills, or `EXPLAIN` plans. Verify the server major version first.

## 1. PostgreSQL (14–19)

- **Mandatory session timeouts** before live-table DDL so lock waits fail fast instead of queueing traffic behind `ACCESS EXCLUSIVE`:
  ```sql
  SET lock_timeout = '2s';
  SET statement_timeout = '30s';
  ```
- **Online index builds:**
  - *Anti-pattern (MUST NOT):* `CREATE INDEX idx_orders_user ON orders (user_id);` (blocks writes).
  - *Anti-pattern (MUST NOT):* relying solely on `CREATE INDEX CONCURRENTLY IF NOT EXISTS` after a failure — PostgreSQL leaves an `INVALID` index that `IF NOT EXISTS` silently skips.
  - *Safe (MUST):* run `CREATE INDEX CONCURRENTLY` **outside** an explicit transaction block (`-- +goose NO TRANSACTION`, `flyway:executeInTransaction=false`, Alembic `autocommit_block()`). After an interrupted build, inspect `pg_index.indisvalid = false` and clean up before retrying:
    ```sql
    SELECT indexrelid::regclass FROM pg_index WHERE NOT indisvalid;
    DROP INDEX CONCURRENTLY IF EXISTS idx_orders_user;
    CREATE INDEX CONCURRENTLY idx_orders_user ON orders (user_id);
    ```
- **Non-blocking `NOT NULL` addition:**
  - *Anti-pattern (MUST NOT):* `ALTER TABLE orders ALTER COLUMN status SET NOT NULL;` on large live tables (full scan under `ACCESS EXCLUSIVE`).
  - *Anti-pattern (MUST NOT):* invalid syntax `NOT NULL CHECK (...) NOT VALID`.
  - *Safe — PG 14–17 (MUST):*
    ```sql
    ALTER TABLE orders
      ADD CONSTRAINT chk_orders_status_not_null CHECK (status IS NOT NULL) NOT VALID;
    RESET lock_timeout;
    ALTER TABLE orders VALIDATE CONSTRAINT chk_orders_status_not_null; -- SHARE UPDATE EXCLUSIVE
    -- Optional after validation (no full scan on PG 12+):
    SET lock_timeout = '2s';
    ALTER TABLE orders ALTER COLUMN status SET NOT NULL;
    ALTER TABLE orders DROP CONSTRAINT chk_orders_status_not_null;
    ```
  - *Safe — PG 18+ (MUST):* use native named `NOT NULL` constraint with `NOT VALID`:
    ```sql
    ALTER TABLE orders
      ADD CONSTRAINT orders_status_not_null NOT NULL status NOT VALID;
    ALTER TABLE orders VALIDATE CONSTRAINT orders_status_not_null;
    ```
- **Non-blocking `CHECK` / `FOREIGN KEY`:**
  - *Safe (MUST):* `ALTER TABLE orders ADD CONSTRAINT fk_orders_account FOREIGN KEY (account_id) REFERENCES accounts(id) NOT VALID;` then `VALIDATE CONSTRAINT fk_orders_account;`. Ensure a matching index exists on `account_id`.
- **Type changes, renames, drops:**
  - Follow **Expand-and-Contract** (add nullable -> dual-write -> batched backfill -> switch reads -> drop old in a separate Contract release). For PG 14+ teams using `pgroll`, prefer multi-version schema views (`pgroll baseline` for legacy DB onboarding).
- **Table bloat reclamation:**
  - *Anti-pattern (MUST NOT):* `VACUUM FULL` on hot tables (`ACCESS EXCLUSIVE`).
  - *Safe (PG 19+):* `REPACK (CONCURRENTLY)` (or online repack tool on PG <= 18).
- **Query plans:** `EXPLAIN (ANALYZE, BUFFERS)`. For DML (`INSERT`/`UPDATE`/`DELETE`), rewrite to an equivalent `SELECT` or wrap in `BEGIN; EXPLAIN (ANALYZE, BUFFERS) ...; ROLLBACK;` on staging/non-prod.

## 2. TimescaleDB

- **Compressed chunks (columnstore):** compressed chunks are **read-only**. Backfills or `UPDATE`/`DELETE` statements spanning compressed ranges fail unless chunks are decompressed first via `decompress_chunk()` (then recompressed).
- **Continuous aggregates vs compression:** keep compression policy lag safely behind the continuous aggregate refresh window so compression never freezes chunks still awaiting refresh.
- **Continuous aggregate DDL:** column or expression changes cannot use plain `ALTER TABLE`; plan a versioned drop/recreate or side-by-side replacement view (`cagg_v2`).
- **Chunk exclusion:** operational queries against hypertables MUST include the time partitioning column in `WHERE`.

## 3. MySQL 8.4 LTS / 9.x *(and MariaDB nuance)*

- **No inline `ADD COLUMN IF NOT EXISTS` in MySQL:**
  - *Anti-pattern (MUST NOT):* `ALTER TABLE orders ADD COLUMN IF NOT EXISTS note VARCHAR(255);` (syntax error in MySQL 8.4/9.x; supported in MariaDB only).
  - *Safe (MUST):* rely on the migration runner's history table or guard conditionally via `INFORMATION_SCHEMA`.
- **Explicit `ALGORITHM=INSTANT`:**
  - *Safe (MUST):* declare `ALGORITHM=INSTANT` on instant-eligible additive/drop operations so MySQL fails fast instead of silently falling back to heavy `INPLACE` or `COPY` rebuilds:
    ```sql
    SET SESSION lock_wait_timeout = 5;
    ALTER TABLE orders ADD COLUMN note VARCHAR(255) NULL, ALGORITHM = INSTANT;
    ```
- **Row-version limits & MDL:** InnoDB allows `64` instant row versions per table in MySQL 8.4 LTS (`255` in MySQL 9.1+/9.x); exceeding the limit requires a planned table rebuild. Even `INSTANT` DDL acquires a brief exclusive Metadata Lock (MDL) — guard with low `lock_wait_timeout` and check for long-running transactions.
- **Query plans:** `EXPLAIN ANALYZE` (MySQL 8.0.18+) executes the query — apply the same DML safety rule (use `EXPLAIN` or rewrite DML to `SELECT` on prod).

## 4. SQLite (3.37–3.55+)

- **Transactional DDL & 12-step table rebuild:** SQLite DDL is transactional, but column type changes and unsupported drops require the 12-step rebuild (on **SQLite 3.53.1+**, adding `NOT NULL`/`CHECK` constraints without full rebuild may be supported — verify runtime version per `ngpowers-sql/references/sqlite.md`):
  1. `PRAGMA foreign_keys = OFF;`
  2. `BEGIN TRANSACTION;`
  3. Create `new_table` (with `STRICT` where established) and copy rows from `old_table`.
  4. Drop `old_table`, `ALTER TABLE new_table RENAME TO old_table;`.
  5. Recreate indexes, triggers, and views; verify with `PRAGMA foreign_key_check;`.
  6. `COMMIT;` then `PRAGMA foreign_keys = ON;`.
- **Query plans:** `EXPLAIN QUERY PLAN` (safe; does not execute DML).
- **State isolation:** keep application SQLite migrations strictly separate from NGPowers' internal `.ngpowers/state.db`.

## 5. ClickHouse (26.x+)

- **Asynchronous mutations:**
  - *Anti-pattern (MUST NOT):* routine `ALTER TABLE ... UPDATE` or `ALTER TABLE ... DELETE` on large `MergeTree` tables (schedules heavy async part rewrites and I/O amplification).
  - *Safe (MUST):* prefer lightweight deletes/updates where supported, batch inserts, or partition-level drop/replace operations.
- **Metadata vs rewrite DDL:** `ADD COLUMN` is metadata-only; `MODIFY COLUMN` type/codec changes trigger part rewrites. ClickHouse DDL has **no transactional rollback** — plan forward-fix or shadow-table swap (`EXCHANGE TABLES`).
- **Query plans:** use `EXPLAIN ESTIMATE` (marks/rows/parts read) and `EXPLAIN PLAN` to verify primary-key, partition, and skipping-index pruning.

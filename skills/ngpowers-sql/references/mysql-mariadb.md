# MySQL & MariaDB Reference (MySQL 8.4 LTS / 9.x, MariaDB 11.8 LTS+)

Load this reference ONLY when targeting MySQL or MariaDB. Verify engine (`MySQL` vs `MariaDB`) and major version before writing DDL.

## 1. Primary Keys & Data Types

- **Integer PK:** Use `BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY` (or signed `BIGINT AUTO_INCREMENT` if repository convention mandates it). **MUST NOT** emit PostgreSQL syntax (`GENERATED ALWAYS AS IDENTITY`, `BIGSERIAL`).
- **UUID PK:** Neither MySQL 8.4 LTS nor 9.x provides a native `uuidv7()` generator. Generate UUIDv7 in the application layer and store it compactly as `BINARY(16)` using `UUID_TO_BIN(uuid_str, 0)` (no byte-swap flag needed for already time-ordered UUIDv7; use `BIN_TO_UUID(id)` on read). Avoid `CHAR(36)` random UUIDv4 in InnoDB clustered PKs.
- **Charset & collation:** Always use `utf8mb4` (default in MySQL 8+ and **MariaDB 11.8 LTS+**). In MariaDB 11.8+, the default Unicode collation is `uca1400_ai_ci`; in MySQL 8.4+, prefer `utf8mb4_0900_ai_ci` unless the repository pins another collation.
- **Time:** Store strictly in UTC. Use `DATETIME(6)` for wide date ranges and millisecond/microsecond precision. Be aware that `TIMESTAMP` ends at year **2038** in MySQL (extended to **2106** in MariaDB 11.8+); convert/enforce UTC explicitly at the connection boundary (`time_zone = '+00:00'`).
- **Money:** Use `DECIMAL(precision, scale)` or `BIGINT` minor units paired with an ISO-4217 `currency_code` column (`CHAR(3)` ASCII is acceptable for fixed 3-byte codes). MUST NOT use `FLOAT` / `DOUBLE`.

## 2. Indexing & Query Patterns

- **Clustered PK discipline:** InnoDB stores rows inside the primary key B-Tree and appends the PK to every secondary index. Keep PKs narrow and monotonic.
- **Composite & FK indexes:** Order composite indexes by leftmost-prefix matching equality predicates, then range/sort columns. Index every referencing `FOREIGN KEY` column (MySQL auto-creates one if missing, but name it explicitly for predictable migrations and rollbacks).
- **Keyset pagination:** Use indexed row-value comparison (`WHERE (created_at, id) < (?, ?) ORDER BY created_at DESC, id DESC LIMIT ?`) backed by `(created_at, id)` index.
- **Parameter placeholders:** Use `?` (or driver-named parameters like `:param`). MUST NOT interpolate dynamic table/column names - validate against a strict allow-list and quote with backticks only after allow-list match.

## 3. Concurrency, Online DDL & Auth Notes

- **Job queues:** `SELECT id, payload FROM jobs WHERE status = 'queued' ORDER BY run_at LIMIT ? FOR UPDATE SKIP LOCKED` (supported in MySQL 8.0+ and MariaDB 10.6+).
- **Idempotent writes:** Use `INSERT IGNORE` or `INSERT INTO ... ON DUPLICATE KEY UPDATE ...` (be cautious when multiple `UNIQUE` keys exist on the same table - updates can match an unintended row).
- **Instant DDL (`ALGORITHM=INSTANT`):** In MySQL 8.0.29+ / 8.4 LTS InnoDB, prefer `ALGORITHM=INSTANT` for additive/metadata changes (add/drop columns, defaults). Track the **64 instant-change row-version limit** per table: once reached, a rebuild (`ALGORITHM=INPLACE` or online schema change tool) is required to reset the counter.
- **Lock protection:** Set `SET SESSION lock_wait_timeout = 5;` for online DDL Metadata Locks (MDL; distinct from `innodb_lock_wait_timeout` which bounds DML row locks), plus `MAX_EXECUTION_TIME` in MySQL or `max_statement_time` in MariaDB for analytical queries.
- **MySQL 8.4 LTS defaults:** Note that MySQL 8.0 reached EOL in April 2026 and `mysql_native_password` is disabled by default in MySQL 8.4 LTS (use `caching_sha2_password` for new users/connectors).
- **Verification:** Run `EXPLAIN FORMAT=TREE` or `EXPLAIN ANALYZE` (`EXPLAIN ANALYZE FORMAT=JSON` in MySQL 9.x+) on critical queries before finalizing index design.

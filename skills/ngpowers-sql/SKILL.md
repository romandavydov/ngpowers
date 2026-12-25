---
name: ngpowers-sql
description: 'SQL, CQL & search schemas/indexing (PostgreSQL, TimescaleDB, MySQL, SQLite, ClickHouse, ScyllaDB, Typesense). Triggers: sql, postgres, mysql, sqlite, clickhouse, scylladb, typesense, схема бд.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# SQL, CQL & Search Schema Design (`ngpowers-sql`)

Engineering standard for safe queries, physical schemas, data types, and indexes across **PostgreSQL**, **TimescaleDB**, **MySQL / MariaDB**, **SQLite**, **ClickHouse**, **ScyllaDB (CQL)**, and **Typesense**.

## Preconditions (Read-Before-Assume)

Before authoring queries, DDL, or collection schemas, **MUST** inspect:
1. Target engine **and major version** (from configs, `docker-compose`, drivers, or repository docs).
2. Existing migrations/schemas (`migrations/`, `db/migrations/`, `schema.sql`, CQL/JSON schemas), ORM/query builder, and repository casing (`UPPERCASE` SQL keywords default; match repo style if `lowercase`).

## Engine Routing (Progressive Disclosure)

Read **ONLY** the reference file matching the target engine before writing engine-specific DDL or queries:

| Target Engine | Reference Guide | Load When |
|---|---|---|
| **PostgreSQL** (`14-19`) | [references/postgresql.md](references/postgresql.md) | `IDENTITY`, `uuidv7()`, RLS, partial/`INCLUDE` indexes, `REPACK` |
| **TimescaleDB** (PG ext) | [references/timescaledb.md](references/timescaledb.md) | Hypertables, `chunk_time_interval`, columnstore, C-Aggs, retention |
| **MySQL 8.4/9.x / MariaDB 11.8+** | [references/mysql-mariadb.md](references/mysql-mariadb.md) | `AUTO_INCREMENT`, `BINARY(16)` UUIDv7, `utf8mb4`, `ALGORITHM=INSTANT` |
| **SQLite** (`3.37-3.55+`) | [references/sqlite.md](references/sqlite.md) | `WAL`, `synchronous`, per-connection pragmas, `STRICT`, `ALTER TABLE` |
| **ClickHouse** (`26.8 LTS+`) | [references/clickhouse.md](references/clickhouse.md) | `MergeTree`, `{name:Type}`, `async_insert`, native `JSON`, lightweight deletes |
| **ScyllaDB** (CQL) | [references/scylladb.md](references/scylladb.md) | Tablets, partition/clustering keys, tombstones, TTL, prepared statements |
| **Typesense** (Search API) | [references/typesense.md](references/typesense.md) | Explicit schemas, `filter_by`, scoped API keys, aliases, JSONL import |

## 1. Universal Query & Security Rules

- **Explicit column lists:** MUST enumerate required columns in production queries (`MUST NOT` use `SELECT *`). Prevents scan breakage on schema evolution, reduces payload, and enables covering/columnar reads.
- **100% parameterization (injection defense):** MUST NOT interpolate or concatenate user values via string formatting (`f"..."`, `fmt.Sprintf`, template literals) - including inside ORM raw escapes (`.raw()`, `.SqlQuery()`, `sequelize.query()`). Use engine placeholders: `$1, $2` (PostgreSQL/TimescaleDB), `?` (MySQL/MariaDB/SQLite), `{name:Type}` (ClickHouse), prepared statements (ScyllaDB CQL), or validated `filter_by` builders (Typesense).
- **Dynamic identifier allow-list:** Value placeholders cannot bind identifiers. **ALL** dynamic `table`, `column`, `schema`, `ORDER BY` column, and `ASC`/`DESC` tokens MUST be validated against a strict hardcoded allow-list (in ClickHouse, bind validated identifiers with `{col:Identifier}`).
- **Bounded pagination:** Every list query MUST enforce an upper `LIMIT`. For large relational tables, prefer **Keyset / Cursor pagination** (`WHERE (created_at, id) < (...) ORDER BY created_at DESC, id DESC LIMIT ...`) backed by a matching composite index `(created_at, id)` over deep `OFFSET`.
- **Readability & batching:** Prefer CTEs (`WITH ...`) over deeply nested subqueries where readability improves (verify execution plans on hot paths). Avoid N+1 query loops - batch via `IN` / `ANY($1)` / `JOIN`.

## 2. Universal Schema & Data Integrity

- **Primary keys:** Match engine mechanics via the reference guide - PG: `BIGINT GENERATED ALWAYS AS IDENTITY` or PG 18+ `uuidv7()`; MySQL/MariaDB: `BIGINT AUTO_INCREMENT` or `BINARY(16)` app-generated UUIDv7; SQLite: `INTEGER PRIMARY KEY`; ClickHouse: `MergeTree ORDER BY`; ScyllaDB: high-cardinality compound partition/clustering key; Typesense: explicit string `id` + alias swap.
- **Monetary values:** MUST NOT use `FLOAT` / `REAL` / `DOUBLE PRECISION`. Use `NUMERIC(precision, scale)` / `DECIMAL` or `BIGINT` minor units paired with an ISO-4217 currency code.
- **Timestamps:** Store strictly in UTC (`TIMESTAMPTZ` in PG/TimescaleDB, `DATETIME(6)` / `TIMESTAMP` in MySQL/MariaDB, ISO-8601 UTC or epoch ms in SQLite, `DateTime64(3, 'UTC')` in ClickHouse).
- **Constraints & FK indexes:** On relational OLTP engines, index every referencing `FOREIGN KEY` column and enforce `NOT NULL`, `UNIQUE`, and `CHECK` (e.g., `CHECK (amount >= 0)`) at the schema layer.

## 3. Security & Execution Guardrails

- **Security card:** MUST follow [SQL/DB security invariants](../../templates/security/sql.md) for SQL/CQL/Search code and migrations.
- **Least privilege:** Bind analytical, read-only, and agentic queries to restricted `SELECT`-only roles, read replicas, or server-minted scoped search keys.
- **No unapproved destructive ops:** MUST NOT execute destructive DDL/DML (`DROP`, `TRUNCATE`, unguarded `DELETE`/`UPDATE`) against staging/production without explicit human approval and verified backups.
- **Timeouts & pooling:** Set explicit lock/statement timeouts (`lock_timeout`, `statement_timeout`, or engine equivalent) on migrations and long-running queries; always access databases through bounded connection pools.

## 4. Verification, Boundaries & Failure Handling (Fail-Closed)

- **Scope Boundaries:**
  - For live migration audits, Zero-Downtime DDL, `Down` rollback verification, lock analysis, and `EXPLAIN ANALYZE` gates on SQL engines (PostgreSQL/TimescaleDB, MySQL, SQLite, ClickHouse), delegate to `ngpowers-db-migration-verifier` *(when enabled by profile; ScyllaDB CQL and Typesense alias swaps require manual checks per their references)*.
  - For conceptual domain models, FSMs, and system architecture, follow `ngpowers-design` *(when enabled by profile)*.
- **Verification:** Run `ngpowers triage-db --dir <dir> --fail-on-empty --json` (positional `<dir>` also accepted) on SQL migration files *(checks destructive DDL, `TRUNCATE`, `VACUUM FULL`, non-concurrent `CREATE INDEX`, `NOT NULL` without `DEFAULT`/`NOT VALID`, and unindexed foreign keys; without `--fail-on-empty`, empty directories exit `0`; run project-configured linters such as `squawk`, `atlas migrate lint`, or `sqlfluff`)*.
- **Failure Handling (Fail-Closed):**
  - If target engine or major version cannot be determined from the repository, **STOP** and ask before emitting engine-specific DDL.
  - If no live database engine is available, **MUST NOT** fabricate `EXPLAIN` plans, timings, or row counts - explicitly report the verification gap.
  - If existing ORM/schema conventions conflict with a requested change, stop and clarify before modifying shared schema contracts.
- **Output Contract:** State (1) target engine and version, (2) SQL/CQL/schema changes with required indexes/constraints, (3) verification command output or exact blocker, and (4) lock/rollback notes whenever DDL or collection schemas are changed.

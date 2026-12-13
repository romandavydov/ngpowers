---
name: ngpowers-sql
description: 'SQL query, schema design, indexing, and migration standard for PostgreSQL, MySQL/MariaDB, SQLite, and ClickHouse. Triggers: sql, postgres, sqlite, миграции, запросы.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# SQL Development & Schema Design (`ngpowers-sql`)

## Overview

Universal engineering standards for safe, high-performance SQL queries, relational/analytical schemas, and migrations across **PostgreSQL**, **MySQL / MariaDB**, **SQLite**, and **ClickHouse**.

Before writing SQL, MUST inspect the target DBMS, existing migrations (`db/migrations/`, `migrations/`, `schema.sql`), and repository formatting conventions.

---

## 1. Universal SQL Query Rules

- **Explicit column lists instead of `SELECT *`:** Production queries MUST enumerate required columns (`SELECT id, email, status, created_at FROM users ...`). Prevents struct-scan breakage on schema evolution, reduces network payload, and enables Index-Only Scans.
- **100% parameterization (SQLi defense):** MUST NOT concatenate user input via string interpolation (`fmt.Sprintf`, `f"..."`). Use positional or named placeholders (`$1, $2` in PostgreSQL, `?` in MySQL/SQLite, `@param` in SQL Server/Dapper). Dynamic `ORDER BY` columns MUST be validated against a strict allow-list.
- **Readability & CTEs:** Prefer CTEs (`WITH ... AS (...)`) over deeply nested subqueries. Follow repository casing (default: `UPPERCASE` SQL keywords, `snake_case` table/column identifiers; follow `lowercase` if established in the repo).
- **Mandatory pagination & limits:** Every list query MUST enforce an upper `LIMIT`. For large tables, prefer **Keyset / Cursor pagination** (`WHERE (created_at, id) < ($1, $2) ORDER BY created_at DESC, id DESC LIMIT $3`) over deep `OFFSET` (which degrades linearly).

---

## 2. Schema Design, Data Types & Indexing

### Primary Keys, Money & Time
- **Primary keys (`PRIMARY KEY`):**
  - **PostgreSQL / MySQL:** Use `BIGINT GENERATED ALWAYS AS IDENTITY` (`BIGSERIAL`) or time-ordered **`UUIDv7`** (avoid random `UUIDv4` in write-heavy clustered B-Tree indexes due to page fragmentation).
  - **SQLite:** Use `INTEGER PRIMARY KEY` (`ROWID` alias) or compact text IDs with `STRICT` tables.
- **Monetary & financial values:** MUST NOT use `FLOAT` / `REAL` / `DOUBLE PRECISION`. Use `NUMERIC(precision, scale)` / `DECIMAL` or integer `BIGINT` minor units (cents, ticks).
- **Timestamps:** Store strictly in UTC:
  - **PostgreSQL:** `TIMESTAMPTZ NOT NULL DEFAULT NOW()`.
  - **SQLite:** ISO-8601 UTC strings (`strftime('%Y-%m-%dT%H:%M:%fZ')`) or `INTEGER` Unix epoch (ms).

### Indexing & Data Integrity
- **Foreign key indexes:** Every `FOREIGN KEY` column MUST be indexed; otherwise parent `DELETE` / `UPDATE` integrity checks trigger full child `Seq Scan`s.
- **Composite & partial indexes:** Design composite indexes strictly by leftmost-prefix order matching actual `WHERE` predicates and `ORDER BY`. In PostgreSQL/SQLite, use partial indexes (`CREATE INDEX ... WHERE status = 'pending'`) for active row subsets.
- **Database-level constraints:** Enforce `NOT NULL`, `UNIQUE`, `FOREIGN KEY`, and `CHECK` (e.g., `CHECK (amount >= 0)`) directly in the schema so application bugs cannot persist invalid state.

---

## 3. DBMS-Specific Rules

- **PostgreSQL:**
  - Use `FOR UPDATE SKIP LOCKED` for concurrent job-queue workers.
  - Use `INSERT INTO ... ON CONFLICT (...) DO NOTHING / DO UPDATE` for idempotent writes.
  - Partition high-volume tables by time/range (`PARTITION BY RANGE`).
- **SQLite:**
  - Enable `PRAGMA journal_mode = WAL;`, `PRAGMA busy_timeout = 5000;`, and `PRAGMA foreign_keys = ON;`.
  - Declare tables with `STRICT` (SQLite 3.37+) for type enforcement.
- **ClickHouse / Columnar OLAP:**
  - Order `ORDER BY (tenant_id, toDate(ts), ...)` from low to high cardinality; MUST NOT run single-row `INSERT`s (always batch inserts).

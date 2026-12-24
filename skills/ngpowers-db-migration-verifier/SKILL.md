---
name: ngpowers-db-migration-verifier
description: 'Validate DB migrations, indexes, and SQL queries for Zero-Downtime DDL, rollbacks, and EXPLAIN plans. Triggers: db migration, zero-downtime ddl, explain analyze, миграции.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# DB Migration Verifier

Guide for `ngpowers-dba` *(when enabled by profile)* to audit SQL migrations and query performance, preventing table locks, data loss, and indexing defects across relational and time-series databases (PostgreSQL, MySQL, SQLite, TimescaleDB, ClickHouse).

*Boundary:* For authoring SQL queries, physical schemas, and dialect-specific data types, follow `ngpowers-sql` *(when enabled by profile)*.

## 1. Zero-Downtime DDL & Migration Safety

- **No blocking DDL on large tables:**
  - PostgreSQL: MUST create indexes on live tables using `CREATE INDEX CONCURRENTLY`.
  - Column type changes, renames of active columns, or full-scan `NOT NULL` additions MUST follow **Expand-and-Contract** (`ADD COLUMN nullable` -> batched backfill -> `NOT NULL CHECK (...) NOT VALID` -> `VALIDATE CONSTRAINT`).
- **Foreign key indexes:** Every Foreign Key constraint MUST have a corresponding index on the referencing column to prevent `Full Table Scan` during parent updates/deletes.
- **Idempotency:** Migrations MUST be safe to re-run (`CREATE TABLE IF NOT EXISTS`, `ADD COLUMN IF NOT EXISTS`, `CREATE INDEX IF NOT EXISTS`, `DROP TABLE IF EXISTS`).
- **Rollback scripts (Down):** When the migration tool (`golang-migrate`, `goose`, `flyway`, `alembic`, `sqlx`, `prisma`, `ef-core`) uses paired migrations, every `Up` migration MUST include a valid `Down` rollback script.
- **Automated static triage:** MUST run before approving migrations:
  ```bash
  ngpowers triage-db .
  ```
  *(Also run any project-configured schema linter such as `atlas migrate lint` or `squawk`.)*
- **Defect registration in `state.db`:** Record blocking DDL or missing FK indexes in SQLite to block the gate:
  ```bash
  ngpowers state add-defect --task <feature_id> --file <file_path> --line <line_num> --desc "<blocking_ddl_error>"
  ```

## 2. Query Performance Audit

Audit ORM-generated and raw SQL queries for execution efficiency:

### A. Index Usage
- Inspect `EXPLAIN (ANALYZE, BUFFERS)` plans for critical queries.
- Verify `WHERE` filters and `JOIN`s avoid unintended `Seq Scan` on large tables.
- Verify composite indexes match `WHERE` and `ORDER BY` column order (leftmost prefix rule).

### B. Partitioned & Time-Series Tables (PostgreSQL Partitions / TimescaleDB / ClickHouse)
- Operational queries against time- or tenant-partitioned tables MUST include the partition key in `WHERE` to enable *Partition / Chunk Exclusion*.

## 3. DBA Review Report Format

```markdown
### Database Migration & Query Review (DBA Review)

* **Migration Files**: [filenames]
* **Target DBMS**: [PostgreSQL / MySQL / SQLite / ClickHouse]

#### Checklist
- [ ] Idempotent migration with rollback strategy (Down / Expand-Contract)
- [ ] `ngpowers triage-db` passes with zero errors
- [ ] Zero blocking DDL operations
- [ ] Indexes present for all Foreign Keys (FK) and frequent `WHERE`/`ORDER BY` predicates
- [ ] Critical query plans verified (no unintended `Seq Scan`)

#### DBA Notes
* *[Findings or "No issues found"]*

#### Verdict
- **[ ] APPROVED**
- **[ ] REJECTED**
```

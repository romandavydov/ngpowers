# SQL / Database Stack Audit Card (`sql`)

Apply when `sql` is present in `detected_stacks`. Enforce [templates/security/sql.md](../../../../templates/security/sql.md).

---

## 1. Static Migration Triage (Read-Only)

```bash
ngpowers triage-db <migrations_dir> --dialect auto --fail-on-empty --json
```

- Inspect `total_files_checked`, `non_sql_migrations`, and `issues` (not exit code alone).
- For ORM migrations (`alembic`, `ef-core`, `drizzle`/`knex`, `prisma`), note uninspected non-SQL migrations and verify generated SQL when available.
- If zero migration files are found, mark migration hygiene `UNVERIFIED` (not `PASS`).

---

## 2. Pillars 2, 4, 6 & 7 Checks

- **Security (`templates/security/sql.md`):** Parameterized queries only (zero `f"..."`/`fmt.Sprintf`/template-literal SQL), hardcoded allow-lists for dynamic identifiers/`ORDER BY`, tenant/RLS scoping, least-privilege DB roles, TLS `verify-full`, no hardcoded DSNs.
- **Zero-Downtime DDL & Rollbacks:** Require `lock_timeout` / `statement_timeout` on live-table DDL, non-blocking indexes (`CREATE INDEX CONCURRENTLY` outside tx), and Expand-and-Contract for type changes/renames/drops/`NOT NULL`. Require `.down.sql` pairs where the tool supports them (`golang-migrate`, `goose`, `sqlx`, `alembic`, `ef-core`), or documented forward-fix plans for forward-only runners (`prisma`, Flyway Community).
- **Hot-Path Queries & Indexing:** Flag unindexed foreign keys, unbounded `SELECT *` without `LIMIT`, N+1 queries inside loops, and missing partition/chunk filters on large/time-series tables. Audit query plans DML-safely (`SELECT` rewrite or `BEGIN; EXPLAIN (ANALYZE, BUFFERS) ...; ROLLBACK;` on staging only).
- **Delegation:** For deep Zero-Downtime DDL, locking analysis, and `EXPLAIN` sign-off, delegate to `ngpowers-db-migration-verifier` *(when enabled by profile)*.

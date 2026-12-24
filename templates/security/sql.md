# Security Invariants: SQL / DB / Search (Agent Rules 2026)

**Auto-Triage:** `ngpowers triage-db`, `ngpowers triage-security owasp-scan`

| ID | Anti-Pattern / Sink (Flag in Diff) | Required Secure Pattern | Sev |
| :--- | :--- | :--- | :--- |
| `SQL-SEC-01` | String-interpolated SQL/CQL (`f"..."`, `fmt.Sprintf`, template literals) (`CWE-89`) | Parameterized placeholders (`$1`, `?`, `{name:Type}`) or CQL prepared statements | CRIT |
| `SQL-SEC-02` | Dynamic `table`/`column`/`schema`/`ORDER BY` concatenated directly (`CWE-89`) | Strict hardcoded allow-list validation (+ `{col:Identifier}` in ClickHouse) | CRIT |
| `SQL-SEC-03` | ORM raw escapes (`.raw()`, `.SqlQuery()`, `text(f"...")`, `sequelize.query()`) with interpolated input (`CWE-89`) | Bound parameters or type-safe query builder APIs; never interpolate inside raw wrappers | CRIT |
| `SQL-SEC-04` | Multi-tenant query missing `tenant_id` predicate or RLS (`OWASP A01:2025`) | Enforce PostgreSQL RLS with `(SELECT current_setting(...))` or mandatory tenant-scoped predicates | CRIT |
| `SQL-SEC-05` | Admin/superuser DB roles or Typesense admin API key exposed to clients/agents (`OWASP ASI01/NHI`) | Least-privilege roles, read replicas for analytics/agents, server-minted Typesense Scoped Search Keys | CRIT |
| `SQL-SEC-06` | Unapproved destructive DDL/DML (`DROP`, `TRUNCATE`, unguarded `DELETE`/`UPDATE`) on staging/prod (`OWASP ASI02`) | Explicit HITL approval, verified backups, and Expand-and-Contract rollouts | CRIT |
| `SQL-SEC-07` | Blocking DDL on live tables (`CREATE INDEX` sans `CONCURRENTLY`, `VACUUM FULL`, `SET NOT NULL` sans `NOT VALID`) (`A10:2025`) | Online DDL (`CONCURRENTLY`, PG 18 `NOT VALID`, PG 19 `REPACK (CONCURRENTLY)`, MySQL `ALGORITHM=INSTANT`) | HIGH |
| `SQL-SEC-08` | Hardcoded DB credentials/DSNs or disabled TLS (`sslmode=disable`) (`CWE-798/295`) | Inject secrets via `*_env`, enforce TLS `verify-full`, use `caching_sha2_password` on MySQL 8.4+ | HIGH |
| `SQL-SEC-09` | Unsanitized Typesense `filter_by` input or ScyllaDB `ALLOW FILTERING` in prod (`CWE-943/400`) | Allow-list/escape `filter_by` values; ban `ALLOW FILTERING` and model query-specific CQL tables | HIGH |
| `SQL-SEC-10` | Unbounded `SELECT *` without `LIMIT` or missing `lock_timeout`/`statement_timeout` (`CWE-400`) | Explicit column lists, indexed keyset pagination + `LIMIT`, session timeouts, and connection pooling | HIGH |
| `SQL-SEC-11` | Money in `FLOAT`/`REAL`/`DOUBLE` or naive local `TIMESTAMP` (`CWE-682`) | `NUMERIC`/`DECIMAL` or `BIGINT` minor units + ISO-4217 currency; UTC `TIMESTAMPTZ`/`DateTime64` | HIGH |
| `SQL-SEC-12` | SQLite missing per-connection `foreign_keys`/`busy_timeout` or `WAL` on NFS/SMB (`A10:2025`) | Apply pragmas on every connection checkout, use `STRICT` tables, keep WAL on local disk | MED |
| `SQL-SEC-13` | Unindexed `FOREIGN KEY` columns or unbatched single-row ClickHouse `INSERT`s (`CWE-400`) | Index every referencing FK; batch ClickHouse inserts or enable `async_insert = 1` | MED |
| `SQL-SEC-14` | Migrations merged without static triage or rollback plan (`A08:2025`) | Run `ngpowers triage-db` + project linter (`squawk`/`atlas`) and document `Down` / Expand-Contract path | MED |

## PR / Verify Gate
- **BLOCKED if** `ngpowers triage-db` or `ngpowers owasp-scan` reports CRITICAL/HIGH findings.
- **BLOCKED if** diff introduces interpolated SQL/CQL/raw ORM queries, hardcoded DSNs, disabled TLS, or exposed Typesense admin keys.
- **BLOCKED if** live-table DDL lacks online/non-blocking form, timeouts, or rollback plan.

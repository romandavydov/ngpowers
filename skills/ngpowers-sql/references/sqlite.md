# SQLite Reference (SQLite 3.37 - 3.55+)

Load this reference ONLY when targeting SQLite. Check the bundled/runtime SQLite version before using newer `ALTER TABLE` syntax (`3.53.1+`).

## 1. Connection Initialization Pragmas

Apply these on startup / connection checkout. Note the scope distinction:

```sql
-- Database-persisted (set once at DB creation; safe to re-run):
PRAGMA journal_mode = WAL;

-- Recommended WAL pairing (corruption-safe, much faster writes):
PRAGMA synchronous = NORMAL;

-- PER-CONNECTION (MUST run on EVERY new connection / pool checkout):
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;
```

- **WAL filesystem constraint:** MUST NOT use `WAL` mode over network filesystems (`NFS`, `SMB`, distributed mounts) - keep SQLite files on local block storage.
- **Checkpoint hygiene:** WAL allows concurrent readers with one writer, but long-lived read transactions block automatic checkpoints and cause unbounded `-wal` file growth. Keep read transactions short.
- **Durability trade-off:** Under `synchronous = NORMAL` + `WAL`, database integrity is preserved across crashes, but the last fraction of a second of committed transactions may roll back on sudden OS power loss. Use `synchronous = FULL` only when per-commit hardware durability is mandatory.
- **Per-connection reset trap:** `PRAGMA foreign_keys = ON` defaults to `OFF` on every fresh connection, and `busy_timeout` resets too. Always configure both in the driver connection hook / DSN.

## 2. Schema, `STRICT` Mode & Data Types

- **`STRICT` tables (SQLite 3.37+):** Declare all new tables with `STRICT` to reject type mismatches instead of silent type-affinity coercion:
  ```sql
  CREATE TABLE orders (
      id INTEGER PRIMARY KEY,
      tenant_id TEXT NOT NULL,
      amount_minor INTEGER NOT NULL CHECK (amount_minor >= 0),
      currency_code TEXT NOT NULL CHECK (length(currency_code) = 3),
      created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ'))
  ) STRICT;
  ```
- **Primary keys:** Prefer `INTEGER PRIMARY KEY` (`ROWID` alias) for local/compact tables, or `TEXT` UUIDv7 when globally unique IDs are required. Avoid `AUTOINCREMENT` unless monotonic reuse-prevention is explicitly needed.
- **Money:** Store integer minor units (`INTEGER`, cents/ticks) paired with `currency_code`. MUST NOT use `REAL`.
- **Timestamps:** Store UTC strictly as ISO-8601 UTC `TEXT` (`strftime('%Y-%m-%dT%H:%M:%fZ')`) or `INTEGER` Unix epoch milliseconds.

## 3. Indexing, Parameters & Migrations

- **Foreign key & partial indexes:** Index every referencing `FOREIGN KEY` column (SQLite does not auto-index FKs). Use partial indexes (`CREATE INDEX ... WHERE status = 'pending'`) for active subsets.
- **Parameters:** Use `?` or named `:param` / `$param` placeholders. MUST NOT concatenate user input or dynamic identifiers.
- **`ALTER TABLE` version gate:** On **SQLite 3.53.1+ (May 2026)**, `ALTER TABLE` natively supports adding and dropping `NOT NULL` and `CHECK` constraints. On older versions, use the safe 12-step table-rebuild pattern (disable `foreign_keys` temporarily outside transaction if required, create new table, copy rows, swap, rebuild indexes/triggers, re-enable `foreign_keys`, verify `PRAGMA foreign_key_check;`).
- **Verification:** Inspect query plans via `EXPLAIN QUERY PLAN SELECT ...;` (watch for `SCAN <table>` on large tables vs `SEARCH ... USING INDEX`).

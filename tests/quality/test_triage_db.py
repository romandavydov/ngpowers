"""Unit tests for ngpowers.quality.triage_db static SQL migration triage."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ngpowers.quality.triage_db import analyze_migration_file


ROOT = Path(__file__).resolve().parents[2]


class TestTriageDB(unittest.TestCase):
    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "ngpowers", "triage-db", *args],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )

    def test_clean_migration_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mig_dir = Path(tmp) / "db" / "migrations"
            mig_dir.mkdir(parents=True)
            sql = mig_dir / "001_orders.up.sql"
            sql.write_text(
                """
                -- Comment with DROP TABLE ignored
                /* Block comment with TRUNCATE TABLE ignored */
                CREATE TABLE orders (
                    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    account_id BIGINT NOT NULL REFERENCES accounts(id),
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );
                CREATE INDEX CONCURRENTLY idx_orders_account_id ON orders (account_id);
                ALTER TABLE orders ADD COLUMN status TEXT NOT NULL DEFAULT 'pending';
                ALTER TABLE orders ADD CONSTRAINT orders_status_not_null NOT NULL status NOT VALID;
                """,
                encoding="utf-8",
            )
            self.assertEqual(analyze_migration_file(str(sql)), [])
            proc = self._run_cli(tmp)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["status"], "success")
            self.assertEqual(payload["total_files_checked"], 1)

    def test_detects_destructive_blocking_and_unindexed_fk(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mig_dir = Path(tmp) / "migrations"
            mig_dir.mkdir(parents=True)
            sql = mig_dir / "002_unsafe.up.sql"
            sql.write_text(
                """
                ALTER TABLE orders DROP COLUMN legacy_code;
                DROP TABLE temp_orders;
                TRUNCATE TABLE audit_log;
                ALTER TABLE orders RENAME COLUMN note TO memo;
                ALTER TABLE orders RENAME TO orders_v2;
                VACUUM FULL orders_v2;
                CREATE INDEX idx_orders_created_at ON orders_v2 (created_at);
                ALTER TABLE orders_v2 ADD COLUMN region TEXT NOT NULL;
                ALTER TABLE orders_v2 ALTER COLUMN region SET NOT NULL;
                CREATE TABLE order_items (
                    id BIGINT PRIMARY KEY,
                    order_id BIGINT NOT NULL,
                    FOREIGN KEY (order_id) REFERENCES orders_v2(id)
                );
                """,
                encoding="utf-8",
            )
            issues = analyze_migration_file(str(sql))
            by_text = [(item["severity"], item["statement"]) for item in issues]

            def has(sev: str, snippet: str) -> bool:
                return any(s == sev and snippet.lower() in stmt.lower() for s, stmt in by_text)

            self.assertTrue(has("CRITICAL", "DROP COLUMN"), by_text)
            self.assertTrue(has("CRITICAL", "DROP TABLE"), by_text)
            self.assertTrue(has("CRITICAL", "TRUNCATE TABLE"), by_text)
            self.assertTrue(has("HIGH", "RENAME COLUMN"), by_text)
            self.assertTrue(has("HIGH", "RENAME TO"), by_text)
            self.assertTrue(has("HIGH", "VACUUM FULL"), by_text)
            self.assertTrue(has("HIGH", "CREATE INDEX idx_orders_created_at"), by_text)
            self.assertTrue(has("HIGH", "ADD COLUMN region TEXT NOT NULL"), by_text)
            self.assertTrue(has("MEDIUM", "SET NOT NULL"), by_text)
            self.assertTrue(has("MEDIUM", "FOREIGN KEY (order_id)"), by_text)

            proc = self._run_cli(tmp)
            self.assertEqual(proc.returncode, 1)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["status"], "unsafe_migrations")
            self.assertEqual(payload["total_files_checked"], 1)
            self.assertEqual(payload["total_issues"], len(issues))

    def test_skips_down_migrations_and_noise_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mig_dir = Path(tmp) / "migrations"
            mig_dir.mkdir(parents=True)
            (mig_dir / "001_init.down.sql").write_text("DROP TABLE orders;\n", encoding="utf-8")
            (mig_dir / "down.sql").write_text("DROP TABLE orders;\n", encoding="utf-8")
            ng_dir = Path(tmp) / ".ngpowers" / "migrations"
            ng_dir.mkdir(parents=True)
            (ng_dir / "001_internal.up.sql").write_text("DROP TABLE internal;\n", encoding="utf-8")

            proc = self._run_cli(tmp)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["status"], "success")
            self.assertEqual(payload["total_files_checked"], 0)

    def test_detects_lock_table_alter_type_and_validated_constraints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mig_dir = Path(tmp) / "migrations"
            mig_dir.mkdir(parents=True)
            unsafe_sql = mig_dir / "003_locks.up.sql"
            unsafe_sql.write_text(
                """
                LOCK TABLE orders IN ACCESS EXCLUSIVE MODE;
                ALTER TABLE orders ALTER COLUMN amount TYPE NUMERIC(18, 4);
                ALTER TABLE orders ALTER COLUMN note SET DATA TYPE TEXT;
                ALTER TABLE orders ADD CONSTRAINT chk_positive CHECK (amount >= 0);
                ALTER TABLE orders ADD CONSTRAINT fk_orders_tenant FOREIGN KEY (tenant_id) REFERENCES tenants(id);
                """,
                encoding="utf-8",
            )
            issues = analyze_migration_file(str(unsafe_sql))
            by_text = [(item["severity"], item["statement"]) for item in issues]

            def has(sev: str, snippet: str) -> bool:
                return any(s == sev and snippet.lower() in stmt.lower() for s, stmt in by_text)

            self.assertTrue(has("CRITICAL", "LOCK TABLE"), by_text)
            self.assertTrue(has("HIGH", "amount TYPE NUMERIC"), by_text)
            self.assertTrue(has("HIGH", "note SET DATA TYPE TEXT"), by_text)
            self.assertTrue(has("MEDIUM", "chk_positive"), by_text)
            self.assertTrue(has("MEDIUM", "fk_orders_tenant"), by_text)

            safe_sql = mig_dir / "004_safe_constraints.up.sql"
            safe_sql.write_text(
                """
                CREATE INDEX CONCURRENTLY idx_orders_tenant_id ON orders (tenant_id);
                ALTER TABLE orders ADD CONSTRAINT chk_positive CHECK (amount >= 0) NOT VALID;
                ALTER TABLE orders ADD CONSTRAINT fk_orders_tenant FOREIGN KEY (tenant_id) REFERENCES tenants(id) NOT VALID;
                CREATE TYPE order_status AS ENUM ('pending', 'paid');
                """,
                encoding="utf-8",
            )
            self.assertEqual(analyze_migration_file(str(safe_sql)), [])

    def test_fail_on_empty_and_total_files_checked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc_default = self._run_cli(tmp, "--json")
            self.assertEqual(proc_default.returncode, 0, proc_default.stdout + proc_default.stderr)
            payload_default = json.loads(proc_default.stdout)
            self.assertEqual(payload_default["status"], "success")
            self.assertEqual(payload_default["total_files_checked"], 0)

            proc_strict = self._run_cli(tmp, "--fail-on-empty", "--json")
            self.assertEqual(proc_strict.returncode, 2, proc_strict.stdout + proc_strict.stderr)
            payload_strict = json.loads(proc_strict.stdout)
            self.assertEqual(payload_strict["status"], "no_migrations_found")
            self.assertEqual(payload_strict["total_files_checked"], 0)

    def test_detects_non_sql_orm_migrations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            alembic_dir = Path(tmp) / "alembic" / "versions"
            alembic_dir.mkdir(parents=True)
            (alembic_dir / "001_init.py").write_text("def upgrade(): pass\n", encoding="utf-8")
            (alembic_dir / "__init__.py").write_text("", encoding="utf-8")
            (alembic_dir / "env.py").write_text("", encoding="utf-8")

            ef_dir = Path(tmp) / "Migrations"
            ef_dir.mkdir(parents=True)
            (ef_dir / "20261201_Init.cs").write_text("class Init {}\n", encoding="utf-8")
            (ef_dir / "20261201_Init.Designer.cs").write_text("class Init {}\n", encoding="utf-8")
            (ef_dir / "AppModelSnapshot.cs").write_text("class Snap {}\n", encoding="utf-8")

            rails_dir = Path(tmp) / "db" / "migrate"
            rails_dir.mkdir(parents=True)
            (rails_dir / "20261201_create_orders.rb").write_text("class CreateOrders; end\n", encoding="utf-8")

            drizzle_dir = Path(tmp) / "drizzle"
            drizzle_dir.mkdir(parents=True)
            (drizzle_dir / "0001_init.ts").write_text("export const up = () => {};\n", encoding="utf-8")
            (drizzle_dir / "index.ts").write_text("", encoding="utf-8")

            proc_default = self._run_cli(tmp, "--json")
            self.assertEqual(proc_default.returncode, 0, proc_default.stdout + proc_default.stderr)
            payload_default = json.loads(proc_default.stdout)
            self.assertEqual(payload_default["total_files_checked"], 0)
            self.assertEqual(len(payload_default["non_sql_migrations"]), 4)
            self.assertTrue(payload_default["warnings"])

            proc_strict = self._run_cli(tmp, "--fail-on-empty", "--json")
            self.assertEqual(proc_strict.returncode, 2, proc_strict.stdout + proc_strict.stderr)
            payload_strict = json.loads(proc_strict.stdout)
            self.assertEqual(payload_strict["status"], "no_migrations_found")
            self.assertEqual(len(payload_strict["non_sql_migrations"]), 4)
            self.assertTrue(payload_strict["warnings"])

    def test_ignores_ddl_keywords_inside_string_literals_and_dollar_quotes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mig_dir = Path(tmp) / "migrations"
            mig_dir.mkdir(parents=True)
            sql = mig_dir / "005_literals.up.sql"
            sql.write_text(
                "\n".join([
                    "INSERT INTO docs (body) VALUES ('DROP TABLE fake; TRUNCATE TABLE fake;');",
                    "INSERT INTO docs (body) VALUES ($$TRUNCATE TABLE fake_dollar;$$);",
                    "INSERT INTO docs (body) VALUES ($tag$DROP COLUMN fake_tagged;$tag$);",
                    "SELECT '-- not a comment'; DROP TABLE real_target;",
                ]) + "\n",
                encoding="utf-8",
            )
            issues = analyze_migration_file(str(sql))
            self.assertEqual(len(issues), 1, issues)
            self.assertEqual(issues[0]["severity"], "CRITICAL")
            self.assertEqual(issues[0]["line"], 4)
            self.assertIn("DROP TABLE real_target", issues[0]["statement"])

    def test_dialect_aware_mysql_sqlite_clickhouse(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mig_dir = Path(tmp) / "migrations"
            mig_dir.mkdir(parents=True)

            mysql_clean = mig_dir / "010_mysql_clean.up.sql"
            mysql_clean.write_text(
                "CREATE TABLE t (id BIGINT AUTO_INCREMENT PRIMARY KEY, user_id BIGINT) ENGINE=InnoDB;\n"
                "CREATE INDEX idx_t_user ON t (user_id);\n",
                encoding="utf-8",
            )
            self.assertEqual(analyze_migration_file(str(mysql_clean)), [])
            self.assertEqual(analyze_migration_file(str(mysql_clean), dialect="mysql"), [])

            mysql_bad = mig_dir / "011_mysql_bad.up.sql"
            mysql_bad.write_text(
                "ALTER TABLE orders ADD COLUMN IF NOT EXISTS note VARCHAR(255);\n",
                encoding="utf-8",
            )
            mysql_issues = analyze_migration_file(str(mysql_bad), dialect="mysql")
            self.assertTrue(any(i["severity"] == "HIGH" and "ADD COLUMN IF NOT EXISTS" in i["statement"] for i in mysql_issues), mysql_issues)

            # Unified --dir flag works identically to positional target_dir
            proc_dir = self._run_cli("--dir", str(mig_dir), "--dialect", "mysql", "--json")
            self.assertEqual(proc_dir.returncode, 1, proc_dir.stdout + proc_dir.stderr)
            payload_dir = json.loads(proc_dir.stdout)
            self.assertEqual(payload_dir["status"], "unsafe_migrations")

            sqlite_clean = mig_dir / "012_sqlite_clean.up.sql"
            sqlite_clean.write_text(
                "PRAGMA foreign_keys = ON;\n"
                "CREATE INDEX idx_orders_user ON orders (user_id);\n",
                encoding="utf-8",
            )
            self.assertEqual(analyze_migration_file(str(sqlite_clean)), [])
            self.assertEqual(analyze_migration_file(str(sqlite_clean), dialect="sqlite"), [])

            ch_sql = mig_dir / "013_clickhouse.up.sql"
            ch_sql.write_text(
                "CREATE TABLE events (ts DateTime, tenant_id UInt64) ENGINE = MergeTree() ORDER BY (tenant_id, ts);\n"
                "CREATE INDEX idx_events_tenant ON events (tenant_id) TYPE set(0) GRANULARITY 1;\n"
                "ALTER TABLE events DELETE WHERE ts < now();\n",
                encoding="utf-8",
            )
            ch_issues = analyze_migration_file(str(ch_sql))
            self.assertFalse(any("CONCURRENTLY" in i["recommendation"] for i in ch_issues), ch_issues)
            self.assertTrue(any(i["severity"] == "MEDIUM" and "ALTER TABLE events DELETE" in i["statement"] for i in ch_issues), ch_issues)

            proc = self._run_cli(str(mig_dir), "--dialect", "mysql", "--json")
            self.assertEqual(proc.returncode, 1)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["dialect"], "mysql")

    def test_triage_db_telemetry_error_codes(self) -> None:
        from ngpowers.core.telemetry_remote import classify_error

        self.assertEqual(classify_error(error_code="db_migration_unsafe"), ("gate_failed", "db_migration_unsafe"))
        self.assertEqual(classify_error(error_code="db_migrations_empty"), ("validation_error", "db_migrations_empty"))
        self.assertEqual(classify_error(command="triage-db", exit_code=1), ("gate_failed", "db_migration_unsafe"))
        self.assertEqual(classify_error(command="triage-db", exit_code=2), ("cli_usage_error", "cli_usage_error"))

    def test_empty_dir_and_help_exit_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc_empty = self._run_cli(tmp)
            self.assertEqual(proc_empty.returncode, 0)
            self.assertEqual(json.loads(proc_empty.stdout)["status"], "success")
        proc_help = self._run_cli("--help")
        self.assertEqual(proc_help.returncode, 0)
        self.assertIn("ngpowers triage-db", proc_help.stdout)


if __name__ == "__main__":
    unittest.main()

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
                ALTER TABLE orders ALTER COLUMN status SET NOT NULL NOT VALID;
                """,
                encoding="utf-8",
            )
            self.assertEqual(analyze_migration_file(str(sql)), [])
            proc = self._run_cli(tmp)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["status"], "success")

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

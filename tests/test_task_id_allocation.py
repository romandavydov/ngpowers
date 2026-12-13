import concurrent.futures
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import diagnose_sdlc
import state_db


class TaskIdAllocationTests(unittest.TestCase):
    def _make_temp_project(self):
        tmp = tempfile.TemporaryDirectory(prefix="ngp_tid_")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (root / "docs" / "active").mkdir(parents=True, exist_ok=True)
        (root / "docs" / "epics").mkdir(parents=True, exist_ok=True)
        (root / "docs" / "archive").mkdir(parents=True, exist_ok=True)
        db = state_db.StateDB(str(root / ".ngpowers" / "state.db"))
        return root, db

    def test_get_next_task_id_scans_all_sources_and_ignores_unrelated_archive_files(self):
        root, db = self._make_temp_project()

        # 1. Unrelated logs/assets inside archive must NOT inflate next_number
        arch_dir = root / "docs" / "archive" / "2026" / "Q4" / "TASK-150_archived"
        arch_dir.mkdir(parents=True)
        (arch_dir / "subtask_20260401.log").write_text("log", encoding="utf-8")
        (arch_dir / "notes_task_9999.png").write_text("img", encoding="utf-8")
        (arch_dir / "TASK-152_extra.md").write_text("# Archived spec\n", encoding="utf-8")
        self.assertEqual(db.get_next_task_id()["next_task_id"], "TASK-153")

        # 2. Decomposed epic task spec (<epics>/<epic>/tasks/*.md)
        ep_dir = root / "docs" / "epics" / "ARCH-04_delta" / "tasks"
        ep_dir.mkdir(parents=True)
        (ep_dir / "TASK-160_spec.md").write_text("# TASK-160: Spec\n", encoding="utf-8")
        self.assertEqual(db.get_next_task_id()["next_task_id"], "TASK-161")

        # 3. Active folder + DB tasks/task_artifacts
        (root / "docs" / "active" / "TASK-170_active_slice").mkdir(parents=True)
        self.assertEqual(db.get_next_task_id()["next_task_id"], "TASK-171")

        db.init_task("TASK-180", "feat/TASK-180_db")
        self.assertEqual(db.get_next_task_id()["next_task_id"], "TASK-181")

        # 4. Removing/renaming epic spec without claiming leaves no zombie reservation
        (ep_dir / "TASK-160_spec.md").unlink()
        self.assertEqual(db.check_id_collisions()["collisions_count"], 0)

    def test_atomic_claim_block_allocation_and_concurrency_safety(self):
        root, db = self._make_temp_project()
        db_path = str(root / ".ngpowers" / "state.db")

        # Unclaimed call does not advance the sequence
        peek1 = db.get_next_task_id(count=3, claim=False)
        self.assertEqual(peek1["task_ids"], ["TASK-1", "TASK-2", "TASK-3"])
        self.assertFalse(peek1["claimed"])
        peek2 = db.get_next_task_id(count=1, claim=False)
        self.assertEqual(peek2["task_ids"], ["TASK-1"])

        # Claiming a block advances high-water mark atomically without polluting tasks table
        first_block = db.get_next_task_id(count=3, claim=True)
        self.assertTrue(first_block["claimed"])
        self.assertEqual(first_block["task_ids"], ["TASK-1", "TASK-2", "TASK-3"])
        self.assertEqual(db.get_next_task_id()["next_task_id"], "TASK-4")

        stats = db.get_analytics_stats()["sdlc_analytics"]
        self.assertEqual(stats["total_tasks"], 0)

        # Concurrent workers claiming blocks against the same SQLite DB must receive disjoint IDs
        def _worker(_idx):
            worker_db = state_db.StateDB(db_path)
            return worker_db.get_next_task_id(count=2, claim=True)["task_ids"]

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            batches = list(pool.map(_worker, range(6)))

        all_claimed = [tid for batch in batches for tid in batch]
        self.assertEqual(len(all_claimed), 12)
        self.assertEqual(len(set(all_claimed)), 12, f"Overlapping IDs claimed: {batches}")
        self.assertTrue(set(first_block["task_ids"]).isdisjoint(set(all_claimed)))

    def test_check_id_collisions_and_diagnose_sdlc_integration(self):
        root, db = self._make_temp_project()
        ep1 = root / "docs" / "epics" / "ARCH-01_alpha" / "tasks"
        ep2 = root / "docs" / "epics" / "ARCH-02_beta" / "tasks"
        ep1.mkdir(parents=True)
        ep2.mkdir(parents=True)

        # Normal activated subtask (exists once in epics and once in active) is NOT a collision
        (ep1 / "TASK-101_slice.md").write_text("# TASK-101: Slice\n", encoding="utf-8")
        (root / "docs" / "active" / "TASK-101_slice").mkdir(parents=True)
        clean_rep = db.check_id_collisions()
        self.assertEqual(clean_rep["status"], "success")
        self.assertEqual(clean_rep["collisions_count"], 0)

        diag_clean = diagnose_sdlc.SDLCDiagnosticEngine(project_root=str(root)).run_diagnostics()
        self.assertFalse(
            any(a.get("type") == "TASK_ID_COLLISION" for a in diag_clean["anomalies"]),
            diag_clean["anomalies"],
        )

        # Cross-epic duplicate + same-epic duplicate + active duplicate
        (ep2 / "TASK-101_dup.md").write_text("# TASK-101: Dup\n", encoding="utf-8")
        (ep1 / "TASK-102_a.md").write_text("# TASK-102: A\n", encoding="utf-8")
        (ep1 / "TASK-102_b.md").write_text("# TASK-102: B\n", encoding="utf-8")
        (root / "docs" / "active" / "TASK-101_copy").mkdir(parents=True)

        col_rep = db.check_id_collisions()
        self.assertEqual(col_rep["status"], "collision_detected")
        kinds = {(c["task_id"], c["kind"]) for c in col_rep["collisions"]}
        self.assertIn(("TASK-101", "epic_duplicate"), kinds)
        self.assertIn(("TASK-102", "epic_duplicate"), kinds)
        self.assertIn(("TASK-101", "active_duplicate"), kinds)

        diag_dirty = diagnose_sdlc.SDLCDiagnosticEngine(project_root=str(root)).run_diagnostics()
        col_anoms = [a for a in diag_dirty["anomalies"] if a.get("type") == "TASK_ID_COLLISION"]
        self.assertEqual(len(col_anoms), 3)
        self.assertTrue(all(a.get("severity") == "CRITICAL" for a in col_anoms))

    def test_cli_get_next_task_id_claim_and_check_id_collisions_exit_codes(self):
        root, _db = self._make_temp_project()
        env = {**os.environ, "FRAMEWORK_ROOT": str(ROOT), "PROJECT_ROOT": str(root)}

        proc_claim = subprocess.run(
            [
                sys.executable,
                str(ROOT / "scripts" / "state_db.py"),
                "--db",
                str(root / ".ngpowers" / "state.db"),
                "get-next-task-id",
                "--count",
                "2",
                "--claim",
            ],
            capture_output=True,
            text=True,
            cwd=str(root),
            env=env,
        )
        self.assertEqual(proc_claim.returncode, 0, proc_claim.stderr)
        payload = json.loads(proc_claim.stdout)
        self.assertEqual(payload["task_ids"], ["TASK-1", "TASK-2"])
        self.assertTrue(payload["claimed"])

        proc_clean = subprocess.run(
            [
                sys.executable,
                str(ROOT / "scripts" / "state_db.py"),
                "--db",
                str(root / ".ngpowers" / "state.db"),
                "check-id-collisions",
            ],
            capture_output=True,
            text=True,
            cwd=str(root),
            env=env,
        )
        self.assertEqual(proc_clean.returncode, 0, proc_clean.stderr)
        self.assertEqual(json.loads(proc_clean.stdout)["collisions_count"], 0)

        ep1 = root / "docs" / "epics" / "E1" / "tasks"
        ep2 = root / "docs" / "epics" / "E2" / "tasks"
        ep1.mkdir(parents=True)
        ep2.mkdir(parents=True)
        (ep1 / "TASK-5_one.md").write_text("# TASK-5: One\n", encoding="utf-8")
        (ep2 / "TASK-5_two.md").write_text("# TASK-5: Two\n", encoding="utf-8")

        proc_col = subprocess.run(
            [
                sys.executable,
                str(ROOT / "scripts" / "state_db.py"),
                "--db",
                str(root / ".ngpowers" / "state.db"),
                "check-id-collisions",
            ],
            capture_output=True,
            text=True,
            cwd=str(root),
            env=env,
        )
        self.assertEqual(proc_col.returncode, 1)
        self.assertEqual(json.loads(proc_col.stdout)["collisions_count"], 1)

    def test_check_id_collisions_archive_epic_collision(self):
        root, db = self._make_temp_project()
        ep_dir = root / "docs" / "epics" / "ARCH-05_ui" / "tasks"
        ep_dir.mkdir(parents=True)
        arch_q = root / "docs" / "archive" / "2026" / "Q4"
        arch_q.mkdir(parents=True)

        # 1. Same normalized slug across archive and epic -> archived copy of same task, NOT a collision
        (arch_q / "TASK-201_User-Auth").mkdir()
        (ep_dir / "TASK-201_user_auth.md").write_text("# TASK-201: User Auth\n", encoding="utf-8")
        clean_rep = db.check_id_collisions()
        self.assertEqual(clean_rep["collisions_count"], 0, clean_rep)

        # 2. Different normalized slug between archive and epic -> archive_epic_collision
        (arch_q / "TASK-202_legacy_billing").mkdir()
        (ep_dir / "TASK-202_new_checkout.md").write_text("# TASK-202: New Checkout\n", encoding="utf-8")
        col_rep = db.check_id_collisions()
        self.assertEqual(col_rep["status"], "collision_detected")
        self.assertEqual(col_rep["collisions_count"], 1)
        col = col_rep["collisions"][0]
        self.assertEqual(col["task_id"], "TASK-202")
        self.assertEqual(col["kind"], "archive_epic_collision")
        self.assertIn("docs/epics/ARCH-05_ui/tasks/TASK-202_new_checkout.md", col["locations"])
        self.assertIn("docs/archive/2026/Q4/TASK-202_legacy_billing", col["locations"])

        diag = diagnose_sdlc.SDLCDiagnosticEngine(project_root=str(root)).run_diagnostics()
        col_anoms = [a for a in diag["anomalies"] if a.get("type") == "TASK_ID_COLLISION"]
        self.assertEqual(len(col_anoms), 1)
        self.assertEqual(col_anoms[0]["details"]["kind"], "archive_epic_collision")


if __name__ == "__main__":
    unittest.main()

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
    def _make_temp_project(self, tracker_prefix=None):
        tmp = tempfile.TemporaryDirectory(prefix="ngp_tid_")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (root / "docs" / "active").mkdir(parents=True, exist_ok=True)
        (root / "docs" / "epics").mkdir(parents=True, exist_ok=True)
        (root / "docs" / "archive").mkdir(parents=True, exist_ok=True)
        if tracker_prefix:
            (root / ".ngpowers" / "config.yml").write_text(
                f"version: '2.0'\ngit:\n  tracker_prefix: {tracker_prefix}\n",
                encoding="utf-8",
            )
        db = state_db.StateDB(str(root / ".ngpowers" / "state.db"))
        return root, db

    def test_get_next_task_id_scans_all_sources_and_ignores_unrelated_archive_files(self):
        # Default ephemeral prefix is NGP
        root_def, db_def = self._make_temp_project()
        self.assertEqual(db_def.get_next_task_id()["next_task_id"], "NGP-1")

        # Legacy git.tracker_prefix in config.yml remains honored
        root, db = self._make_temp_project(tracker_prefix="TASK")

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
        self.assertEqual(peek1["task_ids"], ["NGP-1", "NGP-2", "NGP-3"])
        self.assertFalse(peek1["claimed"])
        peek2 = db.get_next_task_id(count=1, claim=False)
        self.assertEqual(peek2["task_ids"], ["NGP-1"])

        # Claiming a block advances high-water mark atomically without polluting tasks table
        first_block = db.get_next_task_id(count=3, claim=True)
        self.assertTrue(first_block["claimed"])
        self.assertEqual(first_block["task_ids"], ["NGP-1", "NGP-2", "NGP-3"])
        self.assertEqual(db.get_next_task_id()["next_task_id"], "NGP-4")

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
        root, db = self._make_temp_project(tracker_prefix="TASK")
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
        self.assertEqual(payload["task_ids"], ["NGP-1", "NGP-2"])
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
        (ep1 / "NGP-5_one.md").write_text("# NGP-5: One\n", encoding="utf-8")
        (ep2 / "NGP-5_two.md").write_text("# NGP-5: Two\n", encoding="utf-8")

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
        root, db = self._make_temp_project(tracker_prefix="TASK")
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

    def test_unified_work_items_flat_numbering_and_parallel_create_children_stress(self):
        root, db = self._make_temp_project()
        db_path = str(root / ".ngpowers" / "state.db")

        epic = db.create_item(item_type="epic", title="Unified Auth Overhaul", status="approved")
        self.assertEqual(epic["task_id"], "NGP-1")
        self.assertEqual(epic["item_type"], "epic")

        # Parallel 10-thread create_children across 10 separate epics AND same epic
        epics = [epic["task_id"]]
        for idx in range(9):
            ep = db.create_item(item_type="epic", title=f"Parallel Epic {idx + 2}", status="approved")
            epics.append(ep["task_id"])
        self.assertEqual(epics, [f"NGP-{i}" for i in range(1, 11)])

        def _decompose(ep_id):
            worker_db = state_db.StateDB(db_path)
            return worker_db.create_children(
                parent_id=ep_id,
                items=[
                    {"title": f"{ep_id} foundation", "wave": 0},
                    {"title": f"{ep_id} slice", "wave": 1, "depends_on": [0]},
                ],
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
            results = list(pool.map(_decompose, epics))

        all_child_ids = [it["task_id"] for res in results for it in res["items"]]
        self.assertEqual(len(all_child_ids), 20)
        self.assertEqual(len(set(all_child_ids)), 20, f"ID collision under concurrent create_children: {all_child_ids}")
        self.assertEqual(sorted(all_child_ids, key=lambda x: int(x.split("-")[1])), [f"NGP-{i}" for i in range(11, 31)])
        for res in results:
            self.assertEqual(len(res["relations"]), 1)
            self.assertEqual(res["items"][0]["status"], "planned")
            self.assertEqual(res["items"][0]["parent_id"], res["parent_id"])

        # Planned items must NOT pollute stats.total_tasks or SessionStart Active tasks
        stats = db.get_analytics_stats()["sdlc_analytics"]
        self.assertEqual(stats["total_tasks"], 0)
        self.assertEqual(stats["planned_items"], 30)
        self.assertEqual(stats["epics_count"], 10)

        import agy_hooks
        hook_res = agy_hooks._handle_session_start(str(root))
        sys_msg = hook_res["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("Active tasks: none", sys_msg)

        # Preflight must treat planned child items as pending (not completed, not active)
        sys.path.insert(0, str(ROOT / "skills" / "ngpowers-run" / "scripts"))
        import preflight_run
        statuses, _ = preflight_run.resolve_task_statuses([all_child_ids[0]], str(root), db_path=db_path)
        self.assertEqual(statuses[all_child_ids[0]]["state"], "pending")

        # Tree query returns children and dependency graph
        tree = db.get_item_tree("NGP-1")
        self.assertEqual(len(tree["root"]["children"]), 2)
        self.assertEqual(len(tree["root"]["children"][1]["depends_on"]), 1)

    def test_polyrepo_per_component_prefixes_and_romanum_folder_collision_regression(self):
        root, _ = self._make_temp_project()
        (root / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\n"
            "tracker:\n  mode: polyrepo_per_component\n  default_prefix: NGP\n"
            "components:\n"
            "  campus:\n    path: campus\n    tracker_prefix: CMP\n"
            "  legio:\n    path: legio\n    tracker_prefix: LEG\n",
            encoding="utf-8",
        )
        (root / "campus" / "docs" / "epics" / "CMP-501_port_grid" / "tasks").mkdir(parents=True)
        (root / "campus" / "docs" / "epics" / "CMP-501_port_grid" / "tasks" / "CMP-501-1_init.md").write_text("# CMP-501-1\n", encoding="utf-8")
        (root / "campus" / "docs" / "epics" / "EPIC-CMP-09_legacy" / "tasks").mkdir(parents=True)
        (root / "campus" / "docs" / "epics" / "EPIC-CMP-09_legacy" / "tasks" / "CMP-501_deploy_map.md").write_text("# CMP-501\n", encoding="utf-8")
        (root / "legio" / "docs" / "epics").mkdir(parents=True)

        db = state_db.StateDB(str(root / ".ngpowers" / "state.db"))
        # Cross-repo epic gets NGP-1, children get component prefixes CMP-502 and LEG-1
        epic = db.create_item(item_type="epic", title="Cross-repo port grid")
        self.assertEqual(epic["task_id"], "NGP-1")
        children = db.create_children(
            parent_id="NGP-1",
            items=[
                {"title": "Campus change", "service_id": "campus", "wave": 0},
                {"title": "Legio change", "service_id": "legio", "wave": 1, "depends_on": [0]},
            ],
        )
        self.assertEqual([c["task_id"] for c in children["items"]], ["CMP-502", "LEG-1"])

        # Multi-prefix check_id_collisions catches CMP-501 folder-vs-task collision
        col_rep = db.check_id_collisions()
        self.assertEqual(col_rep["status"], "collision_detected")
        cmp_cols = [c for c in col_rep["collisions"] if c["task_id"] == "CMP-501"]
        self.assertEqual(len(cmp_cols), 1, col_rep)
        self.assertEqual(cmp_cols[0]["kind"], "epic_duplicate")


if __name__ == "__main__":
    unittest.main()

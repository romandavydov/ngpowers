#!/usr/bin/env python3
"""
Unit tests for State Bridge & Task Lifecycle FSM synchronization with SQLite state.db.
"""

import os
import sys
import tempfile
import unittest
import sqlite3
import shutil

# Ensure scripts/ directory is in sys.path
_scripts_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "scripts"))
if _scripts_dir not in sys.path:
    sys.path.insert(0, _scripts_dir)

from task_lifecycle import TaskLifecycleFSM
from state_db import StateDB, resolve_db_path


class TestStateBridge(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.ngpowers_dir = os.path.join(self.temp_dir, ".ngpowers")
        os.makedirs(self.ngpowers_dir, exist_ok=True)
        self.db_path = os.path.join(self.ngpowers_dir, "state.db")
        self.db = StateDB(self.db_path)
        os.environ["PROJECT_ROOT"] = self.temp_dir

    def tearDown(self):
        self.db.close()
        if "PROJECT_ROOT" in os.environ:
            del os.environ["PROJECT_ROOT"]
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_artifact_dir_fallback(self):
        """Test that get_artifact_dir falls back gracefully to docs/active/<task_id>."""
        res = self.db.get_artifact_dir("TASK-FALLBACK-1")
        self.assertEqual(res.get("status"), "success")
        self.assertEqual(res.get("artifact_dir"), "docs/active/TASK-FALLBACK-1")

        # Second fetch should now be persisted in task_artifacts table
        row = self.db.run_query(
            "SELECT artifact_dir FROM task_artifacts WHERE task_id = ?;",
            ("TASK-FALLBACK-1",),
            fetch_all=False
        )
        self.assertIsNotNone(row)
        self.assertEqual(row[0], "docs/active/TASK-FALLBACK-1")

    def test_fsm_init_syncs_to_db(self):
        """Test that TaskLifecycleFSM.init_task registers task in SQLite state.db."""
        fsm = TaskLifecycleFSM(project_root=self.temp_dir)
        state_data = fsm.init_task("TASK-100", title="Test Auth Feature")

        self.assertEqual(state_data["current_state"], "DISCOVERY")

        # Check SQLite tasks record
        status = self.db.get_task_status("TASK-100")
        self.assertEqual(status.get("task_id"), "TASK-100")
        self.assertEqual(status.get("current_phase"), 0)
        self.assertEqual(status.get("status"), "active")

        # Check artifact_dir registration
        art = self.db.get_artifact_dir("TASK-100")
        self.assertIn("docs/active/TASK-100", art.get("artifact_dir"))

    def test_fsm_transitions_sync_phases_to_db(self):
        """Test that FSM state transitions update current_phase and status in state.db."""
        fsm = TaskLifecycleFSM(project_root=self.temp_dir)
        fsm.init_task("TASK-101", title="Payment Gateway")

        # 1. Transition to SPEC_DRAFTED -> Phase 1
        fsm.transition("TASK-101", "SPEC_DRAFTED")
        st1 = self.db.get_task_status("TASK-101")
        self.assertEqual(st1.get("current_phase"), 1)
        self.assertEqual(st1.get("status"), "active")

        # 2. Transition to DEV_TESTING -> Phase 3
        fsm.transition("TASK-101", "DEV_TESTING")
        st2 = self.db.get_task_status("TASK-101")
        self.assertEqual(st2.get("current_phase"), 3)
        self.assertEqual(st2.get("status"), "active")

        # 3. Transition to GATE_PASSED -> Phase 4
        fsm.transition("TASK-101", "GATE_PASSED")
        st3 = self.db.get_task_status("TASK-101")
        self.assertEqual(st3.get("current_phase"), 4)
        self.assertEqual(st3.get("status"), "active")

        # 4. Transition to CONSOLIDATED -> Phase 4, status 'completed'
        fsm.transition("TASK-101", "CONSOLIDATED")
        st4 = self.db.get_task_status("TASK-101")
        self.assertEqual(st4.get("current_phase"), 4)
        self.assertEqual(st4.get("status"), "completed")


if __name__ == "__main__":
    unittest.main()

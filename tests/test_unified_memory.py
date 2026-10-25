#!/usr/bin/env python3
import os
import sys
import shutil
import tempfile
import unittest

_test_dir = os.path.dirname(os.path.abspath(__file__))
_scripts_dir = os.path.abspath(os.path.join(_test_dir, "..", "scripts"))
if _scripts_dir not in sys.path:
    sys.path.insert(0, _scripts_dir)

from state_db import StateDB
from scratchpad_manager import ScratchpadManager


class TestUnifiedMemory(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.temp_dir, ".ngpowers", "state.db")
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        self.db = StateDB(self.db_path)
        self.db.init_task("TASK-999", "feature/test-task")

    def tearDown(self):
        self.db.close()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_state_db_episodic_memory(self):
        self.db.upsert_episodic_memory(
            task_id="TASK-999",
            objective="Test objective",
            facts=["Fact 1", "Fact 2"],
            hypotheses=["Hypo 1"],
            next_action="Run test suite"
        )

        mem = self.db.get_episodic_memory("TASK-999")
        self.assertEqual(mem["status"], "success")
        self.assertEqual(mem["objective"], "Test objective")
        self.assertEqual(mem["facts"], ["Fact 1", "Fact 2"])
        self.assertEqual(mem["hypotheses"], ["Hypo 1"])
        self.assertEqual(mem["next_action"], "Run test suite")

        # Verify unified context summary
        summary_res = self.db.get_unified_context_summary("TASK-999")
        self.assertEqual(summary_res["status"], "success")
        self.assertIn("TASK-999", summary_res["summary"])
        self.assertIn("Test objective", summary_res["summary"])
        self.assertIn("Fact 1", summary_res["summary"])

    def test_scratchpad_manager_syncs_to_db_and_memory_bank(self):
        mgr = ScratchpadManager(project_root=self.temp_dir)
        init_res = mgr.init_scratchpad("TASK-999", objective="Implement auth service")
        self.assertEqual(init_res["status"], "success")

        # Verify state.db received the record
        mem = self.db.get_episodic_memory("TASK-999")
        self.assertEqual(mem["objective"], "Implement auth service")

        # Verify activeContext.md was created in memory_bank
        mb_file = os.path.join(self.temp_dir, ".ngpowers", "memory_bank", "activeContext.md")
        self.assertTrue(os.path.isfile(mb_file))
        with open(mb_file, "r", encoding="utf-8") as f:
            content = f.read()
        self.assertIn("TASK-999", content)
        self.assertIn("Implement auth service", content)

        # Update scratchpad and verify sync
        up_res = mgr.update_scratchpad(
            "TASK-999",
            objective="Updated auth objective",
            add_verified_fact="JWT validation passes",
            next_action="Deploy to staging"
        )
        self.assertEqual(up_res["status"], "success")

        mem_updated = self.db.get_episodic_memory("TASK-999")
        self.assertEqual(mem_updated["objective"], "Updated auth objective")
        self.assertIn("JWT validation passes", mem_updated["facts"])


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""
Unit tests for Red-Green Verification Gate & Tautology Detection in SelfHealRunner.
"""

import os
import sys
import unittest
import tempfile
import shutil

# Ensure scripts directory is in sys.path
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from ngpowers.quality.self_heal_runner import SelfHealRunner
from ngpowers.core.state_db import StateDB, resolve_db_path


class TestRedGreenRunner(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="ngp_test_red_")
        self.runner = SelfHealRunner(project_root=self.temp_dir)
        
        # Setup mock .ngpowers and state.db
        self.ngp_dir = os.path.join(self.temp_dir, ".ngpowers")
        os.makedirs(self.ngp_dir, exist_ok=True)
        self.db_path = os.path.join(self.ngp_dir, "state.db")
        self.db = StateDB(self.db_path)
        self.db.init_task("TASK-TDD-1", "feat/TASK-TDD-1")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_red_phase_verified_when_test_fails(self):
        """A test that fails on assertion should be certified as RED VERIFIED."""
        failing_test = os.path.join(self.temp_dir, "test_failing.py")
        with open(failing_test, "w", encoding="utf-8") as f:
            f.write("""import unittest
class TestSample(unittest.TestCase):
    def test_must_fail(self):
        self.assertEqual(1 + 1, 3, "Intentional failure for red phase")
if __name__ == '__main__':
    unittest.main()
""")

        res = self.runner.run_targeted_test(
            target_path=failing_test,
            assert_red=True,
            task_id="TASK-TDD-1"
        )
        self.assertEqual(res.get("status"), "red_verified")
        self.assertTrue(res.get("red_verified"))
        self.assertIn("RED phase passed", res.get("self_heal_hint", ""))

        # Verify handoff logged in state.db
        handoffs = self.db.get_handoffs("TASK-TDD-1")
        self.assertTrue(any(h.get("action") == "red_phase_verified" and h.get("sender") == "ngpowers-qa" for h in handoffs))

    def test_tautology_error_when_test_passes_in_red_phase(self):
        """A test that unexpectedly passes before code implementation must trigger TAUTOLOGY_ALERT."""
        passing_test = os.path.join(self.temp_dir, "test_passing.py")
        with open(passing_test, "w", encoding="utf-8") as f:
            f.write("""import unittest
class TestSample(unittest.TestCase):
    def test_already_green(self):
        self.assertTrue(True)
if __name__ == '__main__':
    unittest.main()
""")

        res = self.runner.run_targeted_test(
            target_path=passing_test,
            assert_red=True,
            task_id="TASK-TDD-1"
        )
        self.assertEqual(res.get("status"), "tautology_error")
        self.assertFalse(res.get("red_verified"))
        self.assertIn("TAUTOLOGY ALERT", res.get("failure_summary", ""))


if __name__ == "__main__":
    unittest.main()

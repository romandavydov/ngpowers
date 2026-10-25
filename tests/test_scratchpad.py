#!/usr/bin/env python3
"""
Unit tests for scratchpad_manager.py (Episodic memory & context compaction).
"""

import os
import sys
import unittest
import tempfile
import shutil

_scripts_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "scripts"))
if _scripts_dir not in sys.path:
    sys.path.insert(0, _scripts_dir)

from scratchpad_manager import ScratchpadManager


class TestScratchpadManager(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="ngp_test_pad_")
        self.mgr = ScratchpadManager(project_root=self.temp_dir)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_init_and_get_scratchpad(self):
        res = self.mgr.init_scratchpad("TASK-SP-1", objective="Implement Auth Module")
        self.assertEqual(res.get("status"), "success")
        self.assertTrue(os.path.isfile(os.path.join(self.temp_dir, "docs", "active", "TASK-SP-1", "scratchpad.md")))

        fetched = self.mgr.get_scratchpad("TASK-SP-1")
        self.assertEqual(fetched.get("status"), "success")
        self.assertIn("Implement Auth Module", fetched["parsed"]["objective"])

    def test_update_and_compact_scratchpad(self):
        self.mgr.init_scratchpad("TASK-SP-2")

        # Add multiple verified facts
        for i in range(8):
            self.mgr.update_scratchpad(
                "TASK-SP-2",
                add_verified_fact=f"Verified Step {i+1}",
                add_hypothesis=f"Hypothesis {i+1}"
            )

        updated = self.mgr.get_scratchpad("TASK-SP-2")
        self.assertGreaterEqual(len(updated["parsed"]["verified_facts"]), 8)

        # Trigger compaction with max_items=4
        compacted = self.mgr.update_scratchpad("TASK-SP-2", compact=True, max_items=4)
        facts = compacted["parsed"]["verified_facts"]
        self.assertTrue(any("summarized" in f for f in facts))
        self.assertLessEqual(len(facts), 5)  # 1 summary line + 4 kept items


if __name__ == "__main__":
    unittest.main()

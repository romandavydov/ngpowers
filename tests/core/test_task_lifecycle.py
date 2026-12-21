#!/usr/bin/env python3
"""
Unit tests for TaskLifecycleFSM & Micro-ADR Manager.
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

from ngpowers.core.task_lifecycle import TaskLifecycleFSM


class TestTaskLifecycle(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.fsm = TaskLifecycleFSM(project_root=self.test_dir)

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_task_initialization_and_valid_transitions(self):
        task_id = "TASK-001"
        init_res = self.fsm.init_task(task_id, title="Implement Auth")
        self.assertEqual(init_res["current_state"], "DISCOVERY")

        # DISCOVERY -> SPEC_DRAFTED
        t1 = self.fsm.transition(task_id, "SPEC_DRAFTED", note="PRD and Delta SDD ready")
        self.assertEqual(t1["current_state"], "SPEC_DRAFTED")

        # SPEC_DRAFTED -> DEV_TESTING
        t2 = self.fsm.transition(task_id, "DEV_TESTING", note="Coder & QA started")
        self.assertEqual(t2["current_state"], "DEV_TESTING")

        # DEV_TESTING -> GATE_PASSED
        t3 = self.fsm.transition(task_id, "GATE_PASSED", note="All tests green and matrix passed")
        self.assertEqual(t3["current_state"], "GATE_PASSED")

        # GATE_PASSED -> CONSOLIDATED
        t4 = self.fsm.transition(task_id, "CONSOLIDATED", note="Worktree merged")
        self.assertEqual(t4["current_state"], "CONSOLIDATED")

        # Check transition history
        status = self.fsm.get_status(task_id)
        self.assertEqual(len(status["history"]), 5)

    def test_invalid_state_transition(self):
        task_id = "TASK-002"
        self.fsm.init_task(task_id)

        # Direct leap from DISCOVERY to CONSOLIDATED is forbidden
        with self.assertRaises(ValueError):
            self.fsm.transition(task_id, "CONSOLIDATED")

        # Unknown state is forbidden
        with self.assertRaises(ValueError):
            self.fsm.transition(task_id, "UNKNOWN_STATE")

    def test_record_and_archive_micro_adr(self):
        task_id = "TASK-003"
        self.fsm.init_task(task_id)

        adr_id = self.fsm.record_adr(
            task_id=task_id,
            title="Use Redis Hash for Session Storage",
            context="High concurrency session writes cause lock contention",
            decision="Store sessions as Redis Hashes with TTL",
            consequences="Eliminates race conditions, requires Redis 6+",
            service="auth-service",
            capability="session-auth"
        )
        self.assertTrue(adr_id.startswith("ADR-TASK-003-"))

        # Check decisions.md content
        decisions_path = os.path.join(self.test_dir, "docs", "active", task_id, "decisions.md")
        self.assertTrue(os.path.isfile(decisions_path))
        with open(decisions_path, "r", encoding="utf-8") as f:
            content = f.read()
        self.assertIn("Use Redis Hash for Session Storage", content)
        self.assertIn("auth-service", content)
        self.assertIn("session-auth", content)

        # Archive ADR to docs/adr/
        archived_path = self.fsm.archive_adrs(task_id)
        self.assertIsNotNone(archived_path)
        self.assertTrue(os.path.isfile(archived_path))
        self.assertTrue(archived_path.endswith("TASK-003_decisions.md"))

    def test_init_task_preserves_existing_state(self):
        task_id = "TASK-004"
        self.fsm.init_task(task_id, title="Initial Title")
        self.fsm.transition(task_id, "SPEC_DRAFTED", note="Spec approved")

        # Calling init_task again (e.g. during worktree spawn) must preserve SPEC_DRAFTED
        preserved = self.fsm.init_task(task_id, title="Updated Title", preserve_existing=True)
        self.assertEqual(preserved["current_state"], "SPEC_DRAFTED")
        self.assertEqual(len(preserved["history"]), 2)


if __name__ == "__main__":
    unittest.main()

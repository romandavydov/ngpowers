import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "skills" / "ngpowers-skill-creator" / "scripts"))

import learn_context
import quick_validate
from state_db import StateDB


class TestLearnContext(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.project_root = self.tmp_dir.name
        self.db_path = os.path.join(self.project_root, ".ngpowers", "state.db")

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_no_db_returns_graceful_status(self):
        res = learn_context.collect_learn_context(project_root=self.project_root)
        self.assertEqual(res["status"], "no_db")
        self.assertFalse(res["recommend_learn"])
        self.assertIsNone(res["task"])

    def test_empty_db_returns_no_task(self):
        StateDB(self.db_path)
        res = learn_context.collect_learn_context(project_root=self.project_root)
        self.assertEqual(res["status"], "no_task")
        self.assertFalse(res["recommend_learn"])

    def test_clean_task_does_not_recommend_learn(self):
        db = StateDB(self.db_path)
        db.init_task("TASK-CLEAN", "feat/clean")
        db.run_query(
            """
            INSERT INTO episodic_memory (task_id, objective, facts, hypotheses, next_action)
            VALUES (?, ?, ?, ?, ?);
            """,
            (
                "TASK-CLEAN",
                "Simple feature",
                json.dumps(["Done"]),
                json.dumps(["Awaiting implementation discovery."]),
                "Finish",
            ),
            commit=True,
        )

        res = learn_context.collect_learn_context(task_id="TASK-CLEAN", project_root=self.project_root)
        self.assertEqual(res["status"], "ok")
        self.assertFalse(res["recommend_learn"])
        self.assertEqual(res["signals"], [])

    def test_task_with_retries_defects_and_hypotheses_recommends_learn(self):
        db = StateDB(self.db_path)
        db.init_task("TASK-42", "feat/retry-bug")
        db.run_query(
            "INSERT INTO phase_attempts (task_id, phase, attempt_count, last_error) VALUES (?, ?, ?, ?);",
            ("TASK-42", 3, 3, "AssertionError: missing timezone"),
            commit=True,
        )
        db.run_query(
            "INSERT INTO defects (task_id, file_path, line_number, description, status) VALUES (?, ?, ?, ?, ?);",
            ("TASK-42", "pkg/timeutil.py", 44, "Naive datetime comparison failed in UTC", "resolved"),
            commit=True,
        )
        db.run_query(
            "INSERT INTO vulnerabilities (task_id, severity, file_path, line_number, description, status) VALUES (?, ?, ?, ?, ?, ?);",
            ("TASK-42", "high", "pkg/auth.py", 12, "Missing token expiry check", "mitigated"),
            commit=True,
        )
        db.run_query(
            "INSERT INTO policy_violations (policy_id, task_id, stage, severity, resolution_fork, details) VALUES (?, ?, ?, ?, ?, ?);",
            ("POL-QUAL-001", "TASK-42", "verify", "medium", "fixed", "Coverage below threshold"),
            commit=True,
        )
        db.run_query(
            """
            INSERT INTO episodic_memory (task_id, objective, facts, hypotheses, next_action)
            VALUES (?, ?, ?, ?, ?);
            """,
            (
                "TASK-42",
                "Fix timezone bug",
                json.dumps(["UTC enforced"]),
                json.dumps(["Tried patching parser", "Switched to aware datetime"]),
                "Archive",
            ),
            commit=True,
        )

        # Auto-resolve latest task when task_id is omitted
        res = learn_context.collect_learn_context(project_root=self.project_root)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["task"]["task_id"], "TASK-42")
        self.assertTrue(res["recommend_learn"])

        kinds = {s["kind"] for s in res["signals"]}
        self.assertEqual(
            kinds,
            {
                "repeated_phase_attempts",
                "defects_recorded",
                "vulnerabilities_recorded",
                "policy_violations_recorded",
                "multiple_hypotheses_explored",
            },
        )

        md = learn_context.format_markdown(res)
        self.assertIn("TASK-42", md)
        self.assertIn("repeated_phase_attempts", md)
        self.assertIn("Naive datetime comparison", md)

    def test_instruction_budget_detection(self):
        agents_md = Path(self.project_root) / "AGENTS.md"
        agents_md.write_text("\n".join(f"line {i}" for i in range(175)) + "\n", encoding="utf-8")
        gemini_md = Path(self.project_root) / "GEMINI.md"
        gemini_md.write_text("# Small rule\n", encoding="utf-8")

        res = learn_context.collect_learn_context(project_root=self.project_root)
        by_path = {b["path"]: b for b in res["instruction_budgets"]}
        self.assertTrue(by_path["AGENTS.md"]["near_budget"])
        self.assertEqual(by_path["AGENTS.md"]["lines"], 175)
        self.assertFalse(by_path["GEMINI.md"]["near_budget"])
        self.assertEqual(by_path["GEMINI.md"]["lines"], 1)

    def test_ngpowers_learn_skill_validates(self):
        valid, msg = quick_validate.validate_skill(str(ROOT / "skills" / "ngpowers-learn"))
        self.assertTrue(valid, f"ngpowers-learn failed quick_validate: {msg}")


if __name__ == "__main__":
    unittest.main()

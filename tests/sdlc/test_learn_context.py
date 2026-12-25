import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from ngpowers.sdlc import learn_context
from ngpowers.skills_tools import quick_validate
from ngpowers.core.state_db import StateDB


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
        valid, msg = quick_validate.validate_skill(str(ROOT / "skills" / "ngpowers-learn"), strict=True)
        self.assertTrue(valid, f"ngpowers-learn failed strict quick_validate: {msg}")
        valid_creator, msg_creator = quick_validate.validate_skill(
            str(ROOT / "skills" / "ngpowers-skill-creator"), strict=True
        )
        self.assertTrue(valid_creator, f"ngpowers-skill-creator failed strict quick_validate: {msg_creator}")

    def test_budget_candidates_include_cursor_rules_and_lessons(self):
        cursor_rule = Path(self.project_root) / ".cursor" / "rules" / "ngpowers.mdc"
        cursor_rule.parent.mkdir(parents=True, exist_ok=True)
        cursor_rule.write_text("\n".join(f"rule {i}" for i in range(165)) + "\n", encoding="utf-8")

        lessons_md = Path(self.project_root) / ".ngpowers" / "memory_bank" / "lessons.md"
        lessons_md.parent.mkdir(parents=True, exist_ok=True)
        lessons_md.write_text("\n".join(f"lesson {i}" for i in range(170)) + "\n", encoding="utf-8")

        agents_rule = Path(self.project_root) / ".agents" / "rules" / "custom.md"
        agents_rule.parent.mkdir(parents=True, exist_ok=True)
        agents_rule.write_text("\n".join(f"scoped {i}" for i in range(162)) + "\n", encoding="utf-8")

        res = learn_context.collect_learn_context(project_root=self.project_root)
        by_path = {b["path"]: b for b in res["instruction_budgets"]}
        self.assertIn(".cursor/rules/ngpowers.mdc", by_path)
        self.assertTrue(by_path[".cursor/rules/ngpowers.mdc"]["near_budget"])
        self.assertIn(".ngpowers/memory_bank/lessons.md", by_path)
        self.assertTrue(by_path[".ngpowers/memory_bank/lessons.md"]["near_budget"])
        self.assertIn(".agents/rules/custom.md", by_path)
        self.assertTrue(by_path[".agents/rules/custom.md"]["near_budget"])

    def test_format_markdown_includes_stale_memory_entries(self):
        learn_context.record_lesson(
            title="Legacy Cache Rule",
            content="Check TTL on Redis keys.",
            scope="repo",
            last_verified="2020-01-01",
            project_root=self.project_root,
        )
        res = learn_context.collect_learn_context(project_root=self.project_root, stale_days=30)
        self.assertEqual(len(res["stale_memory_entries"]), 1)
        md = learn_context.format_markdown(res)
        self.assertIn("## Stale Memory Entries", md)
        self.assertIn("Legacy Cache Rule", md)
        self.assertIn("2020-01-01", md)

    def test_local_roi_spans_and_zero_pii(self):
        # Uninitialized temp dir must not gain .ngpowers/ when collecting context
        uninit_dir = Path(self.project_root) / "uninit"
        uninit_dir.mkdir()
        res_uninit = learn_context.collect_learn_context(project_root=str(uninit_dir))
        self.assertEqual(res_uninit["status"], "no_db")
        self.assertFalse((uninit_dir / ".ngpowers").exists())

        # Initialized project emits local ROI spans without PII or raw strings
        db = StateDB(self.db_path)
        secret_task = "TASK-SECRET-999"
        secret_err = "SECRET_ERR_PAYLOAD_sk-123456"
        secret_title = "SECRET_LESSON_TITLE_XYZ"
        secret_body = "SECRET_LESSON_BODY_TOKEN"
        db.init_task(secret_task, "feat/secret")
        db.run_query(
            "INSERT INTO phase_attempts (task_id, phase, attempt_count, last_error) VALUES (?, ?, ?, ?);",
            (secret_task, 3, 2, secret_err),
            commit=True,
        )
        (Path(self.project_root) / "AGENTS.md").write_text("line\n" * 40, encoding="utf-8")

        with mock.patch.dict(os.environ, {"NGPOWERS_LOCAL_TELEMETRY": "1"}):
            learn_context.record_lesson(
                title=secret_title,
                content=secret_body,
                scope="skill",
                project_root=self.project_root,
            )
            res = learn_context.collect_learn_context(task_id=secret_task, project_root=self.project_root)
        self.assertEqual(res["status"], "ok")

        tel_path = Path(self.project_root) / ".ngpowers" / "telemetry.jsonl"
        self.assertTrue(tel_path.is_file())
        raw_log = tel_path.read_text(encoding="utf-8")
        spans = [json.loads(line) for line in raw_log.splitlines() if line.strip()]
        by_name = {s["name"]: s for s in spans}
        self.assertIn("learn_context.collect", by_name)
        self.assertIn("learn_context.record_lesson", by_name)

        collect_attrs = by_name["learn_context.collect"]["attributes"]
        self.assertIsInstance(by_name["learn_context.collect"]["duration_ms"], int)
        self.assertIn("raw_tokens_estimated", collect_attrs)
        self.assertIn("tokens_saved", collect_attrs)
        self.assertGreaterEqual(collect_attrs["raw_tokens_estimated"], collect_attrs["tokens_saved"])

        for leak in (secret_task, secret_err, secret_title, secret_body):
            self.assertNotIn(leak, raw_log)

    def test_main_fail_closed_validation_error_emits_schema_v1_event(self):
        from ngpowers.core.telemetry_remote import (
            build_batch_payload,
            get_or_create_install_id,
            read_queued_events,
        )
        from tests.telemetry.test_ssot_contract import validate_batch_against_schema_v1

        cache_dir = Path(self.project_root) / "cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        (Path(self.project_root) / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (Path(self.project_root) / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\ntelemetry:\n  enabled: true\n  remote_enabled: true\n",
            encoding="utf-8",
        )
        StateDB(self.db_path)

        env_patch = {
            "NGPOWERS_CACHE_DIR": str(cache_dir),
            "CI": "0",
            "DO_NOT_TRACK": "0",
            "NGPOWERS_DISABLE_TELEMETRY": "0",
            "NGPOWERS_OFFLINE": "0",
            "NGPOWERS_TELEMETRY": "1",
            "NGPOWERS_REMOTE_TELEMETRY": "1",
            "NGPOWERS_MIRROR": "auto",
            "GITHUB_ACTIONS": "",
            "GITLAB_CI": "",
            "JENKINS_URL": "",
            "BUILDKITE": "",
            "TF_BUILD": "",
        }
        with (
            mock.patch.dict(os.environ, env_patch, clear=False),
            mock.patch("ngpowers.core.telemetry_remote.spawn_detached_worker", return_value=False),
        ):
            buf1 = io.StringIO()
            with mock.patch.object(
                sys,
                "argv",
                ["ngpowers learn-context", "--task", "../bad", "--dir", self.project_root, "--json"],
            ), redirect_stdout(buf1):
                rc1 = learn_context.main()
            self.assertEqual(rc1, 1)
            payload1 = json.loads(buf1.getvalue())
            self.assertEqual(payload1["status"], "error")
            self.assertEqual(payload1["error_code"], "validation_failed")

            buf2 = io.StringIO()
            with mock.patch.object(
                sys,
                "argv",
                [
                    "ngpowers learn-context",
                    "--record-title", "Bad Date",
                    "--record-body", "Body",
                    "--last-verified", "not-a-date",
                    "--dir", self.project_root,
                    "--json",
                ],
            ), redirect_stdout(buf2):
                rc2 = learn_context.main()
            self.assertEqual(rc2, 1)
            payload2 = json.loads(buf2.getvalue())
            self.assertEqual(payload2["error_code"], "validation_failed")

        events = read_queued_events(cache_dir=str(cache_dir), limit=20)
        self.assertGreaterEqual(len(events), 2)
        batch = build_batch_payload(events, get_or_create_install_id(cache_dir=str(cache_dir)))
        ok, reason = validate_batch_against_schema_v1(batch)
        self.assertTrue(ok, f"Queued telemetry failed schema v1: {reason}")
        self.assertTrue(
            all(
                e.get("command") == "learn-context"
                and e.get("error_category") == "validation_error"
                and e.get("error_code") == "validation_failed"
                for e in events
            )
        )


if __name__ == "__main__":
    unittest.main()

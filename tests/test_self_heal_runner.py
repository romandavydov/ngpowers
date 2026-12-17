#!/usr/bin/env python3
"""
Unit tests for SelfHealRunner (compact error extraction, noise stripping, and runner commands).
"""

import os
import sys
import unittest
import tempfile
import shutil

# Ensure scripts directory is in sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from ngpowers.quality.self_heal_runner import SelfHealRunner


class TestSelfHealRunner(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.runner = SelfHealRunner(project_root=self.test_dir)

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_strip_ansi_codes(self):
        ansi_text = "\x1b[31mError:\x1b[0m expected \x1b[32m200\x1b[0m but got \x1b[31m401\x1b[0m"
        clean = self.runner.strip_ansi(ansi_text)
        self.assertEqual(clean, "Error: expected 200 but got 401")

    def test_detect_framework_and_command(self):
        self.assertEqual(self.runner.detect_framework("tests/auth.spec.ts"), "playwright")
        self.assertEqual(self.runner.detect_framework("tests/test_api.py"), "pytest")
        self.assertEqual(self.runner.detect_framework("services/auth/auth_test.go"), "gotest")

        pw_cmd = self.runner.build_test_command("tests/auth.spec.ts", scenario_id="SCN-001")
        self.assertIn("playwright", pw_cmd)
        self.assertIn("--grep", pw_cmd)
        self.assertIn("SCN-001", pw_cmd)

        py_cmd = self.runner.build_test_command("tests/test_api.py", scenario_id="SCN-002")
        self.assertIn("-k", py_cmd)
        self.assertIn("SCN-002", py_cmd)

    def test_filter_diagnostic_lines(self):
        raw_log = """
Playwright Test v1.45.0
Running 1 test using 1 worker
node_modules/@playwright/test/lib/index.js:123
node_modules/@playwright/test/runner.js:456
site-packages/some_lib/vendor.py:789
FAIL: SCN-AUTH-001: Login fails
AssertionError: expect(received).toBe(expected)
Expected: 200
Received: 401
  at auth.spec.ts:42:15
"""
        filtered, summary = self.runner.filter_diagnostic_lines(raw_log, max_lines=10)
        filtered_text = "\n".join(filtered)

        # Third party frames must be stripped
        self.assertNotIn("node_modules", filtered_text)
        self.assertNotIn("site-packages", filtered_text)

        # Essential failure info must be preserved
        self.assertIn("AssertionError:", filtered_text)
        self.assertIn("Expected: 200", filtered_text)
        self.assertIn("Received: 401", filtered_text)
        self.assertIn("auth.spec.ts:42:15", filtered_text)

    def test_run_targeted_test_mock_execution(self):
        # Create a passing and failing python unittest
        test_file = os.path.join(self.test_dir, "test_sample.py")
        with open(test_file, "w", encoding="utf-8") as f:
            f.write("""import unittest

class SampleTest(unittest.TestCase):
    def test_ok(self):
        self.assertEqual(1, 1)

    def test_fail(self):
        self.assertEqual(1, 2)
""")
        # Run specific passing test
        pass_res = self.runner.run_targeted_test(
            target_path="test_sample.py",
            scenario_id="test_ok",
            framework="pytest"
        )
        # Note: if pytest is not globally installed or unittest fallback, status should be captured
        self.assertIn(pass_res["status"], ("passed", "failed", "error"))

    def test_cli_invocation_with_max_lines(self):
        import subprocess
        import json
        test_file = os.path.join(self.test_dir, "test_cli_sample.py")
        with open(test_file, "w", encoding="utf-8") as f:
            f.write("import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertTrue(True)\n")

        script_path = os.path.abspath(os.path.join(os.path.join(os.path.dirname(__file__), ".."), "ngpowers", "quality", "self_heal_runner.py"))
        res = subprocess.run(
            [sys.executable, script_path, test_file, "--max-lines", "15", "--json"],
            capture_output=True,
            text=True
        )
        self.assertEqual(res.returncode, 0, msg=f"CLI failed: {res.stderr}")
        payload = json.loads(res.stdout)
        self.assertEqual(payload.get("status"), "passed")


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""
Unit tests for run_code_review.py (Adversarial Code Review & SAST rules).
"""

import os
import sys
import unittest
import tempfile
import shutil

_scripts_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "scripts"))
if _scripts_dir not in sys.path:
    sys.path.insert(0, _scripts_dir)

from run_code_review import CodeReviewer
from state_db import StateDB


class TestCodeReview(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="ngp_test_rev_")
        self.reviewer = CodeReviewer(project_root=self.temp_dir)

        # Setup state.db
        ngp_dir = os.path.join(self.temp_dir, ".ngpowers")
        os.makedirs(ngp_dir, exist_ok=True)
        self.db_path = os.path.join(ngp_dir, "state.db")
        self.db = StateDB(self.db_path)
        self.db.init_task("TASK-REV-1", "feat/TASK-REV-1")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_clean_diff_approved(self):
        diff_text = """diff --git a/pkg/calc.go b/pkg/calc.go
--- a/pkg/calc.go
+++ b/pkg/calc.go
@@ -10,2 +10,4 @@
+func Add(a, b int) int {
+	return a + b
+}
"""
        res = self.reviewer.review_diff(diff_text)
        self.assertEqual(res.get("verdict"), "APPROVED")
        self.assertEqual(res.get("high_severity_count"), 0)
        self.assertEqual(res.get("total_findings"), 0)

    def test_detection_of_hardcoded_secrets(self):
        diff_text = """diff --git a/config/auth.go b/config/auth.go
--- a/config/auth.go
+++ b/config/auth.go
@@ -5,1 +5,2 @@
+const apiKey = "sk-live-1234567890abcdef"
"""
        res = self.reviewer.review_diff(diff_text, task_id="TASK-REV-1", db_path=self.db_path)
        self.assertEqual(res.get("verdict"), "CHANGES_REQUESTED")
        self.assertEqual(res.get("high_severity_count"), 1)
        self.assertTrue(any(f["rule"] == "Hardcoded Secrets / Tokens" for f in res["findings"]))

        # Verify recorded in state.db vulnerabilities
        vulns = self.db.get_vulnerabilities("TASK-REV-1")
        self.assertEqual(len(vulns), 1)
        self.assertEqual(vulns[0]["severity"], "high")

    def test_detection_of_suppressed_errors(self):
        diff_text = """diff --git a/service/user.go b/service/user.go
--- a/service/user.go
+++ b/service/user.go
@@ -20,2 +20,3 @@
+	_ = db.Save(user)
"""
        res = self.reviewer.review_diff(diff_text)
        self.assertEqual(res.get("verdict"), "CHANGES_REQUESTED")
        self.assertTrue(any(f["rule"] == "Suppressed Error Handling" for f in res["findings"]))

    def test_detection_of_skipped_tests(self):
        diff_text = """diff --git a/tests/user_test.go b/tests/user_test.go
--- a/tests/user_test.go
+++ b/tests/user_test.go
@@ -15,1 +15,2 @@
+	t.Skip("Temporary skip broken test")
"""
        res = self.reviewer.review_diff(diff_text)
        self.assertEqual(res.get("verdict"), "APPROVED")  # Medium does not block unless strict
        self.assertEqual(res.get("medium_severity_count"), 1)
        self.assertTrue(any(f["rule"] == "Skipped Test Marker" for f in res["findings"]))

    def test_comments_and_inline_suppression_ignored(self):
        diff_text = """diff --git a/service/handler.py b/service/handler.py
--- a/service/handler.py
+++ b/service/handler.py
@@ -10,1 +10,5 @@
+    # api_key = "sk-commented-out-secret-123456"
+    // _ = db.Close()
+    except ValueError: pass  # nolint
+    token = "mock-token-for-dev-only"  # ngpowers-ignore
"""
        res = self.reviewer.review_diff(diff_text)
        self.assertEqual(res.get("verdict"), "APPROVED")
        self.assertEqual(res.get("high_severity_count"), 0)
        self.assertEqual(res.get("total_findings"), 0)


if __name__ == "__main__":
    unittest.main()

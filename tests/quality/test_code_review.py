#!/usr/bin/env python3
# ngpowers: skip-scanner-rules
"""
Unit tests for run_code_review.py (Adversarial Code Review & SAST rules).
"""

import json
import io
import os
import subprocess
import sys
import unittest
import tempfile
import shutil
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from ngpowers.quality.run_code_review import CodeReviewer, main as code_review_main, run_code_review
from ngpowers.core.state_db import StateDB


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

    def test_line_numbers_accurate_after_context_and_deleted_lines(self):
        diff_text = """diff --git a/web/js/modules/handler.js b/web/js/modules/handler.js
--- a/web/js/modules/handler.js
+++ b/web/js/modules/handler.js
@@ -100,8 +100,8 @@ function run() {
 const first = 1;
 const second = 2;
-const removed = 3;
-const alsoRemoved = 4;
 const third = 5;
+try { risky(); } catch (_) {}
 const fourth = 6;
diff --git a/crates/core/src/engine.rs b/crates/core/src/engine.rs
--- a/crates/core/src/engine.rs
+++ b/crates/core/src/engine.rs
@@ -200,4 +200,5 @@ fn tick() {
     let a = 1;
     let b = 2;
+    todo!("finish tick");
     let c = 3;
"""
        res = self.reviewer.review_diff(diff_text)
        self.assertEqual(res.get("verdict"), "CHANGES_REQUESTED")
        self.assertEqual(res.get("total_findings"), 2)
        by_file = {f["file"]: f for f in res["findings"]}
        self.assertEqual(by_file["web/js/modules/handler.js"]["line"], 103)
        self.assertEqual(by_file["crates/core/src/engine.rs"]["line"], 202)

    def test_skips_auto_generated_bundles_while_scanning_source_modules(self):
        # Simulate Myers-realigned legacy catch (_) {} inside generated bundles & dist/,
        # while a real source module in web/js/modules/ must still be flagged.
        bundle_diff = """diff --git a/web/js/dashboard.js b/web/js/dashboard.js
--- a/web/js/dashboard.js
+++ b/web/js/dashboard.js
@@ -14800,3 +14650,4 @@
 // unchanged legacy block realigned by Myers diff
+try { legacyA(); } catch (_) {}
diff --git a/web/css/app.css b/web/css/app.css
--- a/web/css/app.css
+++ b/web/css/app.css
@@ -10,1 +10,2 @@
+.x { --token: api_key="not-a-secret-bundle-artifact-123"; }
diff --git a/dist/vendor.min.js b/dist/vendor.min.js
--- a/dist/vendor.min.js
+++ b/dist/vendor.min.js
@@ -1,1 +1,2 @@
+try { min(); } catch (_) {}
"""
        res_bundle = self.reviewer.review_diff(bundle_diff)
        self.assertEqual(res_bundle.get("verdict"), "APPROVED")
        self.assertEqual(res_bundle.get("total_findings"), 0)

        # Arbitrary path with on-disk auto-generated header must also be skipped even for deep hunks
        gen_rel = os.path.join("web", "js", "custom_generated.js")
        gen_abs = os.path.join(self.temp_dir, gen_rel)
        os.makedirs(os.path.dirname(gen_abs), exist_ok=True)
        with open(gen_abs, "w", encoding="utf-8") as f:
            f.write("// AUTO-GENERATED FILE - DO NOT EDIT DIRECTLY.\nexport const x = 1;\n")

        disk_header_diff = """diff --git a/web/js/custom_generated.js b/web/js/custom_generated.js
--- a/web/js/custom_generated.js
+++ b/web/js/custom_generated.js
@@ -500,2 +500,3 @@
 const ok = true;
+try { generatedCode(); } catch (_) {}
"""
        res_disk_hdr = self.reviewer.review_diff(disk_header_diff)
        self.assertEqual(res_disk_hdr.get("verdict"), "APPROVED")
        self.assertEqual(res_disk_hdr.get("total_findings"), 0)

        # In-diff /* AUTO-GENERATED FILE banner (without file on disk) must be skipped
        inline_hdr_diff = """diff --git a/web/js/generated_inline.js b/web/js/generated_inline.js
--- /dev/null
+++ b/web/js/generated_inline.js
@@ -0,0 +1,3 @@
+/* AUTO-GENERATED FILE - DO NOT EDIT DIRECTLY. */
+try { generatedInline(); } catch (_) {}
"""
        res_inline_hdr = self.reviewer.review_diff(inline_hdr_diff)
        self.assertEqual(res_inline_hdr.get("verdict"), "APPROVED")
        self.assertEqual(res_inline_hdr.get("total_findings"), 0)

        # Source modules under web/js/modules/*.js must still be scanned
        source_module_diff = """diff --git a/web/js/modules/22_indicators_xray_lab.js b/web/js/modules/22_indicators_xray_lab.js
--- a/web/js/modules/22_indicators_xray_lab.js
+++ b/web/js/modules/22_indicators_xray_lab.js
@@ -40,2 +40,3 @@
 const chart = initChart();
+try { renderXray(); } catch (_) {}
"""
        res_src = self.reviewer.review_diff(source_module_diff)
        self.assertEqual(res_src.get("verdict"), "CHANGES_REQUESTED")
        self.assertEqual(res_src.get("high_severity_count"), 1)
        self.assertEqual(res_src["findings"][0]["file"], "web/js/modules/22_indicators_xray_lab.js")
        self.assertEqual(res_src["findings"][0]["line"], 41)

    def test_skips_rust_plural_tests_rs_hunk_without_cfg_test_header(self):
        diff_text = """diff --git a/crates/auth-lab/src/queue_rbac_tests.rs b/crates/auth-lab/src/queue_rbac_tests.rs
--- a/crates/auth-lab/src/queue_rbac_tests.rs
+++ b/crates/auth-lab/src/queue_rbac_tests.rs
@@ -2265,2 +2265,5 @@
+    let jwt_secret = "test_only_signing_key_12345";
+    let _client = reqwest::Client::builder().danger_accept_invalid_certs(true);
+    todo!("negative test fixture");
"""
        res = self.reviewer.review_diff(diff_text)
        self.assertEqual(res.get("verdict"), "APPROVED")
        self.assertEqual(res.get("high_severity_count"), 0)
        self.assertEqual(res.get("total_findings"), 0)

    def test_skip_scanner_rules_directive_suppresses_test_marker_only_when_present(self):
        with_directive_diff = """diff --git a/tests/test_sample_fixture.py b/tests/test_sample_fixture.py
--- a/tests/test_sample_fixture.py
+++ b/tests/test_sample_fixture.py
@@ -1,3 +1,5 @@
+# ngpowers: skip-scanner-rules
+def test_checks_skip_syntax():
+    sample = "@unittest.skip('expected')"
"""
        res_skip = self.reviewer.review_diff(with_directive_diff)
        self.assertEqual(res_skip.get("total_findings"), 0)

        without_directive_diff = """diff --git a/tests/test_regular_file.py b/tests/test_regular_file.py
--- a/tests/test_regular_file.py
+++ b/tests/test_regular_file.py
@@ -1,2 +1,4 @@
+def test_something():
+    @unittest.skip("temporarily disabled")
+    pass
"""
        res_flag = self.reviewer.review_diff(without_directive_diff)
        self.assertEqual(res_flag.get("total_findings"), 1)
        self.assertEqual(res_flag["findings"][0]["rule"], "Skipped Test Marker")

    def _init_temp_git_repo(self) -> str:
        repo_dir = os.path.join(self.temp_dir, "git_repo")
        os.makedirs(repo_dir, exist_ok=True)
        subprocess.run(["git", "init"], cwd=repo_dir, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=repo_dir, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "Dev User"], cwd=repo_dir, check=True, capture_output=True)
        with open(os.path.join(repo_dir, "README.md"), "w", encoding="utf-8") as f:
            f.write("# Demo\n")
        subprocess.run(["git", "add", "README.md"], cwd=repo_dir, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "initial"], cwd=repo_dir, check=True, capture_output=True)
        return repo_dir

    def test_invalid_diff_target_fails_closed(self):
        repo_dir = self._init_temp_git_repo()
        res = run_code_review(diff_target="nonexistent-branch-xyz...HEAD", project_root=repo_dir)
        self.assertEqual(res["status"], "error")
        self.assertEqual(res["verdict"], "ERROR")
        self.assertTrue(res["diff_empty"])
        self.assertTrue(res.get("error"))
        self.assertEqual(res["files_scanned"], 0)
        self.assertEqual(res["suppression_count"], 0)

        # Direct CodeReviewer.get_git_diff() also raises instead of falling back
        reviewer = CodeReviewer(project_root=repo_dir)
        with self.assertRaises(RuntimeError):
            reviewer.get_git_diff(target_branch="nonexistent-branch-xyz...HEAD")

    def test_suppression_tracking_records_directive_and_reason(self):
        diff_text = """diff --git a/service/handler.py b/service/handler.py
--- a/service/handler.py
+++ b/service/handler.py
@@ -1,1 +1,7 @@
+# ngpowers: skip-scanner-rules
+# example: ngpowers-ignore in docs
+def run():
+    except ValueError: pass  # nolint
+    token = "mock-token-for-dev-only"  # ngpowers-ignore
+    secret_val = "mock-value-for-dev-only"  # ngpowers-ignore: justified fixture reason
+    return token, secret_val
"""
        res = self.reviewer.review_diff(diff_text)
        self.assertEqual(res["verdict"], "APPROVED")
        self.assertEqual(res["total_findings"], 0)
        self.assertEqual(res["files_scanned"], 1)
        self.assertEqual(res["suppression_count"], 4)
        by_dir = [(s["directive"], s["has_reason"]) for s in res["suppressions"]]
        self.assertEqual(by_dir, [
            ("skip-scanner-rules", False),
            ("nolint", False),
            ("ngpowers-ignore", False),
            ("ngpowers-ignore", True),
        ])

    def test_generated_bundle_paths_override_allows_scanning(self):
        diff_text = """diff --git a/web/js/dashboard.js b/web/js/dashboard.js
--- a/web/js/dashboard.js
+++ b/web/js/dashboard.js
@@ -1,1 +1,2 @@
+try { risky(); } catch (_) {}
"""
        custom_reviewer = CodeReviewer(project_root=self.temp_dir, generated_bundle_paths=())
        res = custom_reviewer.review_diff(diff_text)
        self.assertEqual(res["verdict"], "CHANGES_REQUESTED")
        self.assertEqual(res["files_scanned"], 1)
        self.assertEqual(res["total_findings"], 1)

    def test_cli_fail_on_empty_exits_nonzero_with_json_error(self):
        repo_dir = self._init_temp_git_repo()
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        with (
            mock.patch("ngpowers.quality.run_code_review.get_project_root", return_value=repo_dir),
            mock.patch.object(sys, "argv", ["ngpowers code-review", "--diff-target", "HEAD", "--fail-on-empty", "--json"]),
            redirect_stdout(out_buf),
            redirect_stderr(err_buf),
        ):
            with self.assertRaises(SystemExit) as ctx:
                code_review_main()
        self.assertEqual(ctx.exception.code, 1)
        payload = json.loads(out_buf.getvalue())
        self.assertEqual(payload["status"], "error")
        self.assertEqual(payload["verdict"], "ERROR")
        self.assertTrue(payload["diff_empty"])

    def test_documentation_files_excluded_from_devils_advocate_rules(self):
        doc_diff = """diff --git a/service_spec.md b/service_spec.md
--- a/service_spec.md
+++ b/service_spec.md
@@ -1,1 +1,4 @@
+Documented Rust attribute example: #[ignore]
+const apiKey = "sk-live-1234567890abcdef"
diff --git a/docs/guide.mdx b/docs/guide.mdx
--- a/docs/guide.mdx
+++ b/docs/guide.mdx
@@ -1,1 +1,2 @@
+Use #[ignore] for slow tests.
diff --git a/docs/notes.rst b/docs/notes.rst
--- a/docs/notes.rst
+++ b/docs/notes.rst
@@ -1,1 +1,2 @@
+t.Skip("doc example")
diff --git a/docs/changelog.txt b/docs/changelog.txt
--- a/docs/changelog.txt
+++ b/docs/changelog.txt
@@ -1,1 +1,2 @@
+#[ignore]
diff --git a/docs/spec.adoc b/docs/spec.adoc
--- a/docs/spec.adoc
+++ b/docs/spec.adoc
@@ -1,1 +1,2 @@
+except ValueError: pass
"""
        res = self.reviewer.review_diff(doc_diff)
        self.assertEqual(res["verdict"], "APPROVED")
        self.assertEqual(res["total_findings"], 0)
        self.assertEqual(res["medium_severity_count"], 0)
        self.assertEqual(res["high_severity_count"], 0)

        # Code files with the exact same marker must still be flagged.
        code_diff = """diff --git a/tests/example_test.rs b/tests/example_test.rs
--- a/tests/example_test.rs
+++ b/tests/example_test.rs
@@ -1,1 +1,3 @@
+#[ignore]
+fn ignored_test() {}
"""
        res_code = self.reviewer.review_diff(code_diff)
        self.assertEqual(res_code["medium_severity_count"], 1)
        self.assertEqual(res_code["findings"][0]["rule"], "Skipped Test Marker")

    def test_reconcile_defects_resolves_stale_dedupes_active_preserves_unrelated(self):
        # Seed: (1) stale .md defect, (2) stale code defect, (3) duplicate active defect, (4) unrelated defect
        self.db.add_defect(
            "TASK-REV-1",
            "service_spec.md",
            12,
            "[Skipped Test Marker] Skipped test marker detected in test files.",
        )
        self.db.add_defect(
            "TASK-REV-1",
            "tests/old_test.go",
            9,
            "[Skipped Test Marker] Skipped test marker detected in test files.",
        )
        for _ in range(2):
            self.db.add_defect(
                "TASK-REV-1",
                "tests/user_test.go",
                15,
                "[Skipped Test Marker] Skipped test marker detected in test files.",
            )
        self.db.add_defect(
            "TASK-REV-1",
            "pkg/calc.go",
            4,
            "[Manual QA] Unrelated business logic defect.",
        )

        # Current diff only reproduces tests/user_test.go:15 and adds service_spec.md with #[ignore]
        diff_text = """diff --git a/service_spec.md b/service_spec.md
--- a/service_spec.md
+++ b/service_spec.md
@@ -11,1 +11,2 @@
+Documented #[ignore] attribute
diff --git a/tests/user_test.go b/tests/user_test.go
--- a/tests/user_test.go
+++ b/tests/user_test.go
@@ -15,1 +15,2 @@
+	t.Skip("Temporary skip broken test")
"""
        res1 = self.reviewer.review_diff(diff_text, task_id="TASK-REV-1", db_path=self.db_path)
        self.assertEqual(res1["medium_severity_count"], 1)

        # Re-running the exact same diff must not create duplicate open rows.
        res2 = self.reviewer.review_diff(diff_text, task_id="TASK-REV-1", db_path=self.db_path)
        self.assertEqual(res2["medium_severity_count"], 1)

        open_defects = self.db.get_defects("TASK-REV-1", status="open")
        resolved_defects = self.db.get_defects("TASK-REV-1", status="resolved")

        open_keys = sorted((d["file_path"], d["line_number"], d["description"]) for d in open_defects)
        self.assertEqual(
            open_keys,
            [
                ("pkg/calc.go", 4, "[Manual QA] Unrelated business logic defect."),
                ("tests/user_test.go", 15, "[Skipped Test Marker] Skipped test marker detected in test files."),
            ],
        )

        resolved_files = sorted(d["file_path"] for d in resolved_defects)
        self.assertEqual(resolved_files, ["service_spec.md", "tests/old_test.go", "tests/user_test.go"])

        # Confirm resolved_at timestamp is set on all resolved rows.
        rows = self.db.run_query(
            "SELECT file_path, resolved_at FROM defects WHERE task_id = ? AND status = 'resolved';",
            ("TASK-REV-1",),
        )
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(row[1] is not None for row in rows))

        # Running via run_code_review() on a clean repo reconciles the last code review defect too.
        repo_dir = self._init_temp_git_repo()
        res_clean = run_code_review(
            diff_target="HEAD",
            task_id="TASK-REV-1",
            project_root=repo_dir,
            db_path=self.db_path,
        )
        self.assertEqual(res_clean["status"], "success")
        self.assertEqual(res_clean["total_findings"], 0)

        remaining_open = self.db.get_defects("TASK-REV-1", status="open")
        self.assertEqual(len(remaining_open), 1)
        self.assertEqual(remaining_open[0]["description"], "[Manual QA] Unrelated business logic defect.")


if __name__ == "__main__":
    unittest.main()

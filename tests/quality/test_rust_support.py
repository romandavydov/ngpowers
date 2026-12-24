#!/usr/bin/env python3
# ngpowers: skip-scanner-rules
"""
Unit and integration tests for NGPowers Rust ecosystem support:
- skills/ngpowers-rust (SKILL.md, references/, ngpowers/quality/triage_rust.py)
- RustSkeletonizer in repo_skeletonizer.py
- Rust FastLinter & lifetime-aware delimiter check in fast_lint.py
- Rust Devil's Advocate SAST rules in run_code_review.py
- Inline #[cfg(test)] awareness in enforce_test_coverage.py
- Rust #[test]/#[tokio::test] & macro assertions in traceability_engine.py
- Rust Axum routes & struct extraction in reverse_spec_gen.py
"""

import os
import sys
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ngpowers.quality.fast_lint import FastLinter
from ngpowers.sdlc.repo_skeletonizer import RepoSkeletonizer, RustSkeletonizer
from ngpowers.quality.run_code_review import CodeReviewer
from ngpowers.specs.traceability_engine import TestScanner
from ngpowers.cli.main import resolve_module_target
from ngpowers.quality import triage_rust
from ngpowers.quality import enforce_test_coverage
from ngpowers.specs import reverse_spec_gen


class TestRustSupport(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="ngp_test_rust_")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_skill_package_and_progressive_disclosure_integrity(self):
        skill_dir = str(ROOT / "skills" / "ngpowers-rust")
        skill_md = os.path.join(skill_dir, "SKILL.md")
        self.assertTrue(os.path.isfile(skill_md), "SKILL.md must exist in skills/ngpowers-rust")

        with open(skill_md, "r", encoding="utf-8") as f:
            content = f.read()
        lines = content.splitlines()
        self.assertTrue(content.startswith("---\nname: ngpowers-rust"))
        self.assertLessEqual(len(lines), 180, "SKILL.md should stay concise under Progressive Disclosure")

        for ref_name in (
            "architecture-and-workspace.md",
            "memory-and-concurrency.md",
            "testing-and-numeric-invariants.md",
        ):
            ref_path = os.path.join(skill_dir, "references", ref_name)
            self.assertTrue(os.path.isfile(ref_path), f"Missing reference file: {ref_name}")

        resolved_triage = resolve_module_target("triage-rust", framework_root=str(ROOT))
        self.assertEqual(resolved_triage, "ngpowers.quality.triage_rust")

    def test_rust_skeletonizer_strips_bodies_and_cfg_test(self):
        rust_code = '''//! Core telemetry primitives.
use std::sync::Arc;

pub mod ring;
pub use ring::TelemetryRing;

pub const EXCLUDED_KEYS: &[&str] = &[
    "KEY_A",
    "KEY_B",
];

/// Fixed 32-byte event slot.
#[repr(C)]
#[derive(Debug, Clone, Copy)]
pub struct EventSlot {
    pub ts_ms: i64,
    pub value: f64,
}

pub trait FeedReader: Send + Sync {
    fn latest(&self, key: &str) -> Option<EventSlot>;
}

impl EventSlot {
    pub fn is_valid(&self) -> bool {
        let msg = "{brace_inside_string_should_not_break}";
        let _ = msg;
        self.value.is_finite() && self.value > 0.0
    }

    pub async fn publish(
        &self,
        channel: &str,
    ) -> Result<(), String> {
        if channel.is_empty() {
            return Err("empty".to_owned());
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn internal_unit_test_omitted() {
        let slot = EventSlot { ts_ms: 1, value: 10.0 };
        assert!(slot.is_valid());
    }
}
'''
        skel = RustSkeletonizer.skeletonize(rust_code)
        self.assertIn("//! Core telemetry primitives.", skel)
        self.assertIn("#[repr(C)]", skel)
        self.assertIn("pub struct EventSlot {", skel)
        self.assertIn("pub trait FeedReader: Send + Sync {", skel)
        self.assertIn("pub const EXCLUDED_KEYS: &[&str] = ...;", skel)
        self.assertNotIn('"KEY_B"', skel)
        self.assertIn("pub fn is_valid(&self) -> bool { ... }", skel)
        self.assertIn("pub async fn publish(&self, channel: &str) -> Result<(), String> { ... }", skel)
        self.assertNotIn("brace_inside_string_should_not_break", skel)
        self.assertNotIn("internal_unit_test_omitted", skel)

        rs_file = os.path.join(self.temp_dir, "slot.rs")
        with open(rs_file, "w", encoding="utf-8") as f:
            f.write(rust_code)
        repo_skel = RepoSkeletonizer(project_root=self.temp_dir)
        out = repo_skel.skeletonize_paths([self.temp_dir])
        self.assertEqual(out["files_count"], 1)
        self.assertIn("```rust", out["markdown"])

    def test_fast_lint_rust_with_lifetimes_and_syntax_errors(self):
        linter = FastLinter(project_root=self.temp_dir)

        valid_rs = os.path.join(self.temp_dir, "valid.rs")
        with open(valid_rs, "w", encoding="utf-8") as f:
            f.write(
                "pub fn trim_symbol<'a>(input: &'a str) -> &'a str {\n"
                "    let sep = ':';\n"
                "    input.trim_matches(sep)\n"
                "}\n"
            )

        res_ok = linter.lint_file(valid_rs)
        self.assertEqual(res_ok["status"], "ok", msg=f"Unexpected errors: {res_ok['errors']}")
        self.assertEqual(res_ok["language"], "rust")

        # Explicitly verify fallback delimiter scanner handles lifetimes ('a) properly
        delim_errs = FastLinter._check_unbalanced_delimiters(valid_rs, is_rust=True)
        self.assertEqual(delim_errs, [])

        invalid_rs = os.path.join(self.temp_dir, "broken.rs")
        with open(invalid_rs, "w", encoding="utf-8") as f:
            f.write("pub fn broken<'a>(x: &'a str) {\n    let y = (1 + 2;\n")

        res_err = linter.lint_file(invalid_rs)
        self.assertEqual(res_err["status"], "syntax_error")
        self.assertGreater(len(res_err["errors"]), 0)

    def test_fast_lint_rust_edition_detection_and_2024_let_chains(self):
        ws_root = os.path.join(self.temp_dir, "ws")
        crate_dir = os.path.join(ws_root, "crates", "demo", "src")
        os.makedirs(crate_dir, exist_ok=True)
        with open(os.path.join(ws_root, "Cargo.toml"), "w", encoding="utf-8") as f:
            f.write('[workspace]\nresolver = "3"\nmembers = ["crates/demo"]\n\n[workspace.package]\nedition = "2024"\n')
        with open(os.path.join(ws_root, "crates", "demo", "Cargo.toml"), "w", encoding="utf-8") as f:
            f.write('[package]\nname = "demo"\nedition.workspace = true\n')

        rs_2024 = os.path.join(crate_dir, "lib.rs")
        with open(rs_2024, "w", encoding="utf-8") as f:
            f.write(
                "pub fn check(opt: Option<i32>) -> bool {\n"
                "    if let Some(a) = opt && a > 0 {\n"
                "        true\n"
                "    } else {\n"
                "        false\n"
                "    }\n"
                "}\n"
            )

        linter = FastLinter(project_root=ws_root)
        self.assertEqual(linter._detect_rust_edition(rs_2024), "2024")
        res_2024 = linter.lint_file(rs_2024)
        self.assertEqual(res_2024["status"], "ok", msg=f"Unexpected errors: {res_2024['errors']}")

        # Explicit crate-level edition overrides workspace
        crate_2021_dir = os.path.join(ws_root, "crates", "legacy", "src")
        os.makedirs(crate_2021_dir, exist_ok=True)
        with open(os.path.join(ws_root, "crates", "legacy", "Cargo.toml"), "w", encoding="utf-8") as f:
            f.write('[package]\nname = "legacy"\nedition = "2021"\n')
        rs_2021 = os.path.join(crate_2021_dir, "lib.rs")
        with open(rs_2021, "w", encoding="utf-8") as f:
            f.write("pub fn ok() -> i32 { 1 }\n")
        self.assertEqual(linter._detect_rust_edition(rs_2021), "2021")

    def test_triage_rust_help_preserves_cli_name_without_py_leak(self):
        import io
        from contextlib import redirect_stdout

        buf = io.StringIO()
        with mock.patch.object(sys, "argv", ["ngpowers triage-rust", "--help"]):
            with redirect_stdout(buf):
                with self.assertRaises(SystemExit) as ctx:
                    triage_rust.main()
        self.assertEqual(ctx.exception.code, 0)
        out = buf.getvalue()
        self.assertIn("ngpowers triage-rust", out)
        self.assertNotIn("triage_rust.py", out)

    def test_fast_lint_standalone_rust_2021_gen_identifier(self):
        linter = FastLinter(project_root=self.temp_dir)
        standalone_ok = os.path.join(self.temp_dir, "standalone_2021.rs")
        with open(standalone_ok, "w", encoding="utf-8") as f:
            f.write("pub fn f() -> i32 { let gen = 1; gen }\n")
        res_ok = linter.lint_file(standalone_ok)
        self.assertEqual(res_ok["status"], "ok", msg=f"Unexpected errors: {res_ok['errors']}")

        standalone_bad = os.path.join(self.temp_dir, "standalone_bad.rs")
        with open(standalone_bad, "w", encoding="utf-8") as f:
            f.write("pub fn broken( { let x = 1;\n")
        res_bad = linter.lint_file(standalone_bad)
        self.assertEqual(res_bad["status"], "syntax_error")
        self.assertGreater(len(res_bad["errors"]), 0)

    def test_triage_security_help_single_usage_prefix(self):
        import io
        from contextlib import redirect_stdout
        from ngpowers.quality import triage_security

        buf = io.StringIO()
        with mock.patch.object(sys, "argv", ["ngpowers triage-security", "--help"]):
            with redirect_stdout(buf):
                with self.assertRaises(SystemExit) as ctx:
                    triage_security.main()
        self.assertEqual(ctx.exception.code, 0)
        out = buf.getvalue()
        self.assertIn("usage: ngpowers triage-security", out)
        self.assertNotIn("usage: Usage:", out)

    def test_triage_rust_parsers_and_command_builder(self):
        compiler_json = "\n".join(
            [
                json.dumps({"reason": "compiler-artifact", "target": {"name": "domain-core"}}),
                json.dumps(
                    {
                        "reason": "compiler-message",
                        "message": {
                            "level": "warning",
                            "message": "unused variable `x`",
                            "code": {"code": "unused_variables"},
                            "spans": [{"file_name": "crates/domain-core/src/lib.rs", "line_start": 10, "is_primary": True}],
                        },
                    }
                ),
                json.dumps(
                    {
                        "reason": "compiler-message",
                        "message": {
                            "level": "error",
                            "message": "borrow of moved value: `item`",
                            "code": {"code": "E0382"},
                            "spans": [
                                {
                                    "file_name": "crates\\domain-app\\src\\engine.rs",
                                    "line_start": 48,
                                    "is_primary": True,
                                    "label": "value borrowed here after move",
                                }
                            ],
                        },
                    }
                ),
                json.dumps(
                    {
                        "reason": "compiler-message",
                        "message": {
                            "level": "error",
                            "message": "aborting due to 1 previous error",
                            "code": None,
                            "spans": [],
                        },
                    }
                ),
            ]
        )

        diag_errors = triage_rust.parse_cargo_json_diagnostics(compiler_json, "")
        self.assertEqual(len(diag_errors), 1)
        self.assertEqual(diag_errors[0]["file"], "crates/domain-app/src/engine.rs")
        self.assertEqual(diag_errors[0]["line"], 48)
        self.assertEqual(diag_errors[0]["code"], "E0382")
        self.assertIn("borrow of moved value", diag_errors[0]["message"])

        test_stdout = (
            "running 2 tests\n"
            "test telemetry::tests::ok_case ... ok\n"
            "test telemetry::tests::bounds_guard ... FAILED\n\n"
            "failures:\n\n"
            "---- telemetry::tests::bounds_guard stdout ----\n"
            "thread 'telemetry::tests::bounds_guard' panicked at crates/domain-core/src/telemetry.rs:91:9:\n"
            "assertion `left == right` failed\n\n"
            "failures:\n"
            "    telemetry::tests::bounds_guard\n"
        )
        test_errors = triage_rust.parse_cargo_test_output(test_stdout, "")
        self.assertEqual(len(test_errors), 1)
        self.assertEqual(test_errors[0]["file"], "crates/domain-core/src/telemetry.rs")
        self.assertEqual(test_errors[0]["line"], 91)
        self.assertIn("telemetry::tests::bounds_guard", test_errors[0]["message"])

        lint_cmd = triage_rust.build_cargo_command("lint", ["-p", "domain-core"])
        self.assertIn("clippy", lint_cmd)
        self.assertIn("-p", lint_cmd)
        self.assertNotIn("--workspace", lint_cmd)
        self.assertEqual(lint_cmd[-3:], ["--", "-D", "warnings"])

    def test_triage_rust_nextest_command_builder_and_isolated_target(self):
        def which_with_nextest(name):
            return f"/usr/bin/{name}" if name in ("cargo", "cargo-nextest") else None

        def which_without_nextest(name):
            return "/usr/bin/cargo" if name == "cargo" else None

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("NGPOWERS_RUST_NO_NEXTEST", None)
            with mock.patch("shutil.which", side_effect=which_with_nextest):
                cmd_ws = triage_rust.build_cargo_command("test", [])
                self.assertEqual(
                    cmd_ws,
                    ["/usr/bin/cargo", "nextest", "run", "--workspace", "--status-level", "fail"],
                )

                cmd_pkg = triage_rust.build_cargo_command("test", ["-p", "domain-core", "my_test"])
                self.assertEqual(
                    cmd_pkg,
                    ["/usr/bin/cargo", "nextest", "run", "--status-level", "fail", "-p", "domain-core", "my_test"],
                )

                cmd_doc = triage_rust.build_cargo_command("test", ["--doc"])
                self.assertEqual(cmd_doc, ["/usr/bin/cargo", "test", "--workspace", "--doc"])

            with mock.patch("shutil.which", side_effect=which_without_nextest):
                cmd_fallback = triage_rust.build_cargo_command("test", [])
                self.assertEqual(cmd_fallback, ["/usr/bin/cargo", "test", "--workspace"])

        with mock.patch.dict(os.environ, {"NGPOWERS_RUST_NO_NEXTEST": "1"}, clear=False):
            with mock.patch("shutil.which", side_effect=which_with_nextest):
                cmd_disabled = triage_rust.build_cargo_command("test", [])
                self.assertEqual(cmd_disabled, ["/usr/bin/cargo", "test", "--workspace"])

        # Isolated clippy target dir env overrides
        with mock.patch.dict(os.environ, {"NGPOWERS_ISOLATED_TARGET": "1"}, clear=False):
            os.environ.pop("CARGO_TARGET_DIR", None)
            self.assertEqual(triage_rust.build_env_overrides("lint"), {"CARGO_TARGET_DIR": "target-clippy"})
            self.assertIsNone(triage_rust.build_env_overrides("test"))

        with mock.patch.dict(
            os.environ,
            {"NGPOWERS_ISOLATED_TARGET": "1", "CARGO_TARGET_DIR": "custom-target"},
            clear=False,
        ):
            self.assertIsNone(triage_rust.build_env_overrides("lint"))

        with mock.patch("subprocess.run") as mock_run:
            mock_run.return_value = mock.Mock(returncode=0, stdout="", stderr="")
            triage_rust.run_command(["cargo", "clippy"], env_overrides={"CARGO_TARGET_DIR": "target-clippy"})
            passed_env = mock_run.call_args.kwargs["env"]
            self.assertEqual(passed_env["CARGO_TARGET_DIR"], "target-clippy")

    def test_triage_rust_parse_nextest_output(self):
        nextest_out = (
            "    FAIL [   0.012s] crate_name::module::test_name\n"
            "--- STDERR:              crate_name::module::test_name ---\n"
            "thread 'module::test_name' panicked at crates/crate_name/src/module.rs:42:9:\n"
            "assertion `left == right` failed\n"
            "    FAIL [   0.004s] other_crate bare_test\n"
        )
        nextest_err = (
            "thread 'bare_test' panicked at crates\\other_crate\\src\\lib.rs:17:5:\n"
            "boom\n"
        )
        errors = triage_rust.parse_cargo_test_output(nextest_out, nextest_err)
        self.assertEqual(len(errors), 2)
        self.assertEqual(errors[0]["file"], "crates/crate_name/src/module.rs")
        self.assertEqual(errors[0]["line"], 42)
        self.assertEqual(errors[0]["code"], "test_failure")
        self.assertIn("crate_name::module::test_name", errors[0]["message"])
        self.assertIn("assertion", errors[0]["message"])

        self.assertEqual(errors[1]["file"], "crates/other_crate/src/lib.rs")
        self.assertEqual(errors[1]["line"], 17)
        self.assertIn("other_crate bare_test", errors[1]["message"])
        self.assertIn("boom", errors[1]["message"])

        # Nextest FAIL line with no panic details still reported cleanly
        no_panic_errs = triage_rust.parse_cargo_test_output("    FAIL [   0.001s] foo::bar::baz\n", "")
        self.assertEqual(len(no_panic_errs), 1)
        self.assertEqual(no_panic_errs[0]["file"], "unknown")
        self.assertEqual(no_panic_errs[0]["line"], 0)
        self.assertIn("foo::bar::baz", no_panic_errs[0]["message"])

    def test_code_review_rust_rules_and_cfg_test_scoping(self):
        reviewer = CodeReviewer(project_root=self.temp_dir)

        bad_diff = """diff --git a/crates/storage/src/ring.rs b/crates/storage/src/ring.rs
--- a/crates/storage/src/ring.rs
+++ b/crates/storage/src/ring.rs
@@ -12,2 +12,5 @@
+    unsafe { ptr.write(val); }
+    todo!("implement rotation");
"""
        res_bad = reviewer.review_diff(bad_diff)
        self.assertEqual(res_bad["verdict"], "CHANGES_REQUESTED")
        rules_hit = {f["rule"] for f in res_bad["findings"]}
        self.assertIn("Undocumented Unsafe Block", rules_hit)
        self.assertIn("Rust Production Panic / Debug Macro", rules_hit)

        good_diff = """diff --git a/crates/storage/src/ring.rs b/crates/storage/src/ring.rs
--- a/crates/storage/src/ring.rs
+++ b/crates/storage/src/ring.rs
@@ -30,2 +30,10 @@
+    // SAFETY: `ptr` is non-null, aligned, and within preallocated arena bounds.
+    unsafe { ptr.write(val); }
+
+#[cfg(test)]
+mod tests {
+    #[ignore]
+    #[test]
+    fn draft_case() {
+        todo!("allowed in test module");
+    }
+}
"""
        res_good = reviewer.review_diff(good_diff)
        self.assertEqual(res_good["verdict"], "APPROVED")
        self.assertEqual(res_good["high_severity_count"], 0)
        self.assertEqual(res_good["medium_severity_count"], 1)
        self.assertEqual(res_good["findings"][0]["rule"], "Skipped Test Marker")

    def test_enforce_coverage_and_traceability_and_reverse_spec_for_rust(self):
        crate_src = os.path.join(self.temp_dir, "crates", "demo-core", "src")
        target_junk = os.path.join(self.temp_dir, "target", "debug")
        os.makedirs(crate_src, exist_ok=True)
        os.makedirs(target_junk, exist_ok=True)

        # Target artifacts must be ignored completely
        with open(os.path.join(target_junk, "generated.rs"), "w", encoding="utf-8") as f:
            f.write("pub fn ignored() {}\n")

        # Facade-only lib.rs + tested module
        with open(os.path.join(crate_src, "lib.rs"), "w", encoding="utf-8") as f:
            f.write("pub mod math;\npub use math::calc_edge;\n")

        math_rs = os.path.join(crate_src, "math.rs")
        with open(math_rs, "w", encoding="utf-8") as f:
            f.write(
                "pub struct EdgeReport {\n    pub bps: f64,\n}\n\n"
                "pub fn calc_edge(win: f64) -> f64 {\n    win * 100.0\n}\n\n"
                "#[cfg(test)]\nmod tests {\n    use super::*;\n\n"
                "    // @scenario: SCN-EDGE-01\n"
                "    #[tokio::test]\n"
                "    async fn computes_positive_edge() {\n"
                "        assert_eq!(calc_edge(0.5), 50.0);\n"
                "    }\n}\n"
            )

        cov = enforce_test_coverage.measure_coverage(self.temp_dir)
        self.assertTrue(cov["passed"], msg=f"Untested files falsely reported: {cov['untested_files']}")
        self.assertEqual(cov["untested_files"], [])

        refs = TestScanner.scan_directory(self.temp_dir, self.temp_dir)
        self.assertEqual(len(refs), 1)
        self.assertEqual(refs[0].scenario_id, "SCN-EDGE-01")
        self.assertEqual(refs[0].framework, "cargo_test")
        self.assertGreaterEqual(refs[0].assertions_count, 1)

        symbols = reverse_spec_gen.scan_codebase_symbols(self.temp_dir)
        struct_names = {s["name"] for s in symbols["classes_structs"]}
        fn_names = {fn["name"] for fn in symbols["functions"]}
        self.assertIn("EdgeReport", struct_names)
        self.assertIn("calc_edge", fn_names)
        self.assertNotIn("ignored", fn_names)

    def test_triage_rust_dir_flag_forwards_cwd(self):
        import io
        from contextlib import redirect_stdout

        target = os.path.join(self.temp_dir, "rs_target")
        os.makedirs(target, exist_ok=True)
        buf = io.StringIO()
        with mock.patch.object(sys, "argv", ["ngpowers triage-rust", "check", "--dir", target]), \
             mock.patch.object(triage_rust, "build_cargo_command", return_value=["cargo", "check"]) as mock_cmd, \
             mock.patch.object(triage_rust, "run_command", return_value=(0, "", "")) as mock_run, \
             redirect_stdout(buf):
            with self.assertRaises(SystemExit) as cm:
                triage_rust.main()
        self.assertEqual(cm.exception.code, 0)
        self.assertEqual(mock_cmd.call_args.kwargs.get("cwd"), os.path.abspath(target))
        self.assertEqual(mock_run.call_args.kwargs.get("cwd"), os.path.abspath(target))


if __name__ == "__main__":
    unittest.main()

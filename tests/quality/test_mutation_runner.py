import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from ngpowers.quality import mutation_runner


class TestMutationRunner(unittest.TestCase):
    def test_discover_mutants_operators_and_exclusions(self):
        source = (
            "# Non-ASCII UTF-8 comment (café — Ω) to verify byte offsets\n"
            "def calc(x, flag):\n"
            "    print('debug', x > 0)\n"
            "    msg = 'a' + 'b'\n"
            "    if x >= 10 and not flag:\n"
            "        return x + 1\n"
            "    if x == 0:  # mutate: disable  # equivalent\n"
            "        return 0\n"
            "    return True\n"
            "\n"
            "if __name__ == '__main__':\n"
            "    calc(5, False)\n"
        )
        mutants = mutation_runner.discover_mutants(source, "sample.py")
        kinds = {m.kind for m in mutants}
        lines = {m.lineno for m in mutants}

        self.assertIn("compare_op", kinds)
        self.assertIn("bool_op", kinds)
        self.assertIn("negate_not", kinds)
        self.assertIn("bin_op", kinds)
        self.assertIn("bool_const", kinds)

        # Excluded: print() line 3, string concat line 4, mutate: disable line 7, __main__ lines 11-12
        self.assertNotIn(3, lines)
        self.assertNotIn(4, lines)
        self.assertNotIn(7, lines)
        self.assertNotIn(11, lines)
        self.assertNotIn(12, lines)

        # Boundary checks for _line_has_disable_marker and non-__name__ == '__main__' guards
        self.assertTrue(mutation_runner._line_has_disable_marker(["# mutate: disable"], 1))
        self.assertTrue(mutation_runner._line_has_disable_marker(["a", "# mutate: disable"], 2))
        self.assertFalse(mutation_runner._line_has_disable_marker(["a", "# mutate: disable"], 1))
        self.assertFalse(mutation_runner._line_has_disable_marker(["a"], 0))
        self.assertFalse(mutation_runner._line_has_disable_marker(["a"], 5))
        non_main = mutation_runner.discover_mutants("if x == '__main__':\n    pass\n", "m.py")
        self.assertTrue(any(m.kind == "compare_op" for m in non_main))

        # Every discovered mutant must produce valid compilable Python
        for m in mutants:
            mutated = mutation_runner.apply_mutant_to_source(source, m)
            compile(mutated, "sample.py", "exec")

    def test_discover_mutants_respects_allowed_lines(self):
        source = (
            "def f(a, b):\n"
            "    if a > 0:\n"
            "        return a + b\n"
            "    return False\n"
        )
        mutants = mutation_runner.discover_mutants(source, "f.py", allowed_lines={2})
        self.assertTrue(len(mutants) >= 1)
        self.assertTrue(all(m.lineno == 2 for m in mutants))

    def test_parse_git_diff_lines(self):
        diff = (
            "diff --git a/scripts/a.py b/scripts/a.py\n"
            "--- a/scripts/a.py\n"
            "+++ b/scripts/a.py\n"
            "@@ -10,0 +11,3 @@ def foo():\n"
            "+line1\n"
            "+line2\n"
            "+line3\n"
            "@@ -25 +28 @@ def bar():\n"
            "+single\n"
            "diff --git a/scripts/deleted.py b/scripts/deleted.py\n"
            "--- a/scripts/deleted.py\n"
            "+++ /dev/null\n"
            "@@ -1,5 +0,0 @@\n"
        )
        parsed = mutation_runner.parse_git_diff_lines(diff)
        self.assertEqual(parsed, {"scripts/a.py": {11, 12, 13, 28}})

    def test_compute_score_edge_cases(self):
        self.assertEqual(mutation_runner.compute_score(0, 0, 0), 100.0)
        self.assertEqual(mutation_runner.compute_score(3, 1, 1), 80.0)
        self.assertEqual(mutation_runner.compute_score(0, 0, 5), 0.0)

    def test_end_to_end_run_mutations_and_restore(self):
        with tempfile.TemporaryDirectory(prefix="ngp_mut_") as tmp:
            root = Path(tmp)
            (root / "tests").mkdir()
            target = root / "calc.py"
            original = (
                "def discount(amount):\n"
                "    if amount >= 100:\n"
                "        return amount - 10\n"
                "    return amount\n"
            )
            target.write_text(original, encoding="utf-8")

            # Deliberately weak test: tests 200 and 50, misses boundary 100 (>= vs > survives!)
            test_file = root / "tests" / "test_calc.py"
            test_file.write_text(
                "import sys, unittest\n"
                "from pathlib import Path\n"
                "sys.path.insert(0, str(Path(__file__).resolve().parent.parent))\n"
                "import calc\n"
                "class T(unittest.TestCase):\n"
                "    def test_basic(self):\n"
                "        self.assertEqual(calc.discount(200), 190)\n"
                "        self.assertEqual(calc.discount(50), 50)\n",
                encoding="utf-8",
            )

            summary = mutation_runner.run_mutations_for_file(
                project_root=str(root),
                target_rel="calc.py",
                test_files=["tests/test_calc.py"],
                min_timeout=5.0,
            )

            # Original file must be restored byte-for-byte
            self.assertEqual(target.read_text(encoding="utf-8"), original)
            # 2 mutants: (>= -> >) survives, (- -> +) killed
            self.assertEqual(summary.total, 2)
            self.assertEqual(summary.killed, 1)
            self.assertEqual(summary.survived, 1)
            self.assertEqual(summary.score, 50.0)
            self.assertEqual(summary.survived_mutants[0]["kind"], "compare_op")

            # Markdown report renders survived mutant details
            md = mutation_runner.format_markdown_report([summary], summary.score)
            self.assertIn("calc.py", md)
            self.assertIn("50.00%", md)
            self.assertIn("Survived Mutants", md)

            # Baseline save and ratchet regression check
            baseline_file = root / ".ngpowers" / "baseline.json"
            mutation_runner.save_baseline([summary], str(baseline_file))
            self.assertEqual(
                mutation_runner.check_baseline_regressions([summary], str(baseline_file), tolerance=0.0),
                [],
            )

            worse = mutation_runner.TargetSummary(
                file_path="calc.py",
                total=2,
                killed=0,
                survived=2,
                timeout=0,
                errors=0,
                score=0.0,
                duration_sec=0.1,
                survived_mutants=[],
                file_hash=summary.file_hash,
            )
            regressions = mutation_runner.check_baseline_regressions([worse], str(baseline_file), tolerance=1.0)
            self.assertEqual(len(regressions), 1)
            self.assertIn("regressed", regressions[0])

    def test_discover_tests_prefers_direct_over_imported(self):
        with tempfile.TemporaryDirectory(prefix="ngp_disc_") as tmp:
            root = Path(tmp)
            (root / "tests").mkdir()
            (root / "tests" / "test_alpha.py").write_text("import unittest\n", encoding="utf-8")
            (root / "tests" / "test_other.py").write_text(
                "import unittest\nimport alpha\nclass T(unittest.TestCase):\n    def test_x(self): alpha.run()\n",
                encoding="utf-8",
            )
            found = mutation_runner.discover_tests_for_target(str(root), "scripts/alpha.py")
            self.assertEqual(found, ["tests/test_alpha.py"])

    def test_discover_tests_narrows_imported_methods_for_unittest_and_pytest(self):
        with tempfile.TemporaryDirectory(prefix="ngp_narrow_") as tmp:
            root = Path(tmp)
            (root / "tests").mkdir()
            (root / "tests" / "test_reg.py").write_text(
                "import unittest\n"
                "import other_mod\n"
                "\n"
                "def _helper():\n"
                "    import target_mod\n"
                "    return target_mod.val()\n"
                "\n"
                "class SuiteA(unittest.TestCase):\n"
                "    def _cls_helper(self):\n"
                "        return _helper()\n"
                "    def test_direct_inline(self):\n"
                "        import target_mod\n"
                "        self.assertTrue(target_mod)\n"
                "    def test_via_helper(self):\n"
                "        self.assertEqual(self._cls_helper(), 1)\n"
                "    def test_unrelated(self):\n"
                "        self.assertTrue(other_mod)\n"
                "\n"
                "class SuiteSetup(unittest.TestCase):\n"
                "    def setUp(self):\n"
                "        import target_mod\n"
                "        self.t = target_mod\n"
                "    def test_one(self):\n"
                "        self.assertIsNotNone(self.t)\n"
                "    def test_two(self):\n"
                "        self.assertIsNotNone(self.t)\n",
                encoding="utf-8",
            )

            ut_found = mutation_runner.discover_tests_for_target(
                str(root), "scripts/target_mod.py", test_runner="unittest"
            )
            self.assertEqual(
                ut_found,
                [
                    "tests.test_reg.SuiteA.test_direct_inline",
                    "tests.test_reg.SuiteA.test_via_helper",
                    "tests.test_reg.SuiteSetup.test_one",
                    "tests.test_reg.SuiteSetup.test_two",
                ],
            )

            pt_found = mutation_runner.discover_tests_for_target(
                str(root), "scripts/target_mod.py", test_runner="pytest"
            )
            self.assertEqual(
                pt_found,
                [
                    "tests/test_reg.py::SuiteA::test_direct_inline",
                    "tests/test_reg.py::SuiteA::test_via_helper",
                    "tests/test_reg.py::SuiteSetup::test_one",
                    "tests/test_reg.py::SuiteSetup::test_two",
                ],
            )

    def test_discover_tests_prioritizes_preferred_and_caps_imported(self):
        with tempfile.TemporaryDirectory(prefix="ngp_cap_") as tmp:
            root = Path(tmp)
            tdir = root / "tests"
            tdir.mkdir()
            for idx in range(5):
                pad = "# " + ("x" * (500 * (5 - idx))) + "\n"
                (tdir / f"test_suite_{idx}.py").write_text(
                    f"import unittest\nimport my_target\n{pad}"
                    "class T(unittest.TestCase):\n    def test_a(self): my_target\n",
                    encoding="utf-8",
                )
            (tdir / "test_suite_0.py").write_text(
                "import unittest\nimport my_target\n# " + ("x" * 4000) + "\n"
                "class T(unittest.TestCase):\n    def test_a(self): my_target\n",
                encoding="utf-8",
            )
            found = mutation_runner.discover_tests_for_target(
                str(root),
                "scripts/my_target.py",
                preferred_tests={"tests/test_suite_0.py"},
                max_imported_files=2,
            )
            self.assertEqual(len(found), 2)
            # Preferred file comes first, then smallest remaining file (test_suite_4)
            self.assertEqual(found, ["tests/test_suite_0.py", "tests/test_suite_4.py"])

    def test_main_advisory_skips_baseline_failure_and_strict_fails(self):
        with tempfile.TemporaryDirectory(prefix="ngp_adv_") as tmp:
            root = Path(tmp)
            (root / "tests").mkdir()

            (root / "broken.py").write_text(
                "def f(x):\n    return x > 0\n",
                encoding="utf-8",
            )
            (root / "tests" / "test_broken.py").write_text(
                "import sys, unittest\n"
                "from pathlib import Path\n"
                "sys.path.insert(0, str(Path(__file__).resolve().parent.parent))\n"
                "import broken\n"
                "class T(unittest.TestCase):\n"
                "    def test_fail(self):\n"
                "        self.assertEqual(broken.f(1), False)\n",
                encoding="utf-8",
            )

            (root / "healthy.py").write_text(
                "def g(x):\n    return x + 1\n",
                encoding="utf-8",
            )
            (root / "tests" / "test_healthy.py").write_text(
                "import sys, unittest\n"
                "from pathlib import Path\n"
                "sys.path.insert(0, str(Path(__file__).resolve().parent.parent))\n"
                "import healthy\n"
                "class T(unittest.TestCase):\n"
                "    def test_pass(self):\n"
                "        self.assertEqual(healthy.g(2), 3)\n",
                encoding="utf-8",
            )

            rep_path = root / "adv_report.json"
            rc_adv = mutation_runner.main(
                [
                    "--project-root",
                    str(root),
                    "--target",
                    "broken.py",
                    "--target",
                    "healthy.py",
                    "--report-json",
                    str(rep_path),
                    "--advisory",
                ]
            )
            self.assertEqual(rc_adv, 0)
            rep_data = json.loads(rep_path.read_text(encoding="utf-8"))
            self.assertEqual([t["file_path"] for t in rep_data["targets"]], ["healthy.py"])

            rc_strict = mutation_runner.main(
                ["--project-root", str(root), "--target", "broken.py", "--target", "healthy.py"]
            )
            self.assertEqual(rc_strict, 1)

    def test_max_duration_stops_cleanly_and_restores_source(self):
        with tempfile.TemporaryDirectory(prefix="ngp_dur_") as tmp:
            root = Path(tmp)
            (root / "tests").mkdir()
            target = root / "slow.py"
            original = (
                "def calc(a, b, c):\n"
                "    if a > 0 and b > 0:\n"
                "        return a + b + c\n"
                "    return a - b\n"
            )
            target.write_text(original, encoding="utf-8")
            (root / "tests" / "test_slow.py").write_text(
                "import sys, time, unittest\n"
                "from pathlib import Path\n"
                "sys.path.insert(0, str(Path(__file__).resolve().parent.parent))\n"
                "import slow\n"
                "class T(unittest.TestCase):\n"
                "    def test_calc(self):\n"
                "        time.sleep(0.15)\n"
                "        self.assertEqual(slow.calc(1, 2, 3), 6)\n"
                "        self.assertEqual(slow.calc(0, 2, 3), -2)\n",
                encoding="utf-8",
            )

            report_json = root / "report.json"
            rc = mutation_runner.main(
                [
                    "--project-root",
                    str(root),
                    "--target",
                    "slow.py",
                    "--max-duration",
                    "0.01",
                    "--report-json",
                    str(report_json),
                    "--advisory",
                ]
            )
            self.assertEqual(rc, 0)
            self.assertEqual(target.read_text(encoding="utf-8"), original)
            data = json.loads(report_json.read_text(encoding="utf-8"))
            self.assertEqual(data["targets"], [])

            # Expire the budget after one real mutant, independent of Python startup time.
            run_tests = mutation_runner._run_test_suite
            with mock.patch.object(mutation_runner, "time", wraps=mutation_runner.time) as clock:
                clock.monotonic.return_value = 0.0

                def run_and_advance(*args, **kwargs):
                    result = run_tests(*args, **kwargs)
                    if target.read_text(encoding="utf-8") != original:
                        clock.monotonic.return_value = 10.0
                    return result

                with mock.patch.object(mutation_runner, "_run_test_suite", run_and_advance):
                    summary_partial = mutation_runner.run_mutations_for_file(
                        project_root=str(root),
                        target_rel="slow.py",
                        test_files=["tests/test_slow.py"],
                        min_timeout=5.0,
                        deadline=10.0,
                    )
            self.assertEqual(summary_partial.total, 1)
            self.assertEqual(target.read_text(encoding="utf-8"), original)
            self.assertEqual(
                summary_partial.total,
                summary_partial.killed + summary_partial.timeout + summary_partial.survived + summary_partial.errors,
            )

    def test_rust_command_builder_flags(self):
        with tempfile.TemporaryDirectory(prefix="ngp_rust_cmd_") as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text(
                '[workspace]\nmembers = ["crates/core"]\n\n[profile.mutants]\ninherits = "test"\n',
                encoding="utf-8",
            )
            crate_dir = root / "crates" / "core"
            (crate_dir / "src").mkdir(parents=True)
            (crate_dir / "Cargo.toml").write_text(
                '[package]\nname = "demo-core"\nversion = "0.1.0"\nedition = "2021"\n',
                encoding="utf-8",
            )
            (crate_dir / "src" / "lib.rs").write_text("pub fn add(a: i32, b: i32) -> i32 { a + b }\n", encoding="utf-8")

            def fake_which(name):
                return f"/usr/bin/{name}" if name in ("cargo", "cargo-nextest") else None

            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("NGPOWERS_RUST_NO_NEXTEST", None)
                os.environ.pop("NGPOWERS_MUTANTS_JOBS", None)
                with mock.patch("shutil.which", side_effect=fake_which):
                    cmd_diff = mutation_runner.build_cargo_mutants_command(
                        project_root=str(root),
                        output_dir=str(root / "out"),
                        patch_file=str(root / "diff.patch"),
                    )
                    self.assertIn("mutants", cmd_diff)
                    self.assertIn("--json", cmd_diff)
                    self.assertIn("--output", cmd_diff)
                    self.assertIn("--in-diff", cmd_diff)
                    self.assertIn("--test-tool=nextest", cmd_diff)
                    self.assertIn("--profile=mutants", cmd_diff)
                    self.assertEqual(cmd_diff[cmd_diff.index("-j") + 1], "4")

                    cmd_file = mutation_runner.build_cargo_mutants_command(
                        project_root=str(root),
                        output_dir=str(root / "out"),
                        raw_targets=["crates/core/src/lib.rs"],
                    )
                    self.assertIn("--file", cmd_file)
                    self.assertIn("crates/core/src/lib.rs", cmd_file)
                    self.assertNotIn("--in-diff", cmd_file)

                    cmd_pkg = mutation_runner.build_cargo_mutants_command(
                        project_root=str(root),
                        output_dir=str(root / "out"),
                        raw_targets=["crates/core"],
                    )
                    self.assertIn("--package", cmd_pkg)
                    self.assertIn("demo-core", cmd_pkg)

            with mock.patch.dict(
                os.environ,
                {"NGPOWERS_RUST_NO_NEXTEST": "1", "NGPOWERS_MUTANTS_JOBS": "8"},
                clear=False,
            ):
                with mock.patch("shutil.which", side_effect=fake_which):
                    cmd_env = mutation_runner.build_cargo_mutants_command(
                        project_root=str(root),
                        output_dir=str(root / "out"),
                    )
                    self.assertNotIn("--test-tool=nextest", cmd_env)
                    self.assertEqual(cmd_env[cmd_env.index("-j") + 1], "8")

            # Without [profile.mutants], --profile=mutants is omitted
            (root / "Cargo.toml").write_text('[workspace]\nmembers = ["crates/core"]\n', encoding="utf-8")
            with mock.patch("shutil.which", side_effect=fake_which):
                cmd_no_prof = mutation_runner.build_cargo_mutants_command(
                    project_root=str(root),
                    output_dir=str(root / "out"),
                )
                self.assertNotIn("--profile=mutants", cmd_no_prof)

    def test_parse_cargo_mutants_outcomes_and_score(self):
        with tempfile.TemporaryDirectory(prefix="ngp_outcomes_") as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "src" / "lib.rs").write_text("pub fn f(x: i32) -> i32 { x + 1 }\n", encoding="utf-8")
            outcomes_file = root / "outcomes.json"
            payload = {
                "outcomes": [
                    {"scenario": "Baseline", "summary": "Success", "phase_results": []},
                    {
                        "scenario": {
                            "Mutant": {
                                "name": "src/lib.rs:10:5: replace + with - in f",
                                "file": "src/lib.rs",
                                "function": {"function_name": "f"},
                                "span": {"start": {"line": 10, "column": 5}, "end": {"line": 10, "column": 6}},
                                "replacement": "-",
                                "genre": "BinaryOperator",
                            }
                        },
                        "summary": "CaughtMutant",
                        "phase_results": [{"phase": "Build", "duration": 0.4}, {"phase": "Test", "duration": 0.2}],
                    },
                    {
                        "scenario": {
                            "Mutant": {
                                "name": "src/lib.rs:15:12: replace f -> i32 with 0",
                                "file": "src/lib.rs",
                                "function": {"function_name": "f"},
                                "span": {"start": {"line": 15, "column": 12}, "end": {"line": 15, "column": 15}},
                                "replacement": "0",
                                "genre": "FnValue",
                            }
                        },
                        "summary": "MissedMutant",
                        "phase_results": [{"phase": "Build", "duration": 0.3}, {"phase": "Test", "duration": 0.1}],
                    },
                    {
                        "scenario": {
                            "Mutant": {
                                "name": "src/lib.rs:20:5: replace > with >=",
                                "file": "src/lib.rs",
                                "function": {"function_name": "f"},
                                "span": {"start": {"line": 20, "column": 5}, "end": {"line": 20, "column": 6}},
                                "replacement": ">=",
                                "genre": "BinaryOperator",
                            }
                        },
                        "summary": "Timeout",
                        "phase_results": [{"phase": "Test", "duration": 1.0}],
                    },
                    {
                        "scenario": {
                            "Mutant": {
                                "name": "src/lib.rs:25:5: delete statement",
                                "file": "src/lib.rs",
                                "function": {"function_name": "f"},
                                "span": {"start": {"line": 25, "column": 5}, "end": {"line": 25, "column": 10}},
                                "replacement": "",
                                "genre": "Delete",
                            }
                        },
                        "summary": "Unviable",
                        "phase_results": [{"phase": "Build", "duration": 0.2}],
                    },
                ]
            }
            outcomes_file.write_text(json.dumps(payload), encoding="utf-8")

            summaries = mutation_runner.parse_cargo_mutants_outcomes(str(outcomes_file), str(root))
            self.assertEqual(len(summaries), 1)
            s = summaries[0]
            self.assertEqual(s.file_path, "src/lib.rs")
            self.assertEqual(s.total, 4)
            self.assertEqual(s.killed, 1)
            self.assertEqual(s.survived, 1)
            self.assertEqual(s.timeout, 1)
            self.assertEqual(s.errors, 1)
            # (1 killed + 1 timeout) / (1 + 1 + 1) = 66.67% (Unviable excluded from score denominator)
            self.assertEqual(s.score, 66.67)
            self.assertEqual(s.duration_sec, 2.2)
            self.assertEqual(len(s.survived_mutants), 1)
            self.assertEqual(s.survived_mutants[0]["line"], 15)
            self.assertEqual(s.survived_mutants[0]["mutated"], "0")
            self.assertTrue(len(s.file_hash) == 16)

            # Baseline failure raises RuntimeError
            outcomes_file.write_text(
                json.dumps({"outcomes": [{"scenario": "Baseline", "summary": "Failure"}]}),
                encoding="utf-8",
            )
            with self.assertRaises(RuntimeError):
                mutation_runner.parse_cargo_mutants_outcomes(str(outcomes_file), str(root))

    def test_main_rust_auto_diff_reports_and_cleans_temp_dirs(self):
        with tempfile.TemporaryDirectory(prefix="ngp_rust_main_") as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text('[package]\nname="demo"\nversion="0.1.0"\n', encoding="utf-8")
            (root / "src").mkdir()
            (root / "src" / "lib.rs").write_text("pub fn f(x: i32) -> i32 { x + 1 }\n", encoding="utf-8")

            fake_diff = (
                "diff --git a/src/lib.rs b/src/lib.rs\n"
                "--- a/src/lib.rs\n"
                "+++ b/src/lib.rs\n"
                "@@ -1,0 +1,1 @@\n"
                "+pub fn f(x: i32) -> i32 { x + 1 }\n"
            )
            seen_temp_dirs = []

            def fake_subprocess_run(cmd, **kwargs):
                if cmd[:2] == ["git", "diff"]:
                    return mock.Mock(returncode=0, stdout=fake_diff, stderr="")
                if len(cmd) >= 2 and cmd[1] == "mutants":
                    out_dir = Path(cmd[cmd.index("--output") + 1])
                    patch_path = Path(cmd[cmd.index("--in-diff") + 1])
                    self.assertTrue(patch_path.is_file())
                    self.assertEqual(patch_path.read_text(encoding="utf-8"), fake_diff)
                    seen_temp_dirs.append(out_dir.parent)
                    mutants_out = out_dir / "mutants.out"
                    mutants_out.mkdir(parents=True, exist_ok=True)
                    (mutants_out / "outcomes.json").write_text(
                        json.dumps(
                            {
                                "outcomes": [
                                    {"scenario": "Baseline", "summary": "Success"},
                                    {
                                        "scenario": {
                                            "Mutant": {
                                                "name": "src/lib.rs:1:27: replace f -> i32 with 0",
                                                "file": "src/lib.rs",
                                                "function": {"function_name": "f"},
                                                "span": {"start": {"line": 1, "column": 27}},
                                                "replacement": "0",
                                                "genre": "FnValue",
                                            }
                                        },
                                        "summary": "MissedMutant",
                                        "phase_results": [{"phase": "Test", "duration": 0.5}],
                                    },
                                ]
                            }
                        ),
                        encoding="utf-8",
                    )
                    return mock.Mock(returncode=2, stdout="", stderr="")
                raise AssertionError(f"Unexpected command: {cmd}")

            rep_json = root / "rust_report.json"
            rep_md = root / "rust_report.md"

            with mock.patch("subprocess.run", side_effect=fake_subprocess_run):
                rc_fail = mutation_runner.main(
                    [
                        "--project-root",
                        str(root),
                        "--diff",
                        "--min-score",
                        "50",
                        "--report-json",
                        str(rep_json),
                        "--report-md",
                        str(rep_md),
                    ]
                )
                self.assertEqual(rc_fail, 1)

                rc_adv = mutation_runner.main(
                    [
                        "--project-root",
                        str(root),
                        "--diff",
                        "--min-score",
                        "50",
                        "--advisory",
                    ]
                )
                self.assertEqual(rc_adv, 0)

            self.assertTrue(rep_json.is_file())
            self.assertTrue(rep_md.is_file())
            data = json.loads(rep_json.read_text(encoding="utf-8"))
            self.assertEqual(data["overall_score"], 0.0)
            self.assertEqual(data["targets"][0]["file_path"], "src/lib.rs")
            self.assertIn("src/lib.rs", rep_md.read_text(encoding="utf-8"))
            # Temporary directories and patch files must be cleaned up
            self.assertEqual(len(seen_temp_dirs), 2)
            for td in seen_temp_dirs:
                self.assertFalse(td.exists(), f"Temp dir was not cleaned up: {td}")

    def test_main_rust_auto_target_dir_with_cargo_toml(self):
        with tempfile.TemporaryDirectory(prefix="ngp_rust_dir_") as tmp:
            root = Path(tmp)
            crate_dir = root / "crates" / "engine"
            (crate_dir / "src").mkdir(parents=True)
            (root / "Cargo.toml").write_text('[workspace]\nmembers = ["crates/engine"]\n', encoding="utf-8")
            (crate_dir / "Cargo.toml").write_text(
                '[package]\nname="engine"\nversion="0.1.0"\n',
                encoding="utf-8",
            )
            (crate_dir / "src" / "lib.rs").write_text("pub fn f() -> bool { true }\n", encoding="utf-8")

            captured_cmds = []

            def fake_run(cmd, **kwargs):
                captured_cmds.append(cmd)
                out_dir = Path(cmd[cmd.index("--output") + 1])
                mutants_out = out_dir / "mutants.out"
                mutants_out.mkdir(parents=True, exist_ok=True)
                (mutants_out / "outcomes.json").write_text(
                    json.dumps({"outcomes": [{"scenario": "Baseline", "summary": "Success"}]}),
                    encoding="utf-8",
                )
                return mock.Mock(returncode=0, stdout="", stderr="")

            with mock.patch("subprocess.run", side_effect=fake_run):
                rc = mutation_runner.main(["--project-root", str(root), "--target", "crates/engine"])
            self.assertEqual(rc, 0)
            self.assertEqual(len(captured_cmds), 1)
            self.assertIn("--package", captured_cmds[0])
            self.assertIn("engine", captured_cmds[0])

    def test_discover_mutants_extra_python_operators(self):
        source = (
            "def compute(a, b, items):\n"
            "    msg = 'val=%s' % a\n"
            "    msg += 'x'\n"
            "    rem = a % b\n"
            "    sq = a ** 2\n"
            "    acc = 0\n"
            "    acc += a\n"
            "    neg = -b\n"
            "    label = 'pos' if a > 0 else 'neg'\n"
            "    for it in items:\n"
            "        if it == 0:\n"
            "            break\n"
            "        continue\n"
            "    return (msg, rem, sq, acc, neg, label)\n"
        )
        mutants = mutation_runner.discover_mutants(source, "ops.py")
        kinds = {m.kind for m in mutants}
        self.assertIn("bin_op", kinds)
        self.assertIn("aug_assign", kinds)
        self.assertIn("unary_usub", kinds)
        self.assertIn("ternary_swap", kinds)
        self.assertIn("loop_control", kinds)

        # Printf '%' and string '+=' must NOT be mutated
        mod_lines = {m.lineno for m in mutants}
        self.assertNotIn(2, mod_lines)
        self.assertNotIn(3, mod_lines)

        for m in mutants:
            compile(mutation_runner.apply_mutant_to_source(source, m), "ops.py", "exec")

    def test_polyglot_mutation_builders_parsers_and_dry_run(self):
        with tempfile.TemporaryDirectory(prefix="ngp_poly_mut_") as tmp:
            root = Path(tmp)

            # 1. Go gremlins JSON parser + command builder + dry-run
            go_dir = root / "go_svc"
            go_dir.mkdir()
            (go_dir / "go.mod").write_text("module example.com/demo\n", encoding="utf-8")
            (go_dir / "calc.go").write_text("package demo\nfunc Add(a, b int) int { return a + b }\n", encoding="utf-8")
            gremlins_json = root / "gremlins.json"
            gremlins_json.write_text(
                json.dumps({
                    "files": [{
                        "fileName": "calc.go",
                        "mutations": [
                            {"line": 2, "column": 30, "type": "ARITHMETIC_BASE", "status": "KILLED"},
                            {"line": 2, "column": 31, "type": "CONDITIONALS_BOUNDARY", "status": "LIVED"},
                            {"line": 3, "column": 1, "type": "INCREMENT_DECREMENT", "status": "TIMED_OUT"},
                            {"line": 4, "column": 1, "type": "NEGATION", "status": "NOT_VIABLE"},
                        ],
                    }]
                }),
                encoding="utf-8",
            )
            g_sums = mutation_runner.parse_gremlins_output(str(gremlins_json), str(go_dir))
            self.assertEqual(len(g_sums), 1)
            self.assertEqual(g_sums[0].killed, 1)
            self.assertEqual(g_sums[0].survived, 1)
            self.assertEqual(g_sums[0].timeout, 1)
            self.assertEqual(g_sums[0].errors, 1)
            self.assertEqual(g_sums[0].score, 66.67)

            go_cmd = mutation_runner.build_go_gremlins_command(str(go_dir), "out.json", diff_ref="main", raw_targets=["./..."])
            self.assertEqual(go_cmd[1:4], ["unleash", "--output", "out.json"])
            self.assertIn("--diff", go_cmd)
            import contextlib, io
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc_go = mutation_runner.main(["--project-root", str(go_dir), "--target", "calc.go", "--dry-run"])
            self.assertEqual(rc_go, 0)
            self.assertIn("Dry-run Engine: go", buf.getvalue())

            # 2. Stryker JSON parser (shared for TS & C#) + command builders + dry-run
            ts_dir = root / "ts_app"
            (ts_dir / "src").mkdir(parents=True)
            (ts_dir / "package.json").write_text('{"name":"demo"}\n', encoding="utf-8")
            (ts_dir / "src" / "app.ts").write_text("export const f = (x: number) => x > 0;\n", encoding="utf-8")
            stryker_json = root / "stryker.json"
            stryker_json.write_text(
                json.dumps({
                    "files": {
                        "src/app.ts": {
                            "mutants": [
                                {"id": "1", "mutatorName": "EqualityOperator", "status": "Killed", "location": {"start": {"line": 1, "column": 33}}, "replacement": ">="},
                                {"id": "2", "mutatorName": "BooleanLiteral", "status": "Survived", "location": {"start": {"line": 1, "column": 35}}, "replacement": "false"},
                                {"id": "3", "mutatorName": "BlockStatement", "status": "Ignored", "location": {"start": {"line": 1, "column": 1}}, "replacement": "{}"},
                            ]
                        }
                    }
                }),
                encoding="utf-8",
            )
            s_sums = mutation_runner.parse_stryker_mutation_report(str(stryker_json), str(ts_dir))
            self.assertEqual(len(s_sums), 1)
            self.assertEqual(s_sums[0].score, 50.0)
            self.assertEqual(s_sums[0].survived_mutants[0]["kind"], "BooleanLiteral")

            ts_cmd = mutation_runner.build_stryker_js_command(str(ts_dir), "rep.json", mutate_files=["src/app.ts"], since_ref="main")
            self.assertIn("stryker", ts_cmd)
            self.assertIn("--since", ts_cmd)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc_ts = mutation_runner.main(["--project-root", str(ts_dir), "--target", "src/app.ts", "--dry-run"])
            self.assertEqual(rc_ts, 0)
            self.assertIn("Dry-run Engine: ts", buf.getvalue())

            cs_dir = root / "cs_app"
            cs_dir.mkdir()
            (cs_dir / "Demo.csproj").write_text("<Project />\n", encoding="utf-8")
            (cs_dir / "Calc.cs").write_text("public class Calc {}\n", encoding="utf-8")
            cs_cmd = mutation_runner.build_stryker_net_command(str(cs_dir), "out", mutate_files=["Calc.cs"], since_ref="main")
            self.assertEqual(cs_cmd[1:3], ["stryker", "--reporter"])
            self.assertIn("--since:main", cs_cmd)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc_cs = mutation_runner.main(["--project-root", str(cs_dir), "--target", "Calc.cs", "--dry-run"])
            self.assertEqual(rc_cs, 0)
            self.assertIn("Dry-run Engine: csharp", buf.getvalue())

    def test_discover_tests_handles_dotted_package_imports_and_patch_strings(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pkg = root / "mypkg"
            pkg.mkdir()
            (pkg / "__init__.py").write_text("", encoding="utf-8")
            (pkg / "helper_mod.py").write_text("def calc(x): return x + 1\n", encoding="utf-8")
            tdir = root / "tests"
            tdir.mkdir()
            (tdir / "test_suite.py").write_text(
                "import unittest\n"
                "from unittest import mock\n"
                "from mypkg import helper_mod\n\n"
                "class T(unittest.TestCase):\n"
                "    def test_hit_patch(self):\n"
                "        with mock.patch('mypkg.helper_mod.calc', return_value=2):\n"
                "            helper_mod.calc(1)\n"
                "    def test_unrelated(self):\n"
                "        self.assertEqual(1, 1)\n",
                encoding="utf-8",
            )
            found = mutation_runner.discover_tests_for_target(str(root), "mypkg/helper_mod.py")
            self.assertEqual(found, ["tests.test_suite.T.test_hit_patch"])

    def test_discover_tests_resolves_sibling_facade_tests(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pkg = root / "ngpowers" / "sdlc"
            pkg.mkdir(parents=True)
            (pkg / "__init__.py").write_text("", encoding="utf-8")
            (pkg / "worktree_sub.py").write_text("def helper(): return 1\n", encoding="utf-8")
            (pkg / "worktree.py").write_text(
                "from ngpowers.sdlc.worktree_sub import helper\n"
                "def facade_fn(): return helper()\n",
                encoding="utf-8",
            )
            tdir = root / "tests"
            tdir.mkdir()
            (tdir / "test_worktree_facade.py").write_text(
                "import unittest\n"
                "from ngpowers.sdlc import worktree\n\n"
                "class T(unittest.TestCase):\n"
                "    def test_facade(self):\n"
                "        self.assertEqual(worktree.facade_fn(), 1)\n",
                encoding="utf-8",
            )
            found = mutation_runner.discover_tests_for_target(str(root), "ngpowers/sdlc/worktree_sub.py")
            self.assertEqual(found, ["tests/test_worktree_facade.py"])

    def test_get_untracked_python_files_for_diff_mode(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            subprocess.run(["git", "init"], cwd=str(root), check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=str(root), check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=str(root), check=True)
            tracked = root / "tracked.py"
            tracked.write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "tracked.py"], cwd=str(root), check=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=str(root), check=True, capture_output=True)

            pkg = root / "ngpowers"
            pkg.mkdir()
            new_mod = pkg / "new_mod.py"
            new_mod.write_text("def f(a):\n    return a + 1\n", encoding="utf-8")

            changed_diff = mutation_runner.get_git_changed_lines(str(root), "diff")
            self.assertEqual(changed_diff.get("ngpowers/new_mod.py"), {1, 2})
            changed_staged = mutation_runner.get_git_changed_lines(str(root), "staged")
            self.assertNotIn("ngpowers/new_mod.py", changed_staged)

    def test_budget_exhausted_after_baseline_raises_time_budget_and_prints_na(self):
        import contextlib
        import io
        import time as _time

        with tempfile.TemporaryDirectory(prefix="ngp_budget_na_") as tmp:
            root = Path(tmp)
            (root / "tests").mkdir()
            target = root / "calc.py"
            original = "def add(x, y):\n    return x + y\n"
            target.write_text(original, encoding="utf-8")
            (root / "tests" / "test_calc.py").write_text(
                "import sys, time, unittest\n"
                "from pathlib import Path\n"
                "sys.path.insert(0, str(Path(__file__).resolve().parent.parent))\n"
                "import calc\n"
                "class T(unittest.TestCase):\n"
                "    def test_add(self):\n"
                "        time.sleep(0.05)\n"
                "        self.assertEqual(calc.add(2, 3), 5)\n",
                encoding="utf-8",
            )

            # 1. Direct call where deadline expires before running any mutant after baseline
            with mock.patch(
                "ngpowers.quality.mutation_runner._run_test_suite",
                return_value=("PASS", 2.0, ""),
            ):
                with self.assertRaises(mutation_runner.TimeBudgetExceeded):
                    mutation_runner.run_mutations_for_file(
                        project_root=str(root),
                        target_rel="calc.py",
                        test_files=["tests/test_calc.py"],
                        min_timeout=1.0,
                        deadline=_time.monotonic() + 0.5,
                    )
            self.assertEqual(target.read_text(encoding="utf-8"), original)

            # 2. main() prints N/A instead of 100.00% and sets overall_score=None in JSON
            rep_json = root / "budget_report.json"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = mutation_runner.main(
                    [
                        "--project-root", str(root),
                        "--target", "calc.py",
                        "--max-duration", "0.01",
                        "--report-json", str(rep_json),
                    ]
                )
            self.assertEqual(rc, 0)
            self.assertIn("Overall Score: N/A", buf.getvalue())
            data = json.loads(rep_json.read_text(encoding="utf-8"))
            self.assertIsNone(data["overall_score"])
            self.assertTrue(data["time_budget_exhausted"])

    def test_foreign_pythonpath_tests_package_does_not_shadow_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "target_proj"
            (root / "tests").mkdir(parents=True)
            foreign = Path(tmp) / "foreign_fw"
            (foreign / "tests").mkdir(parents=True)
            (foreign / "tests" / "__init__.py").write_text("", encoding="utf-8")

            target = root / "calc.py"
            target.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
            (root / "tests" / "test_calc.py").write_text(
                "import unittest, calc\n"
                "class T(unittest.TestCase):\n"
                "    def test_add(self):\n"
                "        self.assertEqual(calc.add(2, 3), 5)\n",
                encoding="utf-8",
            )

            with mock.patch.dict(os.environ, {"PYTHONPATH": str(foreign)}):
                summary = mutation_runner.run_mutations_for_file(
                    project_root=str(root),
                    target_rel="calc.py",
                    test_files=["tests/test_calc.py"],
                    min_timeout=5.0,
                )
            self.assertEqual(summary.total, 1)
            self.assertEqual(summary.killed, 1)

    def test_multiline_disable_marker_on_any_line(self):
        for marker in ("# mutate: disable", "# pragma: no mutate", "# no-mutate"):
            # Opening line
            src_open = (
                "def f(a, b, c):\n"
                f"    if (  {marker}\n"
                "        a > 0\n"
                "        and b > 0\n"
                "    ):\n"
                "        return c + 1\n"
                "    return 0\n"
            )
            muts_open = mutation_runner.discover_mutants(src_open, "ml.py")
            self.assertTrue(all(m.lineno == 6 for m in muts_open), f"open failed for {marker}: {muts_open}")

            # Middle line
            src_mid = (
                "def f(a, b, c):\n"
                "    if (\n"
                f"        a > 0  {marker}\n"
                "        and b > 0\n"
                "    ):\n"
                "        return c + 1\n"
                "    return 0\n"
            )
            muts_mid = mutation_runner.discover_mutants(src_mid, "ml.py")
            self.assertFalse(any(m.kind == "bool_op" for m in muts_mid), f"mid bool_op failed for {marker}: {muts_mid}")
            self.assertTrue(any(m.lineno == 6 for m in muts_mid))

            # Closing line of boolean expression
            src_close = (
                "def f(a, b, c):\n"
                "    if (\n"
                "        a > 0\n"
                f"        and b > 0  {marker}\n"
                "    ):\n"
                "        return c + 1\n"
                "    return 0\n"
            )
            muts_close = mutation_runner.discover_mutants(src_close, "ml.py")
            self.assertFalse(any(m.kind == "bool_op" for m in muts_close), f"close bool_op failed for {marker}: {muts_close}")
            self.assertTrue(any(m.lineno == 6 for m in muts_close))

    def test_diff_mode_applies_config_target_min_score_and_cli_override(self):
        with tempfile.TemporaryDirectory(prefix="ngp_diff_min_") as td:
            root = Path(td)
            subprocess.run(["git", "init"], cwd=str(root), check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=str(root), check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=str(root), check=True)

            (root / "tests").mkdir()
            (root / ".ngpowers").mkdir()
            (root / ".ngpowers" / "mutation.yml").write_text(
                'version: "1.0"\n'
                'test_runner: "unittest"\n'
                "targets:\n"
                '  - path: "calc.py"\n'
                '    tests: ["tests/test_calc.py"]\n'
                "    min_score: 80.0\n",
                encoding="utf-8",
            )
            calc = root / "calc.py"
            calc.write_text("def discount(amount):\n    return amount\n", encoding="utf-8")
            (root / "tests" / "test_calc.py").write_text(
                "import sys, unittest\n"
                "from pathlib import Path\n"
                "sys.path.insert(0, str(Path(__file__).resolve().parent.parent))\n"
                "import calc\n"
                "class T(unittest.TestCase):\n"
                "    def test_basic(self):\n"
                "        self.assertEqual(calc.discount(200), 190)\n"
                "        self.assertEqual(calc.discount(50), 50)\n",
                encoding="utf-8",
            )
            subprocess.run(["git", "add", "."], cwd=str(root), check=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=str(root), check=True, capture_output=True)

            # Modify calc.py so score on diff is 50% (>= -> > survives, - -> + killed)
            calc.write_text(
                "def discount(amount):\n"
                "    if amount >= 100:\n"
                "        return amount - 10\n"
                "    return amount\n",
                encoding="utf-8",
            )

            rc_cfg = mutation_runner.main(["--project-root", str(root), "--diff", "--no-cache"])
            self.assertEqual(rc_cfg, 1)

            rc_override = mutation_runner.main(
                ["--project-root", str(root), "--diff", "--min-score", "40", "--no-cache"]
            )
            self.assertEqual(rc_override, 0)

    def test_python_dry_run_prints_targets_scope_and_tests(self):
        import contextlib
        import io

        with tempfile.TemporaryDirectory(prefix="ngp_py_dry_") as td:
            root = Path(td)
            (root / "tests").mkdir()
            (root / "calc.py").write_text("def f(x):\n    return x + 1\n", encoding="utf-8")
            (root / "tests" / "test_calc.py").write_text("import unittest\n", encoding="utf-8")

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = mutation_runner.main(["--project-root", str(root), "--target", "calc.py", "--dry-run"])
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn("Dry-run Engine: python | Targets: 1", out)
            self.assertIn("calc.py", out)
            self.assertIn("(full file)", out)
            self.assertIn("tests/test_calc.py", out)

    def test_mixed_polyglot_diff_includes_untracked_python_in_hybrid_repo(self):
        import contextlib
        import io

        with tempfile.TemporaryDirectory(prefix="ngp_hybrid_") as td:
            root = Path(td)
            subprocess.run(["git", "init"], cwd=str(root), check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=str(root), check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=str(root), check=True)

            (root / "pyproject.toml").write_text('[project]\nname = "hybrid"\n', encoding="utf-8")
            app_ts = root / "app.ts"
            app_ts.write_text("export const x = 1;\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=str(root), check=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=str(root), check=True, capture_output=True)

            # Tracked TS edit + new untracked Python module
            app_ts.write_text("export const x = 2;\n", encoding="utf-8")
            (root / "new_mod.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
            (root / "tests").mkdir()
            (root / "tests" / "test_new_mod.py").write_text("import unittest\n", encoding="utf-8")

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = mutation_runner.main(["--project-root", str(root), "--diff", "--dry-run"])
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn("Dry-run Engine: python | Targets: 1", out)
            self.assertIn("new_mod.py", out)

    def test_go_gremlins_schemata_opt_in_via_flag_config_and_env(self):
        import contextlib
        import io

        with tempfile.TemporaryDirectory(prefix="ngp_go_sch_") as td:
            root = Path(td)
            (root / "go.mod").write_text("module example.com/demo\n", encoding="utf-8")
            (root / "calc.go").write_text("package demo\nfunc Add(a, b int) int { return a + b }\n", encoding="utf-8")

            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("NGPOWERS_GO_SCHEMATA", None)
                cmd_off = mutation_runner.build_go_gremlins_command(str(root), "out.json", use_schemata=False)
                self.assertEqual(cmd_off[1:4], ["unleash", "--output", "out.json"])
                self.assertNotIn("--schemata", cmd_off)

                cmd_on = mutation_runner.build_go_gremlins_command(str(root), "out.json", use_schemata=True)
                self.assertEqual(cmd_on[1:4], ["unleash", "--output", "out.json"])
                self.assertIn("--schemata", cmd_on)

                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = mutation_runner.main(
                        ["--project-root", str(root), "--target", "calc.go", "--go-schemata", "--dry-run"]
                    )
                self.assertEqual(rc, 0)
                self.assertIn("--schemata", buf.getvalue())

            with mock.patch.dict(os.environ, {"NGPOWERS_GO_SCHEMATA": "1"}, clear=False):
                cmd_env = mutation_runner.build_go_gremlins_command(str(root), "out.json")
                self.assertIn("--schemata", cmd_env)

            (root / ".ngpowers").mkdir()
            (root / ".ngpowers" / "mutation.yml").write_text("go_schemata: true\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("NGPOWERS_GO_SCHEMATA", None)
                buf_cfg = io.StringIO()
                with contextlib.redirect_stdout(buf_cfg):
                    rc_cfg = mutation_runner.main(
                        ["--project-root", str(root), "--target", "calc.go", "--dry-run"]
                    )
                self.assertEqual(rc_cfg, 0)
                self.assertIn("--schemata", buf_cfg.getvalue())


if __name__ == "__main__":
    unittest.main()

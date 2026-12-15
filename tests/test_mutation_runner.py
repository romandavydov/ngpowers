import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "skills" / "ngpowers-mutation-testing" / "scripts"))

import mutation_runner


class TestMutationRunner(unittest.TestCase):
    def test_discover_mutants_operators_and_exclusions(self):
        source = (
            "# Комментарий с кириллицей для проверки UTF-8 смещений\n"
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

            import time as _time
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

            # Also verify partial mutant loop termination keeps totals consistent
            summary_partial = mutation_runner.run_mutations_for_file(
                project_root=str(root),
                target_rel="slow.py",
                test_files=["tests/test_slow.py"],
                min_timeout=5.0,
                deadline=_time.monotonic() + 1.5,
            )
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


if __name__ == "__main__":
    unittest.main()

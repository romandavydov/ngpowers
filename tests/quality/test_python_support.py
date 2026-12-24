#!/usr/bin/env python3
"""
Unit and integration tests for NGPowers Python ecosystem support:
- skills/ngpowers-python (SKILL.md, references/, description budget)
- ngpowers/quality/triage_python.py (routing, parsers, help, coverage args, missing tools)
- profile_manager.detect_repo_profile Python manifest/lockfile coverage
- traceability_engine.TestScanner decorator window for Python tests
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ngpowers.cli import profile_manager
from ngpowers.cli.main import resolve_module_target
from ngpowers.quality import codebase_audit, enforce_test_coverage, mutation_runner, triage_python, triage_security
from ngpowers.specs.traceability_engine import TestScanner


class TestPythonSupport(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.mkdtemp(prefix="ngp_test_python_")

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_skill_package_and_progressive_disclosure_integrity(self) -> None:
        skill_dir = ROOT / "skills" / "ngpowers-python"
        skill_md = skill_dir / "SKILL.md"
        self.assertTrue(skill_md.is_file(), "SKILL.md must exist in skills/ngpowers-python")

        content = skill_md.read_text(encoding="utf-8")
        lines = content.splitlines()
        self.assertTrue(content.startswith("---\nname: ngpowers-python"))
        self.assertLessEqual(len(lines), 180, "SKILL.md should stay <= 180 lines")

        fm_match = re.match(r"^---\r?\n(.*?)\r?\n---", content, re.DOTALL)
        self.assertIsNotNone(fm_match)
        desc_line = [ln for ln in fm_match.group(1).splitlines() if ln.startswith("description:")][0]
        desc_raw = desc_line.split(":", 1)[1].strip().strip("'\"")
        self.assertLessEqual(len(desc_raw.encode("utf-8")), 200)
        self.assertNotIn("<", desc_raw)
        self.assertNotIn(">", desc_raw)

        for ref_name in ("async-typing-and-architecture.md", "testing-pyramid.md"):
            self.assertTrue((skill_dir / "references" / ref_name).is_file(), f"Missing reference: {ref_name}")

        self.assertIn("--runner pytest", content)
        self.assertEqual(resolve_module_target("triage-python", framework_root=str(ROOT)), "ngpowers.quality.triage_python")

    def test_triage_python_help_has_no_py_leakage(self) -> None:
        buf = io.StringIO()
        with mock.patch.object(sys, "argv", ["ngpowers triage-python", "--help"]):
            with redirect_stdout(buf):
                with self.assertRaises(SystemExit) as ctx:
                    triage_python.main()
        self.assertEqual(ctx.exception.code, 0)
        out = buf.getvalue()
        self.assertIn("ngpowers triage-python", out)
        self.assertNotIn(".py", out)

    def test_triage_python_strip_wrapper_args_and_commands(self) -> None:
        with_cov, runner, extra = triage_python._strip_wrapper_args(
            ["--with-coverage", "--runner", "pytest", "--", "-k", "order"]
        )
        self.assertTrue(with_cov)
        self.assertEqual(runner, "pytest")
        self.assertEqual(extra, ["-k", "order"])

        cmd = triage_python.build_python_command(
            "test",
            "pytest",
            ["-k", "order"],
            with_cov=True,
            has_coverage_mod=True,
        )
        self.assertEqual(cmd, [sys.executable, "-m", "coverage", "run", "-m", "pytest", "-q", "--tb=short", "-k", "order"])

        cmd_unit = triage_python.build_python_command("test", "unittest", [], with_cov=False, has_coverage_mod=False)
        self.assertEqual(cmd_unit, [sys.executable, "-m", "unittest", "discover", "-s", "tests"])

        cmd_ty = triage_python.build_python_command("check", "ty", [])
        self.assertEqual(cmd_ty, ["ty", "check", "--output-format=concise"])

    def test_triage_python_parsers(self) -> None:
        ruff_payload = json.dumps([
            {"filename": "src/app.py", "location": {"row": 12}, "code": "F401", "message": "unused import"},
            {"filename": "src/app.py", "location": {"row": 12}, "code": "F401", "message": "unused import"},
        ])
        ruff_errs = triage_python.parse_ruff_json(ruff_payload)
        self.assertEqual(len(ruff_errs), 1)
        self.assertEqual(ruff_errs[0], {"file": "src/app.py", "line": 12, "code": "F401", "message": "unused import"})

        fmt_errs = triage_python.parse_ruff_format_output("Would reformat: src/app.py\n1 file would be reformatted\n")
        self.assertEqual(fmt_errs[0]["file"], "src/app.py")
        self.assertEqual(fmt_errs[0]["code"], "format")

        f8_errs = triage_python.parse_flake8_output("src/old.py:7:1: E302 expected 2 blank lines")
        self.assertEqual(f8_errs[0]["code"], "E302")
        self.assertEqual(f8_errs[0]["line"], 7)

        ty_errs = triage_python.parse_ty_output(
            "src/svc.py:42:5: error[invalid-assignment] Object of type `str` is not assignable to `int`\n"
            "src/svc.py:50:1: warning[unused-ignore] Unused ignore\n"
        )
        self.assertEqual(len(ty_errs), 1)
        self.assertEqual(ty_errs[0]["code"], "invalid-assignment")
        self.assertEqual(ty_errs[0]["line"], 42)

        pyrefly_errs = triage_python.parse_pyrefly_output(
            "ERROR `str` is not assignable to `int` [bad-assignment]\n --> src/svc.py:19:5\n"
        )
        self.assertEqual(len(pyrefly_errs), 1)
        self.assertEqual(pyrefly_errs[0]["file"], "src/svc.py")
        self.assertEqual(pyrefly_errs[0]["line"], 19)
        self.assertEqual(pyrefly_errs[0]["code"], "bad-assignment")

        mypy_errs = triage_python.parse_mypy_output(
            "src/svc.py:9: error: Incompatible return value type [return-value]\n"
        )
        self.assertEqual(mypy_errs[0]["code"], "return-value")
        self.assertEqual(mypy_errs[0]["line"], 9)

        pyright_payload = json.dumps({
            "generalDiagnostics": [
                {
                    "file": "src/api.py",
                    "severity": "error",
                    "rule": "reportReturnType",
                    "message": "Type str cannot be assigned to int",
                    "range": {"start": {"line": 4, "character": 0}},
                },
                {
                    "file": "src/api.py",
                    "severity": "warning",
                    "rule": "reportUnusedVariable",
                    "message": "unused",
                    "range": {"start": {"line": 8, "character": 0}},
                },
            ]
        })
        pr_errs = triage_python.parse_pyright_json(pyright_payload)
        self.assertEqual(len(pr_errs), 1)
        self.assertEqual(pr_errs[0]["line"], 5)
        self.assertEqual(pr_errs[0]["code"], "reportReturnType")

        pt_errs = triage_python.parse_pytest_output(
            "FAILED tests/test_orders.py::test_total - AssertionError: assert 1 == 2\n"
        )
        self.assertEqual(len(pt_errs), 1)
        self.assertEqual(pt_errs[0]["file"], "tests/test_orders.py")
        self.assertEqual(pt_errs[0]["code"], "pytest")

        ut_out = (
            "======================================================================\n"
            "FAIL: test_total (tests.test_orders.TestOrders.test_total)\n"
            "----------------------------------------------------------------------\n"
            "Traceback (most recent call last):\n"
            '  File "tests/test_orders.py", line 25, in test_total\n'
            "    self.assertEqual(1, 2)\n"
            "AssertionError: 1 != 2\n"
            "----------------------------------------------------------------------\n"
            "Ran 1 test in 0.001s\n"
        )
        ut_errs = triage_python.parse_unittest_output("", ut_out)
        self.assertEqual(len(ut_errs), 1)
        self.assertEqual(ut_errs[0]["file"], "tests/test_orders.py")
        self.assertEqual(ut_errs[0]["line"], 25)
        self.assertIn("AssertionError: 1 != 2", ut_errs[0]["message"])

    def test_triage_python_tool_not_installed_exits_one(self) -> None:
        buf = io.StringIO()
        with mock.patch.object(triage_python.shutil, "which", return_value=None):
            with mock.patch.object(sys, "argv", ["ngpowers triage-python", "check"]):
                with redirect_stdout(buf):
                    with self.assertRaises(SystemExit) as ctx:
                        triage_python.main()
        self.assertEqual(ctx.exception.code, 1)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["status"], "tool_not_installed")
        self.assertEqual(payload["mode"], "check")

    def test_profile_manager_detects_modern_python_manifests(self) -> None:
        for fname in ("uv.lock", "pylock.toml", "poetry.lock", "setup.py", "setup.cfg", "Pipfile", "requirements-dev.txt"):
            with self.subTest(manifest=fname):
                proj = Path(self.temp_dir) / f"proj_{fname.replace('.', '_')}"
                proj.mkdir(parents=True, exist_ok=True)
                (proj / fname).write_text("pytest==9.0.0\n", encoding="utf-8")
                prof = profile_manager.detect_repo_profile(str(proj))
                self.assertIn("python", prof["detected_stacks"], f"Failed to detect python for {fname}")

    def test_traceability_scanner_preserves_scenario_above_eight_decorators(self) -> None:
        test_file = Path(self.temp_dir) / "test_many_decorators.py"
        test_file.write_text(
            "# @scenario: SCN-PY-01\n"
            "# @rev: 1.0.0\n"
            "@dec1\n"
            "@dec2\n"
            "@dec3\n"
            "@dec4\n"
            "@dec5\n"
            "@dec6\n"
            "@dec7\n"
            "@dec8\n"
            "def test_decorated_case():\n"
            "    assert 1 == 1\n",
            encoding="utf-8",
        )
        refs = TestScanner.scan_file(str(test_file), self.temp_dir)
        self.assertEqual(len(refs), 1)
        self.assertEqual(refs[0].scenario_id, "SCN-PY-01")
        self.assertEqual(refs[0].revision, "1.0.0")
        self.assertEqual(refs[0].assertions_count, 1)

    def test_resolve_test_runner_conservative_auto_detection(self) -> None:
        pure_ut = Path(self.temp_dir) / "pure_ut"
        pure_ut.mkdir(parents=True, exist_ok=True)
        (pure_ut / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
        with mock.patch.object(triage_python, "_has_module", return_value=True):
            self.assertEqual(triage_python.resolve_test_runner(str(pure_ut), "auto"), "unittest")

        pytest_proj = Path(self.temp_dir) / "pytest_proj"
        pytest_proj.mkdir(parents=True, exist_ok=True)
        (pytest_proj / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
        with mock.patch.object(triage_python, "_has_module", return_value=True):
            self.assertEqual(triage_python.resolve_test_runner(str(pytest_proj), "auto"), "pytest")

        pp_pytest = Path(self.temp_dir) / "pp_pytest"
        pp_pytest.mkdir(parents=True, exist_ok=True)
        (pp_pytest / "pyproject.toml").write_text(
            '[project]\nname = "demo"\n[project.optional-dependencies]\ndev = ["pytest>=8"]\n',
            encoding="utf-8",
        )
        with mock.patch.object(triage_python, "_has_module", return_value=True):
            self.assertEqual(triage_python.resolve_test_runner(str(pp_pytest), "auto"), "pytest")

        cf_proj = Path(self.temp_dir) / "cf_proj"
        (cf_proj / "tests").mkdir(parents=True, exist_ok=True)
        (cf_proj / "tests" / "conftest.py").write_text("", encoding="utf-8")
        with mock.patch.object(triage_python, "_has_module", return_value=True):
            self.assertEqual(triage_python.resolve_test_runner(str(cf_proj), "auto"), "pytest")
        with mock.patch.object(triage_python, "_has_module", return_value=False):
            self.assertEqual(triage_python.resolve_test_runner(str(cf_proj), "auto"), "unittest")

    def test_triage_security_and_codebase_audit_detect_modern_python_manifests(self) -> None:
        for fname in ("uv.lock", "pylock.toml", "poetry.lock", "requirements-dev.txt"):
            with self.subTest(scanner_manifest=fname):
                proj = Path(self.temp_dir) / f"sec_{fname.replace('.', '_')}"
                proj.mkdir(parents=True, exist_ok=True)
                (proj / fname).write_text("pkg==1.0.0\n", encoding="utf-8")
                scanners = triage_security.detect_applicable_scanners(str(proj))
                self.assertIn("bandit", scanners)
                self.assertIn("pip-audit", scanners)

        for fname in ("uv.lock", "pylock.toml"):
            with self.subTest(audit_manifest=fname):
                proj = Path(self.temp_dir) / f"aud_{fname.replace('.', '_')}"
                proj.mkdir(parents=True, exist_ok=True)
                (proj / fname).write_text("pkg==1.0.0\n", encoding="utf-8")
                stacks = codebase_audit.detect_stacks(proj, [("root", proj)])
                self.assertIn("python", stacks)

    def test_enforce_test_coverage_auto_selects_pytest_and_unittest(self) -> None:
        proj = Path(self.temp_dir) / "cov_proj"
        (proj / "tests").mkdir(parents=True, exist_ok=True)
        (proj / "tests" / "test_demo.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
        (proj / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")

        captured = []

        def fake_run(cmd, cwd=None, env=None):
            captured.append(cmd)
            return True, "", ""

        with mock.patch.object(triage_python, "_has_module", return_value=True):
            with mock.patch.object(enforce_test_coverage, "run_cmd", side_effect=fake_run):
                enforce_test_coverage.measure_coverage(str(proj), with_coverage=False)
        self.assertTrue(any(cmd[:3] == [sys.executable, "-m", "pytest"] for cmd in captured), f"Unexpected cmds: {captured}")

        captured.clear()
        (proj / "pytest.ini").unlink()
        with mock.patch.object(triage_python, "_has_module", return_value=True):
            with mock.patch.object(enforce_test_coverage, "run_cmd", side_effect=fake_run):
                enforce_test_coverage.measure_coverage(str(proj), with_coverage=False)
        self.assertTrue(any(cmd[:3] == [sys.executable, "-m", "unittest"] for cmd in captured), f"Unexpected cmds: {captured}")

    def test_mutation_runner_defaults_to_auto_and_resolves_runner(self) -> None:
        proj = Path(self.temp_dir) / "mut_proj"
        proj.mkdir(parents=True, exist_ok=True)
        (proj / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
        (proj / "mod.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")

        fake_summary = mutation_runner.TargetSummary(
            file_path="mod.py",
            total=0,
            killed=0,
            survived=0,
            timeout=0,
            errors=0,
            score=100.0,
            duration_sec=0.01,
            survived_mutants=[],
            file_hash="abc123",
        )
        with mock.patch.object(triage_python, "_has_module", return_value=True):
            with mock.patch.object(mutation_runner, "discover_tests_for_target", return_value=[]) as mock_discover:
                with mock.patch.object(mutation_runner, "run_mutations_for_file", return_value=fake_summary) as mock_run:
                    buf = io.StringIO()
                    with redirect_stdout(buf):
                        rc = mutation_runner.main(["--project-root", str(proj), "--target", "mod.py"])
        self.assertEqual(rc, 0)
        self.assertEqual(mock_discover.call_args.kwargs.get("test_runner"), "pytest")
        self.assertEqual(mock_run.call_args.kwargs.get("test_runner"), "pytest")

        (proj / "pytest.ini").unlink()
        with mock.patch.object(triage_python, "_has_module", return_value=True):
            with mock.patch.object(mutation_runner, "discover_tests_for_target", return_value=[]) as mock_discover:
                with mock.patch.object(mutation_runner, "run_mutations_for_file", return_value=fake_summary) as mock_run:
                    buf = io.StringIO()
                    with redirect_stdout(buf):
                        rc = mutation_runner.main(["--project-root", str(proj), "--target", "mod.py"])
        self.assertEqual(rc, 0)
        self.assertEqual(mock_discover.call_args.kwargs.get("test_runner"), "unittest")
        self.assertEqual(mock_run.call_args.kwargs.get("test_runner"), "unittest")

    def test_triage_python_dir_flag_forwards_cwd(self) -> None:
        target = Path(self.temp_dir) / "py_target"
        target.mkdir(parents=True, exist_ok=True)
        buf = io.StringIO()
        with mock.patch.object(sys, "argv", ["ngpowers triage-python", "lint", "--dir", str(target)]), \
             mock.patch.object(triage_python, "resolve_lint_tool", return_value="ruff") as mock_tool, \
             mock.patch.object(triage_python, "run_command", return_value=(0, "[]", "")) as mock_run, \
             redirect_stdout(buf):
            with self.assertRaises(SystemExit) as cm:
                triage_python.main()
        self.assertEqual(cm.exception.code, 0)
        mock_tool.assert_called_once_with(str(target.resolve()))
        self.assertEqual(mock_run.call_args.kwargs.get("cwd"), str(target.resolve()))


if __name__ == "__main__":
    unittest.main()

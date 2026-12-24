import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
for rel_p in (
    ""
):
    abs_p = str(ROOT / rel_p)
    if abs_p not in sys.path:
        sys.path.insert(0, abs_p)

import ngpowers.quality.enforce_test_coverage as etc
from ngpowers.quality import mutation_runner
import ngpowers.cli.main as ngpowers_cli
from ngpowers.quality import qa_verdict
from ngpowers.core import state_db
from ngpowers.quality import triage_csharp
from ngpowers.quality import triage_go
from ngpowers.quality import triage_rust
from ngpowers.specs import validate_api_contract
import ngpowers.quality.validate_test_honesty as vth
from ngpowers.specs import validate_verify


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=check,
    )


def _init_repo(repo_dir: Path, files: dict[str, str], branch: str = "main") -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    _git(repo_dir, "init", "-b", branch)
    _git(repo_dir, "config", "user.email", "test@ngpowers.local")
    _git(repo_dir, "config", "user.name", "NGPowers Test")
    for rel, content in files.items():
        fp = repo_dir / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")
    _git(repo_dir, "add", "-A")
    _git(repo_dir, "commit", "-m", "init")


class TestPhase6QaDx(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_p6_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_state_db_flaky_test_tracking(self):
        db_p = str(self.tmp / "state.db")
        db = state_db.StateDB(db_p)
        db.init_task("TASK-FLK", "feat/TASK-FLK")
        db.record_test_run("TASK-FLK", "test_checkout", "failed", tier="e2e", duration_ms=420, commit_sha="abc123")
        db.record_test_run("TASK-FLK", "test_checkout", "passed", tier="e2e", duration_ms=390, commit_sha="abc123")
        db.record_test_run("TASK-FLK", "test_stable", "passed", tier="unit", duration_ms=15, commit_sha="abc123")
        db.record_test_run("TASK-FLK", "test_stable", "passed", tier="unit", duration_ms=12, commit_sha="abc123")

        flaky = db.get_flaky_candidates(task_id="TASK-FLK", commit_sha="abc123")
        self.assertEqual(len(flaky), 1)
        self.assertEqual(flaky[0]["test_id"], "test_checkout")
        self.assertEqual(flaky[0]["classification"], "FLAKY_CANDIDATE")
        self.assertEqual(flaky[0]["passed_count"], 1)
        self.assertEqual(flaky[0]["failed_count"], 1)
        db.close()

    def test_honesty_cross_file_helpers_custom_helpers_and_pre_commit_gate(self):
        repo = self.tmp / "honesty_p6"
        _init_repo(
            repo,
            {
                ".ngpowers/config.yml": (
                    'version: "2.0"\n'
                    'worktrees:\n  mandatory: false\n'
                    'test_honesty:\n'
                    '  custom_assert_helpers: ["checkoutPage.shouldShowDone"]\n'
                ),
                "tests/conftest.py": "def verify_order_total(val):\n    assert val > 0\n",
                "web/checkout.page.ts": (
                    "export class CheckoutPage {\n"
                    "  async verifyReceipt() { expect(true).toBeDefined(); }\n"
                    "}\n"
                ),
                "tests/test_orders.py": (
                    "import unittest\n"
                    "from conftest import verify_order_total\n"
                    "class T(unittest.TestCase):\n"
                    "    def test_conftest_helper(self):\n"
                    "        verify_order_total(10)\n"
                ),
                "web/orders.test.ts": (
                    "test('page object and custom helper', () => {\n"
                    "  checkoutPage.shouldShowDone();\n"
                    "});\n"
                ),
            },
        )
        res = vth.run_audit(str(repo), [], diff_only=False)
        self.assertTrue(res["passed"], res)

        # Stage dishonest test while leaving another unstaged dirty test -> pre-commit blocks ONLY staged file
        bad_staged = repo / "tests" / "test_staged_bad.py"
        bad_staged.write_text(
            "import unittest\nclass S(unittest.TestCase):\n    def test_empty(self): _ = 1\n",
            encoding="utf-8",
        )
        wip_unstaged = repo / "tests" / "test_wip_unstaged.py"
        wip_unstaged.write_text(
            "import unittest\nclass W(unittest.TestCase):\n    def test_empty_wip(self): _ = 2\n",
            encoding="utf-8",
        )
        _git(repo, "add", "tests/test_staged_bad.py")
        gate_script = ROOT / "ngpowers" / "quality" / "pre_commit_gate.py"
        proc = subprocess.run(
            [sys.executable, str(gate_script)],
            cwd=str(repo),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("test_staged_bad.py", proc.stderr)
        self.assertNotIn("test_wip_unstaged.py", proc.stderr)

        # Fix staged file -> pre-commit passes even though unstaged WIP still has 0 asserts
        bad_staged.write_text(
            "import unittest\nclass S(unittest.TestCase):\n    def test_ok(self):\n        x = 1\n        self.assertEqual(x, 1)\n",
            encoding="utf-8",
        )
        _git(repo, "add", "tests/test_staged_bad.py")
        proc_ok = subprocess.run(
            [sys.executable, str(gate_script)],
            cwd=str(repo),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(proc_ok.returncode, 0, proc_ok.stdout + proc_ok.stderr)

    def test_cache_coverage_capture_and_triage_flags(self):
        repo = self.tmp / "cov_cache"
        _init_repo(
            repo,
            {
                ".ngpowers/config.yml": 'version: "2.0"\nverify:\n  min_test_coverage: 50.0\n  min_diff_coverage: 80.0\n',
                "src/Calc.cs": "public class Calc {\n  public int Add(int a, int b) => a + b;\n}\n",
                "tests/CalcTests.cs": "public class CalcTests {}\n",
            },
        )
        (repo / "src" / "Calc.cs").write_text(
            "public class Calc {\n  public int Add(int a, int b) => a + b + 1;\n}\n",
            encoding="utf-8",
        )
        cob_dir = repo / ".ngpowers" / "cache" / "coverage" / "run-guid-1"
        cob_dir.mkdir(parents=True)
        (cob_dir / "coverage.cobertura.xml").write_text(
            '<?xml version="1.0" ?>'
            '<coverage line-rate="0.90"><packages><package name="src"><classes>'
            '<class filename="src/Calc.cs"><lines><line number="2" hits="4"/></lines></class>'
            '</classes></package></packages></coverage>',
            encoding="utf-8",
        )
        cov_res = etc.measure_coverage(str(repo), run_python_tests=False)
        self.assertEqual(cov_res["measurement_type"], "measured_report")
        self.assertEqual(cov_res["python_coverage"], 90.0)
        self.assertTrue(cov_res["diff_coverage"]["available"])
        self.assertEqual(cov_res["diff_coverage"]["percentage"], 100.0)

        # Verify triage command builders for --with-coverage
        go_cmd = triage_go.build_go_test_command(["--with-coverage", "./pkg/..."], project_root=str(repo))
        self.assertTrue(any(a.startswith("-coverprofile=") and ".ngpowers/cache/coverage/coverage.out" in a for a in go_cmd))

        with mock.patch.object(triage_csharp, "has_dotnet_sdk", return_value=True), mock.patch("shutil.which", return_value="dotnet"):
            plan = triage_csharp.resolve_execution_plan("test", ["--with-coverage"], cwd=str(repo))
            self.assertIsNotNone(plan)
            self.assertIn("--collect:XPlat Code Coverage", plan[0])
            self.assertIn("--results-directory", plan[0])

        def _fake_which(tool):
            return f"/usr/bin/{tool}" if tool in ("cargo", "cargo-llvm-cov") else None

        with mock.patch("shutil.which", side_effect=_fake_which):
            rs_cmd = triage_rust.build_cargo_command("test", ["--with-coverage"], cwd=str(repo))
            self.assertEqual(rs_cmd[1:3], ["llvm-cov", "--lcov"])

    def test_triage_go_double_dash_subtests_and_race_parser(self):
        repo = self.tmp / "go_triage_repo"
        repo.mkdir(parents=True, exist_ok=True)

        cmd_race = triage_go.build_go_test_command(["--", "-race", "-shuffle=on", "./..."], project_root=str(repo))
        self.assertNotIn("--", cmd_race)
        self.assertEqual(cmd_race, ["go", "test", "-race", "-shuffle=on", "./..."])

        cmd_cov = triage_go.build_go_test_command(
            ["--with-coverage", "--", "-race", "./pkg/..."],
            project_root=str(repo),
        )
        self.assertNotIn("--", cmd_cov)
        self.assertIn("-cover", cmd_cov)
        self.assertIn("-race", cmd_cov)
        self.assertIn("./pkg/...", cmd_cov)
        self.assertTrue(any(a.startswith("-coverprofile=") and ".ngpowers/cache/coverage/coverage.out" in a for a in cmd_cov))

        subtest_out = (
            "--- FAIL: TestUser/invalid_id (0.00s)\n"
            "    user_test.go:42: expected 400 got 500\n"
            "FAIL\n"
        )
        sub_errs = triage_go.parse_go_test(subtest_out, "")
        self.assertEqual(len(sub_errs), 1)
        self.assertEqual(sub_errs[0]["file"], "user_test.go")
        self.assertEqual(sub_errs[0]["line"], 42)
        self.assertIn("TestUser/invalid_id", sub_errs[0]["message"])

        race_out = (
            "==================\n"
            "WARNING: DATA RACE\n"
            "Write at 0x00c00000c318 by goroutine 10:\n"
            "  example.com/pkg.TestRace.func2()\n"
            "      C:/work/pkg/cache_test.go:18 +0x7b\n"
            "\n"
            "Previous write at 0x00c00000c318 by goroutine 9:\n"
            "  example.com/pkg.TestRace.func1()\n"
            "      C:/work/pkg/cache_test.go:17 +0x7b\n"
            "---\n"
            "--- FAIL: TestRace (0.01s)\n"
            "FAIL\n"
        )
        race_errs = triage_go.parse_go_test(race_out, "")
        self.assertEqual(len(race_errs), 1)
        self.assertEqual(race_errs[0]["file"], "C:/work/pkg/cache_test.go")
        self.assertEqual(race_errs[0]["line"], 18)
        self.assertIn("WARNING: DATA RACE", race_errs[0]["message"])
        self.assertIn("Write at 0x00c00000c318", race_errs[0]["message"])

        build_cmd = triage_go.build_go_build_command(["--", "-tags=integration", "./..."])
        self.assertEqual(build_cmd, ["go", "build", "-tags=integration", "./..."])

        lint_cmd = triage_go.build_go_lint_command(["--", "--timeout=2m"])
        self.assertEqual(lint_cmd, ["golangci-lint", "run", "--timeout=2m"])

    def test_triage_args_and_go_dir_forwarding(self):
        import io
        from contextlib import redirect_stdout
        from ngpowers.quality import triage_args

        target = self.tmp / "go_target"
        target.mkdir(parents=True, exist_ok=True)

        wdir, rem = triage_args.extract_work_dir_arg(["test", "--dir", str(target), "--", "--dir", "keep-after-sep"])
        self.assertEqual(wdir, str(target))
        self.assertEqual(rem, ["test", "--", "--dir", "keep-after-sep"])

        wdir_eq, rem_eq = triage_args.extract_work_dir_arg([f"--project-root={target}", "build"])
        self.assertEqual(wdir_eq, str(target))
        self.assertEqual(rem_eq, ["build"])

        with self.assertRaises(ValueError):
            triage_args.extract_work_dir_arg(["test", "--dir"])
        with self.assertRaises(ValueError):
            triage_args.resolve_work_dir(str(self.tmp / "does_not_exist_xyz"))

        buf = io.StringIO()
        with mock.patch.object(sys, "argv", ["ngpowers triage-go", "test", "--dir", str(target), "--with-coverage"]), \
             mock.patch.object(triage_go, "run_command", return_value=(0, "", "")) as mock_run, \
             redirect_stdout(buf):
            with self.assertRaises(SystemExit) as cm:
                triage_go.main()
        self.assertEqual(cm.exception.code, 0)
        self.assertEqual(mock_run.call_args.kwargs.get("cwd"), str(target.resolve()))
        passed_cmd = mock_run.call_args.args[0]
        self.assertTrue(any(str(target.resolve()).replace("\\", "/") in a for a in passed_cmd))

        # Invalid directory fails closed with JSON error + exit 1
        err_buf = io.StringIO()
        missing = str(self.tmp / "missing_go_dir")
        with mock.patch.object(sys, "argv", ["ngpowers triage-go", "build", "--dir", missing]), \
             redirect_stdout(err_buf):
            with self.assertRaises(SystemExit) as cm_err:
                triage_go.main()
        self.assertEqual(cm_err.exception.code, 1)
        self.assertEqual(json.loads(err_buf.getvalue())["status"], "error")

    def test_mutation_runner_exclude_functions_and_cache(self):
        src = (
            "def _bootstrap_ngpowers():\n"
            "    x = 1 + 2\n"
            "    return x if x > 0 else 0\n"
            "\n"
            "def custom_skip(v):\n"
            "    return v + 10\n"
            "\n"
            "def core(v):\n"
            "    return v + 1\n"
        )
        mutants = mutation_runner.discover_mutants(src, "m.py", exclude_functions=["custom_skip"])
        mut_lines = {m.lineno for m in mutants}
        self.assertEqual(mut_lines, {9})

        repo = self.tmp / "mut_cache_repo"
        (repo / "tests").mkdir(parents=True)
        (repo / "core.py").write_text("def inc(x):\n    return x + 1\n", encoding="utf-8")
        (repo / "tests" / "test_core.py").write_text(
            "import unittest, core\n"
            "class T(unittest.TestCase):\n"
            "    def test_inc(self):\n"
            "        self.assertEqual(core.inc(2), 3)\n",
            encoding="utf-8",
        )
        rc1 = mutation_runner.main(["--project-root", str(repo), "--target", "core.py"])
        self.assertEqual(rc1, 0)
        cache_file = repo / ".ngpowers" / "cache" / "mutation-cache.json"
        self.assertTrue(cache_file.is_file())

        with mock.patch.object(mutation_runner, "_run_test_suite") as m_run:
            rc2 = mutation_runner.main(["--project-root", str(repo), "--target", "core.py"])
            self.assertEqual(rc2, 0)
            m_run.assert_not_called()

    def test_contract_diff_gate_openapi_and_proto(self):
        repo = self.tmp / "contract_repo"
        _init_repo(
            repo,
            {
                "api/openapi.yaml": "openapi: 3.0.0\npaths:\n  /v1/health:\n    get:\n      responses:\n        '200': {}\n",
                "proto/orders.proto": "syntax = \"proto3\";\nservice Orders {\n  rpc GetOrder (Req) returns (Resp);\n}\n",
                "tests/test_api.py": "def test_health():\n    assert '/v1/health' != ''\n",
            },
        )
        # No contract changed -> skipped & passed
        skip_res = validate_api_contract.validate_contract_diff(str(repo))
        self.assertEqual(skip_res["status"], "skipped")
        self.assertTrue(skip_res["passed"])

        # Add new OpenAPI endpoint + new Proto RPC without tests -> blocked
        (repo / "api" / "openapi.yaml").write_text(
            "openapi: 3.0.0\npaths:\n  /v1/health:\n    get:\n      responses:\n        '200': {}\n  /v2/refunds:\n    post:\n      responses:\n        '201': {}\n",
            encoding="utf-8",
        )
        (repo / "proto" / "orders.proto").write_text(
            "syntax = \"proto3\";\nservice Orders {\n  rpc GetOrder (Req) returns (Resp);\n  rpc CancelOrder (Req) returns (Resp);\n}\n",
            encoding="utf-8",
        )
        fail_res = validate_api_contract.validate_contract_diff(str(repo))
        self.assertEqual(fail_res["status"], "failed")
        self.assertFalse(fail_res["passed"])
        untested_syms = {item["symbol"] for item in fail_res["untested_endpoints"]}
        self.assertIn("/v2/refunds", untested_syms)
        self.assertIn("CancelOrder", untested_syms)

        # Cover both in tests -> passed
        (repo / "tests" / "test_api.py").write_text(
            "def test_health():\n    assert '/v1/health' != ''\n"
            "def test_new_contracts():\n    assert '/v2/refunds' and 'CancelOrder'\n",
            encoding="utf-8",
        )
        pass_res = validate_api_contract.validate_contract_diff(str(repo))
        self.assertEqual(pass_res["status"], "passed")
        self.assertTrue(pass_res["passed"])

    def test_qa_verdict_aggregator_and_doctor_qa_readiness(self):
        repo = self.tmp / "verdict_repo"
        ext_ui = self.tmp / "missing_ext_ui"
        _init_repo(
            repo,
            {
                ".ngpowers/config.yml": (
                    'version: "2.0"\n'
                    'git:\n  target_branch: main\n'
                    'traceability:\n  enabled: true\n  fail_on_drift: true\n'
                    'verify:\n'
                    '  min_test_coverage: 50.0\n'
                    '  min_diff_coverage: 80.0\n'
                    '  testing_tiers:\n'
                    '    ui_e2e:\n'
                    '      enabled: true\n'
                    '      path: "../missing_ext_ui"\n'
                ),
                "app/pay.py": "def pay(n):\n    return n * 2\n",
                "docs/active/TASK-700/purpose.md": "# Purpose\n",
                "docs/active/TASK-700/prd.md": (
                    "# PRD\n\n"
                    "### [SCN-PAY-01] Double payment amount\n"
                    "- **Status:** ACTIVE\n"
                    "- **Revision:** v1.0.0\n"
                    "- **Type:** unit\n"
                    "- **Action:** extend\n"
                    "- **Service:** billing\n"
                ),
                "docs/active/TASK-700/task.md": "- [x] Done\n",
                "docs/active/TASK-700/walkthrough.md": "# Walkthrough\nAll checks clean.\n",
                "tests/test_pay.py": (
                    "import unittest\n"
                    "class T(unittest.TestCase):\n"
                    "    # @scenario: SCN-PAY-01 @rev: 1.0.0\n"
                    "    def test_pay(self):\n"
                    "        self.assertEqual(2 * 3, 6)\n"
                ),
            },
        )
        db_p = str(repo / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_p)
        db.init_task("TASK-700", "feat/TASK-700", track="feature")
        db.set_artifact_dir("TASK-700", "docs/active/TASK-700")
        db.record_test_run("TASK-700", "test_pay_e2e", "failed", tier="e2e", commit_sha="deadbeef")
        db.record_test_run("TASK-700", "test_pay_e2e", "passed", tier="e2e", commit_sha="deadbeef")
        db.close()

        # doctor --qa reports missing ui_e2e path warning; creating dir turns qa_readiness ok
        buf_warn = io.StringIO()
        with contextlib.redirect_stdout(buf_warn):
            rc_w = ngpowers_cli.run_doctor(target_dir=str(repo), as_json=True, qa_only=True)
        self.assertEqual(rc_w, 0)
        doc_w = json.loads(buf_warn.getvalue())
        self.assertEqual(doc_w["checks"][0]["check"], "qa_readiness")
        self.assertEqual(doc_w["checks"][0]["status"], "warning")

        ext_ui.mkdir()
        buf_ok = io.StringIO()
        with contextlib.redirect_stdout(buf_ok):
            rc_ok = ngpowers_cli.run_doctor(target_dir=str(repo), as_json=True, qa_only=True)
        self.assertEqual(rc_ok, 0)
        doc_ok = json.loads(buf_ok.getvalue())
        self.assertEqual(doc_ok["checks"][0]["status"], "ok")

        # Write mutation JSON report and produce qa_verdict handoff -> PASSED
        mut_json = repo / "mut.json"
        mut_json.write_text(json.dumps({"overall_score": 88.0, "survived": 1}), encoding="utf-8")
        res = qa_verdict.build_qa_verdict(
            project_root=str(repo),
            task_id="TASK-700",
            db_path=db_p,
            mutation_json_path=str(mut_json),
            write_handoff=True,
        )
        self.assertEqual(res["verdict"], "PASSED", res)
        self.assertTrue(res["handoff_written"])
        self.assertLessEqual(res["handoff_bytes"], qa_verdict.MAX_HANDOFF_BYTES)
        self.assertIn("Mutation `88.0%`", res["walkthrough_snippet"])
        self.assertIn("test_pay_e2e", res["walkthrough_snippet"])
        self.assertEqual(res["handoff_payload"]["e2eHygiene"]["extendedE2E"], 1)

        vv = validate_verify.validate_verify("TASK-700", str(repo), db_p)
        self.assertTrue(vv["passed"], vv)
        self.assertEqual(vv["qa_verdict"], "PASSED")

    def test_doctor_qa_reports_framework_mismatch_and_unconfirmed_candidates(self):
        repo = self.tmp / "doctor_fw_repo"
        vitest_ui = self.tmp / "vitest_fe"
        pw_e2e = self.tmp / "pw_e2e"
        _init_repo(
            repo,
            {
                ".ngpowers/config.yml": (
                    'version: "2.0"\n'
                    "verify:\n"
                    "  testing_tiers:\n"
                    '    ui_e2e: { enabled: true, path: "../vitest_fe" }\n'
                    '    api_e2e: { enabled: false, path: "" }\n'
                ),
            },
        )
        vitest_ui.mkdir()
        (vitest_ui / "package.json").write_text(
            '{"dependencies": {"next": "16.0.0"}, "devDependencies": {"vitest": "^3.2.0"}}',
            encoding="utf-8",
        )
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = ngpowers_cli.run_doctor(target_dir=str(repo), as_json=True, qa_only=True)
        self.assertEqual(rc, 0)
        rep = json.loads(buf.getvalue())
        qa_chk = rep["checks"][0]
        self.assertEqual(qa_chk["status"], "warning")
        self.assertEqual(qa_chk["tiers"]["ui_e2e"]["framework_status"], "mismatch")
        self.assertTrue(qa_chk["invalid_tier_frameworks"])
        self.assertTrue(any("verify.testing_tiers" in a for a in rep["agent_actions_required"]))

        # Unset ui_e2e path while Playwright exists inside a frontend dir -> unconfirmed candidate warning
        (repo / ".ngpowers" / "config.yml").write_text(
            'version: "2.0"\n'
            "verify:\n"
            "  testing_tiers:\n"
            '    ui_e2e: { enabled: false, path: "" }\n'
            "components:\n"
            '  web-app: { path: "../pw_e2e" }\n',
            encoding="utf-8",
        )
        pw_e2e.mkdir()
        (pw_e2e / "package.json").write_text(
            '{"dependencies": {"react": "^19.0.0"}, "devDependencies": {"@playwright/test": "^1.50.0"}}',
            encoding="utf-8",
        )
        buf2 = io.StringIO()
        with contextlib.redirect_stdout(buf2):
            ngpowers_cli.run_doctor(target_dir=str(repo), as_json=True, qa_only=True)
        rep2 = json.loads(buf2.getvalue())
        self.assertEqual(rep2["checks"][0]["status"], "warning")
        self.assertTrue(rep2["checks"][0]["unconfirmed_tier_candidates"])


if __name__ == "__main__":
    unittest.main()

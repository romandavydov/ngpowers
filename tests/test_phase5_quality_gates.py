import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for rel_p in ("",):
    abs_p = str(ROOT / rel_p)
    if abs_p not in sys.path:
        sys.path.insert(0, abs_p)

import ngpowers.quality.enforce_test_coverage as etc
from ngpowers.core import policy_engine
from ngpowers.core import state_db
from ngpowers.specs import validate_verify


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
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


class TestPhase5QualityGates(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_p5_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_diff_coverage_python_xml_and_heuristic_warning(self):
        repo = self.tmp / "py_cov"
        _init_repo(
            repo,
            {
                ".ngpowers/config.yml": 'version: "2.0"\nverify:\n  min_test_coverage: 50.0\n  min_diff_coverage: 80.0\n',
                "app/billing.py": "def calc(x):\n    if x > 0:\n        return x\n    return 0\n",
                "app/other.py": "def ok():\n    return 1\n",
                "tests/test_billing.py": "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertEqual(1, 1)\n",
            },
        )
        # Heuristic warning when no report exists
        no_rep = etc.measure_coverage(str(repo), run_python_tests=False)
        self.assertEqual(no_rep["measurement_type"], "heuristic_file_ratio")
        self.assertIn("coverage_report_missing_warning", no_rep)
        self.assertFalse(no_rep["diff_coverage"]["available"])

        # Modify lines 2-4 in app/billing.py and write coverage.xml covering only 1 of 3 changed lines -> 33.3% FAIL
        (repo / "app" / "billing.py").write_text(
            "def calc(x):\n    if x > 10:\n        return x * 2\n    return -1\n",
            encoding="utf-8",
        )
        (repo / "coverage.xml").write_text(
            '<?xml version="1.0" ?>\n'
            '<coverage line-rate="0.75">\n'
            '  <packages><package name="app"><classes>\n'
            '    <class filename="app/billing.py">\n'
            '      <lines>\n'
            '        <line number="1" hits="1"/>\n'
            '        <line number="2" hits="1"/>\n'
            '        <line number="3" hits="0"/>\n'
            '        <line number="4" hits="0"/>\n'
            '      </lines>\n'
            '    </class>\n'
            '  </classes></package></packages>\n'
            '</coverage>\n',
            encoding="utf-8",
        )
        fail_res = etc.measure_coverage(str(repo), run_python_tests=False)
        self.assertEqual(fail_res["measurement_type"], "measured_report")
        self.assertTrue(fail_res["diff_coverage"]["available"])
        self.assertEqual(fail_res["diff_coverage"]["covered_lines"], 1)
        self.assertEqual(fail_res["diff_coverage"]["total_lines"], 3)
        self.assertEqual(fail_res["diff_coverage"]["percentage"], 33.3)
        self.assertFalse(fail_res["diff_coverage"]["passed"])
        self.assertFalse(fail_res["passed"])
        self.assertEqual(fail_res["diff_coverage"]["uncovered_lines"]["app/billing.py"], [3, 4])

        # Cover all 3 changed lines -> 100% PASS
        (repo / "coverage.xml").write_text(
            '<?xml version="1.0" ?>\n'
            '<coverage line-rate="0.90">\n'
            '  <packages><package name="app"><classes>\n'
            '    <class filename="app/billing.py">\n'
            '      <lines>\n'
            '        <line number="2" hits="2"/>\n'
            '        <line number="3" hits="1"/>\n'
            '        <line number="4" hits="1"/>\n'
            '      </lines>\n'
            '    </class>\n'
            '  </classes></package></packages>\n'
            '</coverage>\n',
            encoding="utf-8",
        )
        pass_res = etc.measure_coverage(str(repo), run_python_tests=False)
        self.assertTrue(pass_res["diff_coverage"]["passed"])
        self.assertTrue(pass_res["passed"])

    def test_diff_coverage_go_out_lcov_and_summary(self):
        repo = self.tmp / "poly_cov"
        _init_repo(
            repo,
            {
                "go.mod": "module example.com/orders\n",
                "svc/orders.go": "package svc\nfunc Price() int {\n\treturn 10\n}\n",
                "web/ui.ts": "export function fmt(n: number) {\n  return String(n);\n}\n",
            },
        )
        # Modify Go and TS files + untouched new source file missed.go
        (repo / "svc" / "orders.go").write_text(
            "package svc\nfunc Price() int {\n\treturn 42\n}\n",
            encoding="utf-8",
        )
        (repo / "web" / "ui.ts").write_text(
            "export function fmt(n: number) {\n  return `#${n}`;\n}\n",
            encoding="utf-8",
        )
        (repo / "coverage.out").write_text(
            "mode: set\nexample.com/orders/svc/orders.go:2.18,4.2 1 1\n",
            encoding="utf-8",
        )
        cov_dir = repo / "coverage"
        cov_dir.mkdir()
        (cov_dir / "lcov.info").write_text(
            "SF:web/ui.ts\nDA:1,1\nDA:2,1\nLF:2\nLH:2\nend_of_record\n",
            encoding="utf-8",
        )
        res = etc.measure_coverage(str(repo), run_python_tests=False)
        self.assertEqual(res["go_coverage"], 100.0)
        self.assertEqual(res["ts_coverage"], 100.0)
        self.assertEqual(res["diff_coverage"]["percentage"], 100.0)
        self.assertTrue(res["diff_coverage"]["passed"])

        # Fallback coverage-summary.json when lcov.info absent
        (cov_dir / "lcov.info").unlink()
        (cov_dir / "coverage-summary.json").write_text(
            json.dumps({"total": {"lines": {"pct": 88.5}}}),
            encoding="utf-8",
        )
        reports = etc._parse_coverage_reports(str(repo))
        self.assertEqual(reports["lcov"], 88.5)

    def test_validate_verify_enforces_honesty_traceability_diff_coverage_and_qa_handoff(self):
        repo = self.tmp / "vv_repo"
        _init_repo(
            repo,
            {
                ".ngpowers/config.yml": (
                    'version: "2.0"\n'
                    'git:\n  target_branch: main\n'
                    'traceability:\n  enabled: true\n  fail_on_drift: true\n'
                    'verify:\n  min_test_coverage: 50.0\n  min_diff_coverage: 80.0\n'
                ),
                "app/calc.py": "def add(a, b):\n    return a + b\n",
                "docs/active/TASK-500/purpose.md": "# Purpose\n",
                "docs/active/TASK-500/prd.md": (
                    "# PRD\n\n"
                    "### [SCN-CALC-01] Add positive numbers\n"
                    "- **Status:** ACTIVE\n"
                    "- **Revision:** v1.0.0\n"
                    "- **Type:** unit\n"
                    "- **Action:** new\n"
                    "- **Service:** calc\n"
                ),
                "docs/active/TASK-500/task.md": "- [x] Done\n",
                "docs/active/TASK-500/walkthrough.md": "# Walkthrough\nAll checks verified.\n",
                "tests/test_calc.py": (
                    "import unittest\n"
                    "class T(unittest.TestCase):\n"
                    "    def test_empty(self):\n"
                    "        _ = 1\n"
                ),
            },
        )
        db_p = str(repo / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_p)
        db.init_task("TASK-500", "feat/TASK-500", track="feature")
        db.set_artifact_dir("TASK-500", "docs/active/TASK-500")
        db.write_handoff(
            "TASK-500",
            "ngpowers-qa",
            "coordinator",
            "qa_verdict",
            {"verdict": "BLOCKED", "summary": "Critical defects remain"},
        )
        db.close()

        # Touch calc.py without coverage on line 2 and add dishonest test
        (repo / "app" / "calc.py").write_text("def add(a, b):\n    return a + b + 1\n", encoding="utf-8")
        (repo / "tests" / "test_calc.py").write_text(
            "import unittest\nclass T(unittest.TestCase):\n    def test_empty(self):\n        _ = 2\n",
            encoding="utf-8",
        )
        (repo / "coverage.xml").write_text(
            '<?xml version="1.0" ?><coverage line-rate="0.9"><packages><package name="app"><classes>'
            '<class filename="app/calc.py"><lines><line number="2" hits="0"/></lines></class>'
            '</classes></package></packages></coverage>',
            encoding="utf-8",
        )

        blk = validate_verify.validate_verify("TASK-500", str(repo), db_p)
        self.assertFalse(blk["passed"])
        joined = "\n".join(blk["issues"])
        self.assertIn("Test Honesty Gate blocked", joined)
        self.assertIn("Traceability Gate", joined)
        self.assertIn("Diff Coverage Gate blocked", joined)
        self.assertIn("QA Verdict Handoff blocked", joined)

        # Fix all 4 gates -> PASSED
        (repo / "tests" / "test_calc.py").write_text(
            "import unittest\n"
            "class T(unittest.TestCase):\n"
            "    # @scenario: SCN-CALC-01 @rev: 1.0.0\n"
            "    def test_add(self):\n"
            "        self.assertEqual(1 + 2, 3)\n",
            encoding="utf-8",
        )
        (repo / "coverage.xml").write_text(
            '<?xml version="1.0" ?><coverage line-rate="0.95"><packages><package name="app"><classes>'
            '<class filename="app/calc.py"><lines><line number="2" hits="3"/></lines></class>'
            '</classes></package></packages></coverage>',
            encoding="utf-8",
        )
        db = state_db.StateDB(db_p)
        db.write_handoff(
            "TASK-500",
            "ngpowers-qa",
            "coordinator",
            "qa_verdict",
            {"verdict": "PASSED"},
        )
        db.close()

        ok = validate_verify.validate_verify("TASK-500", str(repo), db_p)
        self.assertTrue(ok["passed"], ok)
        self.assertTrue(ok["test_honesty"]["passed"])
        self.assertEqual(ok["traceability"]["covered"], 1)
        self.assertEqual(ok["qa_verdict"], "PASSED")

    def test_policy_engine_emits_pol_qual_001_on_dishonest_test(self):
        repo = self.tmp / "pol_honesty"
        _init_repo(repo, {"tests/test_ok.py": "import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        x = 1\n        self.assertEqual(x, 1)\n"})
        db_p = str(repo / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_p)
        db.init_task("TASK-600", "feat/TASK-600", accountable_human="alice")
        db.close()

        # Add uncommitted dishonest test file (diff-first honesty picks it up)
        (repo / "tests" / "test_fake.py").write_text(
            "import unittest\nclass F(unittest.TestCase):\n    def test_zero(self):\n        _ = 1\n",
            encoding="utf-8",
        )
        res = policy_engine.guardian_check(project_root=str(repo), task_id="TASK-600", db_path=db_p)
        self.assertFalse(res["passed"])
        qual_msgs = [f["message"] for f in res["findings"] if f["policy_id"] == "POL-QUAL-001"]
        self.assertTrue(any("Test Honesty Gate" in m for m in qual_msgs), res["findings"])

        policy_engine.resolve_violation_fork(
            "POL-QUAL-001",
            "risk_acceptance",
            task_id="TASK-600",
            risk_owner="qa-lead",
            justification="temporary",
            expires_at="2099-12-31",
            project_root=str(repo),
            db_path=db_p,
        )
        res_acc = policy_engine.guardian_check(project_root=str(repo), task_id="TASK-600", db_path=db_p)
        self.assertTrue(res_acc["passed"], res_acc)

    def test_validate_verify_metarepo_unit_components_e2e_and_worktree_override(self):
        meta = self.tmp / "cardmate-ngpowers"
        sibling = self.tmp / "cardmate"
        _init_repo(
            sibling,
            {
                "services/auth-svc/auth.go": "package auth\n",
                "services/auth-svc/auth_test.go": (
                    "package auth_test\n"
                    'import "testing"\n'
                    "// @scenario: SCN-UNIT-10 @rev: 1.0.0\n"
                    "func Test_SCN_UNIT_10(t *testing.T) {\n"
                    '    if false { t.Fatalf("fail") }\n'
                    "}\n"
                ),
                "test/e2e/api_test.go": (
                    "package e2e_test\n"
                    'import "testing"\n'
                    "// @scenario: SCN-E2E-10 @rev: 1.0.0\n"
                    "func Test_SCN_E2E_10(t *testing.T) {\n"
                    '    if false { t.Fatalf("fail") }\n'
                    "}\n"
                ),
            },
        )
        _init_repo(
            meta,
            {
                ".ngpowers/config.yml": (
                    'version: "2.0"\n'
                    "git:\n  target_branch: main\n"
                    "traceability:\n  enabled: true\n  fail_on_drift: true\n"
                    "verify:\n"
                    "  enforce_test_honesty: false\n"
                    "  enforce_diff_coverage: false\n"
                    "  testing_tiers:\n"
                    "    unit: { enabled: true, min_coverage: 80.0 }\n"
                    "    api_e2e:\n"
                    "      enabled: true\n"
                    '      path: "../cardmate/test/e2e"\n'
                    "components:\n"
                    "  auth-svc:\n"
                    '    path: "../cardmate/services/auth-svc"\n'
                ),
                "docs/active/TASK-900/purpose.md": "# Purpose\n",
                "docs/active/TASK-900/prd.md": (
                    "# PRD\n\n"
                    "### [SCN-UNIT-10] Auth unit scenario [ADDED]\n"
                    "- **Type:** Unit\n"
                    "- **Revision:** 1.0.0\n"
                    "- **Service:** auth-svc\n\n"
                    "### [SCN-E2E-10] Auth API E2E scenario [ADDED]\n"
                    "- **Type:** E2E\n"
                    "- **Revision:** 1.0.0\n"
                ),
                "docs/active/TASK-900/task.md": "- [x] Done\n",
                "docs/active/TASK-900/walkthrough.md": "# Walkthrough\nAll verified.\n",
            },
        )
        db_p = str(meta / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_p)
        db.init_task("TASK-900", "feat/TASK-900", track="feature")
        db.set_artifact_dir("TASK-900", "docs/active/TASK-900")
        db.close()

        res = validate_verify.validate_verify("TASK-900", str(meta), db_p)
        self.assertTrue(res["passed"], res)
        self.assertEqual(res["traceability"]["covered"], 2)
        self.assertEqual(res["traceability"]["uncovered"], 0)
        roots = res["traceability"]["test_roots"]
        self.assertEqual([r["tier"] for r in roots["e2e"]], ["api_e2e"])
        self.assertEqual([r["component"] for r in roots["unit_components"]], ["auth-svc"])

        # Now add a MODIFIED scenario whose updated @rev: 2.0.0 lives only in an active task worktree
        wt_dir = meta / ".ngpowers" / "workspaces" / "TASK-900" / "auth-svc"
        _git(sibling, "worktree", "add", "-b", "feat/TASK-900", str(wt_dir))
        (wt_dir / "services" / "auth-svc" / "auth_test.go").write_text(
            "package auth_test\n"
            'import "testing"\n'
            "// @scenario: SCN-UNIT-10 @rev: 2.0.0\n"
            "func Test_SCN_UNIT_10(t *testing.T) {\n"
            '    if false { t.Fatalf("fail") }\n'
            "}\n",
            encoding="utf-8",
        )
        (meta / "docs" / "active" / "TASK-900" / "prd.md").write_text(
            "# PRD\n\n"
            "### [SCN-UNIT-10] Auth unit scenario [MODIFIED]\n"
            "- **Type:** Unit\n"
            "- **Revision:** 2.0.0\n"
            "- **Service:** auth-svc\n\n"
            "### [SCN-E2E-10] Auth API E2E scenario [ADDED]\n"
            "- **Type:** E2E\n"
            "- **Revision:** 1.0.0\n",
            encoding="utf-8",
        )
        db = state_db.StateDB(db_p)
        db.register_task_worktree("TASK-900", str(sibling), "feat/TASK-900", str(wt_dir), component="auth-svc")
        db.close()

        res_wt = validate_verify.validate_verify("TASK-900", str(meta), db_p)
        self.assertTrue(res_wt["passed"], res_wt)
        self.assertEqual(res_wt["traceability"]["drift_warnings"], 0)
        self.assertTrue(res_wt["traceability"]["test_roots"]["unit_components"][0]["worktree"])


if __name__ == "__main__":
    unittest.main()

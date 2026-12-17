import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
for rel_p in (
    ""
):
    abs_p = str(ROOT / rel_p)
    if abs_p not in sys.path:
        sys.path.insert(0, abs_p)

import ngpowers.quality.enforce_test_coverage as etc
import ngpowers.cli.installer as install_agent_env
from ngpowers.core import state_db
from ngpowers.specs import validate_api_contract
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


class TestPhase7Polish(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_p7_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_sync_managed_gitignore_includes_ngpowers_cache(self):
        repo = self.tmp / "gi_repo"
        _init_repo(repo, {"README.md": "# demo\n"})
        install_agent_env._sync_managed_gitignore(str(repo), ["cursor"])
        gi_text = (repo / ".gitignore").read_text(encoding="utf-8")
        self.assertIn(".ngpowers/workspaces/", gi_text)
        self.assertIn(".ngpowers/cache/", gi_text)

    def test_record_triage_test_outcome_auto_resolves_and_detects_flaky(self):
        # Returns False cleanly when no state.db exists (does not create stray DB)
        uninit = self.tmp / "no_db_proj"
        uninit.mkdir()
        self.assertFalse(state_db.record_triage_test_outcome(str(uninit), "go:test", "passed"))
        self.assertFalse((uninit / ".ngpowers" / "state.db").exists())

        # Records failed + passed for current branch task -> flagged as FLAKY_CANDIDATE
        repo = self.tmp / "triage_db_repo"
        _init_repo(repo, {"main.go": "package main\n"})
        _git(repo, "checkout", "-b", "feat/TASK-901_flaky")
        db_p = str(repo / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_p)
        db.init_task("TASK-901", "feat/TASK-901_flaky")
        db.close()

        self.assertTrue(state_db.record_triage_test_outcome(str(repo), "go:test", "failed", tier="unit", duration_ms=110))
        self.assertTrue(state_db.record_triage_test_outcome(str(repo), "go:test", "passed", tier="unit", duration_ms=95))

        db = state_db.StateDB(db_p)
        flaky = db.get_flaky_candidates(task_id="TASK-901")
        db.close()
        self.assertEqual(len(flaky), 1)
        self.assertEqual(flaky[0]["test_id"], "go:test")
        self.assertEqual(flaky[0]["classification"], "FLAKY_CANDIDATE")

    def test_oasdiff_breaking_and_validate_verify_contract_diff_gate(self):
        repo = self.tmp / "oas_repo"
        _init_repo(
            repo,
            {
                ".ngpowers/config.yml": 'version: "2.0"\ngit:\n  target_branch: main\n',
                "api/openapi.yaml": "openapi: 3.0.0\npaths:\n  /v1/orders:\n    get:\n      responses:\n        '200': {}\n",
                "docs/active/TASK-800/purpose.md": "# Purpose\n",
                "docs/active/TASK-800/prd.md": "# PRD\n",
                "docs/active/TASK-800/task.md": "- [x] Done\n",
                "docs/active/TASK-800/walkthrough.md": "# Walkthrough\nVerified.\n",
                "tests/test_orders.py": "import unittest\nclass T(unittest.TestCase):\n    def test_o(self):\n        x = '/v1/orders'\n        self.assertTrue(x.startswith('/'))\n",
            },
        )
        db_p = str(repo / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_p)
        db.init_task("TASK-800", "feat/TASK-800", track="feature")
        db.set_artifact_dir("TASK-800", "docs/active/TASK-800")
        db.close()

        # No contract changed -> validate_verify skips cleanly & passes
        vv_clean = validate_verify.validate_verify("TASK-800", str(repo), db_p)
        self.assertTrue(vv_clean["passed"], vv_clean)
        self.assertNotIn("contract_diff", vv_clean)

        # Modify OpenAPI spec -> mocked oasdiff breaking detects breaking change & blocks validate_verify
        (repo / "api" / "openapi.yaml").write_text(
            "openapi: 3.0.0\npaths:\n  /v2/orders:\n    get:\n      responses:\n        '200': {}\n",
            encoding="utf-8",
        )
        (repo / "tests" / "test_orders.py").write_text(
            "import unittest\nclass T(unittest.TestCase):\n    def test_o(self):\n        x = '/v2/orders'\n        self.assertTrue(x.startswith('/'))\n",
            encoding="utf-8",
        )

        real_subproc_run = subprocess.run

        def fake_run(cmd, *args, **kwargs):
            if cmd and str(cmd[0]).endswith("oasdiff"):
                return mock.Mock(returncode=1, stdout="BREAKING: removed GET /v1/orders", stderr="")
            return real_subproc_run(cmd, *args, **kwargs)

        with (
            mock.patch("shutil.which", side_effect=lambda t: "/usr/bin/oasdiff" if t == "oasdiff" else None),
            mock.patch("subprocess.run", side_effect=fake_run),
        ):
            cd_res = validate_api_contract.validate_contract_diff(str(repo))
            self.assertFalse(cd_res["passed"])
            self.assertEqual(cd_res["breaking_tool_status"].get("oasdiff"), "installed")
            self.assertIn("BREAKING: removed GET /v1/orders", cd_res["breaking_changes"][0])

            vv_blk = validate_verify.validate_verify("TASK-800", str(repo), db_p)
            self.assertFalse(vv_blk["passed"])
            self.assertTrue(any("Contract Diff Gate" in iss for iss in vv_blk["issues"]), vv_blk)

    def test_python_with_coverage_cache_and_hint(self):
        repo = self.tmp / "py_cov_capture"
        (repo / "app").mkdir(parents=True)
        (repo / "tests").mkdir(parents=True)
        (repo / "app" / "m.py").write_text("def f():\n    return 1\n", encoding="utf-8")
        (repo / "tests" / "test_m.py").write_text(
            "import unittest\nclass T(unittest.TestCase):\n    def test_f(self):\n        x = 1\n        self.assertEqual(x, 1)\n",
            encoding="utf-8",
        )

        # When 'coverage' package is absent -> fallback + hint
        with mock.patch.object(etc, "_has_coverage_module", return_value=False):
            res_hint = etc.measure_coverage(str(repo), with_coverage=True)
            self.assertTrue(res_hint["python_tests_passed"])
            self.assertIn("python_coverage_hint", res_hint)

        # When 'coverage' package is present -> runs coverage run + coverage xml into .ngpowers/cache/coverage/coverage.xml
        recorded_cmds = []

        def fake_run_cmd(cmd, cwd=None, env=None):
            recorded_cmds.append((cmd, env or {}))
            if "xml" in cmd:
                out_idx = cmd.index("-o") + 1
                xml_p = Path(cmd[out_idx])
                xml_p.parent.mkdir(parents=True, exist_ok=True)
                xml_p.write_text('<?xml version="1.0" ?><coverage line-rate="1.0"/>', encoding="utf-8")
            return True, "", ""

        with (
            mock.patch.object(etc, "_has_coverage_module", return_value=True),
            mock.patch.object(etc, "run_cmd", side_effect=fake_run_cmd),
        ):
            res_cov = etc.measure_coverage(str(repo), with_coverage=True)
            self.assertEqual(res_cov["measurement_type"], "measured_report")
            self.assertEqual(res_cov["python_coverage"], 100.0)
            self.assertEqual(len(recorded_cmds), 2)
            self.assertIn("coverage", recorded_cmds[0][0])
            self.assertIn(".ngpowers/cache/coverage", recorded_cmds[1][0][recorded_cmds[1][0].index("-o") + 1].replace("\\", "/"))

    def test_pre_commit_catches_staged_inline_rust_zero_assert(self):
        repo = self.tmp / "rs_hook"
        _init_repo(
            repo,
            {
                ".ngpowers/config.yml": 'version: "2.0"\nworktrees:\n  mandatory: false\n',
                "Cargo.toml": '[package]\nname = "demo"\nversion = "0.1.0"\n',
                "src/lib.rs": "pub fn ok() -> i32 { 1 }\n",
            },
        )
        (repo / "src" / "lib.rs").write_text(
            "pub fn ok() -> i32 { 1 }\n"
            "#[cfg(test)]\nmod tests {\n  #[test]\n  fn empty_inline() { let _x = 1; }\n}\n",
            encoding="utf-8",
        )
        _git(repo, "add", "src/lib.rs")
        proc = subprocess.run(
            [sys.executable, "-m", "ngpowers.quality.pre_commit_gate"],
            cwd=str(repo),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("RUST_ZERO_ASSERT", proc.stderr)


if __name__ == "__main__":
    unittest.main()

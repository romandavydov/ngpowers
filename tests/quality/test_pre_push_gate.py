#!/usr/bin/env python3
"""Unit tests for ngpowers.quality.pre_push_gate, hooks pre-push install, and validate_verify Gate 7."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ngpowers.cli import hooks
from ngpowers.core import state_db
from ngpowers.quality import pre_push_gate
from ngpowers.specs import validate_verify


def _init_git_repo(repo_dir: Path, branch: str = "master") -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", branch], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo_dir), check=True)
    (repo_dir / "README.md").write_text("# test\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run(["git", "commit", "--no-verify", "-m", "init"], cwd=str(repo_dir), check=True, capture_output=True)


class TestPrePushGate(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_pre_push_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write_cfg(self, project_root: Path, text: str) -> None:
        cfg_path = project_root / ".ngpowers" / "config.yml"
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(text, encoding="utf-8")

    def test_resolve_component_split_polyrepo_and_worktree(self):
        proj = self.tmp / "hub"
        svc = self.tmp / "repos" / "svc-a"
        _init_git_repo(svc)
        wt = self.tmp / "wt" / "svc-a-feat"
        subprocess.run(["git", "worktree", "add", "-b", "feat/x", str(wt)], cwd=str(svc), check=True, capture_output=True)

        self._write_cfg(
            proj,
            "version: '2.0'\n"
            "components:\n"
            "  svc-a:\n"
            "    path: ../repos/svc-a\n"
            "    language: python\n"
            "    build_cmd: 'python -c \"print(1)\"'\n",
        )

        name_main, _ = pre_push_gate.resolve_component_for_repo(str(proj), str(svc))
        name_wt, _ = pre_push_gate.resolve_component_for_repo(str(proj), str(wt))
        self.assertEqual(name_main, "svc-a")
        self.assertEqual(name_wt, "svc-a")

    def test_placeholder_expansion_and_and_chain_splitting(self):
        proj = self.tmp / "proj"
        repo = self.tmp / "repo"
        proj_posix = os.path.abspath(str(proj)).replace("\\", "/")
        repo_posix = os.path.abspath(str(repo)).replace("\\", "/")
        cmds = pre_push_gate.expand_dod_commands(
            {
                "build_cmd": 'echo "{project_root} && {repo_root}"',
                "lint_cmd": "echo lint1 && echo lint2",
                "test_cmd": "",
            },
            ["build_cmd", "lint_cmd", "test_cmd"],
            str(proj),
            str(repo),
        )
        expected_build = f'echo "{proj_posix} && {repo_posix}"'
        self.assertEqual(len(cmds), 2)
        self.assertEqual(cmds[0], ("build_cmd", expected_build))
        self.assertEqual(pre_push_gate._split_and_chain(cmds[0][1]), [expected_build])
        self.assertEqual(pre_push_gate._split_and_chain(cmds[1][1]), ["echo lint1", "echo lint2"])

    def test_run_dod_pass_and_fail_fast(self):
        proj = self.tmp / "proj"
        repo = self.tmp / "svc"
        _init_git_repo(repo)
        marker = self.tmp / "should_not_exist.txt"
        py = sys.executable.replace("\\", "/")

        self._write_cfg(
            proj,
            "version: '2.0'\n"
            "components:\n"
            "  svc:\n"
            "    path: ../svc\n"
            f'    build_cmd: \'"{py}" -c "print(123)"\'\n'
            f'    lint_cmd: \'"{py}" -c "import sys; sys.exit(2)"\'\n'
            f'    test_cmd: \'"{py}" -c "open(r\\"{marker}\\", \\"w\\").write(\\"bad\\")"\'\n',
        )

        res_fail = pre_push_gate.run_component_dod_checks(str(proj), str(repo))
        self.assertFalse(res_fail["passed"])
        self.assertEqual(res_fail["status"], "failed")
        self.assertEqual(res_fail["failed_stage"], "lint_cmd")
        self.assertEqual(len(res_fail["steps"]), 2)
        self.assertFalse(marker.exists())

        self._write_cfg(
            proj,
            "version: '2.0'\n"
            "components:\n"
            "  svc:\n"
            "    path: ../svc\n"
            f'    build_cmd: \'"{py}" -c "print(1)" && "{py}" -c "print(2)"\'\n'
            f'    lint_cmd: \'"{py}" -c "print(3)"\'\n'
            f'    test_cmd: \'"{py}" -c "print(4)"\'\n',
        )
        res_ok = pre_push_gate.run_component_dod_checks(str(proj), str(repo))
        self.assertTrue(res_ok["passed"])
        self.assertEqual(res_ok["status"], "passed")
        self.assertEqual(len(res_ok["steps"]), 3)

    def test_cli_respects_project_root_env_over_enclosing_config(self):
        hub = self.tmp / "hub"
        outer = self.tmp / "outer"
        svc = outer / "svc"
        _init_git_repo(svc)
        # Stale enclosing config with no matching component
        self._write_cfg(outer, "version: '2.0'\ncomponents: {}\n")
        py = sys.executable.replace("\\", "/")
        self._write_cfg(
            hub,
            "version: '2.0'\n"
            "components:\n"
            "  svc:\n"
            "    path: ../outer/svc\n"
            f'    build_cmd: \'"{py}" -c "print(42)"\'\n',
        )
        env = os.environ.copy()
        env["PROJECT_ROOT"] = str(hub)
        env["FRAMEWORK_ROOT"] = str(ROOT)
        proc = subprocess.run(
            [sys.executable, "-m", "ngpowers.quality.pre_push_gate", "--dry-run", "--json"],
            cwd=str(svc),
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["component"], "svc")
        self.assertEqual(data["status"], "passed")
        self.assertEqual(len(data["steps"]), 1)

    def test_cli_skip_env_bypass(self):
        env = os.environ.copy()
        env["SKIP_PRE_PUSH_DOD"] = "1"
        env["FRAMEWORK_ROOT"] = str(ROOT)
        proc = subprocess.run(
            [sys.executable, "-m", "ngpowers.quality.pre_push_gate", "--json"],
            cwd=str(self.tmp),
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["status"], "skipped")
        self.assertTrue(data["passed"])

    def test_hooks_install_pre_push_sets_project_root_and_preserves_backup(self):
        proj = self.tmp / "hub"
        svc = self.tmp / "svc"
        _init_git_repo(svc)
        existing_hook = svc / ".git" / "hooks" / "pre-push"
        existing_hook.write_text("#!/bin/sh\necho user-hook\n", encoding="utf-8")

        ok = hooks.install_hooks_in_dir(
            str(svc / ".git"),
            include_pre_push=True,
            quiet=True,
            project_root=str(proj),
        )
        self.assertTrue(ok)
        self.assertTrue((svc / ".git" / "hooks" / "pre-push.ngpowers-user-backup").is_file())
        content = existing_hook.read_text(encoding="utf-8")
        self.assertIn("# NGPowers Git Hook: pre-push", content)
        self.assertIn("pre-push-gate", content)
        self.assertIn(str(proj).replace("\\", "/"), content)
        self.assertTrue(hooks.is_ngpowers_git_hook(str(existing_hook)))

    def test_validate_verify_component_dod_gate(self):
        proj = self.tmp / "verify_proj"
        proj.mkdir(parents=True)
        task_dir = proj / "docs" / "active" / "TASK-1_demo"
        task_dir.mkdir(parents=True)
        (task_dir / "task.md").write_text("# Tasks\n## Phase 4\n- [x] Done\n", encoding="utf-8")
        (task_dir / "walkthrough.md").write_text(
            "# Walkthrough\n\nVerified component DoD gate execution cleanly with real unit test checks.\n",
            encoding="utf-8",
        )
        py = sys.executable.replace("\\", "/")

        self._write_cfg(
            proj,
            "version: '2.0'\n"
            "profile:\n"
            "  org_mode: solo\n"
            "  pdlc_depth: lite\n"
            "verify:\n"
            "  run_component_checks: true\n"
            "  enforce_test_honesty: false\n"
            "  enforce_traceability: off\n"
            "  enforce_diff_coverage: false\n"
            "  enforce_contract_diff: off\n"
            "components:\n"
            "  app:\n"
            "    path: .\n"
            f'    lint_cmd: \'"{py}" -c "import sys; sys.exit(1)"\'\n',
        )

        db_path = str(proj / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_path)
        db.init_task("TASK-1", "main", track="lite")
        db.set_artifact_dir("TASK-1", "docs/active/TASK-1_demo")
        db.close()

        res_fail = validate_verify.validate_verify("TASK-1", str(proj), db_path)
        self.assertFalse(res_fail["passed"])
        self.assertTrue(any("Component DoD Checks Gate failed" in i for i in res_fail["issues"]))

        self._write_cfg(
            proj,
            "version: '2.0'\n"
            "profile:\n"
            "  org_mode: solo\n"
            "  pdlc_depth: lite\n"
            "verify:\n"
            "  run_component_checks: true\n"
            "  enforce_test_honesty: false\n"
            "  enforce_traceability: off\n"
            "  enforce_diff_coverage: false\n"
            "  enforce_contract_diff: off\n"
            "components:\n"
            "  app:\n"
            "    path: .\n"
            f'    lint_cmd: \'"{py}" -c "print(0)"\'\n',
        )
        res_ok = validate_verify.validate_verify("TASK-1", str(proj), db_path)
        self.assertTrue(res_ok["passed"], res_ok)
        self.assertEqual(res_ok["component_dod_checks"][0]["status"], "passed")


if __name__ == "__main__":
    unittest.main()

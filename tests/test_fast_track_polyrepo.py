#!/usr/bin/env python3
"""
Regression tests for polyrepo & single-repo FastTrack lifecycle (`fast_track_change.py`).
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parent.parent
for rel_p in ("",):
    abs_p = str(ROOT / rel_p)
    if abs_p not in sys.path:
        sys.path.insert(0, abs_p)

import ngpowers.sdlc.worktree as manage_worktree
import ngpowers.mcp.server as mcp_server
from ngpowers.core import state_db


def _init_git_repo(repo_dir: Path, branch: str = "master", files: dict[str, str] | None = None) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", branch], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo_dir), check=True)
    for rel, content in (files or {"README.md": "# init\n"}).items():
        fp = repo_dir / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run(["git", "commit", "--no-verify", "-m", "init"], cwd=str(repo_dir), check=True, capture_output=True)


def _run_cli(cwd_dir: Path, project_root: Path, *args: str, ng_home: Path) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["FRAMEWORK_ROOT"] = str(ROOT)
    env["PYTHONPATH"] = str(ROOT)
    env["PROJECT_ROOT"] = str(project_root)
    env["NGPOWERS_HOME"] = str(ng_home)
    return subprocess.run(
        [sys.executable, "-m", "ngpowers.cli.main", *args],
        cwd=str(cwd_dir),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _extract_json(stdout: str) -> dict:
    idx = stdout.find("{")
    if idx < 0:
        raise AssertionError(f"Expected JSON object in stdout, got:\n{stdout}")
    return json.loads(stdout[idx:])


class TestFastTrackPolyrepo(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_ft_poly_"))
        self.ng_home = self.tmp / "ng_home"
        self.ng_home.mkdir(parents=True, exist_ok=True)
        self._old_home = os.environ.get("NGPOWERS_HOME")
        os.environ["NGPOWERS_HOME"] = str(self.ng_home)

    def tearDown(self) -> None:
        if self._old_home is None:
            os.environ.pop("NGPOWERS_HOME", None)
        else:
            os.environ["NGPOWERS_HOME"] = self._old_home
        for root, dirs, _ in os.walk(self.tmp, topdown=True):
            kept = []
            for d in dirs:
                p = os.path.join(root, d)
                if manage_worktree.is_junction_or_symlink(p):
                    manage_worktree.remove_junction_or_link(p)
                else:
                    kept.append(d)
            dirs[:] = kept
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _make_polyrepo(self, name: str = "poly_ft") -> tuple[Path, Path, Path]:
        poly = self.tmp / name
        (poly / ".ngpowers").mkdir(parents=True, exist_ok=True)
        web = poly / "signaliq-web"
        ds = poly / "design-system"
        _init_git_repo(web, branch="master", files={".gitignore": "node_modules/\n", "app/main.ts": "export const x = 1;\n"})
        _init_git_repo(ds, branch="master", files={"tokens.css": ":root { --bg: #000; }\n"})
        cfg = {
            "version": "2.0",
            "git": {"target_branch": "master"},
            "components": {
                "signaliq-web": {
                    "path": "signaliq-web",
                    "target_branch": "master",
                    "depends_on": ["design-system"],
                },
                "design-system": {
                    "path": "design-system",
                    "target_branch": "master",
                },
            },
        }
        (poly / ".ngpowers" / "config.yml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
        return poly, web, ds

    def test_polyrepo_start_inferred_from_file_and_close_by_task(self) -> None:
        poly, web, _ = self._make_polyrepo("infer_from_file")

        cp_start = _run_cli(
            poly,
            poly,
            "fast-track",
            "--action",
            "start",
            "--desc",
            "ignore vitest coverage directory",
            "--file",
            "signaliq-web/.gitignore",
            "--task",
            "FAST-B16421",
            "--json",
            ng_home=self.ng_home,
        )
        self.assertEqual(cp_start.returncode, 0, cp_start.stdout + cp_start.stderr)
        self.assertNotIn("does not exist yet in worktree", cp_start.stdout)

        start_data = _extract_json(cp_start.stdout)
        expected_ws = os.path.abspath(str(poly / ".ngpowers" / "workspaces" / "FAST-B16421" / "signaliq-web"))
        self.assertEqual(os.path.normcase(os.path.abspath(start_data["workspace_dir"])), os.path.normcase(expected_ws))
        self.assertEqual(os.path.normcase(os.path.abspath(start_data["repo_dir"])), os.path.normcase(os.path.abspath(str(web))))
        self.assertEqual(start_data["target_branch"], "master")
        self.assertTrue(os.path.isdir(expected_ws))
        # Sibling junction exists in workspaces/FAST-B16421/design-system and must not confuse close
        self.assertTrue(os.path.exists(str(poly / ".ngpowers" / "workspaces" / "FAST-B16421" / "design-system")))

        # Edit target file inside polyrepo worktree without committing manually
        (Path(expected_ws) / ".gitignore").write_text("node_modules/\ncoverage/\n", encoding="utf-8")

        cp_close = _run_cli(
            poly,
            poly,
            "fast-track",
            "--action",
            "close",
            "--task",
            "FAST-B16421",
            "--json",
            ng_home=self.ng_home,
        )
        self.assertEqual(cp_close.returncode, 0, cp_close.stdout + cp_close.stderr)
        close_data = _extract_json(cp_close.stdout)
        self.assertEqual(close_data["task_id"], "FAST-B16421")
        self.assertEqual(close_data["changed_files"], [".gitignore"])
        self.assertEqual(close_data["target_branch"], "master")
        self.assertIn("coverage/", (web / ".gitignore").read_text(encoding="utf-8"))
        self.assertFalse(os.path.exists(str(poly / ".ngpowers" / "workspaces" / "FAST-B16421")))

        db = state_db.StateDB(str(poly / ".ngpowers" / "state.db"))
        self.assertEqual(db.get_task_worktrees("FAST-B16421", active_only=True), [])
        row = db.run_query("SELECT status FROM tasks WHERE task_id = ?;", ("FAST-B16421",), fetch_all=False)
        self.assertEqual(row[0], "completed")

    def test_polyrepo_explicit_repo_dir_and_close_by_branch_only(self) -> None:
        poly, _, ds = self._make_polyrepo("explicit_repo_dir")

        cp_start = _run_cli(
            poly,
            poly,
            "fast-track",
            "--action",
            "start",
            "--desc",
            "adjust bg token",
            "--repo-dir",
            "design-system",
            "--file",
            "tokens.css",
            "--json",
            ng_home=self.ng_home,
        )
        self.assertEqual(cp_start.returncode, 0, cp_start.stdout + cp_start.stderr)
        self.assertNotIn("does not exist yet in worktree", cp_start.stdout)
        start_data = _extract_json(cp_start.stdout)
        task_id = start_data["task_id"]
        branch = start_data["branch"]
        ws_dir = Path(start_data["workspace_dir"])
        self.assertEqual(
            os.path.normcase(os.path.abspath(str(ws_dir))),
            os.path.normcase(os.path.abspath(str(poly / ".ngpowers" / "workspaces" / task_id / "design-system"))),
        )

        (ws_dir / "tokens.css").write_text(":root { --bg: #0b0e14; }\n", encoding="utf-8")

        cp_close = _run_cli(
            poly,
            poly,
            "fast-track",
            "--action",
            "close",
            "--branch",
            branch,
            "--json",
            ng_home=self.ng_home,
        )
        self.assertEqual(cp_close.returncode, 0, cp_close.stdout + cp_close.stderr)
        close_data = _extract_json(cp_close.stdout)
        self.assertEqual(close_data["task_id"], task_id)
        self.assertEqual(close_data["changed_files"], ["tokens.css"])
        self.assertIn("#0b0e14", (ds / "tokens.css").read_text(encoding="utf-8"))
        self.assertFalse(ws_dir.exists())

    def test_polyrepo_lightweight_python_check_and_single_repo_compat(self) -> None:
        poly, web, _ = self._make_polyrepo("py_check")

        cp_start = _run_cli(
            poly,
            poly,
            "fast-track",
            "--action",
            "start",
            "--desc",
            "add helper script",
            "--file",
            "signaliq-web/scripts/check.py",
            "--task",
            "FAST-PY1",
            "--json",
            ng_home=self.ng_home,
        )
        self.assertEqual(cp_start.returncode, 0, cp_start.stdout + cp_start.stderr)
        ws_dir = Path(_extract_json(cp_start.stdout)["workspace_dir"])

        py_file = ws_dir / "scripts" / "check.py"
        py_file.parent.mkdir(parents=True, exist_ok=True)
        py_file.write_text("def broken(:\n", encoding="utf-8")

        cp_fail = _run_cli(
            poly,
            poly,
            "fast-track",
            "--action",
            "close",
            "--task",
            "FAST-PY1",
            "--json",
            ng_home=self.ng_home,
        )
        self.assertNotEqual(cp_fail.returncode, 0)
        fail_data = _extract_json(cp_fail.stdout)
        self.assertEqual(fail_data["status"], "error")
        self.assertIn("Lightweight verification failed", fail_data["message"])

        py_file.write_text("def ok():\n    return 1\n", encoding="utf-8")
        cp_ok = _run_cli(
            poly,
            poly,
            "fast-track",
            "--action",
            "close",
            "--task",
            "FAST-PY1",
            "--json",
            ng_home=self.ng_home,
        )
        self.assertEqual(cp_ok.returncode, 0, cp_ok.stdout + cp_ok.stderr)
        self.assertTrue((web / "scripts" / "check.py").is_file())

        # Single-repo layout remains workspaces/<branch_name>
        single = self.tmp / "single_repo"
        _init_git_repo(single, branch="main", files={"app.py": "def f():\n    return 1\n"})
        (single / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (single / ".ngpowers" / "config.yml").write_text("version: '2.0'\ngit:\n  target_branch: main\n", encoding="utf-8")

        cp_s_start = _run_cli(
            single,
            single,
            "fast-track",
            "--action",
            "start",
            "--desc",
            "single fix",
            "--file",
            "app.py",
            "--task",
            "FAST-S1",
            "--json",
            ng_home=self.ng_home,
        )
        self.assertEqual(cp_s_start.returncode, 0, cp_s_start.stdout + cp_s_start.stderr)
        s_start = _extract_json(cp_s_start.stdout)
        expected_single_ws = os.path.abspath(str(single / ".ngpowers" / "workspaces" / s_start["branch"]))
        self.assertEqual(os.path.normcase(os.path.abspath(s_start["workspace_dir"])), os.path.normcase(expected_single_ws))
        Path(s_start["workspace_dir"], "app.py").write_text("def f():\n    return 42\n", encoding="utf-8")
        cp_s_close = _run_cli(
            single,
            single,
            "fast-track",
            "--action",
            "close",
            "--task",
            "FAST-S1",
            "--json",
            ng_home=self.ng_home,
        )
        self.assertEqual(cp_s_close.returncode, 0, cp_s_close.stdout + cp_s_close.stderr)
        self.assertIn("return 42", (single / "app.py").read_text(encoding="utf-8"))

    def test_mcp_fast_track_forwards_repo_dir(self) -> None:
        fake_res = subprocess.CompletedProcess(args=[], returncode=0, stdout="{}", stderr="")
        with mock.patch.object(mcp_server.subprocess, "run", return_value=fake_res) as mocked:
            mcp_server.ngpowers_cli(
                command="fast-track",
                args=[
                    "--action", "start",
                    "--desc", "update gitignore",
                    "--file", "signaliq-web/.gitignore",
                    "--task-id", "FAST-B16421",
                    "--repo-dir", "signaliq-web",
                ],
            )
            mocked.assert_called_once()
            cmd_list = mocked.call_args[0][0]
            self.assertIn("ngpowers.sdlc.fast_track_change", cmd_list)
            self.assertIn("--repo-dir", cmd_list)
            self.assertIn("signaliq-web", cmd_list)


if __name__ == "__main__":
    unittest.main()

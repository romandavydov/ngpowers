#!/usr/bin/env python3
"""Unit tests for ngpowers.core.utils and cross-platform worktree port/service lifecycle."""

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ngpowers.core import utils
from ngpowers.sdlc import worktree, worktree_fs


class TestCoreUtilsAndWorktreePorts(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_utils_wt_"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))

    def test_utc_now_iso_and_parse_iso_dt(self):
        now_str = utils.utc_now_iso()
        self.assertRegex(now_str, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

        dt_z = utils.parse_iso_dt("2026-12-16T22:15:30Z")
        self.assertEqual(dt_z, datetime(2026, 12, 16, 22, 15, 30, tzinfo=timezone.utc))

        dt_offset = utils.parse_iso_dt("2026-12-16T23:15:30+01:00")
        self.assertEqual(dt_offset, datetime(2026, 12, 16, 22, 15, 30, tzinfo=timezone.utc))

        dt_space = utils.parse_iso_dt("2026-12-16 22:15:30")
        self.assertEqual(dt_space, datetime(2026, 12, 16, 22, 15, 30, tzinfo=timezone.utc))

        # Single-digit hour triggers strptime('%Y-%m-%d %H:%M:%S') fallback branch
        dt_fallback = utils.parse_iso_dt("2026-12-16 1:02:03")
        self.assertEqual(dt_fallback, datetime(2026, 12, 16, 1, 2, 3, tzinfo=timezone.utc))

        dt_date = utils.parse_iso_dt("2026-12-16")
        self.assertEqual(dt_date, datetime(2026, 12, 16, 0, 0, 0, tzinfo=timezone.utc))

        self.assertIsNone(utils.parse_iso_dt(""))
        self.assertIsNone(utils.parse_iso_dt(None))
        self.assertIsNone(utils.parse_iso_dt("not-a-date"))

    def test_run_subprocess_handles_success_failure_timeout_and_missing_bin(self):
        ok, out, err = utils.run_subprocess([sys.executable, "-c", "print('hello')"])
        self.assertTrue(ok)
        self.assertEqual(out, "hello")
        self.assertEqual(err, "")

        # Preserve leading indentation/porcelain markers (e.g. ' M file.py')
        ok_ws, out_ws, _ = utils.run_subprocess([sys.executable, "-c", "print(' M pkg/index.ts')"])
        self.assertTrue(ok_ws)
        self.assertEqual(out_ws, " M pkg/index.ts")

        ok_fail, _, err_fail = utils.run_subprocess(
            [sys.executable, "-c", "import sys; print('bad', file=sys.stderr); sys.exit(3)"]
        )
        self.assertFalse(ok_fail)
        self.assertIn("bad", err_fail)

        ok_missing, _, err_missing = utils.run_subprocess(["__nonexistent_ngp_bin_12345__"])
        self.assertFalse(ok_missing)
        self.assertTrue(bool(err_missing))

        with mock.patch(
            "ngpowers.core.utils.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd=["x"], timeout=1),
        ) as mock_run:
            ok_to, _, err_to = utils.run_subprocess(["x"], timeout=1)
        self.assertFalse(ok_to)
        self.assertIn("timed out", err_to)
        self.assertTrue(mock_run.call_args.kwargs["text"])
        self.assertFalse(mock_run.call_args.kwargs["shell"])

    def test_port_availability_skips_occupied_and_reserved_ports(self):
        self.assertFalse(worktree.is_port_available(0))
        self.assertFalse(worktree.is_port_available(70000))

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        occupied_port = sock.getsockname()[1]
        try:
            self.assertFalse(worktree.is_port_available(occupied_port))
            found = worktree.find_available_port(occupied_port, reserved={occupied_port + 1})
            self.assertGreaterEqual(found, occupied_port + 2)
            self.assertNotIn(found, {occupied_port, occupied_port + 1})
            self.assertTrue(worktree.is_port_available(found))
        finally:
            sock.close()

    def test_rewrite_env_ports_handles_server_address_and_collisions(self):
        env_file = self.tmp / ".env.local"
        env_file.write_text(
            "# comment\n"
            "PORT=18080\n"
            "SERVER_PORT=18081\n"
            "APP_PORT=invalid\n"
            "SERVER_ADDRESS=127.0.0.1:18082\n"
            "OTHER=value\n",
            encoding="utf-8",
        )
        reserved = set()
        with mock.patch("ngpowers.sdlc.worktree_fs.is_port_available", side_effect=lambda p, host="127.0.0.1": p != 18082):
            lines, changed = worktree._rewrite_env_ports(str(env_file), wt_index=2, reserved_ports=reserved)
            env_file.write_text("".join(lines), encoding="utf-8")

        kv = dict(changed)
        self.assertEqual(kv["PORT"], 18083)
        self.assertEqual(kv["SERVER_PORT"], 18084)
        self.assertEqual(kv["SERVER_ADDRESS"], 18085)
        self.assertNotIn("APP_PORT", kv)
        text = env_file.read_text(encoding="utf-8")
        self.assertIn("PORT=18083\n", text)
        self.assertIn("SERVER_PORT=18084\n", text)
        self.assertIn("SERVER_ADDRESS=127.0.0.1:18085\n", text)
        self.assertIn("APP_PORT=invalid\n", text)
        self.assertIn("OTHER=value\n", text)
        self.assertEqual(worktree._collect_env_ports(str(env_file.parent)), [18083, 18084, 18085])

    def test_stop_worktree_services_runs_docker_compose_and_checks_ports(self):
        ws = self.tmp / "ws_app"
        ws.mkdir()
        (ws / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        busy_port = sock.getsockname()[1]
        (ws / ".env").write_text(f"PORT={busy_port}\n", encoding="utf-8")
        try:
            with mock.patch("ngpowers.sdlc.worktree_fs.shutil.which", return_value="docker"), mock.patch(
                "ngpowers.sdlc.worktree_fs.run_subprocess", return_value=(True, "", "")
            ) as mock_sub:
                res = worktree.stop_worktree_services(workspace_dir=str(ws))
            self.assertEqual(res["status"], "success")
            self.assertTrue(res["compose_stopped"])
            self.assertEqual(res["configured_ports"], [busy_port])
            self.assertEqual(res["busy_ports"], [busy_port])
            called_cmd = mock_sub.call_args[0][0]
            self.assertEqual(called_cmd[:3], ["docker", "compose", "-f"])
            self.assertEqual(called_cmd[-1], "down")
        finally:
            sock.close()

    def test_validate_branch_name_run_cmd_and_dir_entry_checks(self):
        import contextlib
        import io

        self.assertEqual(worktree_fs._validate_branch_name("feat/TASK-123_ok"), "feat/TASK-123_ok")
        self.assertEqual(worktree_fs._validate_branch_name("main"), "main")
        for bad in ("", None, 42, "-flag", "a..b", "a\\b", "a b", "a\x1fb", "a\x7fb", "a;b", "a|b", "a$b"):
            with self.subTest(branch=bad):
                with self.assertRaises(ValueError):
                    worktree_fs._validate_branch_name(bad)

        # run_cmd: noisy success & failure vs quiet mode, plus string command branch
        out_buf, err_buf = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            ok, out, err = worktree_fs.run_cmd([sys.executable, "-c", "print('ok')"], quiet=False)
        self.assertTrue(ok)
        self.assertEqual(out, "ok")
        self.assertEqual(err, "")
        self.assertIn("Running:", out_buf.getvalue())
        self.assertEqual(err_buf.getvalue(), "")

        out_buf2, err_buf2 = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_buf2), contextlib.redirect_stderr(err_buf2):
            ok_fail, _, err_fail = worktree_fs.run_cmd(
                [sys.executable, "-c", "import sys; print('boom', file=sys.stderr); sys.exit(2)"],
                quiet=False,
            )
        self.assertFalse(ok_fail)
        self.assertIn("boom", err_fail)
        self.assertIn("Error:", err_buf2.getvalue())

        out_def = io.StringIO()
        with contextlib.redirect_stdout(out_def):
            ok_def, def_out, _ = worktree_fs.run_cmd([sys.executable, "-c", "print('hi')"])
        self.assertTrue(ok_def)
        self.assertEqual(def_out, "hi")
        self.assertIn("Running:", out_def.getvalue())

        out_q, err_q = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_q), contextlib.redirect_stderr(err_q):
            ok_qfail, _, _ = worktree_fs.run_cmd([sys.executable, "-c", "import sys; sys.exit(1)"], quiet=True)
        self.assertFalse(ok_qfail)
        self.assertEqual(out_q.getvalue(), "")
        self.assertEqual(err_q.getvalue(), "")

        # _dir_entry_is_link_or_junction with real file, real dir, and junction/symlink
        scan_root = self.tmp / "scan_root"
        real_sub = scan_root / "real_sub"
        target_sub = self.tmp / "junc_target"
        real_sub.mkdir(parents=True)
        target_sub.mkdir(parents=True)
        (scan_root / "plain.txt").write_text("x", encoding="utf-8")
        self.assertTrue(worktree_fs.create_junction(str(target_sub), str(scan_root / "linked_sub"), quiet=True))

        entries = {e.name: worktree_fs._dir_entry_is_link_or_junction(e) for e in os.scandir(scan_root)}
        self.assertFalse(entries["plain.txt"])
        self.assertFalse(entries["real_sub"])
        self.assertTrue(entries["linked_sub"])

    def test_setup_worktree_copies_env_without_package_json_preserves_example_and_base_ref(self):
        repo = self.tmp / "go_repo"
        repo.mkdir()
        (repo / ".ngpowers").mkdir()
        (repo / ".ngpowers" / "config.yml").write_text(
            'version: "2.0"\ngit:\n  target_branch: "main"\n',
            encoding="utf-8",
        )
        (repo / ".gitignore").write_text(".env\n", encoding="utf-8")
        (repo / ".env.example").write_text("PORT=8080\nEXAMPLE=1\n", encoding="utf-8")
        (repo / "main.go").write_text("package main\nfunc main() {}\n", encoding="utf-8")

        def _git(*args):
            subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)

        _git("init", "-b", "main")
        _git("config", "user.name", "Test")
        _git("config", "user.email", "test@example.com")
        _git("add", ".")
        _git("commit", "--no-verify", "-m", "init")
        (repo / ".env").write_text("PORT=18090\nSECRET_KEY=local\n", encoding="utf-8")
        _git("checkout", "-b", "side-branch")
        (repo / "side_only.txt").write_text("side\n", encoding="utf-8")
        _git("add", "side_only.txt")
        _git("commit", "--no-verify", "-m", "side")

        self.assertTrue(
            worktree.setup_worktree("feat/env-go", repo_dir=str(repo), base_ref="main")
        )
        wt = repo / ".ngpowers" / "workspaces" / "feat" / "env-go"
        self.assertTrue((wt / ".env").is_file())
        env_text = (wt / ".env").read_text(encoding="utf-8")
        self.assertIn("SECRET_KEY=local", env_text)
        self.assertNotIn("PORT=18090", env_text)
        # Tracked .env.example must NOT be overwritten or port-rewritten
        self.assertEqual((wt / ".env.example").read_text(encoding="utf-8"), "PORT=8080\nEXAMPLE=1\n")
        # --base-ref main must exclude commits from side-branch
        self.assertFalse((wt / "side_only.txt").exists())

    def test_stop_worktree_services_resolves_polyrepo_and_stream_branch(self):
        poly = self.tmp / "poly_root"
        svc = poly / "services" / "orders-api"
        svc.mkdir(parents=True)
        (poly / ".ngpowers").mkdir()
        (poly / ".ngpowers" / "config.yml").write_text(
            'version: "2.0"\n'
            'project:\n  type: "polyrepo"\n'
            'components:\n  orders-api:\n    path: "services/orders-api"\n'
            'git:\n  target_branch: "main"\n',
            encoding="utf-8",
        )
        subprocess.run(["git", "-C", str(svc), "init", "-b", "main"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(svc), "config", "user.name", "Test"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(svc), "config", "user.email", "test@example.com"], check=True, capture_output=True)
        (svc / "app.py").write_text("print('ok')\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(svc), "add", "."], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(svc), "commit", "--no-verify", "-m", "init"], check=True, capture_output=True)

        self.assertTrue(
            worktree.setup_worktree(
                "feat/TASK-900",
                repo_dir=str(svc),
                task_id="TASK-900",
                stream="backend",
            )
        )
        expected_wt = poly / ".ngpowers" / "workspaces" / "TASK-900--backend" / "orders-api"
        self.assertTrue(expected_wt.is_dir())
        (expected_wt / ".env").write_text("PORT=19091\n", encoding="utf-8")

        resolved = worktree_fs._resolve_worktree_dir_for_branch("feat/TASK-900--backend", repo_dir=str(poly))
        self.assertEqual(os.path.normcase(os.path.abspath(resolved)), os.path.normcase(os.path.abspath(str(expected_wt))))

        res = worktree.stop_worktree_services(branch_name="feat/TASK-900--backend", repo_dir=str(poly))
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["configured_ports"], [19091])
        self.assertEqual(os.path.normcase(os.path.abspath(res["workspace_dir"])), os.path.normcase(os.path.abspath(str(expected_wt))))

    def test_slash_branch_worktrees_get_distinct_ports_and_exclude_unignored_env(self):
        repo = self.tmp / "slash_ports_repo"
        repo.mkdir()
        (repo / ".ngpowers").mkdir()
        (repo / ".ngpowers" / "config.yml").write_text(
            'version: "2.0"\ngit:\n  target_branch: "main"\n',
            encoding="utf-8",
        )
        (repo / "main.go").write_text("package main\nfunc main() {}\n", encoding="utf-8")

        def _git(*args, cwd=repo):
            return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True)

        _git("init", "-b", "main")
        _git("config", "user.name", "Test")
        _git("config", "user.email", "test@example.com")
        _git("add", ".")
        _git("commit", "--no-verify", "-m", "init")
        # Intentionally NOT listed in .gitignore
        (repo / ".env").write_text("PORT=19200\n", encoding="utf-8")

        self.assertTrue(worktree.setup_worktree("feat/TASK-10", repo_dir=str(repo)))
        self.assertTrue(worktree.setup_worktree("feat/TASK-11", repo_dir=str(repo)))

        wt1 = repo / ".ngpowers" / "workspaces" / "feat" / "TASK-10"
        wt2 = repo / ".ngpowers" / "workspaces" / "feat" / "TASK-11"
        p1 = worktree._collect_env_ports(str(wt1))
        p2 = worktree._collect_env_ports(str(wt2))
        self.assertEqual(len(p1), 1)
        self.assertEqual(len(p2), 1)
        self.assertNotEqual(p1[0], p2[0], "Concurrent slash-branch worktrees must receive distinct ports")

        # Copied un-gitignored .env must be excluded via git info/exclude so worktree stays clean
        self.assertEqual(_git("status", "--porcelain", cwd=wt1).stdout.strip(), "")
        self.assertEqual(_git("status", "--porcelain", cwd=wt2).stdout.strip(), "")

    def test_archive_cli_accepts_local_merge_and_skip_push_flags(self):
        from ngpowers.sdlc import archive_task

        for flag in ("--local-merge", "--skip-push"):
            with self.subTest(flag=flag):
                with mock.patch.object(
                    archive_task,
                    "archive_task",
                    return_value={"status": "success", "archived_dir": "docs/archive/2026/Q4/TASK-1"},
                ) as m_arc, mock.patch.object(
                    sys,
                    "argv",
                    ["archive_task", "TASK-1", "--dir", str(self.tmp), flag],
                ):
                    archive_task.main()
                self.assertTrue(m_arc.called)
                self.assertTrue(m_arc.call_args.kwargs["skip_push"])


if __name__ == "__main__":
    unittest.main()

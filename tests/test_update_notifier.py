#!/usr/bin/env python3
"""Unit tests for NGPowers non-blocking Update Notifier and 24h cache."""

import http.server
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ngpowers.core.network import DeadlineHttpTransport, MirrorHttpClient
from ngpowers.core.update_notifier import (
    check_updates_now,
    is_newer_version,
    maybe_notify_and_refresh,
    parse_semver,
    should_display_update_notice,
)


class _UpdatesHandler(http.server.BaseHTTPRequestHandler):
    payload = {
        "latest_version": "9.9.0",
        "release_url": "https://docs.ngpowers.dev/changelog#v9.9.0",
    }

    def log_message(self, format, *args):
        return

    def do_GET(self):
        raw = json.dumps(self.__class__.payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class _DropHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def do_GET(self):
        self.connection.close()


class TestUpdateNotifier(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_upd_"))
        self.cache_dir = self.tmp / "cache"
        self.proj_dir = self.tmp / "proj"
        (self.proj_dir / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (self.proj_dir / ".ngpowers" / "config.yml").write_text("version: '2.0'\n", encoding="utf-8")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._old_cache = os.environ.get("NGPOWERS_CACHE_DIR")
        os.environ["NGPOWERS_CACHE_DIR"] = str(self.cache_dir)

    def tearDown(self):
        if self._old_cache is None:
            os.environ.pop("NGPOWERS_CACHE_DIR", None)
        else:
            os.environ["NGPOWERS_CACHE_DIR"] = self._old_cache
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_semver_comparison(self):
        self.assertTrue(is_newer_version("2.4.0", "2.3.0"))
        self.assertTrue(is_newer_version("v2.4.0", "2.4.0-rc.1"))
        self.assertFalse(is_newer_version("2.3.0", "2.3.0"))
        self.assertFalse(is_newer_version("not-a-ver", "2.3.0"))
        self.assertIsNotNone(parse_semver("2.3.0"))

    def test_check_updates_now_fails_over_and_rewrites_release_url(self):
        dev_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _DropHandler)
        ru_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _UpdatesHandler)
        threading.Thread(target=dev_srv.serve_forever, daemon=True).start()
        threading.Thread(target=ru_srv.serve_forever, daemon=True).start()
        try:
            client = MirrorHttpClient(
                project_root=str(self.proj_dir),
                cache_dir=str(self.cache_dir),
                env={"NGPOWERS_CACHE_DIR": str(self.cache_dir)},
                transport=DeadlineHttpTransport(connect_timeout_ms=300, read_timeout_ms=300, attempt_deadline_ms=400),
                mirror_bases={
                    "dev": {"updates": f"http://127.0.0.1:{dev_srv.server_address[1]}"},
                    "ru": {"updates": f"http://127.0.0.1:{ru_srv.server_address[1]}"},
                },
            )
            res = check_updates_now(
                force=True,
                project_root=str(self.proj_dir),
                cache_dir=str(self.cache_dir),
                env={"NGPOWERS_CACHE_DIR": str(self.cache_dir)},
                client=client,
            )
            self.assertEqual(res["status"], "ok")
            self.assertTrue(res["update_available"])
            self.assertEqual(res["mirror"], "ru")
            self.assertEqual(res["release_url"], "https://docs.ngpowers.ru/changelog#v9.9.0")
            self.assertTrue((self.cache_dir / "update_state.json").is_file())
        finally:
            dev_srv.shutdown()
            dev_srv.server_close()
            ru_srv.shutdown()
            ru_srv.server_close()

    def test_suppression_for_help_json_ci_non_tty_and_agent_commands(self):
        base_env = {"NGPOWERS_CACHE_DIR": str(self.cache_dir)}
        self.assertTrue(
            should_display_update_notice(
                ["doctor"],
                is_tty_stdout=True,
                is_tty_stderr=True,
                env=base_env,
                project_root=str(self.proj_dir),
            )
        )
        for bad_argv in (
            [],
            ["--help"],
            ["-h"],
            ["help"],
            ["doctor", "--json"],
            ["doctor", "--quiet"],
            ["triage-go", "--format", "json"],
            ["agy-hooks", "--format", "antigravity"],
            ["mcp", "--mode", "bridge"],
            ["network", "status"],
            ["version"],
        ):
            self.assertFalse(
                should_display_update_notice(
                    bad_argv,
                    is_tty_stdout=True,
                    is_tty_stderr=True,
                    env=base_env,
                    project_root=str(self.proj_dir),
                ),
                f"Expected suppressed for {bad_argv}",
            )

        self.assertFalse(should_display_update_notice(["doctor"], is_tty_stdout=False, is_tty_stderr=True, env=base_env))
        self.assertFalse(should_display_update_notice(["doctor"], is_tty_stdout=True, is_tty_stderr=False, env=base_env))
        self.assertFalse(should_display_update_notice(["doctor"], is_tty_stdout=True, is_tty_stderr=True, env={**base_env, "CI": "true"}))
        self.assertFalse(should_display_update_notice(["doctor"], is_tty_stdout=True, is_tty_stderr=True, env={**base_env, "NO_UPDATE_NOTIFIER": "1"}))
        self.assertFalse(should_display_update_notice(["doctor"], is_tty_stdout=True, is_tty_stderr=True, env={**base_env, "NGPOWERS_OFFLINE": "1"}))

    def test_maybe_notify_writes_only_stderr_and_rate_limits_24h(self):
        now = time.time()
        (self.cache_dir / "update_state.json").write_text(
            json.dumps({
                "schema_version": 1,
                "checked_at": now - 10,
                "latest_version": "9.9.0",
                "release_url": "https://docs.ngpowers.ru/",
                "last_notified_at": 0.0,
                "mirror": "ru",
                "error": "",
            }),
            encoding="utf-8",
        )
        err_buf = io.StringIO()
        with mock.patch("ngpowers.core.update_notifier.spawn_detached_worker", return_value=False):
            msg1 = maybe_notify_and_refresh(
                ["doctor"],
                project_root=str(self.proj_dir),
                cache_dir=str(self.cache_dir),
                env={"NGPOWERS_CACHE_DIR": str(self.cache_dir)},
                stderr_stream=err_buf,
                is_tty_stdout=True,
                is_tty_stderr=True,
                now=now,
            )
            msg2 = maybe_notify_and_refresh(
                ["doctor"],
                project_root=str(self.proj_dir),
                cache_dir=str(self.cache_dir),
                env={"NGPOWERS_CACHE_DIR": str(self.cache_dir)},
                stderr_stream=err_buf,
                is_tty_stdout=True,
                is_tty_stderr=True,
                now=now + 60,
            )
        self.assertIsNotNone(msg1)
        self.assertIn("9.9.0", err_buf.getvalue())
        self.assertIsNone(msg2)


if __name__ == "__main__":
    unittest.main()

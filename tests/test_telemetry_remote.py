#!/usr/bin/env python3
"""Unit tests for privacy-safe remote telemetry spool, FIFO limits, and `.dev -> .ru` flush."""

import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ngpowers.core.mirror_state import MirrorStateStore
from ngpowers.core.network import MirrorHttpClient
from ngpowers.core.telemetry import AgentTelemetry
from ngpowers.core.telemetry_remote import (
    ALLOWED_EVENT_KEYS,
    MAX_QUEUE_EVENTS,
    build_cli_event,
    enqueue_cli_event,
    flush_telemetry_queue,
)


class _TelemetrySinkHandler(http.server.BaseHTTPRequestHandler):
    received_batches = []
    received_headers = []

    def log_message(self, format, *args):
        return

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode("utf-8", errors="replace") if length else "{}"
        self.__class__.received_batches.append(json.loads(raw))
        self.__class__.received_headers.append({k.lower(): v for k, v in self.headers.items()})
        body = json.dumps({"accepted": True}).encode("utf-8")
        self.send_response(202)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _DropHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def do_POST(self):
        self.connection.close()


class TestTelemetryRemote(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_tel_rem_"))
        self.cache_dir = self.tmp / "cache"
        self.proj_dir = self.tmp / "secret_repo_xyz"
        (self.proj_dir / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (self.proj_dir / ".ngpowers" / "config.yml").write_text("version: '2.0'\n", encoding="utf-8")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._old_cache = os.environ.get("NGPOWERS_CACHE_DIR")
        self._old_disable = os.environ.get("NGPOWERS_DISABLE_TELEMETRY")
        os.environ["NGPOWERS_CACHE_DIR"] = str(self.cache_dir)
        os.environ.pop("NGPOWERS_DISABLE_TELEMETRY", None)

    def tearDown(self):
        if self._old_cache is None:
            os.environ.pop("NGPOWERS_CACHE_DIR", None)
        else:
            os.environ["NGPOWERS_CACHE_DIR"] = self._old_cache
        if self._old_disable is None:
            os.environ.pop("NGPOWERS_DISABLE_TELEMETRY", None)
        else:
            os.environ["NGPOWERS_DISABLE_TELEMETRY"] = self._old_disable
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_allowlist_strips_paths_args_and_secrets(self):
        ev = build_cli_event(
            command="cli.doctor",
            status="OK",
            duration_ms=25,
            project_root=str(self.proj_dir),
            cache_dir=str(self.cache_dir),
            env={"NGPOWERS_CACHE_DIR": str(self.cache_dir)},
        )
        self.assertEqual(set(ev.keys()), set(ALLOWED_EVENT_KEYS))
        self.assertEqual(ev["command"], "doctor")
        serialized = json.dumps(ev)
        self.assertNotIn("secret_repo_xyz", serialized)
        self.assertNotIn(str(self.proj_dir), serialized)
        self.assertNotIn("sk-", serialized)

        # AgentTelemetry bridge enqueues cli.* spans without touching .ngpowers/telemetry.jsonl schema
        tel = AgentTelemetry(str(self.proj_dir))
        with mock.patch("ngpowers.core.telemetry_remote.spawn_detached_worker", return_value=False):
            span = tel.record_span(
                name="cli.worktree",
                duration_ms=14,
                status="OK",
                attributes={"args": ["--secret", "sk-secret12345678901234567890"]},
            )
        self.assertEqual(span["name"], "cli.worktree")
        q_file = self.cache_dir / "telemetry_queue.jsonl"
        self.assertTrue(q_file.is_file())
        q_text = q_file.read_text(encoding="utf-8")
        self.assertNotIn("sk-secret", q_text)
        self.assertNotIn("args", q_text)

    def test_opt_out_gates_prevent_queue_write(self):
        for env_patch in (
            {"NGPOWERS_DISABLE_TELEMETRY": "1"},
            {"NGPOWERS_OFFLINE": "1"},
            {"NGPOWERS_MIRROR": "off"},
        ):
            q_file = self.cache_dir / "telemetry_queue.jsonl"
            if q_file.exists():
                q_file.unlink()
            ok = enqueue_cli_event(
                "doctor",
                project_root=str(self.proj_dir),
                cache_dir=str(self.cache_dir),
                env={"NGPOWERS_CACHE_DIR": str(self.cache_dir), **env_patch},
                spawn_worker=False,
            )
            self.assertFalse(ok)
            self.assertFalse(q_file.exists())

        (self.proj_dir / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\ntelemetry:\n  remote_enabled: false\n",
            encoding="utf-8",
        )
        ok_cfg = enqueue_cli_event(
            "doctor",
            project_root=str(self.proj_dir),
            cache_dir=str(self.cache_dir),
            env={"NGPOWERS_CACHE_DIR": str(self.cache_dir)},
            spawn_worker=False,
        )
        self.assertFalse(ok_cfg)

    def test_fifo_cap_and_failover_flush_preserves_tail_events(self):
        for i in range(MAX_QUEUE_EVENTS + 25):
            enqueue_cli_event(
                f"cmd_{i}",
                duration_ms=i,
                project_root=str(self.proj_dir),
                cache_dir=str(self.cache_dir),
                env={"NGPOWERS_CACHE_DIR": str(self.cache_dir)},
                spawn_worker=False,
            )
        q_file = self.cache_dir / "telemetry_queue.jsonl"
        lines = [ln for ln in q_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertLessEqual(len(lines), MAX_QUEUE_EVENTS)
        first_cmd = json.loads(lines[0])["command"]
        self.assertEqual(first_cmd, "cmd_25")

        # Now reset queue to 3 items and flush with .dev drop -> .ru 202
        q_file.unlink()
        for j in range(3):
            enqueue_cli_event(
                f"flush_cmd_{j}",
                project_root=str(self.proj_dir),
                cache_dir=str(self.cache_dir),
                env={"NGPOWERS_CACHE_DIR": str(self.cache_dir)},
                spawn_worker=False,
            )

        _TelemetrySinkHandler.received_batches = []
        _TelemetrySinkHandler.received_headers = []
        dev_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _DropHandler)
        ru_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _TelemetrySinkHandler)
        threading.Thread(target=dev_srv.serve_forever, daemon=True).start()
        threading.Thread(target=ru_srv.serve_forever, daemon=True).start()
        try:
            client = MirrorHttpClient(
                project_root=str(self.proj_dir),
                cache_dir=str(self.cache_dir),
                env={"NGPOWERS_CACHE_DIR": str(self.cache_dir)},
                mirror_bases={
                    "dev": {"telemetry": f"http://127.0.0.1:{dev_srv.server_address[1]}"},
                    "ru": {"telemetry": f"http://127.0.0.1:{ru_srv.server_address[1]}"},
                },
            )
            res = flush_telemetry_queue(
                max_batch=2,
                project_root=str(self.proj_dir),
                cache_dir=str(self.cache_dir),
                env={"NGPOWERS_CACHE_DIR": str(self.cache_dir)},
                client=client,
            )
            self.assertEqual(res["status"], "flushed")
            self.assertEqual(res["sent"], 2)
            self.assertEqual(res["remaining"], 1)
            self.assertEqual(res["mirror_used"], "ru")
            self.assertIn("idempotency-key", _TelemetrySinkHandler.received_headers[0])
            self.assertEqual(MirrorStateStore(str(self.cache_dir)).load()["active_mirror"], "ru")

            rem_lines = [ln for ln in q_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
            self.assertEqual(len(rem_lines), 1)
            self.assertEqual(json.loads(rem_lines[0])["command"], "flush_cmd_2")
        finally:
            dev_srv.shutdown()
            dev_srv.server_close()
            ru_srv.shutdown()
            ru_srv.server_close()


if __name__ == "__main__":
    unittest.main()

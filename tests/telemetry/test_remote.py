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

ROOT = Path(__file__).resolve().parents[2]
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
        (self.proj_dir / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\nnetwork:\n  connect_timeout_sec: 5\n  read_timeout_sec: 5\n",
            encoding="utf-8",
        )
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._old_cache = os.environ.get("NGPOWERS_CACHE_DIR")
        self._old_disable = os.environ.get("NGPOWERS_DISABLE_TELEMETRY")
        self._old_remote = os.environ.get("NGPOWERS_REMOTE_TELEMETRY")
        os.environ["NGPOWERS_CACHE_DIR"] = str(self.cache_dir)
        os.environ.pop("NGPOWERS_DISABLE_TELEMETRY", None)
        os.environ.pop("NGPOWERS_REMOTE_TELEMETRY", None)

    def tearDown(self):
        if self._old_cache is None:
            os.environ.pop("NGPOWERS_CACHE_DIR", None)
        else:
            os.environ["NGPOWERS_CACHE_DIR"] = self._old_cache
        if self._old_disable is None:
            os.environ.pop("NGPOWERS_DISABLE_TELEMETRY", None)
        else:
            os.environ["NGPOWERS_DISABLE_TELEMETRY"] = self._old_disable
        if self._old_remote is None:
            os.environ.pop("NGPOWERS_REMOTE_TELEMETRY", None)
        else:
            os.environ["NGPOWERS_REMOTE_TELEMETRY"] = self._old_remote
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
        self.assertEqual(set(ev.keys()).issubset(set(ALLOWED_EVENT_KEYS)), True)
        self.assertEqual(ev["command"], "doctor")
        self.assertEqual(ev["event_type"], "command_run")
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

    def test_empty_queue_deterministic_idempotency_and_both_mirrors_down(self):
        from ngpowers.core.telemetry_remote import compute_idempotency_key

        # Empty queue (and corrupt-only queue) -> 0 network calls.
        _TelemetrySinkHandler.received_batches = []
        _TelemetrySinkHandler.received_headers = []
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _TelemetrySinkHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        dead_dev = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _DropHandler)
        dead_ru = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _DropHandler)
        threading.Thread(target=dead_dev.serve_forever, daemon=True).start()
        threading.Thread(target=dead_ru.serve_forever, daemon=True).start()
        try:
            env = {"NGPOWERS_CACHE_DIR": str(self.cache_dir)}
            ok_client = MirrorHttpClient(
                project_root=str(self.proj_dir),
                cache_dir=str(self.cache_dir),
                env=env,
                mirror_bases={
                    "dev": {"telemetry": f"http://127.0.0.1:{srv.server_address[1]}"},
                    "ru": {"telemetry": f"http://127.0.0.1:{srv.server_address[1]}"},
                },
            )
            res_empty = flush_telemetry_queue(project_root=str(self.proj_dir), cache_dir=str(self.cache_dir), env=env, client=ok_client)
            self.assertEqual(res_empty["status"], "empty")
            self.assertEqual(len(_TelemetrySinkHandler.received_batches), 0)

            q_file = self.cache_dir / "telemetry_queue.jsonl"
            q_file.write_text("{not-json\n\n{\"event_id\":\"bad\"}\n", encoding="utf-8")
            res_corrupt = flush_telemetry_queue(project_root=str(self.proj_dir), cache_dir=str(self.cache_dir), env=env, client=ok_client)
            self.assertEqual(res_corrupt["status"], "empty")
            self.assertEqual(len(_TelemetrySinkHandler.received_batches), 0)

            # Enqueue 1 event and verify deterministic Idempotency-Key across retry.
            self.assertTrue(enqueue_cli_event("doctor", project_root=str(self.proj_dir), cache_dir=str(self.cache_dir), env=env, spawn_worker=False))
            k1 = compute_idempotency_key("550e8400-e29b-41d4-a716-446655440000", ["ev-b", "ev-a"])
            k2 = compute_idempotency_key("550e8400-e29b-41d4-a716-446655440000", ["ev-a", "ev-b"])
            self.assertEqual(k1, k2)

            # Both mirrors down -> deferred, events preserved, offline backoff set, no exception.
            down_client = MirrorHttpClient(
                project_root=str(self.proj_dir),
                cache_dir=str(self.cache_dir),
                env=env,
                mirror_bases={
                    "dev": {"telemetry": f"http://127.0.0.1:{dead_dev.server_address[1]}"},
                    "ru": {"telemetry": f"http://127.0.0.1:{dead_ru.server_address[1]}"},
                },
            )
            res_down = flush_telemetry_queue(project_root=str(self.proj_dir), cache_dir=str(self.cache_dir), env=env, client=down_client)
            self.assertEqual(res_down["status"], "deferred")
            self.assertEqual(res_down["remaining"], 1)
            self.assertTrue(MirrorStateStore(str(self.cache_dir)).is_offline_cooldown())
            rem = [ln for ln in q_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
            self.assertEqual(len(rem), 1)
        finally:
            srv.shutdown()
            srv.server_close()
            dead_dev.shutdown()
            dead_dev.server_close()
            dead_ru.shutdown()
            dead_ru.server_close()

    def test_real_http_retry_sends_identical_idempotency_key_and_no_batch_id(self):
        attempts = []

        class _FlakyHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length).decode("utf-8", errors="replace") if length else "{}"
                attempts.append({
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": json.loads(raw),
                })
                if len(attempts) == 1:
                    self.send_response(500)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(202)
                self.send_header("Content-Length", "0")
                self.end_headers()

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _FlakyHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            env = {"NGPOWERS_CACHE_DIR": str(self.cache_dir)}
            self.assertTrue(enqueue_cli_event("doctor", project_root=str(self.proj_dir), cache_dir=str(self.cache_dir), env=env, spawn_worker=False))
            client = MirrorHttpClient(
                project_root=str(self.proj_dir),
                cache_dir=str(self.cache_dir),
                env=env,
                mirror_bases={
                    "dev": {"telemetry": f"http://127.0.0.1:{srv.server_address[1]}"},
                    "ru": {"telemetry": f"http://127.0.0.1:{srv.server_address[1]}"},
                },
            )
            # First flush fails on dev (500), tries ru (also fails with 202? no, reset state so 1st flush sees 500 only).
            dev_only_client = MirrorHttpClient(
                project_root=str(self.proj_dir),
                cache_dir=str(self.cache_dir),
                env={**env, "NGPOWERS_MIRROR": "dev"},
                mirror_bases={
                    "dev": {"telemetry": f"http://127.0.0.1:{srv.server_address[1]}"},
                    "ru": {"telemetry": f"http://127.0.0.1:{srv.server_address[1]}"},
                },
            )
            res1 = flush_telemetry_queue(project_root=str(self.proj_dir), cache_dir=str(self.cache_dir), env={**env, "NGPOWERS_MIRROR": "dev"}, client=dev_only_client)
            self.assertEqual(res1["status"], "deferred")
            self.assertEqual(res1["remaining"], 1)

            res2 = flush_telemetry_queue(project_root=str(self.proj_dir), cache_dir=str(self.cache_dir), env={**env, "NGPOWERS_MIRROR": "dev"}, client=dev_only_client)
            self.assertEqual(res2["status"], "flushed")
            self.assertEqual(res2["sent"], 1)
            self.assertEqual(len(attempts), 2)
            self.assertEqual(attempts[0]["headers"]["idempotency-key"], attempts[1]["headers"]["idempotency-key"])
            for att in attempts:
                self.assertNotIn("batch_id", att["body"])
                self.assertNotIn("mirror", att["body"])
                self.assertNotIn("ingest_zone", att["body"])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_full_failover_sticky_ttl_deferred_probe_and_recovery_to_dev(self):
        import time

        dev_state = {"alive": False, "post_ok": False, "posts": 0, "probes": 0}
        ru_state = {"alive": True, "posts": 0}

        class _DevSwitchHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_GET(self):
                if not dev_state["alive"]:
                    self.connection.close()
                    return
                dev_state["probes"] += 1
                body = b'{"status":"ok"}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                if not dev_state["alive"]:
                    self.connection.close()
                    return
                length = int(self.headers.get("Content-Length") or 0)
                if length > 0:
                    self.rfile.read(length)
                if not dev_state["post_ok"]:
                    self.send_response(503)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                dev_state["posts"] += 1
                self.send_response(202)
                self.send_header("Content-Length", "0")
                self.end_headers()

        class _RuSwitchHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_POST(self):
                if not ru_state["alive"]:
                    self.connection.close()
                    return
                length = int(self.headers.get("Content-Length") or 0)
                if length > 0:
                    self.rfile.read(length)
                ru_state["posts"] += 1
                self.send_response(202)
                self.send_header("Content-Length", "0")
                self.end_headers()

        dev_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _DevSwitchHandler)
        ru_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _RuSwitchHandler)
        threading.Thread(target=dev_srv.serve_forever, daemon=True).start()
        threading.Thread(target=ru_srv.serve_forever, daemon=True).start()
        try:
            env = {"NGPOWERS_CACHE_DIR": str(self.cache_dir)}
            bases = {
                "dev": {"telemetry": f"http://127.0.0.1:{dev_srv.server_address[1]}", "updates": f"http://127.0.0.1:{dev_srv.server_address[1]}"},
                "ru": {"telemetry": f"http://127.0.0.1:{ru_srv.server_address[1]}", "updates": f"http://127.0.0.1:{ru_srv.server_address[1]}"},
            }
            client = MirrorHttpClient(project_root=str(self.proj_dir), cache_dir=str(self.cache_dir), env=env, mirror_bases=bases)

            # 1. .dev down -> failover to .ru with 12h sticky TTL and 60m probe interval.
            self.assertTrue(enqueue_cli_event("doctor", project_root=str(self.proj_dir), cache_dir=str(self.cache_dir), env=env, spawn_worker=False))
            now_before = time.time()
            res1 = flush_telemetry_queue(project_root=str(self.proj_dir), cache_dir=str(self.cache_dir), env=env, client=client)
            self.assertEqual(res1["status"], "flushed", res1)
            self.assertEqual(res1["mirror_used"], "ru", res1)
            store = MirrorStateStore(str(self.cache_dir))
            st = store.load()
            self.assertEqual(st["active_mirror"], "ru")
            self.assertGreater(float(st["expires_at"]), now_before + 11 * 3600)
            self.assertGreater(float(st["next_probe_after"]), now_before + 55 * 60)

            # 2. Age next_probe_after into the past, take .ru down, bring .dev back up.
            # flush returns deferred on .ru, then probe_dev() restores active_mirror = "dev".
            st["next_probe_after"] = time.time() - 10.0
            store.save(st)
            ru_state["alive"] = False
            dev_state["alive"] = True
            self.assertTrue(enqueue_cli_event("init", project_root=str(self.proj_dir), cache_dir=str(self.cache_dir), env=env, spawn_worker=False))
            res2 = flush_telemetry_queue(project_root=str(self.proj_dir), cache_dir=str(self.cache_dir), env=env, client=client)
            self.assertEqual(res2["status"], "deferred", res2)
            self.assertGreaterEqual(dev_state["probes"], 1)
            self.assertEqual(store.load()["active_mirror"], "dev")

            # 3. Next flush routes straight back to recovered .dev.
            dev_state["post_ok"] = True
            res3 = flush_telemetry_queue(project_root=str(self.proj_dir), cache_dir=str(self.cache_dir), env=env, client=client)
            self.assertEqual(res3["status"], "flushed", res3)
            self.assertEqual(res3["mirror_used"], "dev", res3)
            self.assertGreaterEqual(dev_state["posts"], 1)
        finally:
            dev_srv.shutdown()
            dev_srv.server_close()
            ru_srv.shutdown()
            ru_srv.server_close()

    def test_ensure_telemetry_health_repairs_invalid_queue_lines(self):
        from ngpowers.core.telemetry_remote import ensure_telemetry_health, read_queued_events

        env = {"NGPOWERS_CACHE_DIR": str(self.cache_dir)}
        valid_ev = build_cli_event(
            command="cli.doctor",
            status="OK",
            duration_ms=11,
            project_root=str(self.proj_dir),
            cache_dir=str(self.cache_dir),
            env=env,
        )
        legacy_ev = {
            "client_id": "89e4cab7eeaa481c833ba48ad4d95476",
            "command": "hydrate_state",
            "ngpowers_version": "2.3.0",
            "ts": "2026-12-20T13:54:03Z",
        }
        q_file = self.cache_dir / "telemetry_queue.jsonl"
        q_file.write_text(
            "\n".join([
                json.dumps(legacy_ev),
                "{corrupt json",
                json.dumps(valid_ev),
            ]) + "\n",
            encoding="utf-8",
        )

        # 1. Mixed file: inspect reports 1 valid + 2 invalid; repair compacts to 1 valid.
        before = ensure_telemetry_health(project_root=str(self.proj_dir), repair=False, cache_dir=str(self.cache_dir), env=env)
        self.assertEqual(before["queued_events"], 1)
        self.assertEqual(before["invalid_queue_lines"], 2)

        after = ensure_telemetry_health(project_root=str(self.proj_dir), repair=True, cache_dir=str(self.cache_dir), env=env)
        self.assertEqual(after["queued_events"], 1)
        self.assertEqual(after["invalid_queue_lines"], 0)
        self.assertIn("telemetry_queue:pruned_2_invalid", after["repairs"])
        surviving = read_queued_events(cache_dir=str(self.cache_dir), env=env, limit=10)
        self.assertEqual(len(surviving), 1)
        self.assertEqual(surviving[0]["event_id"], valid_ev["event_id"])

        # 2. Only invalid/legacy lines: repair removes the queue file.
        q_file.write_text(json.dumps(legacy_ev) + "\nnot-json\n", encoding="utf-8")
        cleaned = ensure_telemetry_health(project_root=str(self.proj_dir), repair=True, cache_dir=str(self.cache_dir), env=env)
        self.assertEqual(cleaned["queued_events"], 0)
        self.assertEqual(cleaned["invalid_queue_lines"], 0)
        self.assertIn("telemetry_queue:pruned_2_invalid", cleaned["repairs"])
        self.assertFalse(q_file.exists())

        # 3. Replace failure (e.g. Windows file lock / antivirus): fail-silent, queue preserved, no leftover .tmp.
        mixed_content = "\n".join([json.dumps(legacy_ev), json.dumps(valid_ev)]) + "\n"
        q_file.write_text(mixed_content, encoding="utf-8")
        with mock.patch("ngpowers.core.telemetry_remote.os.replace", side_effect=PermissionError("locked by antivirus")):
            failed = ensure_telemetry_health(project_root=str(self.proj_dir), repair=True, cache_dir=str(self.cache_dir), env=env)
        self.assertEqual(failed["queued_events"], 1)
        self.assertEqual(failed["invalid_queue_lines"], 1)
        self.assertEqual([r for r in failed["repairs"] if r.startswith("telemetry_queue:pruned_")], [])
        self.assertEqual(q_file.read_text(encoding="utf-8"), mixed_content)
        self.assertEqual(list(self.cache_dir.glob("*.repair.*.tmp")), [])

    def test_classify_error_events_exit_codes(self):
        from ngpowers.core.telemetry_remote import classify_error

        self.assertEqual(classify_error(command="events", exit_code=1), ("validation_error", "validation_failed"))
        self.assertEqual(classify_error(command="events", exit_code=2), ("cli_usage_error", "cli_usage_error"))


if __name__ == "__main__":
    unittest.main()

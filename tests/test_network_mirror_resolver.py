#!/usr/bin/env python3
"""Unit and local-socket tests for NGPowers endpoint resolution, mirror failover, and sticky cache."""

import http.server
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ngpowers.core.config import get_network_config, get_user_config_dir
from ngpowers.core.mirror_state import MirrorStateStore, acquire_worker_lock
from ngpowers.core.network import (
    DeadlineHttpTransport,
    EndpointResolver,
    FailureKind,
    MirrorHttpClient,
    rewrite_mirror_url,
    validate_http_url,
)


def _unused_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class _TestHTTPServer(http.server.ThreadingHTTPServer):
    allow_reuse_address = True


class _HandlerState:
    def __init__(self, mode: str = "ok", body=None, status: int = 200, content_type: str = "application/json"):
        self.mode = mode
        self.body = body if body is not None else {"ok": True}
        self.status = status
        self.content_type = content_type
        self.hits = 0
        self.delay_s = 0.0
        self.redirect_to = "https://isp-block.example.invalid/blocked"


def _start_mock_server(state: _HandlerState):
    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def _handle(self):
            state.hits += 1
            if state.delay_s > 0:
                time.sleep(state.delay_s)
            if state.mode == "drop":
                self.connection.close()
                return
            if state.mode == "redirect":
                self.send_response(302)
                self.send_header("Location", state.redirect_to)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if isinstance(state.body, (dict, list)):
                raw = json.dumps(state.body).encode("utf-8")
            else:
                raw = str(state.body).encode("utf-8")
            self.send_response(state.status)
            self.send_header("Content-Type", state.content_type)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            self._handle()

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            self._handle()

    srv = _TestHTTPServer(("127.0.0.1", 0), _Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


class TestMirrorResolverFoundation(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_net_"))
        self.cache_dir = self.tmp / "cache"
        self.proj_dir = self.tmp / "proj"
        (self.proj_dir / ".ngpowers").mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._old_cache = os.environ.get("NGPOWERS_CACHE_DIR")
        os.environ["NGPOWERS_CACHE_DIR"] = str(self.cache_dir)

    def tearDown(self):
        if self._old_cache is None:
            os.environ.pop("NGPOWERS_CACHE_DIR", None)
        else:
            os.environ["NGPOWERS_CACHE_DIR"] = self._old_cache
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_failover_dev_to_ru_and_sticky_cache_avoids_repeat_dev_hit(self):
        dev_state = _HandlerState(mode="drop")
        ru_state = _HandlerState(mode="ok", body={"accepted": True}, status=202)
        dev_srv, dev_base = _start_mock_server(dev_state)
        ru_srv, ru_base = _start_mock_server(ru_state)
        try:
            bases = {"dev": {"telemetry": dev_base, "updates": dev_base}, "ru": {"telemetry": ru_base, "updates": ru_base}}
            client = MirrorHttpClient(
                project_root=str(self.proj_dir),
                cache_dir=str(self.cache_dir),
                env={"NGPOWERS_CACHE_DIR": str(self.cache_dir)},
                mirror_bases=bases,
            )
            r1 = client.request("telemetry", method="POST", json_body={"event": "ping"}, spawn_probe_on_sticky=False)
            self.assertTrue(r1.ok, r1.error)
            self.assertEqual(r1.status_code, 202)
            self.assertEqual(r1.mirror, "ru")
            self.assertEqual(dev_state.hits, 1)
            self.assertEqual(ru_state.hits, 1)

            st = MirrorStateStore(str(self.cache_dir)).load()
            self.assertEqual(st["active_mirror"], "ru")
            self.assertGreater(st["expires_at"], time.time())

            # Second call in a fresh client instance must route directly to .ru without touching .dev
            client2 = MirrorHttpClient(
                project_root=str(self.proj_dir),
                cache_dir=str(self.cache_dir),
                env={"NGPOWERS_CACHE_DIR": str(self.cache_dir)},
                mirror_bases=bases,
            )
            r2 = client2.request("telemetry", method="POST", json_body={"event": "ping2"}, spawn_probe_on_sticky=False)
            self.assertTrue(r2.ok)
            self.assertEqual(r2.mirror, "ru")
            self.assertEqual(dev_state.hits, 1)
            self.assertEqual(ru_state.hits, 2)
        finally:
            dev_srv.shutdown()
            dev_srv.server_close()
            ru_srv.shutdown()
            ru_srv.server_close()

    def test_timeout_and_block_page_triggers_failover_within_deadline(self):
        dev_state = _HandlerState(mode="ok", body="<html>Blocked</html>", status=200, content_type="text/html")
        ru_state = _HandlerState(mode="ok", body={"latest_version": "2.4.0"}, status=200)
        dev_srv, dev_base = _start_mock_server(dev_state)
        ru_srv, ru_base = _start_mock_server(ru_state)
        try:
            bases = {"dev": {"updates": dev_base}, "ru": {"updates": ru_base}}
            client = MirrorHttpClient(
                project_root=str(self.proj_dir),
                cache_dir=str(self.cache_dir),
                env={"NGPOWERS_CACHE_DIR": str(self.cache_dir)},
                transport=DeadlineHttpTransport(connect_timeout_ms=250, read_timeout_ms=250, attempt_deadline_ms=350),
                mirror_bases=bases,
            )
            resp = client.request("updates", expect_json=True, spawn_probe_on_sticky=False)
            self.assertTrue(resp.ok)
            self.assertEqual(resp.mirror, "ru")
            self.assertEqual(resp.json_data["latest_version"], "2.4.0")

            # Also verify slow timeout triggers failover cleanly within bounded time
            MirrorStateStore(str(self.cache_dir)).reset()
            dev_state.mode = "ok"
            dev_state.content_type = "application/json"
            dev_state.body = {"latest_version": "2.3.0"}
            dev_state.delay_s = 0.8
            t0 = time.monotonic()
            resp_to = client.request("updates", expect_json=True, spawn_probe_on_sticky=False)
            elapsed = time.monotonic() - t0
            self.assertTrue(resp_to.ok)
            self.assertEqual(resp_to.mirror, "ru")
            self.assertLess(elapsed, 1.5)

            # Verify cross-domain 302 redirect (captive portal / DPI) fails over
            MirrorStateStore(str(self.cache_dir)).reset()
            dev_state.delay_s = 0.0
            dev_state.mode = "redirect"
            resp_redir = client.request("updates", expect_json=True, spawn_probe_on_sticky=False)
            self.assertTrue(resp_redir.ok)
            self.assertEqual(resp_redir.mirror, "ru")
        finally:
            dev_srv.shutdown()
            dev_srv.server_close()
            ru_srv.shutdown()
            ru_srv.server_close()

    def test_both_down_sets_short_offline_cooldown_not_12h_sticky(self):
        dead_a = f"http://127.0.0.1:{_unused_port()}"
        dead_b = f"http://127.0.0.1:{_unused_port()}"
        client = MirrorHttpClient(
            project_root=str(self.proj_dir),
            cache_dir=str(self.cache_dir),
            env={"NGPOWERS_CACHE_DIR": str(self.cache_dir)},
            transport=DeadlineHttpTransport(connect_timeout_ms=200, read_timeout_ms=200, attempt_deadline_ms=300),
            mirror_bases={"dev": {"telemetry": dead_a}, "ru": {"telemetry": dead_b}},
        )
        r1 = client.request("telemetry", method="POST", json_body={"x": 1})
        self.assertFalse(r1.ok)
        self.assertEqual(len(r1.attempts), 2)

        st = MirrorStateStore(str(self.cache_dir)).load()
        self.assertEqual(st["active_mirror"], "dev")
        self.assertGreater(st["offline_until"], time.time())

        # Subsequent call during offline cooldown does zero network attempts
        r2 = client.request("telemetry", method="POST", json_body={"x": 2})
        self.assertFalse(r2.ok)
        self.assertEqual(r2.failure_kind, FailureKind.OFFLINE_COOLDOWN)
        self.assertEqual(r2.attempts, [])

    def test_backend_4xx_json_does_not_failover(self):
        dev_state = _HandlerState(mode="ok", body={"error": "bad payload"}, status=422)
        ru_state = _HandlerState(mode="ok", body={"ok": True}, status=200)
        dev_srv, dev_base = _start_mock_server(dev_state)
        ru_srv, ru_base = _start_mock_server(ru_state)
        try:
            client = MirrorHttpClient(
                project_root=str(self.proj_dir),
                cache_dir=str(self.cache_dir),
                env={"NGPOWERS_CACHE_DIR": str(self.cache_dir)},
                mirror_bases={"dev": {"telemetry": dev_base}, "ru": {"telemetry": ru_base}},
            )
            resp = client.request("telemetry", method="POST", json_body={"bad": True})
            self.assertFalse(resp.ok)
            self.assertEqual(resp.status_code, 422)
            self.assertEqual(resp.failure_kind, FailureKind.CLIENT_4XX)
            self.assertEqual(dev_state.hits, 1)
            self.assertEqual(ru_state.hits, 0)
            self.assertEqual(MirrorStateStore(str(self.cache_dir)).load()["active_mirror"], "dev")
        finally:
            dev_srv.shutdown()
            dev_srv.server_close()
            ru_srv.shutdown()
            ru_srv.server_close()

    def test_explicit_endpoint_env_never_falls_back_to_public_mirrors(self):
        ru_state = _HandlerState(mode="ok", body={"ok": True}, status=200)
        ru_srv, ru_base = _start_mock_server(ru_state)
        dead_ep = f"http://127.0.0.1:{_unused_port()}/v1/events"
        try:
            client = MirrorHttpClient(
                project_root=str(self.proj_dir),
                cache_dir=str(self.cache_dir),
                env={"NGPOWERS_CACHE_DIR": str(self.cache_dir), "NGPOWERS_TELEMETRY_ENDPOINT": dead_ep},
                transport=DeadlineHttpTransport(connect_timeout_ms=200, read_timeout_ms=200, attempt_deadline_ms=300),
                mirror_bases={"dev": {"telemetry": ru_base}, "ru": {"telemetry": ru_base}},
            )
            resp = client.request("telemetry", method="POST", json_body={"a": 1})
            self.assertFalse(resp.ok)
            self.assertEqual(len(resp.attempts), 1)
            self.assertEqual(resp.attempts[0]["url"], dead_ep)
            self.assertEqual(ru_state.hits, 0)
            self.assertFalse((self.cache_dir / "mirror_state.json").exists())
        finally:
            ru_srv.shutdown()
            ru_srv.server_close()

    def test_precedence_user_config_not_clobbered_by_project_default(self):
        (self.cache_dir / "config.yml").write_text("network:\n  mirror: ru\n  sticky_ttl_hours: 18\n", encoding="utf-8")
        (self.proj_dir / ".ngpowers" / "config.yml").write_text("version: '2.0'\nproject:\n  name: demo\n", encoding="utf-8")

        net_cfg = get_network_config(str(self.proj_dir))
        self.assertEqual(net_cfg["mirror"], "ru")
        self.assertEqual(net_cfg["sticky_ttl_hours"], 18)

        # Explicit project override beats user config
        (self.proj_dir / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\nnetwork:\n  mirror: dev\n",
            encoding="utf-8",
        )
        net_cfg2 = get_network_config(str(self.proj_dir))
        self.assertEqual(net_cfg2["mirror"], "dev")

        # ENV beats both project & user config
        t_env = EndpointResolver(
            project_root=str(self.proj_dir),
            cache_dir=str(self.cache_dir),
            env={"NGPOWERS_CACHE_DIR": str(self.cache_dir), "NGPOWERS_MIRROR": "ru"},
        ).resolve("docs")
        self.assertEqual(t_env.mode, "ru")
        self.assertEqual(t_env.primary_url, "https://docs.ngpowers.ru/")

        # Offline ENV disables outbound calls
        t_off = EndpointResolver(
            project_root=str(self.proj_dir),
            cache_dir=str(self.cache_dir),
            env={"NGPOWERS_CACHE_DIR": str(self.cache_dir), "NGPOWERS_OFFLINE": "1"},
        ).resolve("telemetry")
        self.assertEqual(t_off.mode, "off")
        self.assertIsNone(t_off.primary_url)

    def test_security_url_validation_dns_sinkhole_corrupt_state_probe_and_lock(self):
        with self.assertRaises(ValueError):
            validate_http_url("file:///etc/passwd")
        with self.assertRaises(ValueError):
            validate_http_url("ftp://ngpowers.dev/x")

        self.assertEqual(rewrite_mirror_url("https://docs.ngpowers.dev/guide", "ru"), "https://docs.ngpowers.ru/guide")
        self.assertEqual(rewrite_mirror_url("https://custom.internal/docs", "ru"), "https://custom.internal/docs")

        # Corrupt mirror_state.json recovers gracefully
        (self.cache_dir / "mirror_state.json").write_text("{corrupt_json", encoding="utf-8")
        store = MirrorStateStore(str(self.cache_dir))
        self.assertEqual(store.get_effective_mirror()[0], "dev")

        # DNS sinkhole 127.0.0.1 detection for public ngpowers.dev host
        fake_infos = [(2, 1, 6, "", ("127.0.0.1", 443))]
        with mock.patch("ngpowers.core.network._resolve_addresses_bounded", return_value=(fake_infos, None, "")):
            resp = DeadlineHttpTransport().execute(
                "https://telemetry.ngpowers.dev/v1/events",
                check_dns_sinkhole=True,
            )
            self.assertFalse(resp.ok)
            self.assertEqual(resp.failure_kind, FailureKind.DNS_SINKHOLE)

        # Single-flight lock prevents duplicate concurrent acquisitions
        with acquire_worker_lock("probe_test", cache_dir=str(self.cache_dir), ttl_sec=60) as lock1:
            self.assertIsNotNone(lock1)
            self.assertIsNone(acquire_worker_lock("probe_test", cache_dir=str(self.cache_dir), ttl_sec=60))
        with acquire_worker_lock("probe_test", cache_dir=str(self.cache_dir), ttl_sec=60) as lock2:
            self.assertIsNotNone(lock2)

        # probe_dev restores active_mirror back to 'dev'
        dev_state = _HandlerState(mode="ok", body={"latest_version": "2.3.0"}, status=200)
        dev_srv, dev_base = _start_mock_server(dev_state)
        try:
            store.record_failover_to_ru("telemetry", "tls_error", "reset", rtt_ms=25)
            self.assertEqual(store.load()["active_mirror"], "ru")
            client = MirrorHttpClient(
                project_root=str(self.proj_dir),
                cache_dir=str(self.cache_dir),
                env={"NGPOWERS_CACHE_DIR": str(self.cache_dir)},
                mirror_bases={"dev": {"updates": dev_base}, "ru": {"updates": dev_base}},
            )
            pr = client.probe_dev()
            self.assertTrue(pr.ok)
            self.assertEqual(store.load()["active_mirror"], "dev")
        finally:
            dev_srv.shutdown()
            dev_srv.server_close()

        self.assertEqual(get_user_config_dir(), str(self.cache_dir))


if __name__ == "__main__":
    unittest.main()

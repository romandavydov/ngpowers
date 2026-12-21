#!/usr/bin/env python3
"""Unit tests for `ngpowers network` CLI and unified connector bounded HTTP transport."""

import http.server
import io
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ngpowers.cli import network_cli
from ngpowers.core.mirror_state import MirrorStateStore
from ngpowers.events import connectors as evt_conn
from ngpowers.observability import transport as obs_transport


def _unused_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class _MockJsonHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def do_GET(self):
        if self.path == "/fail":
            raw = json.dumps({"error": "missing"}).encode("utf-8")
            self.send_response(404)
        else:
            raw = json.dumps({"latest_version": "2.3.0", "ok": True}).encode("utf-8")
            self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class TestNetworkCliAndConnectors(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_netcli_"))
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

    def test_status_resolve_and_reset_offline(self):
        store = MirrorStateStore(str(self.cache_dir))
        store.record_failover_to_ru("telemetry", "tls_error", "reset", rtt_ms=12)

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = network_cli.main(["status", "--dir", str(self.proj_dir), "--json"])
        self.assertEqual(rc, 0)
        st = json.loads(buf.getvalue())
        self.assertEqual(st["effective_mirror"], "ru")
        self.assertTrue(st["sticky_active"])
        self.assertEqual(st["resolved_endpoints"]["telemetry"]["primary_url"], "https://telemetry.ngpowers.ru/v1/events")

        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc2 = network_cli.main(["resolve", "--service", "docs", "--dir", str(self.proj_dir), "--json"])
        self.assertEqual(rc2, 0)
        res_doc = json.loads(buf2.getvalue())
        self.assertEqual(res_doc["primary_url"], "https://ngpowers.ru/docs")

        buf3 = io.StringIO()
        with redirect_stdout(buf3):
            rc3 = network_cli.main(["reset", "--json"])
        self.assertEqual(rc3, 0)
        self.assertEqual(MirrorStateStore(str(self.cache_dir)).get_effective_mirror()[0], "dev")

    def test_probe_with_alive_ru_and_strict_failure(self):
        ru_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockJsonHandler)
        threading.Thread(target=ru_srv.serve_forever, daemon=True).start()
        dead_url = f"http://127.0.0.1:{_unused_port()}"
        ru_url = f"http://127.0.0.1:{ru_srv.server_address[1]}"
        try:
            rep = network_cli.probe_endpoints(
                service="updates",
                project_root=str(self.proj_dir),
                cache_dir=str(self.cache_dir),
                mirror_bases={"dev": {"updates": dead_url}, "ru": {"updates": ru_url}},
            )
            self.assertTrue(rep["any_ok"])
            self.assertEqual(rep["status"], "ok")

            # Test --strict exit code 1 when all endpoints fail
            old_ep = os.environ.get("NGPOWERS_UPDATES_ENDPOINT")
            os.environ["NGPOWERS_UPDATES_ENDPOINT"] = f"{dead_url}/version.json"
            try:
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc_strict = network_cli.main(["probe", "--service", "updates", "--strict", "--dir", str(self.proj_dir), "--json"])
                self.assertEqual(rc_strict, 1)

                buf_soft = io.StringIO()
                with redirect_stdout(buf_soft):
                    rc_soft = network_cli.main(["probe", "--service", "updates", "--dir", str(self.proj_dir), "--json"])
                self.assertEqual(rc_soft, 0)
            finally:
                if old_ep is None:
                    os.environ.pop("NGPOWERS_UPDATES_ENDPOINT", None)
                else:
                    os.environ["NGPOWERS_UPDATES_ENDPOINT"] = old_ep
        finally:
            ru_srv.shutdown()
            ru_srv.server_close()

    def test_connectors_http_get_json_direct_compatibility_and_no_mirror_mutation(self):
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockJsonHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            data1, err1, _m1 = obs_transport.request_json(f"{base}/ok", timeout=2)
            self.assertIsNone(err1)
            self.assertTrue(data1["ok"])

            data2, err2, m2 = obs_transport.request_json(f"{base}/fail", timeout=2)
            self.assertIsNone(data2)
            self.assertIn("HTTP 404", err2)
            self.assertEqual(m2.get("error_code"), "connector_query_failed")

            data3, err3 = evt_conn._http_get_json(f"{base}/ok", timeout=2)
            self.assertIsNone(err3)
            self.assertTrue(data3["ok"])

            data_bad, err_bad = evt_conn._http_get_json("ftp://invalid.local/x", timeout=2)
            self.assertIsNone(data_bad)
            self.assertIn("Invalid URL", err_bad)

            self.assertFalse((self.cache_dir / "mirror_state.json").exists())
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()

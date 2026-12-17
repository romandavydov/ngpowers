import http.server
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import ngpowers.ops.observability_connectors as oc
from ngpowers.ops.pslc_bridge import emit_ops_feedback
from ngpowers.core.state_db import StateDB


class _MockObsHandler(http.server.BaseHTTPRequestHandler):
    expected_token = "secret-test-token-12345"

    def log_message(self, format, *args):
        return

    def do_GET(self):
        auth = self.headers.get("Authorization", "")
        if self.path.startswith("/api/v1/query"):
            payload = {
                "status": "success",
                "data": {"resultType": "vector", "result": [{"metric": {"service": "checkout"}, "value": [1700000000, "0.42"]}]},
            }
            self._send_json(200, payload)
        elif self.path.startswith("/api/alertmanager/grafana/api/v2/alerts"):
            if auth != f"Bearer {self.expected_token}":
                self._send_json(401, {"error": "unauthorized"})
                return
            payload = [
                {
                    "labels": {"alertname": "CheckoutDropOffSpike", "service": "checkout", "severity": "high"},
                    "annotations": {"summary": "Checkout 5xx rose above 2% on /api/pay"},
                    "status": {"state": "active"},
                }
            ]
            self._send_json(200, payload)
        elif self.path.startswith("/api/dashboards/uid/"):
            payload = {"dashboard": {"title": "Checkout Overview", "panels": [{"title": "p99 Latency"}, {"title": "Conversion Funnel"}]}}
            self._send_json(200, payload)
        elif self.path.startswith("/loki/api/v1/query_range"):
            payload = {
                "status": "success",
                "data": {
                    "result": [
                        {
                            "stream": {"app": "checkout"},
                            "values": [
                                ["1700000000000000000", "2026-11-26T09:00:01Z ERROR Redis timeout on payment_id=99991"],
                                ["1700000001000000000", "2026-11-26T09:00:02Z ERROR Redis timeout on payment_id=99992"],
                                ["1700000002000000000", "2026-11-26T09:00:03Z ERROR Redis timeout on payment_id=99993"],
                            ],
                        }
                    ]
                },
            }
            self._send_json(200, payload)
        else:
            self._send_json(404, {"error": "not found"})

    def _send_json(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class TestObservabilityConnectors(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockObsHandler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_collect_prometheus_grafana_loki_files_and_internal_signals(self):
        with tempfile.TemporaryDirectory() as tmp:
            ng_dir = os.path.join(tmp, ".ngpowers")
            sig_dir = os.path.join(tmp, "docs", "signals")
            os.makedirs(ng_dir, exist_ok=True)
            os.makedirs(sig_dir, exist_ok=True)

            base_url = f"http://127.0.0.1:{self.port}"
            cfg = {
                "version": "2.0",
                "observability": {
                    "timeout_seconds": 5,
                    "signals_dir": "docs/signals",
                    "prometheus": {
                        "enabled": True,
                        "url": base_url,
                        "queries": {"checkout_conversion_rate": "sum(rate(checkout_success_total[1h]))"},
                    },
                    "grafana": {
                        "enabled": True,
                        "url": base_url,
                        "token_env": "TEST_GRAFANA_TOKEN_OBS",
                        "dashboard_uids": ["chk-01"],
                    },
                    "loki": {
                        "enabled": True,
                        "url": base_url,
                        "queries": {"checkout_errors": '{app="checkout"} |= "ERROR"'},
                    },
                    "mcp_hints": {"clickhouse_mcp": "local-clickhouse"},
                },
            }
            with open(os.path.join(ng_dir, "config.yml"), "w", encoding="utf-8") as f:
                yaml.safe_dump(cfg, f)

            # Seed local feedback CSV and Markdown
            with open(os.path.join(sig_dir, "feedback.csv"), "w", encoding="utf-8") as f:
                f.write("service_id,category,severity,summary\ncheckout,engagement,high,Users abandon promo code input on mobile\n")
            with open(os.path.join(sig_dir, "interviews.md"), "w", encoding="utf-8") as f:
                f.write("# Interviews\n- Customers want 1-click saved card checkout to reduce drop-off\n")
            with open(os.path.join(tmp, "service_spec.md"), "w", encoding="utf-8") as f:
                f.write("# Service Spec\n")

            db_path = os.path.join(ng_dir, "state.db")
            StateDB(db_path)
            emit_ops_feedback(
                incident_id="INC-OBS-1",
                service_id="checkout",
                category="reliability_risk",
                summary="Redis retry storm during flash sale",
                project_root=tmp,
                db_path=db_path,
            )

            old_tok = os.environ.get("TEST_GRAFANA_TOKEN_OBS")
            os.environ["TEST_GRAFANA_TOKEN_OBS"] = _MockObsHandler.expected_token
            try:
                res = oc.collect_system_signals(service_id="checkout", project_root=tmp, db_path=db_path)
            finally:
                if old_tok is None:
                    os.environ.pop("TEST_GRAFANA_TOKEN_OBS", None)
                else:
                    os.environ["TEST_GRAFANA_TOKEN_OBS"] = old_tok

            self.assertEqual(res["connector_status"]["prometheus"]["status"], "ok")
            self.assertEqual(res["connector_status"]["grafana"]["status"], "ok")
            self.assertEqual(res["connector_status"]["loki"]["status"], "ok")
            self.assertEqual(res["connector_status"]["files"]["status"], "ok")
            self.assertEqual(res["connector_status"]["internal"]["status"], "ok")
            self.assertEqual(res["mcp_connector_hints"].get("clickhouse_mcp"), "local-clickhouse")
            self.assertIn("service_spec.md", res["as_is_inventory"]["specs"])

            sources_seen = {s["source_type"] for s in res["signals"]}
            self.assertTrue({"prometheus", "grafana", "loki", "feedback_file", "pslc_ops"}.issubset(sources_seen))

            # Idempotent persistence check
            p1 = oc.persist_signals(res["signals"], project_root=tmp, db_path=db_path)
            p2 = oc.persist_signals(res["signals"], project_root=tmp, db_path=db_path)
            self.assertGreater(p1["inserted"], 0)
            self.assertEqual(p2["inserted"], 0)
            self.assertEqual(p2["existing"], len(res["signals"]))

    def test_graceful_degradation_when_connectors_unreachable_or_unconfigured(self):
        with tempfile.TemporaryDirectory() as tmp:
            ng_dir = os.path.join(tmp, ".ngpowers")
            os.makedirs(ng_dir, exist_ok=True)
            cfg = {
                "version": "2.0",
                "observability": {
                    "timeout_seconds": 1,
                    "prometheus": {"enabled": True, "url": "http://127.0.0.1:1", "queries": {"up": "up"}},
                    "grafana": {"enabled": False, "url": ""},
                },
            }
            with open(os.path.join(ng_dir, "config.yml"), "w", encoding="utf-8") as f:
                yaml.safe_dump(cfg, f)

            res = oc.collect_system_signals(project_root=tmp)
            self.assertEqual(res["connector_status"]["prometheus"]["status"], "unreachable")
            self.assertEqual(res["connector_status"]["grafana"]["status"], "skipped")
            self.assertIsInstance(res["signals"], list)


if __name__ == "__main__":
    unittest.main()

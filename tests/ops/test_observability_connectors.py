import http.server
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import ngpowers.ops.observability_connectors as oc
from ngpowers.core.state_db import StateDB
from ngpowers.core.telemetry import AgentTelemetry
from ngpowers.core.telemetry_remote import classify_error
from ngpowers.ops.ops_triage import compress_ops_context
from ngpowers.ops.pslc_bridge import emit_ops_feedback


class _MockObsHandler(http.server.BaseHTTPRequestHandler):
    expected_token = "secret-test-token-12345"
    last_requests = []

    def log_message(self, format, *args):
        return

    def _record(self, body=b""):
        self.__class__.last_requests.append({
            "method": self.command,
            "path": self.path,
            "headers": {k.lower(): v for k, v in self.headers.items()},
            "body": body.decode("utf-8", errors="replace"),
        })

    def do_GET(self):
        self._record()
        auth = self.headers.get("Authorization", "")
        if self.path.startswith("/api/v1/query?"):
            if "error_rate" in self.path:
                payload = {
                    "status": "success",
                    "data": {"resultType": "vector", "result": [{"metric": {"service": "checkout"}, "value": [1700000000, "0.08"]}]},
                }
            elif "from=" in self.path:
                payload = {"series": [{"pointlist": [[1700000000000, 12.5]]}]}
            else:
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
        elif self.path.startswith("/api/v2/alerts"):
            self._send_json(200, [
                {
                    "labels": {"alertname": "HighLatencyAM", "service": "checkout", "severity": "critical"},
                    "annotations": {"summary": "p99 > 1.5s"},
                    "status": {"state": "active"},
                }
            ])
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
        elif self.path.startswith("/api/0/projects/"):
            self._send_json(200, [
                {
                    "shortId": "CHK-42",
                    "title": "PaymentTimeoutError",
                    "culprit": "checkout/pay.py",
                    "level": "error",
                    "count": "120",
                    "userCount": 37,
                    "permalink": "https://sentry.local/issues/CHK-42",
                }
            ])
        elif self.path.startswith("/api/v1/monitor"):
            if self.headers.get("DD-API-KEY") != "dd-api" or self.headers.get("DD-APPLICATION-KEY") != "dd-app":
                self._send_json(403, {"errors": ["missing dd keys"]})
                return
            self._send_json(200, [{"id": 77, "name": "Checkout 5xx Alert", "overall_state": "Alert"}])
        elif self.path.startswith("/api/alerting/rules/_find"):
            if self.headers.get("kbn-xsrf") != "true":
                self._send_json(403, {"error": "missing kbn-xsrf"})
                return
            self._send_json(200, {"data": [{"id": "kr-1", "name": "KibanaLatencyRule", "enabled": True}]})
        elif self.path.startswith("/api/search?"):
            self._send_json(200, {"traces": [{"traceID": "abc123", "rootTraceName": "POST /pay", "durationMs": 920}]})
        elif self.path.startswith("/api/traces?"):
            self._send_json(200, {"data": [{"traceID": "j1", "spans": [{"duration": 850000}]}]})
        elif self.path.startswith("/repos/org/repo/issues"):
            self._send_json(200, [
                {"number": 12, "title": "Add Apple Pay", "comments": 4, "reactions": {"total_count": 9}, "html_url": "https://github.com/org/repo/issues/12"},
                {"number": 13, "title": "Skip PR", "pull_request": {}},
            ])
        elif self.path.startswith("/api/v4/projects/"):
            self._send_json(200, [{"iid": 5, "title": "Slow invoice PDF", "upvotes": 7, "user_notes_count": 4, "web_url": "https://gitlab.local/5"}])
        elif self.path.startswith("/rest/api/2/search"):
            self._send_json(200, {"issues": [{"key": "PAY-9", "fields": {"summary": "Retry button missing", "priority": {"name": "High"}}}]})
        elif self.path.startswith("/api/issues?"):
            self._send_json(200, [{"idReadable": "YT-7", "summary": "Coupon UX confusion", "votes": 8}])
        elif self.path.startswith("/custom/stats"):
            self._send_json(200, {"data": {"items": [{"summary": "Cart drop spike", "value": 42, "severity": "high"}]}})
        else:
            self._send_json(404, {"error": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or "0")
        body = self.rfile.read(length) if length > 0 else b""
        self._record(body)
        if self.path.startswith("/api/alerting/monitors/_search"):
            if self.headers.get("osd-xsrf") != "true" or self.headers.get("securitytenant") != "ops":
                self._send_json(403, {"error": "missing osd alerting headers"})
                return
            self._send_json(200, {"hits": {"hits": [{"_id": "os-mon-1", "_source": {"name": "BsearchAlert", "enabled": True}}]}})
        elif self.path.startswith("/internal/bsearch"):
            self._send_json(200, {
                "rawResponse": {
                    "hits": {"total": {"value": 9}, "hits": []},
                    "aggregations": {
                        "by_service": {
                            "buckets": [
                                {
                                    "key": "checkout",
                                    "doc_count": 9,
                                    "by_status": {"buckets": [{"key": "502", "doc_count": 7}]},
                                }
                            ]
                        }
                    },
                }
            })
        elif self.path.startswith("/api/console/proxy"):
            if self.headers.get("osd-xsrf") != "true" or self.headers.get("securitytenant") != "billing":
                self._send_json(403, {"error": "missing osd proxy headers"})
                return
            if "alerting" in self.path:
                self._send_json(200, {"hits": {"hits": [{"_id": "mon-1", "_source": {"name": "Orders5xxSpike", "enabled": True}}]}})
            else:
                self._send_json(200, {
                    "hits": {"total": {"value": 18}, "hits": []},
                    "aggregations": {"by_code": {"buckets": [{"key": "502", "doc_count": 14}, {"key": "504", "doc_count": 4}]}},
                })
        elif self.path.endswith("/_search"):
            self._send_json(200, {
                "hits": {
                    "total": {"value": 7},
                    "hits": [
                        {"_source": {"message": "2026-12-20T10:00:00Z ERROR Upstream 502 on order=1001"}},
                        {"_source": {"message": "2026-12-20T10:00:05Z ERROR Upstream 502 on order=1002"}},
                    ],
                }
            })
        elif "readonly=1" in self.path:
            self._send_json(200, {"data": [{"conversion_pct": 0.61, "orders": 240}]})
        elif self.path.startswith("/api/projects/"):
            self._send_json(200, {"results": [[0.44]]})
        elif self.path.endswith("/api_jsonrpc.php"):
            self._send_json(200, {"jsonrpc": "2.0", "result": [{"eventid": "9001", "name": "High CPU on checkout-1", "severity": "4"}], "id": 1})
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

    def setUp(self):
        _MockObsHandler.last_requests = []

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
                        "queries": {
                            "checkout_conversion_rate": "sum(rate(checkout_success_total[1h]))",
                            "checkout_error_rate": {"query": "checkout_error_rate", "crit_above": 0.05},
                        },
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

            with mock.patch.dict(os.environ, {"TEST_GRAFANA_TOKEN_OBS": _MockObsHandler.expected_token, "NGPOWERS_REMOTE_TELEMETRY": "0", "NGPOWERS_LOCAL_TELEMETRY": "1"}):
                res = oc.collect_system_signals(service_id="checkout", project_root=tmp, db_path=db_path)

            self.assertEqual(res["connector_status"]["prometheus"]["status"], "ok")
            self.assertEqual(res["connector_status"]["grafana"]["status"], "ok")
            self.assertEqual(res["connector_status"]["loki"]["status"], "ok")
            self.assertEqual(res["connector_status"]["files"]["status"], "ok")
            self.assertEqual(res["connector_status"]["internal"]["status"], "ok")
            self.assertEqual(res["mcp_connector_hints"].get("clickhouse_mcp"), "local-clickhouse")
            self.assertIn("service_spec.md", res["as_is_inventory"]["specs"])

            # Verify threshold evaluation promoted error_rate above 0.05 to critical
            err_sigs = [s for s in res["signals"] if s["metric_name"] == "checkout_error_rate"]
            self.assertEqual(len(err_sigs), 1)
            self.assertEqual(err_sigs[0]["severity"], "critical")

            # Verify local AgentTelemetry span recorded
            spans = AgentTelemetry(tmp).get_recent_spans(limit=10)
            obs_spans = [sp for sp in spans if sp["name"] == "observe.collect"]
            self.assertEqual(len(obs_spans), 1)
            self.assertIn("raw_tokens_estimated", obs_spans[0]["attributes"])

            sources_seen = {s["source_type"] for s in res["signals"]}
            self.assertTrue({"prometheus", "grafana", "loki", "feedback_file", "pslc_ops"}.issubset(sources_seen))

            p1 = oc.persist_signals(res["signals"], project_root=tmp, db_path=db_path)
            p2 = oc.persist_signals(res["signals"], project_root=tmp, db_path=db_path)
            self.assertGreater(p1["inserted"], 0)
            self.assertEqual(p2["inserted"], 0)
            self.assertEqual(p2["existing"], len(res["signals"]))

    def test_expanded_connectors_opensearch_sentry_clickhouse_and_more(self):
        with tempfile.TemporaryDirectory() as tmp:
            ng_dir = os.path.join(tmp, ".ngpowers")
            os.makedirs(ng_dir, exist_ok=True)
            base_url = f"http://127.0.0.1:{self.port}"
            pipe_script = os.path.join(tmp, "pipe_source.py")
            Path(pipe_script).write_text(
                'import json; print(json.dumps({"summary": "Custom pipe alert", "category": "reliability", "severity": "high"}))\n',
                encoding="utf-8",
            )
            cfg = {
                "version": "2.0",
                "observability": {
                    "timeout_seconds": 5,
                    "opensearch": {
                        "enabled": True,
                        "url": base_url,
                        "mode": "osd_proxy",
                        "tenant": "billing",
                        "include_alerts": True,
                        "auth": {"type": "basic", "user_env": "TEST_OS_USER", "password_env": "TEST_OS_PASS"},
                        "queries": {"http_5xx": {"query": "status:>=500", "aggs": {"by_code": {"terms": {"field": "code"}}}, "warn_above": 10}},
                    },
                    "sentry": {"enabled": True, "url": base_url, "org": "acme", "project": "checkout", "token_env": "TEST_SENTRY_TOK"},
                    "clickhouse": {
                        "enabled": True,
                        "url": base_url,
                        "database": "analytics",
                        "queries": {
                            "checkout_conversion": {"query": "SELECT 0.61 AS conversion_pct", "warn_below": 0.65},
                            "bad_write": "DROP TABLE events",
                        },
                    },
                    "alertmanager": {"enabled": True, "url": base_url},
                    "datadog": {"enabled": True, "url": base_url, "api_key_env": "TEST_DD_API", "app_key_env": "TEST_DD_APP", "queries": {"dd_err": "avg:err{*}"}},
                    "posthog": {"enabled": True, "url": base_url, "project_id": "42", "token_env": "TEST_PH_KEY", "queries": {"activation_rate": {"query": "SELECT 0.44", "crit_below": 0.5}}},
                    "zabbix": {"enabled": True, "url": base_url, "token_env": "TEST_ZBX_TOK"},
                    "traces": {"enabled": True, "backend": "tempo", "url": base_url},
                    "tracker": {"enabled": True, "provider": "github", "url": base_url, "repo": "org/repo", "token_env": "TEST_GH_TOK"},
                    "http_json": {
                        "enabled": True,
                        "endpoints": {
                            "cart_api": {"url": f"{base_url}/custom/stats", "method": "GET", "items_path": "data.items", "summary_field": "summary", "value_field": "value", "severity_field": "severity"}
                        },
                    },
                    "custom_pipes": {"enabled": True, "pipes": {"my_pipe": {"cmd": [sys.executable, pipe_script]}}},
                },
            }
            with open(os.path.join(ng_dir, "config.yml"), "w", encoding="utf-8") as f:
                yaml.safe_dump(cfg, f)

            env_patch = {
                "TEST_OS_USER": "reader",
                "TEST_OS_PASS": "pass",
                "TEST_SENTRY_TOK": "snt-tok",
                "TEST_DD_API": "dd-api",
                "TEST_DD_APP": "dd-app",
                "TEST_PH_KEY": "ph-tok",
                "TEST_ZBX_TOK": "zbx-tok",
                "TEST_GH_TOK": "gh-tok",
                "NGPOWERS_REMOTE_TELEMETRY": "0",
                "NGPOWERS_LOCAL_TELEMETRY": "1",
            }
            with mock.patch.dict(os.environ, env_patch):
                res = oc.collect_system_signals(service_id="checkout", sources=["external"], since="2h", project_root=tmp)

            for src_key in ("opensearch", "sentry", "clickhouse", "alertmanager", "datadog", "posthog", "zabbix", "traces", "tracker", "http_json", "custom_pipe"):
                self.assertEqual(res["connector_status"][src_key]["status"], "ok", f"{src_key} failed: {res['connector_status'][src_key]}")

            # ClickHouse must block DROP TABLE and record canonical error code
            self.assertIn("connector_config_invalid", res["connector_status"]["clickhouse"].get("error_codes", []))
            # OpenSearch OSD proxy must include osd-xsrf and securitytenant
            os_reqs = [r for r in _MockObsHandler.last_requests if "/api/console/proxy" in r["path"]]
            self.assertTrue(os_reqs)
            self.assertEqual(os_reqs[0]["headers"].get("osd-xsrf"), "true")
            self.assertEqual(os_reqs[0]["headers"].get("securitytenant"), "billing")

            # Verify ops_triage dynamically pulls non-Prom/Grafana/Loki signals (e.g. Sentry)
            StateDB(os.path.join(ng_dir, "state.db"))
            with mock.patch.dict(os.environ, env_patch):
                triage = compress_ops_context("2026-12-20T10:00:00Z ERROR boom", service_id="checkout", project_root=tmp)
            self.assertTrue(triage["observability_signals"])
            triage_spans = [sp for sp in AgentTelemetry(tmp).get_recent_spans(limit=20) if sp["name"] == "ops.triage.compress"]
            self.assertTrue(triage_spans)

    def test_opensearch_direct_jaeger_and_trackers(self):
        with tempfile.TemporaryDirectory() as tmp:
            ng_dir = os.path.join(tmp, ".ngpowers")
            os.makedirs(ng_dir, exist_ok=True)
            base_url = f"http://127.0.0.1:{self.port}"
            for provider, extra in (
                ("gitlab", {"project_id": "10", "token_env": "TEST_GL"}),
                ("jira", {"token_env": "TEST_JIRA"}),
                ("youtrack", {"token_env": "TEST_YT"}),
            ):
                cfg = {
                    "version": "2.0",
                    "observability": {
                        "opensearch": {"enabled": True, "url": base_url, "mode": "direct", "queries": {"err": "level:ERROR"}},
                        "traces": {"enabled": True, "backend": "jaeger", "url": base_url},
                        "tracker": {"enabled": True, "provider": provider, "url": base_url, **extra},
                    },
                }
                with open(os.path.join(ng_dir, "config.yml"), "w", encoding="utf-8") as f:
                    yaml.safe_dump(cfg, f)
                with mock.patch.dict(os.environ, {"TEST_GL": "t", "TEST_JIRA": "t", "TEST_YT": "t", "NGPOWERS_REMOTE_TELEMETRY": "0"}):
                    res = oc.collect_system_signals(service_id="checkout", sources=["opensearch", "traces", "tracker"], project_root=tmp)
                self.assertEqual(res["connector_status"]["opensearch"]["status"], "ok")
                self.assertEqual(res["connector_status"]["traces"]["status"], "ok")
                self.assertEqual(res["connector_status"]["tracker"]["status"], "ok")

    def test_detect_observability_hints_and_connector_error_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            compose = (
                "services:\n"
                "  opensearch: {image: opensearchproject/opensearch:2}\n"
                "  kibana: {image: opensearchproject/opensearch-dashboards:2}\n"
                "  clickhouse: {image: clickhouse/clickhouse-server}\n"
                "  alertmanager: {image: prom/alertmanager}\n"
                "  zabbix: {image: zabbix/zabbix-server-pgsql}\n"
                "  tempo: {image: grafana/tempo}\n"
                "  env: SENTRY_DSN=https://abc@sentry.io/1 POSTHOG_API_KEY=x DD_API_KEY=y\n"
            )
            Path(tmp, "docker-compose.yml").write_text(compose, encoding="utf-8")
            hints = oc.detect_observability_hints(tmp)
            for key in ("opensearch", "kibana", "clickhouse", "alertmanager", "zabbix", "traces", "sentry", "posthog", "datadog"):
                self.assertTrue(hints[key]["detected"], f"Expected hint detected for {key}")

        # Verify canonical connector error codes map cleanly in SSOT v1 taxonomy
        for code, expected_cat in (
            ("connector_unreachable", "network_error"),
            ("connector_tls_failed", "network_error"),
            ("connector_auth_failed", "config_error"),
            ("connector_config_invalid", "config_error"),
            ("connector_query_failed", "validation_error"),
            ("connector_timeout", "timeout_error"),
        ):
            self.assertEqual(classify_error(error_code=code), (expected_cat, code))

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
            err_codes = set(res["connector_status"]["prometheus"].get("error_codes", []))
            self.assertTrue(err_codes & {"connector_unreachable", "connector_timeout"}, f"Unexpected error_codes: {err_codes}")
            self.assertEqual(res["connector_status"]["grafana"]["status"], "skipped")
            self.assertIsInstance(res["signals"], list)

    def test_clickhouse_hardening_opensearch_bsearch_nested_aggs_and_pipe_confinement(self):
        with tempfile.TemporaryDirectory() as tmp:
            ng_dir = os.path.join(tmp, ".ngpowers")
            os.makedirs(ng_dir, exist_ok=True)
            base_url = f"http://127.0.0.1:{self.port}"
            outside_script = os.path.join(os.path.dirname(tmp), "outside_evil.py")
            cfg = {
                "version": "2.0",
                "governance": {"fail_mode": "closed"},
                "observability": {
                    "opensearch": {
                        "enabled": True,
                        "url": base_url,
                        "mode": "osd_bsearch",
                        "tenant": "ops",
                        "include_alerts": True,
                        "queries": {"nested_5xx": {"query": "status:>=500", "aggs": {"by_service": {"terms": {"field": "service"}}}}},
                    },
                    "clickhouse": {
                        "enabled": True,
                        "url": base_url,
                        "queries": {
                            "multi_stmt": "SELECT 1; DROP TABLE users",
                            "outfile": "SELECT 1 INTO OUTFILE '/tmp/x'",
                            "drop_kw": "SELECT * FROM t WHERE x = 'ok' UNION ALL INSERT INTO t VALUES (1)",
                        },
                    },
                    "custom_pipes": {
                        "enabled": True,
                        "pipes": {
                            "escape": {"cmd": [sys.executable, outside_script]},
                            "inline_py": {"cmd": [sys.executable, "-c", "print('{}')"]},
                            "inline_node": {"cmd": ["node", "-e", "console.log('{}')"]},
                            "bare_curl": {"cmd": ["curl", "http://example.com"]},
                            "bare_cmd": {"cmd": ["cmd", "/c", "echo hi"]},
                        },
                    },
                },
            }
            with open(os.path.join(ng_dir, "config.yml"), "w", encoding="utf-8") as f:
                yaml.safe_dump(cfg, f)

            with mock.patch.dict(os.environ, {"NGPOWERS_REMOTE_TELEMETRY": "0"}):
                res = oc.collect_system_signals(sources=["opensearch", "clickhouse", "custom_pipe"], project_root=tmp)

            # OpenSearch bsearch + nested sub-agg extraction + /api/alerting/monitors/_search
            os_sigs = [s for s in res["signals"] if s["source_type"] == "opensearch"]
            self.assertEqual(len(os_sigs), 2)
            self.assertTrue(any("by_service:checkout.by_status:502=7" in s["summary"] for s in os_sigs))
            self.assertTrue(any("BsearchAlert" in s["summary"] for s in os_sigs))

            # ClickHouse must block all 3 unsafe queries
            ch_st = res["connector_status"]["clickhouse"]
            self.assertEqual(len(ch_st.get("errors", [])), 3)
            self.assertIn("connector_config_invalid", ch_st.get("error_codes", []))

            # custom_pipes must block script outside project_root, inline exec flags (-c / -e), and bare PATH binaries
            pipe_st = res["connector_status"]["custom_pipe"]
            self.assertEqual(pipe_st["status"], "unreachable")
            self.assertEqual(len(pipe_st.get("errors", [])), 5)
            self.assertIn("connector_config_invalid", pipe_st.get("error_codes", []))

            # Shorthand flat custom_pipes with allow_external_binaries must not treat that flag as a pipe command
            flat_cfg = {
                "version": "2.0",
                "observability": {
                    "custom_pipes": {
                        "enabled": True,
                        "allow_external_binaries": False,
                    },
                },
            }
            with open(os.path.join(ng_dir, "config.yml"), "w", encoding="utf-8") as f:
                yaml.safe_dump(flat_cfg, f)
            flat_res = oc.collect_system_signals(sources=["custom_pipe"], project_root=tmp)
            self.assertEqual(flat_res["connector_status"]["custom_pipe"]["status"], "skipped")

            # Kibana bsearch alerting uses GET /api/alerting/rules/_find with kbn-xsrf
            kb_cfg = {
                "version": "2.0",
                "observability": {
                    "opensearch": {"enabled": True, "url": base_url, "mode": "kibana_bsearch", "include_alerts": True, "queries": {}}
                },
            }
            with open(os.path.join(ng_dir, "config.yml"), "w", encoding="utf-8") as f:
                yaml.safe_dump(kb_cfg, f)
            with mock.patch.dict(os.environ, {"NGPOWERS_REMOTE_TELEMETRY": "0"}):
                kb_res = oc.collect_system_signals(sources=["opensearch"], project_root=tmp)
            self.assertEqual(kb_res["connector_status"]["opensearch"]["status"], "ok")
            self.assertTrue(any("KibanaLatencyRule" in s["summary"] for s in kb_res["signals"]))

    def test_observe_propagates_connector_error_codes_to_local_and_remote_telemetry(self):
        with tempfile.TemporaryDirectory() as tmp:
            ng_dir = os.path.join(tmp, ".ngpowers")
            os.makedirs(ng_dir, exist_ok=True)
            cfg = {
                "version": "2.0",
                "observability": {
                    "timeout_seconds": 1,
                    "prometheus": {"enabled": True, "url": "http://127.0.0.1:1", "queries": {"up": "up"}},
                },
            }
            with open(os.path.join(ng_dir, "config.yml"), "w", encoding="utf-8") as f:
                yaml.safe_dump(cfg, f)

            # Nested callers (ops-triage / backlog) keep emit_remote=False -> must NOT suppress caller telemetry
            captured_nested = []
            with mock.patch("ngpowers.core.telemetry_remote.emit_observe_run_event", side_effect=lambda *a, **kw: captured_nested.append((a, kw))), \
                 mock.patch.dict(os.environ, {"NGPOWERS_REMOTE_TELEMETRY": "0", "NGPOWERS_LOCAL_TELEMETRY": "1"}):
                oc.collect_system_signals(sources=["prometheus"], project_root=tmp)
            self.assertEqual(captured_nested, [])

            # Direct CLI call passes emit_remote=True -> emits SSOT v1.1 observe_run with connector_type + error_code
            captured_remote = []
            with mock.patch("ngpowers.core.telemetry_remote.emit_observe_run_event", side_effect=lambda *a, **kw: captured_remote.append(kw)), \
                 mock.patch.dict(os.environ, {"NGPOWERS_REMOTE_TELEMETRY": "0", "NGPOWERS_LOCAL_TELEMETRY": "1"}):
                oc.collect_system_signals(sources=["prometheus"], emit_remote=True, project_root=tmp)

            spans = AgentTelemetry(tmp).get_recent_spans(limit=5)
            obs_span = next(s for s in spans if s["name"] == "observe.collect")
            self.assertEqual(obs_span["status"]["code"], "ERROR")
            self.assertIn(obs_span["attributes"].get("telemetry.error_code"), ("connector_unreachable", "connector_timeout"))
            self.assertTrue(captured_remote)
            self.assertEqual(captured_remote[0]["connector_type"], "prometheus")
            self.assertEqual(captured_remote[0]["status"], "ERROR")
            self.assertIn(captured_remote[0]["error_code"], ("connector_unreachable", "connector_timeout"))

    def test_backlog_setup_infers_opensearch_proxy_mode_and_alias_canonicalization(self):
        from ngpowers.cli.catalog import get_command_spec
        from ngpowers.sdlc.backlog_engine import setup_product_and_observability

        self.assertEqual(get_command_spec("signals").name, "observe")
        for url, expected_mode in (
            ("http://kibana.internal:5601", "kibana_proxy"),
            ("http://pvs-dashboards.internal:5601", "osd_proxy"),
            ("http://opensearch.internal:9200", "direct"),
        ):
            with tempfile.TemporaryDirectory() as tmp:
                setup_product_and_observability(opensearch_url=url, project_root=tmp)
                cfg = yaml.safe_load(Path(tmp, ".ngpowers", "config.yml").read_text(encoding="utf-8"))
                self.assertEqual(cfg["observability"]["opensearch"]["mode"], expected_mode, f"Failed for {url}")

    def test_backlog_ingest_signals_forwards_since(self):
        from ngpowers.sdlc.backlog_engine import ingest_signals

        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, ".ngpowers"), exist_ok=True)
            db_path = os.path.join(tmp, ".ngpowers", "state.db")
            StateDB(db_path)
            with mock.patch("ngpowers.sdlc.backlog_engine.collect_system_signals", return_value={
                "total_signals": 0, "signals": [], "by_source": {}, "by_category": {},
                "connector_status": {}, "mcp_connector_hints": {},
                "as_is_inventory": {"specs": [], "services": []}, "digest_lines": [],
            }) as m_col:
                ingest_signals(service_id="checkout", since="7d", project_root=tmp, db_path=db_path)
            self.assertEqual(m_col.call_args.kwargs.get("since"), "7d")

    def test_backlog_detect_only_and_blocked_promote_telemetry_and_per_connector_duration(self):
        import ngpowers.sdlc.backlog_engine as be

        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, ".ngpowers"), exist_ok=True)
            cfg = {
                "version": "2.0",
                "observability": {
                    "timeout_seconds": 1,
                    "prometheus": {"enabled": True, "url": "http://127.0.0.1:1", "queries": {"up": "up"}},
                },
            }
            with open(os.path.join(tmp, ".ngpowers", "config.yml"), "w", encoding="utf-8") as f:
                yaml.safe_dump(cfg, f)

            captured_obs = []
            with mock.patch("ngpowers.core.telemetry_remote.emit_observe_run_event", side_effect=lambda **kw: captured_obs.append(kw)), \
                 mock.patch.dict(os.environ, {"NGPOWERS_REMOTE_TELEMETRY": "0"}):
                res = oc.collect_system_signals(sources=["prometheus", "internal"], emit_remote=True, project_root=tmp)
            self.assertIn("duration_ms", res["connector_status"]["prometheus"])
            self.assertIn("duration_ms", res["connector_status"]["internal"])
            by_type = {c["connector_type"]: c["duration_ms"] for c in captured_obs}
            self.assertEqual(by_type["prometheus"], res["connector_status"]["prometheus"]["duration_ms"])
            self.assertEqual(by_type["internal"], res["connector_status"]["internal"]["duration_ms"])

            # setup --detect-only MUST NOT emit discovery_action="setup"
            captured_disc = []
            with mock.patch.object(sys, "argv", ["backlog", "setup", "--detect-only", "--json"]), \
                 mock.patch("ngpowers.sdlc.backlog_engine.setup_product_and_observability", return_value={"needs_setup": True}), \
                 mock.patch("ngpowers.core.telemetry_remote.emit_discovery_action_event", side_effect=lambda **kw: captured_disc.append(kw)), \
                 mock.patch("builtins.print"):
                be.main()
            self.assertEqual(captured_disc, [])

            # promote returning status="blocked" MUST emit ERROR / gate_failed / gate_blocked
            with mock.patch.object(sys, "argv", ["backlog", "promote", "--id", "BL-1", "--approver", "alice", "--json"]), \
                 mock.patch("ngpowers.sdlc.backlog_engine.promote_backlog_item", return_value={"status": "blocked", "reason": "unvalidated"}), \
                 mock.patch("ngpowers.core.telemetry_remote.emit_discovery_action_event", side_effect=lambda **kw: captured_disc.append(kw)), \
                 mock.patch("builtins.print"):
                be.main()
            self.assertEqual(len(captured_disc), 1)
            self.assertEqual(captured_disc[0]["action"], "promote")
            self.assertEqual(captured_disc[0]["status"], "ERROR")
            self.assertEqual(captured_disc[0]["error_category"], "gate_failed")
            self.assertEqual(captured_disc[0]["error_code"], "gate_blocked")


if __name__ == "__main__":
    unittest.main()

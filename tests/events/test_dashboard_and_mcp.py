import http.client
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ngpowers.core import acp_gate
import ngpowers.events.cli as event_cli
import ngpowers.events.dashboard as event_dashboard
import ngpowers.events.store as event_store
import ngpowers.mcp.server as mcp_server


class TestEventDashboardSecurityAndCLI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        os.makedirs(os.path.join(self.root, ".ngpowers"), exist_ok=True)
        self.db_path = os.path.join(self.root, ".ngpowers", "state.db")
        self.store = event_store.EventStore(project_root=self.root, db_path=self.db_path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_web_dashboard_p4_security_token_dns_rebinding_csrf_and_proposal_approval(self):
        grp = self.store.upsert_error_group("fp-dash-1", service_id="checkout", title="Redis timeout", status="AWAITING_REVIEW")
        self.store.db.run_query(
            """
            INSERT INTO dedup_rules (rule_id, name, origin, rule_type, pattern_spec_json, status)
            VALUES ('RULE-D1', 'Mask pod', 'agent', 'token_normalizer', '{"pattern":"pod_[0-9]+","replacement":"pod_<N>"}', 'SHADOW');
            """,
            commit=True,
        )
        prop = self.store.create_proposal(
            target_type="error_group",
            target_id=grp["group_id"],
            recommended_action="set_status",
            recommended_value="IN_PROGRESS",
            confidence=0.91,
            rationale="Confirmed bug",
            companion_rule_id="RULE-D1",
        )

        # Refuses non-loopback bind
        with self.assertRaises(ValueError):
            event_dashboard.create_dashboard_server(self.root, host="0.0.0.0", port=0, db_path=self.db_path)

        server, _url, token = event_dashboard.create_dashboard_server(
            self.root, host="127.0.0.1", port=0, db_path=self.db_path
        )
        port = server.server_address[1]
        th = threading.Thread(target=server.serve_forever, daemon=True)
        th.start()
        try:
            # 1. Missing token -> 401
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request("GET", "/api/snapshot")
            self.assertEqual(c.getresponse().status, 401)
            c.close()

            # 2. DNS Rebinding (spoofed Host header even with valid token) -> 403
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request("GET", f"/api/snapshot?token={token}", headers={"Host": "evil.attacker.test"})
            self.assertEqual(c.getresponse().status, 403)
            c.close()

            # 3. CSRF POST with foreign Origin header -> 403
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request(
                "POST",
                f"/api/proposals/{prop['proposal_id']}/decide",
                body=json.dumps({"decision": "APPROVED"}),
                headers={
                    "Content-Type": "application/json",
                    "X-NGP-Token": token,
                    "Origin": "https://evil.site",
                },
            )
            self.assertEqual(c.getresponse().status, 403)
            c.close()

            # 4. Valid GET / and valid POST decide -> 200, activates companion rule & logs P5 feedback
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request("GET", f"/?token={token}")
            resp_html = c.getresponse()
            self.assertEqual(resp_html.status, 200)
            body_html = resp_html.read().decode("utf-8")
            self.assertIn("NGPowers Events Cockpit", body_html)
            self.assertIn(prop["proposal_id"], body_html)
            c.close()

            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request(
                "POST",
                f"/api/proposals/{prop['proposal_id']}/decide",
                body=json.dumps({"decision": "APPROVED", "reason": "LGTM from dashboard"}),
                headers={
                    "Content-Type": "application/json",
                    "X-NGP-Token": token,
                    "Origin": f"http://127.0.0.1:{port}",
                },
            )
            resp_post = c.getresponse()
            self.assertEqual(resp_post.status, 200)
            data_post = json.loads(resp_post.read().decode("utf-8"))
            self.assertEqual(data_post["proposal"]["status"], "APPROVED")
            c.close()

            rule_st = self.store.db.run_query("SELECT status FROM dedup_rules WHERE rule_id = 'RULE-D1';", fetch_all=False)[0]
            self.assertEqual(rule_st, "ACTIVE")
            self.assertEqual(self.store.get_proposal_precision_stats()["approved"], 1)
        finally:
            server.shutdown()
            server.server_close()

    def test_cli_dashboard_honors_no_browser_flag(self):
        from unittest import mock

        class _DummyServer:
            def __init__(self):
                self.closed = False

            def serve_forever(self):
                return None

            def server_close(self):
                self.closed = True

        dummy_no_browser = _DummyServer()
        with mock.patch.object(event_cli, "create_dashboard_server", return_value=(dummy_no_browser, "http://127.0.0.1:8788/?token=t", "t")):
            with mock.patch("webbrowser.open") as mock_open:
                with mock.patch.object(sys, "argv", ["ngpowers events", "dashboard", "--dir", self.root, "--no-browser"]):
                    event_cli.main()
                mock_open.assert_not_called()
        self.assertTrue(dummy_no_browser.closed)

        dummy_open = _DummyServer()
        with mock.patch.object(event_cli, "create_dashboard_server", return_value=(dummy_open, "http://127.0.0.1:8788/?token=t", "t")):
            with mock.patch("webbrowser.open") as mock_open:
                with mock.patch.object(sys, "argv", ["ngpowers events", "dashboard", "--dir", self.root]):
                    event_cli.main()
                mock_open.assert_called_once_with("http://127.0.0.1:8788/?token=t")
        self.assertTrue(dummy_open.closed)

    def test_static_html_export_simulation_and_ci_compile(self):
        out_html = os.path.join(self.root, ".ngpowers", "reports", "sim.html")
        sim = event_cli.run_simulation(self.root, burst_count=200, isolated=True, static_dashboard_path=out_html)
        self.assertEqual(sim["burst_input"], 200)
        self.assertEqual(sim["burst_collapsed_groups"], 1)
        self.assertTrue(sim["injection_sanitized"])
        self.assertGreaterEqual(sim["doctor_zombies_caught"], 1)
        self.assertTrue(os.path.isfile(out_html))
        html_txt = Path(out_html).read_text(encoding="utf-8")
        self.assertNotIn("https://cdn.", html_txt)
        self.assertIn("NGPowers Events Cockpit", html_txt)

        gh_yml = event_cli.compile_ci_workflow("github")
        gl_yml = event_cli.compile_ci_workflow("gitlab")
        self.assertIn("contents: read", gh_yml)
        self.assertIn("ngpowers events doctor", gl_yml)

    def test_mcp_orthogonal_addon_scoping_and_kill_switch_on_decide(self):
        from ngpowers.cli import profile_manager

        # Without events addon, pdlc and pslc profiles MUST NOT expose events skills
        pdlc_plain = set(profile_manager.resolve_enabled_skills(profile_manager.apply_preset("pdlc-standard", {"addons": []}), str(ROOT)))
        pslc_plain = set(profile_manager.resolve_enabled_skills(profile_manager.apply_preset("pslc-supervised", {"addons": []}), str(ROOT)))
        self.assertNotIn("ngpowers-events-ops", pdlc_plain)
        self.assertNotIn("ngpowers-events-ops", pslc_plain)

        # With events addon, BOTH pdlc and pslc gain events skills orthogonally
        pdlc_ev = set(profile_manager.resolve_enabled_skills(profile_manager.apply_preset("pdlc-standard", {"addons": ["events"]}), str(ROOT)))
        pslc_ev = set(profile_manager.resolve_enabled_skills(profile_manager.apply_preset("pslc-supervised", {"addons": ["events"]}), str(ROOT)))
        self.assertIn("ngpowers-events-ops", pdlc_ev)
        self.assertIn("ngpowers-events-ops", pslc_ev)

        # Kill-Switch blocks mutating events decide via MCP 2.0 bridge while read-only inbox resource works
        prev_env = os.environ.get("PROJECT_ROOT")
        os.environ["PROJECT_ROOT"] = self.root
        try:
            inbox_json = json.loads(mcp_server.resource_events_inbox())
            self.assertIn("items", inbox_json)
            acp_gate.revoke_kill_switch("global", reason="Emergency stop", project_root=self.root, db_path=self.db_path)
            out = mcp_server.ngpowers_cli("events", ["approve", "PROP-1"])
            self.assertIn("ACP BLOCKED", out)
        finally:
            if prev_env is None:
                os.environ.pop("PROJECT_ROOT", None)
            else:
                os.environ["PROJECT_ROOT"] = prev_env

    def test_cli_link_review_tty_guard_and_decide_errors(self):
        import contextlib
        import io
        from unittest import mock

        self.assertTrue(acp_gate.is_mutating_script_call("ngpowers.events.cli", ["link", "GRP-1", "--commit", "abc1234"]))

        grp = self.store.upsert_error_group("fp-link-1", service_id="orders-api", title="DB timeout", status="AWAITING_REVIEW")
        inb_id = self.store.create_inbox_entry(grp["group_id"], "rule-1", "L3_solve", status="READY_FOR_IDE")

        # Link by GRP-* with --commit and --task
        buf = io.StringIO()
        with mock.patch.object(sys, "argv", [
            "ngpowers events", "link", grp["group_id"],
            "--dir", self.root, "--commit", "abc1234", "--task", "TASK-101", "--json",
        ]), contextlib.redirect_stdout(buf):
            event_cli.main()
        res_grp = json.loads(buf.getvalue())
        self.assertTrue(res_grp["found"])
        self.assertEqual(res_grp["status"], "linked")
        self.assertEqual(res_grp["group"]["fix_commit_sha"], "abc1234")
        self.assertEqual(res_grp["group"]["linked_task_id"], "TASK-101")
        self.assertEqual(res_grp["group"]["status"], "FIX_MERGED_PENDING_DEPLOY")
        self.assertTrue(res_grp["group"]["fix_merged_at"])

        # Link by INB-* works too
        res_inb = event_cli.link_fix_to_group(
            self.root, inb_id, commit_sha="def5678", status="IN_PROGRESS", db_path=self.db_path
        )
        self.assertTrue(res_inb["found"])
        self.assertEqual(res_inb["group"]["fix_commit_sha"], "def5678")
        self.assertEqual(res_inb["group"]["status"], "IN_PROGRESS")

        # Fail-closed validation cases exit 1
        for bad_args in (
            ["link", grp["group_id"], "--dir", self.root],
            ["link", "GRP-MISSING00", "--dir", self.root, "--commit", "abc1234"],
            ["link", grp["group_id"], "--dir", self.root, "--commit", "abc1234", "--status", "BOGUS_STATUS"],
        ):
            with mock.patch.object(sys, "argv", ["ngpowers events", *bad_args]), contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(SystemExit) as ctx:
                    event_cli.main()
                self.assertEqual(ctx.exception.code, 1)

        # events review refuses non-TTY stdin with exit 2
        rev_buf = io.StringIO()
        with mock.patch.object(sys, "stdin", mock.Mock(isatty=lambda: False)), \
             mock.patch.object(sys, "argv", ["ngpowers events", "review", "--dir", self.root, "--json"]), \
             contextlib.redirect_stdout(rev_buf):
            with self.assertRaises(SystemExit) as ctx:
                event_cli.main()
            self.assertEqual(ctx.exception.code, 2)
        self.assertEqual(json.loads(rev_buf.getvalue())["status"], "non_interactive_tty_required")

        # events approve on an already-decided proposal emits JSON error and exits 1
        prop = self.store.create_proposal(
            target_type="error_group",
            target_id=grp["group_id"],
            recommended_action="set_status",
            recommended_value="IGNORED",
            confidence=0.8,
            rationale="Duplicate",
        )
        self.store.decide_proposal(prop["proposal_id"], "APPROVED", decided_by="dev")
        err_buf = io.StringIO()
        with mock.patch.object(sys, "argv", ["ngpowers events", "approve", prop["proposal_id"], "--dir", self.root, "--json"]), \
             contextlib.redirect_stdout(err_buf):
            with self.assertRaises(SystemExit) as ctx:
                event_cli.main()
            self.assertEqual(ctx.exception.code, 1)
        self.assertEqual(json.loads(err_buf.getvalue())["status"], "error")

        # events override --value + --rule-status updates both error_group and companion dedup_rule
        self.store.db.run_query(
            "INSERT INTO dedup_rules (rule_id, name, origin, rule_type, pattern_spec_json, status) "
            "VALUES ('RULE-CLI-1', 'Mask id', 'agent', 'token_normalizer', '{\"token\":\"id\"}', 'SHADOW');",
            commit=True,
        )
        p_combo = self.store.create_proposal(
            target_type="error_group",
            target_id=grp["group_id"],
            recommended_action="set_status",
            recommended_value="IGNORED",
            confidence=0.8,
            rationale="Combo override",
            companion_rule_id="RULE-CLI-1",
        )
        ov_buf = io.StringIO()
        with mock.patch.object(sys, "argv", [
            "ngpowers events", "override", p_combo["proposal_id"],
            "--value", "IN_PROGRESS",
            "--rule-status", "ROLLED_BACK",
            "--reason", "Too broad",
            "--dir", self.root, "--json",
        ]), contextlib.redirect_stdout(ov_buf):
            event_cli.main()
        self.assertEqual(json.loads(ov_buf.getvalue())["status"], "OVERRIDDEN")
        self.assertEqual(self.store.get_error_group(grp["group_id"])["status"], "IN_PROGRESS")
        rule_st = self.store.db.run_query(
            "SELECT status FROM dedup_rules WHERE rule_id = 'RULE-CLI-1';",
            fetch_all=False,
        )[0]
        self.assertEqual(rule_st, "ROLLED_BACK")


if __name__ == "__main__":
    unittest.main()

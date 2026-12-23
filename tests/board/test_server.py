#!/usr/bin/env python3
"""Wave 1 tests for ngpowers/board/server.py, snapshot.py, offline UI assets, and agy_hooks wakeup."""

from __future__ import annotations

import http.client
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

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ngpowers.board.server import (
    clear_api_extensions,
    create_board_server,
    is_board_running,
    register_api_extension,
    remove_board_runtime,
)
from ngpowers.board.snapshot import build_ui_capabilities
from ngpowers.cli import agy_hooks
from ngpowers.core.state_db import StateDB


def _http_req(
    port: int,
    method: str,
    path: str,
    *,
    headers: dict | None = None,
    body: dict | None = None,
) -> tuple[int, dict, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        hdrs = dict(headers or {})
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=raw, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, dict(resp.getheaders()), data
    finally:
        conn.close()


class TestBoardServer(unittest.TestCase):
    def setUp(self) -> None:
        clear_api_extensions()
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_board_srv_"))
        self.proj = self.tmp / "proj"
        (self.proj / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (self.proj / "docs" / "active" / "NGP-1").mkdir(parents=True, exist_ok=True)
        (self.proj / "docs" / "active" / "NGP-1" / "spec.md").write_text("# Spec\nHello board\n", encoding="utf-8")
        self._write_cfg(
            """
version: '2.0'
project:
  name: demo-kanban
profile:
  lifecycle_scope: e2e
  pdlc_subscope: all
  pdlc_depth: strict
  org_mode: small_team
  language: ru
  addons: [board]
board:
  enabled: true
  port: 27420
  sse_poll_ms: 80
  dnd_execution_policy: pickup_modal
"""
        )

    def tearDown(self) -> None:
        clear_api_extensions()
        remove_board_runtime(str(self.proj))
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write_cfg(self, content: str) -> None:
        (self.proj / ".ngpowers" / "config.yml").write_text(content.strip() + "\n", encoding="utf-8")
        prof_path = self.proj / ".ngpowers" / "profile.yml"
        if prof_path.exists():
            prof_path.unlink()

    def _start_server(self, port: int = 0):
        srv, url, tok = create_board_server(str(self.proj), port=port, port_fallback=True, write_runtime=True)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        return srv, t, url, tok

    def _stop_server(self, srv, t) -> None:
        srv.stop_event.set()
        srv.shutdown()
        srv.server_close()
        t.join(timeout=3)
        remove_board_runtime(str(self.proj))

    def test_offline_assets_and_wave_runner_svgs(self) -> None:
        import re

        board_dir = ROOT / "templates" / "board"
        for rel in ("index.html", "assets/brand.css", "assets/board.css", "assets/board.js", "assets/views.js", "assets/modals.js", "assets/i18n.js"):
            p = board_dir / rel
            self.assertTrue(p.is_file(), f"Missing asset {rel}")
            txt = p.read_text(encoding="utf-8")
            self.assertNotIn("http://", txt, f"External http:// URL in {rel}")
            self.assertNotIn("https://", txt, f"External https:// URL in {rel}")
        # Guard against ReferenceError at board.js startup (caught by live browser smoke test)
        self.assertIn("function currentLang(", (board_dir / "assets" / "board.js").read_text(encoding="utf-8"))

        svg_names = ("lockup-dark.svg", "lockup-light.svg", "mark-dark.svg", "mark-light.svg")
        for svg in svg_names:
            sp = board_dir / "assets" / svg
            self.assertTrue(sp.is_file(), f"Missing SVG {svg}")
            raw = sp.read_text(encoding="utf-8")
            bad = re.findall(r'https?://(?!www\.w3\.org/2000/svg\b)[^\s"\'>]+', raw)
            self.assertEqual(bad, [], f"External URL in {svg}: {bad}")

        srv, t, _url, _tok = self._start_server()
        try:
            for svg in svg_names:
                code, hdrs, raw = _http_req(srv.server_address[1], "GET", f"/assets/{svg}")
                self.assertEqual(code, 200, svg)
                self.assertIn("image/svg+xml", hdrs.get("Content-Type", ""))
                self.assertIn(b"<svg", raw)
        finally:
            self._stop_server(srv, t)

    def test_audit_summary_config_overview_ops_drilldown_and_bulk_transition(self) -> None:
        db_path = str(self.proj / ".ngpowers" / "state.db")
        with StateDB(db_path) as db:
            db.create_item(task_id="NGP-20", item_type="task", title="Verify unarchived", status="verify_done")
            db.create_item(task_id="NGP-21", item_type="task", title="", status="planned")
            db.create_item(task_id="NGP-22", item_type="task", title="Old active", status="in_progress")
            db.run_query(
                "UPDATE tasks SET updated_at = '2026-11-01 00:00:00' WHERE task_id = 'NGP-22';",
                commit=True,
            )
            db.run_query(
                "INSERT INTO service_catalog (service_id, owner, tier, orr_status, orr_score) "
                "VALUES ('orders-api', 'core', 'tier1', 'ready', 92);",
                commit=True,
            )
            db.run_query(
                "INSERT INTO change_passports (passport_id, task_id, service_id, commit_sha) "
                "VALUES ('CP-1', 'NGP-20', 'orders-api', 'abc1234');",
                commit=True,
            )

        srv, t, _url, tok = self._start_server()
        port = srv.server_address[1]
        hdrs = {"X-NGP-Token": tok}
        try:
            code, _, raw = _http_req(port, "GET", "/api/snapshot", headers=hdrs)
            self.assertEqual(code, 200)
            snap = json.loads(raw)

            audit = snap["audit_summary"]
            self.assertGreaterEqual(audit["total_flagged"], 3)
            self.assertGreaterEqual(audit["unarchived_verify"], 1)
            self.assertGreaterEqual(audit["stale_in_progress"], 1)
            self.assertGreaterEqual(audit["empty_title"], 1)

            cfg_ov = snap["config_overview"]
            self.assertEqual(cfg_ov["profile"]["lifecycle_scope"], "e2e")
            self.assertEqual(cfg_ov["board"]["port"], 27420)

            ps = snap["pslc_summary"]
            self.assertEqual(ps["services_list"][0]["service_id"], "orders-api")
            self.assertEqual(ps["recent_passports"][0]["passport_id"], "CP-1")

            # Direct cancel works without blocking
            code, _, raw = _http_req(
                port,
                "POST",
                "/api/tasks/NGP-22/move",
                headers=hdrs,
                body={"to_status": "cancelled", "expected_version": 1},
            )
            self.assertEqual(code, 200, raw)
            self.assertEqual(json.loads(raw)["to_status"], "cancelled")

            # Bulk transition closes NGP-20 and NGP-21
            code, _, raw = _http_req(
                port,
                "POST",
                "/api/tasks/bulk-transition",
                headers=hdrs,
                body={"task_ids": ["NGP-20", "NGP-21"], "to_status": "completed"},
            )
            self.assertEqual(code, 200, raw)
            res = json.loads(raw)
            self.assertEqual(set(res["updated"]), {"NGP-20", "NGP-21"})
        finally:
            self._stop_server(srv, t)

    def test_ui_capabilities_adaptation_across_profiles(self) -> None:
        caps_e2e = build_ui_capabilities(str(self.proj))
        self.assertEqual(caps_e2e["lifecycle_scope"], "e2e")
        self.assertEqual(caps_e2e["language"], "ru")
        self.assertTrue(caps_e2e["has_bridge"])
        self.assertTrue(caps_e2e["has_orr"])
        self.assertFalse(caps_e2e["has_events"])
        self.assertTrue(caps_e2e["brand_css_ok"])

        self._write_cfg(
            """
version: '2.0'
profile:
  lifecycle_scope: e2e
  pdlc_depth: strict
  org_mode: platform_enabling
  language: en
  addons: [board, events]
board:
  enabled: true
"""
        )
        caps_ev = build_ui_capabilities(str(self.proj))
        self.assertTrue(caps_ev["has_events"])
        self.assertEqual(caps_ev["language"], "en")

    def test_security_shield_dns_rebinding_csrf_token_and_path_traversal(self) -> None:
        with self.assertRaises(ValueError):
            create_board_server(str(self.proj), host="0.0.0.0", port=0)

        srv, t, _url, tok = self._start_server()
        port = srv.server_address[1]
        try:
            # DNS rebinding blocked
            code, _, _ = _http_req(port, "GET", f"/api/snapshot?token={tok}", headers={"Host": "evil.com"})
            self.assertEqual(code, 403)

            # Missing token blocked
            code, _, _ = _http_req(port, "GET", "/api/snapshot")
            self.assertEqual(code, 401)

            # POST without X-NGP-Token blocked
            code, _, _ = _http_req(port, "POST", "/api/items", body={"kind": "task", "title": "x"})
            self.assertEqual(code, 401)

            # CSRF Origin blocked
            code, _, _ = _http_req(
                port,
                "POST",
                "/api/items",
                headers={"X-NGP-Token": tok, "Origin": "http://evil.com"},
                body={"kind": "task", "title": "x"},
            )
            self.assertEqual(code, 403)

            # Path traversal blocked
            code, _, _ = _http_req(
                port,
                "GET",
                "/api/artifact?path=../../.ssh/id_rsa",
                headers={"X-NGP-Token": tok},
            )
            self.assertEqual(code, 403)

            # Allowlisted artifact works
            code, _, raw = _http_req(
                port,
                "GET",
                "/api/artifact?path=docs/active/NGP-1/spec.md",
                headers={"X-NGP-Token": tok},
            )
            self.assertEqual(code, 200)
            self.assertIn("Hello board", json.loads(raw)["content"])

            # HTML index sets HttpOnly cookie and strips placeholder
            code, hdrs, raw = _http_req(port, "GET", f"/?token={tok}")
            self.assertEqual(code, 200)
            self.assertIn("HttpOnly", hdrs.get("Set-Cookie", ""))
            self.assertNotIn(b"{{NGP_API_TOKEN}}", raw)
            self.assertIn(tok.encode("utf-8"), raw)

            # Optional Wave 2 plugin asset returns graceful empty JS
            code, _, raw = _http_req(port, "GET", "/assets/prompt_panel.js")
            self.assertEqual(code, 200)
            self.assertIn(b"plugin", raw.lower())

            # Oversized POST returns 413 cleanly with Connection: close
            big_body = {"kind": "task", "title": "x" * (270 * 1024)}
            code, p413_hdrs, p413_raw = _http_req(
                port, "POST", "/api/items", headers={"X-NGP-Token": tok}, body=big_body
            )
            self.assertEqual(code, 413, p413_raw)
            self.assertEqual(p413_hdrs.get("Connection", "").lower(), "close")
        finally:
            self._stop_server(srv, t)

    def test_prompt_compiler_deduplicates_markdown_heading_title(self) -> None:
        from ngpowers.board.prompt_compiler import compile_item_prompt

        res = compile_item_prompt(
            str(self.proj),
            {
                "kind": "hypothesis",
                "title": "",
                "description": "# One-click reorder\nAllow repeat customers to reorder in one tap.",
            },
            db_path=str(self.proj / ".ngpowers" / "state.db"),
        )
        prompt = res["prompt"]
        self.assertIn("One-click reorder", prompt)
        self.assertNotIn("# One-click reorder", prompt)
        self.assertIn("Allow repeat customers to reorder in one tap.", prompt)

    def test_delivery_blocks_hypothesis_pickup_writes_brief_and_cursor_tracks_kill_switch(self) -> None:
        from ngpowers.board.mutations import create_board_item, move_board_task
        from ngpowers.board.snapshot import compute_board_cursor
        from ngpowers.core.acp_gate import restore_kill_switch, revoke_kill_switch

        db_path = str(self.proj / ".ngpowers" / "state.db")
        with StateDB(db_path) as db:
            db.create_item(task_id="PK-1", item_type="task", title="Pickup brief check", status="planned")

        code, res = move_board_task(str(self.proj), "PK-1", "in_progress", expected_version=1, db_path=db_path)
        self.assertEqual(code, 200, res)
        self.assertEqual(res["dispatch_mode"], "pickup_only")
        cmd = res["command"]
        self.assertTrue(cmd["log_path"].startswith(".ngpowers/inbox/board_"))
        self.assertTrue((self.proj / cmd["log_path"]).is_file())

        c_before = compute_board_cursor(str(self.proj), db_path=db_path)
        revoke_kill_switch(scope="global", reason="cursor test", project_root=str(self.proj), db_path=db_path)
        try:
            c_during = compute_board_cursor(str(self.proj), db_path=db_path)
            self.assertNotEqual(c_before, c_during)
        finally:
            restore_kill_switch(scope="global", project_root=str(self.proj), db_path=db_path)
        c_after = compute_board_cursor(str(self.proj), db_path=db_path)
        self.assertNotEqual(c_during, c_after)

        # Delivery-only profile rejects hypothesis creation
        prof_path = self.proj / ".ngpowers" / "profile.yml"
        prof_path.write_text(
            "lifecycle_scope: pdlc\npdlc_subscope: delivery\npdlc_depth: standard\naddons:\n  - board\n",
            encoding="utf-8",
        )
        h_code, h_res = create_board_item(
            str(self.proj),
            {"kind": "hypothesis", "title": "Blocked hyp", "description": "Should fail"},
            db_path=db_path,
        )
        self.assertEqual(h_code, 400, h_res)
        self.assertEqual(h_res["error"], "DISCOVERY_DISABLED")

    def test_create_move_optimistic_lock_pol_prod_001_and_honest_dnd(self) -> None:
        db_path = str(self.proj / ".ngpowers" / "state.db")
        with StateDB(db_path) as db:
            db.create_item(task_id="NGP-1", item_type="task", title="Dep target", status="planned")
            db.create_item(task_id="NGP-2", item_type="task", title="Feature", status="planned")
            # Create unvalidated hypothesis linked to NGP-3
            db.run_query(
                "INSERT INTO backlog_items (item_id, title, unvalidated_hypothesis, status) VALUES ('BL-1', 'Hyp', 1, 'proposed');",
                commit=True,
            )
            db.create_item(task_id="NGP-3", item_type="task", title="Exp task", status="planned", backlog_item_id="BL-1")
            db.link_relation("NGP-2", "NGP-1", "depends_on")

        srv, t, _url, tok = self._start_server()
        port = srv.server_address[1]
        hdrs = {"X-NGP-Token": tok}
        try:
            # Create hypothesis via API
            code, _, raw = _http_req(
                port, "POST", "/api/items", headers=hdrs, body={"kind": "hypothesis", "title": "New idea", "appetite": "S"}
            )
            self.assertEqual(code, 201, raw)

            # Dependency block
            code, _, raw = _http_req(
                port, "POST", "/api/tasks/NGP-2/move", headers=hdrs, body={"to_status": "in_progress", "expected_version": 1}
            )
            self.assertEqual(code, 422, raw)
            self.assertEqual(json.loads(raw)["error"], "BLOCKED_DEPENDENCIES")

            # POL-PROD-001 block
            code, _, raw = _http_req(
                port, "POST", "/api/tasks/NGP-3/move", headers=hdrs, body={"to_status": "in_progress", "expected_version": 1}
            )
            self.assertEqual(code, 422, raw)
            self.assertEqual(json.loads(raw)["error"], "POL_PROD_001")

            # Allow experiment -> honest pickup_only mode enqueues board command
            code, _, raw = _http_req(
                port,
                "POST",
                "/api/tasks/NGP-3/move",
                headers=hdrs,
                body={"to_status": "in_progress", "expected_version": 1, "allow_experiment": True},
            )
            self.assertEqual(code, 200, raw)
            data = json.loads(raw)
            self.assertEqual(data["dispatch_mode"], "pickup_only")
            self.assertTrue(data["pickup_cli"].startswith("ngpowers board pickup CMD-"))

            # Stale expected_version -> 409 Conflict
            code, _, raw = _http_req(
                port,
                "POST",
                "/api/tasks/NGP-3/move",
                headers=hdrs,
                body={"to_status": "verify", "expected_version": 1},
            )
            self.assertEqual(code, 409, raw)

            # require_autonomous blocks execution move without mutating DB
            self._write_cfg(
                """
version: '2.0'
profile:
  lifecycle_scope: pdlc
  pdlc_depth: lite
board:
  enabled: true
  execution_driver: ide_pickup
  dnd_execution_policy: require_autonomous
"""
            )
            code, _, raw = _http_req(
                port, "POST", "/api/tasks/NGP-1/move", headers=hdrs, body={"to_status": "in_progress", "expected_version": 1}
            )
            self.assertEqual(code, 422, raw)
            self.assertEqual(json.loads(raw)["error"], "AUTONOMOUS_DRIVER_REQUIRED")
        finally:
            self._stop_server(srv, t)

    def test_sse_live_update_on_external_transition(self) -> None:
        db_path = str(self.proj / ".ngpowers" / "state.db")
        with StateDB(db_path) as db:
            db.create_item(task_id="NGP-10", item_type="task", title="SSE card", status="planned")

        srv, t, _url, tok = self._start_server()
        port = srv.server_address[1]
        received: list[dict] = []
        first_received = threading.Event()
        second_received = threading.Event()

        def _reader():
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn.request("GET", "/api/events", headers={"X-NGP-Token": tok})
                resp = conn.getresponse()
                while len(received) < 2:
                    line = resp.readline()
                    if not line:
                        break
                    text = line.decode("utf-8", errors="replace").strip()
                    if text.startswith("data: "):
                        received.append(json.loads(text[6:]))
                        if len(received) == 1:
                            first_received.set()
                        if len(received) >= 2:
                            second_received.set()
            except Exception:
                pass
            finally:
                conn.close()

        reader = threading.Thread(target=_reader, daemon=True)
        reader.start()
        try:
            self.assertTrue(first_received.wait(timeout=2.0))
            self.assertGreaterEqual(len(received), 1)
            t0 = time.monotonic()
            with StateDB(db_path) as db:
                db.transition_task_board_status("NGP-10", "in_review", actor_source="flow_engine")
            self.assertTrue(second_received.wait(timeout=2.0))
            self.assertEqual(len(received), 2)
            elapsed = time.monotonic() - t0
            self.assertLessEqual(elapsed, 1.0)
            tasks_map = {tk["task_id"]: tk["status"] for tk in received[1]["tasks"]}
            self.assertEqual(tasks_map["NGP-10"], "in_review")
        finally:
            self._stop_server(srv, t)
            reader.join(timeout=2)

    def test_port_fallback_and_api_extension(self) -> None:
        register_api_extension("GET", "/api/ext-ping", lambda _m, _p, _q, _ctx: (200, {"pong": True}))
        blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        blocker.bind(("127.0.0.1", 0))
        blocker.listen(1)
        busy_port = blocker.getsockname()[1]
        try:
            srv, url, tok = create_board_server(
                str(self.proj),
                port=busy_port,
                port_fallback=True,
                port_range_end=busy_port + 5,
            )
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                actual_port = srv.server_address[1]
                self.assertNotEqual(actual_port, busy_port)
                rt = is_board_running(str(self.proj))
                self.assertIsNotNone(rt)
                self.assertEqual(rt["port"], actual_port)
                self.assertIn(f":{actual_port}/", url)

                code, _, raw = _http_req(actual_port, "GET", "/api/ext-ping", headers={"X-NGP-Token": tok})
                self.assertEqual(code, 200)
                self.assertTrue(json.loads(raw)["pong"])
            finally:
                self._stop_server(srv, t)
        finally:
            blocker.close()

    def test_simultaneous_board_servers_use_distinct_ports_on_fallback(self) -> None:
        s1, u1, t1 = create_board_server(str(self.proj), port=0, port_fallback=False, write_runtime=False)
        th1 = threading.Thread(target=s1.serve_forever, daemon=True)
        th1.start()
        p1 = s1.server_address[1]
        s2 = None
        th2 = None
        try:
            s2, u2, t2 = create_board_server(
                str(self.proj),
                port=p1,
                port_fallback=True,
                port_range_end=p1 + 5,
                write_runtime=False,
            )
            th2 = threading.Thread(target=s2.serve_forever, daemon=True)
            th2.start()
            p2 = s2.server_address[1]
            self.assertNotEqual(p1, p2)
            c1, _, _ = _http_req(p1, "GET", "/api/snapshot", headers={"X-NGP-Token": t1})
            c2, _, _ = _http_req(p2, "GET", "/api/snapshot", headers={"X-NGP-Token": t2})
            self.assertEqual(c1, 200)
            self.assertEqual(c2, 200)
            # Token from server 2 must NOT authenticate against server 1
            c_cross, _, _ = _http_req(p1, "GET", "/api/snapshot", headers={"X-NGP-Token": t2})
            self.assertEqual(c_cross, 401)
        finally:
            if s2 is not None:
                s2.stop_event.set()
                s2.shutdown()
                s2.server_close()
            if th2 is not None:
                th2.join(timeout=3)
            self._stop_server(s1, th1)

    def test_compute_board_cursor_detects_same_second_command_transition(self) -> None:
        from ngpowers.board.snapshot import compute_board_cursor

        db_path = str(self.proj / ".ngpowers" / "state.db")
        with StateDB(db_path) as db:
            cmd = db.enqueue_board_command("start_flow", task_id="NGP-1", driver="cli_runner")
            db.update_board_command(cmd["cmd_id"], "RUNNING")
            fixed_ts = "2026-12-21T20:00:00Z"
            db.run_query(
                "UPDATE board_commands SET updated_at = ? WHERE cmd_id = ?;",
                (fixed_ts, cmd["cmd_id"]),
                commit=True,
            )
            c1 = compute_board_cursor(str(self.proj), db_path=db_path)
            db.run_query(
                "UPDATE board_commands SET status = 'SUCCEEDED', updated_at = ? WHERE cmd_id = ?;",
                (fixed_ts, cmd["cmd_id"]),
                commit=True,
            )
            c2 = compute_board_cursor(str(self.proj), db_path=db_path)
        self.assertNotEqual(c1, c2)

    def test_benign_disconnect_error_is_suppressed(self) -> None:
        import io
        import contextlib

        srv, t, _url, _tok = self._start_server()
        try:
            buf = io.StringIO()
            with contextlib.redirect_stderr(buf):
                try:
                    raise ConnectionAbortedError(10053, "aborted by host")
                except ConnectionAbortedError:
                    srv.handle_error(None, ("127.0.0.1", 12345))
            self.assertEqual(buf.getvalue(), "")
        finally:
            self._stop_server(srv, t)

    def test_agy_hooks_session_start_auto_on_ide_wakeup(self) -> None:
        self._write_cfg(
            """
version: '2.0'
profile:
  lifecycle_scope: pdlc
board:
  enabled: true
  launch_mode: auto_on_ide
"""
        )
        with mock.patch(
            "ngpowers.board.server.ensure_board_running",
            return_value={"action": "spawned", "runtime": {"url": "http://127.0.0.1:27420/?token=abc"}},
        ) as m_wake:
            res = agy_hooks._handle_session_start(str(self.proj))
        m_wake.assert_called_once()
        msg = res["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("Board: http://127.0.0.1:27420/", msg)

    def test_agy_hooks_session_start_surfaces_board_queue_and_prompts(self) -> None:
        db_path = str(self.proj / ".ngpowers" / "state.db")
        with StateDB(db_path) as db:
            db.create_item(task_id="NGP-9", item_type="task", title="Queued item", status="waiting_human")
            cmd = db.enqueue_board_command("po_refine", task_id="NGP-9", driver="antigravity")
            prm = db.create_human_prompt("NGP-9", prompt_kind="gate_approval", payload={"title": "Gate"})
        with mock.patch("ngpowers.board.server.is_board_running", return_value=None):
            res = agy_hooks._handle_session_start(str(self.proj))
        msg = res["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("Board queued commands (1):", msg)
        self.assertIn(cmd["cmd_id"], msg)
        self.assertIn("Board pending HITL prompts (1):", msg)
        self.assertIn(prm["prompt_id"], msg)

    def test_server_rejects_nonexistent_project_root_and_mutations_reexport(self) -> None:
        from ngpowers.board import mutations, snapshot
        from ngpowers.board.server import ensure_board_running

        missing = str(self.tmp / "missing_root_dir")
        with self.assertRaises(FileNotFoundError):
            create_board_server(missing, port=0)
        with self.assertRaises(FileNotFoundError):
            ensure_board_running(missing)
        self.assertFalse((Path(missing) / ".ngpowers").exists())

        for fn_name in (
            "create_board_item",
            "move_board_task",
            "bulk_transition_board_tasks",
            "read_board_artifact",
        ):
            self.assertIs(getattr(snapshot, fn_name), getattr(mutations, fn_name), fn_name)

    def test_role_matrix_enforcement_multiline_description_and_prompt_preview(self) -> None:
        # 1. Lean delivery profile MUST NOT expose product-owner or analyst roles
        self._write_cfg(
            """
version: '2.0'
project:
  name: demo-lean
profile:
  lifecycle_scope: pdlc
  pdlc_subscope: delivery
  pdlc_depth: standard
  agent_roster: lean
  stacks: [python]
  language: ru
  addons: [board]
board:
  enabled: true
"""
        )
        srv, t, _url, tok = self._start_server()
        port = srv.server_address[1]
        hdrs = {"X-NGP-Token": tok}
        try:
            code, _, raw = _http_req(port, "GET", "/api/snapshot", headers=hdrs)
            self.assertEqual(code, 200)
            caps = json.loads(raw)["ui_capabilities"]
            self.assertFalse(caps["has_discovery"])
            role_ids = {r["id"] for r in caps["available_roles"]}
            self.assertIn("ngpowers-backend-dev", role_ids)
            self.assertNotIn("ngpowers-product-owner", role_ids)
            self.assertNotIn("ngpowers-analyst", role_ids)

            # Requesting a role outside the installed matrix must NOT leak it into the prompt
            code, _, raw = _http_req(
                port,
                "POST",
                "/api/prompt-preview",
                headers=hdrs,
                body={
                    "kind": "task",
                    "description": "Add retry logic\nWith backoff and token sk-proj-abc123_def456-7890123456",
                    "role": "ngpowers-product-owner",
                    "constraints_text": "Do not modify DB schema",
                    "acceptance_criteria": "Unit tests green",
                },
            )
            self.assertEqual(code, 200, raw)
            pv = json.loads(raw)
            self.assertNotEqual(pv["role"], "ngpowers-product-owner")
            self.assertNotIn("agents/ngpowers-product-owner.md", pv["prompt"])
            self.assertNotIn("sk-proj-abc123_def456-7890123456", pv["prompt"])
            self.assertIn("Do not modify DB schema", pv["prompt"])
            self.assertIn("Unit tests green", pv["prompt"])

            # Create task with empty title + multiline description -> auto-title + v4 columns persisted
            code, _, raw = _http_req(
                port,
                "POST",
                "/api/items",
                headers=hdrs,
                body={
                    "kind": "task",
                    "title": "",
                    "description": "# Fix webhook retries\nAdd exponential backoff for 5xx responses.",
                    "role": "ngpowers-product-owner",
                    "constraints_text": "Keep v1 payload intact",
                    "acceptance_criteria": "All retry tests pass",
                },
            )
            self.assertEqual(code, 201, raw)
            item = json.loads(raw)["item"]
            self.assertEqual(item["title"], "Fix webhook retries")
            self.assertIn("exponential backoff", item["description"])
            self.assertEqual(item["constraints_text"], "Keep v1 payload intact")
            self.assertEqual(item["acceptance_criteria"], "All retry tests pass")

            # Verify snapshot exposes v4 columns and disallowed role was not saved
            code, _, raw = _http_req(port, "GET", "/api/snapshot", headers=hdrs)
            tk = next(x for x in json.loads(raw)["tasks"] if x["task_id"] == item["task_id"])
            self.assertIn("exponential backoff", tk["description"])
            self.assertEqual(tk["constraints_text"], "Keep v1 payload intact")
            self.assertEqual(tk["acceptance_criteria"], "All retry tests pass")
            self.assertEqual(tk["owner_role"], "")
            # Delivery profile without discovery must place new tasks in planned/ready (never hidden discovery)
            self.assertEqual(tk["status"], "planned")
            self.assertEqual(tk["column"], "ready")
            # Extracted modals.js and views.js assets served cleanly
            code_m, hdrs_m, _ = _http_req(port, "GET", "/assets/modals.js")
            self.assertEqual(code_m, 200)
            self.assertIn("javascript", hdrs_m.get("Content-Type", ""))
            code_v, hdrs_v, _ = _http_req(port, "GET", "/assets/views.js")
            self.assertEqual(code_v, 200)
            self.assertIn("javascript", hdrs_v.get("Content-Type", ""))
        finally:
            self._stop_server(srv, t)

        # 2. Full / e2e roster exposes PO + analyst + service_catalog ground truth
        self._write_cfg(
            """
version: '2.0'
project:
  name: demo-full
profile:
  lifecycle_scope: e2e
  pdlc_subscope: all
  pdlc_depth: strict
  agent_roster: full
  language: ru
  addons: [board]
board:
  enabled: true
worktrees:
  mandatory: true
"""
        )
        (self.proj / "service_spec.md").write_text("# Orders API Spec\n", encoding="utf-8")
        (self.proj / ".ngpowers" / "agents").mkdir(parents=True, exist_ok=True)
        (self.proj / ".ngpowers" / "agents" / "ngpowers-product-owner.md").write_text("# PO\n", encoding="utf-8")
        (self.proj / ".agents" / "skills" / "ngpowers-product-discovery").mkdir(parents=True, exist_ok=True)
        (self.proj / ".agents" / "skills" / "ngpowers-product-discovery" / "SKILL.md").write_text("# Discovery\n", encoding="utf-8")
        db_path = str(self.proj / ".ngpowers" / "state.db")
        with StateDB(db_path) as db:
            db.run_query(
                "INSERT INTO service_catalog (service_id, owner, tier, orr_status, orr_score) "
                "VALUES ('orders-api', 'core', 'tier1', 'ready', 95);",
                commit=True,
            )
        srv2, t2, _url2, tok2 = self._start_server()
        port2 = srv2.server_address[1]
        hdrs2 = {"X-NGP-Token": tok2}
        try:
            code, _, raw = _http_req(port2, "GET", "/api/snapshot", headers=hdrs2)
            caps2 = json.loads(raw)["ui_capabilities"]
            self.assertTrue(caps2["has_discovery"])
            self.assertIn("ngpowers-product-owner", {r["id"] for r in caps2["available_roles"]})
            self.assertIn("orders-api", caps2["available_services"])

            code, _, raw = _http_req(
                port2,
                "POST",
                "/api/prompt-preview",
                headers=hdrs2,
                body={
                    "kind": "hypothesis",
                    "description": "One-click checkout boosts conversion",
                    "service_id": "orders-api",
                },
            )
            self.assertEqual(code, 200, raw)
            pv2 = json.loads(raw)
            self.assertEqual(pv2["role"], "ngpowers-product-owner")
            self.assertEqual(pv2["skill"], "ngpowers-product-discovery")
            self.assertIn("`.ngpowers/agents/ngpowers-product-owner.md`", pv2["prompt"])
            self.assertIn("`.agents/skills/ngpowers-product-discovery/SKILL.md`", pv2["prompt"])
            self.assertNotIn("(`agents/ngpowers-product-owner.md`)", pv2["prompt"])
            self.assertNotIn("(`skills/ngpowers-product-discovery/SKILL.md`)", pv2["prompt"])
            self.assertIn("orders-api", pv2["prompt"])
            self.assertIn("service_spec.md", pv2["prompt"])
            self.assertIn("POL-PROD-001", pv2["prompt"])
            # Hypothesis (Phase -1) must not include git worktree / Phase 4 noise
            self.assertNotIn("git worktree", pv2["prompt"])
            # Single-line description equal to derived title must not duplicate in body
            self.assertEqual(pv2["prompt"].count("One-click checkout boosts conversion"), 1)

            # .ngpowers/skills/<skill>/SKILL.md resolves cleanly (VS Code layout)
            ng_sk_dir = self.proj / ".ngpowers" / "skills" / "ngpowers-purpose"
            ng_sk_dir.mkdir(parents=True, exist_ok=True)
            (ng_sk_dir / "SKILL.md").write_text("# Purpose\n", encoding="utf-8")
            code, _, raw = _http_req(
                port2,
                "POST",
                "/api/prompt-preview",
                headers=hdrs2,
                body={"kind": "task", "description": "Add health endpoint"},
            )
            self.assertEqual(code, 200, raw)
            self.assertIn("`.ngpowers/skills/ngpowers-purpose/SKILL.md`", json.loads(raw)["prompt"])

            # Hypothesis persists constraints_text -> out_of_scope and acceptance_criteria -> target_kpi
            code, _, raw = _http_req(
                port2,
                "POST",
                "/api/items",
                headers=hdrs2,
                body={
                    "kind": "hypothesis",
                    "description": "Fast reorder improves repeat purchases",
                    "service_id": "orders-api",
                    "constraints_text": "No mobile app changes",
                    "acceptance_criteria": "+5% repeat order rate",
                },
            )
            self.assertEqual(code, 201, raw)
            bl_id = json.loads(raw)["item"]["item_id"]
            code, _, raw = _http_req(port2, "GET", "/api/snapshot", headers=hdrs2)
            bl_obj = next(x for x in json.loads(raw)["backlog_items"] if x["item_id"] == bl_id)
            self.assertEqual(bl_obj["out_of_scope"], "No mobile app changes")
            self.assertEqual(bl_obj["target_kpi"], "+5% repeat order rate")
            code, _, raw = _http_req(
                port2,
                "POST",
                "/api/prompt-preview",
                headers=hdrs2,
                body={"kind": "hypothesis", "backlog_item_id": bl_id},
            )
            self.assertEqual(code, 200, raw)
            pv_bl = json.loads(raw)
            self.assertIn("- No mobile app changes", pv_bl["prompt"])
            self.assertIn("+5% repeat order rate", pv_bl["prompt"])
        finally:
            self._stop_server(srv2, t2)


if __name__ == "__main__":
    unittest.main()

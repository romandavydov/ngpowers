#!/usr/bin/env python3
"""Wave 2 tests for NGPOWERS-4: HITL prompts sync with FlowEngine, CLI, API 409, and cleanup."""

from __future__ import annotations

import http.client
import io
import json
import shutil
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ngpowers.board import cli as board_cli
from ngpowers.board.server import clear_api_extensions, create_board_server, remove_board_runtime
from ngpowers.core.state_db import StateDB
from ngpowers.sdlc.archive_task import archive_task
from ngpowers.sdlc.flow_engine import FlowEngine
from ngpowers.sdlc.hygiene import run_hygiene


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
        return resp.status, dict(resp.getheaders()), resp.read()
    finally:
        conn.close()


class TestBoardPrompts(unittest.TestCase):
    def setUp(self) -> None:
        clear_api_extensions()
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_board_prm_"))
        self.proj = self.tmp / "proj"
        (self.proj / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (self.proj / "docs" / "active" / "NGP-1").mkdir(parents=True, exist_ok=True)
        (self.proj / "docs" / "active" / "NGP-1" / "spec.md").write_text("# Spec\n", encoding="utf-8")
        (self.proj / ".ngpowers" / "config.yml").write_text(
            """
version: '2.0'
project:
  name: demo-board
profile:
  lifecycle_scope: pdlc
  pdlc_depth: standard
  org_mode: solo
  language: ru
  addons: [board]
board:
  enabled: true
  prompt_ttl_hours: 24
""".strip()
            + "\n",
            encoding="utf-8",
        )
        self.db_path = str(self.proj / ".ngpowers" / "state.db")

    def tearDown(self) -> None:
        clear_api_extensions()
        remove_board_runtime(str(self.proj))
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _start_server(self):
        srv, url, tok = create_board_server(str(self.proj), port=0, write_runtime=False)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        return srv, t, url, tok

    def _stop_server(self, srv, t) -> None:
        srv.stop_event.set()
        srv.shutdown()
        srv.server_close()
        t.join(timeout=3)

    def test_scn01_flow_engine_auto_create_and_ide_close_prompt(self) -> None:
        with StateDB(self.db_path) as db:
            db.create_item(task_id="NGP-1", item_type="task", title="Gate sync test", status="planned")

        engine = FlowEngine(project_root=str(self.proj), db_path=self.db_path)
        try:
            start = engine.start_run("full-sdd", "NGP-1")
            run_id = start["run_id"]
            # Move through parallel_research -> purpose_discovery -> spec_design -> spec_approval
            engine.advance(run_id, summary="research done", inline_override=True, override_reason="solo test")
            engine.advance(run_id, summary="purpose done")
            entered = engine.advance(run_id, summary="design done")
            self.assertEqual(entered["status"], "WAITING_HUMAN")
            self.assertEqual(entered["current_node"], "spec_approval")

            with StateDB(self.db_path) as db:
                pending = db.list_human_prompts(task_id="NGP-1", status="PENDING")
            self.assertEqual(len(pending), 1)
            prm = pending[0]
            self.assertEqual(prm["node_id"], "spec_approval")
            self.assertEqual(prm["prompt_kind"], "gate_approval")
            self.assertIn("docs/active/NGP-1/spec.md", prm["payload"]["context_files"])

            # Advance from IDE/CLI as human -> auto-closes PENDING prompt with answered_via=ide_chat
            adv = engine.advance(run_id, summary="Approved in IDE", actor="human")
            self.assertEqual(adv["status"], "RUNNING")
            self.assertEqual(adv["current_node"], "plan_streams")

            with StateDB(self.db_path) as db:
                fresh = db.get_human_prompt(prm["prompt_id"])
            self.assertIsNotNone(fresh)
            self.assertEqual(fresh["status"], "ANSWERED")
            self.assertEqual(fresh["answered_via"], "ide_chat")
            self.assertEqual(fresh["payload"], {})
        finally:
            engine.close()

    def test_scn02_api_first_writer_wins_flow_sync_and_rework(self) -> None:
        with StateDB(self.db_path) as db:
            db.create_item(task_id="NGP-2", item_type="task", title="Race test", status="planned")

        engine = FlowEngine(project_root=str(self.proj), db_path=self.db_path)
        try:
            start = engine.start_run("full-sdd", "NGP-2")
            run_id = start["run_id"]
            engine.advance(run_id, summary="r", inline_override=True, override_reason="test")
            engine.advance(run_id, summary="p")
            engine.advance(run_id, summary="d")
            with StateDB(self.db_path) as db:
                prm = db.list_human_prompts(task_id="NGP-2", status="PENDING")[0]
        finally:
            engine.close()

        srv, t, _url, tok = self._start_server()
        port = srv.server_address[1]
        hdrs = {"X-NGP-Token": tok}
        try:
            # GET /api/prompts
            code, _, raw = _http_req(port, "GET", "/api/prompts?task_id=NGP-2&status=PENDING", headers=hdrs)
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(raw)["count"], 1)

            # First writer via UI API -> 200 + advances FlowEngine past spec_approval
            code, _, raw = _http_req(
                port,
                "POST",
                f"/api/prompts/{prm['prompt_id']}/answer",
                headers=hdrs,
                body={"decision": "approve", "comment": "Looks great"},
            )
            self.assertEqual(code, 200, raw)
            body = json.loads(raw)
            self.assertEqual(body["prompt"]["answered_via"], "board_ui")
            self.assertEqual(body["flow_result"]["current_node"], "plan_streams")

            # Second writer via UI API -> 409 ALREADY_ANSWERED
            code, _, raw = _http_req(
                port,
                "POST",
                f"/api/prompts/{prm['prompt_id']}/answer",
                headers=hdrs,
                body={"decision": "approve"},
            )
            self.assertEqual(code, 409, raw)
            self.assertEqual(json.loads(raw)["error"], "ALREADY_ANSWERED")
            self.assertEqual(json.loads(raw)["answered_via"], "board_ui")

            # Second writer via CLI -> exit code 4
            buf = io.StringIO()
            with mock.patch.object(
                sys,
                "argv",
                ["prompt", "answer", "--id", prm["prompt_id"], "--decision", "approve", "--via", "cli", "--dir", str(self.proj), "--json"],
            ):
                with redirect_stdout(buf), self.assertRaises(SystemExit) as cm:
                    board_cli.main()
            self.assertEqual(cm.exception.code, 4)
            self.assertEqual(json.loads(buf.getvalue())["error"], "ALREADY_ANSWERED")
        finally:
            self._stop_server(srv, t)

    def test_api_rework_decision_triggers_flow_rework(self) -> None:
        with StateDB(self.db_path) as db:
            db.create_item(task_id="NGP-3", item_type="task", title="Rework test", status="planned")

        engine = FlowEngine(project_root=str(self.proj), db_path=self.db_path)
        try:
            start = engine.start_run("full-sdd", "NGP-3")
            run_id = start["run_id"]
            engine.advance(run_id, summary="r", inline_override=True, override_reason="test")
            engine.advance(run_id, summary="p")
            engine.advance(run_id, summary="d")
            with StateDB(self.db_path) as db:
                prm = db.list_human_prompts(task_id="NGP-3", status="PENDING")[0]
        finally:
            engine.close()

        srv, t, _url, tok = self._start_server()
        port = srv.server_address[1]
        try:
            code, _, raw = _http_req(
                port,
                "POST",
                f"/api/prompts/{prm['prompt_id']}/answer",
                headers={"X-NGP-Token": tok},
                body={"decision": "rework", "comment": "Clarify API contract"},
            )
            self.assertEqual(code, 200, raw)
            body = json.loads(raw)
            self.assertEqual(body["flow_result"]["current_node"], "spec_design")
            self.assertEqual(body["flow_result"]["status"], "RUNNING")
        finally:
            self._stop_server(srv, t)

    def test_cleanup_on_archive_and_hygiene_ttl(self) -> None:
        with StateDB(self.db_path) as db:
            db.create_item(task_id="NGP-1", item_type="task", title="Archive me", status="verify_done")
            db.set_artifact_dir("NGP-1", "docs/active/NGP-1")
            p_arch = db.create_human_prompt("NGP-1", payload={"title": "closed"})
            db.answer_human_prompt(p_arch["prompt_id"], answer={"decision": "approve"}, answered_via="cli")

            db.create_item(task_id="NGP-9", item_type="task", title="TTL task", status="planned")
            p_old = db.create_human_prompt("NGP-9", payload={"title": "old"})
            db.answer_human_prompt(p_old["prompt_id"], answer={"decision": "approve"}, answered_via="cli")
            db.run_query(
                "UPDATE human_prompts SET answered_at = '2020-01-01T00:00:00Z' WHERE prompt_id = ?;",
                (p_old["prompt_id"],),
                commit=True,
            )
            p_exp = db.create_human_prompt("NGP-9", payload={"title": "expired"}, ttl_hours=1.0)
            db.run_query(
                "UPDATE human_prompts SET expires_at = '2020-01-01T00:00:00Z' WHERE prompt_id = ?;",
                (p_exp["prompt_id"],),
                commit=True,
            )

        res_arch = archive_task("NGP-1", str(self.proj), self.db_path, force=True, skip_push=True)
        self.assertEqual(res_arch["status"], "success", res_arch)
        with StateDB(self.db_path) as db:
            self.assertIsNone(db.get_human_prompt(p_arch["prompt_id"]))

        hyg = run_hygiene(project_root=str(self.proj), rotate_logs=False, prune_worktrees=False)
        self.assertEqual(hyg["human_prompts"]["cleaned"], 1)
        with StateDB(self.db_path) as db:
            self.assertIsNone(db.get_human_prompt(p_old["prompt_id"]))
            exp_row = db.get_human_prompt(p_exp["prompt_id"])
            self.assertIsNotNone(exp_row)
            self.assertEqual(exp_row["status"], "EXPIRED")
            self.assertEqual(exp_row["payload"], {})
            # After TTL passes, the expired row is pruned
            self.assertEqual(db.cleanup_human_prompts(older_than_hours=0), 1)
            self.assertIsNone(db.get_human_prompt(p_exp["prompt_id"]))

    def test_prompt_panel_asset_offline_and_plugin_marker(self) -> None:
        asset = ROOT / "templates" / "board" / "assets" / "prompt_panel.js"
        self.assertTrue(asset.is_file())
        txt = asset.read_text(encoding="utf-8")
        self.assertIn("plugin", txt.lower())
        self.assertIn("hitl_prompts", txt)
        self.assertNotIn("http://", txt)
        self.assertNotIn("https://", txt)


if __name__ == "__main__":
    unittest.main()

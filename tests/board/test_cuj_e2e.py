#!/usr/bin/env python3
"""End-to-end CUJ test suite covering 6 full A-to-Z Kanban Board user journeys."""

from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ngpowers.board.mcp_app import (
    render_mcp_app_html,
    should_mount_board_mcp_app,
)
from ngpowers.board.server import (
    clear_api_extensions,
    create_board_server,
    remove_board_runtime,
)
from ngpowers.core.acp_gate import restore_kill_switch, revoke_kill_switch
from ngpowers.core.state_db import StateDB
from ngpowers.mcp import server as mcp_server
from ngpowers.sdlc.flow_engine import FlowEngine


def _http_req(
    port: int,
    method: str,
    path: str,
    *,
    headers: dict | None = None,
    body: dict | None = None,
) -> tuple[int, dict, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        hdrs = dict(headers or {})
        raw = None
        if body is not None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=raw, headers=hdrs)
        resp = conn.getresponse()
        return resp.status, dict(resp.getheaders()), resp.read()
    finally:
        conn.close()


def _run_cli(cwd: Path, *args: str, ng_home: Path) -> subprocess.CompletedProcess:
    env = {
        **os.environ,
        "PYTHONPATH": str(ROOT),
        "NGPOWERS_HOME": str(ng_home),
        "NGPOWERS_TELEMETRY_DISABLED": "1",
        "PYTHONUTF8": "1",
    }
    return subprocess.run(
        [sys.executable, "-m", "ngpowers", *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )


def _get_mcp_tool(name: str):
    tool_mgr = getattr(mcp_server.mcp, "_tool_manager", None)
    if tool_mgr is not None and isinstance(getattr(tool_mgr, "_tools", None), dict):
        return tool_mgr._tools[name].fn
    return mcp_server.mcp._registered_tools[name]


class TestBoardCujE2E(unittest.TestCase):
    def setUp(self) -> None:
        clear_api_extensions()
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_board_cuj_"))
        self.ng_home = self.tmp / "ng_home"
        self.ng_home.mkdir(parents=True, exist_ok=True)
        self.env_patch = mock.patch.dict(
            os.environ,
            {"NGPOWERS_TELEMETRY_DISABLED": "1", "NGPOWERS_HOME": str(self.ng_home)},
        )
        self.env_patch.start()

    def tearDown(self) -> None:
        clear_api_extensions()
        mcp_server.apply_mcp_mode("off")
        self.env_patch.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _make_project(self, name: str, cfg_yaml: str) -> Path:
        proj = self.tmp / name
        (proj / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (proj / "service_spec.md").write_text("# orders-api spec\n", encoding="utf-8")
        (proj / ".ngpowers" / "config.yml").write_text(cfg_yaml.strip() + "\n", encoding="utf-8")
        return proj

    def _start_server(self, proj: Path):
        srv, url, tok = create_board_server(str(proj), port=0, write_runtime=False)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        return srv, t, url, tok

    def _stop_server(self, proj: Path, srv, t) -> None:
        srv.stop_event.set()
        srv.shutdown()
        srv.server_close()
        t.join(timeout=3)
        remove_board_runtime(str(proj))

    def test_cuj_1_hypothesis_pickup_misclick_recovery_and_full_lifecycle(self) -> None:
        proj = self._make_project(
            "demo_cuj1",
            """
version: '2.0'
project:
  name: demo-shop
profile:
  lifecycle_scope: e2e
  pdlc_subscope: all
  pdlc_depth: strict
  org_mode: small_team
  agent_roster: full
  language: ru
  ides: [antigravity, vscode]
  addons: [board]
board:
  enabled: true
  execution_driver: ide_pickup
  dnd_execution_policy: pickup_modal
  sse_poll_ms: 80
""",
        )
        db_path = str(proj / ".ngpowers" / "state.db")
        srv, t, _url, tok = self._start_server(proj)
        port = srv.server_address[1]
        hdrs = {"X-NGP-Token": tok}
        try:
            # 1. Create hypothesis (Phase -1)
            code, _, raw = _http_req(
                port,
                "POST",
                "/api/items",
                headers=hdrs,
                body={
                    "kind": "hypothesis",
                    "title": "One-click reorder",
                    "description": "Allow repeat buyers to reorder orders in one tap.",
                    "service_id": "orders-api",
                    "constraints_text": "No breaking API v1 changes",
                    "acceptance_criteria": "+4% repeat conversion",
                },
            )
            self.assertEqual(code, 201, raw)
            bl_id = json.loads(raw)["item"]["item_id"]
            self.assertTrue(bl_id.startswith("BL-"), bl_id)

            # 2. Dispatch po_refine -> brief saved to .ngpowers/inbox/board_CMD-*.md
            code, _, raw = _http_req(
                port,
                "POST",
                "/api/commands",
                headers=hdrs,
                body={"command_type": "po_refine", "task_id": bl_id, "args": {"note": "Analyze reorder flow"}},
            )
            self.assertEqual(code, 202, raw)
            cmd_data = json.loads(raw)
            cmd_id = cmd_data["cmd_id"]
            self.assertIn(f"ngpowers board pickup {cmd_id}", cmd_data["pickup_cli"])
            brief_file = proj / cmd_data["brief_path"]
            self.assertTrue(brief_file.is_file(), f"Missing brief {brief_file}")

            # 3. Simulate modal misclick/close -> recover from snapshot.backlog_items[].last_command
            code, _, raw = _http_req(port, "GET", "/api/snapshot", headers=hdrs)
            self.assertEqual(code, 200, raw)
            snap = json.loads(raw)
            bl_entry = next(it for it in snap["backlog_items"] if it["item_id"] == bl_id)
            self.assertIsNotNone(bl_entry["last_command"])
            self.assertEqual(bl_entry["last_command"]["cmd_id"], cmd_id)
            self.assertTrue(bl_entry["last_command"]["log_path"].endswith(f"board_{cmd_id}.md"))

            # Recover full prompt text via /api/commands/<cmd_id>/logs
            code, _, raw = _http_req(port, "GET", f"/api/commands/{cmd_id}/logs?offset=0", headers=hdrs)
            self.assertEqual(code, 200, raw)
            log_payload = json.loads(raw)
            self.assertIn("One-click reorder", log_payload["content"])

            # Recover via CLI `ngpowers board pickup <cmd_id> --json`
            cp_pick = _run_cli(proj, "board", "pickup", cmd_id, "--json", ng_home=self.ng_home)
            self.assertEqual(cp_pick.returncode, 0, cp_pick.stderr + cp_pick.stdout)
            self.assertEqual(json.loads(cp_pick.stdout)["command"]["cmd_id"], cmd_id)

            # 4. Approve and promote hypothesis to a task
            code, _, raw = _http_req(
                port,
                "POST",
                "/api/commands",
                headers=hdrs,
                body={"command_type": "approve_promote", "task_id": bl_id, "args": {"approver": "board_ui"}},
            )
            self.assertEqual(code, 202, raw)
            code, _, raw = _http_req(
                port,
                "POST",
                "/api/commands",
                headers=hdrs,
                body={
                    "command_type": "approve_promote",
                    "task_id": bl_id,
                    "args": {"approver": "board_ui", "promote": True, "allow_experiment": True},
                },
            )
            self.assertEqual(code, 202, raw)

            code, _, raw = _http_req(port, "GET", "/api/snapshot", headers=hdrs)
            snap = json.loads(raw)
            bl_after = next(it for it in snap["backlog_items"] if it["item_id"] == bl_id)
            task_id = bl_after["promoted_task_id"]
            self.assertTrue(task_id, f"Expected promoted_task_id on {bl_after}")
            task_entry = next(tk for tk in snap["tasks"] if tk["task_id"] == task_id)

            # 5. POL-PROD-001 blocks unvalidated move into execution until allow_experiment=True
            code, _, raw = _http_req(
                port,
                "POST",
                f"/api/tasks/{task_id}/move",
                headers=hdrs,
                body={"to_status": "in_progress", "expected_version": task_entry["version"]},
            )
            self.assertEqual(code, 422, raw)
            self.assertEqual(json.loads(raw)["error"], "POL_PROD_001")

            code, _, raw = _http_req(
                port,
                "POST",
                f"/api/tasks/{task_id}/move",
                headers=hdrs,
                body={"to_status": "in_progress", "expected_version": task_entry["version"], "allow_experiment": True},
            )
            self.assertEqual(code, 200, raw)
            v_next = json.loads(raw)["version"]

            # 6. HITL prompt create -> answer in Board UI -> CLI hits 409 ALREADY_ANSWERED
            with StateDB(db_path) as db:
                prm = db.create_human_prompt(
                    task_id=task_id,
                    prompt_kind="question_set",
                    payload={"title": "Queue backend?"},
                )
            code, _, raw = _http_req(
                port,
                "POST",
                f"/api/prompts/{prm['prompt_id']}/answer",
                headers=hdrs,
                body={"decision": "approve", "comment": "Use SQLite"},
            )
            self.assertEqual(code, 200, raw)
            cp_dup = _run_cli(
                proj,
                "prompt",
                "answer",
                "--id",
                prm["prompt_id"],
                "--decision",
                "rework",
                "--via",
                "cli",
                "--json",
                ng_home=self.ng_home,
            )
            self.assertEqual(cp_dup.returncode, 4, cp_dup.stdout)
            self.assertEqual(json.loads(cp_dup.stdout)["error"], "ALREADY_ANSWERED")

            # 7. Finish lifecycle: verify -> completed
            code, _, raw = _http_req(
                port,
                "POST",
                f"/api/tasks/{task_id}/move",
                headers=hdrs,
                body={"to_status": "in_review", "expected_version": v_next},
            )
            self.assertEqual(code, 200, raw)
            v_next = json.loads(raw)["version"]
            code, _, raw = _http_req(
                port,
                "POST",
                f"/api/tasks/{task_id}/move",
                headers=hdrs,
                body={"to_status": "completed", "expected_version": v_next},
            )
            self.assertEqual(code, 200, raw)
            self.assertEqual(json.loads(raw)["to_status"], "completed")
        finally:
            self._stop_server(proj, srv, t)

    def test_cuj_2_delivery_profile_task_pickup_and_clear_queue(self) -> None:
        proj = self._make_project(
            "demo_cuj2",
            """
version: '2.0'
project:
  name: orders-delivery
profile:
  lifecycle_scope: pdlc
  pdlc_subscope: delivery
  pdlc_depth: standard
  org_mode: small_team
  agent_roster: lean
  language: en
  ides: [vscode]
  addons: [board]
board:
  enabled: true
  execution_driver: ide_pickup
  dnd_execution_policy: pickup_modal
""",
        )
        srv, t, _url, tok = self._start_server(proj)
        port = srv.server_address[1]
        hdrs = {"X-NGP-Token": tok}
        try:
            code, _, raw = _http_req(port, "GET", "/api/snapshot", headers=hdrs)
            caps = json.loads(raw)["ui_capabilities"]
            self.assertFalse(caps["has_discovery"])
            self.assertNotIn("ngpowers-product-owner", [r["id"] for r in caps["available_roles"]])

            # Hypothesis creation blocked in delivery profile
            code, _, raw = _http_req(
                port,
                "POST",
                "/api/items",
                headers=hdrs,
                body={"kind": "hypothesis", "title": "Should fail"},
            )
            self.assertEqual(code, 400, raw)
            self.assertEqual(json.loads(raw)["error"], "DISCOVERY_DISABLED")

            # Create task with Context Brief -> lands directly in planned/ready
            code, _, raw = _http_req(
                port,
                "POST",
                "/api/items",
                headers=hdrs,
                body={
                    "kind": "task",
                    "title": "Add health endpoint",
                    "description": "Expose /healthz returning JSON status.",
                    "constraints_text": "No external DB checks in liveness probe",
                    "acceptance_criteria": "HTTP 200 OK within 5ms",
                },
            )
            self.assertEqual(code, 201, raw)
            task = json.loads(raw)["item"]
            tid = task["task_id"]
            code, _, raw = _http_req(port, "GET", "/api/snapshot", headers=hdrs)
            tk_row = next(tk for tk in json.loads(raw)["tasks"] if tk["task_id"] == tid)
            self.assertEqual(tk_row["status"], "planned")

            # Move to in_progress -> queues pickup command with inbox brief
            code, _, raw = _http_req(
                port,
                "POST",
                f"/api/tasks/{tid}/move",
                headers=hdrs,
                body={"to_status": "in_progress", "expected_version": 1},
            )
            self.assertEqual(code, 200, raw)
            mv = json.loads(raw)
            self.assertEqual(mv["dispatch_mode"], "pickup_only")
            cmd_id = mv["command"]["cmd_id"]
            self.assertEqual(mv["command"]["status"], "PENDING")
            self.assertTrue((proj / mv["command"]["log_path"]).is_file())

            # Recover brief via /logs endpoint
            code, _, raw = _http_req(port, "GET", f"/api/commands/{cmd_id}/logs?offset=0", headers=hdrs)
            self.assertEqual(code, 200, raw)
            self.assertIn("Add health endpoint", json.loads(raw)["content"])

            # Clear from queue via /stop
            code, _, raw = _http_req(port, "POST", f"/api/commands/{cmd_id}/stop", headers=hdrs, body={})
            self.assertEqual(code, 200, raw)
            self.assertEqual(json.loads(raw)["command"]["status"], "CANCELLED")
        finally:
            self._stop_server(proj, srv, t)

    def test_cuj_3_autonomous_guided_cycle_with_cli_hitl_resume(self) -> None:
        proj = self._make_project(
            "demo_cuj3",
            """
version: '2.0'
project:
  name: demo-guided
profile:
  lifecycle_scope: pdlc
  pdlc_depth: standard
  org_mode: solo
  language: en
  addons: [board]
board:
  enabled: true
  execution_driver: ide_pickup
  dnd_execution_policy: pickup_modal
""",
        )
        db_path = str(proj / ".ngpowers" / "state.db")
        (proj / "docs" / "active" / "NGP-1").mkdir(parents=True, exist_ok=True)
        (proj / "docs" / "active" / "NGP-1" / "spec.md").write_text("# Spec\n", encoding="utf-8")
        with StateDB(db_path) as db:
            db.create_item(task_id="NGP-1", item_type="task", title="Guided cycle task", status="planned")

        engine = FlowEngine(project_root=str(proj), db_path=db_path)
        srv, t, _url, tok = self._start_server(proj)
        port = srv.server_address[1]
        hdrs = {"X-NGP-Token": tok}
        try:
            start = engine.start_run("full-sdd", "NGP-1")
            run_id = start["run_id"]
            engine.advance(run_id, summary="research done", inline_override=True, override_reason="cuj test")
            engine.advance(run_id, summary="purpose done")
            entered = engine.advance(run_id, summary="design done")
            self.assertEqual(entered["status"], "WAITING_HUMAN")

            with StateDB(db_path) as db:
                pending = db.list_human_prompts(task_id="NGP-1", status="PENDING")
            self.assertEqual(len(pending), 1)
            pid = pending[0]["prompt_id"]

            # Answer via CLI
            cp_ans = _run_cli(
                proj,
                "prompt",
                "answer",
                "--id",
                pid,
                "--decision",
                "approve",
                "--via",
                "cli",
                "--json",
                ng_home=self.ng_home,
            )
            self.assertEqual(cp_ans.returncode, 0, cp_ans.stderr + cp_ans.stdout)
            res = json.loads(cp_ans.stdout)
            self.assertEqual(res["prompt"]["status"], "ANSWERED")
            self.assertEqual(res["flow_result"]["status"], "RUNNING")
            self.assertEqual(res["flow_result"]["current_node"], "plan_streams")

            # UI race attempt gets 409 ALREADY_ANSWERED
            code, _, raw = _http_req(
                port,
                "POST",
                f"/api/prompts/{pid}/answer",
                headers=hdrs,
                body={"decision": "rework"},
            )
            self.assertEqual(code, 409, raw)
            self.assertEqual(json.loads(raw)["error"], "ALREADY_ANSWERED")
            self.assertEqual(json.loads(raw)["answered_via"], "cli")
        finally:
            engine.close()
            self._stop_server(proj, srv, t)

    def test_cuj_4_epic_dependency_dag_gate_and_unblock(self) -> None:
        proj = self._make_project(
            "demo_cuj4",
            """
version: '2.0'
project:
  name: demo-dag
profile:
  lifecycle_scope: pdlc
  pdlc_depth: standard
  org_mode: small_team
  language: en
  addons: [board]
board:
  enabled: true
  execution_driver: ide_pickup
  dnd_execution_policy: pickup_modal
""",
        )
        db_path = str(proj / ".ngpowers" / "state.db")
        with StateDB(db_path) as db:
            db.create_item(task_id="EP-1", item_type="epic", title="Checkout epic", status="planned")
            db.create_item(task_id="T-1", item_type="task", title="DB migration", parent_id="EP-1", status="planned", wave=1)
            db.create_item(task_id="T-2", item_type="task", title="API endpoint", parent_id="EP-1", status="planned", wave=2)
            db.link_relation("T-2", "T-1", "depends_on")

        srv, t, _url, tok = self._start_server(proj)
        port = srv.server_address[1]
        hdrs = {"X-NGP-Token": tok}
        try:
            # T-2 blocked by T-1
            code, _, raw = _http_req(
                port,
                "POST",
                "/api/tasks/T-2/move",
                headers=hdrs,
                body={"to_status": "in_progress", "expected_version": 1},
            )
            self.assertEqual(code, 422, raw)
            self.assertEqual(json.loads(raw)["error"], "BLOCKED_DEPENDENCIES")

            # Dispatch run_epic_dag -> topological order in brief
            code, _, raw = _http_req(
                port,
                "POST",
                "/api/commands",
                headers=hdrs,
                body={"command_type": "run_epic_dag", "task_id": "EP-1"},
            )
            self.assertEqual(code, 202, raw)
            brief_txt = (proj / json.loads(raw)["brief_path"]).read_text(encoding="utf-8")
            self.assertLess(brief_txt.index("T-1"), brief_txt.index("T-2"))

            # Complete T-1 through valid FSM -> T-2 unblocks and finishes through valid FSM
            code, _, raw = _http_req(port, "POST", "/api/tasks/T-1/move", headers=hdrs, body={"to_status": "in_progress"})
            self.assertEqual(code, 200, raw)
            code, _, raw = _http_req(port, "POST", "/api/tasks/T-1/move", headers=hdrs, body={"to_status": "in_review"})
            self.assertEqual(code, 200, raw)
            code, _, raw = _http_req(port, "POST", "/api/tasks/T-1/move", headers=hdrs, body={"to_status": "completed"})
            self.assertEqual(code, 200, raw)
            code, _, raw = _http_req(port, "POST", "/api/tasks/T-2/move", headers=hdrs, body={"to_status": "in_progress"})
            self.assertEqual(code, 200, raw)
            code, _, raw = _http_req(port, "POST", "/api/tasks/T-2/move", headers=hdrs, body={"to_status": "in_review"})
            self.assertEqual(code, 200, raw)
            code, _, raw = _http_req(port, "POST", "/api/tasks/T-2/move", headers=hdrs, body={"to_status": "completed"})
            self.assertEqual(code, 200, raw)
        finally:
            self._stop_server(proj, srv, t)

    def test_cuj_5_kill_switch_cursor_and_bulk_audit_revision(self) -> None:
        proj = self._make_project(
            "demo_cuj5",
            """
version: '2.0'
project:
  name: demo-ks
profile:
  lifecycle_scope: e2e
  pdlc_depth: strict
  org_mode: small_team
  language: en
  addons: [board]
board:
  enabled: true
  execution_driver: ide_pickup
  dnd_execution_policy: pickup_modal
""",
        )
        db_path = str(proj / ".ngpowers" / "state.db")
        with StateDB(db_path) as db:
            db.create_item(task_id="STALE-1", item_type="task", title="Verify left open", status="verify_done")
            db.create_item(task_id="STALE-2", item_type="task", title="Old active task", status="in_progress")
            db.conn.execute(
                "UPDATE tasks SET updated_at = datetime('now', '-20 days') WHERE task_id = 'STALE-2';"
            )
            db.conn.commit()

        srv, t, _url, tok = self._start_server(proj)
        port = srv.server_address[1]
        hdrs = {"X-NGP-Token": tok}
        try:
            code, _, raw = _http_req(port, "GET", "/api/snapshot", headers=hdrs)
            snap_before = json.loads(raw)
            cur_before = snap_before["cursor"]
            flagged_ids = {it["task_id"] for it in snap_before["audit_summary"]["items"]}
            self.assertTrue({"STALE-1", "STALE-2"}.issubset(flagged_ids), flagged_ids)

            revoke_kill_switch(reason="incident freeze", scope="global", project_root=str(proj), db_path=db_path)
            code, _, raw = _http_req(port, "GET", "/api/snapshot", headers=hdrs)
            snap_ks = json.loads(raw)
            self.assertNotEqual(snap_ks["cursor"], cur_before)
            self.assertIsNotNone(snap_ks["kill_switch"])

            code, _, raw = _http_req(
                port,
                "POST",
                "/api/commands",
                headers=hdrs,
                body={"command_type": "po_refine", "task_id": "STALE-1"},
            )
            self.assertEqual(code, 423, raw)
            self.assertEqual(json.loads(raw)["error"], "KILL_SWITCH_ACTIVE")

            restore_kill_switch(scope="global", project_root=str(proj), db_path=db_path)
            code, _, raw = _http_req(
                port,
                "POST",
                "/api/tasks/bulk-transition",
                headers=hdrs,
                body={"task_ids": ["STALE-1", "STALE-2"], "to_status": "completed"},
            )
            self.assertEqual(code, 200, raw)
            self.assertEqual(set(json.loads(raw)["updated"]), {"STALE-1", "STALE-2"})
        finally:
            self._stop_server(proj, srv, t)

    def test_cuj_6_mcp_app_end_to_end_journey(self) -> None:
        proj = self._make_project(
            "demo_cuj6",
            """
version: '2.0'
project:
  name: demo-mcp
profile:
  lifecycle_scope: e2e
  pdlc_depth: standard
  org_mode: small_team
  language: ru
  ides: [antigravity]
  addons: [board]
board:
  enabled: true
  mcp_app: true
  execution_driver: ide_pickup
  dnd_execution_policy: pickup_modal
""",
        )
        db_path = str(proj / ".ngpowers" / "state.db")
        with StateDB(db_path) as db:
            from ngpowers.sdlc.backlog_engine import add_backlog_item, promote_backlog_item

            bl = add_backlog_item(
                title="Smart retries",
                service_id="orders-api",
                category="value",
                hypothesis="Retry transient 502s automatically",
                appetite="S",
                project_root=str(proj),
                db_path=db_path,
            )
            bl_id = bl["item_id"]
            # Second unpromoted hypothesis to verify backlog_items + last_command in MCP snapshot
            bl2 = add_backlog_item(
                title="One-tap invoice",
                service_id="orders-api",
                category="value",
                hypothesis="Generate PDF receipt on click",
                appetite="S",
                project_root=str(proj),
                db_path=db_path,
            )
            bl2_id = bl2["item_id"]
            prom = promote_backlog_item(bl_id, approver="qa", allow_experiment=True, project_root=str(proj), db_path=db_path)
            task_id = prom["task_id"]
            prm = db.create_human_prompt(task_id=task_id, prompt_kind="question_set", payload={"title": "Max retries?"})

        self.assertTrue(should_mount_board_mcp_app(str(proj), env={"NGPOWERS_IDE": "antigravity"}))
        mcp_server.apply_mcp_mode("resources", project_root=str(proj), env={"NGPOWERS_IDE": "antigravity"})

        entry = _get_mcp_tool("ngpowers_board")()
        self.assertEqual(entry["project_name"], "demo-mcp")

        disp = _get_mcp_tool("board_app_dispatch")(command_type="po_refine", task_id=bl2_id)
        self.assertEqual(disp["http_status"], 202, disp)

        snap = _get_mcp_tool("board_app_snapshot")()["snapshot"]
        bl2_row = next(it for it in snap["backlog_items"] if it["item_id"] == bl2_id)
        self.assertEqual(bl2_row["last_command"]["cmd_id"], disp["cmd_id"])

        mv_block = _get_mcp_tool("board_app_move")(task_id=task_id, to_status="in_progress")
        self.assertEqual(mv_block["http_status"], 422, mv_block)
        self.assertEqual(mv_block["error"], "POL_PROD_001")

        mv_ok = _get_mcp_tool("board_app_move")(task_id=task_id, to_status="in_progress", allow_experiment=True)
        self.assertEqual(mv_ok["http_status"], 200, mv_ok)

        ans = _get_mcp_tool("board_app_answer_prompt")(prompt_id=prm["prompt_id"], decision="approve", comment="3 retries")
        self.assertEqual(ans["http_status"], 200, ans)

        rendered = render_mcp_app_html()
        self.assertLessEqual(len(rendered.encode("utf-8")), 200 * 1024)
        bad_urls = re.findall(r'https?://(?!www\.w3\.org/2000/svg\b)[^\s"\'>]+', rendered)
        self.assertEqual(bad_urls, [])

    def test_cuj_7_hypothesis_dnd_sorting_waiting_human_lock_and_verify_cancel(self) -> None:
        proj = self._make_project(
            "demo_cuj7",
            """
version: '2.0'
project:
  name: demo-shop
profile:
  lifecycle_scope: e2e
  pdlc_subscope: all
  pdlc_depth: strict
  org_mode: small_team
  language: ru
  addons: [board]
board:
  enabled: true
  execution_driver: ide_pickup
  dnd_execution_policy: pickup_modal
""",
        )
        db_path = str(proj / ".ngpowers" / "state.db")
        with StateDB(db_path) as db:
            db.create_item(task_id="OLD-W1", item_type="task", title="Legacy wave 1", status="planned", wave=1)
            db.conn.execute("UPDATE tasks SET updated_at = datetime('now', '-10 days') WHERE task_id = 'OLD-W1';")
            db.conn.commit()

        srv, t, _url, tok = self._start_server(proj)
        port = srv.server_address[1]
        hdrs = {"X-NGP-Token": tok}
        try:
            # Create BL-1 & BL-2
            _, _, r1 = _http_req(
                port,
                "POST",
                "/api/items",
                headers=hdrs,
                body={"kind": "hypothesis", "title": "Express checkout"},
            )
            bl1 = json.loads(r1)["item"]["item_id"]
            _, _, r2 = _http_req(
                port,
                "POST",
                "/api/items",
                headers=hdrs,
                body={"kind": "hypothesis", "title": "Unused banner"},
            )
            bl2 = json.loads(r2)["item"]["item_id"]

            # Illegal jump BL-1 -> verify
            c, _, raw = _http_req(port, "POST", f"/api/hypotheses/{bl1}/move", headers=hdrs, body={"to_status": "verify"})
            self.assertEqual(c, 422, raw)
            self.assertEqual(json.loads(raw)["error"], "INVALID_WORKFLOW_TRANSITION")

            # POL-PROD-001 gate on BL-1 -> ready
            c, _, raw = _http_req(port, "POST", f"/api/hypotheses/{bl1}/move", headers=hdrs, body={"to_status": "ready"})
            self.assertEqual(c, 422, raw)
            self.assertEqual(json.loads(raw)["error"], "POL_PROD_001")

            # Promote BL-1 -> ready with allow_experiment=True
            c, _, raw = _http_req(
                port,
                "POST",
                f"/api/hypotheses/{bl1}/move",
                headers=hdrs,
                body={"to_status": "ready", "allow_experiment": True},
            )
            self.assertEqual(c, 200, raw)
            mv1 = json.loads(raw)
            self.assertEqual(mv1["column"], "ready")
            self.assertEqual(mv1["to_status"], "planned")
            promoted_tid = mv1["task_id"]

            # Promoted task (wave=NULL) must sort ABOVE older wave=1 task
            c, _, raw = _http_req(port, "GET", "/api/snapshot", headers=hdrs)
            self.assertEqual(c, 200, raw)
            task_ids = [tk["task_id"] for tk in json.loads(raw)["tasks"]]
            self.assertLess(task_ids.index(promoted_tid), task_ids.index("OLD-W1"), task_ids)

            # Manual moves INTO waiting_human are strictly blocked from planned/in_progress/in_review
            c, _, raw = _http_req(
                port, "POST", f"/api/tasks/{promoted_tid}/move", headers=hdrs, body={"to_status": "waiting_human"}
            )
            self.assertEqual(c, 422, raw)
            self.assertEqual(json.loads(raw)["error"], "INVALID_WORKFLOW_TRANSITION")

            c, _, raw = _http_req(
                port,
                "POST",
                f"/api/tasks/{promoted_tid}/move",
                headers=hdrs,
                body={"to_status": "in_progress", "allow_experiment": True},
            )
            self.assertEqual(c, 200, raw)
            c, _, raw = _http_req(
                port, "POST", f"/api/tasks/{promoted_tid}/move", headers=hdrs, body={"to_status": "waiting_human"}
            )
            self.assertEqual(c, 422, raw)
            self.assertEqual(json.loads(raw)["error"], "INVALID_WORKFLOW_TRANSITION")

            c, _, raw = _http_req(
                port, "POST", f"/api/tasks/{promoted_tid}/move", headers=hdrs, body={"to_status": "in_review"}
            )
            self.assertEqual(c, 200, raw)
            c, _, raw = _http_req(
                port, "POST", f"/api/tasks/{promoted_tid}/move", headers=hdrs, body={"to_status": "waiting_human"}
            )
            self.assertEqual(c, 422, raw)
            self.assertEqual(json.loads(raw)["error"], "INVALID_WORKFLOW_TRANSITION")

            # Cancelling from verify yields 'cancelled' (not 'completed')
            c, _, raw = _http_req(
                port, "POST", f"/api/tasks/{promoted_tid}/move", headers=hdrs, body={"to_status": "cancelled"}
            )
            self.assertEqual(c, 200, raw)
            self.assertEqual(json.loads(raw)["to_status"], "cancelled")

            # Reject BL-2 via hypothesis move & confirm closed hypothesis cannot be reopened
            c, _, raw = _http_req(
                port, "POST", f"/api/hypotheses/{bl2}/move", headers=hdrs, body={"to_status": "cancelled"}
            )
            self.assertEqual(c, 200, raw)
            self.assertEqual(json.loads(raw)["to_status"], "rejected")
            c, _, raw = _http_req(
                port,
                "POST",
                f"/api/hypotheses/{bl2}/move",
                headers=hdrs,
                body={"to_status": "ready", "allow_experiment": True},
            )
            self.assertEqual(c, 422, raw)
            self.assertEqual(json.loads(raw)["reason"], "HYPOTHESIS_CLOSED")
        finally:
            self._stop_server(proj, srv, t)

    def test_cuj_8_contrasting_presets_lite_discovery_and_pslc_end_to_end(self) -> None:
        # 1. pdlc-lite: direct in_progress -> done and advisory hypothesis promote
        p_lite = self._make_project(
            "demo_cuj8_lite",
            """
version: '2.0'
project:
  name: demo-lite
profile:
  lifecycle_scope: pdlc
  pdlc_subscope: all
  pdlc_depth: lite
  org_mode: solo
  language: en
  addons: [board]
board:
  enabled: true
  execution_driver: ide_pickup
  dnd_execution_policy: pickup_modal
""",
        )
        with StateDB(str(p_lite / ".ngpowers" / "state.db")) as db:
            db.create_item(task_id="L-1", item_type="task", title="Quick fix", status="in_progress")
        srv, t, _url, tok = self._start_server(p_lite)
        try:
            hdrs = {"X-NGP-Token": tok}
            c, _, raw = _http_req(srv.server_address[1], "POST", "/api/tasks/L-1/move", headers=hdrs, body={"to_status": "done"})
            self.assertEqual(c, 200, raw)
            self.assertEqual(json.loads(raw)["to_status"], "completed")
            _, _, r_bl = _http_req(
                srv.server_address[1], "POST", "/api/items", headers=hdrs, body={"kind": "hypothesis", "title": "Lite idea"}
            )
            bl_lite = json.loads(r_bl)["item"]["item_id"]
            c, _, raw = _http_req(
                srv.server_address[1], "POST", f"/api/hypotheses/{bl_lite}/move", headers=hdrs, body={"to_status": "ready"}
            )
            self.assertEqual(c, 200, raw)
            self.assertEqual(json.loads(raw)["column"], "ready")
        finally:
            self._stop_server(p_lite, srv, t)

        # 2. pdlc-discovery: only discovery/ready/waiting_human visible
        p_disc = self._make_project(
            "demo_cuj8_disc",
            """
version: '2.0'
project:
  name: demo-disc
profile:
  lifecycle_scope: pdlc
  pdlc_subscope: discovery
  pdlc_depth: standard
  org_mode: small_team
  language: ru
  addons: [board]
board:
  enabled: true
  execution_driver: ide_pickup
  dnd_execution_policy: pickup_modal
""",
        )
        with StateDB(str(p_disc / ".ngpowers" / "state.db")) as db:
            db.create_item(task_id="D-1", item_type="task", title="Spec task", status="planned")
        srv, t, _url, tok = self._start_server(p_disc)
        try:
            hdrs = {"X-NGP-Token": tok}
            _, _, raw = _http_req(srv.server_address[1], "GET", "/api/snapshot", headers=hdrs)
            wf = json.loads(raw)["ui_capabilities"]["workflow"]
            self.assertEqual(wf["visible_columns"], ["discovery", "ready", "waiting_human"])
            for hidden_tgt in ("in_progress", "in_review", "completed"):
                c, _, raw = _http_req(
                    srv.server_address[1], "POST", "/api/tasks/D-1/move", headers=hdrs, body={"to_status": hidden_tgt}
                )
                self.assertEqual(c, 422, raw)
                self.assertEqual(json.loads(raw)["reason"], "COLUMN_NOT_IN_PROFILE")
            c, _, raw = _http_req(
                srv.server_address[1], "POST", "/api/tasks/D-1/move", headers=hdrs, body={"to_status": "cancelled"}
            )
            self.assertEqual(c, 200, raw)
        finally:
            self._stop_server(p_disc, srv, t)

        # 3. pslc-supervised: no discovery, pslc_summary populated, strict ops task lifecycle
        p_pslc = self._make_project(
            "demo_cuj8_pslc",
            """
version: '2.0'
project:
  name: demo-pslc
profile:
  lifecycle_scope: pslc
  pslc_autonomy: R2
  org_mode: small_team
  language: en
  addons: [board]
board:
  enabled: true
  execution_driver: ide_pickup
  dnd_execution_policy: pickup_modal
""",
        )
        with StateDB(str(p_pslc / ".ngpowers" / "state.db")) as db:
            db.create_item(task_id="OPS-1", item_type="task", title="Rotate TLS cert", status="planned")
            db.conn.execute(
                "INSERT INTO service_catalog (service_id, owner, criticality, lifecycle_stage, tier, orr_status, orr_score) "
                "VALUES ('orders-api', 'sre', 'high', 'production', 'tier1', 'ready', 92);"
            )
            db.conn.execute(
                "INSERT INTO incidents (incident_id, service_id, severity, status, title, env) "
                "VALUES ('INC-101', 'orders-api', 'high', 'open', 'Latency spike', 'prod');"
            )
            db.conn.commit()
        srv, t, _url, tok = self._start_server(p_pslc)
        try:
            hdrs = {"X-NGP-Token": tok}
            _, _, raw = _http_req(srv.server_address[1], "GET", "/api/snapshot", headers=hdrs)
            sn = json.loads(raw)
            self.assertFalse(sn["ui_capabilities"]["has_discovery"])
            self.assertTrue(sn["ui_capabilities"]["has_pslc_view"])
            self.assertEqual(sn["pslc_summary"]["services"], 1)
            self.assertEqual(sn["pslc_summary"]["open_incidents"], 1)

            c, _, raw = _http_req(
                srv.server_address[1], "POST", "/api/items", headers=hdrs, body={"kind": "hypothesis", "title": "Nope"}
            )
            self.assertEqual(c, 400, raw)
            self.assertEqual(json.loads(raw)["error"], "DISCOVERY_DISABLED")

            c, _, raw = _http_req(
                srv.server_address[1], "POST", "/api/tasks/OPS-1/move", headers=hdrs, body={"to_status": "proposed"}
            )
            self.assertEqual(c, 422, raw)
            self.assertEqual(json.loads(raw)["reason"], "COLUMN_NOT_IN_PROFILE")

            for st in ("in_progress", "in_review", "completed"):
                c, _, raw = _http_req(
                    srv.server_address[1], "POST", "/api/tasks/OPS-1/move", headers=hdrs, body={"to_status": st}
                )
                self.assertEqual(c, 200, raw)
        finally:
            self._stop_server(p_pslc, srv, t)

    def test_cuj_9_mcp_app_full_interactive_lifecycle_off_mode_triple_gate(self) -> None:
        proj = self._make_project(
            "demo_cuj9_mcp",
            """
version: '2.0'
project:
  name: demo-mcp-off
profile:
  lifecycle_scope: e2e
  pdlc_depth: strict
  org_mode: small_team
  mcp_mode: 'off'
  language: ru
  ides: [antigravity]
  addons: [board]
board:
  enabled: true
  mcp_app: true
  execution_driver: ide_pickup
  dnd_execution_policy: pickup_modal
""",
        )
        env = {"NGPOWERS_IDE": "antigravity"}
        self.assertTrue(should_mount_board_mcp_app(str(proj), env=env))
        mounted = mcp_server.apply_mcp_mode("off", project_root=str(proj), env=env, mount_board_app=True)
        self.assertNotIn("ngpowers_cli", mounted["tools"])
        self.assertEqual(len(mounted["tools"]), 8, mounted)
        self.assertIn("ui://ngpowers-board/app.html", mounted["resources"])

        cr = _get_mcp_tool("board_app_create")(
            kind="hypothesis",
            title="One-tap reorder",
            description="Allow quick reorder from history.",
            service_id="orders-api",
        )
        self.assertEqual(cr["http_status"], 201, cr)
        bl_id = cr["item"]["item_id"]

        pv = _get_mcp_tool("board_app_prompt_preview")(
            backlog_item_id=bl_id,
            kind="hypothesis",
            title="One-tap reorder",
            description="Allow quick reorder from history.",
            language="ru",
        )
        self.assertEqual(pv["http_status"], 200, pv)
        self.assertIn("One-tap reorder", pv["prompt"])

        mv_pol = _get_mcp_tool("board_app_move")(task_id=bl_id, to_status="ready")
        self.assertEqual(mv_pol["http_status"], 422, mv_pol)
        self.assertEqual(mv_pol["error"], "POL_PROD_001")

        mv_ready = _get_mcp_tool("board_app_move")(task_id=bl_id, to_status="ready", allow_experiment=True)
        self.assertEqual(mv_ready["http_status"], 200, mv_ready)
        tid = mv_ready["task_id"]

        # Direct jump ready -> completed blocked
        mv_bad = _get_mcp_tool("board_app_move")(task_id=tid, to_status="completed")
        self.assertEqual(mv_bad["http_status"], 422, mv_bad)
        self.assertEqual(mv_bad["error"], "INVALID_WORKFLOW_TRANSITION")

        # Valid path: in_progress -> in_review -> completed
        for st, extra in (("in_progress", {"allow_experiment": True}), ("in_review", {}), ("completed", {})):
            res = _get_mcp_tool("board_app_move")(task_id=tid, to_status=st, **extra)
            self.assertEqual(res["http_status"], 200, res)

        rendered = render_mcp_app_html()
        self.assertIn('id="btn-new"', rendered)
        self.assertIn("board_app_create", rendered)
        self.assertIn("board_app_prompt_preview", rendered)
        self.assertLessEqual(len(rendered.encode("utf-8")), 200 * 1024)
        self.assertEqual(re.findall(r'https?://(?!www\.w3\.org/2000/svg\b)[^\s"\'>]+', rendered), [])

    def test_cuj_10_live_sse_events_addon_redaction_concurrency_and_telemetry(self) -> None:
        from concurrent.futures import ThreadPoolExecutor

        proj = self._make_project(
            "demo_cuj10_sse",
            """
version: '2.0'
project:
  name: demo-sse-events
profile:
  lifecycle_scope: e2e
  pdlc_depth: standard
  org_mode: small_team
  language: en
  addons: [board, events]
board:
  enabled: true
  execution_driver: ide_pickup
  dnd_execution_policy: pickup_modal
  sse_poll_ms: 80
telemetry:
  local_enabled: true
  remote_enabled: false
""",
        )
        db_path = str(proj / ".ngpowers" / "state.db")
        with StateDB(db_path) as db:
            db.create_item(task_id="RACE-1", item_type="task", title="Concurrent move", status="in_progress")
            db.conn.execute(
                "INSERT INTO error_groups (group_id, service_id, strict_fp, severity, status, title, occurrence_count, updated_at) "
                "VALUES ('ERR-1', 'orders-api', 'fp-orders-502', 'error', 'NEW', '502 upstream', 12, datetime('now'));"
            )
            db.conn.execute(
                "INSERT INTO agent_proposals (proposal_id, target_type, target_id, recommended_action, status, created_at) "
                "VALUES ('PROP-1', 'error_group', 'ERR-1', 'add_retry_backoff', 'PENDING', datetime('now'));"
            )
            db.conn.commit()

        srv, t, _url, tok = self._start_server(proj)
        port = srv.server_address[1]
        hdrs = {"X-NGP-Token": tok}
        fake_secret = "sk-testsecret1234567890abcdef"
        sse_connected = threading.Event()
        sse_done = threading.Event()
        sse_seen: list[dict] = []

        def _sse_reader() -> None:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                conn.request("GET", f"/api/events?token={tok}")
                resp = conn.getresponse()
                while not sse_done.is_set():
                    line = resp.readline()
                    if not line:
                        break
                    txt = line.decode("utf-8", errors="replace").strip()
                    if txt.startswith("data: "):
                        try:
                            payload = json.loads(txt[6:])
                            sse_seen.append(payload)
                            sse_connected.set()
                            if any(tk["task_id"] != "RACE-1" for tk in payload.get("tasks") or []):
                                sse_done.set()
                        except ValueError:
                            pass
            except Exception:
                pass
            finally:
                conn.close()

        sse_thread = threading.Thread(target=_sse_reader, daemon=True)
        sse_thread.start()
        try:
            # Wait deterministically for initial SSE snapshot before creating a task with a fake secret
            self.assertTrue(sse_connected.wait(timeout=3.0), "SSE stream did not send initial snapshot")
            c, _, raw = _http_req(
                port,
                "POST",
                "/api/items",
                headers=hdrs,
                body={"kind": "task", "title": "Fix webhook", "description": f"Token leak test {fake_secret}"},
            )
            self.assertEqual(c, 201, raw)
            new_tid = json.loads(raw)["item"]["task_id"]
            self.assertTrue(sse_done.wait(timeout=3.5), f"SSE did not deliver update (seen={len(sse_seen)})")
            last_ev = sse_seen[-1]
            self.assertEqual(last_ev["events_summary"]["group_count"], 1)
            self.assertEqual(last_ev["events_summary"]["pending_proposals"], 1)

            # Prompt preview and command brief redact secret
            c, _, raw = _http_req(
                port,
                "POST",
                "/api/prompt-preview",
                headers=hdrs,
                body={"task_id": new_tid, "language": "en"},
            )
            self.assertEqual(c, 200, raw)
            self.assertNotIn(fake_secret, raw.decode("utf-8"))

            c, _, raw = _http_req(
                port,
                "POST",
                "/api/commands",
                headers=hdrs,
                body={"command_type": "po_refine", "task_id": new_tid, "args": {"note": f"Check {fake_secret}"}},
            )
            self.assertEqual(c, 202, raw)
            cmd_id = json.loads(raw)["cmd_id"]
            c, _, raw = _http_req(port, "GET", f"/api/commands/{cmd_id}/logs?offset=0", headers=hdrs)
            self.assertEqual(c, 200, raw)
            self.assertNotIn(fake_secret, raw.decode("utf-8"))

            # 5x concurrent optimistic-lock move race -> strictly [200, 409, 409, 409, 409]
            def _race(_i: int) -> int:
                return _http_req(
                    port,
                    "POST",
                    "/api/tasks/RACE-1/move",
                    headers=hdrs,
                    body={"to_status": "in_review", "expected_version": 1},
                )[0]

            with ThreadPoolExecutor(max_workers=5) as pool:
                codes = sorted(pool.map(_race, range(5)))
            self.assertEqual(codes, [200, 409, 409, 409, 409], codes)

            # Local zero-PII telemetry captures invalid workflow transition when enabled
            with mock.patch.dict(os.environ, {"NGPOWERS_TELEMETRY_DISABLED": "0", "NGPOWERS_LOCAL_TELEMETRY": "1"}):
                c, _, raw = _http_req(
                    port,
                    "POST",
                    f"/api/tasks/{new_tid}/move",
                    headers=hdrs,
                    body={"to_status": "in_review"},
                )
                self.assertEqual(c, 422, raw)
            tel_path = proj / ".ngpowers" / "telemetry.jsonl"
            self.assertTrue(tel_path.is_file(), "Expected local telemetry.jsonl span")
            tel_txt = tel_path.read_text(encoding="utf-8")
            self.assertIn("board_workflow_transition_invalid", tel_txt)
            self.assertNotIn(fake_secret, tel_txt)
        finally:
            sse_done.set()
            self._stop_server(proj, srv, t)
            sse_thread.join(timeout=2)

    def test_cuj_11_po_refine_board_feedback_sync_and_hypothesis_context_promotion(self) -> None:
        proj = self._make_project(
            "cuj11_po_sync",
            """
version: '2.0'
project:
  name: orders-api
profile:
  lifecycle_scope: e2e
  pdlc_subscope: all
  pdlc_depth: strict
  org_mode: solo
  language: ru
  ides: [antigravity]
  addons: [board]
board:
  enabled: true
  mcp_app: true
  execution_driver: antigravity
  dnd_execution_policy: pickup_modal
  sse_poll_ms: 80
""",
        )
        srv, t, _url, tok = self._start_server(proj)
        port = srv.server_address[1]
        hdrs = {"X-NGP-Token": tok, "Content-Type": "application/json"}
        try:
            # 1. Create a rich hypothesis (BL-*) via HTTP API
            c, _, raw = _http_req(
                port,
                "POST",
                "/api/items",
                headers=hdrs,
                body={
                    "kind": "hypothesis",
                    "title": "Умная пакетная рассылка",
                    "description": "Отправлять дайджесты батчами с rate-limit.\nНе затрагивать OTP-очередь.",
                    "constraints_text": "Без новых платных SaaS",
                    "acceptance_criteria": "0 потерь OTP при всплеске 10k писем",
                },
            )
            self.assertEqual(c, 201, raw)
            bl_id = json.loads(raw)["item"]["item_id"]

            # 2. Promote hypothesis -> TASK-* with allow_experiment=True
            c, _, raw = _http_req(
                port,
                "POST",
                f"/api/hypotheses/{bl_id}/move",
                headers=hdrs,
                body={"to_status": "ready", "allow_experiment": True},
            )
            self.assertEqual(c, 200, raw)
            task_id = json.loads(raw)["task_id"]

            c, _, raw = _http_req(port, "GET", "/api/snapshot", headers={"X-NGP-Token": tok})
            self.assertEqual(c, 200, raw)
            snap = json.loads(raw)
            task_obj = next(x for x in snap["tasks"] if x["task_id"] == task_id)
            self.assertIn("Отправлять дайджесты батчами", task_obj["description"])
            self.assertEqual(task_obj["constraints_text"], "Без новых платных SaaS")
            self.assertEqual(task_obj["acceptance_criteria"], "0 потерь OTP при всплеске 10k писем")
            self.assertTrue(task_obj["spec_path"].endswith("purpose.md"))

            # 3. Dispatch po_refine -> verify inbox brief includes full context + sync protocol
            c, _, raw = _http_req(
                port,
                "POST",
                "/api/commands",
                headers=hdrs,
                body={"command_type": "po_refine", "task_id": task_id},
            )
            self.assertEqual(c, 202, raw)
            disp = json.loads(raw)
            cmd_id = disp["cmd_id"]
            brief_txt = (proj / disp["brief_path"]).read_text(encoding="utf-8")
            self.assertIn("Отправлять дайджесты батчами", brief_txt)
            self.assertIn(f"ngpowers board pickup {cmd_id} --complete --task-status waiting_human", brief_txt)

            # Verify MCP App dispatch path works identically on the promoted task
            mcp_server.apply_mcp_mode("resources", project_root=str(proj), env={"NGPOWERS_IDE": "antigravity"})
            mcp_disp = _get_mcp_tool("board_app_dispatch")("po_refine", task_id=task_id)
            self.assertEqual(mcp_disp["http_status"], 202, mcp_disp)
            mcp_cmd_id = mcp_disp["cmd_id"]

            # 4. Simulate IDE agent pickup lifecycle via real CLI
            cp_start = _run_cli(proj, "board", "pickup", mcp_cmd_id, "--start", "--json", ng_home=self.ng_home)
            self.assertEqual(cp_start.returncode, 0, cp_start.stderr + cp_start.stdout)
            c, _, raw = _http_req(port, "GET", "/api/snapshot", headers={"X-NGP-Token": tok})
            snap_run = json.loads(raw)
            tk_run = next(x for x in snap_run["tasks"] if x["task_id"] == task_id)
            self.assertEqual(tk_run["last_command"]["status"], "RUNNING")

            cp_wait = _run_cli(
                proj,
                "board",
                "pickup",
                mcp_cmd_id,
                "--complete",
                "--task-status",
                "waiting_human",
                "--json",
                ng_home=self.ng_home,
            )
            self.assertEqual(cp_wait.returncode, 0, cp_wait.stderr + cp_wait.stdout)

            c, _, raw = _http_req(port, "GET", "/api/snapshot", headers={"X-NGP-Token": tok})
            snap_wait = json.loads(raw)
            tk_wait = next(x for x in snap_wait["tasks"] if x["task_id"] == task_id)
            self.assertEqual(tk_wait["last_command"]["status"], "SUCCEEDED")
            self.assertEqual(tk_wait["status"], "waiting_human")
            self.assertEqual(tk_wait["column"], "waiting_human")

            with StateDB(str(proj / ".ngpowers" / "state.db")) as db:
                ev_row = db.conn.execute(
                    "SELECT actor_source, to_status FROM task_events WHERE task_id = ? ORDER BY rowid DESC LIMIT 1;",
                    (task_id,),
                ).fetchone()
            self.assertEqual(ev_row, ("cli", "waiting_human"))

            # 5. After human answers in chat, task advances cleanly to done
            ver = tk_wait["version"]
            for target_st in ("planned", "in_progress", "in_review", "completed"):
                c, _, raw = _http_req(
                    port,
                    "POST",
                    f"/api/tasks/{task_id}/move",
                    headers=hdrs,
                    body={"to_status": target_st, "expected_version": ver, "allow_experiment": True},
                )
                self.assertEqual(c, 200, f"{target_st}: {raw}")
                ver = json.loads(raw)["version"]

            c, _, raw = _http_req(port, "GET", "/api/snapshot", headers={"X-NGP-Token": tok})
            tk_done = next(x for x in json.loads(raw)["tasks"] if x["task_id"] == task_id)
            self.assertEqual(tk_done["column"], "done")
            self.assertEqual(tk_done["status"], "completed")
        finally:
            self._stop_server(proj, srv, t)


if __name__ == "__main__":
    unittest.main()

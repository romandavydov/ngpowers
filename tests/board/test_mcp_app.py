#!/usr/bin/env python3
"""Wave 3 tests for NGPOWERS-6: opt-in Antigravity MCP App, triple gate, MCP 2.0 invariants, and offline HTML."""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ngpowers.board.mcp_app import (
    BOARD_APP_ENTRYPOINT_TOOL,
    BOARD_APP_MAX_BYTES,
    BOARD_APP_MIME,
    BOARD_APP_ONLY_TOOLS,
    BOARD_APP_URI,
    render_mcp_app_html,
    should_mount_board_mcp_app,
)
from ngpowers.core.acp_gate import revoke_kill_switch
from ngpowers.core.state_db import StateDB
from ngpowers.mcp import server as mcp_server


def _get_tool_fn(name: str):
    tool_mgr = getattr(mcp_server.mcp, "_tool_manager", None)
    if tool_mgr is not None and isinstance(getattr(tool_mgr, "_tools", None), dict):
        return tool_mgr._tools[name].fn
    return mcp_server.mcp._registered_tools[name]


def _get_tool_meta(name: str):
    tool_mgr = getattr(mcp_server.mcp, "_tool_manager", None)
    if tool_mgr is not None and isinstance(getattr(tool_mgr, "_tools", None), dict):
        return tool_mgr._tools[name].meta or {}
    return (mcp_server.mcp._registered_tool_meta.get(name) or {}).get("meta") or {}


def _get_resource_info(uri: str):
    res_mgr = getattr(mcp_server.mcp, "_resource_manager", None)
    if res_mgr is not None and isinstance(getattr(res_mgr, "_resources", None), dict):
        r = res_mgr._resources[uri]
        return r.mime_type, (r.meta or {})
    info = mcp_server.mcp._registered_resource_meta.get(uri) or {}
    return info.get("mime_type"), (info.get("meta") or {})


class TestBoardMcpApp(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_board_mcp_"))
        self.proj = self.tmp / "proj"
        (self.proj / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (self.proj / "docs" / "active" / "NGP-1").mkdir(parents=True, exist_ok=True)
        (self.proj / "docs" / "active" / "NGP-1" / "spec.md").write_text("# Demo Spec\nOK\n", encoding="utf-8")
        self.db_path = str(self.proj / ".ngpowers" / "state.db")

    def tearDown(self) -> None:
        mcp_server.apply_mcp_mode("off")
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write_cfg(self, content: str) -> None:
        (self.proj / ".ngpowers" / "config.yml").write_text(content.strip() + "\n", encoding="utf-8")

    def test_scn01_triple_gate_and_mcp_2_0_preservation(self) -> None:
        # Case A: board.enabled=false (addons: []), NGPOWERS_IDE=antigravity -> blocked
        self._write_cfg(
            """
version: '2.0'
profile:
  lifecycle_scope: pdlc
  ides: [antigravity]
  addons: []
board:
  enabled: false
  mcp_app: true
"""
        )
        self.assertFalse(should_mount_board_mcp_app(str(self.proj), env={"NGPOWERS_IDE": "antigravity"}))
        self.assertEqual(
            mcp_server.apply_mcp_mode("off", project_root=str(self.proj), env={"NGPOWERS_IDE": "antigravity"}),
            {"mode": "off", "tools": [], "resources": []},
        )
        res_a = mcp_server.apply_mcp_mode("resources", project_root=str(self.proj), env={"NGPOWERS_IDE": "antigravity"})
        self.assertEqual(res_a["tools"], [])
        self.assertEqual(len(res_a["resources"]), 5)
        br_a = mcp_server.apply_mcp_mode("bridge", project_root=str(self.proj), env={"NGPOWERS_IDE": "antigravity"})
        self.assertEqual(br_a["tools"], ["ngpowers_cli"])

        # Case B: board.enabled=true, mcp_app=false -> blocked
        self._write_cfg(
            """
version: '2.0'
profile:
  lifecycle_scope: pdlc
  ides: [antigravity]
  addons: [board]
board:
  enabled: true
  mcp_app: false
"""
        )
        self.assertFalse(should_mount_board_mcp_app(str(self.proj), env={"NGPOWERS_IDE": "antigravity"}))
        res_b = mcp_server.apply_mcp_mode("resources", project_root=str(self.proj), env={"NGPOWERS_IDE": "antigravity"})
        self.assertEqual(res_b["tools"], [])

        # Case C: board.enabled=true, mcp_app=true, NGPOWERS_IDE=cursor -> blocked (0 extra tools for Cursor)
        self._write_cfg(
            """
version: '2.0'
profile:
  lifecycle_scope: pdlc
  ides: [antigravity, cursor]
  addons: [board]
board:
  enabled: true
  mcp_app: true
"""
        )
        self.assertFalse(should_mount_board_mcp_app(str(self.proj), env={"NGPOWERS_IDE": "cursor"}))
        self.assertFalse(should_mount_board_mcp_app(str(self.proj), env={}))
        res_c = mcp_server.apply_mcp_mode("bridge", project_root=str(self.proj), env={"NGPOWERS_IDE": "cursor"})
        self.assertEqual(res_c["tools"], ["ngpowers_cli"])
        self.assertNotIn(BOARD_APP_URI, res_c["resources"])

        # Case D: all 3 gates satisfied (NGPOWERS_IDE=antigravity) -> mounted cleanly
        self.assertTrue(should_mount_board_mcp_app(str(self.proj), env={"NGPOWERS_IDE": "antigravity"}))
        res_d = mcp_server.apply_mcp_mode("resources", project_root=str(self.proj), env={"NGPOWERS_IDE": "antigravity"})
        self.assertIn(BOARD_APP_URI, res_d["resources"])
        self.assertIn(BOARD_APP_ENTRYPOINT_TOOL, res_d["tools"])
        for tname in BOARD_APP_ONLY_TOOLS:
            self.assertIn(tname, res_d["tools"])
            self.assertEqual(_get_tool_meta(tname)["ui"]["visibility"], ["app"])

        mime, r_meta = _get_resource_info(BOARD_APP_URI)
        self.assertEqual(mime, BOARD_APP_MIME)
        self.assertEqual(r_meta, {"ui": {"prefersBorder": False}})

        entry_meta = _get_tool_meta(BOARD_APP_ENTRYPOINT_TOOL)
        self.assertEqual(entry_meta["ui"]["resourceUri"], BOARD_APP_URI)
        eps = entry_meta["com.google.antigravity/ui"]["entrypoints"]
        ep_types = {e["type"]: e for e in eps}
        self.assertIn("aux_pane", ep_types)
        self.assertTrue(ep_types["aux_pane"]["hideFloatingComposer"])
        self.assertIn("global", ep_types)

        # bridge mode preserves ngpowers_cli alongside the MCP App
        br_d = mcp_server.apply_mcp_mode("bridge", project_root=str(self.proj), env={"NGPOWERS_IDE": "antigravity"})
        self.assertIn("ngpowers_cli", br_d["tools"])
        self.assertIn(BOARD_APP_ENTRYPOINT_TOOL, br_d["tools"])

        # Case E: NGPOWERS_IDE unset and profile.ides == ["antigravity"] -> allowed
        self._write_cfg(
            """
version: '2.0'
profile:
  lifecycle_scope: pdlc
  ides: [antigravity]
  addons: [board]
board:
  enabled: true
  mcp_app: true
"""
        )
        self.assertTrue(should_mount_board_mcp_app(str(self.proj), env={}))

    def test_mcp_app_tools_security_and_empty_entrypoint_launch(self) -> None:
        self._write_cfg(
            """
version: '2.0'
project:
  name: demo-board
profile:
  lifecycle_scope: pdlc
  pdlc_depth: standard
  org_mode: solo
  language: ru
  ides: [antigravity]
  addons: [board]
board:
  enabled: true
  mcp_app: true
  execution_driver: ide_pickup
"""
        )
        with StateDB(self.db_path) as db:
            db.create_item(task_id="NGP-1", item_type="task", title="MCP App task", status="waiting_human")
            prm = db.create_human_prompt("NGP-1", prompt_kind="question_set", payload={"title": "Approve?"})

        mcp_server.apply_mcp_mode("resources", project_root=str(self.proj), env={"NGPOWERS_IDE": "antigravity"})

        # Entrypoint called with empty args {} returns compact summary (no raw tasks array leaked to LLM)
        opened = _get_tool_fn(BOARD_APP_ENTRYPOINT_TOOL)()
        self.assertEqual(opened["view"], "kanban")
        self.assertEqual(opened["project_name"], "demo-board")
        self.assertNotIn("tasks", opened)
        self.assertEqual(opened["summary"]["total_tasks"], 1)
        self.assertEqual(opened["summary"]["pending_prompts"], 1)
        import json as _json
        self.assertLessEqual(len(_json.dumps(opened)), 2048)

        snap = _get_tool_fn("board_app_snapshot")()
        self.assertEqual(snap["snapshot"]["tasks"][0]["task_id"], "NGP-1")

        # Answer prompt -> 200, second call -> 409
        ans1 = _get_tool_fn("board_app_answer_prompt")(prm["prompt_id"], decision="approve", comment="ok")
        self.assertEqual(ans1["http_status"], 200)
        ans2 = _get_tool_fn("board_app_answer_prompt")(prm["prompt_id"], decision="rework")
        self.assertEqual(ans2["http_status"], 409)
        self.assertEqual(ans2["error"], "ALREADY_ANSWERED")

        # Move task through valid FSM (waiting_human -> in_review -> completed)
        moved_rev = _get_tool_fn("board_app_move")("NGP-1", "in_review", expected_version=1)
        self.assertEqual(moved_rev["http_status"], 200, moved_rev)
        moved = _get_tool_fn("board_app_move")("NGP-1", "completed", expected_version=2)
        self.assertEqual(moved["http_status"], 200, moved)
        self.assertEqual(moved["to_status"], "completed")

        # Artifact read allowlist vs traversal
        art_ok = _get_tool_fn("board_app_artifact")("docs/active/NGP-1/spec.md")
        self.assertEqual(art_ok["http_status"], 200)
        self.assertIn("Demo Spec", art_ok["content"])
        art_bad = _get_tool_fn("board_app_artifact")("../../etc/passwd")
        self.assertEqual(art_bad["http_status"], 403)

        # Create task & hypothesis + prompt preview directly via MCP App
        cr_t = _get_tool_fn("board_app_create")(kind="task", title="MCP created task", description="Details here")
        self.assertEqual(cr_t["http_status"], 201, cr_t)
        cr_h = _get_tool_fn("board_app_create")(kind="hypothesis", title="MCP hypothesis", description="Idea details")
        self.assertEqual(cr_h["http_status"], 201, cr_h)
        bl_id = cr_h["item"]["item_id"]

        pv = _get_tool_fn("board_app_prompt_preview")(backlog_item_id=bl_id, kind="hypothesis", title="MCP hypothesis", description="Idea details", language="ru")
        self.assertEqual(pv["http_status"], 200, pv)
        self.assertIn("MCP hypothesis", pv["prompt"])

        # Dispatch po_refine on a hypothesis (BL-*) directly via MCP App
        po_bl = _get_tool_fn("board_app_dispatch")("po_refine", task_id=bl_id, note="Refine MCP hypothesis")
        self.assertEqual(po_bl["http_status"], 202, po_bl)
        self.assertEqual(po_bl["command"]["command_type"], "po_refine")
        self.assertEqual(po_bl["command"]["task_id"], bl_id)

        # Promote BL-* via board_app_move (POL_PROD_001 -> allow_experiment=True -> ready)
        mv_pol = _get_tool_fn("board_app_move")(bl_id, "ready")
        self.assertEqual(mv_pol["http_status"], 422, mv_pol)
        self.assertEqual(mv_pol["error"], "POL_PROD_001")
        mv_ok = _get_tool_fn("board_app_move")(bl_id, "ready", allow_experiment=True)
        self.assertEqual(mv_ok["http_status"], 200, mv_ok)
        self.assertEqual(mv_ok["column"], "ready")

        # Dispatch whitelist and kill-switch
        disp_bad = _get_tool_fn("board_app_dispatch")("shell_exec", task_id="NGP-1")
        self.assertEqual(disp_bad["http_status"], 400)

        # Dispatch supports cmd_id (stop_run) and promote/allow_experiment (approve_promote)
        with StateDB(self.db_path) as db:
            db.create_item(task_id="NGP-99", item_type="task", title="Proposal", status="proposed")
            queued = db.enqueue_board_command("po_refine", task_id="NGP-99", driver="ide_pickup")
        stopped = _get_tool_fn("board_app_dispatch")("stop_run", cmd_id=queued["cmd_id"])
        self.assertEqual(stopped["http_status"], 200, stopped)
        self.assertEqual(stopped["command"]["status"], "CANCELLED")
        approved = _get_tool_fn("board_app_dispatch")(
            "approve_promote",
            task_id="NGP-99",
            promote=True,
            allow_experiment=True,
        )
        self.assertEqual(approved["http_status"], 202, approved)
        self.assertTrue(approved["command"]["args"]["promote"])
        self.assertTrue(approved["command"]["args"]["allow_experiment"])

        revoke_kill_switch(scope="global", reason="halt", project_root=str(self.proj), db_path=self.db_path)
        disp_ks = _get_tool_fn("board_app_dispatch")("run_full_cycle", task_id="NGP-1", mode="guided")
        self.assertEqual(disp_ks["http_status"], 423)

    def test_scn02_single_file_html_offline_and_antigravity_bridge(self) -> None:
        html = render_mcp_app_html(str(ROOT))
        raw = html.encode("utf-8")
        self.assertLessEqual(len(raw), BOARD_APP_MAX_BYTES)
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)
        self.assertNotIn("/*{{NGP_BRAND_CSS}}*/", html)
        self.assertIn(".ngp", html)
        self.assertIn("ui/initialize", html)
        self.assertIn("ui/notifications/initialized", html)
        self.assertIn("ui/notifications/tool-result", html)
        self.assertIn("ui/notifications/host-context-changed", html)
        self.assertIn("com.google.antigravity/toggle-aux-pane", html)
        self.assertIn("fileView", html)
        self.assertIn("com.google.antigravity/message", html)
        self.assertIn('"new"', html)
        self.assertIn("hostCapabilities.message", html)
        self.assertIn("-32601", html)
        self.assertIn("board_app_artifact", html)
        self.assertIn("Канбан", html)
        self.assertIn("Kanban", html)
        self.assertIn("userLangChosen", html)
        self.assertIn("answers_json", html)
        self.assertIn("POL_PROD_001", html)
        self.assertIn("allow_experiment", html)
        self.assertIn("pickup_cli", html)
        self.assertIn("constraints_text", html)
        self.assertIn("acceptance_criteria", html)
        self.assertIn("return refreshBoard();", html)
        self.assertIn("FALLBACK_WF_TRANS", html)
        self.assertIn("sendItemToChat", html)
        self.assertIn("dr-po", html)
        self.assertIn("dr-ready", html)
        self.assertIn("dr-verify", html)
        self.assertIn("dr-cancel", html)
        self.assertIn("dr-archive", html)
        self.assertIn("bl-send-po", html)
        self.assertIn("appendBoardSyncFooter", html)
        self.assertIn("--task-status waiting_human", html)
        self.assertIn("pickupBlNode", html)
        self.assertIn("sendToChatPrompt", html)
        self.assertIn("isError", html)
        # Ensure switching cards and sending pickup command clear stale pickup/POL state
        self.assertGreaterEqual(html.count('state.lastPickupCli = "";'), 5)

        node_bin = shutil.which("node")
        if node_bin:
            import re as _re
            import subprocess as _sp
            m = _re.search(r"<script[^>]*>([\s\S]*?)</script>", html)
            self.assertIsNotNone(m, "Embedded <script> not found in mcp_app.html")
            js_file = self.tmp / "mcp_app_check.js"
            js_file.write_text(m.group(1), encoding="utf-8")
            proc = _sp.run([node_bin, "--check", str(js_file)], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, f"node --check failed on mcp_app.html: {proc.stderr}")

    def test_installer_keeps_antigravity_mcp_config_when_mcp_mode_off_and_board_mcp_app_on(self) -> None:
        import json as _json
        from ngpowers.cli.installer import install_ngpowers

        proj_on = self.tmp / "inst_on"
        proj_on.mkdir()
        install_ngpowers(
            str(proj_on),
            selected_envs=["antigravity"],
            install_cli=False,
            preset="pdlc-standard",
            board_toggle="on",
            board_mcp_app="on",
            mcp_mode="off",
            quiet=True,
        )
        cfg_path = proj_on / ".agents" / "plugins" / "ngpowers-mcp" / "mcp_config.json"
        self.assertTrue(cfg_path.is_file(), "mcp_config.json must be preserved when board.mcp_app=true")
        data = _json.loads(cfg_path.read_text(encoding="utf-8"))
        srv_entry = data["mcpServers"]["ngpowers-triage"]
        self.assertEqual(srv_entry["env"]["NGPOWERS_MCP_MODE"], "off")
        self.assertEqual(srv_entry["env"]["NGPOWERS_IDE"], "antigravity")
        self.assertIn("--mode", srv_entry["args"])
        self.assertEqual(srv_entry["args"][srv_entry["args"].index("--mode") + 1], "off")

        proj_off = self.tmp / "inst_off"
        proj_off.mkdir()
        install_ngpowers(
            str(proj_off),
            selected_envs=["antigravity"],
            install_cli=False,
            preset="pdlc-standard",
            board_toggle="on",
            board_mcp_app="off",
            mcp_mode="off",
            quiet=True,
        )
        self.assertFalse((proj_off / ".agents" / "plugins" / "ngpowers-mcp" / "mcp_config.json").exists())


if __name__ == "__main__":
    unittest.main()

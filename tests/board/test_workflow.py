#!/usr/bin/env python3
"""Preset-aware Kanban workflow FSM matrix tests across all 10 framework presets + Hypothesis DnD."""

from __future__ import annotations

import http.client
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

from ngpowers.board.server import clear_api_extensions, create_board_server, remove_board_runtime
from ngpowers.board.snapshot import COLUMN_DEFS, build_ui_capabilities, status_to_column
from ngpowers.board.workflow import (
    ALL_COLUMNS,
    build_workflow_policy,
    status_to_column_id,
    validate_hypothesis_transition,
    validate_task_transition,
)
from ngpowers.cli.profile_manager import PRESETS
from ngpowers.core.state_db import StateDB
from ngpowers.core.state_db_events import VALID_TASK_STATUSES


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


class TestBoardWorkflowMatrix(unittest.TestCase):
    def setUp(self) -> None:
        clear_api_extensions()
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_board_wf_"))
        self.env_patch = mock.patch.dict(os.environ, {"NGPOWERS_TELEMETRY_DISABLED": "1"})
        self.env_patch.start()

    def tearDown(self) -> None:
        clear_api_extensions()
        self.env_patch.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _make_preset_proj(self, preset_name: str, preset_cfg: dict) -> Path:
        proj = self.tmp / preset_name
        (proj / ".ngpowers").mkdir(parents=True, exist_ok=True)
        lines = [
            "version: '2.0'",
            f"project:\n  name: demo-{preset_name}",
            "profile:",
            f"  lifecycle_scope: {preset_cfg.get('lifecycle_scope', 'pdlc')}",
            f"  pdlc_subscope: {preset_cfg.get('pdlc_subscope', 'all')}",
            f"  pdlc_depth: {preset_cfg.get('pdlc_depth', 'standard')}",
            f"  org_mode: {preset_cfg.get('org_mode', 'small_team')}",
            "  addons: [board]",
            "board:",
            "  enabled: true",
            "  execution_driver: ide_pickup",
            "  dnd_execution_policy: pickup_modal",
        ]
        (proj / ".ngpowers" / "config.yml").write_text("\n".join(lines) + "\n", encoding="utf-8")
        return proj

    def test_all_statuses_map_consistently_across_snapshot_and_workflow(self) -> None:
        valid_col_ids = {c["id"] for c in COLUMN_DEFS}
        self.assertEqual(valid_col_ids, set(ALL_COLUMNS))
        for st in VALID_TASK_STATUSES:
            c1 = status_to_column(st)
            c2 = status_to_column_id(st)
            self.assertIn(c1, valid_col_ids, f"status '{st}' mapped to unknown column '{c1}'")
            self.assertEqual(c1, c2, f"Column mismatch for '{st}': snapshot={c1} vs workflow={c2}")

    def test_all_10_presets_workflow_policy_and_guards(self) -> None:
        self.assertEqual(len(PRESETS), 10, f"Expected 10 presets, got {list(PRESETS)}")
        for name, pcfg in PRESETS.items():
            with self.subTest(preset=name):
                proj = self._make_preset_proj(name, pcfg)
                caps = build_ui_capabilities(str(proj))
                wf = caps["workflow"]
                vis = set(wf["visible_columns"])
                self.assertTrue(vis.issubset(set(ALL_COLUMNS)))

                # Every target column in task_transitions must be either visible or 'cancelled',
                # and manual moves INTO waiting_human are NEVER allowed (agent/FlowEngine-only)
                for from_col, targets in wf["task_transitions"].items():
                    self.assertIn(from_col, vis)
                    self.assertNotIn("waiting_human", targets, f"{name}: manual move {from_col}->waiting_human must be blocked")
                    for tgt in targets:
                        self.assertTrue(tgt == "cancelled" or tgt in vis, f"{name}: {from_col}->{tgt} not visible")

                # Illegal jumps + manual moves INTO waiting_human ALWAYS blocked across every preset
                for bad_from, bad_to in (
                    ("proposed", "in_review"),
                    ("proposed", "in_progress"),
                    ("proposed", "completed"),
                    ("proposed", "waiting_human"),
                    ("planned", "in_review"),
                    ("planned", "completed"),
                    ("planned", "waiting_human"),
                    ("in_progress", "waiting_human"),
                    ("in_review", "waiting_human"),
                    ("completed", "waiting_human"),
                ):
                    ok, reason, _allowed = validate_task_transition(bad_from, bad_to, caps)
                    self.assertFalse(ok, f"{name}: {bad_from}->{bad_to} should be blocked")
                    self.assertIn(reason, ("INVALID_WORKFLOW_TRANSITION", "COLUMN_NOT_IN_PROFILE"))

                # Cancelled always allowed from every non-done visible column
                for src_st in ("proposed", "planned", "in_progress", "waiting_human", "in_review"):
                    if status_to_column_id(src_st) in vis:
                        self.assertTrue(validate_task_transition(src_st, "cancelled", caps)[0], f"{name}: {src_st}->cancelled")

                # in_progress -> done allowed ONLY in pdlc-lite
                ok_ip_done, _r, _a = validate_task_transition("in_progress", "completed", caps)
                if name == "pdlc-lite":
                    self.assertTrue(ok_ip_done, "pdlc-lite must allow in_progress -> completed")
                    self.assertTrue(wf["allow_direct_done_from_in_progress"])
                else:
                    self.assertFalse(ok_ip_done, f"{name} must block direct in_progress -> completed")
                    self.assertFalse(wf["allow_direct_done_from_in_progress"])

                # pdlc-discovery forbids execution/verify/done columns
                if pcfg.get("pdlc_subscope") == "discovery":
                    self.assertEqual(vis, {"discovery", "ready", "waiting_human"})
                    ok_exec, r_exec, _ = validate_task_transition("planned", "in_progress", caps)
                    self.assertFalse(ok_exec)
                    self.assertEqual(r_exec, "COLUMN_NOT_IN_PROFILE")

                # pdlc-delivery and pslc-* forbid discovery column & hypothesis transitions
                if name == "pdlc-delivery" or str(pcfg.get("lifecycle_scope")) == "pslc":
                    self.assertNotIn("discovery", vis)
                    self.assertFalse(caps["has_discovery"])
                    ok_back, r_back, _ = validate_task_transition("planned", "proposed", caps)
                    self.assertFalse(ok_back)
                    self.assertEqual(r_back, "COLUMN_NOT_IN_PROFILE")
                    ok_hyp, r_hyp, _ = validate_hypothesis_transition("proposed", "ready", caps)
                    self.assertFalse(ok_hyp)
                    self.assertEqual(r_hyp, "DISCOVERY_DISABLED")

                # Cancelled always allowed from discovery/ready (where visible)
                if "discovery" in vis:
                    self.assertTrue(validate_task_transition("proposed", "cancelled", caps)[0])
                if "ready" in vis:
                    self.assertTrue(validate_task_transition("planned", "cancelled", caps)[0])

    def test_http_hypothesis_dnd_and_workflow_errors(self) -> None:
        proj = self._make_preset_proj("e2e-strict", PRESETS["e2e-strict"])
        db_path = str(proj / ".ngpowers" / "state.db")
        with StateDB(db_path) as db:
            db.create_item(task_id="T-DISC", item_type="task", title="Idea task", status="proposed")
            db.create_item(task_id="T-IP", item_type="task", title="Active task", status="in_progress")
            db.create_item(task_id="OLD-W1", item_type="task", title="Old wave 1 task", status="planned", wave=1)
            db.conn.execute("UPDATE tasks SET updated_at = datetime('now', '-5 days') WHERE task_id = 'OLD-W1';")
            db.conn.commit()
            db.create_item(task_id="NEW-NO-WAVE", item_type="task", title="Fresh task without wave", status="planned")

        srv, _url, tok = create_board_server(str(proj), port=0, write_runtime=False)
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        port = srv.server_address[1]
        hdrs = {"X-NGP-Token": tok}
        try:
            # Fresh task with wave=NULL must sort ABOVE older task with wave=1
            c_sn, _, r_sn = _http_req(port, "GET", "/api/snapshot", headers=hdrs)
            self.assertEqual(c_sn, 200, r_sn)
            sn_ids = [t["task_id"] for t in json.loads(r_sn)["tasks"]]
            self.assertLess(sn_ids.index("NEW-NO-WAVE"), sn_ids.index("OLD-W1"), sn_ids)

            # Task discovery -> verify blocked 422
            c, _, r = _http_req(port, "POST", "/api/tasks/T-DISC/move", headers=hdrs, body={"to_status": "verify"})
            self.assertEqual(c, 422, r)
            body = json.loads(r)
            self.assertEqual(body["error"], "INVALID_WORKFLOW_TRANSITION")
            self.assertEqual(body["allowed_targets"], ["ready", "cancelled"])

            # Task in_progress -> done blocked in e2e-strict
            c, _, r = _http_req(port, "POST", "/api/tasks/T-IP/move", headers=hdrs, body={"to_status": "done"})
            self.assertEqual(c, 422, r)
            self.assertEqual(json.loads(r)["error"], "INVALID_WORKFLOW_TRANSITION")

            # Create hypothesis 1 (test discovery->verify 422, POL-PROD-001 422, allow_experiment 200 -> Ready)
            c, _, r = _http_req(
                port,
                "POST",
                "/api/items",
                headers=hdrs,
                body={"kind": "hypothesis", "title": "Smart checkout"},
            )
            self.assertEqual(c, 201, r)
            bl1 = json.loads(r)["item"]["item_id"]

            c, _, r = _http_req(port, "POST", f"/api/hypotheses/{bl1}/move", headers=hdrs, body={"to_status": "verify"})
            self.assertEqual(c, 422, r)
            self.assertEqual(json.loads(r)["error"], "INVALID_WORKFLOW_TRANSITION")

            c, _, r = _http_req(port, "POST", f"/api/hypotheses/{bl1}/move", headers=hdrs, body={"to_status": "ready"})
            self.assertEqual(c, 422, r)
            self.assertEqual(json.loads(r)["error"], "POL_PROD_001")

            c, _, r = _http_req(
                port,
                "POST",
                f"/api/hypotheses/{bl1}/move",
                headers=hdrs,
                body={"to_status": "ready", "allow_experiment": True},
            )
            self.assertEqual(c, 200, r)
            mv = json.loads(r)
            self.assertEqual(mv["column"], "ready")
            self.assertEqual(mv["to_status"], "planned")
            self.assertTrue(mv["task_id"])

            # Create hypothesis 2 (test discovery->cancelled -> rejected)
            c, _, r = _http_req(
                port,
                "POST",
                "/api/items",
                headers=hdrs,
                body={"kind": "hypothesis", "title": "Drop me"},
            )
            self.assertEqual(c, 201, r)
            bl2 = json.loads(r)["item"]["item_id"]
            c, _, r = _http_req(
                port,
                "POST",
                f"/api/hypotheses/{bl2}/move",
                headers=hdrs,
                body={"to_status": "cancelled"},
            )
            self.assertEqual(c, 200, r)
            self.assertEqual(json.loads(r)["to_status"], "rejected")

            # Moving already-rejected hypothesis fails 422
            c, _, r = _http_req(
                port,
                "POST",
                f"/api/hypotheses/{bl2}/move",
                headers=hdrs,
                body={"to_status": "ready", "allow_experiment": True},
            )
            self.assertEqual(c, 422, r)
            self.assertEqual(json.loads(r)["reason"], "HYPOTHESIS_CLOSED")
        finally:
            srv.stop_event.set()
            srv.shutdown()
            srv.server_close()
            th.join(timeout=3)
            remove_board_runtime(str(proj))

    def test_pdlc_lite_allows_direct_done_and_advisory_hypothesis_promote(self) -> None:
        proj = self._make_preset_proj("pdlc-lite", PRESETS["pdlc-lite"])
        db_path = str(proj / ".ngpowers" / "state.db")
        with StateDB(db_path) as db:
            db.create_item(task_id="LITE-1", item_type="task", title="Quick tweak", status="in_progress")

        srv, _url, tok = create_board_server(str(proj), port=0, write_runtime=False)
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        port = srv.server_address[1]
        hdrs = {"X-NGP-Token": tok}
        try:
            # in_progress -> done directly OK in pdlc-lite
            c, _, r = _http_req(port, "POST", "/api/tasks/LITE-1/move", headers=hdrs, body={"to_status": "done"})
            self.assertEqual(c, 200, r)
            self.assertEqual(json.loads(r)["to_status"], "completed")

            # Unvalidated hypothesis promotes to Ready WITHOUT allow_experiment in pdlc-lite
            c, _, r = _http_req(
                port,
                "POST",
                "/api/items",
                headers=hdrs,
                body={"kind": "hypothesis", "title": "Lite idea"},
            )
            self.assertEqual(c, 201, r)
            bl = json.loads(r)["item"]["item_id"]
            c, _, r = _http_req(port, "POST", f"/api/hypotheses/{bl}/move", headers=hdrs, body={"to_status": "ready"})
            self.assertEqual(c, 200, r)
            self.assertEqual(json.loads(r)["column"], "ready")
        finally:
            srv.stop_event.set()
            srv.shutdown()
            srv.server_close()
            th.join(timeout=3)
            remove_board_runtime(str(proj))


if __name__ == "__main__":
    unittest.main()

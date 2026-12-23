#!/usr/bin/env python3
"""Edge-case, negative-branch, security, telemetry, and static frontend unit tests for NGPowers Board."""

from __future__ import annotations

import http.client
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ngpowers.board import cli as board_cli
from ngpowers.board.drivers import BuiltinLlmDriver, CliRunnerDriver, wait_for_command_worker
from ngpowers.board.mcp_app import render_mcp_app_html
from ngpowers.board.mutations import (
    bulk_transition_board_tasks,
    move_board_hypothesis,
    move_board_task,
    read_board_artifact,
)
from ngpowers.board.prompts import answer_and_sync
from ngpowers.board.runner import _build_epic_dag_context, dispatch_board_command
from ngpowers.board.server import (
    clear_api_extensions,
    create_board_server,
    ensure_board_running,
    is_board_running,
    remove_board_runtime,
    stop_board_server,
    write_board_runtime,
)
from ngpowers.board.snapshot import verify_brand_css_integrity
from ngpowers.board.telemetry import emit_board_event
from ngpowers.core.state_db import PromptAlreadyAnsweredError, StateDB


def _http_raw(
    port: int,
    method: str,
    path: str,
    *,
    headers: dict | None = None,
    raw_body: bytes | None = None,
) -> tuple[int, dict, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(method, path, body=raw_body, headers=dict(headers or {}))
        resp = conn.getresponse()
        return resp.status, dict(resp.getheaders()), resp.read()
    finally:
        conn.close()


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _extract_js_object_keys(src: str, marker: str) -> tuple[list[str], list[str]]:
    """Extract string keys (raw list including duplicates) for a JS object starting at marker."""
    idx = src.find(marker)
    if idx < 0:
        raise AssertionError(f"Marker not found: {marker}")
    brace_start = src.find("{", idx)
    if brace_start < 0:
        raise AssertionError(f"Opening brace not found after: {marker}")
    depth = 0
    in_str = ""
    escaped = False
    end = -1
    for i in range(brace_start, len(src)):
        ch = src[i]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_str:
                in_str = ""
            continue
        if ch in ('"', "'"):
            in_str = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end = i
                break
    if end < 0:
        raise AssertionError(f"Closing brace not found for: {marker}")
    block = src[brace_start + 1 : end]
    # Match quoted keys ("foo.bar": ...) or bare identifier keys (foo_bar: ...) at line start
    raw_keys = re.findall(r'^\s*(?:"([^"]+)"|\'([^\']+)\'|([A-Za-z_][A-Za-z0-9_]*))\s*:', block, re.MULTILINE)
    keys = [a or b or c for a, b, c in raw_keys]
    seen: set[str] = set()
    dups: list[str] = []
    for k in keys:
        if k in seen:
            dups.append(k)
        seen.add(k)
    return keys, dups


class TestBoardEdgeCases(unittest.TestCase):
    def setUp(self) -> None:
        clear_api_extensions()
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_board_edge_"))
        self.proj = self.tmp / "proj"
        (self.proj / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (self.proj / "docs" / "active" / "T-1").mkdir(parents=True, exist_ok=True)
        self.db_path = str(self.proj / ".ngpowers" / "state.db")
        self._write_cfg(
            """
version: '2.0'
project:
  name: demo-edge
profile:
  lifecycle_scope: pdlc
  pdlc_subscope: all
  pdlc_depth: standard
  org_mode: solo
  language: en
  addons: [board]
board:
  enabled: true
  port: 27420
  sse_poll_ms: 80
  execution_driver: ide_pickup
  dnd_execution_policy: pickup_modal
"""
        )

    def tearDown(self) -> None:
        clear_api_extensions()
        stop_board_server(str(self.proj))
        remove_board_runtime(str(self.proj))
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write_cfg(self, content: str) -> None:
        (self.proj / ".ngpowers" / "config.yml").write_text(content.strip() + "\n", encoding="utf-8")
        prof = self.proj / ".ngpowers" / "profile.yml"
        if prof.exists():
            prof.unlink()

    def _run_cli(self, argv0: str, args: list[str]) -> tuple[int, str, str]:
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        code = 0
        with mock.patch.object(sys, "argv", [argv0] + args):
            with redirect_stdout(out_buf), redirect_stderr(err_buf):
                try:
                    board_cli.main()
                except SystemExit as exc:
                    code = int(exc.code) if isinstance(exc.code, int) else 1
        return code, out_buf.getvalue(), err_buf.getvalue()

    def test_01_background_server_lifecycle_and_runtime_cleanup(self) -> None:
        # Mock spawn_fn path
        res_mock = ensure_board_running(str(self.proj), spawn_fn=lambda _r: 42424)
        self.assertEqual(res_mock, {"action": "spawned", "pid": 42424})

        # Stale board.runtime.json pointing to an unbound port gets cleaned automatically
        dead_port = _find_free_port()
        write_board_runtime(str(self.proj), "127.0.0.1", dead_port, f"http://127.0.0.1:{dead_port}/", pid=999999)
        self.assertIsNone(is_board_running(str(self.proj)))
        self.assertFalse((self.proj / ".ngpowers" / "board.runtime.json").exists())

        # stop_board_server on stopped project
        stopped_empty = stop_board_server(str(self.proj))
        self.assertFalse(stopped_empty["stopped"])
        self.assertEqual(stopped_empty["status"], "already_stopped")

        # port_fallback=False raises OSError on occupied port
        occupied = _find_free_port()
        blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        blocker.bind(("127.0.0.1", occupied))
        blocker.listen(1)
        try:
            with self.assertRaises(OSError):
                create_board_server(str(self.proj), port=occupied, port_fallback=False, write_runtime=False)
        finally:
            blocker.close()

        # Real background lifecycle via CLI
        bg_port = _find_free_port()
        self._write_cfg(
            f"""
version: '2.0'
profile:
  lifecycle_scope: pdlc
  addons: [board]
board:
  enabled: true
  port: {bg_port}
  port_fallback: true
  port_range_end: {bg_port + 5}
"""
        )
        try:
            c1, o1, e1 = self._run_cli("board", ["up", "--background", "--dir", str(self.proj), "--json"])
            self.assertEqual(c1, 0, e1 or o1)
            d1 = json.loads(o1)
            self.assertEqual(d1["action"], "spawned")

            deadline = time.time() + 10.0
            st_data = {}
            while time.time() < deadline:
                cs, os_, _ = self._run_cli("board", ["status", "--dir", str(self.proj), "--json"])
                self.assertEqual(cs, 0)
                st_data = json.loads(os_)
                if st_data.get("running"):
                    break
                time.sleep(0.2)  # @allow-sleep: poll detached background server readiness
            self.assertTrue(st_data.get("running"), f"Background server failed to start: {st_data}")

            # Idempotent second wakeup
            c2, o2, _ = self._run_cli("board", ["up", "--background", "--dir", str(self.proj), "--json"])
            self.assertEqual(c2, 0)
            self.assertEqual(json.loads(o2)["action"], "already_running")

            # Stop cleanly
            cd, od, _ = self._run_cli("board", ["down", "--dir", str(self.proj), "--json"])
            self.assertEqual(cd, 0)
            self.assertTrue(json.loads(od)["stopped"])

            cs2, os2, _ = self._run_cli("board", ["status", "--dir", str(self.proj), "--json"])
            self.assertEqual(cs2, 0)
            self.assertFalse(json.loads(os2)["running"])
        finally:
            stop_board_server(str(self.proj))

    def test_02_builtin_llm_driver_live_http(self) -> None:
        resp_mode = {"code": 200}

        class _MockLlmHandler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                if resp_mode["code"] == 200:
                    payload = {"choices": [{"message": {"content": "Refined scope and AC"}}]}
                    body = json.dumps(payload).encode("utf-8")
                    self.send_response(200)
                else:
                    body = json.dumps({"error": "upstream down"}).encode("utf-8")
                    self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, _fmt: str, *_args) -> None:
                return

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _MockLlmHandler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            self._write_cfg(
                f"""
version: '2.0'
profile:
  lifecycle_scope: pdlc
  addons: [board]
board:
  enabled: true
  execution_driver: builtin_llm
  builtin_llm:
    base_url: http://127.0.0.1:{port}/v1
    model: demo-model
    api_key_env: NGP_TEST_LLM_KEY
"""
            )
            with StateDB(self.db_path) as db:
                db.create_item(task_id="T-LLM", item_type="task", title="LLM task", status="proposed")
                cmd_ok = db.enqueue_board_command("po_refine", task_id="T-LLM", driver="builtin_llm")
                cmd_err = db.enqueue_board_command("po_refine", task_id="T-LLM", driver="builtin_llm")
                cmd_fb = db.enqueue_board_command("start_flow", task_id="T-LLM", driver="builtin_llm")

            drv = BuiltinLlmDriver(sync=True)
            with mock.patch.dict(os.environ, {"NGP_TEST_LLM_KEY": "sk-demo-test"}, clear=False):
                r_ok = drv.dispatch(str(self.proj), cmd_ok, db_path=self.db_path)
                self.assertEqual(r_ok["status"], "SUCCEEDED")
                log_ok = (self.proj / r_ok["log_path"]).read_text(encoding="utf-8")
                self.assertIn("Refined scope and AC", log_ok)

                resp_mode["code"] = 500
                r_err = drv.dispatch(str(self.proj), cmd_err, db_path=self.db_path)
                self.assertEqual(r_err["status"], "FAILED")
                log_err = (self.proj / r_err["log_path"]).read_text(encoding="utf-8")
                self.assertIn("[ERROR]", log_err)

                # Non-PO command falls back to ide_pickup
                r_fb = drv.dispatch(str(self.proj), cmd_fb, db_path=self.db_path)
                self.assertEqual(r_fb["driver"], "ide_pickup")
                self.assertEqual(r_fb["dispatch_mode"], "pickup_only")
        finally:
            srv.shutdown()
            srv.server_close()
            th.join(timeout=3)

    def test_03_cli_runner_crash_timeout_and_unsafe_template(self) -> None:
        # Real subprocess exiting with code 7 -> FAILED
        self._write_cfg(
            """
version: '2.0'
profile:
  lifecycle_scope: pdlc
  addons: [board]
board:
  enabled: true
  execution_driver: cli_runner
  cli_runner:
    preset: custom
    timeout_sec: 10
    cmd_template: ["{py}", "-c", "import sys; print('boom'); sys.exit(7)"]
""".replace("{py}", sys.executable.replace("\\", "/"))
        )
        with StateDB(self.db_path) as db:
            db.create_item(task_id="T-CLI", item_type="task", title="CLI task", status="planned")
            cmd_crash = db.enqueue_board_command("start_flow", task_id="T-CLI", driver="cli_runner")

        drv = CliRunnerDriver()
        res_crash = drv.dispatch(str(self.proj), cmd_crash, db_path=self.db_path)
        self.assertEqual(res_crash["status"], "RUNNING")

        self.assertTrue(wait_for_command_worker(cmd_crash["cmd_id"], timeout=5.0))
        with StateDB(self.db_path) as db:
            cur_cmd = db.get_board_command(cmd_crash["cmd_id"])
        self.assertIsNotNone(cur_cmd)
        self.assertEqual(cur_cmd["status"], "FAILED")
        self.assertIn("exited with code 7", cur_cmd["error_text"])

        # Deterministic timeout via injected popen_factory
        killed = {"called": False}

        class _FakeTimeoutProc:
            pid = 123456
            stdout = io.StringIO("starting...\n")

            def wait(self, timeout=None):
                raise subprocess.TimeoutExpired(cmd="fake", timeout=timeout or 5)

            def kill(self) -> None:
                killed["called"] = True

        with StateDB(self.db_path) as db:
            cmd_to = db.enqueue_board_command("start_flow", task_id="T-CLI", driver="cli_runner")
        drv_to = CliRunnerDriver(popen_factory=lambda *_a, **_kw: _FakeTimeoutProc())
        drv_to.dispatch(str(self.proj), cmd_to, db_path=self.db_path)

        self.assertTrue(wait_for_command_worker(cmd_to["cmd_id"], timeout=5.0))
        with StateDB(self.db_path) as db:
            to_cmd = db.get_board_command(cmd_to["cmd_id"])
        self.assertTrue(killed["called"])
        self.assertIsNotNone(to_cmd)
        self.assertEqual(to_cmd["status"], "FAILED")
        self.assertIn("Timed out", to_cmd["error_text"])

        # Unsafe cmd_template with shell metacharacter -> 400 INVALID_DRIVER_CONFIG
        self._write_cfg(
            """
version: '2.0'
profile:
  lifecycle_scope: pdlc
  addons: [board]
board:
  enabled: true
  execution_driver: cli_runner
  cli_runner:
    preset: custom
    cmd_template: ["echo;whoami"]
"""
        )
        code, payload = dispatch_board_command(
            str(self.proj),
            {"command_type": "start_flow", "task_id": "T-CLI"},
            db_path=self.db_path,
        )
        self.assertEqual(code, 400, payload)
        self.assertEqual(payload["error"], "INVALID_DRIVER_CONFIG")

    def test_04_prompt_ttl_expiration_cleanup_and_409(self) -> None:
        with StateDB(self.db_path) as db:
            db.create_item(task_id="T-TTL", item_type="task", title="TTL task", status="waiting_human")
            prm = db.create_human_prompt(
                "T-TTL",
                prompt_kind="question_set",
                payload={"title": "Secret payload to clear"},
                ttl_hours=1,
            )
            # Backdate expires_at directly to simulate TTL expiration
            db.conn.execute(
                "UPDATE human_prompts SET expires_at = '2020-01-01T00:00:00Z' WHERE prompt_id = ?;",
                (prm["prompt_id"],),
            )
            db.conn.commit()
            db.cleanup_human_prompts(older_than_hours=24.0)
            expired = db.get_human_prompt(prm["prompt_id"])
            self.assertIsNotNone(expired)
            self.assertEqual(expired["status"], "EXPIRED")
            self.assertEqual(expired["payload"], {})

        # Answering EXPIRED prompt raises PromptAlreadyAnsweredError
        with self.assertRaises(PromptAlreadyAnsweredError):
            answer_and_sync(str(self.proj), prm["prompt_id"], decision="approve", db_path=self.db_path)

        # HTTP POST /api/prompts/<id>/answer returns 409
        srv, url, tok = create_board_server(str(self.proj), port=0, write_runtime=False)
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            st, _, raw = _http_raw(
                srv.server_address[1],
                "POST",
                f"/api/prompts/{prm['prompt_id']}/answer",
                headers={"X-NGP-Token": tok, "Content-Type": "application/json"},
                raw_body=json.dumps({"decision": "approve"}).encode("utf-8"),
            )
            self.assertEqual(st, 409, raw)
            self.assertEqual(json.loads(raw.decode("utf-8"))["error"], "ALREADY_ANSWERED")
        finally:
            srv.stop_event.set()
            srv.shutdown()
            srv.server_close()
            th.join(timeout=3)

        # cleanup_human_prompts(older_than_hours=0.0) deletes closed prompts
        with StateDB(self.db_path) as db:
            deleted = db.cleanup_human_prompts(older_than_hours=0.0)
            self.assertGreaterEqual(deleted, 1)
            self.assertIsNone(db.get_human_prompt(prm["prompt_id"]))

    def test_05_brand_css_sha256_tamper_guard(self) -> None:
        fake_fw = self.tmp / "fake_fw"
        shutil.copytree(ROOT / "templates" / "board", fake_fw / "templates" / "board")
        self.assertTrue(verify_brand_css_integrity(str(fake_fw))["ok"])

        css_path = fake_fw / "templates" / "board" / "assets" / "brand.css"
        css_path.write_text(css_path.read_text(encoding="utf-8") + "\n/* tampered */\n", encoding="utf-8")
        check = verify_brand_css_integrity(str(fake_fw))
        self.assertFalse(check["ok"])
        with self.assertRaises(RuntimeError):
            render_mcp_app_html(framework_root=str(fake_fw))

    def test_06_cyclic_epic_dag_detection(self) -> None:
        with StateDB(self.db_path) as db:
            db.create_item(task_id="EPIC-C", item_type="epic", title="Cyclic Epic", status="active")
            db.create_item(task_id="TC-1", item_type="task", title="Task 1", status="planned", parent_id="EPIC-C")
            db.create_item(task_id="TC-2", item_type="task", title="Task 2", status="planned", parent_id="EPIC-C")
            db.link_relation("TC-1", "TC-2", "depends_on")
            db.link_relation("TC-2", "TC-1", "depends_on")

        plan = _build_epic_dag_context(self.db_path, "EPIC-C")
        self.assertIn("Dependency cycle detected", plan)
        self.assertIn("TC-1", plan)
        self.assertIn("TC-2", plan)

    def test_07_http_security_and_artifact_truncation(self) -> None:
        big_file = self.proj / "docs" / "active" / "T-1" / "big.md"
        big_file.write_text("A" * (300 * 1024), encoding="utf-8")
        code_art, data_art = read_board_artifact(str(self.proj), "docs/active/T-1/big.md")
        self.assertEqual(code_art, 200)
        self.assertTrue(data_art["truncated"])
        self.assertEqual(data_art["size_bytes"], 300 * 1024)

        srv, _url, tok = create_board_server(str(self.proj), port=0, write_runtime=False)
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        port = srv.server_address[1]
        try:
            # Invalid JSON -> 400
            st1, _, _ = _http_raw(
                port,
                "POST",
                "/api/items",
                headers={"X-NGP-Token": tok, "Content-Type": "application/json"},
                raw_body=b"{bad",
            )
            self.assertEqual(st1, 400)

            # JSON array instead of object -> 400
            st2, _, _ = _http_raw(
                port,
                "POST",
                "/api/items",
                headers={"X-NGP-Token": tok, "Content-Type": "application/json"},
                raw_body=b"[1, 2]",
            )
            self.assertEqual(st2, 400)

            # Cookie-only GET -> 200; Cookie-only POST without X-NGP-Token -> 401
            st_get, _, _ = _http_raw(
                port,
                "GET",
                "/api/snapshot",
                headers={"Cookie": f"ngp_board_tok={tok}"},
            )
            self.assertEqual(st_get, 200)

            st_post, _, _ = _http_raw(
                port,
                "POST",
                "/api/items",
                headers={"Cookie": f"ngp_board_tok={tok}", "Content-Type": "application/json"},
                raw_body=json.dumps({"kind": "task", "title": "blocked"}).encode("utf-8"),
            )
            self.assertEqual(st_post, 401)
        finally:
            srv.stop_event.set()
            srv.shutdown()
            srv.server_close()
            th.join(timeout=3)

    def test_08_cli_negative_branches_and_prompt_cancel(self) -> None:
        # Invalid ports
        for bad_port in ("80", "70000"):
            c, o, _ = self._run_cli("board", ["init", "--dir", str(self.proj), "--port", bad_port, "--json"])
            self.assertEqual(c, 2, o)
            self.assertEqual(json.loads(o)["error"], "INVALID_PORT")

        # Occupied port -> PORT_UNAVAILABLE
        occ = _find_free_port()
        blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        blocker.bind(("127.0.0.1", occ))
        blocker.listen(1)
        try:
            c_occ, o_occ, _ = self._run_cli(
                "board",
                ["up", "--dir", str(self.proj), "--port", str(occ), "--no-browser", "--json"],
            )
            self.assertEqual(c_occ, 1, o_occ)
            self.assertEqual(json.loads(o_occ)["error"], "PORT_UNAVAILABLE")
        finally:
            blocker.close()

        # Invalid JSON for prompt create & answer
        c_pc, o_pc, _ = self._run_cli(
            "prompt",
            ["create", "--dir", str(self.proj), "--task", "T-1", "--payload-json", "{bad", "--json"],
        )
        self.assertEqual(c_pc, 2, o_pc)
        self.assertEqual(json.loads(o_pc)["error"], "INVALID_INPUT")

        c_pa, o_pa, _ = self._run_cli(
            "prompt",
            ["answer", "--dir", str(self.proj), "--id", "PRM-1", "--answers-json", "[1,2]", "--json"],
        )
        self.assertEqual(c_pa, 2, o_pa)
        self.assertEqual(json.loads(o_pa)["error"], "INVALID_INPUT")

        # Cancel prompts by --id and by --task
        with StateDB(self.db_path) as db:
            db.create_item(task_id="T-CANC", item_type="task", title="Cancel prompts", status="waiting_human")
            p1 = db.create_human_prompt("T-CANC", prompt_kind="question_set", payload={"title": "Q1"})
            db.create_human_prompt("T-CANC", prompt_kind="question_set", payload={"title": "Q2"})

        c_ci, o_ci, _ = self._run_cli("prompt", ["cancel", "--dir", str(self.proj), "--id", p1["prompt_id"], "--json"])
        self.assertEqual(c_ci, 0, o_ci)
        self.assertEqual(json.loads(o_ci)["cancelled_count"], 1)

        c_ct, o_ct, _ = self._run_cli("prompt", ["cancel", "--dir", str(self.proj), "--task", "T-CANC", "--json"])
        self.assertEqual(c_ct, 0, o_ct)
        self.assertEqual(json.loads(o_ct)["cancelled_count"], 1)

    def test_09_mutations_negative_branches(self) -> None:
        with StateDB(self.db_path) as db:
            db.create_item(task_id="T-M1", item_type="task", title="Task M1", status="planned")

        # Missing hypothesis -> 404
        c_miss, p_miss = move_board_hypothesis(str(self.proj), "BL-MISSING", "ready", db_path=self.db_path)
        self.assertEqual(c_miss, 404, p_miss)
        self.assertEqual(p_miss["error"], "NOT_FOUND")

        # Invalid bulk status -> 400
        c_bad, p_bad = bulk_transition_board_tasks(str(self.proj), ["T-M1"], "in_progress", db_path=self.db_path)
        self.assertEqual(c_bad, 400, p_bad)

        # Partial errors in bulk transition
        c_part, p_part = bulk_transition_board_tasks(
            str(self.proj),
            ["T-M1", "T-MISSING"],
            "cancelled",
            db_path=self.db_path,
        )
        self.assertEqual(c_part, 200, p_part)
        self.assertEqual(p_part["updated"], ["T-M1"])
        self.assertEqual(len(p_part["errors"]), 1)
        self.assertEqual(p_part["errors"][0]["task_id"], "T-MISSING")

        # require_autonomous blocks manual move to in_progress when driver is ide_pickup
        self._write_cfg(
            """
version: '2.0'
profile:
  lifecycle_scope: pdlc
  addons: [board]
board:
  enabled: true
  execution_driver: ide_pickup
  dnd_execution_policy: require_autonomous
"""
        )
        with StateDB(self.db_path) as db:
            db.create_item(task_id="T-M2", item_type="task", title="Task M2", status="planned")
        c_auto, p_auto = move_board_task(str(self.proj), "T-M2", "in_progress", db_path=self.db_path)
        self.assertEqual(c_auto, 422, p_auto)
        self.assertEqual(p_auto["error"], "AUTONOMOUS_DRIVER_REQUIRED")

    def test_10_telemetry_edge_cases_and_ssot_schema(self) -> None:
        cache_dir = self.tmp / "tel_cache"
        env = {
            "NGPOWERS_CACHE_DIR": str(cache_dir),
            "NGPOWERS_TELEMETRY": "1",
            "NGPOWERS_REMOTE_TELEMETRY": "1",
        }
        # Unknown action returns False
        self.assertFalse(emit_board_event("not_a_real_action", project_root=str(self.proj), env=env))

        # Unknown gate_name falls back to command_run without gate_name
        ok = emit_board_event(
            "board_up",
            project_root=str(self.proj),
            status="OK",
            gate_name="unknown_custom_gate",
            attributes={"task_id": "SECRET-999", "mode": "background"},
            env=env,
        )
        self.assertTrue(ok)

        qpath = cache_dir / "telemetry_queue.jsonl"
        self.assertTrue(qpath.is_file(), "Expected telemetry_queue.jsonl in NGPOWERS_CACHE_DIR")
        events = [json.loads(line) for line in qpath.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertGreaterEqual(len(events), 1)
        ev = events[-1]

        schema = json.loads((ROOT / "ngpowers" / "contracts" / "telemetry" / "telemetry-v1.schema.json").read_text(encoding="utf-8"))
        raw_def = schema["$defs"]["RawEvent"]
        allowed_keys = set(raw_def["properties"].keys())
        required_keys = set(raw_def["required"])

        self.assertTrue(required_keys.issubset(set(ev.keys())), f"Missing required keys: {required_keys - set(ev.keys())}")
        self.assertTrue(set(ev.keys()).issubset(allowed_keys), f"Unexpected keys: {set(ev.keys()) - allowed_keys}")
        self.assertEqual(ev["event_type"], "command_run")
        self.assertIsNone(ev.get("gate_name"))
        self.assertNotIn("SECRET-999", json.dumps(ev))

        # bulk_transition_board_tasks emits board_bulk_transition and board pickup emits board_pickup
        with StateDB(self.db_path) as db:
            db.create_item(task_id="T-TEL", item_type="task", title="Tel task", status="planned")
            cmd_tel = db.enqueue_board_command("po_refine", task_id="T-TEL")
        patched_env = dict(os.environ)
        for kill_key in (
            "NGPOWERS_DISABLE_TELEMETRY",
            "NGPOWERS_TELEMETRY_DISABLED",
            "NGPOWERS_OFFLINE",
            "DO_NOT_TRACK",
            "NGPOWERS_MIRROR",
            "CI",
            "GITHUB_ACTIONS",
            "GITLAB_CI",
            "JENKINS_URL",
            "BUILDKITE",
            "TF_BUILD",
            "CIRCLECI",
        ):
            patched_env.pop(kill_key, None)
        patched_env.update(env)
        with mock.patch.dict(os.environ, patched_env, clear=True):
            c_bt, _ = bulk_transition_board_tasks(str(self.proj), ["T-TEL"], "cancelled", db_path=self.db_path)
            self.assertEqual(c_bt, 200)
            c_pu, o_pu, _ = self._run_cli("board", ["pickup", cmd_tel["cmd_id"], "--complete", "--dir", str(self.proj), "--json"])
            self.assertEqual(c_pu, 0, o_pu)
        events_after = [json.loads(line) for line in qpath.read_text(encoding="utf-8").splitlines() if line.strip()]
        cmds_emitted = {e.get("command") for e in events_after}
        self.assertIn("board_bulk_transition", cmds_emitted)
        self.assertIn("board_pickup", cmds_emitted)
        for ev_item in events_after:
            self.assertTrue(required_keys.issubset(set(ev_item.keys())))
            self.assertTrue(set(ev_item.keys()).issubset(allowed_keys))

    def test_11_static_frontend_i18n_parity_and_node_syntax(self) -> None:
        assets_dir = ROOT / "templates" / "board" / "assets"
        i18n_src = (assets_dir / "i18n.js").read_text(encoding="utf-8")
        en_keys, en_dups = _extract_js_object_keys(i18n_src, "en: {")
        ru_keys, ru_dups = _extract_js_object_keys(i18n_src, "ru: {")
        self.assertEqual(en_dups, [], f"Duplicate EN keys in i18n.js: {en_dups}")
        self.assertEqual(ru_dups, [], f"Duplicate RU keys in i18n.js: {ru_dups}")
        self.assertEqual(set(en_keys), set(ru_keys), f"EN/RU diff in i18n.js: {set(en_keys) ^ set(ru_keys)}")

        en_set = set(en_keys)
        js_files = ("board.js", "views.js", "modals.js", "prompt_panel.js", "runner_panel.js")
        missing_refs: list[str] = []
        for fname in js_files:
            src = (assets_dir / fname).read_text(encoding="utf-8")
            for match in re.finditer(r'\bt\(\s*"([a-z0-9_.]+)"\s*[,)]', src):
                key = match.group(1)
                if key not in en_set:
                    missing_refs.append(f"{fname}:{key}")
        self.assertEqual(missing_refs, [], f"Missing i18n keys referenced in board JS: {missing_refs}")

        # MCP App DICT EN/RU parity & duplicate guard
        mcp_src = (ROOT / "templates" / "board" / "mcp_app.html").read_text(encoding="utf-8")
        m_en, m_en_dups = _extract_js_object_keys(mcp_src, "en: {")
        m_ru, m_ru_dups = _extract_js_object_keys(mcp_src, "ru: {")
        self.assertEqual(m_en_dups, [], f"Duplicate EN keys in mcp_app.html: {m_en_dups}")
        self.assertEqual(m_ru_dups, [], f"Duplicate RU keys in mcp_app.html: {m_ru_dups}")
        self.assertEqual(set(m_en), set(m_ru), f"EN/RU diff in mcp_app.html: {set(m_en) ^ set(m_ru)}")

        # Optional node --check on all 6 asset JS files and mcp_app.html embedded <script>
        node_bin = shutil.which("node")
        if node_bin:
            for fname in js_files + ("i18n.js",):
                proc = subprocess.run([node_bin, "--check", str(assets_dir / fname)], capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, f"node --check failed on {fname}: {proc.stderr}")
            script_m = re.search(r"<script[^>]*>([\s\S]*?)</script>", mcp_src)
            self.assertIsNotNone(script_m)
            tmp_js = self.tmp / "mcp_app_static.js"
            tmp_js.write_text(script_m.group(1), encoding="utf-8")
            proc = subprocess.run([node_bin, "--check", str(tmp_js)], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, f"node --check failed on mcp_app.html: {proc.stderr}")

    def test_12_promote_preserves_hypothesis_context_and_legacy_fallback(self) -> None:
        from ngpowers.board.prompt_compiler import compile_item_prompt
        from ngpowers.sdlc.backlog_engine import add_backlog_item, approve_backlog_item, promote_backlog_item

        bl = add_backlog_item(
            title="Smart digest batching",
            hypothesis="Batch outbound digest notifications to avoid saturating SMTP pools.",
            out_of_scope="Do not touch transactional OTP channels.",
            target_kpi="Zero dropped OTP messages during 10k campaign bursts.",
            service_id="orders-api",
            project_root=str(self.proj),
            db_path=self.db_path,
        )
        approve_backlog_item(bl["item_id"], approver="board_ui", project_root=str(self.proj), db_path=self.db_path)
        prom = promote_backlog_item(
            bl["item_id"],
            approver="board_ui",
            allow_experiment=True,
            project_root=str(self.proj),
            db_path=self.db_path,
        )
        promoted_tid = prom["task_id"]
        with StateDB(self.db_path) as db:
            row = db.conn.execute(
                "SELECT description, constraints_text, acceptance_criteria, spec_path, backlog_item_id "
                "FROM tasks WHERE task_id = ? LIMIT 1;",
                (promoted_tid,),
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row[0], "Batch outbound digest notifications to avoid saturating SMTP pools.")
        self.assertEqual(row[1], "Do not touch transactional OTP channels.")
        self.assertEqual(row[2], "Zero dropped OTP messages during 10k campaign bursts.")
        self.assertTrue(row[3].endswith("purpose.md"), row[3])
        self.assertEqual(row[4], bl["item_id"])

        # Simulate legacy promoted task where text fields on `tasks` were left blank
        with StateDB(self.db_path) as db:
            db.conn.execute(
                "UPDATE tasks SET description = '', constraints_text = '', acceptance_criteria = '' WHERE task_id = ?;",
                (promoted_tid,),
            )
            db.conn.commit()

        compiled = compile_item_prompt(
            str(self.proj),
            {"task_id": promoted_tid, "language": "en"},
            db_path=self.db_path,
        )
        self.assertIn("Batch outbound digest notifications", compiled["prompt"])
        self.assertIn("Do not touch transactional OTP channels.", compiled["prompt"])
        self.assertIn("Zero dropped OTP messages during 10k campaign bursts.", compiled["prompt"])

        # Snapshot also exposes legacy hypothesis context to Web UI and MCP App drawers
        from ngpowers.board.snapshot import collect_board_snapshot
        snap = collect_board_snapshot(str(self.proj), db_path=self.db_path)
        snap_tk = next(x for x in snap["tasks"] if x["task_id"] == promoted_tid)
        self.assertEqual(snap_tk["description"], "Batch outbound digest notifications to avoid saturating SMTP pools.")
        self.assertEqual(snap_tk["constraints_text"], "Do not touch transactional OTP channels.")
        self.assertEqual(snap_tk["acceptance_criteria"], "Zero dropped OTP messages during 10k campaign bursts.")

        code, disp = dispatch_board_command(
            str(self.proj),
            {"command_type": "po_refine", "task_id": promoted_tid},
            db_path=self.db_path,
        )
        self.assertEqual(code, 202, disp)
        brief_txt = (self.proj / disp["brief_path"]).read_text(encoding="utf-8")
        self.assertIn("Batch outbound digest notifications", brief_txt)
        self.assertIn("--complete --task-status waiting_human", brief_txt)
        self.assertIn(f"ngpowers board pickup {disp['cmd_id']} --start", brief_txt)


if __name__ == "__main__":
    unittest.main()

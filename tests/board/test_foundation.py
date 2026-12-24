#!/usr/bin/env python3
"""Wave 0 foundation tests for the NGPowers local Kanban board addon (NGPOWERS-2)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ngpowers.cli.installer import install_ngpowers
from ngpowers.core.config import get_board_config, load_config
from ngpowers.core.state_db import PromptAlreadyAnsweredError, StateDB
from ngpowers.core.state_db_schema import SCHEMA_VERSION


def _run_cli(cwd: Path, *args: str, ng_home: Path) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["FRAMEWORK_ROOT"] = str(ROOT)
    env["PYTHONPATH"] = str(ROOT)
    env["PROJECT_ROOT"] = str(cwd)
    env["NGPOWERS_HOME"] = str(ng_home)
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


class TestBoardFoundation(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_board_fnd_"))
        self.ng_home = self.tmp / "ng_home"
        self.ng_home.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_brand_css_matches_manifest_sha256_and_is_offline(self) -> None:
        assets_dir = ROOT / "templates" / "board" / "assets"
        manifest_path = assets_dir / "brand.manifest.json"
        css_path = assets_dir / "brand.css"
        self.assertTrue(manifest_path.is_file(), "Missing brand.manifest.json")
        self.assertTrue(css_path.is_file(), "Missing brand.css")

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        latest = manifest["latest"]
        entry = manifest["versions"][latest]
        raw_css = css_path.read_bytes()
        self.assertEqual(len(raw_css), int(entry["bytes"]))
        self.assertEqual(hashlib.sha256(raw_css).hexdigest(), str(entry["sha256"]))
        css_text = raw_css.decode("utf-8")
        self.assertNotIn("http://", css_text)
        self.assertNotIn("https://", css_text)

    def test_schema_v3_migration_prompts_first_writer_wins_and_command_whitelist(self) -> None:
        db_dir = self.tmp / "proj_db" / ".ngpowers"
        db_dir.mkdir(parents=True, exist_ok=True)
        db_path = str(db_dir / "state.db")

        # Simulate a legacy v2 DB
        conn = sqlite3.connect(db_path)
        try:
            conn.execute("PRAGMA user_version = 2;")
            conn.commit()
        finally:
            conn.close()

        with StateDB(db_path) as db:
            ver_row = db.run_query("PRAGMA user_version;", fetch_all=False)
            self.assertEqual(int(ver_row[0]), SCHEMA_VERSION)
            self.assertEqual(SCHEMA_VERSION, 4)

            db.create_item(task_id="NGP-1", item_type="task", title="Sample task", status="waiting_human")
            prm = db.create_human_prompt(
                task_id="NGP-1",
                prompt_kind="gate_approval",
                payload={"title": "Approve PRD", "questions": [{"id": "q1", "question": "Proceed?"}]},
                run_id="RUN-1",
                node_id="spec_approval",
                ttl_hours=24,
            )
            self.assertEqual(prm["status"], "PENDING")
            self.assertTrue(prm["payload"]["questions"])

            answered = db.answer_human_prompt(
                prm["prompt_id"],
                answer={"decision": "approve"},
                answered_via="board_ui",
                answered_by="po",
            )
            self.assertEqual(answered["status"], "ANSWERED")
            self.assertEqual(answered["answered_via"], "board_ui")
            self.assertEqual(answered["payload"], {})

            with self.assertRaises(PromptAlreadyAnsweredError):
                db.answer_human_prompt(
                    prm["prompt_id"],
                    answer={"decision": "rework"},
                    answered_via="ide_chat",
                )

            deleted = db.cleanup_human_prompts(task_id="NGP-1")
            self.assertEqual(deleted, 1)
            self.assertIsNone(db.get_human_prompt(prm["prompt_id"]))

            cmd = db.enqueue_board_command("po_refine", task_id="NGP-1", driver="ide_pickup", args={"note": "split"})
            self.assertEqual(cmd["status"], "PENDING")
            updated_cmd = db.update_board_command(cmd["cmd_id"], "DISPATCHED")
            self.assertEqual(updated_cmd["status"], "DISPATCHED")

            with self.assertRaises(ValueError):
                db.enqueue_board_command("shell_exec", task_id="NGP-1")

    def test_board_config_defaults(self) -> None:
        proj = self.tmp / "proj_cfg"
        proj.mkdir(parents=True, exist_ok=True)
        bcfg = get_board_config(str(proj))
        self.assertFalse(bcfg["enabled"])
        self.assertFalse(bcfg["mcp_app"])
        self.assertEqual(bcfg["host"], "127.0.0.1")
        self.assertEqual(int(bcfg["port"]), 27420)
        self.assertTrue(bcfg["port_fallback"])
        self.assertEqual(bcfg["launch_mode"], "on_demand")
        self.assertEqual(bcfg["dnd_execution_policy"], "pickup_modal")

    def test_installer_double_gate_and_ngpowers_ide_env_tag(self) -> None:
        # Case A: board off + antigravity -> mcp_app False
        proj_a = self.tmp / "proj_a"
        proj_a.mkdir()
        install_ngpowers(
            str(proj_a),
            selected_envs=["antigravity"],
            install_cli=False,
            preset="pdlc-standard",
            board_toggle="off",
            board_mcp_app="on",
            mcp_mode="resources",
            quiet=True,
        )
        cfg_a = load_config(str(proj_a))
        self.assertFalse(cfg_a["board"]["enabled"])
        self.assertFalse(cfg_a["board"]["mcp_app"])
        agy_mcp_a = json.loads(
            (proj_a / ".agents" / "plugins" / "ngpowers-mcp" / "mcp_config.json").read_text(encoding="utf-8")
        )
        self.assertEqual(agy_mcp_a["mcpServers"]["ngpowers-triage"]["env"]["NGPOWERS_IDE"], "antigravity")

        # Case B: board on + cursor only -> mcp_app False
        proj_b = self.tmp / "proj_b"
        proj_b.mkdir()
        install_ngpowers(
            str(proj_b),
            selected_envs=["cursor"],
            install_cli=False,
            preset="pdlc-standard",
            board_toggle="on",
            board_port=27424,
            board_mcp_app="on",
            mcp_mode="resources",
            quiet=True,
        )
        cfg_b = load_config(str(proj_b))
        self.assertTrue(cfg_b["board"]["enabled"])
        self.assertEqual(cfg_b["board"]["port"], 27424)
        self.assertFalse(cfg_b["board"]["mcp_app"])
        self.assertTrue((proj_b / ".cursor" / "skills" / "ngpowers-board").exists())

        # Case C: board on + antigravity,cursor + --board-mcp-app on -> mcp_app True
        proj_c = self.tmp / "proj_c"
        proj_c.mkdir()
        install_ngpowers(
            str(proj_c),
            selected_envs=["antigravity", "cursor"],
            install_cli=False,
            preset="pdlc-standard",
            board_toggle="on",
            board_port=27425,
            board_launch="auto_on_ide",
            board_mcp_app="on",
            mcp_mode="resources",
            quiet=True,
        )
        cfg_c = load_config(str(proj_c))
        self.assertTrue(cfg_c["board"]["enabled"])
        self.assertTrue(cfg_c["board"]["mcp_app"])
        self.assertEqual(cfg_c["board"]["port"], 27425)
        self.assertEqual(cfg_c["board"]["launch_mode"], "auto_on_ide")
        self.assertIn("board", cfg_c["profile"]["addons"])
        self.assertNotIn("events", cfg_c["profile"]["addons"])
        self.assertTrue((proj_c / ".agents" / "skills" / "ngpowers-board").exists())
        self.assertTrue((proj_c / ".cursor" / "skills" / "ngpowers-board").exists())

    def test_board_and_prompt_cli_smoke(self) -> None:
        proj = self.tmp / "proj_cli"
        (proj / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (proj / ".ngpowers" / "config.yml").write_text("version: '2.0'\nproject:\n  name: demo-board\n", encoding="utf-8")

        cp_init = _run_cli(proj, "board", "init", "--port", "27430", "--json", ng_home=self.ng_home)
        self.assertEqual(cp_init.returncode, 0, cp_init.stderr + cp_init.stdout)
        self.assertEqual(json.loads(cp_init.stdout)["board"]["port"], 27430)

        cp_status = _run_cli(proj, "board", "status", "--json", ng_home=self.ng_home)
        self.assertEqual(cp_status.returncode, 0, cp_status.stderr + cp_status.stdout)
        st = json.loads(cp_status.stdout)
        self.assertTrue(st["addon_enabled"])
        self.assertEqual(st["port"], 27430)

        cp_url = _run_cli(proj, "board", "url", "--json", ng_home=self.ng_home)
        self.assertEqual(cp_url.returncode, 0, cp_url.stderr + cp_url.stdout)
        self.assertIn(":27430/", json.loads(cp_url.stdout)["url"])

        cp_pcreate = _run_cli(
            proj,
            "prompt",
            "create",
            "--task",
            "NGP-1",
            "--payload-json",
            '{"title":"Pick cache"}',
            "--json",
            ng_home=self.ng_home,
        )
        self.assertEqual(cp_pcreate.returncode, 0, cp_pcreate.stderr + cp_pcreate.stdout)
        pid = json.loads(cp_pcreate.stdout)["prompt"]["prompt_id"]

        cp_plist = _run_cli(proj, "prompt", "list", "--status", "PENDING", "--json", ng_home=self.ng_home)
        self.assertEqual(cp_plist.returncode, 0, cp_plist.stderr + cp_plist.stdout)
        self.assertEqual(json.loads(cp_plist.stdout)["count"], 1)

        cp_pans = _run_cli(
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
        self.assertEqual(cp_pans.returncode, 0, cp_pans.stderr + cp_pans.stdout)
        self.assertEqual(json.loads(cp_pans.stdout)["prompt"]["status"], "ANSWERED")

        cp_pans2 = _run_cli(
            proj,
            "prompt",
            "answer",
            "--id",
            pid,
            "--decision",
            "rework",
            "--via",
            "ide_chat",
            "--json",
            ng_home=self.ng_home,
        )
        self.assertEqual(cp_pans2.returncode, 4, cp_pans2.stdout)
        self.assertEqual(json.loads(cp_pans2.stdout)["error"], "ALREADY_ANSWERED")

        with StateDB(str(proj / ".ngpowers" / "state.db")) as db:
            db.create_item(task_id="NGP-1", item_type="task", title="Smoke task", status="proposed")
            cmd = db.enqueue_board_command("po_refine", task_id="NGP-1")
        cp_pick = _run_cli(proj, "board", "pickup", cmd["cmd_id"], "--mark-dispatched", "--json", ng_home=self.ng_home)
        self.assertEqual(cp_pick.returncode, 0, cp_pick.stderr + cp_pick.stdout)
        self.assertEqual(json.loads(cp_pick.stdout)["command"]["status"], "DISPATCHED")

        # Lifecycle sync flags: --start, --complete --task-status waiting_human, --fail --error
        cp_start = _run_cli(proj, "board", "pickup", cmd["cmd_id"], "--start", "--json", ng_home=self.ng_home)
        self.assertEqual(cp_start.returncode, 0, cp_start.stderr + cp_start.stdout)
        self.assertEqual(json.loads(cp_start.stdout)["command"]["status"], "RUNNING")

        cp_wait = _run_cli(
            proj,
            "board",
            "pickup",
            cmd["cmd_id"],
            "--complete",
            "--task-status",
            "waiting_human",
            "--json",
            ng_home=self.ng_home,
        )
        self.assertEqual(cp_wait.returncode, 0, cp_wait.stderr + cp_wait.stdout)
        wait_data = json.loads(cp_wait.stdout)
        self.assertEqual(wait_data["command"]["status"], "SUCCEEDED")
        self.assertEqual(wait_data["task_transition"]["to_status"], "waiting_human")

        cp_fail = _run_cli(
            proj,
            "board",
            "pickup",
            cmd["cmd_id"],
            "--fail",
            "--error",
            "Upstream unavailable",
            "--json",
            ng_home=self.ng_home,
        )
        self.assertEqual(cp_fail.returncode, 0, cp_fail.stderr + cp_fail.stdout)
        fail_data = json.loads(cp_fail.stdout)
        self.assertEqual(fail_data["command"]["status"], "FAILED")
        self.assertEqual(fail_data["command"]["error_text"], "Upstream unavailable")

        # Mutually exclusive state flags and invalid --task-status return exit code 2
        cp_excl = _run_cli(
            proj,
            "board",
            "pickup",
            cmd["cmd_id"],
            "--start",
            "--complete",
            "--json",
            ng_home=self.ng_home,
        )
        self.assertEqual(cp_excl.returncode, 2, cp_excl.stdout)
        self.assertEqual(json.loads(cp_excl.stdout)["error"], "INVALID_INPUT")

        cp_bad_st = _run_cli(
            proj,
            "board",
            "pickup",
            cmd["cmd_id"],
            "--task-status",
            "nonexistent_status",
            "--json",
            ng_home=self.ng_home,
        )
        self.assertEqual(cp_bad_st.returncode, 2, cp_bad_st.stdout)
        self.assertEqual(json.loads(cp_bad_st.stdout)["error"], "INVALID_INPUT")

        # --error without --fail returns INVALID_INPUT (exit 2)
        cp_err_only = _run_cli(
            proj,
            "board",
            "pickup",
            cmd["cmd_id"],
            "--error",
            "stray error",
            "--json",
            ng_home=self.ng_home,
        )
        self.assertEqual(cp_err_only.returncode, 2, cp_err_only.stdout)
        self.assertEqual(json.loads(cp_err_only.stdout)["error"], "INVALID_INPUT")

        # Missing task with --complete --task-status must NOT partially mutate board_commands
        with StateDB(str(proj / ".ngpowers" / "state.db")) as db:
            cmd_miss = db.enqueue_board_command("po_refine", task_id="NGP-MISSING")
        cp_miss = _run_cli(
            proj,
            "board",
            "pickup",
            cmd_miss["cmd_id"],
            "--complete",
            "--task-status",
            "waiting_human",
            "--json",
            ng_home=self.ng_home,
        )
        self.assertEqual(cp_miss.returncode, 1, cp_miss.stdout)
        self.assertEqual(json.loads(cp_miss.stdout)["error"], "NOT_FOUND")
        with StateDB(str(proj / ".ngpowers" / "state.db")) as db:
            self.assertEqual(db.get_board_command(cmd_miss["cmd_id"])["status"], "PENDING")

        # Hypothesis (BL-*) command reports task_transition_skipped explicitly
        with StateDB(str(proj / ".ngpowers" / "state.db")) as db:
            cmd_bl = db.enqueue_board_command("po_refine", task_id="BL-DEMO01")
        cp_bl = _run_cli(
            proj,
            "board",
            "pickup",
            cmd_bl["cmd_id"],
            "--complete",
            "--task-status",
            "waiting_human",
            "--json",
            ng_home=self.ng_home,
        )
        self.assertEqual(cp_bl.returncode, 0, cp_bl.stderr + cp_bl.stdout)
        bl_data = json.loads(cp_bl.stdout)
        self.assertEqual(bl_data["command"]["status"], "SUCCEEDED")
        self.assertEqual(bl_data["task_transition_skipped"], "hypothesis_or_unlinked_command")


    def test_reconfigure_preserves_existing_ides_when_selected_envs_omitted(self) -> None:
        proj = self.tmp / "proj_reconf_ides"
        proj.mkdir()
        install_ngpowers(
            str(proj),
            selected_envs=["antigravity", "vscode"],
            install_cli=False,
            preset="pdlc-standard",
            mcp_mode="off",
            quiet=True,
        )
        install_ngpowers(
            str(proj),
            selected_envs=None,
            install_cli=False,
            board_toggle="on",
            board_mcp_app="on",
            mcp_mode="off",
            quiet=True,
        )
        cfg = load_config(str(proj))
        self.assertEqual(cfg["profile"]["ides"], ["antigravity", "vscode"])
        self.assertTrue(cfg["board"]["enabled"])
        self.assertTrue(cfg["board"]["mcp_app"])

    def test_acp_mutating_classification_and_human_cli_output(self) -> None:
        from ngpowers.core.acp_gate import is_mutating_script_call

        self.assertTrue(is_mutating_script_call("ngpowers.board.cli", ["init"]))
        self.assertTrue(is_mutating_script_call("ngpowers.board.cli", ["create"]))
        self.assertTrue(is_mutating_script_call("ngpowers.board.cli", ["answer"]))
        self.assertTrue(is_mutating_script_call("ngpowers.board.cli", ["cancel"]))
        self.assertTrue(is_mutating_script_call("ngpowers.board.cli", ["pickup", "CMD-1", "--mark-dispatched"]))
        self.assertTrue(is_mutating_script_call("ngpowers.board.cli", ["pickup", "CMD-1", "--start"]))
        self.assertTrue(is_mutating_script_call("ngpowers.board.cli", ["pickup", "CMD-1", "--complete"]))
        self.assertTrue(is_mutating_script_call("ngpowers.board.cli", ["pickup", "CMD-1", "--fail"]))
        self.assertTrue(is_mutating_script_call("ngpowers.board.cli", ["pickup", "CMD-1", "--task-status", "waiting_human"]))
        self.assertTrue(is_mutating_script_call("ngpowers.board.cli", ["pickup", "CMD-1", "--task-status=waiting_human"]))
        self.assertFalse(is_mutating_script_call("ngpowers.board.cli", ["status"]))
        self.assertFalse(is_mutating_script_call("ngpowers.board.cli", ["url", "--no-token"]))
        self.assertFalse(is_mutating_script_call("ngpowers.board.cli", ["preview", "--task", "NGP-1"]))
        self.assertFalse(is_mutating_script_call("ngpowers.board.cli", ["pickup", "CMD-1"]))

        proj = self.tmp / "proj_human"
        (proj / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (proj / ".ngpowers" / "config.yml").write_text("version: '2.0'\n", encoding="utf-8")
        cp = _run_cli(proj, "board", "status", ng_home=self.ng_home)
        self.assertEqual(cp.returncode, 0, cp.stderr + cp.stdout)
        self.assertIn("running:", cp.stdout)
        self.assertFalse(cp.stdout.lstrip().startswith("{"))

    def test_board_and_prompt_dir_flag_positions_and_aliases(self) -> None:
        from ngpowers.board.cli import _build_board_parser, _build_prompt_parser

        bp = _build_board_parser()
        sample = str(self.tmp / "sample_proj")
        for argv in (
            ["--dir", sample, "--json", "status"],
            ["status", "--dir", sample, "--json"],
            ["--project-root", sample, "up", "--json"],
            ["up", "--root", sample, "--json"],
        ):
            ns = bp.parse_args(argv)
            self.assertEqual(ns.project_root, sample, argv)
            self.assertTrue(ns.json, argv)
        self.assertFalse(bp.parse_args(["status"]).json)
        self.assertIsNone(bp.parse_args(["status"]).project_root)

        pp = _build_prompt_parser()
        for argv in (
            ["--dir", sample, "--json", "list"],
            ["list", "--dir", sample, "--json"],
            ["--project-root", sample, "list"],
        ):
            ns = pp.parse_args(argv)
            self.assertEqual(ns.project_root, sample, argv)
        self.assertFalse(pp.parse_args(["list"]).json)

    def test_board_cli_rejects_nonexistent_dir_with_git_bash_hint(self) -> None:
        bogus_win = r"D:workspaceprojectsdemo_missing_xyz"
        cp_status = _run_cli(self.tmp, "board", "status", "--dir", bogus_win, "--json", ng_home=self.ng_home)
        self.assertEqual(cp_status.returncode, 2, cp_status.stderr + cp_status.stdout)
        payload = json.loads(cp_status.stdout)
        self.assertEqual(payload["error"], "INVALID_PROJECT_DIR")
        self.assertIn("forward slashes", payload["message"])
        self.assertFalse((self.tmp / "workspaceprojectsdemo_missing_xyz").exists())

        missing = self.tmp / "does_not_exist"
        cp_up = _run_cli(self.tmp, "board", "up", "--dir", str(missing), "--no-browser", ng_home=self.ng_home)
        self.assertEqual(cp_up.returncode, 2, cp_up.stderr + cp_up.stdout)
        self.assertIn("does not exist", cp_up.stderr)
        self.assertFalse((missing / ".ngpowers").exists())

        # Option placed before subcommand must also reach the handler and resolve real project
        other = self.tmp / "other_real_proj"
        (other / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (other / ".ngpowers" / "config.yml").write_text("version: '2.0'\nboard:\n  port: 27435\n", encoding="utf-8")
        cp_before = _run_cli(self.tmp, "board", "--dir", str(other), "status", "--json", ng_home=self.ng_home)
        self.assertEqual(cp_before.returncode, 0, cp_before.stderr + cp_before.stdout)
        self.assertEqual(json.loads(cp_before.stdout)["port"], 27435)

        # Non-JSON error output prints readable message to stderr (not raw JSON to stdout)
        cp_miss = _run_cli(other, "board", "pickup", "CMD-MISSING", ng_home=self.ng_home)
        self.assertEqual(cp_miss.returncode, 1)
        self.assertEqual(cp_miss.stdout.strip(), "")
        self.assertIn("not found", cp_miss.stderr)

    def test_board_telemetry_zero_pii_and_opt_out(self) -> None:
        from ngpowers.board.telemetry import emit_board_event
        from ngpowers.core.telemetry_remote import (
            ALLOWED_EVENT_KEYS,
            CANONICAL_ERROR_CODES,
            classify_error,
        )

        # classify_error mappings for prompt & board exit codes
        self.assertEqual(classify_error(command="prompt", exit_code=4), ("validation_error", "prompt_already_answered"))
        self.assertEqual(classify_error(command="prompt", exit_code=1), ("validation_error", "prompt_not_found"))
        self.assertEqual(classify_error(command="board", exit_code=1), ("validation_error", "validation_failed"))
        for code in (
            "board_port_unavailable",
            "board_driver_config_invalid",
            "board_discovery_disabled",
            "board_kill_switch_active",
            "board_dependency_blocked",
            "board_pol_prod_001_blocked",
            "prompt_already_answered",
            "prompt_not_found",
        ):
            self.assertIn(code, CANONICAL_ERROR_CODES)

        proj = self.tmp / "proj_tel"
        (proj / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (proj / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\ntelemetry:\n  remote_enabled: true\n  local_enabled: true\n",
            encoding="utf-8",
        )

        # Opt-out via NGPOWERS_TELEMETRY_DISABLED=1 blocks both local and remote emission
        emitted_off = emit_board_event(
            "board_up",
            project_root=str(proj),
            status="OK",
            env={"NGPOWERS_TELEMETRY_DISABLED": "1", "NGPOWERS_HOME": str(self.ng_home)},
        )
        self.assertFalse(emitted_off)
        self.assertFalse((proj / ".ngpowers" / "telemetry.jsonl").exists())

        # Local span emission works and keeps remote event strictly allowlisted & zero-PII
        cache_dir = self.tmp / "tel_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        env_on = {
            "NGPOWERS_HOME": str(self.ng_home),
            "NGPOWERS_CACHE_DIR": str(cache_dir),
            "NGPOWERS_REMOTE_TELEMETRY": "1",
        }
        emit_board_event(
            "board_move_task",
            project_root=str(proj),
            status="ERROR",
            phase="p3",
            gate_name="pol_prod_001",
            gate_outcome="fail",
            error_code="board_pol_prod_001_blocked",
            exit_code=1,
            env=env_on,
        )
        tel_log = proj / ".ngpowers" / "telemetry.jsonl"
        self.assertTrue(tel_log.exists())
        span = json.loads(tel_log.read_text(encoding="utf-8").strip().splitlines()[-1])
        self.assertEqual(span["name"], "board.board_move_task")
        self.assertEqual(span["attributes"]["telemetry.gate_name"], "pol_prod_001")
        self.assertEqual(span["attributes"]["telemetry.error_code"], "board_pol_prod_001_blocked")
        # Ensure ALLOWED_EVENT_KEYS invariant holds if queue file was written
        queue_file = cache_dir / "telemetry_queue.jsonl"
        if queue_file.exists():
            for line in queue_file.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                ev = json.loads(line)
                self.assertTrue(set(ev.keys()).issubset(ALLOWED_EVENT_KEYS))
                self.assertNotIn("proj_tel", line)
                self.assertNotIn("TASK-", line)

    def test_board_init_mcp_app_ide_warnings(self) -> None:
        # 1. Non-antigravity IDE: mcp_app forced false with explicit warning
        proj_cur = self.tmp / "proj_warn_cur"
        (proj_cur / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (proj_cur / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\nprofile:\n  ides: [cursor]\n",
            encoding="utf-8",
        )
        cp_cur = _run_cli(proj_cur, "board", "init", "--mcp-app", "on", "--json", ng_home=self.ng_home)
        self.assertEqual(cp_cur.returncode, 0, cp_cur.stderr + cp_cur.stdout)
        data_cur = json.loads(cp_cur.stdout)
        self.assertFalse(data_cur["board"]["mcp_app"])
        self.assertIn("warnings", data_cur)
        self.assertTrue(any("'antigravity'" in w for w in data_cur["warnings"]), data_cur["warnings"])

        # 2. Multi-IDE profile with antigravity: mcp_app true with NGPOWERS_IDE warning
        proj_multi = self.tmp / "proj_warn_multi"
        (proj_multi / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (proj_multi / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\nprofile:\n  ides: [antigravity, cursor]\n",
            encoding="utf-8",
        )
        cp_multi = _run_cli(proj_multi, "board", "init", "--mcp-app", "on", "--json", ng_home=self.ng_home)
        self.assertEqual(cp_multi.returncode, 0, cp_multi.stderr + cp_multi.stdout)
        data_multi = json.loads(cp_multi.stdout)
        self.assertTrue(data_multi["board"]["mcp_app"])
        self.assertIn("warnings", data_multi)
        self.assertTrue(any("NGPOWERS_IDE=antigravity" in w for w in data_multi["warnings"]), data_multi["warnings"])

        # 3. Single antigravity IDE: mcp_app true with no warnings key
        proj_agy = self.tmp / "proj_warn_agy"
        (proj_agy / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (proj_agy / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\nprofile:\n  ides: [antigravity]\n",
            encoding="utf-8",
        )
        cp_agy = _run_cli(proj_agy, "board", "init", "--mcp-app", "on", "--json", ng_home=self.ng_home)
        self.assertEqual(cp_agy.returncode, 0, cp_agy.stderr + cp_agy.stdout)
        data_agy = json.loads(cp_agy.stdout)
        self.assertTrue(data_agy["board"]["mcp_app"])
        self.assertNotIn("warnings", data_agy)

    def test_board_url_no_token_and_prompt_preview_cli(self) -> None:
        from ngpowers.board.server import create_board_server, remove_board_runtime
        from ngpowers.sdlc.backlog_engine import add_backlog_item

        proj = self.tmp / "proj_url_preview"
        (proj / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (proj / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\nproject:\n  name: demo-preview\nprofile:\n  lifecycle_scope: e2e\n  addons: [board]\nboard:\n  enabled: true\n",
            encoding="utf-8",
        )
        db_path = str(proj / ".ngpowers" / "state.db")
        with StateDB(db_path) as db:
            db.create_item(
                task_id="NGP-10",
                item_type="task",
                title="Add retry backoff",
                description="Use jittered retries for orders-api.",
                service_id="orders-api",
                status="planned",
            )
        bl_item = add_backlog_item(
            title="Reduce checkout latency",
            service_id="orders-api",
            hypothesis="Cache pricing lookup for 60s.",
            project_root=str(proj),
            db_path=db_path,
        )
        bl_id = bl_item["item_id"]

        server, _url, _tok = create_board_server(str(proj), host="127.0.0.1", port=0, db_path=db_path, write_runtime=True)
        try:
            cp_raw = _run_cli(proj, "board", "url", "--json", ng_home=self.ng_home)
            self.assertEqual(cp_raw.returncode, 0, cp_raw.stderr + cp_raw.stdout)
            raw_data = json.loads(cp_raw.stdout)
            self.assertTrue(raw_data["running"])
            self.assertIn("?token=", raw_data["url"])

            cp_clean_json = _run_cli(proj, "board", "url", "--no-token", "--json", ng_home=self.ng_home)
            self.assertEqual(cp_clean_json.returncode, 0, cp_clean_json.stderr + cp_clean_json.stdout)
            clean_data = json.loads(cp_clean_json.stdout)
            self.assertTrue(clean_data["running"])
            self.assertNotIn("token=", clean_data["url"])

            cp_clean_txt = _run_cli(proj, "board", "url", "--no-token", ng_home=self.ng_home)
            self.assertEqual(cp_clean_txt.returncode, 0, cp_clean_txt.stderr + cp_clean_txt.stdout)
            self.assertTrue(cp_clean_txt.stdout.strip().startswith("http://127.0.0.1:"))
            self.assertNotIn("token=", cp_clean_txt.stdout)
        finally:
            server.stop_event.set()
            server.server_close()
            remove_board_runtime(str(proj))

        cp_task_json = _run_cli(proj, "prompt", "preview", "--task", "NGP-10", "--json", ng_home=self.ng_home)
        self.assertEqual(cp_task_json.returncode, 0, cp_task_json.stderr + cp_task_json.stdout)
        task_pv = json.loads(cp_task_json.stdout)
        self.assertEqual(task_pv["status"], "success")
        self.assertIn("Add retry backoff", task_pv["prompt"])
        self.assertTrue(task_pv["readiness"]["has_description"])

        cp_task_txt = _run_cli(proj, "prompt", "preview", "--task", "NGP-10", ng_home=self.ng_home)
        self.assertEqual(cp_task_txt.returncode, 0, cp_task_txt.stderr + cp_task_txt.stdout)
        self.assertIn("## ", cp_task_txt.stdout)
        self.assertIn("Add retry backoff", cp_task_txt.stdout)
        self.assertFalse(cp_task_txt.stdout.lstrip().startswith("{"))

        cp_bl = _run_cli(proj, "prompt", "preview", "--backlog-item", bl_id, "--lang", "ru", "--json", ng_home=self.ng_home)
        self.assertEqual(cp_bl.returncode, 0, cp_bl.stderr + cp_bl.stdout)
        bl_pv = json.loads(cp_bl.stdout)
        self.assertIn("## Роль и контракт", bl_pv["prompt"])
        self.assertIn("Reduce checkout latency", bl_pv["prompt"])

        cp_adhoc = _run_cli(
            proj,
            "prompt",
            "preview",
            "--title",
            "Ad-hoc task",
            "--description",
            "Check retry",
            "--service",
            "orders-api",
            "--json",
            ng_home=self.ng_home,
        )
        self.assertEqual(cp_adhoc.returncode, 0, cp_adhoc.stderr + cp_adhoc.stdout)
        adhoc_pv = json.loads(cp_adhoc.stdout)
        self.assertIn("Ad-hoc task", adhoc_pv["prompt"])
        self.assertIn("orders-api", adhoc_pv["prompt"])

        cp_miss = _run_cli(proj, "prompt", "preview", "--task", "NGP-MISSING", "--json", ng_home=self.ng_home)
        self.assertEqual(cp_miss.returncode, 1, cp_miss.stdout)
        self.assertEqual(json.loads(cp_miss.stdout)["error"], "NOT_FOUND")

        cp_empty = _run_cli(proj, "prompt", "preview", "--json", ng_home=self.ng_home)
        self.assertEqual(cp_empty.returncode, 2, cp_empty.stdout)
        self.assertEqual(json.loads(cp_empty.stdout)["error"], "INVALID_INPUT")


if __name__ == "__main__":
    unittest.main()

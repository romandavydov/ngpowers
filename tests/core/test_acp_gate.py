import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ngpowers.core import acp_gate
from ngpowers.core import state_db


class TestACPGate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ngp_acp_")
        self.addCleanup(self.tmp.cleanup)
        self.proj = os.path.join(self.tmp.name, "proj")
        os.makedirs(os.path.join(self.proj, ".ngpowers"), exist_ok=True)
        self.db_path = os.path.join(self.proj, ".ngpowers", "state.db")
        state_db.StateDB(self.db_path).close()

    def _write_pslc_config(self, envs_yaml: str) -> None:
        cfg_path = os.path.join(self.proj, ".ngpowers", "config.yml")
        with open(cfg_path, "w", encoding="utf-8") as f:
            f.write('version: "2.0"\npslc:\n  environments:\n' + envs_yaml)

    def test_required_autonomy_and_scope_normalization(self):
        self.assertEqual(acp_gate._required_autonomy("read_logs", "reversible"), "R0")
        self.assertEqual(acp_gate._required_autonomy("diagnose_cpu", "reversible"), "R1")
        self.assertEqual(acp_gate._required_autonomy("patch_cfg", "reversible"), "R2")
        self.assertEqual(acp_gate._required_autonomy("restart_pod", "reversible"), "R3")
        self.assertEqual(acp_gate._required_autonomy("deploy_app", "reversible"), "R4")
        self.assertEqual(acp_gate._required_autonomy("migrate_db", "reversible"), "R5")
        self.assertEqual(acp_gate._required_autonomy("custom_unknown_op", "reversible"), "R2")
        # Irreversible overrides even low-risk read actions to R5
        self.assertEqual(acp_gate._required_autonomy("read_logs", "irreversible"), "R5")

        self.assertEqual(acp_gate._normalize_kill_scope(""), "global")
        self.assertEqual(acp_gate._normalize_kill_scope("global"), "global")
        self.assertEqual(acp_gate._normalize_kill_scope("ALL"), "global")
        self.assertEqual(acp_gate._normalize_kill_scope("*"), "global")
        self.assertEqual(acp_gate._normalize_kill_scope("  sre-bot  "), "sre-bot")

    def test_kill_switch_scoped_revoke_and_restore_without_explicit_db_path(self):
        # Omit db_path so project_root resolution is genuinely exercised
        self.assertIsNone(acp_gate.is_kill_switch_active(scope="ops", target_env="stage", project_root=self.proj))

        rev = acp_gate.revoke_kill_switch(scope="stage", reason="Freeze", revoked_by="lead", project_root=self.proj)
        self.assertEqual(rev["status"], "revoked")
        self.assertEqual(rev["scope"], "stage")

        # Active for target_env="stage", inactive for target_env="local"
        ks_stage = acp_gate.is_kill_switch_active(scope="ops", target_env="stage", project_root=self.proj)
        self.assertIsNotNone(ks_stage)
        self.assertEqual(ks_stage["scope"], "stage")
        self.assertIsNone(acp_gate.is_kill_switch_active(scope="ops", target_env="local", project_root=self.proj))

        denied = acp_gate.evaluate_acp_action("ops", "read_logs", "svc", target_env="stage", project_root=self.proj)
        self.assertEqual(denied["decision"], "DENY")
        self.assertIn("Kill-switch active", denied["reason"])

        # Restore must actually persist (kills commit=True -> False) and re-allow actions
        restored = acp_gate.restore_kill_switch(scope="stage", restored_by="lead", project_root=self.proj)
        self.assertEqual(restored["status"], "restored")
        self.assertIsNone(acp_gate.is_kill_switch_active(scope="ops", target_env="stage", project_root=self.proj))

        allowed = acp_gate.evaluate_acp_action("ops", "read_logs", "svc", target_env="stage", project_root=self.proj)
        self.assertEqual(allowed["decision"], "ALLOW")

        # restore_kill_switch rejects empty and automated agent identities
        acp_gate.revoke_kill_switch(scope="stage", reason="Freeze2", revoked_by="lead", project_root=self.proj)
        bad_empty = acp_gate.restore_kill_switch(scope="stage", restored_by="   ", project_root=self.proj)
        self.assertEqual(bad_empty["status"], "error")
        bad_agent = acp_gate.restore_kill_switch(scope="stage", restored_by="agent", project_root=self.proj)
        self.assertEqual(bad_agent["status"], "error")
        self.assertIsNotNone(acp_gate.is_kill_switch_active(scope="ops", target_env="stage", project_root=self.proj))
        ok_human = acp_gate.restore_kill_switch(scope="stage", restored_by="lead", project_root=self.proj)
        self.assertEqual(ok_human["status"], "restored")

    def test_autonomy_boundaries_hitl_rollback_and_prod_irreversible(self):
        self._write_pslc_config(
            "    dev_auto:\n"
            "      max_autonomy: R2\n"
            "      hitl_required: false\n"
            "      require_rollback_plan: false\n"
            "    dev_hitl:\n"
            "      max_autonomy: R3\n"
            "      hitl_required: true\n"
            "      require_rollback_plan: false\n"
            "    dev_rollback:\n"
            "      max_autonomy: R3\n"
            "      hitl_required: false\n"
            "      require_rollback_plan: true\n"
            "    stage:\n"
            "      max_autonomy: R2\n"
            "      hitl_required: false\n"
            "      require_rollback_plan: false\n"
            "    prod:\n"
            "      max_autonomy: R2\n"
            "      hitl_required: true\n"
            "      require_rollback_plan: true\n"
        )

        # Exact boundary req_rank == max_rank (R2 == R2) -> ALLOW (kills > vs >=)
        r_eq = acp_gate.evaluate_acp_action("agent", "patch_cfg", "svc", target_env="dev_auto", project_root=self.proj)
        self.assertEqual(r_eq["decision"], "ALLOW")

        # req_rank > max_rank (R3 > R2) reversible -> REQUIRE_HITL
        r_above = acp_gate.evaluate_acp_action("agent", "restart_pod", "svc", target_env="dev_auto", project_root=self.proj)
        self.assertEqual(r_above["decision"], "REQUIRE_HITL")

        # hitl_required=True: R1 (diagnose) -> ALLOW, R2 (patch) -> REQUIRE_HITL (kills >= 2 vs > 2 and and vs or)
        r_r1 = acp_gate.evaluate_acp_action("agent", "diagnose_cpu", "svc", target_env="dev_hitl", project_root=self.proj)
        self.assertEqual(r_r1["decision"], "ALLOW")
        r_r2 = acp_gate.evaluate_acp_action("agent", "patch_cfg", "svc", target_env="dev_hitl", project_root=self.proj)
        self.assertEqual(r_r2["decision"], "REQUIRE_HITL")

        # require_rollback_plan=True, hitl_required=False:
        # R1 without rollback -> ALLOW; R2 without rollback -> REQUIRE_HITL; R2 with rollback -> ALLOW
        r_rb_r1 = acp_gate.evaluate_acp_action("agent", "diagnose_cpu", "svc", target_env="dev_rollback", project_root=self.proj)
        self.assertEqual(r_rb_r1["decision"], "ALLOW")
        r_rb_missing = acp_gate.evaluate_acp_action("agent", "patch_cfg", "svc", target_env="dev_rollback", rollback_plan="   ", project_root=self.proj)
        self.assertEqual(r_rb_missing["decision"], "REQUIRE_HITL")
        r_rb_present = acp_gate.evaluate_acp_action("agent", "patch_cfg", "svc", target_env="dev_rollback", rollback_plan="git revert HEAD", project_root=self.proj)
        self.assertEqual(r_rb_present["decision"], "ALLOW")
        self.assertEqual(r_rb_present["rollback_plan"], "git revert HEAD")

        # Irreversible above ceiling in prod -> DENY, but in stage -> REQUIRE_HITL (kills target_env == "prod" -> !=)
        r_prod_irrev = acp_gate.evaluate_acp_action(
            "agent", "drop_table", "users", target_env="prod", reversibility="irreversible", project_root=self.proj
        )
        self.assertEqual(r_prod_irrev["decision"], "DENY")
        r_stage_irrev = acp_gate.evaluate_acp_action(
            "agent", "drop_table", "users", target_env="stage", reversibility="irreversible", project_root=self.proj
        )
        self.assertEqual(r_stage_irrev["decision"], "REQUIRE_HITL")

        # Unknown env fallback defaults to hitl_required=True for R2
        r_unknown = acp_gate.evaluate_acp_action("agent", "patch_cfg", "svc", target_env="mystery", project_root=self.proj)
        self.assertEqual(r_unknown["decision"], "REQUIRE_HITL")

        # Prod env with ceiling R5 allows irreversible R5 to go to HITL (kills line 159 > vs >=)
        self._write_pslc_config(
            "    prod:\n"
            "      max_autonomy: R5\n"
            "    bare_stage:\n"
            "      max_autonomy: R3\n"
        )
        r_prod_r5 = acp_gate.evaluate_acp_action(
            "agent", "drop_table", "users", target_env="prod", reversibility="irreversible", project_root=self.proj
        )
        self.assertEqual(r_prod_r5["decision"], "REQUIRE_HITL")

        # Missing hitl_required/require_rollback_plan keys default to True ONLY in prod, False in non-prod (kills lines 155-156)
        r_bare_stage = acp_gate.evaluate_acp_action(
            "agent", "patch_cfg", "svc", target_env="bare_stage", params={"note": "café"}, project_root=self.proj
        )
        self.assertEqual(r_bare_stage["decision"], "ALLOW")

        db = state_db.StateDB(self.db_path)
        details_row = db.run_query(
            "SELECT details_json FROM acp_audit_log WHERE action_id = ?;",
            (r_bare_stage["action_id"],),
            fetch_all=False,
        )
        self.assertIsNotNone(details_row)
        self.assertIn("café", details_row[0])

    def test_approve_hitl_token_and_post_action_verify_edges(self):
        # Error paths
        self.assertEqual(acp_gate.approve_hitl_token("", "sre", project_root=self.proj)["status"], "error")
        self.assertEqual(acp_gate.approve_hitl_token("   ", "sre", project_root=self.proj)["status"], "error")
        self.assertEqual(acp_gate.approve_hitl_token("HITL-MISSING", "sre", project_root=self.proj)["status"], "error")

        res = acp_gate.evaluate_acp_action("agent", "restart_svc", "api", target_env="prod", project_root=self.proj)
        token = res["approval_token"]
        self.assertTrue(token.startswith("HITL-"))

        # Empty approver rejected
        self.assertEqual(acp_gate.approve_hitl_token(token, "   ", project_root=self.proj)["status"], "error")

        # Valid approval updates decision & rollback_plan in DB
        ok = acp_gate.approve_hitl_token(token, "sre-lead", rollback_plan="helm rollback", project_root=self.proj)
        self.assertEqual(ok["status"], "approved")
        self.assertEqual(ok["approved_by"], "sre-lead")

        db = state_db.StateDB(self.db_path)
        row = db.run_query(
            "SELECT decision, approved_by, rollback_plan FROM acp_audit_log WHERE action_id = ?;",
            (res["action_id"],),
            fetch_all=False,
        )
        self.assertEqual(row, ("ALLOW", "sre-lead", "helm rollback"))

        # post_action_verify: default passed=None -> verified_ok and persisted in DB
        v_default = acp_gate.post_action_verify(res["action_id"], project_root=self.proj)
        self.assertEqual(v_default["post_verify_status"], "verified_ok")
        self.assertTrue(v_default["passed"])
        v_row = db.run_query(
            "SELECT post_verify_status FROM acp_audit_log WHERE action_id = ?;",
            (res["action_id"],),
            fetch_all=False,
        )
        self.assertEqual(v_row, ("verified_ok",))

        # post_action_verify: explicit False, explicit True, and command execution
        v_fail = acp_gate.post_action_verify(res["action_id"], passed=False, project_root=self.proj)
        self.assertEqual(v_fail["post_verify_status"], "verified_failed")
        self.assertFalse(v_fail["passed"])

        v_cmd_ok = acp_gate.post_action_verify(
            res["action_id"], verify_cmd=f'"{sys.executable}" -c "print(123)"', project_root=self.proj
        )
        self.assertEqual(v_cmd_ok["post_verify_status"], "verified_ok")
        self.assertTrue(v_cmd_ok["passed"])
        self.assertIn("123", v_cmd_ok["output"])

        v_cmd_fail = acp_gate.post_action_verify(
            res["action_id"], verify_cmd=f'"{sys.executable}" -c "import sys; sys.exit(1)"', project_root=self.proj
        )
        self.assertEqual(v_cmd_fail["post_verify_status"], "verified_failed")
        self.assertFalse(v_cmd_fail["passed"])

        # post_action_verify enforces shell=False and rejects standalone shell operators.
        from unittest import mock
        with mock.patch("ngpowers.core.acp_gate.subprocess.run", wraps=acp_gate.subprocess.run) as mock_run:
            v_ok_no_shell = acp_gate.post_action_verify(
                res["action_id"], verify_cmd=f'"{sys.executable}" -c "import sys; print(456)"', project_root=self.proj
            )
            self.assertTrue(v_ok_no_shell["passed"])
            self.assertFalse(mock_run.call_args.kwargs.get("shell"))

        for bad_cmd in ("echo ok && echo bad", "echo ok ; echo bad"):
            with mock.patch("ngpowers.core.acp_gate.subprocess.run") as mock_run_bad:
                v_bad = acp_gate.post_action_verify(res["action_id"], verify_cmd=bad_cmd, project_root=self.proj)
                self.assertEqual(v_bad["post_verify_status"], "verified_failed")
                self.assertFalse(v_bad["passed"])
                mock_run_bad.assert_not_called()

        v_echo = acp_gate.post_action_verify(res["action_id"], verify_cmd="echo healthy", project_root=self.proj)
        self.assertTrue(v_echo["passed"])
        self.assertEqual(v_echo["post_verify_status"], "verified_ok")
        self.assertIn("healthy", v_echo["output"])

        # Secret redaction on post_action_verify output
        v_secret = acp_gate.post_action_verify(
            res["action_id"],
            verify_cmd=f'"{sys.executable}" -c "print(\'Bearer mySuperSecretToken123456\')"',
            project_root=self.proj,
        )
        self.assertTrue(v_secret["passed"])
        self.assertNotIn("mySuperSecretToken123456", v_secret["output"])
        self.assertIn("[REDACTED_BEARER]", v_secret["output"])

    def test_parse_safe_argv_mutating_classification_agent_approver_and_force_hitl(self):
        # Safe argv parsing
        argv_ok, err_ok = acp_gate.parse_safe_argv(f'"{sys.executable}" -c "import sys; print(1)"')
        self.assertEqual(err_ok, "")
        self.assertEqual(argv_ok[1:], ["-c", "import sys; print(1)"])

        for bad in (
            "echo ok && whoami",
            "echo ok ; whoami",
            "echo ok | cat",
            "echo $(id)",
            "echo `id`",
            "echo ok;rm",
            "echo ok\nwhoami",
        ):
            parsed, err = acp_gate.parse_safe_argv(bad)
            self.assertIsNone(parsed, f"Expected rejected cmd: {bad}")
            self.assertTrue(err, f"Expected error message for: {bad}")

        from unittest import mock
        for fake_os in ("posix", "nt"):
            with mock.patch("ngpowers.core.acp_policy.os.name", fake_os):
                argv_x, err_x = acp_gate.parse_safe_argv('"/usr/bin/python3" -c "import sys; print(1)"')
                self.assertEqual(err_x, "", f"Unexpected error on os.name={fake_os}")
                self.assertEqual(argv_x, ["/usr/bin/python3", "-c", "import sys; print(1)"])
                argv_s, err_s = acp_gate.parse_safe_argv('"/usr/bin/python3" -c "print(\'Bearer mySuperSecretToken123456\')"')
                self.assertEqual(err_s, "", f"Unexpected error on os.name={fake_os}")
                self.assertEqual(len(argv_s), 3)
                for bad in (
                    "echo ok && whoami",
                    "echo ok ; whoami",
                    "echo ok | cat",
                    "echo $(id)",
                    "echo `id`",
                    "echo ok;rm",
                    "echo ok\nwhoami",
                ):
                    parsed, err = acp_gate.parse_safe_argv(bad)
                    self.assertIsNone(parsed, f"Expected rejected cmd on {fake_os}: {bad}")
                    self.assertTrue(err, f"Expected error message on {fake_os}: {bad}")

        # runbook_engine read-only actions are non-mutating
        self.assertFalse(acp_gate.is_mutating_script_call("ngpowers.ops.runbook_engine", ["list"]))
        self.assertFalse(acp_gate.is_mutating_script_call("ngpowers.ops.runbook_engine", ["exec", "--id", "base-service-restart", "--dry-run"]))
        self.assertTrue(acp_gate.is_mutating_script_call("ngpowers.ops.runbook_engine", ["exec", "--id", "base-service-restart"]))
        self.assertTrue(acp_gate.is_mutating_script_call("ngpowers.ops.runbook_engine", ["propose", "--id", "dyn-x", "--cmd", "echo ok"]))
        self.assertTrue(acp_gate.is_mutating_script_call("ngpowers.ops.runbook_engine", ["approve", "--id", "dyn-x", "--approver", "sre-lead"]))

        # force_hitl binds token to actual target_env (local/stage), not hardcoded prod
        forced = acp_gate.evaluate_acp_action(
            "agent", "patch_service", "orders-api", target_env="local", force_hitl=True, project_root=self.proj
        )
        self.assertEqual(forced["decision"], "REQUIRE_HITL")
        self.assertIn("forced_hitl=True", forced["reason"])
        tok = forced["approval_token"]

        # Agent-identity approvers are rejected
        for bot_name in ("agent", "AI", "bot", "ngpowers"):
            bad_app = acp_gate.approve_hitl_token(tok, bot_name, project_root=self.proj)
            self.assertEqual(bad_app["status"], "error", f"Expected rejection for approver={bot_name}")

        # Human approval + verify against actual local env succeeds
        good_app = acp_gate.approve_hitl_token(tok, "sre-lead", project_root=self.proj)
        self.assertEqual(good_app["status"], "approved")
        self.assertEqual(good_app["target_env"], "local")
        ver = acp_gate.verify_hitl_token(tok, "orders-api", "local", expected_action="patch_service", project_root=self.proj)
        self.assertTrue(ver["valid"], ver)

    def test_cli_main_dispatch_and_exit_codes(self):
        import io
        from unittest import mock

        old_proj = os.environ.get("PROJECT_ROOT")
        os.environ["PROJECT_ROOT"] = self.proj
        try:
            def _run_cli(argv):
                buf = io.StringIO()
                code = 0
                with mock.patch.object(sys, "argv", ["acp_gate.py", *argv]), mock.patch("sys.stdout", buf):
                    try:
                        acp_gate.main()
                    except SystemExit as exc:
                        code = int(exc.code or 0)
                return code, buf.getvalue()

            code, out = _run_cli(["check", "--op", "read_logs", "--env", "local"])
            self.assertEqual(code, 0)
            self.assertIn('"decision": "ALLOW"', out)

            code, out = _run_cli(["check", "--op", "drop_table", "--env", "prod", "--reversibility", "irreversible"])
            self.assertEqual(code, 1)
            self.assertIn('"decision": "DENY"', out)

            code, out = _run_cli(["approve", "--token", "HITL-NOPE", "--approver", "sre"])
            self.assertEqual(code, 1)
            self.assertIn('"status": "error"', out)

            code, out = _run_cli(["revoke", "--scope", "global"])
            self.assertEqual(code, 0)
            self.assertIn("Manual emergency revoke", out)

            code, out = _run_cli(["restore", "--scope", "global"])
            self.assertEqual(code, 1)
            self.assertIn('"status": "error"', out)

            code, out = _run_cli(["restore", "--scope", "global", "--approver", "alice"])
            self.assertEqual(code, 0)
            self.assertIn('"status": "restored"', out)

            code, out = _run_cli(["verify", "--action-id", "ACT-1", "--verify-cmd", f'"{sys.executable}" -c "import sys; sys.exit(1)"'])
            self.assertEqual(code, 1)
            self.assertIn('"passed": false', out)
        finally:
            if old_proj is None:
                os.environ.pop("PROJECT_ROOT", None)
            else:
                os.environ["PROJECT_ROOT"] = old_proj

    def test_extract_target_env_and_scoped_stage_kill_switch_on_cli_and_mcp(self):
        import subprocess
        from unittest import mock
        from ngpowers.mcp import server as mcp_server

        self.assertEqual(acp_gate.extract_target_env_from_args(["--env", "stage"]), "stage")
        self.assertEqual(acp_gate.extract_target_env_from_args(["--env=STAGE"]), "stage")
        self.assertEqual(acp_gate.extract_target_env_from_args(["--task", "T-1"]), "")
        self.assertEqual(acp_gate.extract_target_env_from_args(["--env", "--json"]), "")

        acp_gate.revoke_kill_switch(scope="stage", reason="Stage GameDay", project_root=self.proj)
        env = {**os.environ, "FRAMEWORK_ROOT": str(ROOT), "PROJECT_ROOT": self.proj, "PYTHONPATH": str(ROOT)}
        old_proj = os.environ.get("PROJECT_ROOT")
        os.environ["PROJECT_ROOT"] = self.proj
        try:
            # CLI blocks mutating command targeting --env stage
            blk_cli = subprocess.run(
                [sys.executable, "-m", "ngpowers", "incident", "open", "--service", "orders-api", "--env", "stage", "--title", "test"],
                cwd=self.proj, env=env, capture_output=True, text=True,
            )
            self.assertNotEqual(blk_cli.returncode, 0)
            self.assertIn("ACP BLOCKED", blk_cli.stderr)

            # CLI allows mutating command targeting --env local
            ok_local = subprocess.run(
                [sys.executable, "-m", "ngpowers", "incident", "open", "--service", "orders-api", "--env", "local", "--title", "local-ok"],
                cwd=self.proj, env=env, capture_output=True, text=True,
            )
            self.assertEqual(ok_local.returncode, 0, ok_local.stderr)

            # MCP blocks --env stage, allows --env local and non-env commands
            with mock.patch.object(mcp_server, "get_project_root", return_value=self.proj):
                blk_mcp = mcp_server.ngpowers_cli("incident", ["open", "--service", "orders-api", "--env", "stage", "--title", "test"])
                self.assertIn("ACP BLOCKED", blk_mcp)
                fake_ok = subprocess.CompletedProcess(args=[], returncode=0, stdout='{"ok": true}', stderr="")
                with mock.patch.object(mcp_server.subprocess, "run", return_value=fake_ok):
                    self.assertEqual(
                        mcp_server.ngpowers_cli("incident", ["open", "--service", "orders-api", "--env", "local", "--title", "ok"]),
                        '{"ok": true}',
                    )
                    self.assertEqual(
                        mcp_server.ngpowers_cli("checkpoint", ["--task", "T-1"]),
                        '{"ok": true}',
                    )
        finally:
            acp_gate.restore_kill_switch(scope="stage", project_root=self.proj)
            if old_proj is None:
                os.environ.pop("PROJECT_ROOT", None)
            else:
                os.environ["PROJECT_ROOT"] = old_proj


if __name__ == "__main__":
    unittest.main()

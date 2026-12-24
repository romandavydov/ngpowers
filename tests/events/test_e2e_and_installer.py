import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import ngpowers.events.cli as event_cli
import ngpowers.events.config as event_config
import ngpowers.cli.installer as install_agent_env
import ngpowers.core.config as load_config


class TestEventsE2EAndInstaller(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        subprocess.run(["git", "init"], cwd=self.root, capture_output=True, check=True)
        # Create a minimal service without version publishing to trigger Release-Visibility Audit
        src_dir = os.path.join(self.root, "app")
        os.makedirs(src_dir, exist_ok=True)
        with open(os.path.join(src_dir, "server.py"), "w", encoding="utf-8") as f:
            f.write("def start():\n    return 'running'\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_modular_installer_events_on_and_off_preserves_state_db(self):
        # 1. Install plain pdlc-lite WITHOUT events -> no events skills mounted
        res_off0 = install_agent_env.install_ngpowers(
            self.root,
            selected_envs=["cursor"],
            install_cli=False,
            preset="pdlc-lite",
            quiet=True,
        )
        self.assertNotIn("ngpowers-events-setup", res_off0["enabled_skills"])
        self.assertNotIn("ngpowers-events-ops", res_off0["enabled_skills"])

        # 2. Reconfigure with --events on -> orthogonal events skills mounted on top of pdlc-lite!
        res_on = install_agent_env.install_ngpowers(
            self.root,
            selected_envs=["cursor"],
            install_cli=False,
            quiet=True,
            events_toggle="on",
        )
        self.assertIn("ngpowers-events-setup", res_on["enabled_skills"])
        self.assertIn("ngpowers-events-ops", res_on["enabled_skills"])
        self.assertTrue(os.path.exists(os.path.join(self.root, ".cursor", "skills", "ngpowers-events-setup")))
        self.assertTrue(load_config.get_events_config(self.root)["enabled"])

        # Seed a record in state.db so we verify --events off never wipes history
        ev_init = event_cli.run_events_init_wizard(self.root, interactive=False)
        self.assertEqual(ev_init["status"], "initialized")
        self.assertTrue(ev_init["validation"]["valid"])
        self.assertEqual(ev_init["simulation"]["burst_input"], 1000)
        self.assertEqual(ev_init["simulation"]["burst_collapsed_groups"], 1)
        self.assertTrue(ev_init["simulation"]["injection_sanitized"])
        self.assertGreaterEqual(ev_init["simulation"]["doctor_zombies_caught"], 1)

        # Verify .env.example contains placeholder keys and ZERO secrets
        env_ex = Path(ev_init["env_example_path"]).read_text(encoding="utf-8")
        self.assertIn("NGP_LLM_API_KEY=", env_ex)
        self.assertNotIn("sk-", env_ex)

        # Verify Release-Visibility Audit detected missing version in app/server.py
        rv = ev_init["env_detected"]["release_visibility"]
        self.assertTrue(any(r["release_tracking_mode"] == "timestamp_fallback" for r in rv))

        # 3. Reconfigure with --events off -> cleanly removes events skills while preserving state.db!
        res_off1 = install_agent_env.install_ngpowers(
            self.root,
            selected_envs=["cursor"],
            install_cli=False,
            quiet=True,
            events_toggle="off",
        )
        self.assertNotIn("ngpowers-events-setup", res_off1["enabled_skills"])
        self.assertNotIn("ngpowers-events-ops", res_off1["enabled_skills"])
        self.assertFalse(os.path.exists(os.path.join(self.root, ".cursor", "skills", "ngpowers-events-setup")))
        self.assertFalse(load_config.get_events_config(self.root)["enabled"])
        self.assertTrue(os.path.isfile(os.path.join(self.root, ".ngpowers", "state.db")))

    def test_interactive_grill_me_wizard_flow_with_mail_untrusted_cap(self):
        answers = iter([
            "daemon",               # mode
            "auto_respawn_on_ide",  # wake_policy
            "yes",                  # shadow_mode
            "mail_imap",            # source kind (untrusted!)
            "imap.team.test",       # imap host
            "ide_inbox",            # l3 strategy
            "http://127.0.0.1:11434/v1",
            "4.0",                  # daily budget
            "L3_solve",             # user tries L3 on untrusted mail -> wizard caps to L2_analyze!
        ])
        res = event_cli.run_events_init_wizard(
            self.root,
            interactive=True,
            input_fn=lambda _prompt: next(answers),
        )
        self.assertEqual(res["status"], "initialized")
        self.assertTrue(res["validation"]["valid"])
        cfg = load_config.get_events_config(self.root)
        self.assertEqual(cfg["sources"][0]["type"], "mail_imap")
        self.assertEqual(cfg["sources"][0]["trust_level"], "untrusted")
        self.assertEqual(cfg["rules"][0]["action_tier"], "L2_analyze")
        self.assertEqual(cfg["daemon"]["wake_policy"], "auto_respawn_on_ide")
        self.assertTrue(cfg["shadow_mode"])

    def test_interactive_wizard_custom_pipe_sets_untrusted_and_caps_tier(self):
        answers = iter([
            "daemon",               # mode
            "auto_respawn_on_ide",  # wake_policy
            "yes",                  # shadow_mode
            "custom_pipe",          # source kind (untrusted by default)
            "python collector.py",  # shell-free NDJSON command
            "ide_inbox",            # l3 strategy
            "http://127.0.0.1:11434/v1",
            "5.0",                  # daily budget
            "L3_solve",             # untrusted custom_pipe must be capped to L2_analyze
        ])
        res = event_cli.run_events_init_wizard(
            self.root,
            interactive=True,
            input_fn=lambda _prompt: next(answers),
        )
        self.assertEqual(res["status"], "initialized")
        self.assertTrue(res["validation"]["valid"], f"Unexpected errors: {res['validation']['errors']}")
        cfg = load_config.get_events_config(self.root)
        self.assertEqual(cfg["sources"][0]["type"], "custom_pipe")
        self.assertEqual(cfg["sources"][0]["cmd"], "python collector.py")
        self.assertEqual(cfg["sources"][0]["trust_level"], "untrusted")
        self.assertEqual(cfg["rules"][0]["action_tier"], "L2_analyze")

    def test_interactive_wizard_l4_deploy_nonprod_and_l5_invalid_returns_validation_failed(self):
        answers_l4 = iter([
            "daemon",
            "auto_respawn_on_ide",
            "yes",
            "local_inbox",
            "ide_inbox",
            "http://127.0.0.1:11434/v1",
            "5.0",
            "L4_deploy_nonprod",
            "kubectl apply -f k8s/stage.yaml",
            "kubectl rollout status deploy/app -n stage",
            "kubectl rollout undo deploy/app -n stage",
        ])
        res_l4 = event_cli.run_events_init_wizard(
            self.root,
            interactive=True,
            input_fn=lambda _prompt: next(answers_l4),
        )
        self.assertEqual(res_l4["status"], "initialized")
        self.assertTrue(res_l4["validation"]["valid"])
        cfg = load_config.get_events_config(self.root)
        self.assertEqual(cfg["rules"][0]["action_tier"], "L4_deploy_nonprod")
        self.assertIn("rollback_cmd", cfg["rules"][0]["deploy"])

        # Fresh dir for L5 invalid synthetic verify_cmd -> structured validation_failed (no raw ValueError)
        with tempfile.TemporaryDirectory() as root2:
            os.makedirs(os.path.join(root2, ".ngpowers"), exist_ok=True)
            answers_l5 = iter([
                "daemon",
                "auto_respawn_on_ide",
                "yes",
                "local_inbox",
                "ide_inbox",
                "http://127.0.0.1:11434/v1",
                "5.0",
                "L5_deploy_prod",
                "pytest tests/e2e/",
                "kubectl apply -f k8s/prod.yaml",
                "kubectl rollout undo deploy/app -n prod",
                "release-owner",
            ])
            res_l5 = event_cli.run_events_init_wizard(
                root2,
                interactive=True,
                input_fn=lambda _prompt: next(answers_l5),
            )
            self.assertEqual(res_l5["status"], "validation_failed")
            self.assertFalse(res_l5["validation"]["valid"])
            self.assertTrue(any("pytest" in e for e in res_l5["validation"]["errors"]))

    def test_detect_events_environment_detects_workflows_docker_and_k8s(self):
        wf_dir = os.path.join(self.root, ".github", "workflows")
        os.makedirs(wf_dir, exist_ok=True)
        with open(os.path.join(wf_dir, "ci.yml"), "w", encoding="utf-8") as f:
            f.write("name: CI\n")
        with open(os.path.join(self.root, "Dockerfile"), "w", encoding="utf-8") as f:
            f.write("FROM python:3.12-slim\n")
        os.makedirs(os.path.join(self.root, "k8s"), exist_ok=True)

        env = event_cli.detect_events_environment(self.root, create_proposals=False)
        self.assertTrue(env["has_github_dir"])
        self.assertTrue(env["has_github_workflows"])
        self.assertTrue(env["has_docker"])
        self.assertTrue(env["has_kubernetes"])

        from ngpowers.events.store import EventStore
        store = EventStore(project_root=self.root)
        self.assertEqual(len(store.list_proposals(status="PENDING")), 0)

    def test_reference_template_events_config_passes_fail_closed_validator(self):
        import yaml
        tpl_path = ROOT / "templates" / "events_config.yml"
        data = yaml.safe_load(tpl_path.read_text(encoding="utf-8"))
        rep = event_config.validate_events_config(data["events"])
        self.assertTrue(rep["valid"], f"Template validation errors: {rep['errors']}")


if __name__ == "__main__":
    unittest.main()

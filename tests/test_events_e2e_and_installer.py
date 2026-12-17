import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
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

    def test_reference_template_events_config_passes_fail_closed_validator(self):
        import yaml
        tpl_path = ROOT / "templates" / "events_config.yml"
        data = yaml.safe_load(tpl_path.read_text(encoding="utf-8"))
        rep = event_config.validate_events_config(data["events"])
        self.assertTrue(rep["valid"], f"Template validation errors: {rep['errors']}")


if __name__ == "__main__":
    unittest.main()

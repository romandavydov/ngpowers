#!/usr/bin/env python3
"""Tests for progressive-disclosure CLI help, groups, search, and typo hints."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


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


class TestCliHelpUx(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_help_ux_"))
        self.ng_home = self.tmp / "ng_home"
        self.ng_home.mkdir(parents=True, exist_ok=True)
        self.uninit_dir = self.tmp / "empty_proj"
        self.uninit_dir.mkdir(parents=True, exist_ok=True)
        self.cfg_dir = self.tmp / "cfg_proj"
        (self.cfg_dir / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (self.cfg_dir / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\nproject:\n  name: demo-payments\n",
            encoding="utf-8",
        )

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_default_and_help_flag_are_compact_and_clean(self):
        for args in ((), ("--help",), ("-h",), ("help",)):
            cp = _run_cli(self.cfg_dir, *args, ng_home=self.ng_home)
            self.assertEqual(cp.returncode, 0, f"args={args} stderr={cp.stderr}")
            lines = cp.stdout.strip().splitlines()
            self.assertLessEqual(len(lines), 45, f"Help too long ({len(lines)} lines) for {args}")
            self.assertIn("Common Commands:", cp.stdout)
            self.assertIn("Command Groups:", cp.stdout)
            self.assertIn("Global Options:", cp.stdout)
            self.assertNotIn("->", cp.stdout)
            self.assertNotIn(".py", cp.stdout)

    def test_project_context_banner_and_broken_yaml_resilience(self):
        cp_uninit = _run_cli(self.uninit_dir, ng_home=self.ng_home)
        self.assertEqual(cp_uninit.returncode, 0)
        self.assertIn("(not initialized)", cp_uninit.stdout)
        self.assertIn("ngpowers init", cp_uninit.stdout)

        cp_cfg = _run_cli(self.cfg_dir, ng_home=self.ng_home)
        self.assertEqual(cp_cfg.returncode, 0)
        self.assertIn("Project: demo-payments", cp_cfg.stdout)

        broken_dir = self.tmp / "broken_yaml"
        (broken_dir / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (broken_dir / ".ngpowers" / "config.yml").write_text(":::[broken_yaml", encoding="utf-8")
        cp_broken = _run_cli(broken_dir, "--help", ng_home=self.ng_home)
        self.assertEqual(cp_broken.returncode, 0, cp_broken.stderr)
        self.assertIn("Common Commands:", cp_broken.stdout)

    def test_help_all_shows_all_groups_without_py_leakage(self):
        for args in (("--help-all",), ("help", "--all"), ("--help", "--all")):
            cp = _run_cli(self.cfg_dir, *args, ng_home=self.ng_home)
            self.assertEqual(cp.returncode, 0, cp.stderr)
            for grp_title in (
                "Setup & Environment",
                "SDLC & Delivery",
                "Living Specifications (SDD)",
                "Quality, Testing & Triage",
                "Security & CISO",
                "Operations & AI-PSLC",
                "Observability & Events",
                "Context & Knowledge",
                "Internal & Agent Plumbing",
            ):
                self.assertIn(grp_title, cp.stdout)
            self.assertIn("(aliases:", cp.stdout)
            self.assertNotIn("->", cp.stdout)
            self.assertNotIn(".py", cp.stdout)

    def test_group_help_by_id_and_alias(self):
        cp_sec = _run_cli(self.cfg_dir, "help", "security", ng_home=self.ng_home)
        self.assertEqual(cp_sec.returncode, 0, cp_sec.stderr)
        self.assertIn("Security & CISO [security]", cp_sec.stdout)
        self.assertIn("security-scan", cp_sec.stdout)
        self.assertIn("triage-security", cp_sec.stdout)
        self.assertIn("Examples:", cp_sec.stdout)

        cp_alias = _run_cli(self.cfg_dir, "help", "sec", ng_home=self.ng_home)
        self.assertEqual(cp_alias.returncode, 0, cp_alias.stderr)
        self.assertEqual(cp_alias.stdout, cp_sec.stdout)

        cp_obs = _run_cli(self.cfg_dir, "help", "observability", ng_home=self.ng_home)
        self.assertEqual(cp_obs.returncode, 0, cp_obs.stderr)
        self.assertIn("events", cp_obs.stdout)
        self.assertIn("event-dashboard", cp_obs.stdout)

    def test_command_help_for_builtins_and_scripts(self):
        for cmd in ("doctor", "version", "list", "run", "help"):
            cp = _run_cli(self.cfg_dir, "help", cmd, ng_home=self.ng_home)
            self.assertEqual(cp.returncode, 0, f"help {cmd} failed: {cp.stderr}")
            self.assertIn(f"ngpowers {cmd}", cp.stdout)
            self.assertIn("Usage:", cp.stdout)

        for doc_args in (("help", "doctor"), ("doctor", "--help")):
            cp_doc = _run_cli(self.cfg_dir, *doc_args, ng_home=self.ng_home)
            self.assertEqual(cp_doc.returncode, 0, f"{doc_args} failed: {cp_doc.stderr}")
            self.assertIn("--qa", cp_doc.stdout)
            self.assertIn("--migrate-config", cp_doc.stdout)

        for cmd, canonical in (
            ("install", "install"),
            ("update", "update"),
            ("status", "status"),
            ("events", "events"),
            ("change", "change"),
            ("deslop", "check-doc-slop"),
        ):
            cp = _run_cli(self.cfg_dir, "help", cmd, ng_home=self.ng_home)
            self.assertEqual(cp.returncode, 0, f"help {cmd} failed: {cp.stderr}")
            self.assertIn(f"ngpowers {canonical}", cp.stdout)
            self.assertIn(f"usage: ngpowers {cmd}", cp.stdout.lower())
            self.assertNotIn("install_agent_env.py", cp.stdout)
            self.assertNotIn("change_risk.py", cp.stdout)

    def test_direct_help_flag_fixes_argparse_prog_name(self):
        for cmd in ("install", "update", "change", "triage-security"):
            cp = _run_cli(self.cfg_dir, cmd, "--help", ng_home=self.ng_home)
            self.assertEqual(cp.returncode, 0, f"{cmd} --help failed: {cp.stderr}")
            self.assertIn(f"usage: ngpowers {cmd}", cp.stdout.lower())

    def test_search_and_list_search(self):
        cp_drift = _run_cli(self.cfg_dir, "help", "--search", "drift", ng_home=self.ng_home)
        self.assertEqual(cp_drift.returncode, 0, cp_drift.stderr)
        self.assertIn("detect-drift", cp_drift.stdout)
        self.assertIn("traceability", cp_drift.stdout)

        cp_owasp = _run_cli(self.cfg_dir, "help", "search", "owasp", ng_home=self.ng_home)
        self.assertEqual(cp_owasp.returncode, 0, cp_owasp.stderr)
        self.assertIn("security-scan", cp_owasp.stdout)

        cp_none = _run_cli(self.cfg_dir, "help", "-s", "zzznotfound", ng_home=self.ng_home)
        self.assertEqual(cp_none.returncode, 0, cp_none.stderr)
        self.assertIn("No commands matched", cp_none.stdout)

        cp_list_help = _run_cli(self.cfg_dir, "list", "--help", ng_home=self.ng_home)
        self.assertEqual(cp_list_help.returncode, 0, cp_list_help.stderr)
        self.assertIn("--search", cp_list_help.stdout)

        cp_list_filter = _run_cli(self.cfg_dir, "list", "--search", "doctor", ng_home=self.ng_home)
        self.assertEqual(cp_list_filter.returncode, 0, cp_list_filter.stderr)
        self.assertIn("ngpowers.events.doctor", cp_list_filter.stdout)

    def test_typo_suggestions_on_unknown_command_and_help_target(self):
        cp_cmd = _run_cli(self.cfg_dir, "doctro", ng_home=self.ng_home)
        self.assertEqual(cp_cmd.returncode, 1)
        self.assertIn("Did you mean:", cp_cmd.stderr)
        self.assertIn("doctor", cp_cmd.stderr)

        cp_help = _run_cli(self.cfg_dir, "help", "doctro", ng_home=self.ng_home)
        self.assertEqual(cp_help.returncode, 1)
        self.assertIn("Did you mean:", cp_help.stderr)
        self.assertIn("doctor", cp_help.stderr)


if __name__ == "__main__":
    unittest.main()

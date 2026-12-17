import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ngpowers.quality import harness_eval
import ngpowers.cli.installer as install_agent_env
from ngpowers.ops import metrics_exporter


class TestHarnessEvalAndHealthMetrics(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ngp_he_")
        self.addCleanup(self.tmp.cleanup)
        self.ng_home = os.path.join(self.tmp.name, "ng_home")
        os.makedirs(self.ng_home, exist_ok=True)
        self._old_home = os.environ.get("NGPOWERS_HOME")
        os.environ["NGPOWERS_HOME"] = self.ng_home
        self.addCleanup(self._restore_home)

    def _restore_home(self):
        if self._old_home is None:
            os.environ.pop("NGPOWERS_HOME", None)
        else:
            os.environ["NGPOWERS_HOME"] = self._old_home

    def test_harness_eval_and_metrics_context_health(self):
        proj = os.path.join(self.tmp.name, "eval_proj")
        os.makedirs(proj, exist_ok=True)
        Path(proj, "app.py").write_text("def hello():\n    return 'hi'\n", encoding="utf-8")

        install_agent_env.install_ngpowers(
            proj,
            selected_envs=["antigravity"],
            install_cli=False,
            preset="pdlc-standard",
            quiet=True,
        )

        ev = harness_eval.run_harness_eval(proj)
        self.assertTrue(ev["passed"], ev)
        self.assertEqual(ev["score"], ev["max_score"])
        self.assertEqual(ev["custom_evals_count"], 0)
        chk_ids = {c["id"] for c in ev["checks"]}
        self.assertIn("mcp_compact_contract", chk_ids)
        self.assertIn("hooks_pretool_deny_ngpowers_rm", chk_ids)

        # Add custom project evals in .ngpowers/evals/sample.yml
        evals_dir = Path(proj, ".ngpowers", "evals")
        evals_dir.mkdir(parents=True, exist_ok=True)
        (evals_dir / "sample.yml").write_text(
            "cases:\n"
            "  - id: custom_app_budget\n"
            "    kind: file_budget\n"
            "    path: app.py\n"
            "    max_bytes: 500\n"
            "  - id: custom_hook_allow_readme\n"
            "    kind: hook_decision\n"
            "    event: PreToolUse\n"
            "    payload:\n"
            "      toolCall:\n"
            "        name: edit_file\n"
            "        args:\n"
            "          Path: README.md\n"
            "    expect_decision: allow\n"
            "  - id: custom_python_check\n"
            "    kind: command\n"
            f"    cmd: ['{sys.executable.replace(chr(92), '/')}', '-c', 'print(\"eval-ok\")']\n"
            "    expect_exit: 0\n"
            "    expect_stdout_contains: eval-ok\n",
            encoding="utf-8",
        )
        ev2 = harness_eval.run_harness_eval(proj)
        self.assertTrue(ev2["passed"], ev2)
        self.assertEqual(ev2["custom_evals_count"], 3)
        self.assertEqual(ev2["score"], ev2["max_score"])

        m = metrics_exporter.compute_metrics(project_root=proj)
        self.assertIn("context_health", m)
        self.assertEqual(m["context_health"]["mcp_mode"], "core")
        self.assertTrue(m["context_health"]["audit_passed"])

        html = metrics_exporter.to_html_report(m)
        self.assertIn("Context &amp; Harness Health", html)

        proc = subprocess.run(
            [sys.executable, "-m", "ngpowers.cli.main", "harness-selftest", "--project-root", proj, "--json"],
            capture_output=True,
            text=True,
            env={**os.environ, "FRAMEWORK_ROOT": str(ROOT), "PROJECT_ROOT": proj},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        cli_ev = json.loads(proc.stdout)
        self.assertTrue(cli_ev["passed"])
        self.assertEqual(cli_ev["custom_evals_count"], 3)


if __name__ == "__main__":
    unittest.main()

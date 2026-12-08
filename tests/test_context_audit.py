import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import context_audit
import install_agent_env
import learn_context


class TestContextAudit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ngp_ca_")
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

    def test_lean_antigravity_install_passes_strict_context_audit(self):
        proj = os.path.join(self.tmp.name, "clean_proj")
        os.makedirs(proj, exist_ok=True)
        Path(proj, "main.py").write_text("print('ok')\n", encoding="utf-8")

        install_agent_env.install_ngpowers(
            proj,
            selected_envs=["antigravity"],
            install_cli=False,
            preset="pdlc-standard",
            quiet=True,
        )
        rep = context_audit.audit_context(proj)
        self.assertTrue(rep["passed"], rep)
        self.assertEqual(rep["failures_count"], 0)
        self.assertEqual(rep["warnings_count"], 0, rep["warnings"])
        self.assertEqual(rep["metrics"]["mcp_mode"], "compact")
        self.assertLessEqual(rep["metrics"]["mcp_estimated_tool_count"], 13)
        self.assertLessEqual(rep["metrics"]["static_agents_count"], 4)
        self.assertNotIn("dead_skills", rep["metrics"])

    def test_context_audit_catches_bloat_broken_links_stale_memory_and_dead_tools(self):
        proj = os.path.join(self.tmp.name, "bloated_proj")
        os.makedirs(os.path.join(proj, ".ngpowers", "workspaces", "empty-wt"), exist_ok=True)
        os.makedirs(os.path.join(proj, ".agents", "agents"), exist_ok=True)
        for i in range(6):
            Path(proj, ".agents", "agents", f"ngpowers-role-{i}.md").write_text("# role\n", encoding="utf-8")

        Path(proj, "GEMINI.md").write_text(
            "# Rules\n[missing](file:///nonexistent/file.md)\n" + ("x" * 21000),
            encoding="utf-8",
        )
        Path(proj, "service_spec.md").write_text("# Spec\n" + ("a" * 31000), encoding="utf-8")
        learn_context.record_lesson("Stale", "Old info", last_verified="2020-01-01", project_root=proj)

        tel_path = os.path.join(proj, ".ngpowers", "telemetry.jsonl")
        with open(tel_path, "w", encoding="utf-8") as f:
            for _ in range(12):
                f.write(json.dumps({"name": "mcp.ngpowers_task"}) + "\n")

        rep = context_audit.audit_context(proj)
        self.assertFalse(rep["passed"])
        fail_rules = {f["rule"] for f in rep["failures"]}
        warn_rules = {w["rule"] for w in rep["warnings"]}
        self.assertIn("DOC_BUDGET_EXCEEDED", fail_rules)
        self.assertIn("BROKEN_FILE_LINK", warn_rules)
        self.assertIn("STATIC_AGENT_BLOAT", warn_rules)
        self.assertIn("OVERSIZED_SERVICE_SPEC", warn_rules)
        self.assertIn("EMPTY_WORKTREE_DIRS", warn_rules)
        self.assertIn("STALE_MEMORY_ENTRIES", warn_rules)
        self.assertIn("DEAD_MCP_TOOLS", warn_rules)
        self.assertNotIn("dead_skills", rep["metrics"])

        prune = context_audit.prune_context(proj, dry_run=True)
        self.assertGreaterEqual(prune["candidates_count"], 3)
        self.assertFalse(any(c.get("kind") == "dead_skills" for c in prune["candidates"]))

        cli_proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "ngpowers_cli.py"), "prune-context", "--dry-run", "--project-root", proj, "--json"],
            capture_output=True,
            text=True,
            env={**os.environ, "FRAMEWORK_ROOT": str(ROOT), "PROJECT_ROOT": proj},
        )
        self.assertEqual(cli_proc.returncode, 0, cli_proc.stderr)
        self.assertEqual(json.loads(cli_proc.stdout)["status"], "dry_run")

    def test_context_audit_config_overrides_multi_ide_docs_and_mcp_span_threshold(self):
        proj = os.path.join(self.tmp.name, "cfg_override_proj")
        os.makedirs(os.path.join(proj, ".ngpowers"), exist_ok=True)
        Path(proj, ".ngpowers", "config.yml").write_text(
            "version: '2.0'\ncontext_budget:\n  doc_warn_bytes: 300\n  doc_fail_bytes: 500\n",
            encoding="utf-8",
        )
        Path(proj, "CLAUDE.md").write_text("# Claude Rules\n" + ("y" * 600), encoding="utf-8")

        # 12 non-MCP spans must NOT trigger DEAD_MCP_TOOLS
        tel_path = os.path.join(proj, ".ngpowers", "telemetry.jsonl")
        with open(tel_path, "w", encoding="utf-8") as f:
            for i in range(12):
                f.write(json.dumps({"name": f"phase_transition_{i}"}) + "\n")

        rep = context_audit.audit_context(proj)
        self.assertFalse(rep["passed"])
        self.assertIn("CLAUDE.md", rep["metrics"]["doc_sizes_bytes"])
        self.assertEqual(rep["metrics"]["mcp_telemetry_spans"], 0)
        self.assertEqual(rep["metrics"]["dead_mcp_tools"], [])
        self.assertEqual(rep["failures"][0]["target"], "CLAUDE.md")

    def test_context_audit_skips_active_worktrees_and_dedups_relative_specs(self):
        proj = os.path.join(self.tmp.name, "poly_proj")
        os.makedirs(os.path.join(proj, ".ngpowers", "workspaces", "TASK-15", "quant-sdk", "target", "debug", "out"), exist_ok=True)
        Path(proj, ".ngpowers", "workspaces", "TASK-15", "quant-sdk", ".git").write_text("gitdir: ...\n", encoding="utf-8")
        os.makedirs(os.path.join(proj, ".ngpowers", "workspaces", "stale-empty"), exist_ok=True)
        os.makedirs(os.path.join(proj, "sub-ui"), exist_ok=True)

        Path(proj, "service_spec.md").write_text("# Root Spec\n" + ("a" * 31000), encoding="utf-8")
        Path(proj, ".ngpowers", "config.yml").write_text(
            "version: '2.0'\ncomponents:\n  sub-ui:\n    path: sub-ui\n    spec: ../service_spec.md\n",
            encoding="utf-8",
        )

        rep = context_audit.audit_context(proj)
        oversized_root = [w for w in rep["warnings"] if w["rule"] == "OVERSIZED_SERVICE_SPEC" and w["target"] == "service_spec.md"]
        self.assertEqual(len(oversized_root), 1, rep["warnings"])
        self.assertEqual(rep["metrics"]["empty_workspace_dirs"], [".ngpowers/workspaces/stale-empty"])

    def test_context_audit_checks_broken_links_in_context_overlays(self):
        proj = os.path.join(self.tmp.name, "overlay_proj")
        os.makedirs(os.path.join(proj, ".ngpowers"), exist_ok=True)
        Path(proj, "AGENTS.md").write_text("# Rules\n", encoding="utf-8")
        Path(proj, "PLAYBOOK.md").write_text(
            "# Playbook\nSee [Missing](file:///non_existent_module.rs) and [Root](file:///AGENTS.md)\n",
            encoding="utf-8",
        )
        Path(proj, ".ngpowers", "config.yml").write_text(
            "version: '2.0'\ncontext_overlays:\n  - AGENTS.md\n  - PLAYBOOK.md\n",
            encoding="utf-8",
        )

        rep = context_audit.audit_context(proj)
        broken = rep["metrics"]["broken_file_links"]
        self.assertEqual(len(broken), 1, broken)
        self.assertEqual(broken[0]["file"], "PLAYBOOK.md")
        self.assertEqual(broken[0]["line"], 2)


if __name__ == "__main__":
    unittest.main()

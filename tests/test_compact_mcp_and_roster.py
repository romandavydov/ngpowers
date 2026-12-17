import importlib
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import ngpowers.cli.installer as install_agent_env
import ngpowers.mcp.server as mcp_server
from ngpowers.cli import profile_manager


class TestCompactMcpAndRoster(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ngp_compact_")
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
        importlib.reload(mcp_server)

    def test_compact_mcp_tool_count_and_stack_filtering(self):
        pdlc_compact = mcp_server.get_tools_for_profile("pdlc", addons=[], mode="compact")
        pdlc_events = mcp_server.get_tools_for_profile("pdlc", addons=["events"], mode="compact")
        e2e_compact = mcp_server.get_tools_for_profile("e2e", addons=[], mode="compact")
        e2e_events = mcp_server.get_tools_for_profile("e2e", addons=["events"], mode="compact")
        pslc_compact = mcp_server.get_tools_for_profile("pslc", addons=[], mode="compact")

        self.assertEqual(len(pdlc_compact), 11)
        self.assertEqual(len(pdlc_events), 12)
        self.assertEqual(len(e2e_compact), 12)
        self.assertEqual(len(e2e_events), 13)
        self.assertNotIn("ngpowers_ops", pdlc_compact)
        self.assertNotIn("ngpowers_events", pdlc_compact)
        self.assertIn("ngpowers_events", pdlc_events)
        self.assertIn("ngpowers_ops", e2e_compact)
        self.assertNotIn("ngpowers_events", e2e_compact)
        self.assertIn("ngpowers_events", e2e_events)
        self.assertIn("ngpowers_ops", pslc_compact)

        # Compact facade validation & dispatch
        bad_act = mcp_server.ngpowers_worktree(action="nonexistent")
        self.assertIn("Valid actions:", bad_act)
        missing_req = mcp_server.ngpowers_worktree(action="spawn", params={})
        self.assertIn("Missing required param 'branch'", missing_req)

        # Core (CLI-first lean) & Off mode tool counts
        self.assertEqual(mcp_server.get_tools_for_profile("pdlc", addons=[], mode="core"), ["ngpowers_context", "ngpowers_security", "ngpowers_task", "ngpowers_worktree"])
        self.assertEqual(mcp_server.get_tools_for_profile("pslc", addons=[], mode="core"), ["ngpowers_context", "ngpowers_ops", "ngpowers_security", "ngpowers_task"])
        self.assertEqual(len(mcp_server.get_tools_for_profile("e2e", addons=[], mode="core")), 5)
        self.assertEqual(len(mcp_server.get_tools_for_profile("e2e", addons=["events"], mode="core")), 6)
        self.assertEqual(mcp_server.get_tools_for_profile("e2e", addons=["events"], mode="off"), [])
        self.assertEqual(mcp_server.apply_mcp_profile("e2e", addons=["events"], mode="off"), [])
        self.assertEqual(mcp_server.get_registered_tool_names(), [])

        # Apply compact mode to server and verify registered tools <= 13
        reg = mcp_server.apply_mcp_profile("e2e", addons=["events"], mode="compact")
        self.assertLessEqual(len(reg), 13)
        self.assertEqual(set(mcp_server.get_registered_tool_names()), set(reg))

    def test_skill_descriptions_under_220_bytes_and_admin_pack_filtering(self):
        skills_root = ROOT / "skills"
        for sk_dir in sorted(skills_root.iterdir()):
            if not sk_dir.is_dir() or not sk_dir.name.startswith("ngpowers-"):
                continue
            txt = (sk_dir / "SKILL.md").read_text(encoding="utf-8")
            m = re.match(r"^---\r?\n(.*?)\r?\n---", txt, re.DOTALL)
            self.assertIsNotNone(m, f"Missing frontmatter in {sk_dir.name}")
            meta = yaml.safe_load(m.group(1))
            desc_bytes = len(str(meta.get("description", "")).encode("utf-8"))
            self.assertLessEqual(desc_bytes, 220, f"{sk_dir.name} description is {desc_bytes} B (>220)")

        # Admin skills excluded by default; included when include_admin_skills=True
        default_skills = set(
            profile_manager.resolve_enabled_skills(
                profile_manager.apply_preset("pdlc-standard", {"stacks": ["python"]}),
                str(ROOT),
            )
        )
        self.assertNotIn("ngpowers-agent-installer", default_skills)
        self.assertNotIn("ngpowers-bootstrap", default_skills)
        self.assertNotIn("ngpowers-update", default_skills)
        self.assertNotIn("ngpowers-diagnostics", default_skills)
        self.assertNotIn("ngpowers-skill-creator", default_skills)
        self.assertIn("ngpowers-grill-me", default_skills)
        self.assertIn("ngpowers-changelog-generator", default_skills)
        self.assertIn("ngpowers-artifact-reverse-generator", default_skills)
        self.assertIn("ngpowers-sdlc-analytics", default_skills)
        self.assertNotIn("ngpowers-architecture-resilience-audit", default_skills)  # min_depth: strict!

        admin_skills = set(
            profile_manager.resolve_enabled_skills(
                profile_manager.apply_preset("pdlc-standard", {"stacks": ["python"], "include_admin_skills": True}),
                str(ROOT),
            )
        )
        self.assertIn("ngpowers-agent-installer", admin_skills)
        self.assertIn("ngpowers-bootstrap", admin_skills)
        self.assertIn("ngpowers-skill-creator", admin_skills)

    def test_lean_roster_compact_gemini_and_no_cursor_mdc_leak(self):
        proj = os.path.join(self.tmp.name, "poly_lean_proj")
        os.makedirs(os.path.join(proj, ".ngpowers"), exist_ok=True)
        comps = {
            f"indicator-{i}": {"path": f"indicator-{i}", "spec": "service_spec.md", "test_cmd": "dotnet test"}
            for i in range(12)
        }
        comps["gateway"] = {"path": "gateway", "spec": "service_spec.md", "test_cmd": "cargo test"}
        comps["web"] = {"path": "web", "spec": "service_spec.md", "test_cmd": "npm test"}
        with open(os.path.join(proj, ".ngpowers", "config.yml"), "w", encoding="utf-8") as f:
            yaml.safe_dump({"version": "2.0", "components": comps}, f, sort_keys=False)

        # Pre-seed an orphaned Cursor .mdc and admin skill in .agents to verify cleanup
        os.makedirs(os.path.join(proj, ".agents", "rules"), exist_ok=True)
        with open(os.path.join(proj, ".agents", "rules", "ngpowers.mdc"), "w", encoding="utf-8") as f:
            f.write("# orphan cursor rule\n")

        res = install_agent_env.install_ngpowers(
            proj,
            selected_envs=["antigravity"],
            install_cli=False,
            preset="pdlc-standard",
            profile={"stacks": ["rust", "frontend"], "include_admin_skills": False},
            quiet=True,
        )
        self.assertEqual(res["status"], "success")
        # Lean roster <= 5 (operational delivery roles: backend-dev, frontend-dev, qa, code-reviewer, security)
        mounted_agents = sorted(os.listdir(os.path.join(proj, ".agents", "agents")))
        self.assertLessEqual(len(mounted_agents), 5)
        self.assertIn("ngpowers-backend-dev.md", mounted_agents)
        self.assertIn("ngpowers-frontend-dev.md", mounted_agents)
        self.assertIn("ngpowers-qa.md", mounted_agents)
        self.assertIn("ngpowers-code-reviewer.md", mounted_agents)
        self.assertIn("ngpowers-security.md", mounted_agents)
        self.assertNotIn("ngpowers-dba.md", mounted_agents)
        self.assertNotIn("ngpowers-architect.md", mounted_agents)

        # No .agents/rules/ngpowers.mdc when cursor is not in ides
        self.assertFalse(os.path.exists(os.path.join(proj, ".agents", "rules", "ngpowers.mdc")))

        # GEMINI.md grouped & compact (<= 1.8 KB)
        gemini_bytes = os.path.getsize(os.path.join(proj, "GEMINI.md"))
        gemini_txt = Path(proj, "GEMINI.md").read_text(encoding="utf-8")
        self.assertIn("`indicator-*` (12 components)", gemini_txt)
        self.assertLessEqual(gemini_bytes, 1843, f"GEMINI.md too large: {gemini_bytes} B")

        # MCP config uses --mode core by default (CLI-first)
        mcp_cfg = json.loads(
            Path(proj, ".agents", "plugins", "ngpowers-mcp", "mcp_config.json").read_text(encoding="utf-8")
        )
        srv = mcp_cfg["mcpServers"]["ngpowers-triage"]
        self.assertIn("--mode", srv["args"])
        self.assertEqual(srv["args"][srv["args"].index("--mode") + 1], "core")

    def test_lean_roster_default_is_consistent_across_all_ides(self):
        proj = os.path.join(self.tmp.name, "multi_ide_lean")
        os.makedirs(proj, exist_ok=True)
        Path(proj, "main.py").write_text("print('ok')\n", encoding="utf-8")

        res = install_agent_env.install_ngpowers(
            proj,
            selected_envs=["antigravity", "claude", "cursor"],
            install_cli=False,
            preset="pdlc-standard",
            quiet=True,
        )
        self.assertEqual(res["status"], "success")
        for rel_dir in (".agents/agents", ".claude/agents", ".cursor/agents"):
            mounted = sorted(os.listdir(os.path.join(proj, rel_dir)))
            self.assertLessEqual(len(mounted), 5, f"Expected lean roster in {rel_dir}, got {mounted}")

        res_full = install_agent_env.install_ngpowers(
            proj,
            selected_envs=["antigravity", "claude", "cursor"],
            install_cli=False,
            preset="pdlc-standard",
            profile={"agent_roster": "full"},
            quiet=True,
        )
        self.assertGreaterEqual(len(res_full["installed_agents"]), 5)
        for rel_dir in (".agents/agents", ".claude/agents", ".cursor/agents"):
            mounted_full = sorted(os.listdir(os.path.join(proj, rel_dir)))
            self.assertGreaterEqual(len(mounted_full), 5)


if __name__ == "__main__":
    unittest.main()

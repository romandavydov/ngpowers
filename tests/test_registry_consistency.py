import ast
import json
import os
import re
import sys
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "skills" / "ngpowers-skill-creator" / "scripts"))

import ngpowers_cli
import quick_validate


class TestRegistryConsistency(unittest.TestCase):
    def test_all_cli_aliases_resolve_to_existing_scripts(self):
        registry = ngpowers_cli.discover_all_scripts(str(ROOT))
        missing = {
            alias: script_name
            for alias, script_name in ngpowers_cli.COMMAND_ALIASES.items()
            if script_name not in registry
        }
        self.assertEqual(missing, {}, f"Broken CLI aliases: {missing}")

    def test_all_mcp_tools_are_prefixed_with_ngpowers(self):
        mcp_path = ROOT / "scripts" / "mcp_server.py"
        tree = ast.parse(mcp_path.read_text(encoding="utf-8"), filename=str(mcp_path))
        non_prefixed = []
        tool_count = 0
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                is_mcp_tool = False
                for dec in node.decorator_list:
                    dec_src = ast.unparse(dec)
                    if "mcp.tool" in dec_src:
                        is_mcp_tool = True
                        break
                if is_mcp_tool:
                    tool_count += 1
                    if not node.name.startswith("ngpowers_"):
                        non_prefixed.append(node.name)
        self.assertGreater(tool_count, 20)
        self.assertEqual(non_prefixed, [], f"MCP tools missing 'ngpowers_' prefix: {non_prefixed}")

    def test_mcp_tool_scopes_match_registered_tools_1_to_1(self):
        import mcp_server
        mcp_path = ROOT / "scripts" / "mcp_server.py"
        tree = ast.parse(mcp_path.read_text(encoding="utf-8"), filename=str(mcp_path))
        actual_tools = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if any("mcp.tool" in ast.unparse(dec) for dec in node.decorator_list):
                    actual_tools.add(node.name)
        scope_keys = set(mcp_server.TOOL_SCOPES.keys())
        self.assertEqual(scope_keys, actual_tools, f"TOOL_SCOPES mismatch: extra={scope_keys - actual_tools}, missing={actual_tools - scope_keys}")
        e2e_tools = set(mcp_server.apply_mcp_profile("e2e"))
        self.assertEqual(e2e_tools, actual_tools)

    def test_manifest_versions_and_skill_registries_are_synced(self):
        with open(ROOT / "pyproject.toml", "rb") as f:
            pyproj = tomllib.load(f)
        plugin_data = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))

        py_ver = pyproj["project"]["version"]
        self.assertEqual(py_ver, "2.0.0")
        self.assertEqual(plugin_data["version"], py_ver)

        disk_skills = sorted(
            f"skills/{p.name}"
            for p in (ROOT / "skills").iterdir()
            if p.is_dir() and p.name.startswith("ngpowers-")
        )
        manifest_skills = sorted(plugin_data.get("skills", []))
        self.assertEqual(manifest_skills, disk_skills)

        for rel_skill in manifest_skills:
            valid, msg = quick_validate.validate_skill(str(ROOT / rel_skill))
            self.assertTrue(valid, f"Skill {rel_skill} failed validation: {msg}")

    def test_declarative_agent_profiles_are_valid_and_packaged(self):
        import yaml
        import profile_manager

        agents_dir = ROOT / "agents"
        self.assertTrue(agents_dir.is_dir(), "Missing top-level agents/ directory")
        profiles = sorted(agents_dir.glob("ngpowers-*.md"))
        self.assertGreaterEqual(len(profiles), 5, "Expected at least 5 declarative agent role profiles")

        for prof in profiles:
            txt = prof.read_text(encoding="utf-8")
            m = re.match(r"^---\r?\n(.*?)\r?\n---(?:\r?\n|$)", txt, re.DOTALL)
            self.assertIsNotNone(m, f"Agent profile {prof.name} missing YAML frontmatter")
            meta = yaml.safe_load(m.group(1))
            self.assertIsInstance(meta, dict)
            self.assertEqual(meta.get("name"), prof.stem)
            desc = str(meta.get("description") or "").strip()
            self.assertTrue(desc, f"Agent profile {prof.name} missing description")
            self.assertNotIn("<", desc)
            self.assertNotIn(">", desc)

        setup_txt = (ROOT / "setup.py").read_text(encoding="utf-8")
        self.assertIn('"agents"', setup_txt)

        lite_skills = set(
            profile_manager.resolve_enabled_skills(
                profile_manager.apply_preset("pdlc-lite", {"stacks": ["go"]}),
                str(ROOT),
            )
        )
        self.assertIn("ngpowers-agent-team", lite_skills)

    def test_zero_hardcoded_external_project_references(self):
        forbidden = re.compile(
            r"ExampleProject|AcmeCorp|acme\.corp|internal\.example|"
            r"SampleTradingApp|SampleCardApp|\bLEGACY-\d+\b|\bACME-\d+\b|"
            r"corp\.internal|sample-monolith",
            re.IGNORECASE,
        )
        hits = []
        for folder in ("scripts", "skills", "rules", "templates", "docs"):
            base = ROOT / folder
            if not base.exists():
                continue
            for p in base.rglob("*"):
                if p.is_file() and p.suffix.lower() in {".py", ".md", ".yml", ".yaml", ".json", ".mdc"}:
                    txt = p.read_text(encoding="utf-8", errors="ignore")
                    found = forbidden.findall(txt)
                    if found:
                        hits.append((str(p.relative_to(ROOT)), sorted(set(found))))
        self.assertEqual(hits, [], f"Hardcoded project references remain: {hits}")


if __name__ == "__main__":
    unittest.main()

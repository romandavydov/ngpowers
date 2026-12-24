import ast
import json
import os
import re
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import ngpowers.core.config as load_config
import ngpowers.cli.main as ngpowers_cli
from ngpowers.skills_tools import quick_validate


class TestRegistryConsistency(unittest.TestCase):
    def test_all_cli_aliases_resolve_to_existing_modules(self):
        registry = ngpowers_cli.discover_all_modules(str(ROOT))
        missing = {
            alias: mod_name
            for alias, mod_name in ngpowers_cli.COMMAND_ALIASES.items()
            if mod_name not in registry
        }
        self.assertEqual(missing, {}, f"Broken CLI aliases: {missing}")

    def test_all_mcp_tools_are_prefixed_with_ngpowers(self):
        import ngpowers.mcp.server as mcp_server

        mcp_path = ROOT / "ngpowers" / "mcp" / "server.py"
        tree = ast.parse(mcp_path.read_text(encoding="utf-8"), filename=str(mcp_path))
        decorator_tools = []
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if any("mcp.tool" in ast.unparse(dec) for dec in node.decorator_list):
                    decorator_tools.append(node.name)
        self.assertEqual(decorator_tools, [], f"Legacy static @mcp.tool decorators must stay removed: {decorator_tools}")
        bridge_tools = mcp_server.get_tools_for_mode("bridge")
        self.assertEqual(bridge_tools, ["ngpowers_cli"])
        self.assertTrue(all(name.startswith("ngpowers_") for name in bridge_tools))

    def test_mcp_tool_scopes_match_registered_tools_1_to_1(self):
        import ngpowers.mcp.server as mcp_server

        self.assertEqual(mcp_server.VALID_MCP_MODES, ("off", "resources", "bridge"))
        self.assertEqual(mcp_server.DEFAULT_MCP_MODE, "off")
        self.assertEqual(set(mcp_server._RESOURCE_HANDLERS.keys()), set(mcp_server.MCP_RESOURCE_URIS))
        self.assertTrue(all(uri.startswith("ngpowers://") for uri in mcp_server.MCP_RESOURCE_URIS))

        self.assertEqual(mcp_server.apply_mcp_mode("off"), {"mode": "off", "tools": [], "resources": []})
        res_state = mcp_server.apply_mcp_mode("resources")
        self.assertEqual(res_state["tools"], [])
        self.assertEqual(set(res_state["resources"]), set(mcp_server.MCP_RESOURCE_URIS))

        bridge_state = mcp_server.apply_mcp_mode("bridge")
        self.assertEqual(bridge_state["tools"], ["ngpowers_cli"])
        self.assertEqual(set(bridge_state["resources"]), set(mcp_server.MCP_RESOURCE_URIS))
        mcp_server.apply_mcp_mode("off")

    def test_manifest_versions_and_skill_registries_are_synced(self):
        version_file = ROOT / "VERSION"
        self.assertTrue(version_file.is_file(), "Missing root VERSION SSOT file")
        ssot_ver = version_file.read_text(encoding="utf-8").strip()
        self.assertRegex(ssot_ver, r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")

        with open(ROOT / "pyproject.toml", "rb") as f:
            pyproj = tomllib.load(f)
        plugin_data = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))

        self.assertIn("version", pyproj["project"].get("dynamic", []))
        self.assertEqual(pyproj["tool"]["setuptools"]["dynamic"]["version"]["file"], ["VERSION"])
        self.assertEqual(plugin_data["version"], ssot_ver)
        self.assertEqual(load_config.get_framework_version(str(ROOT)), ssot_ver)
        for readme_name in ("README.md", "README.ru.md"):
            readme_head = "\n".join((ROOT / readme_name).read_text(encoding="utf-8").splitlines()[:5])
            self.assertIn(f"`v{ssot_ver}`", readme_head, f"{readme_name} header missing v{ssot_ver}")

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

    def test_bump_framework_version_updates_ssot_atomically(self):
        with tempfile.TemporaryDirectory(prefix="ngp_ver_") as td:
            tmp = Path(td)
            (tmp / "VERSION").write_text("2.1.0\n", encoding="utf-8")
            (tmp / "plugin.json").write_text(json.dumps({"name": "ngpowers", "version": "2.1.0"}, indent=2), encoding="utf-8")
            (tmp / "README.md").write_text(
                "[English](README.md) | [Русский](README.ru.md)\n\n"
                "# NGPowers (`v2.1.0`)\n\n"
                "| Dimension | Baseline | With NGPowers (`v2.1.0`) |\n",
                encoding="utf-8",
            )
            (tmp / "README.ru.md").write_text(
                "[English](README.md) | [Русский](README.ru.md)\n\n"
                "# NGPowers (`v2.1.0`)\n\n"
                "| Параметр | База | С NGPowers (`v2.1.0`) |\n",
                encoding="utf-8",
            )
            (tmp / "docs").mkdir(parents=True, exist_ok=True)
            (tmp / "docs" / "README.md").write_text(
                "[English](README.md) | [Русский](README.ru.md)\n\n# NGPowers Documentation (`v2.1.0`)\n",
                encoding="utf-8",
            )
            (tmp / "docs" / "README.ru.md").write_text(
                "[English](README.md) | [Русский](README.ru.md)\n\n# Документация NGPowers (`v2.1.0`)\n",
                encoding="utf-8",
            )
            issue_tpl = tmp / ".github" / "ISSUE_TEMPLATE" / "bug_report.yml"
            issue_tpl.parent.mkdir(parents=True, exist_ok=True)
            issue_tpl.write_text(
                '  - type: input\n    id: version\n    attributes:\n      label: NGPowers version\n      placeholder: "2.1.0"\n',
                encoding="utf-8",
            )
            golden_dir = tmp / "ngpowers" / "contracts" / "telemetry" / "golden"
            golden_dir.mkdir(parents=True, exist_ok=True)
            (golden_dir / "valid_sample.json").write_text(
                json.dumps({"schema_version": 1, "events": [{"app_version": "2.1.0"}]}, indent=2) + "\n",
                encoding="utf-8",
            )
            (golden_dir / "invalid_legacy.json").write_text(
                json.dumps({"ngpowers_version": "2.0.0"}, indent=2) + "\n",
                encoding="utf-8",
            )

            with self.assertRaises(ValueError):
                load_config.bump_framework_version("not-a-semver", framework_root=str(tmp))

            res = load_config.bump_framework_version("2.2.0", framework_root=str(tmp))
            self.assertEqual(res["old_version"], "2.1.0")
            self.assertEqual(res["new_version"], "2.2.0")
            self.assertEqual(
                set(res["updated_files"]),
                {
                    "VERSION",
                    "plugin.json",
                    "README.md",
                    "README.ru.md",
                    "docs/README.md",
                    "docs/README.ru.md",
                    ".github/ISSUE_TEMPLATE/bug_report.yml",
                    "ngpowers/contracts/telemetry/golden/valid_sample.json",
                },
            )
            self.assertEqual((tmp / "VERSION").read_text(encoding="utf-8").strip(), "2.2.0")
            self.assertEqual(json.loads((tmp / "plugin.json").read_text(encoding="utf-8"))["version"], "2.2.0")
            readme_en = (tmp / "README.md").read_text(encoding="utf-8")
            readme_ru = (tmp / "README.ru.md").read_text(encoding="utf-8")
            self.assertEqual(readme_en.count("`v2.2.0`"), 2)
            self.assertEqual(readme_ru.count("`v2.2.0`"), 2)
            self.assertIn("`v2.2.0`", (tmp / "docs" / "README.md").read_text(encoding="utf-8"))
            self.assertIn("`v2.2.0`", (tmp / "docs" / "README.ru.md").read_text(encoding="utf-8"))
            self.assertIn('placeholder: "2.2.0"', issue_tpl.read_text(encoding="utf-8"))
            self.assertEqual(
                json.loads((golden_dir / "valid_sample.json").read_text(encoding="utf-8"))["events"][0]["app_version"],
                "2.2.0",
            )
            self.assertEqual(
                json.loads((golden_dir / "invalid_legacy.json").read_text(encoding="utf-8"))["ngpowers_version"],
                "2.0.0",
            )
            self.assertEqual(load_config.get_framework_version(str(tmp)), "2.2.0")

    def test_neutral_naming_and_version_hygiene_across_repo(self):
        ssot_ver = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        forbidden_tokens = (
            "card" + "mate",
            "signal" + "iq",
            "quant-" + "sdk",
            "quant-" + "core",
            "quant." + "io",
            "quant_" + "repo",
            "quant-" + "test",
            "tf_x_y_" + "fullscreen",
            "FAST-" + "B16421",
            "PVS5xx" + "Spike",
            "edge-" + "exchange",
            "NGPowers " + "v3.0",
            "NGPowers " + "v2.0",
            "CISO " + "v3.0",
            "AI-PSLC " + "v2.0",
            "AI-PSLC Only " + "v2.0",
        )
        scan_dirs = ("ngpowers", "skills", "agents", "templates", "docs", "tests", ".github")
        scan_exact = ("README.md", "README.ru.md")
        skip_dirs = {"__pycache__", ".git", ".pytest_cache", ".venv", "node_modules"}
        skip_suffixes = (".png", ".jpg", ".gif", ".ico", ".svg", ".woff", ".woff2", ".pdf", ".cast", ".pyc")
        skip_exact = {"skills/skill-audit-lock.json", "docs/skill-audit-report.md"}

        candidate_files = []
        for rel in scan_exact:
            p = ROOT / rel
            if p.is_file():
                candidate_files.append((rel, p))
        for top in scan_dirs:
            base = ROOT / top
            if not base.is_dir():
                continue
            for dirpath, dirnames, filenames in os.walk(base):
                dirnames[:] = [d for d in dirnames if d not in skip_dirs]
                for fname in filenames:
                    p = Path(dirpath) / fname
                    rel = p.relative_to(ROOT).as_posix()
                    if rel in skip_exact or rel.endswith(skip_suffixes):
                        continue
                    candidate_files.append((rel, p))

        hits = []
        for rel, fpath in candidate_files:
            content_low = fpath.read_text(encoding="utf-8", errors="replace").lower()
            for tok in forbidden_tokens:
                if tok.lower() in content_low:
                    hits.append(f"{rel}: forbidden token '{tok}'")

        self.assertEqual(hits, [], "Neutral-naming / version hygiene violations found:\n" + "\n".join(hits))

        # Every valid golden telemetry fixture must match SSOT VERSION
        golden_dir = ROOT / "ngpowers" / "contracts" / "telemetry" / "golden"
        for gf in sorted(golden_dir.glob("valid_*.json")):
            payload = json.loads(gf.read_text(encoding="utf-8"))
            for idx, ev in enumerate(payload.get("events", [])):
                if "app_version" in ev:
                    self.assertEqual(
                        ev["app_version"],
                        ssot_ver,
                        f"{gf.name} event[{idx}].app_version={ev['app_version']} != VERSION {ssot_ver}",
                    )

        # Bug report issue template placeholder must match SSOT VERSION
        bug_tpl = (ROOT / ".github" / "ISSUE_TEMPLATE" / "bug_report.yml").read_text(encoding="utf-8")
        self.assertIn(f'placeholder: "{ssot_ver}"', bug_tpl)

    def test_declarative_agent_profiles_are_valid_and_packaged(self):
        import yaml
        import ngpowers.cli.installer as install_agent_env
        from ngpowers.cli import profile_manager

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

        profile_names = {p.stem for p in profiles}
        self.assertEqual(set(install_agent_env.ANTIGRAVITY_AGENT_TOOLS.keys()), profile_names)
        write_roles = {"ngpowers-backend-dev", "ngpowers-frontend-dev", "ngpowers-dba", "ngpowers-qa"}
        readonly_roles = {
            "ngpowers-architect",
            "ngpowers-code-reviewer",
            "ngpowers-security",
            "ngpowers-analyst",
            "ngpowers-product-owner",
        }
        self.assertEqual(write_roles | readonly_roles, profile_names)
        valid_antigravity_tools = {
            "read_file",
            "edit_file",
            "write_file",
            "run_command",
            "manage_task",
            "search_web",
        }
        for role in write_roles:
            tools = set(install_agent_env.ANTIGRAVITY_AGENT_TOOLS[role])
            self.assertNotIn("call_mcp_tool", tools)
            self.assertEqual(tools, valid_antigravity_tools)
        for role in readonly_roles:
            tools = set(install_agent_env.ANTIGRAVITY_AGENT_TOOLS[role])
            self.assertNotIn("edit_file", tools)
            self.assertNotIn("write_file", tools)
            self.assertNotIn("call_mcp_tool", tools)
            self.assertEqual(tools, {"read_file", "run_command", "manage_task", "search_web"})

        setup_txt = (ROOT / "setup.py").read_text(encoding="utf-8")
        self.assertIn('"agents"', setup_txt)

        lite_skills = set(
            profile_manager.resolve_enabled_skills(
                profile_manager.apply_preset("pdlc-lite", {"stacks": ["go"]}),
                str(ROOT),
            )
        )
        self.assertIn("ngpowers-agent-team", lite_skills)
        self.assertIn("ngpowers-worktrees", lite_skills)

    def test_zero_hardcoded_external_project_references(self):
        forbidden = re.compile(
            r"ExampleProject|AcmeCorp|acme\.corp|internal\.example|"
            r"SampleTradingApp|SampleCardApp|\bLEGACY-\d+\b|\bACME-\d+\b|"
            r"corp\.internal|sample-monolith",
            re.IGNORECASE,
        )
        hits = []
        for folder in ("ngpowers", "skills", "rules", "templates", "docs"):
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

    def test_compact_mcp_facades_have_literal_action_enums_and_concise_schemas(self):
        import inspect
        import ngpowers.mcp.server as mcp_server

        fn = mcp_server.ngpowers_cli
        sig = inspect.signature(fn)
        self.assertEqual(list(sig.parameters.keys()), ["command", "args"])

        mcp_server.apply_mcp_mode("bridge")
        try:
            tool_mgr = getattr(mcp_server.mcp, "_tool_manager", None)
            if tool_mgr is not None and isinstance(getattr(tool_mgr, "_tools", None), dict):
                t = tool_mgr._tools["ngpowers_cli"]
                schema = {"name": "ngpowers_cli", "description": t.description, "parameters": t.parameters}
                schema_bytes = len(json.dumps(schema, ensure_ascii=False).encode("utf-8"))
                self.assertLessEqual(schema_bytes, 1500, f"ngpowers_cli schema exceeded budget: {schema_bytes} B")
        finally:
            mcp_server.apply_mcp_mode("off")

    def test_rules_and_skills_match_compact_mcp_surface(self):
        import ngpowers.mcp.server as mcp_server

        allowed_names = set(mcp_server.get_tools_for_mode("bridge"))
        tool_re = re.compile(r"(?<!\.)\bngpowers_[a-z0-9_]+\b")
        targets = list((ROOT / "rules").rglob("*.md*")) + list((ROOT / "skills").glob("*/SKILL.md"))
        drift = {}
        for p in sorted(targets):
            txt = p.read_text(encoding="utf-8", errors="replace")
            legacy = sorted(set(tool_re.findall(txt)) - allowed_names)
            if legacy:
                drift[str(p.relative_to(ROOT))] = legacy
        self.assertEqual(drift, {}, f"Legacy MCP tool references remain in rules/skills: {drift}")

    def test_pyproject_packages_include_ngpowers(self):
        with open(ROOT / "pyproject.toml", "rb") as f:
            pyproj = tomllib.load(f)
        pkg_find = pyproj["tool"]["setuptools"]["packages"]["find"]
        self.assertIn("ngpowers*", pkg_find.get("include", []))
        self.assertEqual(pyproj["project"]["scripts"]["ngpowers"], "ngpowers.cli.main:main")
        self.assertEqual(pyproj["project"]["scripts"]["ngp"], "ngpowers.cli.main:main")
        self.assertTrue((ROOT / "ngpowers" / "__main__.py").is_file())

    def test_skill_catalog_pack_and_stack_classification(self):
        from ngpowers.cli import profile_manager

        catalog = profile_manager.load_skill_catalog(str(ROOT))
        admin_skills = {name for name, meta in catalog.items() if meta.get("pack") == "admin"}
        self.assertEqual(
            admin_skills,
            {
                "ngpowers-agent-installer",
                "ngpowers-bootstrap",
                "ngpowers-update",
                "ngpowers-diagnostics",
                "ngpowers-skill-creator",
            },
        )

        expected_pdlc = {
            "ngpowers-grill-me": ("pdlc", "discovery", "lite"),
            "ngpowers-changelog-generator": ("pdlc", "delivery", "standard"),
            "ngpowers-artifact-reverse-generator": ("pdlc", "delivery", "standard"),
            "ngpowers-sdlc-analytics": ("pdlc", "all", "standard"),
        }
        for skill_name, (exp_pack, exp_sub, exp_depth) in expected_pdlc.items():
            meta = catalog[skill_name]
            self.assertEqual(meta.get("pack"), exp_pack, skill_name)
            self.assertEqual(meta.get("subscope"), exp_sub, skill_name)
            self.assertEqual(meta.get("min_depth"), exp_depth, skill_name)

        res_meta = catalog["ngpowers-architecture-resilience-audit"]
        self.assertIsNone(res_meta.get("stack"))
        strict_py = set(
            profile_manager.resolve_enabled_skills(
                profile_manager.apply_preset("pdlc-strict", {"stacks": ["python"]}),
                str(ROOT),
            )
        )
        self.assertIn("ngpowers-architecture-resilience-audit", strict_py)

        audit_meta = catalog["ngpowers-audit"]
        self.assertEqual(audit_meta.get("pack"), "pdlc")
        self.assertEqual(audit_meta.get("subscope"), "all")
        self.assertEqual(audit_meta.get("min_depth"), "standard")
        self.assertIsNone(audit_meta.get("stack"))

        lite_skills = set(
            profile_manager.resolve_enabled_skills(
                profile_manager.apply_preset("pdlc-lite", {"stacks": ["go"]}),
                str(ROOT),
            )
        )
        self.assertNotIn("ngpowers-audit", lite_skills)
        for preset_name in ("pdlc-standard", "pdlc-strict", "e2e-standard", "e2e-strict"):
            enabled = set(
                profile_manager.resolve_enabled_skills(
                    profile_manager.apply_preset(preset_name, {"stacks": ["go"]}),
                    str(ROOT),
                )
            )
            self.assertIn("ngpowers-audit", enabled, preset_name)

    def test_dependency_graph_has_zero_hard_collisions(self):
        from ngpowers.cli import profile_manager

        report = profile_manager.audit_dependency_graph(str(ROOT))
        self.assertEqual(
            report["hard_collisions"],
            [],
            f"Hard preset/skill/role dependency collisions found: {report['hard_collisions']}",
        )
        self.assertEqual(report["status"], "PASS")

    def test_dependency_graph_flags_legacy_agent_role(self):
        import tempfile
        from ngpowers.cli import profile_manager

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_root = Path(tmpdir)
            (tmp_root / "skills" / "ngpowers-demo").mkdir(parents=True)
            (tmp_root / "agents").mkdir(parents=True)
            (tmp_root / "skills" / "catalog.yml").write_text(
                "version: '1.0'\n"
                "skills:\n"
                "  ngpowers-demo:\n"
                "    pack: core\n"
                "    subscope: all\n"
                "    min_depth: lite\n"
                "    stack: null\n"
                "    addon: null\n",
                encoding="utf-8",
            )
            (tmp_root / "skills" / "ngpowers-demo" / "SKILL.md").write_text(
                "---\n"
                "name: ngpowers-demo\n"
                "description: Demo skill for legacy role guard.\n"
                "---\n\n"
                "Delegate verification to `agent-qa` *(when enabled by profile)*.\n",
                encoding="utf-8",
            )
            (tmp_root / "skills" / "ngpowers-demo" / "references").mkdir(parents=True)
            (tmp_root / "skills" / "ngpowers-demo" / "references" / "guide.md").write_text(
                "# Reference Guide\n\n"
                "Ask `agent-dba` to inspect migrations.\n\n"
                "```text\n"
                "Legacy example ignored: agent-ops\n"
                "```\n",
                encoding="utf-8",
            )
            (tmp_root / "agents" / "ngpowers-qa.md").write_text(
                "---\nname: ngpowers-qa\ndescription: QA role.\n---\n",
                encoding="utf-8",
            )

            report = profile_manager.audit_dependency_graph(tmpdir)
            self.assertEqual(report["status"], "FAIL")
            legacy_targets = {
                c["target"]
                for c in report["hard_collisions"]
                if c["target_kind"] == "agent" and c["via"] == "legacy_agent_role"
            }
            self.assertIn(
                "agent-qa",
                legacy_targets,
                f"Expected legacy_agent_role collision for agent-qa, got: {report['hard_collisions']}",
            )
            self.assertIn(
                "agent-dba",
                legacy_targets,
                f"Expected legacy_agent_role collision for agent-dba in references/, got: {report['hard_collisions']}",
            )
            self.assertNotIn(
                "agent-ops",
                legacy_targets,
                f"Fenced code block agent-ops must be ignored, got: {report['hard_collisions']}",
            )

    def test_cli_catalog_covers_all_aliases_and_has_no_group_collisions(self):
        import ngpowers.cli.catalog as cli_catalog

        registry = ngpowers_cli.discover_all_modules(str(ROOT))
        group_ids = {g.id for g in cli_catalog.GROUPS}
        builtins = {"help", "version", "install", "update", "uninstall", "init", "reconfigure", "doctor", "list", "run"}

        # 1. Every alias in COMMAND_ALIASES must resolve in cli_catalog
        missing_aliases = [
            alias for alias in ngpowers_cli.COMMAND_ALIASES
            if cli_catalog.get_command_spec(alias) is None
        ]
        self.assertEqual(missing_aliases, [], f"CLI aliases missing from cli_catalog: {missing_aliases}")

        # 2. No group ID collides with built-in commands or COMMAND_ALIASES
        collisions = group_ids & (set(ngpowers_cli.COMMAND_ALIASES.keys()) | builtins)
        self.assertEqual(collisions, set(), f"Group IDs collide with commands: {collisions}")

        # 3. Validate CommandSpec invariants (valid group, clean summary, unique names/aliases, existing module)
        seen_names = set()
        seen_aliases = set()
        for cmd in cli_catalog.COMMANDS:
            self.assertIn(cmd.group, group_ids, f"{cmd.name} has unknown group {cmd.group}")
            self.assertTrue(cmd.summary.strip(), f"{cmd.name} missing summary")
            self.assertNotIn(".py", cmd.summary, f"{cmd.name} summary leaks .py filename")
            self.assertNotIn(cmd.name, seen_names, f"Duplicate canonical command: {cmd.name}")
            seen_names.add(cmd.name)
            for alias in cmd.aliases:
                self.assertNotIn(alias, seen_aliases, f"Duplicate alias in catalog: {alias}")
                self.assertNotIn(alias, seen_names, f"Alias collides with canonical command: {alias}")
                seen_aliases.add(alias)
            if cmd.module is not None:
                self.assertIn(cmd.module, registry, f"{cmd.name} points to missing module {cmd.module}")

    def test_python_stack_skill_and_qa_verdict_handoff_schema(self):
        from ngpowers.cli import profile_manager

        catalog = profile_manager.load_skill_catalog(str(ROOT))
        self.assertIn("ngpowers-python", catalog)
        py_meta = catalog["ngpowers-python"]
        self.assertEqual(py_meta.get("pack"), "stacks")
        self.assertEqual(py_meta.get("stack"), "python")
        self.assertEqual(py_meta.get("min_depth"), "lite")

        py_skills = set(
            profile_manager.resolve_enabled_skills(
                profile_manager.apply_preset("pdlc-standard", {"stacks": ["python"]}),
                str(ROOT),
            )
        )
        self.assertIn("ngpowers-python", py_skills)

        handoff_path = ROOT / "templates" / "handoffs" / "qa_verdict_handoff.json"
        self.assertTrue(handoff_path.is_file())
        raw_bytes = handoff_path.read_bytes()
        self.assertLessEqual(len(raw_bytes), 1536)
        payload = json.loads(raw_bytes.decode("utf-8"))
        required_keys = {
            "taskId",
            "verdict",
            "executionTier",
            "e2eHygiene",
            "metrics",
            "serviceCoverage",
            "securityQaChecked",
            "strengths",
            "risksOrGaps",
            "defects",
        }
        self.assertTrue(required_keys.issubset(set(payload.keys())))

    def test_docs_do_not_reference_removed_mcp_full_mode(self):
        doc_files = [ROOT / "README.md"]
        doc_files.extend((ROOT / "docs").glob("*.md"))
        doc_files.extend((ROOT / "docs" / "cases").glob("*.md"))
        stale_re = re.compile(r"--mode\s+full\b|mcp_mode[\"']?\s*[:=]\s*[\"']?full\b")
        offenders = []
        for path in doc_files:
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            for idx, line in enumerate(text.splitlines(), 1):
                if stale_re.search(line):
                    offenders.append(f"{path.relative_to(ROOT)}:{idx}: {line.strip()}")
        self.assertEqual(offenders, [], f"Docs still reference removed MCP full mode: {offenders}")

    def test_zero_scripts_inside_skills_dir(self):
        leftovers = []
        for pattern in ("*.py", "*.sh", "*.ps1"):
            for p in (ROOT / "skills").glob(f"*/scripts/{pattern}"):
                leftovers.append(str(p.relative_to(ROOT)))
        self.assertEqual(leftovers, [], f"Executable scripts must live in ngpowers/, not skills/*/scripts/: {leftovers}")

    def test_legacy_root_scripts_dir_removed(self):
        scripts_dir = ROOT / "scripts"
        py_files = list(scripts_dir.glob("*.py")) if scripts_dir.is_dir() else []
        self.assertFalse(scripts_dir.exists() or py_files, f"Legacy root scripts/ directory must not exist: {py_files}")

    def test_all_cli_catalog_modules_exist_and_resolve(self):
        import importlib
        import ngpowers.cli.catalog as cli_catalog

        registry = ngpowers_cli.discover_all_modules(str(ROOT))
        for cmd in cli_catalog.COMMANDS:
            if cmd.module is None:
                continue
            self.assertIn(cmd.module, registry, f"{cmd.name} points to unregistered module {cmd.module}")
            if cmd.name not in cli_catalog.BUILTIN_ONLY_COMMANDS:
                resolved = ngpowers_cli.resolve_module_target(cmd.name, str(ROOT))
                self.assertEqual(resolved, cmd.module, f"{cmd.name} resolved to {resolved} != {cmd.module}")
            mod = importlib.import_module(cmd.module)
            self.assertIsNotNone(mod)

    def test_zero_bootstrap_ngpowers_boilerplate(self):
        offenders = []
        for p in (ROOT / "ngpowers").rglob("*.py"):
            if "def _bootstrap_ngpowers" in p.read_text(encoding="utf-8"):
                offenders.append(str(p.relative_to(ROOT)))
        self.assertEqual(offenders, [], f"Legacy _bootstrap_ngpowers() remains in: {offenders}")

    def test_command_aliases_derived_from_catalog_ssot(self):
        import ngpowers.cli.catalog as cli_catalog
        self.assertEqual(ngpowers_cli.COMMAND_ALIASES, cli_catalog.build_command_aliases())


if __name__ == "__main__":
    unittest.main()

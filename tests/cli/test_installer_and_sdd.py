import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import ngpowers.cli.installer as install_agent_env
import ngpowers.mcp.server as mcp_server
from ngpowers.cli import profile_manager
from ngpowers.specs import spec_diff
from ngpowers.specs import spec_store
from ngpowers.core import state_db
from ngpowers.specs import validate_spec
from ngpowers.sdlc.archive_task import archive_task, get_current_year_quarter
from ngpowers.core.config import get_docs_path, load_config


class TestWave1InstallerAndSDD(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ngp_w1_")
        self.addCleanup(self.tmp.cleanup)
        self.home_dir = os.path.join(self.tmp.name, "ngpowers_home")
        self._old_home = os.environ.get("NGPOWERS_HOME")
        os.environ["NGPOWERS_HOME"] = self.home_dir
        self.addCleanup(self._restore_home)

    def _restore_home(self):
        if self._old_home is None:
            os.environ.pop("NGPOWERS_HOME", None)
        else:
            os.environ["NGPOWERS_HOME"] = self._old_home

    def test_catalog_covers_all_disk_skills_and_presets_resolve_cleanly(self):
        catalog = profile_manager.load_skill_catalog(str(ROOT))
        disk_skills = {
            p.name for p in (ROOT / "skills").iterdir() if p.is_dir() and p.name.startswith("ngpowers-")
        }
        self.assertTrue(disk_skills.issubset(set(catalog.keys())))

        lite_skills = set(profile_manager.resolve_enabled_skills(
            profile_manager.apply_preset("pdlc-lite", {"stacks": ["go"]}),
            str(ROOT),
        ))
        standard_skills = set(profile_manager.resolve_enabled_skills(
            profile_manager.apply_preset("pdlc-standard", {"stacks": ["go"]}),
            str(ROOT),
        ))
        strict_skills = set(profile_manager.resolve_enabled_skills(
            profile_manager.apply_preset("pdlc-strict", {"stacks": ["go"]}),
            str(ROOT),
        ))
        self.assertIn("ngpowers-coder", lite_skills)
        self.assertIn("ngpowers-grill-me", lite_skills)
        self.assertIn("ngpowers-go", lite_skills)
        self.assertIn("ngpowers-security-ciso", lite_skills)
        self.assertNotIn("ngpowers-architecture-resilience-audit", lite_skills)
        self.assertNotIn("ngpowers-pgo-performance", lite_skills)
        self.assertIn("ngpowers-pgo-performance", standard_skills)
        self.assertIn("ngpowers-architecture-resilience-audit", strict_skills)
        self.assertIn("ngpowers-security-ciso", strict_skills)
        self.assertIn("ngpowers-pgo-performance", strict_skills)

        strict_non_go = set(profile_manager.resolve_enabled_skills(
            profile_manager.apply_preset("pdlc-strict", {"stacks": ["rust"]}),
            str(ROOT),
        ))
        self.assertIn("ngpowers-architecture-resilience-audit", strict_non_go)

    def test_selective_junctions_auto_cleanup_and_global_scope(self):
        proj = os.path.join(self.tmp.name, "sample_go_app")
        os.makedirs(proj, exist_ok=True)
        with open(os.path.join(proj, "go.mod"), "w", encoding="utf-8") as f:
            f.write("module example.com/app\ngo 1.22\n")
        with open(os.path.join(proj, "AGENTS.md"), "w", encoding="utf-8") as f:
            f.write("# Custom Project Instructions\nDo not erase me.\n")

        # Install in strict mode with opencode
        res = install_agent_env.install_ngpowers(
            proj,
            selected_envs=["opencode"],
            install_cli=False,
            preset="pdlc-strict",
            profile={"stacks": ["go", "csharp"]},
            quiet=True,
        )
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["mcp_profile"], "pdlc")
        self.assertTrue(os.path.exists(os.path.join(proj, ".opencode", "skills", "ngpowers-security-ciso")))
        self.assertTrue(os.path.exists(os.path.join(proj, ".opencode", "skills", "ngpowers-architecture-resilience-audit")))
        self.assertTrue(os.path.exists(os.path.join(proj, ".opencode", "skills", "ngpowers-csharp")))

        # Preserve custom user skill inside .opencode/skills
        custom_dir = os.path.join(proj, ".opencode", "skills", "team-custom-skill")
        os.makedirs(custom_dir, exist_ok=True)
        with open(os.path.join(custom_dir, "SKILL.md"), "w", encoding="utf-8") as f:
            f.write("---\nname: team-custom-skill\ndescription: keep\n---\n")

        # Check managed block in AGENTS.md preserved custom top lines
        agents_md = Path(proj, "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("# Custom Project Instructions", agents_md)
        self.assertIn(install_agent_env.MARKER_START, agents_md)
        self.assertIn("ngpowers doctor --json", agents_md)

        # Downgrade to lite -> update auto-cleans strict-only skills, keeps CISO & custom skill
        upd = install_agent_env.update_ngpowers(proj, selected_envs=["opencode"], preset="pdlc-lite", quiet=True)
        self.assertEqual(upd["status"], "success")
        self.assertFalse(os.path.exists(os.path.join(proj, ".opencode", "skills", "ngpowers-architecture-resilience-audit")))
        self.assertTrue(os.path.exists(os.path.join(proj, ".opencode", "skills", "ngpowers-security-ciso")))
        self.assertTrue(os.path.exists(os.path.join(custom_dir, "SKILL.md")))

        # Global scope test in separate repo
        global_proj = os.path.join(self.tmp.name, "clean_global_repo")
        os.makedirs(global_proj, exist_ok=True)
        gres = install_agent_env.install_ngpowers(
            global_proj,
            selected_envs=["antigravity"],
            install_cli=False,
            install_scope="global",
            preset="e2e-standard",
            quiet=True,
        )
        self.assertEqual(gres["install_scope"], "global")
        self.assertEqual(gres["mcp_profile"], "e2e")
        self.assertFalse(os.path.exists(os.path.join(global_proj, ".agents")))
        self.assertTrue(os.path.exists(os.path.join(self.home_dir, "skills", "ngpowers-coder")))

    def test_mcp_profile_filtering(self):
        self.assertEqual(mcp_server.get_tools_for_mode("off"), [])
        self.assertEqual(mcp_server.get_resources_for_mode("off"), [])
        self.assertEqual(mcp_server.get_tools_for_mode("resources"), [])
        self.assertEqual(len(mcp_server.get_resources_for_mode("resources")), 5)
        self.assertEqual(mcp_server.get_tools_for_mode("bridge"), ["ngpowers_cli"])
        self.assertEqual(len(mcp_server.get_resources_for_mode("bridge")), 5)
        self.assertIn("ngpowers://status", mcp_server.MCP_RESOURCE_URIS)
        self.assertIn("ngpowers://worktrees", mcp_server.MCP_RESOURCE_URIS)

    def test_validate_spec_diff_store_and_atomic_archival(self):
        repo = os.path.join(self.tmp.name, "sdd_repo")
        os.makedirs(os.path.join(repo, ".ngpowers"), exist_ok=True)
        os.makedirs(os.path.join(repo, "services", "orders"), exist_ok=True)

        # Register external spec store & verify resolve_store_path + get_docs_path
        ext_store = os.path.join(self.tmp.name, "central_specs")
        os.makedirs(os.path.join(ext_store, "docs", "active"), exist_ok=True)
        spec_store.register_store("corp-specs", ext_store, "Central specs repo")
        with open(os.path.join(ext_store, "shared_auth.spec.md"), "w", encoding="utf-8") as f:
            f.write("---\nservice: auth\n---\n\n# Shared Auth Spec\n")

        with open(os.path.join(repo, ".ngpowers", "config.yml"), "w", encoding="utf-8") as f:
            f.write(
                'version: "2.0"\n'
                'specs:\n'
                '  store:\n'
                '    mode: "local"\n'
                '    name: "corp-specs"\n'
                '    references: ["corp-specs"]\n'
            )
        refs = spec_store.resolve_reference_specs(repo)
        self.assertEqual(len(refs), 1)
        self.assertEqual(refs[0]["store"], "corp-specs")

        # Validate strict service_spec.md missing Section 6 catches error
        svc_spec = os.path.join(repo, "services", "orders", "service_spec.md")
        with open(svc_spec, "w", encoding="utf-8") as f:
            f.write("---\nservice: orders\n---\n\n# Orders\n\n## 1. Overview\n\nOk\n")
        bad_res = validate_spec.validate_spec_file(svc_spec, project_root=repo, strict=True)
        self.assertFalse(bad_res["passed"])
        self.assertTrue(any(i["rule"] == "MISSING_LIVING_BDD_SECTION" for i in bad_res["issues"]))

        with open(svc_spec, "w", encoding="utf-8") as f:
            f.write(
                "---\nservice: orders\nrevision: 1.0.0\n---\n\n# Orders\n\n"
                "## 6. System Behavior Scenarios (Living BDD Baseline)\n\n"
            )
        ok_res = validate_spec.validate_spec_file(svc_spec, project_root=repo, strict=True)
        self.assertTrue(ok_res["passed"], f"Expected valid spec, got {ok_res['issues']}")

        # Delta spec + preview diff + lock conflict + pre-flight archival
        db_path = os.path.join(repo, ".ngpowers", "state.db")
        db = state_db.StateDB(db_path)
        db.init_task("TASK-10", "")
        task_dir = os.path.join(repo, "docs", "active", "TASK-10")
        os.makedirs(task_dir, exist_ok=True)
        db.set_artifact_dir("TASK-10", "docs/active/TASK-10")

        delta_file = os.path.join(task_dir, "orders.delta.md")
        with open(delta_file, "w", encoding="utf-8") as f:
            f.write(
                "---\n"
                "task_id: TASK-10\n"
                "service: orders\n"
                "capability: checkout\n"
                "target_spec: services/orders/service_spec.md\n"
                "---\n\n"
                "### [SCN-ORD-1] Create Order [ADDED]\n\n"
                "- **Type:** integration\n"
                "- **Revision:** 1.0.0\n"
                "- **Given** a valid cart\n"
                "- **When** checkout MUST commit order\n"
                "- **Then** order status is CREATED\n"
            )

        diff_res = spec_diff.diff_task("TASK-10", project_root=repo, db_path=db_path)
        self.assertEqual(diff_res["delta_count"], 1)
        self.assertIn("+### [SCN-ORD-1] Create Order [ACTIVE]", diff_res["deltas"][0]["unified_diff"])

        bstat = spec_diff.batch_status(project_root=repo, db_path=db_path)
        self.assertEqual(bstat["active_tasks"], 1)
        self.assertEqual(bstat["tasks"][0]["delta_files"], ["orders.delta.md"])

        # Pre-flight abort when archive target already exists -> service_spec.md MUST NOT be mutated!
        year, quarter = get_current_year_quarter()
        existing_archive = os.path.join(repo, "docs", "archive", year, quarter, "TASK-10")
        os.makedirs(existing_archive, exist_ok=True)
        fail_arch = archive_task("TASK-10", repo, db_path)
        self.assertEqual(fail_arch["status"], "error")
        self.assertNotIn("SCN-ORD-1", Path(svc_spec).read_text(encoding="utf-8"))

        # Remove collision and acquire lock on TASK-10 -> archive succeeds cleanly and releases lock!
        shutil.rmtree(existing_archive)
        spec_store.acquire_lock("TASK-10", "checkout", service="orders", owner="alice", project_root=repo, db_path=db_path)
        conflict = spec_store.acquire_lock("TASK-11", "checkout", service="orders", owner="bob", project_root=repo, db_path=db_path)
        self.assertEqual(conflict["status"], "conflict")

        ok_arch = archive_task("TASK-10", repo, db_path)
        self.assertEqual(ok_arch["status"], "success")
        self.assertIn("SCN-ORD-1", Path(svc_spec).read_text(encoding="utf-8"))
        self.assertEqual(spec_store.list_locks(project_root=repo, db_path=db_path), [])

    def test_antigravity_project_discovery_lifecycle_and_cleanup(self):
        proj = os.path.join(self.tmp.name, "agy_proj")
        os.makedirs(os.path.join(proj, ".git", "hooks"), exist_ok=True)
        agents_dir = Path(proj, ".agents")
        agents_dir.mkdir(parents=True, exist_ok=True)

        # Pre-seed legacy NGPowers skills.json & legacy per-skill junction to test safe migration
        legacy_skills_json = agents_dir / "skills.json"
        legacy_skills_json.write_text(
            json.dumps({
                "entries": [{
                    "path": str(ROOT / "skills").replace("\\", "/"),
                    "include_only": ["ngpowers-coder", "ngpowers-verify"],
                }]
            }),
            encoding="utf-8",
        )
        legacy_coder_dst = agents_dir / "skills" / "ngpowers-coder"
        install_agent_env.create_symlink(str(ROOT / "skills" / "ngpowers-coder"), str(legacy_coder_dst), is_dir=True)

        res = install_agent_env.install_ngpowers(
            proj,
            selected_envs=["antigravity", "cursor"],
            install_cli=False,
            install_scope="project",
            preset="e2e-standard",
            mcp_mode="resources",
            quiet=True,
        )
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["mcp_profile"], "e2e")

        plugin_dir = Path(proj, ".agents", "plugins", "ngpowers-mcp")
        plugin_json_path = plugin_dir / "plugin.json"
        mcp_cfg_path = plugin_dir / "mcp_config.json"

        self.assertFalse(legacy_skills_json.exists())
        self.assertTrue(plugin_json_path.is_file())
        self.assertTrue(mcp_cfg_path.is_file())

        # Verify source skill in NGPowers was untouched after migrating legacy junction
        self.assertTrue((ROOT / "skills" / "ngpowers-coder" / "SKILL.md").is_file())

        for sk_name in res["enabled_skills"]:
            sk_dir = agents_dir / "skills" / sk_name
            self.assertTrue(sk_dir.is_dir(), f"Missing skill dir: {sk_dir}")
            self.assertTrue((sk_dir / "SKILL.md").is_file(), f"Missing SKILL.md in {sk_dir}")
            if sys.platform == "win32":
                self.assertFalse(
                    install_agent_env.is_junction_or_symlink(str(sk_dir)),
                    f"Antigravity skill must be materialized dir on Windows, not junction: {sk_dir}",
                )
                self.assertTrue(
                    (sk_dir / install_agent_env.MANAGED_SKILL_MARKER).is_file(),
                    f"Missing managed marker in {sk_dir}",
                )

        gitignore_txt = Path(proj, ".gitignore").read_text(encoding="utf-8")
        self.assertNotIn(".agents/skills.json", gitignore_txt)
        self.assertIn(".agents/plugins/ngpowers-mcp/", gitignore_txt)

        expected_root_ver = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))["version"]
        plugin_meta = json.loads(plugin_json_path.read_text(encoding="utf-8"))
        self.assertEqual(plugin_meta["name"], "ngpowers-mcp")
        self.assertEqual(plugin_meta["version"], expected_root_ver)
        self.assertTrue(plugin_meta.get("displayName"))
        self.assertTrue(plugin_meta.get("description"))

        mcp_cfg = json.loads(mcp_cfg_path.read_text(encoding="utf-8"))
        srv = mcp_cfg["mcpServers"]["ngpowers-triage"]
        self.assertNotIn("type", srv)
        self.assertIn("--mode", srv["args"])
        self.assertEqual(srv["args"][srv["args"].index("--mode") + 1], "resources")
        self.assertNotIn("--profile", srv["args"])
        self.assertEqual(srv["env"]["NGPOWERS_MCP_MODE"], "resources")

        agy_bin = shutil.which("agy")
        if agy_bin:
            val_proc = subprocess.run(
                [agy_bin, "plugin", "validate", str(plugin_dir), "--strict", "--json"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            self.assertEqual(val_proc.returncode, 0, f"agy validate failed: {val_proc.stdout}\n{val_proc.stderr}")
            val_report = json.loads(val_proc.stdout)
            bad_findings = [
                f for f in val_report.get("findings", [])
                if f.get("severity") in ("error", "warning")
            ]
            self.assertEqual(bad_findings, [], f"Unexpected plugin findings: {bad_findings}")

        # External third-party skills.json MUST NOT be deleted by _remove_managed_skills_json
        user_skills_proj = os.path.join(self.tmp.name, "user_skills_json_proj")
        user_agents_dir = Path(user_skills_proj, ".agents")
        user_agents_dir.mkdir(parents=True, exist_ok=True)
        user_skills_json = user_agents_dir / "skills.json"
        user_skills_payload = {"entries": [{"path": "D:/team-shared/custom-skills", "include_only": ["my-custom-skill"]}]}
        user_skills_json.write_text(json.dumps(user_skills_payload), encoding="utf-8")
        install_agent_env.install_ngpowers(
            user_skills_proj,
            selected_envs=["antigravity"],
            install_cli=False,
            install_scope="project",
            preset="pdlc-lite",
            quiet=True,
        )
        self.assertTrue(user_skills_json.is_file())
        self.assertEqual(json.loads(user_skills_json.read_text(encoding="utf-8")), user_skills_payload)
        self.assertFalse((Path(user_skills_proj, ".agents", "plugins", "ngpowers-mcp", "mcp_config.json")).exists())

        # Add custom user skill & custom plugin that must be preserved across updates/reconfigure/uninstall
        custom_skill = Path(proj, ".agents", "skills", "team-custom-skill")
        custom_skill.mkdir(parents=True, exist_ok=True)
        (custom_skill / "SKILL.md").write_text("---\nname: team-custom-skill\ndescription: keep\n---\n", encoding="utf-8")
        custom_plugin = Path(proj, ".agents", "plugins", "team-custom-plugin")
        custom_plugin.mkdir(parents=True, exist_ok=True)
        (custom_plugin / "plugin.json").write_text('{"name":"team-custom-plugin","version":"1.0.0"}', encoding="utf-8")

        # Update preset -> removes disabled materialized skills, refreshes --profile, preserves custom skill & plugin
        upd = install_agent_env.update_ngpowers(
            proj,
            selected_envs=["antigravity", "cursor"],
            preset="pdlc-lite",
            quiet=True,
        )
        self.assertEqual(upd["mcp_profile"], "pdlc")
        self.assertFalse((agents_dir / "skills" / "ngpowers-pslc-triage").exists())
        self.assertTrue((agents_dir / "skills" / "ngpowers-coder" / "SKILL.md").is_file())
        upd_mcp = json.loads(mcp_cfg_path.read_text(encoding="utf-8"))
        upd_srv = upd_mcp["mcpServers"]["ngpowers-triage"]
        self.assertIn("--mode", upd_srv["args"])
        self.assertEqual(upd_srv["args"][upd_srv["args"].index("--mode") + 1], "resources")
        self.assertNotIn("--profile", upd_srv["args"])
        self.assertEqual(upd_srv["env"]["NGPOWERS_MCP_MODE"], "resources")
        self.assertNotIn("NGPOWERS_MCP_PROFILE", upd_srv["env"])
        self.assertTrue((custom_skill / "SKILL.md").is_file())
        self.assertTrue((custom_plugin / "plugin.json").is_file())

        # Reconfigure deselecting antigravity -> cleans materialized skills & MCP plugin, preserves user skill & plugin
        reconf = install_agent_env.install_ngpowers(
            proj,
            selected_envs=["cursor"],
            install_cli=False,
            preset="pdlc-lite",
            quiet=True,
        )
        self.assertEqual(reconf["status"], "success")
        self.assertFalse(plugin_dir.exists())
        self.assertFalse(os.path.exists(os.path.join(proj, ".agents", "skills", "ngpowers-coder")))
        self.assertTrue((custom_skill / "SKILL.md").is_file())
        self.assertTrue((custom_plugin / "plugin.json").is_file())
        reconf_gitignore = Path(proj, ".gitignore").read_text(encoding="utf-8")
        self.assertNotIn(".agents/skills.json", reconf_gitignore)
        self.assertNotIn(".agents/plugins/ngpowers-mcp/", reconf_gitignore)

        # Clean uninstall without custom files removes materialized skills and .agents/ completely
        proj_clean = os.path.join(self.tmp.name, "agy_clean_uninstall")
        os.makedirs(proj_clean, exist_ok=True)
        install_agent_env.install_ngpowers(
            proj_clean,
            selected_envs=["antigravity"],
            install_cli=False,
            install_scope="project",
            preset="pdlc-standard",
            mcp_mode="resources",
            quiet=True,
        )
        self.assertTrue(Path(proj_clean, ".agents", "skills", "ngpowers-coder", "SKILL.md").is_file())
        self.assertTrue(Path(proj_clean, ".agents", "plugins", "ngpowers-mcp", "mcp_config.json").is_file())
        install_agent_env.uninstall_ngpowers(proj_clean)
        self.assertFalse(os.path.exists(os.path.join(proj_clean, ".agents")))

        # Global scope never creates <target_dir>/.agents/
        proj_global = os.path.join(self.tmp.name, "agy_global_scope")
        os.makedirs(proj_global, exist_ok=True)
        install_agent_env.install_ngpowers(
            proj_global,
            selected_envs=["antigravity"],
            install_cli=False,
            install_scope="global",
            preset="e2e-standard",
            quiet=True,
        )
        self.assertFalse(os.path.exists(os.path.join(proj_global, ".agents")))

    def test_always_on_orchestration_and_native_agent_profiles_lifecycle(self):
        proj = os.path.join(self.tmp.name, "multi_ide_agents_proj")
        os.makedirs(os.path.join(proj, ".git", "hooks"), exist_ok=True)

        envs = ["claude", "cursor", "opencode", "antigravity", "windsurf"]
        res = install_agent_env.install_ngpowers(
            proj,
            selected_envs=envs,
            install_cli=False,
            install_scope="project",
            preset="pdlc-standard",
            profile={"agent_roster": "full"},
            quiet=True,
        )
        self.assertEqual(res["status"], "success")
        self.assertIn("ngpowers-agent-team", res["enabled_skills"])
        self.assertIn("ngpowers-backend-dev.md", res["installed_agents"])
        self.assertIn("ngpowers-qa.md", res["installed_agents"])
        self.assertIn("ngpowers-code-reviewer.md", res["installed_agents"])
        self.assertIn("ngpowers-security.md", res["installed_agents"])

        # All IDE entry docs get the Always-On Multi-Role & Parallel Execution block
        for doc_rel in ("CLAUDE.md", ".cursor/rules/ngpowers.mdc", "AGENTS.md", "GEMINI.md", ".windsurf/rules/ngpowers.md"):
            doc_txt = Path(proj, doc_rel).read_text(encoding="utf-8")
            self.assertIn("Multi-Role & Parallel Execution Policy (Always-On)", doc_txt, f"Missing policy in {doc_rel}")
            self.assertIn("org_mode=small_team", doc_txt, f"Missing org_mode in {doc_rel}")
            self.assertIn("ngpowers-agent-team/SKILL.md", doc_txt, f"Missing team skill ref in {doc_rel}")

        # Native agent profiles synced to .ngpowers/agents and all NATIVE_AGENT_ENVS
        for rel_dir in (".ngpowers/agents", ".claude/agents", ".cursor/agents", ".opencode/agents", ".agents/agents"):
            self.assertTrue(Path(proj, rel_dir, "ngpowers-backend-dev.md").is_file(), f"Missing agent in {rel_dir}")
            self.assertTrue(Path(proj, rel_dir, "ngpowers-security.md").is_file(), f"Missing security agent in {rel_dir}")

        # Managed gitignore ignores ngpowers-*.md without hiding user custom agent files
        gitignore_txt = Path(proj, ".gitignore").read_text(encoding="utf-8")
        self.assertIn(".ngpowers/agents/", gitignore_txt)
        self.assertIn(".claude/agents/ngpowers-*.md", gitignore_txt)
        self.assertIn(".cursor/agents/ngpowers-*.md", gitignore_txt)

        # Custom user agent preserved while stale ngpowers-* agent is cleaned up on update
        custom_agent = Path(proj, ".claude", "agents", "team-custom-role.md")
        custom_agent.write_text("---\nname: team-custom-role\ndescription: keep\n---\n", encoding="utf-8")
        stale_agent = Path(proj, ".claude", "agents", "ngpowers-obsolete.md")
        stale_agent.write_text("---\nname: ngpowers-obsolete\ndescription: drop\n---\n", encoding="utf-8")

        upd = install_agent_env.update_ngpowers(
            proj,
            selected_envs=envs,
            preset="pdlc-lite",
            quiet=True,
        )
        self.assertIn("ngpowers-agent-team", upd["enabled_skills"])
        self.assertTrue(custom_agent.is_file())
        self.assertFalse(stale_agent.exists())
        claude_md = Path(proj, "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("org_mode=solo", claude_md)
        self.assertIn("competence-lens switching", claude_md)

        # Reconfigure deselecting claude removes managed agents but keeps user custom agent
        install_agent_env.install_ngpowers(
            proj,
            selected_envs=["cursor"],
            install_cli=False,
            preset="pdlc-standard",
            quiet=True,
        )
        self.assertFalse(Path(proj, ".claude", "agents", "ngpowers-backend-dev.md").exists())
        self.assertTrue(custom_agent.is_file())

        # Clean uninstall removes all managed agent dirs completely when no user files remain
        proj_clean = os.path.join(self.tmp.name, "multi_ide_clean_uninstall")
        os.makedirs(proj_clean, exist_ok=True)
        install_agent_env.install_ngpowers(
            proj_clean,
            selected_envs=["claude", "cursor", "opencode", "antigravity"],
            install_cli=False,
            preset="pdlc-standard",
            quiet=True,
        )
        install_agent_env.uninstall_ngpowers(proj_clean)
        for env_dir in (".claude", ".cursor", ".opencode", ".agents"):
            self.assertFalse(os.path.exists(os.path.join(proj_clean, env_dir)), f"Leftover dir after uninstall: {env_dir}")
        self.assertFalse(os.path.exists(os.path.join(proj_clean, ".ngpowers", "agents")))

    def test_antigravity_agent_frontmatter_least_privilege_and_other_ides_preserved(self):
        import re
        import yaml

        proj = os.path.join(self.tmp.name, "agy_agent_perms_proj")
        os.makedirs(os.path.join(proj, ".git", "hooks"), exist_ok=True)
        Path(proj, "go.mod").write_text("module example.com/svc\ngo 1.22\n", encoding="utf-8")
        Path(proj, "package.json").write_text('{"name":"web"}', encoding="utf-8")

        res = install_agent_env.install_ngpowers(
            proj,
            selected_envs=["antigravity", "claude", "cursor", "opencode"],
            install_cli=False,
            install_scope="project",
            preset="pdlc-standard",
            profile={"agent_roster": "full", "stacks": ["go", "frontend", "sql"]},
            quiet=True,
        )
        self.assertEqual(res["status"], "success")

        expected_write_tools = [
            "read_file",
            "edit_file",
            "write_file",
            "run_command",
            "manage_task",
            "search_web",
        ]
        expected_readonly_tools = [
            "read_file",
            "run_command",
            "manage_task",
            "search_web",
        ]
        write_roles = {
            "ngpowers-backend-dev",
            "ngpowers-frontend-dev",
            "ngpowers-dba",
            "ngpowers-qa",
        }
        readonly_roles = {
            "ngpowers-architect",
            "ngpowers-code-reviewer",
            "ngpowers-security",
            "ngpowers-analyst",
            "ngpowers-product-owner",
        }

        src_profiles = sorted((ROOT / "agents").glob("ngpowers-*.md"))
        self.assertEqual({p.stem for p in src_profiles}, write_roles | readonly_roles)

        fm_re = re.compile(r"^---\r?\n(.*?)\r?\n---(?:\r?\n|$)", re.DOTALL)
        for src_p in src_profiles:
            src_txt = src_p.read_text(encoding="utf-8")
            src_match = fm_re.match(src_txt)
            self.assertIsNotNone(src_match)
            src_meta = yaml.safe_load(src_match.group(1))
            src_body = src_txt[src_match.end():].lstrip("\r\n")

            # 1. Antigravity (.agents/agents/*.md) gets explicit subagent/mainAgent/tools frontmatter
            agy_p = Path(proj, ".agents", "agents", src_p.name)
            self.assertTrue(agy_p.is_file(), f"Missing Antigravity agent: {agy_p}")
            agy_txt = agy_p.read_text(encoding="utf-8")
            agy_match = fm_re.match(agy_txt)
            self.assertIsNotNone(agy_match, f"Missing YAML frontmatter in {agy_p}")
            agy_meta = yaml.safe_load(agy_match.group(1))
            agy_body = agy_txt[agy_match.end():].lstrip("\r\n")

            self.assertEqual(agy_meta.get("name"), src_meta.get("name"))
            self.assertEqual(agy_meta.get("description"), src_meta.get("description"))
            self.assertIs(agy_meta.get("subagent"), True, f"{src_p.name} missing subagent: true")
            self.assertIs(agy_meta.get("mainAgent"), False, f"{src_p.name} missing mainAgent: false")
            expected_tools = expected_write_tools if src_p.stem in write_roles else expected_readonly_tools
            self.assertEqual(agy_meta.get("tools"), expected_tools, f"Unexpected tools for {src_p.name}")
            self.assertNotIn("call_mcp_tool", agy_meta.get("tools", []))
            if src_p.stem in readonly_roles:
                self.assertNotIn("edit_file", agy_meta.get("tools", []))
                self.assertNotIn("write_file", agy_meta.get("tools", []))
            self.assertEqual(agy_body.strip(), src_body.strip())

            # 2. Canonical .ngpowers/agents/ and .claude/.cursor preserve original format
            for rel_dir in (".ngpowers/agents", ".claude/agents", ".cursor/agents"):
                other_p = Path(proj, rel_dir, src_p.name)
                self.assertTrue(other_p.is_file(), f"Missing agent in {rel_dir}: {src_p.name}")
                other_txt = other_p.read_text(encoding="utf-8")
                self.assertEqual(other_txt, src_txt, f"Format changed unexpectedly in {other_p}")
                other_match = fm_re.match(other_txt)
                other_meta = yaml.safe_load(other_match.group(1))
                self.assertNotIn("subagent", other_meta)
                self.assertNotIn("mainAgent", other_meta)
                self.assertNotIn("tools", other_meta)

            # 2b. OpenCode (.opencode/agents/*.md) injects mode: subagent without Antigravity-only fields
            oc_p = Path(proj, ".opencode", "agents", src_p.name)
            self.assertTrue(oc_p.is_file(), f"Missing OpenCode agent: {oc_p}")
            oc_txt = oc_p.read_text(encoding="utf-8")
            oc_match = fm_re.match(oc_txt)
            self.assertIsNotNone(oc_match, f"Missing YAML frontmatter in {oc_p}")
            oc_meta = yaml.safe_load(oc_match.group(1))
            oc_body = oc_txt[oc_match.end():].lstrip("\r\n")
            self.assertEqual(oc_meta.get("name"), src_meta.get("name"))
            self.assertEqual(oc_meta.get("description"), src_meta.get("description"))
            self.assertEqual(oc_meta.get("mode"), "subagent")
            self.assertNotIn("subagent", oc_meta)
            self.assertNotIn("mainAgent", oc_meta)
            self.assertNotIn("tools", oc_meta)
            self.assertEqual(oc_body.strip(), src_body.strip())

        # 3. Legacy .agents/agents/ files (without tools or with stale call_mcp_tool) get upgraded on update, preserving custom agents
        custom_agy = Path(proj, ".agents", "agents", "custom-team-agent.md")
        custom_agy.write_text("---\nname: custom-team-agent\ndescription: keep\n---\nBody\n", encoding="utf-8")
        legacy_backend = Path(proj, ".agents", "agents", "ngpowers-backend-dev.md")
        legacy_backend.write_text("---\nname: ngpowers-backend-dev\ndescription: old\n---\nOld\n", encoding="utf-8")
        stale_qa = Path(proj, ".agents", "agents", "ngpowers-qa.md")
        stale_qa.write_text(
            "---\nname: ngpowers-qa\ndescription: old\nsubagent: true\nmainAgent: false\n"
            "tools: [read_file, edit_file, write_file, run_command, manage_task, search_web, call_mcp_tool]\n---\nOld QA\n",
            encoding="utf-8",
        )

        install_agent_env.update_ngpowers(
            proj,
            selected_envs=["antigravity", "claude", "cursor", "opencode"],
            preset="pdlc-standard",
            quiet=True,
        )
        upgraded_meta = yaml.safe_load(fm_re.match(legacy_backend.read_text(encoding="utf-8")).group(1))
        self.assertIs(upgraded_meta.get("subagent"), True)
        self.assertIs(upgraded_meta.get("mainAgent"), False)
        self.assertEqual(upgraded_meta.get("tools"), expected_write_tools)
        upgraded_qa_meta = yaml.safe_load(fm_re.match(stale_qa.read_text(encoding="utf-8")).group(1))
        self.assertEqual(upgraded_qa_meta.get("tools"), expected_write_tools)
        self.assertNotIn("call_mcp_tool", upgraded_qa_meta.get("tools", []))
        self.assertTrue(custom_agy.is_file())

        # 4. Direct _sync_managed_agents preserves canonical .ngpowers/agents vs Antigravity .agents/agents
        direct_proj = os.path.join(self.tmp.name, "direct_sync_agents")
        install_agent_env._sync_managed_agents(os.path.join(direct_proj, ".ngpowers", "agents"), str(ROOT))
        install_agent_env._sync_managed_agents(os.path.join(direct_proj, ".agents", "agents"), str(ROOT))
        direct_ng = Path(direct_proj, ".ngpowers", "agents", "ngpowers-backend-dev.md").read_text(encoding="utf-8")
        direct_agy = Path(direct_proj, ".agents", "agents", "ngpowers-backend-dev.md").read_text(encoding="utf-8")
        self.assertNotIn("tools:", direct_ng)
        self.assertIn("subagent: true", direct_agy)
        self.assertIn("edit_file", direct_agy)

        # 5. Lean roster consistency between .ngpowers/agents and .agents/agents
        lean_proj = os.path.join(self.tmp.name, "lean_consistency_proj")
        os.makedirs(lean_proj, exist_ok=True)
        install_agent_env.install_ngpowers(
            lean_proj,
            selected_envs=["antigravity"],
            install_cli=False,
            preset="pdlc-standard",
            profile={"stacks": ["go", "frontend"]},
            quiet=True,
        )
        ng_list = sorted(os.listdir(os.path.join(lean_proj, ".ngpowers", "agents")))
        agy_list = sorted(os.listdir(os.path.join(lean_proj, ".agents", "agents")))
        self.assertEqual(ng_list, agy_list)
        self.assertLessEqual(len(agy_list), 5)

        # 6. Global scope Antigravity sync populates ~/.agents/agents with adapted frontmatter while keeping $NGPOWERS_HOME/agents canonical
        global_ag_proj = os.path.join(self.tmp.name, "agy_global_agents_proj")
        os.makedirs(global_ag_proj, exist_ok=True)
        install_agent_env.install_ngpowers(
            global_ag_proj,
            selected_envs=["antigravity"],
            install_cli=False,
            install_scope="global",
            preset="pdlc-standard",
            profile={"agent_roster": "full", "stacks": ["go", "frontend", "sql"]},
            quiet=True,
        )
        self.assertFalse(os.path.exists(os.path.join(global_ag_proj, ".agents")))
        global_agents_dir = Path(self.home_dir) / ".agents" / "agents"
        canonical_home_agents_dir = Path(self.home_dir) / "agents"
        for src_p in src_profiles:
            g_agy_p = global_agents_dir / src_p.name
            self.assertTrue(g_agy_p.is_file(), f"Missing global Antigravity agent: {g_agy_p}")
            g_meta = yaml.safe_load(fm_re.match(g_agy_p.read_text(encoding="utf-8")).group(1))
            self.assertIs(g_meta.get("subagent"), True)
            self.assertIs(g_meta.get("mainAgent"), False)
            expected_tools = expected_write_tools if src_p.stem in write_roles else expected_readonly_tools
            self.assertEqual(g_meta.get("tools"), expected_tools)

            c_meta = yaml.safe_load(fm_re.match((canonical_home_agents_dir / src_p.name).read_text(encoding="utf-8")).group(1))
            self.assertNotIn("tools", c_meta)

        # 7. Case-insensitive .AGENTS/agents detection in _sync_managed_agents
        case_dir = os.path.join(self.tmp.name, "case_insensitive_agents")
        install_agent_env._sync_managed_agents(
            os.path.join(case_dir, ".AGENTS", "agents"),
            str(ROOT),
            agent_files=["ngpowers-backend-dev.md"],
            env_key=None,
        )
        case_meta = yaml.safe_load(
            fm_re.match(Path(case_dir, ".AGENTS", "agents", "ngpowers-backend-dev.md").read_text(encoding="utf-8")).group(1)
        )
        self.assertIs(case_meta.get("subagent"), True)
        self.assertIs(case_meta.get("mainAgent"), False)
        self.assertEqual(case_meta.get("tools"), expected_write_tools)

    def test_cli_and_reconfigure_explicit_org_roster_and_admin_overrides(self):
        import yaml

        proj = os.path.join(self.tmp.name, "cli_overrides_proj")
        os.makedirs(proj, exist_ok=True)
        Path(proj, "main.py").write_text("print('ok')\n", encoding="utf-8")

        # 1. Explicit CLI flags must NOT be overwritten by --preset (pdlc-lite defaults org_mode=solo)
        proc_install = subprocess.run(
            [
                sys.executable,
                "-m", "ngpowers.cli.installer",
                "install",
                "--dir",
                proj,
                "--env",
                "opencode",
                "--preset",
                "pdlc-lite",
                "--org-mode",
                "small_team",
                "--agent-roster",
                "full",
                "--include-admin-skills",
                "--no-cli",
                "--non-interactive",
                "--quiet",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(proc_install.returncode, 0, proc_install.stderr)

        prof1 = yaml.safe_load(Path(proj, ".ngpowers", "profile.yml").read_text(encoding="utf-8"))["profile"]
        self.assertEqual(prof1["org_mode"], "small_team")
        self.assertEqual(prof1["agent_roster"], "full")
        self.assertIs(prof1["include_admin_skills"], True)
        self.assertTrue((Path(proj) / ".opencode" / "skills" / "ngpowers-bootstrap").exists())
        self.assertTrue((Path(proj) / ".opencode" / "skills" / "ngpowers-grill-me").exists())
        self.assertGreaterEqual(len(os.listdir(Path(proj, ".opencode", "agents"))), 9)
        self.assertIn("org_mode=small_team", Path(proj, "AGENTS.md").read_text(encoding="utf-8"))

        # 2. Reconfigure with --preset pdlc-standard (which defaults org_mode=small_team) + explicit overrides
        proc_reconf = subprocess.run(
            [
                sys.executable,
                "-m", "ngpowers.cli.installer",
                "reconfigure",
                "--dir",
                proj,
                "--env",
                "opencode",
                "--preset",
                "pdlc-standard",
                "--org-mode",
                "solo",
                "--agent-roster",
                "lean",
                "--no-include-admin-skills",
                "--no-cli",
                "--non-interactive",
                "--quiet",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(proc_reconf.returncode, 0, proc_reconf.stderr)

        prof2 = yaml.safe_load(Path(proj, ".ngpowers", "profile.yml").read_text(encoding="utf-8"))["profile"]
        self.assertEqual(prof2["org_mode"], "solo")
        self.assertEqual(prof2["agent_roster"], "lean")
        self.assertIs(prof2["include_admin_skills"], False)
        self.assertFalse((Path(proj) / ".opencode" / "skills" / "ngpowers-bootstrap").exists())
        self.assertTrue((Path(proj) / ".opencode" / "skills" / "ngpowers-grill-me").exists())
        self.assertLessEqual(len(os.listdir(Path(proj, ".opencode", "agents"))), 4)
        self.assertIn("org_mode=solo", Path(proj, "AGENTS.md").read_text(encoding="utf-8"))

        # 3. Omitting flags preserves default preset behavior
        proj_def = os.path.join(self.tmp.name, "cli_default_proj")
        os.makedirs(proj_def, exist_ok=True)
        proc_def = subprocess.run(
            [
                sys.executable,
                "-m", "ngpowers.cli.installer",
                "install",
                "--dir",
                proj_def,
                "--env",
                "opencode",
                "--preset",
                "pdlc-lite",
                "--no-cli",
                "--non-interactive",
                "--quiet",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(proc_def.returncode, 0, proc_def.stderr)
        prof_def = yaml.safe_load(Path(proj_def, ".ngpowers", "profile.yml").read_text(encoding="utf-8"))["profile"]
        self.assertEqual(prof_def["org_mode"], "solo")
        self.assertEqual(prof_def["agent_roster"], "lean")
        self.assertIs(prof_def["include_admin_skills"], False)

    def test_update_cleans_legacy_dangling_scripts_links_and_preserves_custom_dirs(self):
        proj = os.path.join(self.tmp.name, "legacy_scripts_cleanup_proj")
        os.makedirs(os.path.join(proj, ".ngpowers"), exist_ok=True)
        os.makedirs(os.path.join(proj, ".cursor"), exist_ok=True)
        os.makedirs(os.path.join(proj, ".agents", "scripts"), exist_ok=True)
        (Path(proj) / ".agents" / "scripts" / "custom.py").write_text("# user script\n", encoding="utf-8")

        custom_external = os.path.join(self.tmp.name, "external_user_scripts")
        os.makedirs(custom_external, exist_ok=True)
        (Path(custom_external) / "keep.py").write_text("# external\n", encoding="utf-8")

        # Point legacy junctions at <ROOT>/scripts (which no longer exists in Variant 4B)
        legacy_target = os.path.join(str(ROOT), "scripts")
        ngp_legacy_scripts = os.path.join(proj, ".ngpowers", "scripts")
        cursor_legacy_scripts = os.path.join(proj, ".cursor", "scripts")
        opencode_custom_link = os.path.join(proj, ".opencode", "scripts")
        os.makedirs(os.path.join(proj, ".opencode"), exist_ok=True)

        install_agent_env.create_symlink(legacy_target, ngp_legacy_scripts, is_dir=True)
        install_agent_env.create_symlink(legacy_target, cursor_legacy_scripts, is_dir=True)
        install_agent_env.create_symlink(custom_external, opencode_custom_link, is_dir=True)

        self.assertTrue(install_agent_env.is_junction_or_symlink(ngp_legacy_scripts))
        self.assertTrue(install_agent_env.is_junction_or_symlink(cursor_legacy_scripts))

        install_agent_env.update_ngpowers(
            proj,
            selected_envs=["cursor", "antigravity", "opencode"],
            install_cli=False,
            preset="pdlc-lite",
            quiet=True,
        )

        # Legacy junctions pointing to removed <ROOT>/scripts are cleaned up
        self.assertFalse(os.path.lexists(ngp_legacy_scripts))
        self.assertFalse(os.path.lexists(cursor_legacy_scripts))
        # User real dir and external symlink/junction are preserved intact
        self.assertTrue((Path(proj) / ".agents" / "scripts" / "custom.py").is_file())
        self.assertTrue(install_agent_env.is_junction_or_symlink(opencode_custom_link))
        self.assertTrue((Path(opencode_custom_link) / "keep.py").is_file())

    def test_uninstall_removes_only_ngpowers_git_hooks_and_preserves_custom_hooks(self):
        proj = os.path.join(self.tmp.name, "uninstall_hooks_proj")
        hooks_dir = Path(proj, ".git", "hooks")
        hooks_dir.mkdir(parents=True, exist_ok=True)

        install_agent_env.install_ngpowers(
            proj,
            selected_envs=["cursor"],
            install_cli=False,
            preset="pdlc-lite",
            quiet=True,
        )

        # Verify NGPowers hooks were installed and replace pre-commit with a custom hook
        pre_commit = hooks_dir / "pre-commit"
        post_merge = hooks_dir / "post-merge"
        post_checkout = hooks_dir / "post-checkout"
        pre_push = hooks_dir / "pre-push"
        self.assertTrue(pre_commit.is_file())
        self.assertTrue(post_merge.is_file())
        self.assertTrue(post_checkout.is_file())

        custom_content = "#!/bin/sh\necho custom-hook\n"
        pre_commit.write_text(custom_content, encoding="utf-8")
        pre_push.write_text("#!/bin/sh\n# NGPowers Pre-Push Gate:\nexit 0\n", encoding="utf-8")

        install_agent_env.uninstall_ngpowers(proj)

        self.assertTrue(pre_commit.is_file())
        self.assertEqual(pre_commit.read_text(encoding="utf-8"), custom_content)
        self.assertFalse(post_merge.exists())
        self.assertFalse(post_checkout.exists())
        self.assertFalse(pre_push.exists())

    def test_should_run_wizard_respects_explicit_env_and_scope_overrides(self):
        import argparse

        def _ns(**kwargs):
            defaults = {
                "org_mode": None,
                "agent_roster": None,
                "include_admin_skills": None,
                "mcp_mode": None,
                "lang": None,
                "template_pack": None,
                "scope": None,
                "env": None,
                "events": None,
                "onboard_pslc": False,
                "board": None,
                "board_port": None,
                "board_launch": None,
                "board_driver": None,
                "board_mcp_app": None,
                "interactive": False,
                "non_interactive": False,
                "preset": None,
            }
            defaults.update(kwargs)
            return argparse.Namespace(**defaults)

        self.assertTrue(install_agent_env._should_run_wizard(_ns(), "init", True))
        self.assertTrue(install_agent_env._should_run_wizard(_ns(), "reconfigure", True))
        self.assertFalse(install_agent_env._should_run_wizard(_ns(), "init", False))
        self.assertFalse(install_agent_env._should_run_wizard(_ns(env=["cursor"]), "reconfigure", True))
        self.assertFalse(install_agent_env._should_run_wizard(_ns(scope="global"), "init", True))
        self.assertFalse(install_agent_env._should_run_wizard(_ns(onboard_pslc=True), "init", True))
        self.assertTrue(install_agent_env._should_run_wizard(_ns(interactive=True, env=["cursor"]), "install", True))
        self.assertTrue(install_agent_env._should_run_wizard(_ns(interactive=True, events="on"), "init", True))
        self.assertTrue(install_agent_env._should_run_wizard(_ns(interactive=True, board="on"), "reconfigure", True))
        self.assertFalse(install_agent_env._should_run_wizard(_ns(interactive=True, non_interactive=True), "init", True))

        # Action flag conflicts must fail closed
        import argparse
        parser = argparse.ArgumentParser()
        def _act_ns(action=None, init=False, reconfigure=False, update=False, uninstall=False):
            return argparse.Namespace(action=action, init=init, reconfigure=reconfigure, update=update, uninstall=uninstall)
        self.assertEqual(install_agent_env._resolve_action(parser, _act_ns()), "install")
        self.assertEqual(install_agent_env._resolve_action(parser, _act_ns(action="init")), "init")
        self.assertEqual(install_agent_env._resolve_action(parser, _act_ns(update=True)), "update")
        with self.assertRaises(SystemExit):
            install_agent_env._resolve_action(parser, _act_ns(init=True, update=True))
        with self.assertRaises(SystemExit):
            install_agent_env._resolve_action(parser, _act_ns(action="init", update=True))

    def test_custom_git_hook_backup_chaining_restore_and_split_repo_uninstall(self):
        root_proj = Path(self.tmp.name, "hook_chain_root")
        child_repo = root_proj / "services" / "orders-api"
        (root_proj / ".git" / "hooks").mkdir(parents=True, exist_ok=True)
        (child_repo / ".git" / "hooks").mkdir(parents=True, exist_ok=True)
        (root_proj / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (root_proj / ".ngpowers" / "config.yml").write_text(
            'version: "2.0"\ncomponents:\n  orders-api:\n    path: "services/orders-api"\n',
            encoding="utf-8",
        )

        custom_hook = "#!/bin/sh\necho user-pre-commit\n"
        (root_proj / ".git" / "hooks" / "pre-commit").write_text(custom_hook, encoding="utf-8")

        install_agent_env.install_ngpowers(
            str(root_proj),
            selected_envs=["claude"],
            install_cli=False,
            preset="pdlc-lite",
            quiet=True,
        )

        root_pre = root_proj / ".git" / "hooks" / "pre-commit"
        root_backup = root_proj / ".git" / "hooks" / "pre-commit.ngpowers-user-backup"
        child_pre = child_repo / ".git" / "hooks" / "pre-commit"
        self.assertTrue(root_backup.is_file())
        self.assertEqual(root_backup.read_text(encoding="utf-8"), custom_hook)
        self.assertIn("pre-commit.ngpowers-user-backup", root_pre.read_text(encoding="utf-8"))
        self.assertTrue(child_pre.is_file())

        install_agent_env.uninstall_ngpowers(str(root_proj))

        self.assertFalse(root_backup.exists())
        self.assertTrue(root_pre.is_file())
        self.assertEqual(root_pre.read_text(encoding="utf-8"), custom_hook)
        self.assertFalse(child_pre.exists())

    def test_windsurf_migration_vscode_copilot_mcp_scoping_and_manifestless_uninstall(self):
        proj = Path(self.tmp.name, "ide_modern_proj")
        proj.mkdir(parents=True, exist_ok=True)
        (proj / ".windsurfrules").write_text(
            "# User windsurf note\n"
            f"{install_agent_env.MARKER_START}\nold block\n{install_agent_env.MARKER_END}\n",
            encoding="utf-8",
        )
        (proj / "CLAUDE.md").write_text("# Pure user Claude doc\n", encoding="utf-8")

        # Pure claude install with mcp_mode=resources must NOT create spurious .vscode/mcp.json
        claude_proj = Path(self.tmp.name, "pure_claude_mcp")
        claude_proj.mkdir(parents=True, exist_ok=True)
        install_agent_env.install_ngpowers(
            str(claude_proj),
            selected_envs=["claude"],
            install_cli=False,
            preset="pdlc-lite",
            mcp_mode="resources",
            quiet=True,
        )
        self.assertFalse((claude_proj / ".vscode" / "mcp.json").exists())

        # Windsurf + VS Code install migrates legacy .windsurfrules, writes .windsurf/rules/ngpowers.md,
        # writes .github/copilot-instructions.md, and creates .vscode/mcp.json
        install_agent_env.install_ngpowers(
            str(proj),
            selected_envs=["windsurf", "vscode"],
            install_cli=False,
            preset="pdlc-lite",
            mcp_mode="resources",
            quiet=True,
        )
        ws_legacy = (proj / ".windsurfrules").read_text(encoding="utf-8")
        self.assertIn("# User windsurf note", ws_legacy)
        self.assertNotIn(install_agent_env.MARKER_START, ws_legacy)
        ws_rule = (proj / ".windsurf" / "rules" / "ngpowers.md").read_text(encoding="utf-8")
        self.assertIn("../../.ngpowers/rules/ngpowers/RULES.md", ws_rule)
        self.assertNotIn("file:///", ws_rule)
        copilot_txt = (proj / ".github" / "copilot-instructions.md").read_text(encoding="utf-8")
        self.assertIn("../.ngpowers/rules/ngpowers/RULES.md", copilot_txt)
        self.assertTrue((proj / ".vscode" / "mcp.json").is_file())

        # Delete .installed_manifest.json and verify fallback cleanup still strips markers
        # while preserving unmarked user docs
        (proj / ".ngpowers" / ".installed_manifest.json").unlink()
        install_agent_env.uninstall_ngpowers(str(proj))
        self.assertFalse((proj / ".windsurf" / "rules" / "ngpowers.md").exists())
        self.assertFalse((proj / ".github" / "copilot-instructions.md").exists())
        self.assertFalse((proj / ".vscode" / "mcp.json").exists())
        self.assertEqual((proj / "CLAUDE.md").read_text(encoding="utf-8"), "# Pure user Claude doc\n")

    def test_codex_and_opencode_shared_agents_md_and_toml_profiles(self):
        import re
        import tomllib
        import yaml

        proj = Path(self.tmp.name) / "codex_opencode_proj"
        (proj / ".git").mkdir(parents=True, exist_ok=True)

        res = install_agent_env.install_ngpowers(
            str(proj),
            selected_envs=["opencode", "codex"],
            install_cli=False,
            preset="pdlc-standard",
            profile={"agent_roster": "full"},
            quiet=True,
        )
        self.assertEqual(res["status"], "success")

        manifest = json.loads((proj / ".ngpowers" / ".installed_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["managed_docs"].count("AGENTS.md"), 1)
        self.assertTrue((proj / "AGENTS.md").is_file())

        gitignore_txt = (proj / ".gitignore").read_text(encoding="utf-8")
        self.assertIn(".codex/agents/ngpowers-*.toml", gitignore_txt)
        self.assertIn(".opencode/agents/ngpowers-*.md", gitignore_txt)

        fm_re = re.compile(r"^---\r?\n(.*?)\r?\n---(?:\r?\n|$)", re.DOTALL)
        src_profiles = sorted((ROOT / "agents").glob("ngpowers-*.md"))
        for src_p in src_profiles:
            src_txt = src_p.read_text(encoding="utf-8")
            m = fm_re.match(src_txt)
            self.assertIsNotNone(m)
            src_meta = yaml.safe_load(m.group(1))
            src_body = src_txt[m.end():].replace("\r\n", "\n").strip()

            toml_p = proj / ".codex" / "agents" / f"{src_p.stem}.toml"
            self.assertTrue(toml_p.is_file(), f"Missing Codex agent TOML: {toml_p}")
            parsed = tomllib.loads(toml_p.read_text(encoding="utf-8"))
            self.assertEqual(parsed.get("name"), src_meta.get("name"))
            self.assertEqual(parsed.get("description"), src_meta.get("description"))
            self.assertEqual((parsed.get("developer_instructions") or "").strip(), src_body)

        # Preserve custom user agent across update and uninstall
        custom_toml = proj / ".codex" / "agents" / "custom-team.toml"
        custom_toml.write_text('name = "custom_team"\ndescription = "keep"\ndeveloper_instructions = """\nKeep\n"""\n', encoding="utf-8")

        # Reconfigure to codex only (deselect opencode): AGENTS.md must stay intact
        install_agent_env.update_ngpowers(
            str(proj),
            selected_envs=["codex"],
            install_cli=False,
            preset="pdlc-standard",
            agent_roster="full",
            quiet=True,
        )
        self.assertFalse((proj / ".opencode").exists())
        self.assertIn(install_agent_env.MARKER_START, (proj / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertTrue(custom_toml.is_file())

        install_agent_env.uninstall_ngpowers(str(proj))
        self.assertTrue(custom_toml.is_file())
        self.assertFalse((proj / ".codex" / "agents" / "ngpowers-backend-dev.toml").exists())

    def test_update_ngpowers_forwards_onboard_pslc(self):
        proj = Path(self.tmp.name) / "upd_onboard_pslc"
        proj.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=str(proj), check=True)
        install_agent_env.install_ngpowers(
            str(proj),
            selected_envs=["opencode"],
            install_cli=False,
            preset="pslc-supervised",
            quiet=True,
        )
        upd = install_agent_env.update_ngpowers(
            str(proj),
            selected_envs=["opencode"],
            install_cli=False,
            preset="pslc-supervised",
            onboard_pslc=True,
            quiet=True,
        )
        self.assertIn("pslc_onboard", upd)
        self.assertIsInstance(upd["pslc_onboard"], dict)

        env = os.environ.copy()
        env["FRAMEWORK_ROOT"] = str(ROOT)
        env["PYTHONPATH"] = str(ROOT)
        env["PROJECT_ROOT"] = str(proj)
        env["NGPOWERS_HOME"] = self.home_dir
        # Run WITHOUT --quiet to verify --json produces strictly valid JSON stdout
        # and forwards --onboard-pslc / --events / --board* flags during update.
        cp = subprocess.run(
            [
                sys.executable,
                "-m",
                "ngpowers",
                "update",
                "--dir",
                str(proj),
                "--preset",
                "pslc-supervised",
                "--onboard-pslc",
                "--events",
                "on",
                "--board",
                "on",
                "--board-port",
                "27425",
                "--non-interactive",
                "--no-cli",
                "--json",
            ],
            cwd=str(proj),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        self.assertEqual(cp.returncode, 0, f"stderr={cp.stderr}\nstdout={cp.stdout}")
        payload = json.loads(cp.stdout)
        self.assertEqual(payload.get("status"), "success")
        self.assertIn("pslc_onboard", payload)

        cfg = load_config(str(proj))
        self.assertTrue((cfg.get("events") or {}).get("enabled"))
        self.assertTrue((cfg.get("board") or {}).get("enabled"))
        self.assertEqual((cfg.get("board") or {}).get("port"), 27425)
        addons = set((cfg.get("profile") or {}).get("addons") or [])
        self.assertIn("events", addons)
        self.assertIn("board", addons)

        # Uninstall with --json WITHOUT --quiet must also emit strictly valid JSON stdout
        cp_un = subprocess.run(
            [sys.executable, "-m", "ngpowers", "uninstall", "--dir", str(proj), "--json"],
            cwd=str(proj),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        self.assertEqual(cp_un.returncode, 0, f"stderr={cp_un.stderr}\nstdout={cp_un.stdout}")
        un_payload = json.loads(cp_un.stdout)
        self.assertEqual(un_payload.get("status"), "success")


if __name__ == "__main__":
    unittest.main()

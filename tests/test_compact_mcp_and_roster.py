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
        from ngpowers.sdlc.begin_task import begin_task
        from ngpowers.sdlc.checkpoint import run_checkpoint

        self.assertEqual(mcp_server.VALID_MCP_MODES, ("off", "resources", "bridge"))
        self.assertEqual(mcp_server.DEFAULT_MCP_MODE, "off")

        # Mode matrix: off (0/0), resources (0/5), bridge (1/5)
        self.assertEqual(mcp_server.get_tools_for_mode("off"), [])
        self.assertEqual(mcp_server.get_resources_for_mode("off"), [])
        self.assertEqual(mcp_server.get_tools_for_mode("resources"), [])
        self.assertEqual(len(mcp_server.get_resources_for_mode("resources")), 5)
        self.assertEqual(mcp_server.get_tools_for_mode("bridge"), ["ngpowers_cli"])
        self.assertEqual(len(mcp_server.get_resources_for_mode("bridge")), 5)

        # Bridge catalog validation & dispatch
        bad_cmd = mcp_server.ngpowers_cli(command="nonexistent-cmd")
        self.assertIn("Unknown or disallowed CLI command", bad_cmd)
        disallowed = mcp_server.ngpowers_cli(command="mcp")
        self.assertIn("Unknown or disallowed CLI command", disallowed)
        missing_req = mcp_server.ngpowers_cli(command="worktree", args=["spawn"])
        self.assertTrue("required" in missing_req.lower() or "error" in missing_req.lower(), missing_req)

        # CLI composite macros migrated out of MCP 1.x
        self.assertTrue(callable(begin_task))
        self.assertTrue(callable(run_checkpoint))

        # Apply modes to FastMCP server and verify live registrations
        off_res = mcp_server.apply_mcp_mode("off")
        self.assertEqual(off_res, {"mode": "off", "tools": [], "resources": []})
        self.assertEqual(mcp_server.get_registered_tool_names(), [])
        self.assertEqual(mcp_server.get_registered_resource_uris(), [])

        res_only = mcp_server.apply_mcp_mode("resources")
        self.assertEqual(res_only["tools"], [])
        self.assertEqual(len(res_only["resources"]), 5)
        self.assertEqual(mcp_server.get_registered_tool_names(), [])
        self.assertEqual(set(mcp_server.get_registered_resource_uris()), set(mcp_server.MCP_RESOURCE_URIS))

        bridge_res = mcp_server.apply_mcp_mode("bridge")
        self.assertEqual(bridge_res["tools"], ["ngpowers_cli"])
        self.assertEqual(len(bridge_res["resources"]), 5)
        self.assertEqual(mcp_server.get_registered_tool_names(), ["ngpowers_cli"])
        self.assertEqual(set(mcp_server.get_registered_resource_uris()), set(mcp_server.MCP_RESOURCE_URIS))

        # Restore default CLI-first off state
        mcp_server.apply_mcp_mode("off")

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

        # MCP defaults to off (pure CLI-first): mcp_config.json is omitted and res reports mcp_mode="off"
        self.assertEqual(res.get("mcp_mode"), "off")
        mcp_cfg_path = Path(proj, ".agents", "plugins", "ngpowers-mcp", "mcp_config.json")
        self.assertFalse(mcp_cfg_path.exists())

        # Explicitly enabling resources mounts ngpowers-triage with --mode resources
        res_mcp = install_agent_env.install_ngpowers(
            proj,
            selected_envs=["antigravity"],
            install_cli=False,
            preset="pdlc-standard",
            mcp_mode="resources",
            quiet=True,
        )
        self.assertEqual(res_mcp["status"], "success")
        self.assertEqual(res_mcp.get("mcp_mode"), "resources")
        mcp_cfg = json.loads(mcp_cfg_path.read_text(encoding="utf-8"))
        srv = mcp_cfg["mcpServers"]["ngpowers-triage"]
        self.assertIn("--mode", srv["args"])
        self.assertEqual(srv["args"][srv["args"].index("--mode") + 1], "resources")
        self.assertNotIn("--profile", srv["args"])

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

    def test_mcp_resources_and_cli_macros_end_to_end(self):
        from unittest import mock
        from ngpowers.core.state_db import StateDB
        from ngpowers.core.task_lifecycle import TaskLifecycleFSM
        from ngpowers.sdlc.begin_task import begin_task, resolve_task_cwd
        from ngpowers.sdlc.checkpoint import run_checkpoint

        proj = os.path.join(self.tmp.name, "macro_e2e")
        os.makedirs(os.path.join(proj, ".ngpowers"), exist_ok=True)
        Path(proj, ".ngpowers", "profile.yml").write_text("mcp_mode: resources\n", encoding="utf-8")
        Path(proj, "ok.py").write_text("def ok():\n    return 1\n", encoding="utf-8")
        bad_py = os.path.join(proj, "bad.py")
        Path(bad_py).write_text("def broken(:\n", encoding="utf-8")

        db_path = os.path.join(proj, ".ngpowers", "state.db")
        db = StateDB(db_path)
        db.init_task("TASK-RES1", "feat/task-res1")
        db.close()

        prev_cwd = os.getcwd()
        prev_proj = os.environ.get("PROJECT_ROOT")
        os.environ["PROJECT_ROOT"] = proj
        os.chdir(proj)
        try:
            with mock.patch.object(mcp_server.worktree_dashboard, "generate_dashboard_data", return_value={"worktrees": [{"branch": "feat/wt1"}]}):
                st = json.loads(mcp_server.resource_status())
            self.assertEqual(st["mcp_mode"], "resources")
            self.assertEqual(st["active_tasks"], 1)
            self.assertEqual(st["active_worktrees"], 1)

            with mock.patch.object(mcp_server.worktree_dashboard, "generate_dashboard_data", return_value=None):
                st_empty = json.loads(mcp_server.resource_status())
            self.assertEqual(st_empty["active_worktrees"], 0)

            tasks_res = json.loads(mcp_server.resource_tasks())
            self.assertGreaterEqual(tasks_res["count"], 1)
            self.assertTrue(json.loads(mcp_server.resource_task_context("TASK-RES1"))["found"])
            self.assertFalse(json.loads(mcp_server.resource_task_context(""))["found"])
            self.assertIn("items", json.loads(mcp_server.resource_events_inbox()))
            self.assertIsInstance(json.loads(mcp_server.resource_worktrees()), dict)

            # begin_task validation, default project_root resolution, and preserve_existing
            with self.assertRaises(ValueError):
                begin_task("", project_root=proj)
            with self.assertRaises(ValueError):
                begin_task(None, project_root=proj)  # type: ignore[arg-type]

            bt1 = begin_task("TASK-M1", title="Mutant test")
            self.assertEqual(bt1["status"], "ok")
            self.assertEqual(bt1["project_root"], os.path.abspath(proj))
            self.assertEqual(bt1["lifecycle"]["current_state"], "DISCOVERY")
            TaskLifecycleFSM(project_root=proj).transition("TASK-M1", "SPEC_DRAFTED", actor="test")
            bt2 = begin_task("TASK-M1", title="Should keep state", project_root=proj)
            self.assertEqual(bt2["lifecycle"]["current_state"], "SPEC_DRAFTED")

            # resolve_task_cwd prefers existing worktree path over project root
            self.assertEqual(resolve_task_cwd(proj, "TASK-M1"), proj)
            wt_dir = os.path.join(self.tmp.name, "wt_real")
            os.makedirs(wt_dir, exist_ok=True)
            with mock.patch("ngpowers.sdlc.begin_task.find_task_worktrees", return_value=[{"path": wt_dir}]):
                self.assertEqual(resolve_task_cwd(proj, "TASK-M1"), os.path.abspath(wt_dir))
            with mock.patch("ngpowers.sdlc.begin_task.find_task_worktrees", return_value=[{"worktree_path": os.path.join(proj, "missing_wt")}]):
                self.assertEqual(resolve_task_cwd(proj, "TASK-M1"), proj)

            # run_checkpoint validation, relative/abs paths, lint_failed, and scratchpad updates
            with self.assertRaises(ValueError):
                run_checkpoint("", project_root=proj)
            with self.assertRaises(ValueError):
                run_checkpoint(None, project_root=proj)  # type: ignore[arg-type]

            cp_ok = run_checkpoint("TASK-M1", file_path="ok.py", objective="Obj Check", add_fact="Fact Check")
            self.assertEqual(cp_ok["status"], "ok")
            self.assertIn(cp_ok["fast_lint"]["status"], ("ok", "passed"))
            sp_txt = Path(proj, "docs", "active", "TASK-M1", "scratchpad.md").read_text(encoding="utf-8")
            self.assertIn("Obj Check", sp_txt)
            self.assertIn("Fact Check", sp_txt)

            cp_bad = run_checkpoint("TASK-M1", file_path=os.path.abspath(bad_py), project_root=proj)
            self.assertEqual(cp_bad["status"], "lint_failed")

            # Relative file_path inside an isolated worktree (exec_cwd != os.getcwd()) resolves to exec_cwd
            wt_file = Path(wt_dir, "wt_only.py")
            wt_file.write_text("def wt_fn():\n    return 2\n", encoding="utf-8")
            with mock.patch("ngpowers.sdlc.begin_task.find_task_worktrees", return_value=[{"worktree_path": wt_dir}]):
                cp_wt = run_checkpoint("TASK-M1", file_path="wt_only.py", project_root=proj)
            self.assertEqual(cp_wt["status"], "ok")
            self.assertIn(cp_wt["fast_lint"]["status"], ("ok", "passed"))

            # MCP 2.0 bridge normalizes wrapper alias args consistently with CLI main
            import subprocess as _subproc
            fake_done = _subproc.CompletedProcess(args=[], returncode=0, stdout="{}", stderr="")
            with mock.patch.object(mcp_server.subprocess, "run", return_value=fake_done) as mock_sub:
                mcp_server.ngpowers_cli("prune-context", ["--dry-run"])
                self.assertEqual(mock_sub.call_args[0][0][2:], ["ngpowers.sdlc.context_audit", "prune", "--dry-run"])
            with mock.patch.object(mcp_server.subprocess, "run", return_value=fake_done) as mock_sub:
                mcp_server.ngpowers_cli("code-map", [])
                self.assertEqual(mock_sub.call_args[0][0][2:], ["ngpowers.sdlc.repo_skeletonizer", "--code-map"])
            with mock.patch.object(mcp_server.subprocess, "run", return_value=fake_done) as mock_sub:
                mcp_server.ngpowers_cli("pslc-doctor", [])
                self.assertEqual(mock_sub.call_args[0][0][2:], ["ngpowers.ops.pslc_onboard", "doctor"])
        finally:
            os.chdir(prev_cwd)
            if prev_proj is None:
                os.environ.pop("PROJECT_ROOT", None)
            else:
                os.environ["PROJECT_ROOT"] = prev_proj


if __name__ == "__main__":
    unittest.main()

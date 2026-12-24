import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ngpowers.cli import agy_hooks
import ngpowers.cli.installer as install_agent_env
from ngpowers.core import state_db


class TestAgyHooks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ngp_hooks_")
        self.addCleanup(self.tmp.cleanup)
        self.repo = os.path.join(self.tmp.name, "repo")
        os.makedirs(os.path.join(self.repo, ".ngpowers", "workspaces", "feat-1"), exist_ok=True)
        os.makedirs(os.path.join(self.repo, "services", "api"), exist_ok=True)
        with open(os.path.join(self.repo, ".ngpowers", "config.yml"), "w", encoding="utf-8") as f:
            yaml.safe_dump(
                {
                    "version": "2.0",
                    "worktrees": {"mandatory": True, "workspace_dir": ".ngpowers/workspaces"},
                    "components": {"api": {"path": "services/api", "language": "python"}},
                },
                f,
                sort_keys=False,
            )

    def test_pretooluse_blocks_direct_component_edit_and_allows_worktree_and_docs(self):
        # Direct edit to component source file, Cargo.toml, or component tests outside worktree -> deny
        for rel_target in (
            os.path.join("services", "api", "app.py"),
            os.path.join("services", "api", "Cargo.toml"),
            os.path.join("services", "api", "tests", "test_api.py"),
        ):
            deny_res = agy_hooks.evaluate_hook(
                "PreToolUse",
                {"toolCall": {"name": "edit_file", "args": {"Path": os.path.join(self.repo, rel_target)}}},
                project_root=self.repo,
            )
            self.assertEqual(deny_res.get("decision"), "deny", f"Expected deny for {rel_target}")

        # Edit inside .ngpowers/workspaces/ -> allow
        allow_wt = agy_hooks.evaluate_hook(
            "PreToolUse",
            {"toolCall": {"name": "write_file", "args": {"TargetFile": os.path.join(self.repo, ".ngpowers", "workspaces", "feat-1", "app.py")}}},
            project_root=self.repo,
        )
        self.assertEqual(allow_wt, {"decision": "allow"})

        # Edit to root markdown / docs -> allow
        for doc_rel in ("README.md", os.path.join("docs", "guide.md")):
            allow_doc = agy_hooks.evaluate_hook(
                "PreToolUse",
                {"toolCall": {"name": "edit_file", "args": {"path": os.path.join(self.repo, doc_rel)}}},
                project_root=self.repo,
            )
            self.assertEqual(allow_doc, {"decision": "allow"})

    def test_pretooluse_skips_non_git_addon_when_workspace_is_git_backed(self):
        # 1. Polyrepo: root has no .git, services/api has .git, addons/local does not.
        poly = os.path.join(self.tmp.name, "poly")
        api_dir = os.path.join(poly, "services", "api")
        addon_dir = os.path.join(poly, "addons", "local")
        os.makedirs(os.path.join(api_dir, ".git"), exist_ok=True)
        os.makedirs(addon_dir, exist_ok=True)
        os.makedirs(os.path.join(poly, ".ngpowers"), exist_ok=True)
        with open(os.path.join(poly, ".ngpowers", "config.yml"), "w", encoding="utf-8") as f:
            yaml.safe_dump(
                {
                    "version": "2.0",
                    "worktrees": {"mandatory": True, "workspace_dir": ".ngpowers/workspaces"},
                    "components": {
                        "api": {"path": "services/api", "language": "python"},
                        "addon": {"path": "addons/local", "language": "python"},
                    },
                },
                f,
                sort_keys=False,
            )

        res_api = agy_hooks.evaluate_hook(
            "PreToolUse",
            {"toolCall": {"name": "edit_file", "args": {"Path": os.path.join(api_dir, "app.py")}}},
            project_root=poly,
        )
        res_addon = agy_hooks.evaluate_hook(
            "PreToolUse",
            {"toolCall": {"name": "edit_file", "args": {"Path": os.path.join(addon_dir, "helper.py")}}},
            project_root=poly,
        )
        self.assertEqual(res_api.get("decision"), "deny")
        self.assertEqual(res_addon.get("decision"), "allow")

        # 2. Monorepo: root has .git, services/api is inside root, ../ext-addon is outside without .git.
        mono = os.path.join(self.tmp.name, "mono")
        mono_api = os.path.join(mono, "services", "api")
        ext_addon = os.path.join(self.tmp.name, "ext-addon")
        os.makedirs(os.path.join(mono, ".git"), exist_ok=True)
        os.makedirs(mono_api, exist_ok=True)
        os.makedirs(ext_addon, exist_ok=True)
        os.makedirs(os.path.join(mono, ".ngpowers"), exist_ok=True)
        with open(os.path.join(mono, ".ngpowers", "config.yml"), "w", encoding="utf-8") as f:
            yaml.safe_dump(
                {
                    "version": "2.0",
                    "worktrees": {"mandatory": True, "workspace_dir": ".ngpowers/workspaces"},
                    "components": {
                        "api": {"path": "services/api", "language": "python"},
                        "ext": {"path": "../ext-addon", "language": "python"},
                    },
                },
                f,
                sort_keys=False,
            )

        res_mono_api = agy_hooks.evaluate_hook(
            "PreToolUse",
            {"toolCall": {"name": "edit_file", "args": {"Path": os.path.join(mono_api, "app.py")}}},
            project_root=mono,
        )
        res_ext = agy_hooks.evaluate_hook(
            "PreToolUse",
            {"toolCall": {"name": "edit_file", "args": {"Path": os.path.join(ext_addon, "tool.py")}}},
            project_root=mono,
        )
        self.assertEqual(res_mono_api.get("decision"), "deny")
        self.assertEqual(res_ext.get("decision"), "allow")

    def test_pretooluse_detects_parent_monorepo_git_root(self):
        # Hybrid: outer/.git exists, project_root is outer/subproj (no .git inside subproj),
        # poly-dep has its own .git, ext-addon is outside outer with no .git.
        outer = os.path.join(self.tmp.name, "outer")
        subproj = os.path.join(outer, "subproj")
        api_dir = os.path.join(subproj, "services", "api")
        poly_dep = os.path.join(self.tmp.name, "poly-dep")
        ext_addon = os.path.join(self.tmp.name, "parent-ext-addon")
        os.makedirs(os.path.join(outer, ".git"), exist_ok=True)
        os.makedirs(api_dir, exist_ok=True)
        os.makedirs(os.path.join(poly_dep, ".git"), exist_ok=True)
        os.makedirs(ext_addon, exist_ok=True)
        os.makedirs(os.path.join(subproj, ".ngpowers"), exist_ok=True)
        with open(os.path.join(subproj, ".ngpowers", "config.yml"), "w", encoding="utf-8") as f:
            yaml.safe_dump(
                {
                    "version": "2.0",
                    "worktrees": {"mandatory": True, "workspace_dir": ".ngpowers/workspaces"},
                    "components": {
                        "api": {"path": "services/api", "language": "python"},
                        "poly": {"path": "../../poly-dep", "language": "python"},
                        "ext": {"path": "../../parent-ext-addon", "language": "python"},
                    },
                },
                f,
                sort_keys=False,
            )

        res_api = agy_hooks.evaluate_hook(
            "PreToolUse",
            {"toolCall": {"name": "edit_file", "args": {"Path": os.path.join(api_dir, "app.py")}}},
            project_root=subproj,
        )
        res_poly = agy_hooks.evaluate_hook(
            "PreToolUse",
            {"toolCall": {"name": "edit_file", "args": {"Path": os.path.join(poly_dep, "lib.py")}}},
            project_root=subproj,
        )
        res_ext = agy_hooks.evaluate_hook(
            "PreToolUse",
            {"toolCall": {"name": "edit_file", "args": {"Path": os.path.join(ext_addon, "tool.py")}}},
            project_root=subproj,
        )
        self.assertEqual(res_api.get("decision"), "deny")
        self.assertEqual(res_poly.get("decision"), "deny")
        self.assertEqual(res_ext.get("decision"), "allow")

    def test_pretooluse_blocks_universal_and_config_driven_commands(self):
        # Universal guard blocks rm -rf .ngpowers
        res_rm = agy_hooks.evaluate_hook(
            "PreToolUse",
            {"toolCall": {"name": "run_command", "args": {"CommandLine": "rm -rf .ngpowers"}}},
            project_root=self.repo,
        )
        self.assertEqual(res_rm.get("decision"), "deny")

        # In a non-Kubernetes project, kubectl delete pvc is NOT blocked by default
        res_k8s_off = agy_hooks.evaluate_hook(
            "PreToolUse",
            {"toolCall": {"name": "run_command", "args": {"CommandLine": "kubectl -n dev delete pvc data-vol"}}},
            project_root=self.repo,
        )
        self.assertEqual(res_k8s_off, {"decision": "allow"})

        # Enable Kubernetes protection via pslc.runtime.mode=kubernetes and custom blocked_command_patterns
        with open(os.path.join(self.repo, ".ngpowers", "config.yml"), "w", encoding="utf-8") as f:
            yaml.safe_dump(
                {
                    "version": "2.0",
                    "worktrees": {"mandatory": True, "workspace_dir": ".ngpowers/workspaces"},
                    "components": {"api": {"path": "services/api", "language": "python"}},
                    "pslc": {"runtime": {"mode": "kubernetes"}},
                    "hooks": {
                        "enabled": True,
                        "blocked_command_patterns": [
                            {"pattern": r"\bterraform\s+destroy\b", "reason": "terraform destroy blocked"}
                        ],
                    },
                },
                f,
                sort_keys=False,
            )

        for cmd in (
            "kubectl -n prod delete pvc data-vol",
            "kubectl delete secret my-secret",
            "terraform destroy -auto-approve",
        ):
            res = agy_hooks.evaluate_hook(
                "PreToolUse",
                {"toolCall": {"name": "run_command", "args": {"CommandLine": cmd}}},
                project_root=self.repo,
            )
            self.assertEqual(res.get("decision"), "deny", f"Expected deny for: {cmd}")

        safe_res = agy_hooks.evaluate_hook(
            "PreToolUse",
            {"toolCall": {"name": "run_command", "args": {"CommandLine": "python -m unittest"}}},
            project_root=self.repo,
        )
        self.assertEqual(safe_res, {"decision": "allow"})

    def test_session_start_posttooluse_stop_and_fail_open_cli(self):
        db = state_db.StateDB(os.path.join(self.repo, ".ngpowers", "state.db"))
        db.init_task("TASK-99", "feat/TASK-99")
        db.close()

        sess = agy_hooks.evaluate_hook("SessionStart", {}, project_root=self.repo)
        steps = sess.get("injectSteps", [])
        self.assertEqual(len(steps), 1)
        msg = steps[0]["systemMessage"]["systemMessage"]
        self.assertLessEqual(len(msg.splitlines()), 12)
        self.assertIn("TASK-99", msg)
        self.assertIn("Open worktrees: 1", msg)

        self.assertEqual(agy_hooks.evaluate_hook("PostToolUse", {}, project_root=self.repo), {})
        self.assertEqual(agy_hooks.evaluate_hook("Stop", {"continuationActive": True}, project_root=self.repo), {"decision": "allow"})
        self.assertEqual(agy_hooks.evaluate_hook("Stop", {"continuationActive": False}, project_root=self.repo), {"decision": "allow"})
        self.assertIn("Delegation:", msg)

    def test_pretooluse_worktree_delegation_advisory_in_standard_and_blocking_in_strict(self):
        wt_dir = os.path.join(self.repo, ".ngpowers", "workspaces", "feat-1")
        db = state_db.StateDB(os.path.join(self.repo, ".ngpowers", "state.db"))
        db.init_task("TASK-98", "feat/task-98", track="full")
        db.register_task_worktree("TASK-98", ".", "feat/task-98", wt_dir, status="active")

        # Standard profile -> advisory warning when no open dispatch handoff exists
        with open(os.path.join(self.repo, ".ngpowers", "profile.yml"), "w", encoding="utf-8") as f:
            yaml.safe_dump({"org_mode": "small_team", "pdlc_depth": "standard"}, f)
        adv = agy_hooks.evaluate_hook(
            "PreToolUse",
            {"toolCall": {"name": "edit_file", "args": {"Path": os.path.join(wt_dir, "app.py")}}},
            project_root=self.repo,
        )
        self.assertEqual(adv.get("decision"), "allow")
        self.assertIn("Advisory:", adv.get("warning", ""))

        # Strict profile -> deny until dispatch handoff is opened
        with open(os.path.join(self.repo, ".ngpowers", "profile.yml"), "w", encoding="utf-8") as f:
            yaml.safe_dump({"org_mode": "small_team", "pdlc_depth": "strict"}, f)
        blk = agy_hooks.evaluate_hook(
            "PreToolUse",
            {"toolCall": {"name": "edit_file", "args": {"Path": os.path.join(wt_dir, "app.py")}}},
            project_root=self.repo,
        )
        self.assertEqual(blk.get("decision"), "deny")

        # Opening a dispatched handoff unblocks edits cleanly
        db.create_dispatch_handoff("TASK-98", "ngpowers-backend-dev", stream="backend", worktree_path=wt_dir)
        ok = agy_hooks.evaluate_hook(
            "PreToolUse",
            {"toolCall": {"name": "edit_file", "args": {"Path": os.path.join(wt_dir, "app.py")}}},
            project_root=self.repo,
        )
        self.assertEqual(ok, {"decision": "allow"})

        # Malformed stdin fails open cleanly
        proc = subprocess.run(
            [sys.executable, "-m", "ngpowers.cli.agy_hooks", "--event", "PreToolUse", "--project-root", self.repo],
            input="{broken-json",
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(json.loads(proc.stdout.strip()), {"decision": "allow"})

    def test_installer_writes_lean_hooks_json_and_respects_disabled(self):
        install_agent_env.install_ngpowers(
            self.repo,
            selected_envs=["antigravity"],
            install_cli=False,
            preset="pdlc-lite",
            quiet=True,
        )
        plugin_dir = Path(self.repo, ".agents", "plugins", "ngpowers-mcp")
        hooks_path = plugin_dir / "hooks.json"
        self.assertTrue(hooks_path.is_file())
        data = json.loads(hooks_path.read_text(encoding="utf-8"))
        grp = data["ngpowers-governance"]
        self.assertEqual(grp["SessionStart"][0]["timeout"], 5)
        self.assertEqual(grp["PreToolUse"][0]["hooks"][0]["timeout"], 5)
        self.assertNotIn("PostToolUse", grp)
        self.assertNotIn("Stop", grp)

        if os.name == "nt":
            self.assertTrue((plugin_dir / "run_hook.cmd").is_file())
            cmd = ["cmd", "/c", grp["PreToolUse"][0]["hooks"][0]["command"]]
        else:
            self.assertTrue((plugin_dir / "run_hook.sh").is_file())
            cmd = ["sh", "-c", grp["PreToolUse"][0]["hooks"][0]["command"]]

        proc = subprocess.run(
            cmd,
            cwd=str(plugin_dir),
            input=json.dumps({"toolCall": {"name": "run_command", "args": {"CommandLine": "echo ok"}}}),
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout.strip()), {"decision": "allow"})

        # When hooks.enabled=false, update_ngpowers removes hooks.json & launcher
        cfg_path = Path(self.repo, ".ngpowers", "config.yml")
        cfg_obj = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        cfg_obj["hooks"] = {"enabled": False}
        cfg_path.write_text(yaml.safe_dump(cfg_obj, sort_keys=False), encoding="utf-8")
        install_agent_env.update_ngpowers(self.repo, quiet=True)
        self.assertFalse(hooks_path.exists())
        self.assertFalse((plugin_dir / "run_hook.cmd").exists())
        self.assertFalse((plugin_dir / "run_hook.sh").exists())

    def test_claude_and_cursor_hook_formats_enforce_scope_and_destructive_guards(self):
        wt_dir = os.path.join(self.repo, ".ngpowers", "workspaces", "feat-multi")
        os.makedirs(wt_dir, exist_ok=True)
        with open(os.path.join(self.repo, ".ngpowers", "profile.yml"), "w", encoding="utf-8") as f:
            yaml.safe_dump({"org_mode": "small_team", "pdlc_depth": "standard"}, f)

        db = state_db.StateDB(os.path.join(self.repo, ".ngpowers", "state.db"))
        db.init_task("TASK-905", "feat/task-905", track="full")
        db.register_task_worktree("TASK-905", ".", "feat/task-905", wt_dir, status="active", stream="backend")
        hd = db.create_dispatch_handoff(
            "TASK-905",
            "ngpowers-backend-dev",
            stream="backend",
            worktree_path=wt_dir,
            payload_data={
                "in_scope_files": ["services/api/main.py"],
                "out_of_scope_files": ["web/src/App.tsx"],
            },
        )
        db.close()

        # Claude Code: PreToolUse with snake_case tool_name/tool_input
        c_out = subprocess.run(
            [sys.executable, "-m", "ngpowers.cli.agy_hooks", "--format", "claude", "--event", "PreToolUse", "--project-root", self.repo],
            input=json.dumps({
                "tool_name": "Edit",
                "tool_input": {"file_path": os.path.join(wt_dir, "web", "src", "App.tsx")},
            }),
            capture_output=True,
            text=True,
        )
        self.assertEqual(c_out.returncode, 0, c_out.stderr)
        c_deny = json.loads(c_out.stdout.strip())
        self.assertEqual(c_deny["hookSpecificOutput"]["hookEventName"], "PreToolUse")
        self.assertEqual(c_deny["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("OUT-OF-SCOPE", c_deny["hookSpecificOutput"]["permissionDecisionReason"])

        c_in = subprocess.run(
            [sys.executable, "-m", "ngpowers.cli.agy_hooks", "--format", "claude", "--event", "PreToolUse", "--project-root", self.repo],
            input=json.dumps({
                "tool_name": "Edit",
                "tool_input": {"file_path": os.path.join(wt_dir, "services", "api", "main.py")},
            }),
            capture_output=True,
            text=True,
        )
        self.assertEqual(json.loads(c_in.stdout.strip()), {})

        c_bash = subprocess.run(
            [sys.executable, "-m", "ngpowers.cli.agy_hooks", "--format", "claude", "--event", "PreToolUse", "--project-root", self.repo],
            input=json.dumps({"tool_name": "Bash", "tool_input": {"command": "rm -rf .ngpowers"}}),
            capture_output=True,
            text=True,
        )
        self.assertEqual(json.loads(c_bash.stdout.strip())["hookSpecificOutput"]["permissionDecision"], "deny")

        c_ss = subprocess.run(
            [sys.executable, "-m", "ngpowers.cli.agy_hooks", "--format", "claude", "--event", "SessionStart", "--project-root", self.repo],
            input="{}",
            capture_output=True,
            text=True,
        )
        c_ss_obj = json.loads(c_ss.stdout.strip())
        self.assertEqual(c_ss_obj["hookSpecificOutput"]["hookEventName"], "SessionStart")
        self.assertIn("TASK-905", c_ss_obj["hookSpecificOutput"]["additionalContext"])

        # Cursor IDE: beforeShellExecution + preToolUse
        cur_shell = subprocess.run(
            [sys.executable, "-m", "ngpowers.cli.agy_hooks", "--format", "cursor", "--event", "beforeShellExecution", "--project-root", self.repo],
            input=json.dumps({"hook_event_name": "beforeShellExecution", "command": "rm -rf .ngpowers"}),
            capture_output=True,
            text=True,
        )
        cur_shell_obj = json.loads(cur_shell.stdout.strip())
        self.assertEqual(cur_shell_obj["permission"], "deny")
        self.assertIn("ngpowers", cur_shell_obj["user_message"].lower())

        cur_allow = subprocess.run(
            [sys.executable, "-m", "ngpowers.cli.agy_hooks", "--format", "cursor", "--event", "preToolUse", "--project-root", self.repo],
            input=json.dumps({
                "tool_name": "Edit",
                "tool_input": {"file_path": os.path.join(wt_dir, "services", "api", "main.py")},
            }),
            capture_output=True,
            text=True,
        )
        self.assertEqual(json.loads(cur_allow.stdout.strip()), {"permission": "allow"})

        cur_deny = subprocess.run(
            [sys.executable, "-m", "ngpowers.cli.agy_hooks", "--format", "cursor", "--event", "preToolUse", "--project-root", self.repo],
            input=json.dumps({
                "tool_name": "Edit",
                "tool_input": {"file_path": os.path.join(wt_dir, "web", "src", "App.tsx")},
            }),
            capture_output=True,
            text=True,
        )
        self.assertEqual(json.loads(cur_deny.stdout.strip())["permission"], "deny")
        self.assertTrue(hd["handoff_id"].startswith("HND-"))

    def test_installer_mounts_and_cleans_claude_cursor_hooks_and_gigacode_agents(self):
        import tempfile as _tf
        with _tf.TemporaryDirectory(prefix="ngp_multi_ide_") as proj:
            proj_p = Path(proj)
            (proj_p / ".claude").mkdir(parents=True, exist_ok=True)
            (proj_p / ".claude" / "settings.json").write_text(
                json.dumps({
                    "permissions": {"allow": ["Read"]},
                    "hooks": {
                        "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "echo user-hook"}]}]
                    },
                }, indent=2),
                encoding="utf-8",
            )
            (proj_p / ".cursor").mkdir(parents=True, exist_ok=True)
            (proj_p / ".cursor" / "hooks.json").write_text(
                json.dumps({
                    "version": 1,
                    "hooks": {
                        "preToolUse": [{"command": "echo custom-cursor-hook"}]
                    },
                }, indent=2),
                encoding="utf-8",
            )

            res = install_agent_env.install_ngpowers(
                str(proj_p),
                selected_envs=["claude", "cursor", "gigacode"],
                install_cli=False,
                preset="pdlc-standard",
                quiet=True,
            )
            self.assertEqual(res["status"], "success")

            # Claude Code settings preserved user entries + mounted portable NGPowers SessionStart & PreToolUse
            cl_settings = json.loads((proj_p / ".claude" / "settings.json").read_text(encoding="utf-8"))
            self.assertEqual(cl_settings["permissions"], {"allow": ["Read"]})
            self.assertTrue(any(not install_agent_env._is_ngpowers_hook_entry(h) for h in cl_settings["hooks"]["PreToolUse"]))
            ng_cl_ptu = [h for h in cl_settings["hooks"]["PreToolUse"] if install_agent_env._is_ngpowers_hook_entry(h)]
            ng_cl_ss = [h for h in cl_settings["hooks"]["SessionStart"] if install_agent_env._is_ngpowers_hook_entry(h)]
            self.assertTrue(ng_cl_ptu and ng_cl_ss)
            self.assertEqual(ng_cl_ptu[0]["hooks"][0]["command"], "ngpowers agy-hooks --format claude --event PreToolUse")
            self.assertEqual(ng_cl_ss[0]["hooks"][0]["command"], "ngpowers agy-hooks --format claude --event SessionStart")

            # Cursor hooks preserved user entry + mounted portable NGPowers beforeShellExecution & preToolUse
            cur_hooks = json.loads((proj_p / ".cursor" / "hooks.json").read_text(encoding="utf-8"))
            self.assertTrue(any(not install_agent_env._is_ngpowers_hook_entry(h) for h in cur_hooks["hooks"]["preToolUse"]))
            ng_cur_ptu = [h for h in cur_hooks["hooks"]["preToolUse"] if install_agent_env._is_ngpowers_hook_entry(h)]
            ng_cur_sh = [h for h in cur_hooks["hooks"]["beforeShellExecution"] if install_agent_env._is_ngpowers_hook_entry(h)]
            self.assertTrue(ng_cur_ptu and ng_cur_sh)
            self.assertEqual(ng_cur_ptu[0]["command"], "ngpowers agy-hooks --format cursor --event preToolUse")
            self.assertEqual(ng_cur_sh[0]["command"], "ngpowers agy-hooks --format cursor --event beforeShellExecution")

            # GigaCode native agent profiles + GIGACODE.md mounted
            self.assertTrue((proj_p / ".gigacode" / "agents" / "ngpowers-backend-dev.md").is_file())
            self.assertTrue((proj_p / "GIGACODE.md").is_file())

            # Uninstall preserves user settings/hooks while removing NGPowers hook entries
            install_agent_env.uninstall_ngpowers(str(proj_p))
            cl_after = json.loads((proj_p / ".claude" / "settings.json").read_text(encoding="utf-8"))
            self.assertEqual(cl_after["permissions"], {"allow": ["Read"]})
            self.assertEqual(len(cl_after["hooks"]["PreToolUse"]), 1)
            self.assertNotIn("SessionStart", cl_after["hooks"])
            cur_after = json.loads((proj_p / ".cursor" / "hooks.json").read_text(encoding="utf-8"))
            self.assertEqual(len(cur_after["hooks"]["preToolUse"]), 1)
            self.assertNotIn("beforeShellExecution", cur_after["hooks"])

        # Clean empty project install -> uninstall removes settings.json & hooks.json completely
        with _tf.TemporaryDirectory(prefix="ngp_multi_clean_") as clean_proj:
            cp = Path(clean_proj)
            install_agent_env.install_ngpowers(
                str(cp),
                selected_envs=["claude", "cursor"],
                install_cli=False,
                preset="pdlc-lite",
                quiet=True,
            )
            self.assertTrue((cp / ".claude" / "settings.json").is_file())
            self.assertTrue((cp / ".cursor" / "hooks.json").is_file())
            install_agent_env.uninstall_ngpowers(str(cp))
            self.assertFalse((cp / ".claude" / "settings.json").exists())
            self.assertFalse((cp / ".cursor" / "hooks.json").exists())

    def test_pretooluse_polyrepo_worktree_scope_matching_and_fail_closed(self):
        poly_root = os.path.join(self.tmp.name, "demo-polyrepo")
        orders_sdk_repo = os.path.join(poly_root, "orders-sdk")
        wt_dir = os.path.join(poly_root, ".ngpowers", "workspaces", "TASK-362", "orders-sdk")
        os.makedirs(os.path.join(orders_sdk_repo, ".git"), exist_ok=True)
        os.makedirs(wt_dir, exist_ok=True)
        os.makedirs(os.path.join(poly_root, ".ngpowers"), exist_ok=True)
        with open(os.path.join(poly_root, ".ngpowers", "config.yml"), "w", encoding="utf-8") as f:
            yaml.safe_dump(
                {
                    "version": "2.0",
                    "worktrees": {"mandatory": True, "workspace_dir": ".ngpowers/workspaces"},
                    "components": {"orders-sdk": {"path": "orders-sdk", "language": "rust"}},
                },
                f,
                sort_keys=False,
            )
        with open(os.path.join(poly_root, ".ngpowers", "profile.yml"), "w", encoding="utf-8") as f:
            yaml.safe_dump({"org_mode": "platform_enabling", "pdlc_depth": "strict"}, f)

        db = state_db.StateDB(os.path.join(poly_root, ".ngpowers", "state.db"))
        db.init_task("TASK-362", "feat/task-362", track="epic_slice")
        db.register_task_worktree("TASK-362", "orders-sdk", "feat/task-362", wt_dir, status="active")
        db.create_dispatch_handoff(
            "TASK-362",
            "ngpowers-backend-dev",
            stream="backend",
            worktree_path=wt_dir,
            payload_data={
                "in_scope_files": [
                    "orders-sdk/crates/orders-contracts/src/pat.rs",
                    "demo-polyrepo/orders-sdk/crates/orders-contracts/src/lib.rs",
                ],
                "out_of_scope_files": [
                    "orders-sdk/crates/orders-contracts/src/blocked.rs",
                    "demo-polyrepo/orders-sdk/crates/orders-contracts/src/blocked2.rs",
                ],
            },
        )
        db.close()

        # In-scope repo-prefixed file -> ALLOW
        res_allow = agy_hooks.evaluate_hook(
            "PreToolUse",
            {"toolCall": {"name": "edit_file", "args": {"Path": os.path.join(wt_dir, "crates", "orders-contracts", "src", "pat.rs")}}},
            project_root=poly_root,
        )
        self.assertEqual(res_allow, {"decision": "allow"})

        # In-scope <project_name>/<repo>/... entry -> ALLOW
        res_allow_proj = agy_hooks.evaluate_hook(
            "PreToolUse",
            {"toolCall": {"name": "edit_file", "args": {"Path": os.path.join(wt_dir, "crates", "orders-contracts", "src", "lib.rs")}}},
            project_root=poly_root,
        )
        self.assertEqual(res_allow_proj, {"decision": "allow"})

        # Unrelated file in same crate -> DENY (fail-closed)
        res_unrel = agy_hooks.evaluate_hook(
            "PreToolUse",
            {"toolCall": {"name": "edit_file", "args": {"Path": os.path.join(wt_dir, "crates", "orders-contracts", "src", "unrelated.rs")}}},
            project_root=poly_root,
        )
        self.assertEqual(res_unrel.get("decision"), "deny")
        self.assertIn("outside IN-SCOPE", res_unrel.get("reason", ""))

        # Explicit OUT-OF-SCOPE file (repo-prefixed & project-prefixed) -> DENY
        for blocked_rel in ("blocked.rs", "blocked2.rs"):
            res_blk = agy_hooks.evaluate_hook(
                "PreToolUse",
                {"toolCall": {"name": "edit_file", "args": {"Path": os.path.join(wt_dir, "crates", "orders-contracts", "src", blocked_rel)}}},
                project_root=poly_root,
            )
            self.assertEqual(res_blk.get("decision"), "deny", f"Expected deny for {blocked_rel}")
            self.assertIn("OUT-OF-SCOPE", res_blk.get("reason", ""))

        # Another repo's file with <project_name>/ prefix must NOT allow matching path in orders-sdk
        self.assertFalse(
            agy_hooks._path_matches_scope(
                "src/main.rs",
                ["demo-polyrepo/demo-gateway/src/main.rs"],
                repo_prefix="orders-sdk",
                project_name="demo-polyrepo",
            )
        )

        # Monorepo worktree whose branch ends in a component name must NOT derive false repo_prefix
        mono_root = os.path.join(self.tmp.name, "mono-proj")
        os.makedirs(os.path.join(mono_root, ".git"), exist_ok=True)
        os.makedirs(os.path.join(mono_root, "api"), exist_ok=True)
        mono_wt = os.path.join(mono_root, ".ngpowers", "workspaces", "feat", "api")
        os.makedirs(mono_wt, exist_ok=True)
        os.makedirs(os.path.join(mono_root, ".ngpowers"), exist_ok=True)
        mono_cfg = {"worktrees": {"mandatory": True, "workspace_dir": ".ngpowers/workspaces"}, "components": {"api": {"path": "api"}}}
        self.assertEqual(agy_hooks._derive_repo_prefix(mono_wt, mono_root, repo_dir=".", cfg=mono_cfg), "")


if __name__ == "__main__":
    unittest.main()

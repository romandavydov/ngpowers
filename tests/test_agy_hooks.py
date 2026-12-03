import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import agy_hooks
import install_agent_env
import state_db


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
        # Direct edit to component source file outside worktree -> deny
        deny_res = agy_hooks.evaluate_hook(
            "PreToolUse",
            {"toolCall": {"name": "edit_file", "args": {"Path": os.path.join(self.repo, "services", "api", "app.py")}}},
            project_root=self.repo,
        )
        self.assertEqual(deny_res.get("decision"), "deny")

        # Edit inside .ngpowers/workspaces/ -> allow
        allow_wt = agy_hooks.evaluate_hook(
            "PreToolUse",
            {"toolCall": {"name": "write_file", "args": {"TargetFile": os.path.join(self.repo, ".ngpowers", "workspaces", "feat-1", "app.py")}}},
            project_root=self.repo,
        )
        self.assertEqual(allow_wt, {"decision": "allow"})

        # Edit to root markdown / docs -> allow
        allow_doc = agy_hooks.evaluate_hook(
            "PreToolUse",
            {"toolCall": {"name": "edit_file", "args": {"path": os.path.join(self.repo, "README.md")}}},
            project_root=self.repo,
        )
        self.assertEqual(allow_doc, {"decision": "allow"})

    def test_pretooluse_blocks_destructive_shell_commands(self):
        for cmd in (
            "kubectl -n prod delete pvc data-vol",
            "kubectl delete secret my-secret",
            "rm -rf .ngpowers",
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

        # Malformed stdin fails open cleanly
        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "agy_hooks.py"), "--event", "PreToolUse", "--project-root", self.repo],
            input="{broken-json",
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(json.loads(proc.stdout.strip()), {"decision": "allow"})

    def test_installer_writes_plugin_hooks_json(self):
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
        self.assertEqual(grp["PostToolUse"][0]["hooks"][0]["timeout"], 5)
        self.assertEqual(grp["Stop"][0]["timeout"], 5)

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


if __name__ == "__main__":
    unittest.main()

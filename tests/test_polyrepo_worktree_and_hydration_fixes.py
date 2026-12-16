#!/usr/bin/env python3
"""
Unit tests for NGPowers polyrepo Pre-Archival Safety Gate and Hydration / root resolution fixes:
1. verify_pre_archival_gate passes cleanly when branch_name does not exist in a dirty sibling repo.
2. verify_pre_archival_gate passes cleanly when branch_name is already merged into target_branch
   and repo_root (on target_branch) has unrelated dirty WIP.
3. verify_pre_archival_gate still blocks when:
   - a dedicated linked worktree for branch_name is dirty,
   - repo_root itself is checked out on branch_name and is dirty,
   - branch_name is not yet merged into target_branch and repo_root is dirty.
4. _is_ignorable_worktree_path ignores NGPowers runtime state/telemetry artifacts while preserving
   config/spec files, and polyrepo hydration / CLI / worktree management resolve the enclosing
   configured polyrepo workspace root instead of polluting child git repos.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
for rel_p in (
    "scripts",
    "skills/ngpowers-bootstrap/scripts",
    "skills/ngpowers-coder/scripts",
    "skills/ngpowers-verify/scripts",
):
    abs_p = str(ROOT / rel_p)
    if abs_p not in sys.path:
        sys.path.insert(0, abs_p)

import archive_task
import hydrate_state
import load_config
import manage_worktree
import state_db
import validate_coder
import validate_delta_compliance
import validate_verify


def _git(repo_dir: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo_dir),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _init_git_repo(repo_dir: Path, branch: str = "master", files: dict[str, str] | None = None) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", branch], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo_dir), check=True)
    for rel, content in (files or {"README.md": "# init\n"}).items():
        fp = repo_dir / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run(["git", "commit", "--no-verify", "-m", "init"], cwd=str(repo_dir), check=True, capture_output=True)


class TestPolyrepoWorktreeAndHydrationFixes(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_poly_wt_"))
        self.ng_home = self.tmp / "ng_home"
        self.ng_home.mkdir(parents=True, exist_ok=True)
        self._old_home = os.environ.get("NGPOWERS_HOME")
        os.environ["NGPOWERS_HOME"] = str(self.ng_home)

    def tearDown(self) -> None:
        if self._old_home is None:
            os.environ.pop("NGPOWERS_HOME", None)
        else:
            os.environ["NGPOWERS_HOME"] = self._old_home
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _make_polyrepo(self, name: str = "poly_ws") -> tuple[Path, Path, Path]:
        poly = self.tmp / name
        (poly / ".ngpowers").mkdir(parents=True, exist_ok=True)
        sdk = poly / "quant-sdk"
        ds = poly / "design-system"
        _init_git_repo(sdk, branch="master", files={"src/lib.rs": "pub fn v() -> i32 { 1 }\n"})
        _init_git_repo(ds, branch="master", files={"tokens.css": ":root { --bg: #000; }\n"})
        cfg = {
            "version": "2.0",
            "git": {"target_branch": "master"},
            "components": {
                "quant-sdk": {"path": "quant-sdk", "target_branch": "master"},
                "design-system": {"path": "design-system", "target_branch": "master"},
            },
        }
        (poly / ".ngpowers" / "config.yml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
        return poly, sdk, ds

    def test_pre_archival_gate_skips_dirty_sibling_repo_without_branch(self) -> None:
        poly, sdk, ds = self._make_polyrepo("gate_missing_branch")

        # Sibling design-system has unrelated dirty WIP on master and NEVER had feat/TASK-45
        (ds / "tokens.css").write_text(":root { --bg: #111; }\n", encoding="utf-8")
        (ds / "untracked_wip.txt").write_text("parallel session wip\n", encoding="utf-8")

        # Direct single-repo call against dirty sibling without branch_name must pass cleanly
        ok, msg = manage_worktree.verify_pre_archival_gate(
            "feat/TASK-45_fix",
            repo_dir=str(ds),
            workspace_root=str(poly),
            component="design-system",
        )
        self.assertTrue(ok, msg)
        self.assertEqual(msg, "Branch does not exist")

        # Archive task that mentions design-system in task.md while feat/TASK-45 was fast-forward merged
        # & deleted in quant-sdk (and quant-sdk also has parallel WIP on master)
        self.assertEqual(_git(sdk, "checkout", "-b", "feat/TASK-45_fix").returncode, 0)
        (sdk / "src" / "lib.rs").write_text("pub fn v() -> i32 { 2 }\n", encoding="utf-8")
        self.assertEqual(_git(sdk, "add", "src/lib.rs").returncode, 0)
        self.assertEqual(_git(sdk, "commit", "--no-verify", "-m", "feat: task 45").returncode, 0)
        self.assertEqual(_git(sdk, "checkout", "master").returncode, 0)
        self.assertEqual(_git(sdk, "merge", "--ff-only", "feat/TASK-45_fix").returncode, 0)
        self.assertEqual(_git(sdk, "branch", "-d", "feat/TASK-45_fix").returncode, 0)
        (sdk / "parallel_wip.rs").write_text("// parallel session\n", encoding="utf-8")

        db_path = str(poly / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_path)
        db.init_task("TASK-45", "feat/TASK-45_fix", artifact_dir="docs/active/TASK-45")
        art_dir = poly / "docs" / "active" / "TASK-45"
        art_dir.mkdir(parents=True)
        (art_dir / "task.md").write_text(
            "# TASK-45\nTouched quant-sdk and checked design-system.\n",
            encoding="utf-8",
        )

        res = archive_task.archive_task("TASK-45", str(poly), db_path, force=False)
        self.assertEqual(res["status"], "success", res)

    def test_pre_archival_gate_allows_merged_branch_when_root_master_has_unrelated_wip(self) -> None:
        poly, sdk, _ = self._make_polyrepo("gate_merged_dirty_master")

        self.assertEqual(_git(sdk, "checkout", "-b", "feat/TASK-46_merged").returncode, 0)
        (sdk / "src" / "lib.rs").write_text("pub fn v() -> i32 { 46 }\n", encoding="utf-8")
        self.assertEqual(_git(sdk, "add", "src/lib.rs").returncode, 0)
        self.assertEqual(_git(sdk, "commit", "--no-verify", "-m", "feat: 46").returncode, 0)
        self.assertEqual(_git(sdk, "checkout", "master").returncode, 0)
        self.assertEqual(_git(sdk, "merge", "--no-ff", "--no-verify", "-m", "merge 46", "feat/TASK-46_merged").returncode, 0)

        # Unrelated dirty WIP on master while feat/TASK-46_merged is already an ancestor of master
        (sdk / "wip.txt").write_text("unrelated wip\n", encoding="utf-8")

        ok, msg = manage_worktree.verify_pre_archival_gate(
            "feat/TASK-46_merged",
            repo_dir=str(sdk),
            workspace_root=str(poly),
            component="quant-sdk",
        )
        self.assertTrue(ok, msg)

    def test_pre_archival_gate_preserves_dirty_blocks_for_worktree_checked_out_and_unmerged(self) -> None:
        poly, sdk, _ = self._make_polyrepo("gate_dirty_safety")

        # Case A: Dedicated linked worktree is dirty (even if branch is already merged) -> MUST block
        wt_dir = poly / ".ngpowers" / "workspaces" / "TASK-47" / "quant-sdk"
        self.assertEqual(_git(sdk, "worktree", "add", "-b", "feat/TASK-47_wt", str(wt_dir)).returncode, 0)
        (wt_dir / "dirty_wt.txt").write_text("uncommitted worktree edit\n", encoding="utf-8")
        ok_wt, msg_wt = manage_worktree.verify_pre_archival_gate(
            "feat/TASK-47_wt",
            repo_dir=str(sdk),
            workspace_root=str(poly),
            component="quant-sdk",
        )
        self.assertFalse(ok_wt)
        self.assertIn("Uncommitted changes in worktree", msg_wt)

        # Case B: repo_root itself is checked out on branch_name and is dirty -> MUST block
        repo_co = self.tmp / "checked_out_repo"
        _init_git_repo(repo_co, branch="master")
        self.assertEqual(_git(repo_co, "checkout", "-b", "feat/TASK-48_co").returncode, 0)
        (repo_co / "uncommitted.py").write_text("x = 1\n", encoding="utf-8")
        ok_co, msg_co = manage_worktree.verify_pre_archival_gate("feat/TASK-48_co", repo_dir=str(repo_co))
        self.assertFalse(ok_co)
        self.assertIn("Uncommitted changes in worktree", msg_co)

        # Case C: branch_name is NOT merged into target_branch and repo_root (on master) is dirty -> MUST block
        repo_unmerged = self.tmp / "unmerged_dirty_repo"
        _init_git_repo(repo_unmerged, branch="master")
        self.assertEqual(_git(repo_unmerged, "checkout", "-b", "feat/TASK-49_unmerged").returncode, 0)
        (repo_unmerged / "feature.py").write_text("feat = True\n", encoding="utf-8")
        self.assertEqual(_git(repo_unmerged, "add", "feature.py").returncode, 0)
        self.assertEqual(_git(repo_unmerged, "commit", "--no-verify", "-m", "feat 49").returncode, 0)
        self.assertEqual(_git(repo_unmerged, "checkout", "master").returncode, 0)
        (repo_unmerged / "dirty_master.txt").write_text("dirty\n", encoding="utf-8")
        ok_unmerged, msg_unmerged = manage_worktree.verify_pre_archival_gate(
            "feat/TASK-49_unmerged",
            repo_dir=str(repo_unmerged),
        )
        self.assertFalse(ok_unmerged)
        self.assertIn("Uncommitted changes in worktree", msg_unmerged)

    def test_ignorable_worktree_paths_and_dirty_check_filtering(self) -> None:
        self.assertTrue(manage_worktree._is_ignorable_worktree_path(".ngpowers_task.json"))
        self.assertTrue(manage_worktree._is_ignorable_worktree_path(".ngpowers/state.db"))
        self.assertTrue(manage_worktree._is_ignorable_worktree_path(".ngpowers/state.db-wal"))
        self.assertTrue(manage_worktree._is_ignorable_worktree_path(".ngpowers/state.db-shm"))
        self.assertTrue(manage_worktree._is_ignorable_worktree_path(".ngpowers/telemetry.jsonl"))
        self.assertTrue(manage_worktree._is_ignorable_worktree_path(".ngpowers/workspaces/TASK-1/foo.py"))
        self.assertTrue(manage_worktree._is_ignorable_worktree_path(".agents/state.db"))
        self.assertTrue(manage_worktree._is_ignorable_worktree_path("pkg/__pycache__/mod.cpython-313.pyc"))
        self.assertFalse(manage_worktree._is_ignorable_worktree_path(".ngpowers/config.yml"))
        self.assertFalse(manage_worktree._is_ignorable_worktree_path(".ngpowers/services/api.yml"))
        self.assertFalse(manage_worktree._is_ignorable_worktree_path("src/lib.rs"))

        # Untracked .ngpowers/state.db + telemetry.jsonl inside a feature branch must NOT fail dirty check
        repo = self.tmp / "ignorable_state_repo"
        _init_git_repo(repo, branch="master")
        self.assertEqual(_git(repo, "checkout", "-b", "feat/TASK-50_state").returncode, 0)
        (repo / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (repo / ".ngpowers" / "state.db").write_text("sqlite", encoding="utf-8")
        (repo / ".ngpowers" / "telemetry.jsonl").write_text("{}\n", encoding="utf-8")
        ok, msg = manage_worktree.verify_pre_archival_gate("feat/TASK-50_state", repo_dir=str(repo))
        self.assertTrue(ok, msg)

        # Adding a non-ignorable config file inside .ngpowers STILL blocks
        (repo / ".ngpowers" / "config.yml").write_text("version: '2.0'\n", encoding="utf-8")
        ok2, msg2 = manage_worktree.verify_pre_archival_gate("feat/TASK-50_state", repo_dir=str(repo))
        self.assertFalse(ok2)
        self.assertIn("Uncommitted changes in worktree", msg2)

    def test_polyrepo_hydration_and_root_resolution_never_pollutes_child_repos(self) -> None:
        poly, sdk, _ = self._make_polyrepo("poly_hydrate")
        cicd = poly / "cicd"
        _init_git_repo(cicd, branch="master", files={".agents/skills/ops/SKILL.md": "# ops\n"})

        # Register TASK-51 in parent polyrepo workspace docs/active and state.db
        task_dir = poly / "docs" / "active" / "TASK-51_hydration"
        task_dir.mkdir(parents=True, exist_ok=True)
        (task_dir / "purpose.md").write_text("# Purpose\n", encoding="utf-8")
        (task_dir / "prd.md").write_text("# PRD\n", encoding="utf-8")
        (task_dir / "task.md").write_text("- [x] Step 1\n- [ ] Step 2\n", encoding="utf-8")

        # Simulate leftover stray .ngpowers state/telemetry in child sdk (no config.yml)
        (sdk / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (sdk / ".ngpowers" / "state.db").write_text("", encoding="utf-8")
        (sdk / ".ngpowers" / "telemetry.jsonl").write_text("", encoding="utf-8")

        # Checkout TASK-51 feature branch in child quant-sdk and run CLI hydrate-state (like git hook)
        self.assertEqual(_git(sdk, "checkout", "-b", "feat/TASK-51_hydration").returncode, 0)

        self.assertEqual(os.path.normcase(load_config.get_project_root(str(sdk))), os.path.normcase(str(poly)))
        self.assertEqual(os.path.normcase(load_config.get_project_root(str(cicd))), os.path.normcase(str(poly)))
        self.assertEqual(os.path.normcase(manage_worktree.get_project_root(str(sdk))), os.path.normcase(str(poly)))

        env = {k: v for k, v in os.environ.items() if k != "PROJECT_ROOT"}
        env["FRAMEWORK_ROOT"] = str(ROOT)
        env["PYTHONUTF8"] = "1"
        env["PYTHONPATH"] = str(ROOT / "scripts")

        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "ngpowers.py"), "hydrate-state"],
            cwd=str(sdk),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout}\nstderr={proc.stderr}")
        self.assertIn(str(poly / ".ngpowers" / "state.db"), proc.stdout)

        # Parent polyrepo state.db & telemetry updated; child repos NOT polluted with docs/active or .agents/state.db
        parent_db = state_db.StateDB(str(poly / ".ngpowers" / "state.db"))
        st = parent_db.get_task_status("TASK-51")
        parent_db.close()
        self.assertEqual(st["branch_name"], "feat/TASK-51_hydration")
        self.assertEqual(st["current_phase"], 3)
        self.assertFalse((sdk / "docs").exists())

        proc_cicd = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "ngpowers.py"), "hydrate-state"],
            cwd=str(cicd),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(proc_cicd.returncode, 0, proc_cicd.stderr)
        self.assertFalse((cicd / ".agents" / "state.db").exists())
        self.assertFalse((cicd / ".ngpowers").exists())

        # Standalone single-repo NGPowers project (with or without config.yml) still resolves to itself
        standalone_bare = self.tmp / "standalone_bare"
        _init_git_repo(standalone_bare, branch="main")
        (standalone_bare / ".ngpowers").mkdir(parents=True, exist_ok=True)
        self.assertEqual(
            os.path.normcase(load_config.get_project_root(str(standalone_bare))),
            os.path.normcase(str(standalone_bare)),
        )
        standalone_cfg = self.tmp / "standalone_cfg"
        _init_git_repo(standalone_cfg, branch="main")
        (standalone_cfg / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (standalone_cfg / ".ngpowers" / "config.yml").write_text("version: '2.0'\n", encoding="utf-8")
        (standalone_cfg / "pkg").mkdir()
        self.assertEqual(
            os.path.normcase(load_config.get_project_root(str(standalone_cfg / "pkg"))),
            os.path.normcase(str(standalone_cfg)),
        )

    def test_validate_coder_polyrepo_multiwave_merged_and_custom_workspace_dir(self) -> None:
        poly, sdk, ds = self._make_polyrepo("poly_validate_coder")
        gw = poly / "signaliq-gateway"
        _init_git_repo(gw, branch="master", files={"src/main.rs": "fn main() {}\n", "service_spec.md": "# gw\n"})
        cfg_path = poly / ".ngpowers" / "config.yml"
        cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
        cfg["worktrees"] = {"mandatory": True, "workspace_dir": ".custom_ws"}
        cfg["components"]["signaliq-gateway"] = {"path": "signaliq-gateway", "target_branch": "master"}
        cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

        branch = "feat/TASK-54_release_hardening"
        db_path = str(poly / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_path)
        db.init_task("TASK-54", branch, artifact_dir="docs/active/TASK-54_release_hardening")

        art = poly / "docs" / "active" / "TASK-54_release_hardening"
        art.mkdir(parents=True, exist_ok=True)
        (art / "purpose.md").write_text("# Purpose\n", encoding="utf-8")
        (art / "prd.md").write_text(
            "# PRD\n"
            f"- **[MODIFIED]** [lib.rs](file:///{(sdk / 'src' / 'lib.rs').as_posix()})\n"
            f"- **[MODIFIED]** [main.rs](file:///{(gw / 'src' / 'main.rs').as_posix()}) and [README.md](file:///{(gw / 'README.md').as_posix()})\n",
            encoding="utf-8",
        )
        (art / "task.md").write_text("## Phase 3\n- [x] Done Wave 1 & Wave 2\n", encoding="utf-8")

        # Before any worktree or merge -> validate_coder MUST block
        res_missing = validate_coder.validate_coder("TASK-54", str(poly), db_path)
        self.assertFalse(res_missing["passed"], res_missing)
        self.assertTrue(any("Worktree workspace for branch" in iss for iss in res_missing["issues"]))

        # Unstarted 0-commit branch at master HEAD without a worktree MUST still block
        self.assertEqual(_git(sdk, "branch", branch).returncode, 0)
        res_empty_br = validate_coder.validate_coder("TASK-54", str(poly), db_path)
        self.assertFalse(res_empty_br["passed"], res_empty_br)
        self.assertEqual(_git(sdk, "branch", "-D", branch).returncode, 0)

        # Wave 1 (quant-sdk) already merged into master and branch deleted; Wave 2 (signaliq-gateway) active in .custom_ws/TASK-54/signaliq-gateway
        self.assertEqual(_git(sdk, "checkout", "-b", branch).returncode, 0)
        (sdk / "src" / "lib.rs").write_text("pub fn v() -> i32 { 54 }\n", encoding="utf-8")
        self.assertEqual(_git(sdk, "add", "src/lib.rs").returncode, 0)
        self.assertEqual(_git(sdk, "commit", "--no-verify", "-m", "TASK-54: wave 1 sdk").returncode, 0)
        self.assertEqual(_git(sdk, "checkout", "master").returncode, 0)
        self.assertEqual(_git(sdk, "merge", "--ff-only", branch).returncode, 0)
        self.assertEqual(_git(sdk, "branch", "-d", branch).returncode, 0)

        wt_gw = poly / ".custom_ws" / "TASK-54" / "signaliq-gateway"
        self.assertEqual(_git(gw, "worktree", "add", "-b", branch, str(wt_gw)).returncode, 0)
        (wt_gw / "src" / "main.rs").write_text("fn main() { println!(\"54\"); }\n", encoding="utf-8")
        (wt_gw / "README.md").write_text("# gw updated readme\n", encoding="utf-8")
        (wt_gw / "server_tests").mkdir(parents=True, exist_ok=True)
        (wt_gw / "server_tests" / "rbac.rs").write_text("#[test] fn rbac_ok() { let ok = 1 + 1; assert_eq!(ok, 2); }\n", encoding="utf-8")
        (wt_gw / "service_spec.md").write_text("# gw updated\n", encoding="utf-8")
        self.assertEqual(_git(wt_gw, "add", "src/main.rs", "README.md", "server_tests/rbac.rs", "service_spec.md").returncode, 0)
        self.assertEqual(_git(wt_gw, "commit", "--no-verify", "-m", "TASK-54: wave 2 gateway").returncode, 0)

        # Active Wave 2 worktree + merged Wave 1 + service_spec.md sync -> validate_coder MUST pass
        res_wave = validate_coder.validate_coder("TASK-54", str(poly), db_path)
        self.assertTrue(res_wave["passed"], res_wave)

        # Undeclared file modification outside declared package dirs still triggers Scope Creep Gate
        (wt_gw / "other").mkdir(parents=True, exist_ok=True)
        (wt_gw / "other" / "sneaky.rs").write_text("pub fn sneaky() {}\n", encoding="utf-8")
        res_creep = validate_coder.validate_coder("TASK-54", str(poly), db_path)
        self.assertFalse(res_creep["passed"], res_creep)
        self.assertTrue(any("Scope Creep Gate" in iss for iss in res_creep["issues"]))
        (wt_gw / "other" / "sneaky.rs").unlink()

        # Merge Wave 2 into master cleanly and remove worktree -> validate_coder, validate_verify, archive_task MUST all pass
        self.assertEqual(_git(gw, "merge", "--no-ff", "--no-verify", "-m", f"Merge branch '{branch}'", branch).returncode, 0)
        self.assertTrue(manage_worktree.remove_worktree(branch, repo_dir=str(poly), force=True))
        self.assertFalse(wt_gw.exists())

        res_all_merged = validate_coder.validate_coder("TASK-54", str(poly), db_path)
        self.assertTrue(res_all_merged["passed"], res_all_merged)

        (art / "walkthrough.md").write_text("# Walkthrough\nVerified Wave 1 and Wave 2 cleanly.\n", encoding="utf-8")
        (art / "task.md").write_text(
            "## Phase 3\n- [x] Done Wave 1 & Wave 2\n## Phase 4\n- [x] Verified\n",
            encoding="utf-8",
        )
        vv = validate_verify.validate_verify("TASK-54", str(poly), db_path)
        self.assertTrue(vv["passed"], vv)

        arc = archive_task.archive_task("TASK-54", str(poly), db_path, force=False)
        self.assertEqual(arc["status"], "success", arc)

    def test_validate_coder_mandatory_false_and_prune_slash_and_polyrepo_worktrees(self) -> None:
        # 1. worktrees.mandatory=false allows validate_coder without a worktree
        repo = self.tmp / "non_mandatory_wt"
        _init_git_repo(repo, branch="main", files={"app.py": "x = 1\n"})
        (repo / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (repo / ".ngpowers" / "config.yml").write_text(
            yaml.safe_dump({"version": "2.0", "git": {"target_branch": "main"}, "worktrees": {"mandatory": False}}),
            encoding="utf-8",
        )
        db_path = str(repo / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_path)
        db.init_task("TASK-71", "feat/TASK-71_no_wt", artifact_dir="docs/active/TASK-71")
        art = repo / "docs" / "active" / "TASK-71"
        art.mkdir(parents=True)
        (art / "purpose.md").write_text("# P\n", encoding="utf-8")
        (art / "prd.md").write_text("# PRD\n- **[MODIFIED]** `app.py`\n", encoding="utf-8")
        (art / "task.md").write_text("## Phase 3\n- [x] Update app.py\n", encoding="utf-8")
        res_opt = validate_coder.validate_coder("TASK-71", str(repo), db_path)
        self.assertTrue(res_opt["passed"], res_opt)

        # 2. prune_worktrees cleans up slash-branch worktrees of completed tasks
        wt_slash = repo / ".ngpowers" / "workspaces" / "feat" / "TASK-72_prune"
        self.assertEqual(_git(repo, "worktree", "add", "-b", "feat/TASK-72_prune", str(wt_slash)).returncode, 0)
        db.init_task("TASK-72", "feat/TASK-72_prune")
        db.update_task_state("TASK-72", phase=4, status="completed")
        db.close()

        self.assertTrue(manage_worktree.prune_worktrees(repo_dir=str(repo), force=True))
        self.assertFalse(wt_slash.exists())


if __name__ == "__main__":
    unittest.main()

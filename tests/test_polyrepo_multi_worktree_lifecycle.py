#!/usr/bin/env python3
"""
Regression tests for polyrepo multi-worktree lifecycle fixes:
1. task_worktrees table in StateDB + phase/branch preservation across multiple spawn_worktree calls.
2. Child repo sparse-checkout fix (crates/ and src/ remain visible when --repo-dir and --service match child repo).
3. Declarative polyrepo sibling junctions via components.<service>.depends_on + safe junction cleanup.
4. Multi-repo validate_coder / validate_delta_compliance (full & repo-relative PRD paths, no false suffix matches)
   and multi-repo archive_task (merge + push to both origins + worktree/branch cleanup + task_worktrees status='removed').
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
    ""
):
    abs_p = str(ROOT / rel_p)
    if abs_p not in sys.path:
        sys.path.insert(0, abs_p)

from ngpowers.sdlc import archive_task
from ngpowers.sdlc import diagnose_sdlc
import ngpowers.core.config as load_config
import ngpowers.sdlc.worktree as manage_worktree
from ngpowers.core import state_db
from ngpowers.specs import validate_coder
from ngpowers.specs import validate_delta_compliance
from ngpowers.specs import validate_verify
from ngpowers.sdlc import worktree_dashboard


def _git(repo_dir: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo_dir),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _init_git_repo_with_bare_origin(
    repo_dir: Path,
    bare_origin_dir: Path,
    branch: str = "master",
    files: dict[str, str] | None = None,
) -> None:
    bare_origin_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "--bare", "-b", branch], cwd=str(bare_origin_dir), check=True, capture_output=True)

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
    subprocess.run(["git", "remote", "add", "origin", str(bare_origin_dir)], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run(["git", "push", "-u", "origin", branch], cwd=str(repo_dir), check=True, capture_output=True)


class TestPolyrepoMultiWorktreeLifecycle(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_multi_wt_"))
        self.ng_home = self.tmp / "ng_home"
        self.ng_home.mkdir(parents=True, exist_ok=True)
        self._old_home = os.environ.get("NGPOWERS_HOME")
        os.environ["NGPOWERS_HOME"] = str(self.ng_home)

    def tearDown(self) -> None:
        if self._old_home is None:
            os.environ.pop("NGPOWERS_HOME", None)
        else:
            os.environ["NGPOWERS_HOME"] = self._old_home
        for root, dirs, _ in os.walk(self.tmp, topdown=True):
            kept = []
            for d in dirs:
                p = os.path.join(root, d)
                if manage_worktree.is_junction_or_symlink(p):
                    manage_worktree.remove_junction_or_link(p)
                else:
                    kept.append(d)
            dirs[:] = kept
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _make_polyrepo_with_origins(self, name: str = "poly_multi") -> dict:
        poly = self.tmp / name
        (poly / ".ngpowers").mkdir(parents=True, exist_ok=True)
        origins = self.tmp / f"{name}_origins"

        svc_a = poly / "svc-a"
        svc_b = poly / "svc-b"
        ui_kit = poly / "ui-kit-pkg"
        unlinked = poly / "unlinked-pkg"
        origin_a = origins / "svc-a.git"
        origin_b = origins / "svc-b.git"

        _init_git_repo_with_bare_origin(
            svc_a,
            origin_a,
            branch="master",
            files={
                "Cargo.toml": "[package]\nname = 'svc-a'\n",
                "crates/core/lib.rs": "pub fn core_val() -> i32 { 1 }\n",
                "src/main.rs": "fn main() {}\n",
                "data/seed.json": "{}\n",
            },
        )
        _init_git_repo_with_bare_origin(
            svc_b,
            origin_b,
            branch="master",
            files={
                ".gitignore": "node_modules/\n",
                "package.json": '{"name": "svc-b"}\n',
                "src/foo.tsx": "export const Foo = () => 1;\n",
                "src/bar.tsx": "export const Bar = () => 2;\n",
            },
        )
        # Add node_modules in svc-b to verify internal junction creation and safe removal
        (svc_b / "node_modules" / "pkg").mkdir(parents=True, exist_ok=True)
        (svc_b / "node_modules" / "pkg" / "index.js").write_text("module.exports = 1;\n", encoding="utf-8")

        # Shared UI kit package declared explicitly in svc-b.depends_on
        ui_kit.mkdir(parents=True, exist_ok=True)
        (ui_kit / "tokens.css").write_text(":root { --ui-bg: #000; }\n", encoding="utf-8")

        # Unrelated sibling NOT listed in depends_on (must NOT be linked automatically)
        unlinked.mkdir(parents=True, exist_ok=True)
        (unlinked / "README.md").write_text("# unlinked\n", encoding="utf-8")

        cfg = {
            "version": "2.0",
            "project": {"name": "MultiDemo", "type": "polyrepo", "primary_language": "rust"},
            "git": {"target_branch": "master"},
            "worktrees": {"mandatory": True, "workspace_dir": ".ngpowers/workspaces"},
            "components": {
                "svc-a": {"path": "svc-a", "language": "rust", "target_branch": "master"},
                "svc-b": {
                    "path": "svc-b",
                    "language": "typescript",
                    "depends_on": ["svc-a", "ui-kit-pkg"],
                    "target_branch": "master",
                },
                "ui-kit-pkg": {"path": "ui-kit-pkg", "language": "css"},
                "unlinked-pkg": {"path": "unlinked-pkg", "language": "python"},
            },
        }
        (poly / ".ngpowers" / "config.yml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
        return {
            "poly": poly,
            "svc_a": svc_a,
            "svc_b": svc_b,
            "ui_kit": ui_kit,
            "unlinked": unlinked,
            "origin_a": origin_a,
            "origin_b": origin_b,
            "db_path": str(poly / ".ngpowers" / "state.db"),
        }

    def test_multi_worktree_phase_preservation_sparse_fix_junctions_and_archive(self) -> None:
        env = self._make_polyrepo_with_origins("lifecycle")
        poly = env["poly"]
        svc_a = env["svc_a"]
        svc_b = env["svc_b"]
        origin_a = env["origin_a"]
        origin_b = env["origin_b"]
        db_path = env["db_path"]

        db = state_db.StateDB(db_path)
        db.init_task("TASK-101", "master", artifact_dir="docs/active/TASK-101")
        db.update_phase("TASK-101", 3, status="in_progress")

        art = poly / "docs" / "active" / "TASK-101"
        art.mkdir(parents=True, exist_ok=True)
        (art / "purpose.md").write_text("# Purpose\nMulti-repo feature.\n", encoding="utf-8")
        # Mix both full path (svc-a/...) and repo-relative path (src/foo.tsx) plus full path (svc-b/src/bar.tsx)
        (art / "prd.md").write_text(
            "# PRD\n"
            "- **[MODIFIED]** `svc-a/crates/core/lib.rs`\n"
            "- **[MODIFIED]** `src/foo.tsx`\n"
            "- **[MODIFIED]** `svc-b/src/bar.tsx`\n",
            encoding="utf-8",
        )
        (art / "task.md").write_text(
            "## Phase 3\n- [x] Implement svc-a and svc-b\n## Phase 4\n- [ ] Verify\n",
            encoding="utf-8",
        )

        # 1 & 2: Spawn first worktree in svc-a (even with sparse=True, child repo keeps crates/ and src/ visible)
        br_a = "feat/TASK-101-a"
        self.assertTrue(
            manage_worktree.spawn_worktree(
                br_a,
                task_id="TASK-101",
                title="Wave A",
                repo_dir=str(svc_a),
                service="svc-a",
                sparse=True,
            )
        )
        wt_a = poly / ".ngpowers" / "workspaces" / "TASK-101" / "svc-a"
        self.assertTrue((wt_a / "crates" / "core" / "lib.rs").is_file())
        self.assertTrue((wt_a / "src" / "main.rs").is_file())
        self.assertTrue((wt_a / "data" / "seed.json").is_file())

        # Spawn second worktree in svc-b: must preserve phase=3 and first branch_name='feat/TASK-101-a'
        br_b = "feat/TASK-101-b"
        self.assertTrue(
            manage_worktree.spawn_worktree(
                br_b,
                task_id="TASK-101",
                title="Wave B",
                repo_dir=str(svc_b),
                service="svc-b",
            )
        )
        wt_b = poly / ".ngpowers" / "workspaces" / "TASK-101" / "svc-b"
        self.assertTrue((wt_b / "src" / "foo.tsx").is_file())

        status_after = db.get_task_status("TASK-101")
        self.assertEqual(status_after["current_phase"], 3)
        self.assertEqual(status_after["branch_name"], br_a)

        # Calling init_task again on existing task must NOT reset phase, branch_name, or artifact_dir
        db.init_task("TASK-101", "feat/TASK-101-other", artifact_dir="docs/active/WRONG")
        self.assertEqual(db.get_task_status("TASK-101")["current_phase"], 3)
        self.assertEqual(db.get_task_branch("TASK-101"), br_a)
        self.assertEqual(db.get_artifact_dir("TASK-101")["artifact_dir"], "docs/active/TASK-101")

        reg_wts = db.get_task_worktrees("TASK-101", active_only=True)
        self.assertEqual(len(reg_wts), 2)
        self.assertEqual({w["branch_name"] for w in reg_wts}, {br_a, br_b})

        # 3: TASK-101/svc-a stays a real worktree (not replaced by junction), while ui-kit-pkg gets a sibling junction
        sib_a = poly / ".ngpowers" / "workspaces" / "TASK-101" / "svc-a"
        sib_ui = poly / ".ngpowers" / "workspaces" / "TASK-101" / "ui-kit-pkg"
        sib_unlinked = poly / ".ngpowers" / "workspaces" / "TASK-101" / "unlinked-pkg"
        self.assertTrue(sib_a.exists() and not manage_worktree.is_junction_or_symlink(str(sib_a)))
        self.assertTrue((sib_a / "crates" / "core" / "lib.rs").is_file())
        self.assertTrue(sib_ui.exists() and manage_worktree.is_junction_or_symlink(str(sib_ui)))
        self.assertTrue((sib_ui / "tokens.css").is_file())
        self.assertFalse(sib_unlinked.exists(), "Unrelated sibling not in depends_on must not be linked")
        self.assertTrue((wt_b / "node_modules").exists() and manage_worktree.is_junction_or_symlink(str(wt_b / "node_modules")))

        # 4a: Edit declared files in both worktrees & test validate_coder + validate_delta_compliance
        (wt_a / "crates" / "core" / "lib.rs").write_text("pub fn core_val() -> i32 { 101 }\n", encoding="utf-8")
        (wt_b / "src" / "foo.tsx").write_text("export const Foo = () => 101;\n", encoding="utf-8")
        (wt_b / "src" / "bar.tsx").write_text("export const Bar = () => 101;\n", encoding="utf-8")

        vc_ok = validate_coder.validate_coder("TASK-101", str(poly), db_path)
        self.assertTrue(vc_ok["passed"], vc_ok)

        # Direct validate_delta_compliance check with relative vs full PRD paths
        dc_b = validate_delta_compliance.validate_delta_compliance(
            "TASK-101",
            project_root=str(poly),
            db_path=db_path,
            worktree_dir=str(wt_b),
            repo_dir=str(svc_b),
            component="svc-b",
        )
        self.assertTrue(dc_b["passed"], dc_b)

        # Undeclared file in wt_a must trigger Scope Creep Gate via validate_coder
        (wt_a / "other").mkdir(parents=True, exist_ok=True)
        (wt_a / "other" / "sneaky.rs").write_text("pub fn sneaky() {}\n", encoding="utf-8")
        vc_creep = validate_coder.validate_coder("TASK-101", str(poly), db_path)
        self.assertFalse(vc_creep["passed"], vc_creep)
        self.assertTrue(any("Scope Creep Gate" in iss for iss in vc_creep["issues"]))
        (wt_a / "other" / "sneaky.rs").unlink()

        # Suffix false-positive guard: nested undeclared file ending with '/src/foo.tsx' must NOT match 'src/foo.tsx'
        (wt_a / "nested" / "src").mkdir(parents=True, exist_ok=True)
        (wt_a / "nested" / "src" / "foo.tsx").write_text("export const Sneaky = () => 0;\n", encoding="utf-8")
        dc_suffix = validate_delta_compliance.validate_delta_compliance(
            "TASK-101",
            project_root=str(poly),
            db_path=db_path,
            worktree_dir=str(wt_a),
            repo_dir=str(svc_a),
            component="svc-a",
        )
        self.assertFalse(dc_suffix["passed"], dc_suffix)
        self.assertIn("svc-a/nested/src/foo.tsx", dc_suffix.get("undeclared_files", []))
        shutil.rmtree(wt_a / "nested")

        # Commit changes in both worktrees and complete Phase 4 docs
        self.assertEqual(_git(wt_a, "add", "crates/core/lib.rs").returncode, 0)
        self.assertEqual(_git(wt_a, "commit", "--no-verify", "-m", "TASK-101: update core").returncode, 0)
        self.assertEqual(_git(wt_b, "add", "src/foo.tsx", "src/bar.tsx").returncode, 0)
        self.assertEqual(_git(wt_b, "commit", "--no-verify", "-m", "TASK-101: update ui").returncode, 0)

        (art / "walkthrough.md").write_text("# Walkthrough\nMerged both repos.\n", encoding="utf-8")
        (art / "task.md").write_text(
            "## Phase 3\n- [x] Implement svc-a and svc-b\n## Phase 4\n- [x] Verify\n",
            encoding="utf-8",
        )
        vv = validate_verify.validate_verify("TASK-101", str(poly), db_path)
        self.assertTrue(vv["passed"], vv)

        # 4b: archive_task merges BOTH branches into master, pushes BOTH origins,
        # removes BOTH worktrees & local branches, and marks task_worktrees.status = 'removed'
        arc = archive_task.archive_task("TASK-101", str(poly), db_path, force=False)
        self.assertEqual(arc["status"], "success", arc)

        # Both origins received the merged commits on master
        log_a = _git(origin_a, "log", "-n", "5", "--format=%s", "master").stdout
        log_b = _git(origin_b, "log", "-n", "5", "--format=%s", "master").stdout
        self.assertIn("TASK-101: update core", log_a)
        self.assertIn("TASK-101: update ui", log_b)

        # Both worktree directories removed, local feature branches deleted
        self.assertFalse(wt_a.exists())
        self.assertFalse(wt_b.exists())
        self.assertNotEqual(_git(svc_a, "rev-parse", "--verify", "--quiet", f"refs/heads/{br_a}").returncode, 0)
        self.assertNotEqual(_git(svc_b, "rev-parse", "--verify", "--quiet", f"refs/heads/{br_b}").returncode, 0)

        # Main repo node_modules and svc-a contents were NOT deleted by junction cleanup
        self.assertTrue((svc_b / "node_modules" / "pkg" / "index.js").is_file())
        self.assertTrue((svc_a / "crates" / "core" / "lib.rs").is_file())

        # Orphaned sibling junctions and empty TASK-101/ folder cleaned up
        self.assertFalse((poly / ".ngpowers" / "workspaces" / "TASK-101").exists())

        # task_worktrees rows marked 'removed'
        all_wts = db.get_task_worktrees("TASK-101", active_only=False)
        self.assertEqual(len(all_wts), 2)
        self.assertTrue(all(w["status"] == "removed" for w in all_wts), all_wts)
        self.assertEqual(db.get_task_worktrees("TASK-101", active_only=True), [])

    def test_shared_sibling_junction_preserved_until_last_worktree_removed(self) -> None:
        env = self._make_polyrepo_with_origins("shared_junctions")
        poly = env["poly"]
        svc_a = env["svc_a"]
        svc_b = env["svc_b"]
        svc_c = poly / "svc-c"
        _init_git_repo_with_bare_origin(
            svc_c,
            self.tmp / "shared_junctions_origins" / "svc-c.git",
            branch="master",
            files={"index.ts": "export const c = 1;\n"},
        )
        cfg_path = poly / ".ngpowers" / "config.yml"
        cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
        cfg["components"]["svc-c"] = {
            "path": "svc-c",
            "language": "typescript",
            "depends_on": ["svc-a", "ui-kit-pkg"],
            "target_branch": "master",
        }
        cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

        self.assertTrue(
            manage_worktree.spawn_worktree("feat/TASK-X", task_id="TASK-X", repo_dir=str(svc_b), service="svc-b")
        )
        self.assertTrue(
            manage_worktree.spawn_worktree("feat/TASK-X", task_id="TASK-X", repo_dir=str(svc_c), service="svc-c")
        )
        task_x_dir = poly / ".ngpowers" / "workspaces" / "TASK-X"
        sib_a = task_x_dir / "svc-a"
        self.assertTrue(sib_a.exists() and manage_worktree.is_junction_or_symlink(str(sib_a)))

        # Removing svc-b worktree must preserve shared sibling junction svc-a while svc-c remains
        self.assertTrue(manage_worktree.remove_worktree("feat/TASK-X", repo_dir=str(svc_b), force=True))
        self.assertFalse((task_x_dir / "svc-b").exists())
        self.assertTrue((task_x_dir / "svc-c").exists())
        self.assertTrue(sib_a.exists(), "Shared sibling junction must not be deleted while svc-c exists")

        # Removing svc-c (last directory in TASK-X/) cleans up orphaned sibling junctions and TASK-X/
        self.assertTrue(manage_worktree.remove_worktree("feat/TASK-X", repo_dir=str(svc_c), force=True))
        self.assertFalse(task_x_dir.exists())
        # Target repos remain completely intact
        self.assertTrue((svc_a / "crates" / "core" / "lib.rs").is_file())
        self.assertTrue((svc_b / "node_modules" / "pkg" / "index.js").is_file())

    def test_polyrepo_spawn_same_branch_no_collision_and_junction_replacement(self) -> None:
        env = self._make_polyrepo_with_origins("same_branch_spawn")
        poly = env["poly"]
        svc_a = env["svc_a"]
        svc_b = env["svc_b"]
        branch = "feat/TASK-71_two_tier_risk"

        # Spawn dependent repo (svc-b) FIRST -> creates sibling junction TASK-71/svc-a
        self.assertTrue(
            manage_worktree.spawn_worktree(branch, task_id="TASK-71", repo_dir=str(svc_b), service="svc-b")
        )
        wt_b = poly / ".ngpowers" / "workspaces" / "TASK-71" / "svc-b"
        wt_a = poly / ".ngpowers" / "workspaces" / "TASK-71" / "svc-a"
        self.assertTrue(wt_b.is_dir())
        self.assertTrue(manage_worktree.is_junction_or_symlink(str(wt_a)))

        # Spawn dependency repo (svc-a) with SAME branch & task_id -> must NOT collide, replaces temporary junction
        self.assertTrue(
            manage_worktree.spawn_worktree(branch, task_id="TASK-71", repo_dir=str(svc_a), service="svc-a")
        )
        self.assertTrue(wt_a.is_dir() and not manage_worktree.is_junction_or_symlink(str(wt_a)))
        self.assertEqual(_git(wt_a, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip(), branch)
        self.assertEqual(_git(wt_b, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip(), branch)

        # Without --task-id, child repos namespace under <branch_name>/<repo_basename> without collision
        br_no_tid = "feat/no_tid_shared"
        self.assertTrue(manage_worktree.setup_worktree(br_no_tid, repo_dir=str(svc_a)))
        self.assertTrue(manage_worktree.setup_worktree(br_no_tid, repo_dir=str(svc_b)))
        self.assertTrue((poly / ".ngpowers" / "workspaces" / br_no_tid / "svc-a" / "Cargo.toml").is_file())
        self.assertTrue((poly / ".ngpowers" / "workspaces" / br_no_tid / "svc-b" / "package.json").is_file())

    def test_validate_coder_reconciles_moved_removed_wts_and_discovers_all_polyrepo_wts(self) -> None:
        env = self._make_polyrepo_with_origins("reconcile_vc")
        poly = env["poly"]
        svc_a = env["svc_a"]
        svc_b = env["svc_b"]
        db_path = env["db_path"]
        branch = "feat/TASK-71_controls"

        db = state_db.StateDB(db_path)
        db.init_task("TASK-71", branch, artifact_dir="docs/active/TASK-71")
        art = poly / "docs" / "active" / "TASK-71"
        art.mkdir(parents=True, exist_ok=True)
        (art / "purpose.md").write_text("# Purpose\n", encoding="utf-8")
        (art / "prd.md").write_text(
            "# PRD\n- **[MODIFIED]** `svc-a/crates/core/lib.rs`\n- **[MODIFIED]** `svc-b/src/foo.tsx`\n",
            encoding="utf-8",
        )
        (art / "task.md").write_text("## Phase 3\n- [x] Done\n", encoding="utf-8")

        # Simulate stale DB row pointing to old flat path while worktrees were moved/added under TASK-71/<repo>
        stale_path = poly / ".ngpowers" / "workspaces" / "feat" / "TASK-71_controls"
        db.register_task_worktree("TASK-71", "svc-a", branch, str(stale_path), component="svc-a", status="active")

        wt_a = poly / ".ngpowers" / "workspaces" / "TASK-71" / "svc-a"
        wt_b = poly / ".ngpowers" / "workspaces" / "TASK-71" / "svc-b"
        self.assertEqual(_git(svc_a, "worktree", "add", "-b", branch, str(wt_a)).returncode, 0)
        self.assertEqual(_git(svc_b, "worktree", "add", "-b", branch, str(wt_b)).returncode, 0)
        (wt_a / "crates" / "core" / "lib.rs").write_text("pub fn core_val() -> i32 { 71 }\n", encoding="utf-8")
        (wt_b / "src" / "foo.tsx").write_text("export const Foo = () => 71;\n", encoding="utf-8")

        res = validate_coder.validate_coder("TASK-71", str(poly), db_path)
        self.assertTrue(res["passed"], res)

        # DB row was relocated to TASK-71/svc-a
        reg = db.get_task_worktrees("TASK-71", active_only=True)
        self.assertEqual(len(reg), 1)
        self.assertEqual(os.path.normcase(os.path.abspath(reg[0]["worktree_path"])), os.path.normcase(str(wt_a)))

        # Unregistered wt_b was ALSO discovered and checked by Scope Creep Gate
        (wt_b / "other").mkdir(parents=True, exist_ok=True)
        (wt_b / "other" / "undeclared.tsx").write_text("export const Bad = 1;\n", encoding="utf-8")
        res_creep = validate_coder.validate_coder("TASK-71", str(poly), db_path)
        self.assertFalse(res_creep["passed"], res_creep)
        self.assertTrue(any("Scope Creep Gate" in i for i in res_creep["issues"]), res_creep)
        (wt_b / "other" / "undeclared.tsx").unlink()

        # Manually remove BOTH worktrees without merging -> validate_coder prunes stale DB row and STILL blocks
        self.assertEqual(_git(svc_a, "worktree", "remove", str(wt_a), "--force").returncode, 0)
        self.assertEqual(_git(svc_b, "worktree", "remove", str(wt_b), "--force").returncode, 0)
        res_missing = validate_coder.validate_coder("TASK-71", str(poly), db_path)
        self.assertFalse(res_missing["passed"], res_missing)
        self.assertEqual(db.get_task_worktrees("TASK-71", active_only=True), [])
        self.assertTrue(any("Worktree workspace for branch" in i for i in res_missing["issues"]), res_missing)

        # Removing an already-deleted worktree via remove_worktree marks DB row removed cleanly
        db.register_task_worktree("TASK-71", "svc-b", branch, str(wt_b), component="svc-b", status="active")
        self.assertTrue(manage_worktree.remove_worktree(branch, repo_dir=str(svc_b), force=True))
        self.assertEqual(db.get_task_worktrees("TASK-71", active_only=True), [])

    def test_stale_tracked_manifest_does_not_hijack_dashboard_find_diagnose_or_prune(self) -> None:
        env = self._make_polyrepo_with_origins("stale_manifest")
        poly = env["poly"]
        svc_a = env["svc_a"]
        db_path = env["db_path"]

        # Accidentally commit an old .ngpowers_task.json (for completed TASK-36) into svc-a master
        import json as _json
        (svc_a / ".ngpowers_task.json").write_text(
            _json.dumps({"task_id": "TASK-36", "branch": "feat/TASK-36_old", "title": "Old Task 36"}),
            encoding="utf-8",
        )
        self.assertEqual(_git(svc_a, "add", ".ngpowers_task.json").returncode, 0)
        self.assertEqual(_git(svc_a, "commit", "--no-verify", "-m", "oops tracked manifest").returncode, 0)

        db = state_db.StateDB(db_path)
        db.init_task("TASK-36", "feat/TASK-36_old")
        db.update_task_state("TASK-36", phase=4, status="completed")
        db.init_task("TASK-71", "feat/TASK-71_new")
        db.update_task_state("TASK-71", phase=3, status="in_progress")
        db.close()

        wt71 = poly / ".ngpowers" / "workspaces" / "TASK-71" / "svc-a"
        self.assertEqual(_git(svc_a, "worktree", "add", "-b", "feat/TASK-71_new", str(wt71)).returncode, 0)

        # 1. worktree_dashboard must map TASK-71/svc-a to TASK-71, NOT TASK-36
        dash = worktree_dashboard.generate_dashboard_data(str(poly))
        self.assertEqual(len(dash["worktrees"]), 1)
        self.assertEqual(dash["worktrees"][0]["task_id"], "TASK-71")
        self.assertEqual(dash["worktrees"][0]["status"], "in_progress")

        # 2. find_task_worktrees must NOT return TASK-71/svc-a for TASK-36, and MUST return it for TASK-71
        self.assertEqual(load_config.find_task_worktrees(str(poly), task_id="TASK-36", resolved_db=db_path), [])
        found71 = load_config.find_task_worktrees(str(poly), task_id="TASK-71", branch_name="feat/TASK-71_new", resolved_db=db_path)
        self.assertEqual(len(found71), 1)
        self.assertEqual(os.path.normcase(found71[0]["path"]), os.path.normcase(str(wt71)))

        # 3. diagnose_sdlc must not misattribute TASK-71/svc-a to TASK-36
        report = diagnose_sdlc.SDLCDiagnosticEngine(db_path=db_path, project_root=str(poly)).run_diagnostics()
        self.assertEqual(report["anomalies_count"], 0, report)

        # 4. prune_worktrees must NOT delete active TASK-71/svc-a due to stale TASK-36 manifest
        self.assertTrue(manage_worktree.prune_worktrees(repo_dir=str(poly), force=True))
        self.assertTrue(wt71.exists())

    def test_delta_compliance_blocks_single_repo_suffix_false_positives(self) -> None:
        repo = self.tmp / "single_suffix"
        origin = self.tmp / "single_suffix_origin.git"
        _init_git_repo_with_bare_origin(
            repo,
            origin,
            branch="main",
            files={
                "index.ts": "export const root = 1;\n",
                "packages/api/index.ts": "export const api = 1;\n",
            },
        )
        (repo / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (repo / ".ngpowers" / "config.yml").write_text(
            yaml.safe_dump({"version": "2.0", "git": {"target_branch": "main"}}),
            encoding="utf-8",
        )
        db_path = str(repo / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_path)
        db.init_task("TASK-102", "feat/TASK-102", artifact_dir="docs/active/TASK-102")
        art = repo / "docs" / "active" / "TASK-102"
        art.mkdir(parents=True, exist_ok=True)
        (art / "prd.md").write_text("# PRD\n- **[MODIFIED]** `index.ts`\n", encoding="utf-8")

        self.assertTrue(manage_worktree.spawn_worktree("feat/TASK-102", task_id="TASK-102", repo_dir=str(repo)))
        wt = repo / ".ngpowers" / "workspaces" / "feat" / "TASK-102"
        (wt / "packages" / "api" / "index.ts").write_text("export const api = 2;\n", encoding="utf-8")

        dc = validate_delta_compliance.validate_delta_compliance(
            "TASK-102",
            project_root=str(repo),
            db_path=db_path,
            worktree_dir=str(wt),
            repo_dir=str(repo),
        )
        self.assertFalse(dc["passed"], dc)
        self.assertIn("packages/api/index.ts", dc.get("undeclared_files", []))


if __name__ == "__main__":
    unittest.main()

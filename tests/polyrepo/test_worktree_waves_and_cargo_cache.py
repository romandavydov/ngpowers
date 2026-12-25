#!/usr/bin/env python3
"""
Unit tests for Task 3 worktree improvements:
1. Shared CARGO_TARGET_DIR cache junction across Rust worktrees + safe unlink on remove.
2. Lockstep wave sibling linking (--link-task <comp>=<TASK-ID>).
3. Synchronous merge_wave (fail-fast Phase A pre-flight + ordered Phase B merge & archival).
4. Polyrepo git guards in list_worktrees and archive_task when project root has no .git.
"""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for rel_p in (
    ""
):
    abs_p = str(ROOT / rel_p)
    if abs_p not in sys.path:
        sys.path.insert(0, abs_p)

from ngpowers.sdlc import archive_task
import ngpowers.sdlc.worktree as manage_worktree
from ngpowers.core import state_db


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )


def _init_repo(repo_dir: Path, files: dict[str, str], branch: str = "master") -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    _git(repo_dir, "init", "-b", branch)
    _git(repo_dir, "config", "user.email", "test@ngpowers.local")
    _git(repo_dir, "config", "user.name", "NGPowers Test")
    for rel, content in files.items():
        fp = repo_dir / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")
    _git(repo_dir, "add", "-A")
    _git(repo_dir, "commit", "-m", "init")


class TestWorktreeWavesAndCargoCache(unittest.TestCase):
    def setUp(self):
        self.orig_cwd = os.getcwd()
        self._orig_env = {k: os.environ.pop(k, None) for k in ("PROJECT_ROOT", "NGPOWERS_PROJECT_ROOT")}
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_wt_wave_"))

    def tearDown(self):
        os.chdir(self.orig_cwd)
        for k, v in self._orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _setup_polyrepo(self, with_cargo: bool = False) -> tuple[Path, Path, Path]:
        proj = self.tmp / "poly"
        (proj / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (proj / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\n"
            "project:\n  name: poly-test\n  type: polyrepo\n  primary_language: rust\n"
            "git:\n  target_branch: master\n  use_pull_requests: false\n"
            "worktrees:\n  mandatory: true\n  workspace_dir: .ngpowers/workspaces\n  cargo_target_dir: auto\n"
            "components:\n"
            "  sdk:\n    path: sdk\n    language: rust\n    target_branch: master\n"
            "  svc:\n    path: svc\n    language: rust\n    target_branch: master\n    depends_on:\n      - sdk\n",
            encoding="utf-8",
        )
        sdk_files = {"src/lib.rs": "pub fn v() -> u32 { 1 }\n"}
        svc_files = {"src/main.rs": "fn main() {}\n"}
        if with_cargo:
            sdk_files["Cargo.toml"] = "[package]\nname = \"sdk\"\nversion = \"0.1.0\"\n"
            svc_files["Cargo.toml"] = "[package]\nname = \"svc\"\nversion = \"0.1.0\"\n"
        sdk_repo = proj / "sdk"
        svc_repo = proj / "svc"
        _init_repo(sdk_repo, sdk_files)
        _init_repo(svc_repo, svc_files)
        return proj, sdk_repo, svc_repo

    def test_shared_cargo_target_dir_and_safe_cleanup(self):
        proj, sdk_repo, _ = self._setup_polyrepo(with_cargo=True)
        os.chdir(proj)

        ok1 = manage_worktree.spawn_worktree("feat/TASK-10_a", task_id="TASK-10", repo_dir=str(sdk_repo))
        ok2 = manage_worktree.spawn_worktree("feat/TASK-11_b", task_id="TASK-11", repo_dir=str(sdk_repo))
        self.assertTrue(ok1)
        self.assertTrue(ok2)

        wt1 = proj / ".ngpowers" / "workspaces" / "TASK-10" / "sdk"
        wt2 = proj / ".ngpowers" / "workspaces" / "TASK-11" / "sdk"
        t1 = wt1 / "target"
        t2 = wt2 / "target"
        self.assertTrue(manage_worktree.is_junction_or_symlink(str(t1)))
        self.assertTrue(manage_worktree.is_junction_or_symlink(str(t2)))

        # Shared cache preserves build artifact across both worktrees
        (t1 / "cached_lib.rlib").write_text("rlib", encoding="utf-8")
        self.assertTrue((t2 / "cached_lib.rlib").is_file())
        shared_dir = proj / ".ngpowers" / "cache" / "cargo-target" / "sdk"
        self.assertTrue((shared_dir / "cached_lib.rlib").is_file())

        # git status ignores target/ via info/exclude
        st = _git(wt1, "status", "--porcelain", "-uall").stdout.strip()
        self.assertNotIn("target", st)

        # .ngpowers_task.json records cargo_target_dir
        manifest = json.loads((wt1 / ".ngpowers_task.json").read_text(encoding="utf-8"))
        self.assertIn("cargo_target_dir", manifest)

        # Removing TASK-10 unlinks target/ without deleting shared cache contents
        self.assertTrue(manage_worktree.remove_worktree("feat/TASK-10_a", repo_dir=str(sdk_repo), force=True))
        self.assertFalse(wt1.exists())
        self.assertTrue((shared_dir / "cached_lib.rlib").is_file())
        self.assertTrue((t2 / "cached_lib.rlib").is_file())

    def test_lockstep_link_task_points_sibling_to_upstream_worktree(self):
        proj, sdk_repo, svc_repo = self._setup_polyrepo(with_cargo=True)
        os.chdir(proj)

        self.assertTrue(manage_worktree.spawn_worktree("feat/TASK-20_sdk", task_id="TASK-20", repo_dir=str(sdk_repo)))
        sdk_wt = proj / ".ngpowers" / "workspaces" / "TASK-20" / "sdk"
        (sdk_wt / "src" / "new_contract.rs").write_text("pub struct NewToken;\n", encoding="utf-8")

        self.assertTrue(
            manage_worktree.spawn_worktree(
                "feat/TASK-21_svc",
                task_id="TASK-21",
                repo_dir=str(svc_repo),
                link_tasks=["sdk=TASK-20"],
            )
        )
        svc_wt = proj / ".ngpowers" / "workspaces" / "TASK-21" / "svc"
        linked_sdk = proj / ".ngpowers" / "workspaces" / "TASK-21" / "sdk"
        self.assertTrue(manage_worktree.is_junction_or_symlink(str(linked_sdk)))
        self.assertTrue((linked_sdk / "src" / "new_contract.rs").is_file())

        manifest = json.loads((svc_wt / ".ngpowers_task.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest.get("linked_tasks"), {"sdk": "TASK-20"})

    def _prepare_lite_task(self, proj: Path, repo: Path, tid: str, branch: str, filename: str, content: str):
        os.chdir(proj)
        self.assertTrue(manage_worktree.spawn_worktree(branch, task_id=tid, repo_dir=str(repo), track="lite"))
        wt = proj / ".ngpowers" / "workspaces" / tid / repo.name
        fp = wt / filename
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")

        art_dir = proj / "docs" / "active" / f"{tid}_slice"
        art_dir.mkdir(parents=True, exist_ok=True)
        (art_dir / "task.md").write_text(
            f"# Task {tid}\n\n- [x] Phase 3: Update `{filename}`\n- [x] Phase 4: Verified\n",
            encoding="utf-8",
        )
        (art_dir / "walkthrough.md").write_text(
            f"# Verification Walkthrough: {tid}\n\nVerified change to `{filename}`.\n" * 3,
            encoding="utf-8",
        )
        db_path = str(proj / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_path)
        db.set_artifact_dir(tid, f"docs/active/{tid}_slice")
        db.update_task_state(tid, phase=4, status="active")
        return wt

    def test_merge_wave_preflight_abort_and_ordered_merge(self):
        proj, sdk_repo, svc_repo = self._setup_polyrepo(with_cargo=False)
        wt_sdk = self._prepare_lite_task(proj, sdk_repo, "TASK-30", "feat/TASK-30_sdk", "src/api.rs", "pub fn api() {}\n")
        wt_svc = self._prepare_lite_task(proj, svc_repo, "TASK-31", "feat/TASK-31_svc", "src/use.rs", "pub fn run() {}\n")

        # Commit TASK-30 cleanly, leave TASK-31 dirty -> merge_wave MUST abort before touching sdk_repo!
        _git(wt_sdk, "add", "-A")
        _git(wt_sdk, "commit", "-m", "TASK-30 sdk change")

        blocked = manage_worktree.merge_wave(
            task_ids=["TASK-30", "TASK-31"],
            project_root=str(proj),
            local_merge=True,
        )
        self.assertFalse(blocked["passed"])
        self.assertEqual(blocked["status"], "blocked")
        self.assertTrue(any("TASK-31" in e for e in blocked["preflight_errors"]))
        # sdk master MUST NOT have received TASK-30 commit yet
        self.assertFalse((sdk_repo / "src" / "api.rs").exists())

        # Now commit TASK-31 and run merge_wave again -> both merge in order and clean up!
        _git(wt_svc, "add", "-A")
        _git(wt_svc, "commit", "-m", "TASK-31 svc change")

        ok_res = manage_worktree.merge_wave(
            task_ids=["TASK-30", "TASK-31"],
            project_root=str(proj),
            local_merge=True,
        )
        self.assertTrue(ok_res["passed"], f"merge_wave failed: {ok_res}")
        self.assertEqual(ok_res["merged_tasks"], ["TASK-30", "TASK-31"])
        self.assertTrue((sdk_repo / "src" / "api.rs").is_file())
        self.assertTrue((svc_repo / "src" / "use.rs").is_file())
        self.assertFalse(wt_sdk.exists())
        self.assertFalse(wt_svc.exists())

    def test_polyrepo_list_and_archive_without_root_git(self):
        proj, sdk_repo, _ = self._setup_polyrepo(with_cargo=False)
        os.chdir(proj)
        # Ensure list_worktrees on polyrepo root (no .git) emits no error and returns True
        err_buf = io.StringIO()
        out_buf = io.StringIO()
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            ok = manage_worktree.list_worktrees()
        self.assertTrue(ok)
        self.assertNotIn("not a git repository", err_buf.getvalue().lower())
        self.assertIn("[sdk]", out_buf.getvalue())

        # Archive a docs-only task in polyrepo without .git at root -> succeeds cleanly
        db_path = str(proj / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_path)
        db.init_task("TASK-40", "feat/TASK-40_docs", track="lite", artifact_dir="docs/active/TASK-40_docs")
        art = proj / "docs" / "active" / "TASK-40_docs"
        art.mkdir(parents=True, exist_ok=True)
        (art / "task.md").write_text("# Task 40\n- [x] Phase 3: Docs\n- [x] Phase 4: OK\n", encoding="utf-8")
        (art / "walkthrough.md").write_text("# Walkthrough: TASK-40\n\nDone with no code changes.\n" * 3, encoding="utf-8")
        err_buf2 = io.StringIO()
        with contextlib.redirect_stderr(err_buf2):
            arc = archive_task.archive_task("TASK-40", str(proj), db_path)
        self.assertEqual(arc["status"], "success", f"archive failed: {arc}")
        self.assertNotIn("not a git repository", err_buf2.getvalue().lower())

    def test_monorepo_nested_cargo_workspace_links_root_not_members(self):
        mono = self.tmp / "mono_rust"
        (mono / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (mono / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\n"
            "project:\n  name: mono-rust\n  type: monorepo\n  primary_language: rust\n"
            "git:\n  target_branch: master\n  use_pull_requests: false\n"
            "worktrees:\n  mandatory: true\n  workspace_dir: .ngpowers/workspaces\n  cargo_target_dir: auto\n",
            encoding="utf-8",
        )
        _init_repo(
            mono,
            {
                "services/engine/Cargo.toml": "[workspace]\nmembers = [\"crates/core\"]\n",
                "services/engine/crates/core/Cargo.toml": "[package]\nname = \"core\"\nversion = \"0.1.0\"\n",
                "services/engine/crates/core/src/lib.rs": "pub fn ok() -> bool { true }\n",
                "services/indexer/Cargo.toml": "[package]\nname = \"indexer\"\nversion = \"0.1.0\"\n",
                "services/indexer/src/main.rs": "fn main() {}\n",
            },
        )
        os.chdir(mono)
        self.assertTrue(manage_worktree.spawn_worktree("feat/TASK-50_mono", task_id="TASK-50"))

        wt = mono / ".ngpowers" / "workspaces" / "feat" / "TASK-50_mono"
        # wait: in single repo, _resolve_worktree_workspace_dir uses os.path.join(ws_root, branch_name)
        self.assertTrue(wt.is_dir())
        eng_target = wt / "services" / "engine" / "target"
        idx_target = wt / "services" / "indexer" / "target"
        member_target = wt / "services" / "engine" / "crates" / "core" / "target"

        self.assertTrue(manage_worktree.is_junction_or_symlink(str(eng_target)))
        self.assertTrue(manage_worktree.is_junction_or_symlink(str(idx_target)))
        self.assertFalse(member_target.exists())
        self.assertFalse(manage_worktree.is_junction_or_symlink(str(member_target)))

        eng_cache = mono / ".ngpowers" / "cache" / "cargo-target" / "mono_rust__services_engine"
        idx_cache = mono / ".ngpowers" / "cache" / "cargo-target" / "mono_rust__services_indexer"
        self.assertTrue(eng_cache.is_dir())
        self.assertTrue(idx_cache.is_dir())
        self.assertNotEqual(os.path.realpath(eng_target), os.path.realpath(idx_target))

        (eng_target / "engine.rlib").write_text("eng", encoding="utf-8")
        st = _git(wt, "status", "--porcelain", "-uall").stdout.strip()
        self.assertNotIn("target", st)

        manifest = json.loads((wt / ".ngpowers_task.json").read_text(encoding="utf-8"))
        self.assertIn("cargo_target_dirs", manifest)
        self.assertIn("services/engine", manifest["cargo_target_dirs"])
        self.assertIn("services/indexer", manifest["cargo_target_dirs"])

        self.assertTrue(manage_worktree.remove_worktree("feat/TASK-50_mono", force=True))
        self.assertFalse(wt.exists())
        self.assertTrue((eng_cache / "engine.rlib").is_file())

    def test_python_venv_junction_and_safe_cleanup(self):
        py_repo = self.tmp / "py_mono"
        (py_repo / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (py_repo / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\n"
            "project:\n  name: py-mono\n  type: monorepo\n  primary_language: python\n"
            "git:\n  target_branch: master\n  use_pull_requests: false\n"
            "worktrees:\n  mandatory: true\n  workspace_dir: .ngpowers/workspaces\n  python_venv_mode: auto\n",
            encoding="utf-8",
        )
        _init_repo(
            py_repo,
            {
                "app.py": "print('ok')\n",
                "ml/train.py": "print('train')\n",
                "pkg/venv/helper.py": "def f(): return 1\n",
            },
        )
        # Create real untracked virtualenvs in main repo (root .venv and nested ml/venv)
        (py_repo / ".venv").mkdir(parents=True, exist_ok=True)
        (py_repo / ".venv" / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
        (py_repo / ".venv" / "marker.txt").write_text("keep-root-venv", encoding="utf-8")

        (py_repo / "ml" / "venv").mkdir(parents=True, exist_ok=True)
        (py_repo / "ml" / "venv" / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
        (py_repo / "ml" / "venv" / "model.txt").write_text("keep-ml-venv", encoding="utf-8")

        os.chdir(py_repo)
        self.assertTrue(manage_worktree.spawn_worktree("feat/TASK-51_py", task_id="TASK-51"))
        wt = py_repo / ".ngpowers" / "workspaces" / "feat" / "TASK-51_py"

        wt_root_venv = wt / ".venv"
        wt_ml_venv = wt / "ml" / "venv"
        wt_pkg_venv = wt / "pkg" / "venv"

        self.assertTrue(manage_worktree.is_junction_or_symlink(str(wt_root_venv)))
        self.assertTrue(manage_worktree.is_junction_or_symlink(str(wt_ml_venv)))
        self.assertTrue((wt_root_venv / "marker.txt").is_file())
        self.assertTrue((wt_ml_venv / "model.txt").is_file())

        # Tracked source directory named `venv` without pyvenv.cfg/bin/Scripts must NOT be converted to junction
        self.assertFalse(manage_worktree.is_junction_or_symlink(str(wt_pkg_venv)))
        self.assertTrue((wt_pkg_venv / "helper.py").is_file())

        st = _git(wt, "status", "--porcelain", "-uall").stdout.strip()
        self.assertNotIn(".venv", st)
        self.assertNotIn("ml/venv", st)

        manifest = json.loads((wt / ".ngpowers_task.json").read_text(encoding="utf-8"))
        self.assertIn("python_venvs", manifest)
        self.assertIn(".venv", manifest["python_venvs"])
        self.assertIn("ml/venv", manifest["python_venvs"])

        # Remove worktree -> main .venv and ml/venv contents remain completely intact
        self.assertTrue(manage_worktree.remove_worktree("feat/TASK-51_py", force=True))
        self.assertFalse(wt.exists())
        self.assertEqual((py_repo / ".venv" / "marker.txt").read_text(encoding="utf-8"), "keep-root-venv")
        self.assertEqual((py_repo / "ml" / "venv" / "model.txt").read_text(encoding="utf-8"), "keep-ml-venv")

    def _attach_bare_origin(self, repo_dir: Path, name: str, branch: str = "master") -> tuple[Path, str]:
        bare_dir = self.tmp / f"{name}.git"
        _git(self.tmp, "init", "--bare", "-b", branch, str(bare_dir))
        _git(repo_dir, "remote", "add", "origin", str(bare_dir))
        _git(repo_dir, "push", "-u", "origin", branch)
        sha = _git(bare_dir, "rev-parse", f"refs/heads/{branch}").stdout.strip()
        return bare_dir, sha

    def test_local_merge_worktree_does_not_push_to_origin(self):
        repo = self.tmp / "single_local_merge"
        _init_repo(repo, {"README.md": "# demo\n"}, branch="master")
        (repo / ".ngpowers").mkdir(parents=True, exist_ok=True)
        cfg_path = repo / ".ngpowers" / "config.yml"
        cfg_path.write_text(
            "version: '2.0'\n"
            "project:\n  name: single-local\n  type: single\n"
            "git:\n  target_branch: master\n  use_pull_requests: true\n"
            "worktrees:\n  mandatory: true\n  workspace_dir: .ngpowers/workspaces\n",
            encoding="utf-8",
        )
        _git(repo, "add", "-A")
        _git(repo, "commit", "-m", "add config")
        bare_origin, origin_sha_before = self._attach_bare_origin(repo, "single_origin", branch="master")

        os.chdir(repo)
        self.assertTrue(manage_worktree.spawn_worktree("feat/TASK-77", task_id="TASK-77", repo_dir=str(repo), track="full"))
        wt = repo / ".ngpowers" / "workspaces" / "feat" / "TASK-77"
        self.assertTrue(wt.is_dir())
        (wt / "local_only.txt").write_text("merged locally\n", encoding="utf-8")
        _git(wt, "add", "-A")
        _git(wt, "commit", "-m", "TASK-77 local change")

        art_dir = repo / "docs" / "active" / "TASK-77"
        art_dir.mkdir(parents=True, exist_ok=True)
        (art_dir / "task.md").write_text("# Task TASK-77\n", encoding="utf-8")
        db_path = str(repo / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_path)
        db.set_artifact_dir("TASK-77", "docs/active/TASK-77")
        db.update_task_state("TASK-77", phase=4, status="active")

        ok = manage_worktree.merge_worktree("feat/TASK-77", force=True, repo_dir=str(repo), local_merge=True)
        self.assertTrue(ok)
        self.assertTrue((repo / "local_only.txt").is_file())
        local_sha_after = _git(repo, "rev-parse", "refs/heads/master").stdout.strip()
        self.assertNotEqual(local_sha_after, origin_sha_before)
        origin_sha_after = _git(bare_origin, "rev-parse", "refs/heads/master").stdout.strip()
        self.assertEqual(origin_sha_after, origin_sha_before)
        br_check = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", "refs/heads/feat/TASK-77"],
            cwd=str(bare_origin),
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(br_check.returncode, 0)
        self.assertFalse(wt.exists())

        # Now verify default local_merge=False with use_pull_requests: false DOES push master to bare origin
        cfg_path.write_text(
            "version: '2.0'\n"
            "project:\n  name: single-local\n  type: single\n"
            "git:\n  target_branch: master\n  use_pull_requests: false\n"
            "worktrees:\n  mandatory: true\n  workspace_dir: .ngpowers/workspaces\n",
            encoding="utf-8",
        )
        _git(repo, "add", ".ngpowers/config.yml")
        _git(repo, "commit", "-m", "disable pr mode")
        self.assertTrue(manage_worktree.spawn_worktree("feat/TASK-78", task_id="TASK-78", repo_dir=str(repo), track="full"))
        wt2 = repo / ".ngpowers" / "workspaces" / "feat" / "TASK-78"
        (wt2 / "pushed.txt").write_text("pushed to origin\n", encoding="utf-8")
        _git(wt2, "add", "-A")
        _git(wt2, "commit", "-m", "TASK-78 change")
        art_dir2 = repo / "docs" / "active" / "TASK-78"
        art_dir2.mkdir(parents=True, exist_ok=True)
        (art_dir2 / "task.md").write_text("# Task TASK-78\n", encoding="utf-8")
        db.set_artifact_dir("TASK-78", "docs/active/TASK-78")
        db.update_task_state("TASK-78", phase=4, status="active")

        ok2 = manage_worktree.merge_worktree("feat/TASK-78", force=True, repo_dir=str(repo), local_merge=False)
        self.assertTrue(ok2)
        self.assertTrue((repo / "pushed.txt").is_file())
        local_sha_pushed = _git(repo, "rev-parse", "refs/heads/master").stdout.strip()
        origin_sha_pushed = _git(bare_origin, "rev-parse", "refs/heads/master").stdout.strip()
        self.assertEqual(origin_sha_pushed, local_sha_pushed)

    def test_local_merge_wave_does_not_push_to_origin(self):
        proj, sdk_repo, svc_repo = self._setup_polyrepo(with_cargo=False)
        sdk_origin, sdk_sha_before = self._attach_bare_origin(sdk_repo, "sdk_origin", branch="master")
        svc_origin, svc_sha_before = self._attach_bare_origin(svc_repo, "svc_origin", branch="master")

        wt_sdk = self._prepare_lite_task(proj, sdk_repo, "TASK-80", "feat/TASK-80_sdk", "src/wave_sdk.rs", "pub fn w() {}\n")
        wt_svc = self._prepare_lite_task(proj, svc_repo, "TASK-81", "feat/TASK-81_svc", "src/wave_svc.rs", "pub fn s() {}\n")
        _git(wt_sdk, "add", "-A")
        _git(wt_sdk, "commit", "-m", "TASK-80 sdk")
        _git(wt_svc, "add", "-A")
        _git(wt_svc, "commit", "-m", "TASK-81 svc")

        res = manage_worktree.merge_wave(
            task_ids=["TASK-80", "TASK-81"],
            project_root=str(proj),
            local_merge=True,
        )
        self.assertTrue(res["passed"], f"merge_wave failed: {res}")
        self.assertTrue((sdk_repo / "src" / "wave_sdk.rs").is_file())
        self.assertTrue((svc_repo / "src" / "wave_svc.rs").is_file())
        self.assertEqual(_git(sdk_origin, "rev-parse", "refs/heads/master").stdout.strip(), sdk_sha_before)
        self.assertEqual(_git(svc_origin, "rev-parse", "refs/heads/master").stdout.strip(), svc_sha_before)
        self.assertNotEqual(_git(sdk_repo, "rev-parse", "refs/heads/master").stdout.strip(), sdk_sha_before)
        self.assertNotEqual(_git(svc_repo, "rev-parse", "refs/heads/master").stdout.strip(), svc_sha_before)

    def test_verify_pre_archival_gate_skip_push_bypasses_unreachable_origin(self):
        repo = self.tmp / "unreachable_origin_repo"
        _init_repo(repo, {"README.md": "# init\n"}, branch="master")
        missing_remote = self.tmp / "does_not_exist_origin.git"
        _git(repo, "remote", "add", "origin", str(missing_remote))
        _git(repo, "checkout", "-b", "feat/TASK-82")
        (repo / "feature.txt").write_text("ok\n", encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-m", "feat 82")
        _git(repo, "checkout", "master")
        _git(repo, "merge", "--no-ff", "-m", "merge 82", "feat/TASK-82")

        ok_push, msg_push = manage_worktree.verify_pre_archival_gate(
            "feat/TASK-82",
            force=False,
            repo_dir=str(repo),
            skip_push=False,
        )
        self.assertFalse(ok_push)
        self.assertEqual(msg_push, "Failed to push target_branch to remote origin")

        ok_skip, msg_skip = manage_worktree.verify_pre_archival_gate(
            "feat/TASK-82",
            force=False,
            repo_dir=str(repo),
            skip_push=True,
        )
        self.assertTrue(ok_skip, msg_skip)

    def test_merge_wave_detects_base_branch_drift_warning_and_conflict_preflight(self):
        proj, sdk_repo, svc_repo = self._setup_polyrepo(with_cargo=False)
        wt_sdk = self._prepare_lite_task(proj, sdk_repo, "TASK-90", "feat/TASK-90_sdk", "src/wave_ok.rs", "pub fn ok() {}\n")
        _git(wt_sdk, "add", "-A")
        _git(wt_sdk, "commit", "-m", "TASK-90 sdk")

        # (a) Non-conflicting advance on master -> merge_wave succeeds with base_branch_warnings
        (sdk_repo / "src" / "unrelated.rs").write_text("pub fn u() {}\n", encoding="utf-8")
        _git(sdk_repo, "add", "src/unrelated.rs")
        _git(sdk_repo, "commit", "-m", "advance master non-conflicting")

        ok_res = manage_worktree.merge_wave(
            task_ids=["TASK-90"],
            project_root=str(proj),
            local_merge=True,
        )
        self.assertTrue(ok_res["passed"], ok_res)
        self.assertTrue(any("behind 'master'" in w for w in (ok_res.get("base_branch_warnings") or [])))

        # (b) Conflicting advance on master -> merge_wave blocks at Phase A without mutating svc_repo
        wt_sdk2 = self._prepare_lite_task(proj, sdk_repo, "TASK-91", "feat/TASK-91_sdk", "src/lib.rs", "pub fn v() -> u32 { 2 }\n")
        wt_svc = self._prepare_lite_task(proj, svc_repo, "TASK-92", "feat/TASK-92_svc", "src/svc_new.rs", "pub fn s() {}\n")
        _git(wt_sdk2, "add", "-A")
        _git(wt_sdk2, "commit", "-m", "TASK-91 edit lib.rs")
        _git(wt_svc, "add", "-A")
        _git(wt_svc, "commit", "-m", "TASK-92 add svc_new.rs")

        (sdk_repo / "src" / "lib.rs").write_text("pub fn v() -> u32 { 99 }\n", encoding="utf-8")
        _git(sdk_repo, "add", "src/lib.rs")
        _git(sdk_repo, "commit", "-m", "conflicting master edit")

        blk = manage_worktree.merge_wave(
            task_ids=["TASK-92", "TASK-91"],
            project_root=str(proj),
            local_merge=True,
        )
        self.assertFalse(blk["passed"], blk)
        self.assertEqual(blk["status"], "blocked")
        self.assertTrue(any("merge conflict with 'master'" in e for e in (blk.get("preflight_errors") or [])))
        self.assertTrue(any("behind 'master'" in w for w in (blk.get("base_branch_warnings") or [])))
        # Neither repo in the wave may be mutated
        self.assertFalse((svc_repo / "src" / "svc_new.rs").exists())
        self.assertIn("99", (sdk_repo / "src" / "lib.rs").read_text(encoding="utf-8"))

        # (c) Offline remote-tracking ref ahead of un-fast-forwarded local master -> detected without fetch
        from ngpowers.sdlc.worktree_merge import check_branch_behind_target
        _git(sdk_repo, "checkout", "-b", "tmp_remote_adv")
        (sdk_repo / "src" / "remote_only.rs").write_text("pub fn r() {}\n", encoding="utf-8")
        _git(sdk_repo, "add", "src/remote_only.rs")
        _git(sdk_repo, "commit", "-m", "remote advance")
        remote_sha = _git(sdk_repo, "rev-parse", "HEAD").stdout.strip()
        _git(sdk_repo, "checkout", "master")
        _git(sdk_repo, "update-ref", "refs/remotes/origin/master", remote_sha)
        _git(sdk_repo, "branch", "-D", "tmp_remote_adv")
        self.assertGreaterEqual(check_branch_behind_target(str(sdk_repo), "feat/TASK-91_sdk", "master"), 1)
        self.assertEqual(check_branch_behind_target(str(sdk_repo), "master", "master"), 0)
        # Local master is still behind cached origin/master; merge_wave should warn against origin/master
        wt_svc_only = self._prepare_lite_task(proj, sdk_repo, "TASK-93", "feat/TASK-93_sdk", "src/task93.rs", "pub fn t93() {}\n")
        _git(wt_svc_only, "add", "-A")
        _git(wt_svc_only, "commit", "-m", "TASK-93 commit")
        res_rem = manage_worktree.merge_wave(task_ids=["TASK-93"], project_root=str(proj), local_merge=True)
        self.assertTrue(res_rem["passed"], res_rem)
        self.assertTrue(any("origin/master" in w for w in (res_rem.get("base_branch_warnings") or [])))


if __name__ == "__main__":
    unittest.main()

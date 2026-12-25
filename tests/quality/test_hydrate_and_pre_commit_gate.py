#!/usr/bin/env python3
"""Regression tests for hydrate_state.py worktree isolation and pre_commit_gate.py task resolution."""

import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from ngpowers.sdlc import hydrate_state
from ngpowers.quality import pre_commit_gate
from ngpowers.core import state_db


def _git(repo_dir: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo_dir),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _init_git_repo(repo_dir: Path, branch: str = "main", files: dict | None = None) -> None:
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


def _write_task_docs(base_dir: Path, folder_name: str, with_checkboxes: bool = True, checked: int = 0) -> None:
    task_dir = base_dir / "docs" / "active" / folder_name
    task_dir.mkdir(parents=True, exist_ok=True)
    (task_dir / "purpose.md").write_text("# Purpose\nValidate feature scope.\n", encoding="utf-8")
    (task_dir / "prd.md").write_text("# PRD\nRequirements.\n", encoding="utf-8")
    if with_checkboxes:
        lines = ["# Task Plan", "## Phase 3"]
        for idx in range(1, 3):
            mark = "x" if idx <= checked else " "
            lines.append(f"- [{mark}] Step {idx}")
        (task_dir / "task.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


class TestHydrateAndPreCommitGateRegressions(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="ngp_hydrate_gate_"))
        self.ng_home = self.tmp_dir / "ng_home"
        self.ng_home.mkdir(parents=True, exist_ok=True)
        self._old_home = os.environ.get("NGPOWERS_HOME")
        os.environ["NGPOWERS_HOME"] = str(self.ng_home)

    def tearDown(self):
        if self._old_home is None:
            os.environ.pop("NGPOWERS_HOME", None)
        else:
            os.environ["NGPOWERS_HOME"] = self._old_home
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _run_hydrate(self, project_root: Path | None, cwd: Path) -> None:
        prev_cwd = os.getcwd()
        prev_proj = os.environ.get("PROJECT_ROOT")
        prev_fw = os.environ.get("FRAMEWORK_ROOT")
        try:
            os.environ["FRAMEWORK_ROOT"] = str(ROOT)
            if project_root is not None:
                os.environ["PROJECT_ROOT"] = str(project_root)
            else:
                os.environ.pop("PROJECT_ROOT", None)
            os.chdir(str(cwd))
            hydrate_state.hydrate_state()
        finally:
            os.chdir(prev_cwd)
            if prev_proj is None:
                os.environ.pop("PROJECT_ROOT", None)
            else:
                os.environ["PROJECT_ROOT"] = prev_proj
            if prev_fw is None:
                os.environ.pop("FRAMEWORK_ROOT", None)
            else:
                os.environ["FRAMEWORK_ROOT"] = prev_fw

    def _run_pre_commit_gate(self, repo_dir: Path) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items() if k != "PROJECT_ROOT"}
        env["FRAMEWORK_ROOT"] = str(ROOT)
        env["PYTHONUTF8"] = "1"
        return subprocess.run(
            [sys.executable, "-m", "ngpowers.quality.pre_commit_gate"],
            cwd=str(repo_dir),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

    def test_hydrate_state_preserves_other_tasks_and_phase_in_worktree(self):
        repo = self.tmp_dir / "demo_repo"
        _init_git_repo(
            repo,
            branch="main",
            files={
                ".ngpowers/config.yml": "version: '2.0'\ngit:\n  target_branch: main\n",
                "README.md": "# Demo Repo\n",
            },
        )
        _write_task_docs(repo, "TASK-13", with_checkboxes=True, checked=1)
        _write_task_docs(repo, "TASK-14", with_checkboxes=True, checked=0)
        _write_task_docs(repo, "TASK-15", with_checkboxes=True, checked=2)
        _write_task_docs(repo, "TASK-20_bt_simd_fp32_gpu", with_checkboxes=True, checked=0)
        self.assertEqual(_git(repo, "add", "docs").returncode, 0)
        self.assertEqual(_git(repo, "commit", "--no-verify", "-m", "add specs").returncode, 0)

        db_path = str(repo / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_path)
        db.init_task("TASK-13", "feat/TASK-13_pci")
        db.update_task_state("TASK-13", phase=4, status="verify_done")
        db.init_task("TASK-15", "feat/TASK-15_done")
        db.update_task_state("TASK-15", phase=4, status="completed")
        db.init_task("TASK-20", "main")
        db.update_phase("TASK-20", 3)
        db.close()

        # Spawn isolated git worktree on feat/TASK-20_bt_simd_fp32_gpu
        wt_dir = repo / ".ngpowers" / "workspaces" / "feat" / "TASK-20_bt_simd_fp32_gpu"
        wt_res = _git(repo, "worktree", "add", "-b", "feat/TASK-20_bt_simd_fp32_gpu", str(wt_dir))
        self.assertEqual(wt_res.returncode, 0, wt_res.stderr)

        self._run_hydrate(wt_dir, wt_dir)

        conn = sqlite3.connect(db_path)
        rows = {
            r[0]: r[1:]
            for r in conn.execute(
                "SELECT task_id, branch_name, current_phase, status, completed_tasks, total_tasks FROM tasks;"
            ).fetchall()
        }
        conn.close()

        # Other existing active/completed tasks must keep their own branches and phases
        self.assertEqual(rows["TASK-13"][0], "feat/TASK-13_pci")
        self.assertEqual(rows["TASK-13"][1], 4)
        self.assertEqual(rows["TASK-13"][2], "verify_done")
        self.assertEqual(rows["TASK-15"][0], "feat/TASK-15_done")
        self.assertEqual(rows["TASK-15"][1], 4)
        self.assertEqual(rows["TASK-15"][2], "completed")

        # New unrelated task in docs/active must NOT inherit the worktree feature branch
        self.assertEqual(rows["TASK-14"][0], "")
        self.assertEqual(rows["TASK-14"][1], 2)
        self.assertEqual(rows["TASK-14"][2], "plan_done")

        # Matching task gets the worktree feature branch and keeps manually promoted phase 3
        self.assertEqual(rows["TASK-20"][0], "feat/TASK-20_bt_simd_fp32_gpu")
        self.assertEqual(rows["TASK-20"][1], 3)
        self.assertEqual(rows["TASK-20"][2], "active")
        self.assertEqual(rows["TASK-20"][3], 0)
        self.assertEqual(rows["TASK-20"][4], 2)

        # Hydrating from main branch afterwards must NOT clobber TASK-20's feature branch or phase
        self._run_hydrate(repo, repo)
        db_check = state_db.StateDB(db_path)
        st_20 = db_check.get_task_status("TASK-20")
        self.assertEqual(st_20["branch_name"], "feat/TASK-20_bt_simd_fp32_gpu")
        self.assertEqual(st_20["current_phase"], 3)
        db_check.close()

        # Advancing task.md checkboxes in worktree advances status to in_coding, then verify_done
        _write_task_docs(wt_dir, "TASK-20_bt_simd_fp32_gpu", with_checkboxes=True, checked=1)
        self._run_hydrate(wt_dir, wt_dir)
        st_20_coding = state_db.StateDB(db_path).get_task_status("TASK-20")
        self.assertEqual(st_20_coding["current_phase"], 3)
        self.assertEqual(st_20_coding["status"], "in_coding")

        _write_task_docs(wt_dir, "TASK-20_bt_simd_fp32_gpu", with_checkboxes=True, checked=2)
        self._run_hydrate(wt_dir, wt_dir)
        st_20_done = state_db.StateDB(db_path).get_task_status("TASK-20")
        self.assertEqual(st_20_done["current_phase"], 4)
        self.assertEqual(st_20_done["status"], "verify_done")

    def test_hydrate_state_resolves_worktree_branch_when_ngpowers_not_tracked(self):
        repo = self.tmp_dir / "untracked_ngp_repo"
        _init_git_repo(repo, branch="main", files={"README.md": "# Repo\n"})
        _write_task_docs(repo, "TASK-13", with_checkboxes=True, checked=1)
        _write_task_docs(repo, "TASK-20", with_checkboxes=True, checked=0)
        self.assertEqual(_git(repo, "add", "docs").returncode, 0)
        self.assertEqual(_git(repo, "commit", "--no-verify", "-m", "add docs").returncode, 0)

        # Keep .ngpowers untracked in git so the worktree has no .ngpowers directory
        (repo / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (repo / ".ngpowers" / "config.yml").write_text("version: '2.0'\ngit:\n  target_branch: main\n", encoding="utf-8")
        db_path = str(repo / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_path)
        db.init_task("TASK-13", "feat/TASK-13_other")
        db.init_task("TASK-20", "main")
        db.update_phase("TASK-20", 3)
        db.close()

        wt_dir = repo / ".ngpowers" / "workspaces" / "feat" / "TASK-20_bt_simd_fp32_gpu"
        self.assertEqual(_git(repo, "worktree", "add", "-b", "feat/TASK-20_bt_simd_fp32_gpu", str(wt_dir)).returncode, 0)

        self._run_hydrate(None, wt_dir)

        db_check = state_db.StateDB(db_path)
        self.assertEqual(db_check.get_task_branch("TASK-13"), "feat/TASK-13_other")
        self.assertEqual(db_check.get_task_branch("TASK-20"), "feat/TASK-20_bt_simd_fp32_gpu")
        self.assertEqual(db_check.get_task_status("TASK-20")["current_phase"], 3)
        db_check.close()

    def test_pre_commit_gate_prioritizes_task_id_from_branch_over_branch_collision(self):
        repo = self.tmp_dir / "gate_collision_repo"
        _init_git_repo(
            repo,
            branch="feat/TASK-20_bt_simd_fp32_gpu",
            files={
                ".ngpowers/config.yml": "version: '2.0'\ngovernance:\n  fail_mode: closed\ngit:\n  target_branch: main\n",
                "src/simd.py": "def compute(x):\n    return x * 2\n",
            },
        )
        db_path = str(repo / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_path)
        # Insert TASK-13 first with polluted branch_name + open vulnerability (simulating legacy collision)
        db.init_task("TASK-13", "feat/TASK-20_bt_simd_fp32_gpu")
        db.add_vulnerability("TASK-13", "high", "src/legacy.py", 10, "False positive PAN finding")
        db.init_task("TASK-20", "feat/TASK-20_bt_simd_fp32_gpu")
        db.update_phase("TASK-20", 3)
        db.close()

        (repo / "src" / "simd.py").write_text("def compute(x):\n    return x * 4\n", encoding="utf-8")
        self.assertEqual(_git(repo, "add", "src/simd.py").returncode, 0)

        # Must resolve TASK-20 by branch task ID and pass despite TASK-13's polluted branch_name
        res_ok = self._run_pre_commit_gate(repo)
        self.assertEqual(res_ok.returncode, 0, f"stderr={res_ok.stderr}\nstdout={res_ok.stdout}")

        # Even if TASK-20 is absent from tasks table, TASK-13 must NOT hijack feat/TASK-20_...
        db = state_db.StateDB(db_path)
        db.run_query("DELETE FROM tasks WHERE task_id = 'TASK-20';", commit=True)
        db.close()
        res_missing = self._run_pre_commit_gate(repo)
        self.assertEqual(res_missing.returncode, 0, f"stderr={res_missing.stderr}\nstdout={res_missing.stdout}")

        # When TASK-20 itself has an open defect, gate must still block with TASK-20
        db = state_db.StateDB(db_path)
        db.init_task("TASK-20", "")
        db.add_defect("TASK-20", "src/simd.py", 2, "SIMD overflow defect")
        db.close()
        res_blocked = self._run_pre_commit_gate(repo)
        self.assertNotEqual(res_blocked.returncode, 0)
        self.assertIn("TASK-20", res_blocked.stderr)
        self.assertIn("SIMD overflow defect", res_blocked.stderr)

    def test_extract_task_id_and_resolve_task_for_branch_fallback(self):
        self.assertEqual(state_db.extract_task_id_from_branch("feat/TASK-20_bt_simd_fp32_gpu"), "TASK-20")
        self.assertEqual(state_db.extract_task_id_from_branch("feat/utf-8_TASK-20"), "TASK-20")
        self.assertEqual(state_db.extract_task_id_from_branch("feat/task-88"), "TASK-88")
        self.assertIsNone(state_db.extract_task_id_from_branch("main"))
        self.assertIsNone(state_db.extract_task_id_from_branch("master"))
        self.assertIsNone(state_db.extract_task_id_from_branch("HEAD"))
        self.assertIsNone(state_db.extract_task_id_from_branch("feat/add-metrics"))

        db_path = str(self.tmp_dir / "resolve_unit.db")
        db = state_db.StateDB(db_path)
        db.init_task("TASK-13", "feat/TASK-20_bt_simd_fp32_gpu")
        db.update_task_state("TASK-13", phase=4, status="active")
        db.init_task("TASK-20", "main")
        db.update_task_state("TASK-20", phase=3, status="active")
        # Branch without task_id: completed older task + active newer task sharing branch_name
        db.init_task("OLD-METRICS", "feat/add-metrics")
        db.update_task_state("OLD-METRICS", phase=4, status="completed")
        db.init_task("NEW-METRICS", "feat/add-metrics")
        db.update_task_state("NEW-METRICS", phase=2, status="active")
        db.close()

        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        self.assertEqual(pre_commit_gate.resolve_task_for_branch(cur, "feat/TASK-20_bt_simd_fp32_gpu"), ("TASK-20", 3))
        self.assertIsNone(pre_commit_gate.resolve_task_for_branch(cur, "feat/TASK-999_unregistered"))
        self.assertEqual(pre_commit_gate.resolve_task_for_branch(cur, "feat/add-metrics"), ("NEW-METRICS", 2))
        conn.close()

    def test_pre_commit_gate_allows_rust_negative_security_tests_and_blocks_prod_findings(self):
        repo = self.tmp_dir / "rust_sec_gate_repo"
        _init_git_repo(
            repo,
            branch="feat/TASK-149_rbac_tests",
            files={
                ".ngpowers/config.yml": "version: '2.0'\ngovernance:\n  fail_mode: closed\ngit:\n  target_branch: main\n",
                "Cargo.toml": "[workspace]\nmembers = [\"crates/auth-lab\"]\n",
            },
        )

        crate_src = repo / "crates" / "auth-lab" / "src"
        crate_src.mkdir(parents=True, exist_ok=True)

        # 1. Dedicated Rust test modules (*_tests.rs, *_test.rs, tests.rs) with [SCN-SEC-01] negative JWT test
        (crate_src / "queue_rbac_tests.rs").write_text(
            "#[cfg(test)]\n"
            "mod queue_rbac_tests {\n"
            "    // [SCN-SEC-01] Negative security test verifying alg: \"none\" yields 401 Unauthorized\n"
            "    #[test]\n"
            "    fn rejects_alg_none_jwt() {\n"
            '        let header = serde_json::json!({"alg": "none", "typ": "JWT"});\n'
            '        let jwt_secret = "test_only_signing_key_12345";\n'
            "        assert_eq!(header[\"alg\"], \"none\");\n"
            "        assert!(!jwt_secret.is_empty());\n"
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        (crate_src / "queue_rbac_test.rs").write_text(
            '#[test]\nfn rejects_none() { let h = r#"{"alg": "none"}"#; assert!(!h.is_empty()); }\n',
            encoding="utf-8",
        )
        (crate_src / "tests.rs").write_text(
            '#[test]\nfn module_tests_reject_none() { let h = r#"{"alg": "none"}"#; assert!(!h.is_empty()); }\n',
            encoding="utf-8",
        )
        # 2. Production module with inline #[cfg(test)] negative security test
        (crate_src / "rbac.rs").write_text(
            "pub fn authorize_alg(alg: &str) -> bool {\n"
            '    alg == "HS256"\n'
            "}\n\n"
            "#[cfg(test)]\n"
            "mod tests {\n"
            "    use super::*;\n\n"
            "    #[test]\n"
            "    fn rejects_alg_none() {\n"
            '        let bad = r#"{"alg": "none"}"#;\n'
            "        assert!(!bad.is_empty());\n"
            '        assert!(!authorize_alg("none"));\n'
            "    }\n"
            "}\n",
            encoding="utf-8",
        )

        self.assertEqual(_git(repo, "add", "crates").returncode, 0)
        res_ok = self._run_pre_commit_gate(repo)
        self.assertEqual(res_ok.returncode, 0, f"stderr={res_ok.stderr}\nstdout={res_ok.stdout}")

        # 3. Staging an actual production vulnerability in rbac.rs must still block the commit
        (crate_src / "rbac.rs").write_text(
            "pub fn unsafe_default_header() -> &'static str {\n"
            '    r#"{"alg": "none"}"#\n'
            "}\n",
            encoding="utf-8",
        )
        self.assertEqual(_git(repo, "add", "crates/auth-lab/src/rbac.rs").returncode, 0)
        res_blocked = self._run_pre_commit_gate(repo)
        self.assertNotEqual(res_blocked.returncode, 0)
        self.assertIn("CISO-A07-002", res_blocked.stderr)
        self.assertIn("crates/auth-lab/src/rbac.rs", res_blocked.stderr)

    def test_hydrate_cli_help_does_not_create_db_and_accepts_git_hook_args(self):
        empty_proj = self.tmp_dir / "hydrate_help_empty"
        empty_proj.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env["FRAMEWORK_ROOT"] = str(ROOT)
        env["PYTHONPATH"] = str(ROOT)
        env["PROJECT_ROOT"] = str(empty_proj)

        for cmd_name in ("hydrate", "hydrate-state"):
            cp = subprocess.run(
                [sys.executable, "-m", "ngpowers", cmd_name, "--help"],
                cwd=str(empty_proj),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            self.assertEqual(cp.returncode, 0, f"{cmd_name} --help stderr={cp.stderr}")
            self.assertIn("usage: ngpowers hydrate", cp.stdout.lower())
            self.assertFalse((empty_proj / ".ngpowers" / "state.db").exists())

        # Git post-checkout / post-merge hooks invoke hydrate-state with positional args
        hook_repo = self.tmp_dir / "hydrate_hook_args_repo"
        _init_git_repo(hook_repo, branch="main", files={"README.md": "# Hook test\n"})
        old_cwd = os.getcwd()
        old_proj = os.environ.get("PROJECT_ROOT")
        try:
            os.chdir(hook_repo)
            os.environ["PROJECT_ROOT"] = str(hook_repo)
            rc = hydrate_state.main(["0000000", "1111111", "1"])
        finally:
            os.chdir(old_cwd)
            if old_proj is None:
                os.environ.pop("PROJECT_ROOT", None)
            else:
                os.environ["PROJECT_ROOT"] = old_proj
        self.assertEqual(rc, 0)
        self.assertTrue((hook_repo / ".ngpowers" / "state.db").is_file())

    def test_pre_commit_gate_ru_in_progress_header_and_help_usage(self):
        task_md = self.tmp_dir / "ru_task.md"
        task_md.write_text(
            "# Чек-лист задач\n\n"
            "- `[/]` Фаза 0: Бизнес-цели\n"
            "    - `[x]` Составить purpose.md\n"
            "- `[/]` Фаза 1: Архитектура\n"
            "    - `[x]` Составить prd.md\n"
            "- `[ ]` Фаза 2: План\n",
            encoding="utf-8",
        )
        ok, uncompleted = pre_commit_gate.check_task_list(str(task_md), max_phase=1)
        self.assertTrue(ok, f"RU in-progress phase headers should be skipped: {uncompleted}")

        env = os.environ.copy()
        env["FRAMEWORK_ROOT"] = str(ROOT)
        env["PYTHONPATH"] = str(ROOT)
        cp = subprocess.run(
            [sys.executable, "-m", "ngpowers", "pre-commit-gate", "--help"],
            cwd=str(self.tmp_dir),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertIn("usage: ngpowers pre-commit-gate", cp.stdout.lower())


if __name__ == "__main__":
    unittest.main()

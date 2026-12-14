#!/usr/bin/env python3
"""
Unit tests for ngpowers-run Pre-Flight Reality Check & Epic/Wave Parallel Planner.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "skills" / "ngpowers-run" / "scripts"))

import preflight_run
import state_db


def _git(cwd: Path, *args: str, env_extra: dict | None = None) -> None:
    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=20,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git {args} failed in {cwd}: {proc.stderr or proc.stdout}")


def _init_git_repo(repo_dir: Path, initial_files: dict[str, str]) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    _git(repo_dir, "init")
    _git(repo_dir, "config", "user.name", "NGPowers Test")
    _git(repo_dir, "config", "user.email", "test@ngpowers.local")
    for rel, text in initial_files.items():
        fpath = repo_dir / rel
        fpath.parent.mkdir(parents=True, exist_ok=True)
        fpath.write_text(text, encoding="utf-8")
    _git(repo_dir, "add", ".")
    _git(
        repo_dir,
        "commit",
        "-m",
        "init",
        env_extra={
            "GIT_AUTHOR_DATE": "2026-01-01T10:00:00Z",
            "GIT_COMMITTER_DATE": "2026-01-01T10:00:00Z",
        },
    )


class TestRunPreflightAndWaves(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_preflight_"))
        (self.tmp / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (self.tmp / "docs" / "active").mkdir(parents=True, exist_ok=True)
        (self.tmp / "docs" / "archive").mkdir(parents=True, exist_ok=True)

        # Initialize workspace git repo (holds docs/epics) + 3 polyrepo component git repos
        _init_git_repo(
            self.tmp,
            {
                ".ngpowers/config.yml": (
                    "version: '2.0'\n"
                    "project:\n  name: poly-test\n  type: polyrepo\n  primary_language: python\n"
                    "components:\n"
                    "  sdk:\n    path: sdk\n"
                    "  svc-a:\n    path: svc-a\n"
                    "  svc-b:\n    path: svc-b\n"
                    "circuit_breaker:\n  max_parallel_dev_subagents: 3\n"
                ),
            },
        )
        _init_git_repo(self.tmp / "sdk", {"lib.py": "def core():\n    return 1\n"})
        _init_git_repo(self.tmp / "svc-a", {"app.py": "def run_a():\n    return 1\n", "other.py": "x = 1\n"})
        _init_git_repo(self.tmp / "svc-b", {"worker.py": "def run_b():\n    return 1\n"})

        self.epic_dir = self.tmp / "docs" / "epics" / "EP-10_poly_wave"
        tasks_dir = self.epic_dir / "tasks"
        tasks_dir.mkdir(parents=True, exist_ok=True)

        (self.epic_dir / "epic_decomposition.md").write_text(
            "# Epic EP-10\n\n"
            "| ID | Волна | Зависимости | Режим / Роль | Репозиторий / Скоуп | Тип | Размер |\n"
            "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |\n"
            "| **`TASK-1`** | `Wave 0` | `Нет` | `[Sequential]` | `sdk` | Backend | M |\n"
            "| **`TASK-2`** | `Wave 1` | `TASK-1` | `[Parallel Subagent]` | `svc-a` | Backend | S |\n"
            "| **`TASK-3`** | `Wave 1` | `TASK-1` | `[Parallel Subagent]` | `svc-b` | Backend | S |\n"
            "| **`TASK-4`** | `Wave 1` | `TASK-1` | `[Parallel Subagent]` | `svc-a` | Backend | S |\n",
            encoding="utf-8",
        )

        (tasks_dir / "TASK-1_sdk_contract.md").write_text(
            "# TASK-1 — SDK contract\n\n"
            "* **Волна и Зависимости:** `Wave 0` | **Depends On:** `Нет` | **Режим:** `[Sequential]`\n"
            "* **Стек и Тип задачи:** `Python` (`sdk`)\n\n"
            "## Delta Specs\n"
            "- Modify [lib.py](file:///sdk/lib.py)\n",
            encoding="utf-8",
        )
        (tasks_dir / "TASK-2_svc_a_handler.md").write_text(
            "# TASK-2 — Svc A handler\n\n"
            "* **Волна и Зависимости:** `Wave 1` | **Depends On:** `TASK-1` | **Режим:** `[Parallel Subagent]`\n"
            "* **Стек и Тип задачи:** `Python` (`svc-a`)\n\n"
            "## Delta Specs\n"
            "- Modify [app.py](file:///svc-a/app.py)\n"
            "- [NEW] `svc-a/new_handler.py` (новый файл)\n",
            encoding="utf-8",
        )
        (tasks_dir / "TASK-3_svc_b_worker.md").write_text(
            "# TASK-3 — Svc B worker\n\n"
            "* **Волна и Зависимости:** `Wave 1` | **Depends On:** `TASK-1` | **Режим:** `[Parallel Subagent]`\n"
            "* **Стек и Тип задачи:** `Python` (`svc-b`)\n\n"
            "## Delta Specs\n"
            "- Modify [worker.py](file:///svc-b/worker.py)\n",
            encoding="utf-8",
        )
        (tasks_dir / "TASK-4_svc_a_other.md").write_text(
            "# TASK-4 — Svc A secondary feature\n\n"
            "* **Волна и Зависимости:** `Wave 1` | **Depends On:** `TASK-1` | **Режим:** `[Parallel Subagent]`\n"
            "* **Стек и Тип задачи:** `Python` (`svc-a`)\n\n"
            "## Delta Specs\n"
            "- Modify [other.py](file:///svc-a/other.py)\n",
            encoding="utf-8",
        )

        # Backdate spec files & epic commit so tests run fast and deterministically
        _git(self.tmp, "add", "docs")
        _git(
            self.tmp,
            "commit",
            "-m",
            "docs: add EP-10 specs",
            env_extra={
                "GIT_AUTHOR_DATE": "2026-02-01T10:00:00Z",
                "GIT_COMMITTER_DATE": "2026-02-01T10:00:00Z",
            },
        )
        spec_ts = 1769940000  # 2026-02-01T10:00:00Z
        for md in tasks_dir.glob("*.md"):
            os.utime(md, (spec_ts, spec_ts))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_case_a_pending_wave0_selected_first_and_readonly_db(self):
        res = preflight_run.plan_epic_wave(str(self.epic_dir), project_root=str(self.tmp))
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["selected_wave"], 0)
        self.assertEqual(res["overall_preflight_status"], "ready")
        self.assertEqual(res["parallel_batches"][0]["task_ids"], ["TASK-1"])
        # Strictly read-only: must not create state.db when none exists
        self.assertFalse((self.tmp / ".ngpowers" / "state.db").exists())

    def test_case_b_completed_wave0_batches_disjoint_and_serializes_same_component(self):
        db_path = self.tmp / ".ngpowers" / "state.db"
        db = state_db.StateDB(str(db_path))
        db.init_task("TASK-1", "feat/task-1", track="epic_slice")
        db.update_task_state("TASK-1", status="completed")
        db.close()

        res = preflight_run.plan_epic_wave(str(self.epic_dir), project_root=str(self.tmp))
        self.assertEqual(res["selected_wave"], 1)
        self.assertEqual(res["overall_preflight_status"], "ready")
        batches = res["parallel_batches"]
        self.assertEqual(len(batches), 2)
        # Batch 1 runs svc-a (TASK-2) and svc-b (TASK-3) in parallel
        self.assertEqual(batches[0]["task_ids"], ["TASK-2", "TASK-3"])
        self.assertIn("ngpowers worktree merge-wave --tasks TASK-2,TASK-3", batches[0]["recommended_commands"][-1])
        # Batch 2 serializes TASK-4 because it overlaps component svc-a with TASK-2
        self.assertEqual(batches[1]["task_ids"], ["TASK-4"])
        task4_meta = next(t for t in res["tasks"] if t["task_id"] == "TASK-4")
        conflict_ids = [c["task_id"] for c in task4_meta["conflicts_with"]]
        self.assertIn("TASK-2", conflict_ids)

    def test_case_c_lockstep_link_suggested_when_dep_has_active_worktree(self):
        db_path = self.tmp / ".ngpowers" / "state.db"
        db = state_db.StateDB(str(db_path))
        db.init_task("TASK-1", "feat/task-1", track="epic_slice")
        db.register_task_worktree(
            task_id="TASK-1",
            repo_dir=str(self.tmp / "sdk"),
            branch_name="feat/task-1",
            worktree_path=str(self.tmp / ".ngpowers" / "workspaces" / "feat_task-1"),
            component="sdk",
        )
        db.close()

        res = preflight_run.plan_epic_wave(str(self.epic_dir), project_root=str(self.tmp), wave_arg=1)
        self.assertEqual(res["selected_wave"], 1)
        self.assertEqual(res["overall_preflight_status"], "ready")
        task2 = next(t for t in res["tasks"] if t["task_id"] == "TASK-2")
        self.assertEqual(task2["unmet_deps"], [])
        self.assertEqual(task2["lockstep_links"][0]["flag"], "--link-task sdk=TASK-1")

    def test_case_d_circuit_breaker_caps_parallel_batch_size(self):
        cfg_file = self.tmp / ".ngpowers" / "config.yml"
        cfg_file.write_text(
            cfg_file.read_text(encoding="utf-8").replace(
                "max_parallel_dev_subagents: 3", "max_parallel_dev_subagents: 1"
            ),
            encoding="utf-8",
        )
        db = state_db.StateDB(str(self.tmp / ".ngpowers" / "state.db"))
        db.init_task("TASK-1", "feat/task-1", track="epic_slice")
        db.update_task_state("TASK-1", status="completed")
        db.close()

        res = preflight_run.plan_epic_wave(str(self.epic_dir), project_root=str(self.tmp))
        self.assertEqual(res["max_parallel_dev_subagents"], 1)
        self.assertEqual([b["task_ids"] for b in res["parallel_batches"]], [["TASK-2"], ["TASK-3"], ["TASK-4"]])

    def test_case_e_clean_spec_with_new_file_marker_does_not_false_positive(self):
        res = preflight_run.plan_single_task("TASK-2", project_root=str(self.tmp))
        self.assertEqual(res["status"], "ok")
        t = res["task"]
        # Dep TASK-1 is pending -> blocked_dependencies, NOT missing_files from [NEW] svc-a/new_handler.py
        self.assertEqual(t["missing_files"], [])
        self.assertIn("svc-a/new_handler.py", t["new_files"])
        self.assertEqual(t["touched_spec_files_commits"], [])

        # Complete TASK-1 and verify TASK-2 becomes ready cleanly
        db = state_db.StateDB(str(self.tmp / ".ngpowers" / "state.db"))
        db.init_task("TASK-1", "feat/task-1", track="epic_slice")
        db.update_task_state("TASK-1", status="completed")
        db.close()
        res_ready = preflight_run.plan_single_task("TASK-2", project_root=str(self.tmp))
        self.assertEqual(res_ready["overall_preflight_status"], "ready")

    def test_case_f_missing_referenced_file_triggers_needs_spec_sync(self):
        (self.tmp / "svc-a" / "app.py").unlink()
        res = preflight_run.plan_single_task("TASK-1", project_root=str(self.tmp))
        self.assertEqual(res["overall_preflight_status"], "ready")

        db = state_db.StateDB(str(self.tmp / ".ngpowers" / "state.db"))
        db.init_task("TASK-1", "feat/task-1", track="epic_slice")
        db.update_task_state("TASK-1", status="completed")
        db.close()
        res2 = preflight_run.plan_single_task("TASK-2", project_root=str(self.tmp))
        self.assertEqual(res2["overall_preflight_status"], "needs_spec_sync")
        self.assertIn("svc-a/app.py", res2["task"]["missing_files"])

    def test_case_g_post_spec_commit_touching_referenced_file_triggers_needs_spec_sync(self):
        db = state_db.StateDB(str(self.tmp / ".ngpowers" / "state.db"))
        db.init_task("TASK-1", "feat/task-1", track="epic_slice")
        db.update_task_state("TASK-1", status="completed")
        db.close()

        (self.tmp / "svc-a" / "app.py").write_text("def run_a():\n    return 42\n", encoding="utf-8")
        _git(self.tmp / "svc-a", "add", "app.py")
        _git(
            self.tmp / "svc-a",
            "commit",
            "-m",
            "refactor: rewrite run_a after spec was authored",
            env_extra={
                "GIT_AUTHOR_DATE": "2026-03-01T10:00:00Z",
                "GIT_COMMITTER_DATE": "2026-03-01T10:00:00Z",
            },
        )

        res = preflight_run.plan_single_task("TASK-2", project_root=str(self.tmp))
        self.assertEqual(res["overall_preflight_status"], "needs_spec_sync")
        commits = res["task"]["touched_spec_files_commits"]
        self.assertEqual(len(commits), 1)
        self.assertIn("rewrite run_a after spec was authored", commits[0]["subject"])

    def test_cli_dispatch_via_ngpowers_cli(self):
        proc = subprocess.run(
            [
                sys.executable,
                str(ROOT / "scripts" / "ngpowers_cli.py"),
                "run-preflight",
                "--epic",
                "EP-10",
                "--project-root",
                str(self.tmp),
                "--json",
            ],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["selected_wave"], 0)


if __name__ == "__main__":
    unittest.main()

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

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from ngpowers.sdlc import preflight_run
from ngpowers.core import state_db
from ngpowers.specs import validate_delta_compliance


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
            "| ID | Wave | Dependencies | Mode / Role | Repo / Scope | Type | Size |\n"
            "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |\n"
            "| **`TASK-1`** | `Wave 0` | `None` | `[Sequential]` | `sdk` | Backend | M |\n"
            "| **`TASK-2`** | `Wave 1` | `TASK-1` | `[Parallel Subagent]` | `svc-a` | Backend | S |\n"
            "| **`TASK-3`** | `Wave 1` | `TASK-1` | `[Parallel Subagent]` | `svc-b` | Backend | S |\n"
            "| **`TASK-4`** | `Wave 1` | `TASK-1` | `[Parallel Subagent]` | `svc-a` | Backend | S |\n",
            encoding="utf-8",
        )

        (tasks_dir / "TASK-1_sdk_contract.md").write_text(
            "# TASK-1 — SDK contract\n\n"
            "* **Wave & Dependencies:** `Wave 0` | **Depends On:** `None` | **Mode:** `[Sequential]`\n"
            "* **Stack & Type:** `Python` (`sdk`)\n\n"
            "## Delta Specs\n"
            "- Modify [lib.py](file:///sdk/lib.py)\n",
            encoding="utf-8",
        )
        (tasks_dir / "TASK-2_svc_a_handler.md").write_text(
            "# TASK-2 — Svc A handler\n\n"
            "* **Wave & Dependencies:** `Wave 1` | **Depends On:** `TASK-1` | **Mode:** `[Parallel Subagent]`\n"
            "* **Stack & Type:** `Python` (`svc-a`)\n\n"
            "## Delta Specs\n"
            "- **[MODIFIED]** `[app.py](file:///svc-a/app.py)` — register handler\n"
            "- **[ADDED]** `svc-a/new_handler.py` — new handler\n",
            encoding="utf-8",
        )
        (tasks_dir / "TASK-3_svc_b_worker.md").write_text(
            "# TASK-3 — Svc B worker\n\n"
            "* **Wave & Dependencies:** `Wave 1` | **Depends On:** `TASK-1` | **Mode:** `[Parallel Subagent]`\n"
            "* **Stack & Type:** `Python` (`svc-b`)\n\n"
            "## Delta Specs\n"
            "- Modify [worker.py](file:///svc-b/worker.py)\n",
            encoding="utf-8",
        )
        (tasks_dir / "TASK-4_svc_a_other.md").write_text(
            "# TASK-4 — Svc A secondary feature\n\n"
            "* **Wave & Dependencies:** `Wave 1` | **Depends On:** `TASK-1` | **Mode:** `[Parallel Subagent]`\n"
            "* **Stack & Type:** `Python` (`svc-a`)\n\n"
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

    def test_case_b_completed_wave0_batches_disjoint_files_in_same_component_in_parallel(self):
        db_path = self.tmp / ".ngpowers" / "state.db"
        db = state_db.StateDB(str(db_path))
        db.init_task("TASK-1", "feat/task-1", track="epic_slice")
        db.update_task_state("TASK-1", status="completed")
        db.close()

        res = preflight_run.plan_epic_wave(str(self.epic_dir), project_root=str(self.tmp))
        self.assertEqual(res["selected_wave"], 1)
        self.assertEqual(res["overall_preflight_status"], "ready")
        batches = res["parallel_batches"]
        # Disjoint files in svc-a (TASK-2: app.py/new_handler.py, TASK-4: other.py) + svc-b (TASK-3) run in parallel
        self.assertEqual(len(batches), 1)
        self.assertEqual(batches[0]["task_ids"], ["TASK-2", "TASK-3", "TASK-4"])
        self.assertIn("ngpowers worktree merge-wave --tasks TASK-2,TASK-3,TASK-4", batches[0]["recommended_commands"][-1])
        task4_meta = next(t for t in res["tasks"] if t["task_id"] == "TASK-4")
        self.assertEqual(task4_meta["conflicts_with"], [])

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

    def test_case_e_clean_spec_with_added_marker_does_not_false_positive(self):
        res = preflight_run.plan_single_task("TASK-2", project_root=str(self.tmp))
        self.assertEqual(res["status"], "ok")
        t = res["task"]
        # Dep TASK-1 is pending -> blocked_dependencies, NOT missing_files from **[ADDED]** svc-a/new_handler.py
        self.assertEqual(t["missing_files"], [])
        self.assertIn("svc-a/new_handler.py", t["new_files"])
        self.assertNotIn("svc-a/new_handler.py", t["referenced_files"])
        self.assertEqual(t["touched_spec_files_commits"], [])

        # Complete TASK-1 and verify TASK-2 becomes ready cleanly
        db = state_db.StateDB(str(self.tmp / ".ngpowers" / "state.db"))
        db.init_task("TASK-1", "feat/task-1", track="epic_slice")
        db.update_task_state("TASK-1", status="completed")
        db.close()
        res_ready = preflight_run.plan_single_task("TASK-2", project_root=str(self.tmp))
        self.assertEqual(res_ready["overall_preflight_status"], "ready")

    def test_case_h_added_re_referenced_in_checklist_and_out_of_scope_stays_ready_and_passes_delta_gate(self):
        # Complete TASK-1 so TASK-2 is evaluated for file readiness
        db_path = self.tmp / ".ngpowers" / "state.db"
        db = state_db.StateDB(str(db_path))
        db.init_task("TASK-1", "feat/task-1", track="epic_slice")
        db.update_task_state("TASK-1", status="completed")

        task2_spec = self.epic_dir / "tasks" / "TASK-2_svc_a_handler.md"
        task2_spec.write_text(
            "# TASK-2 — Svc A handler\n\n"
            "* **Wave & Dependencies:** `Wave 1` | **Depends On:** `TASK-1` | **Mode:** `[Parallel Subagent]`\n"
            "* **Stack & Type:** `Python` (`svc-a`)\n\n"
            "## 2. Technical Design\n"
            "* Contract defined for `svc-a/new_handler.py` and `svc-a/sub_module.py`.\n\n"
            "### 3.1. IN-SCOPE: Allowed Files (`Delta Specs`)\n"
            "- **[ADDED]** `[svc-a/new_handler.py](file:///svc-a/new_handler.py)` — new handler\n"
            "- **[ADDED]** `svc-a/sub_module.py` — helper module\n"
            "- **[MODIFIED]** `[svc-a/app.py](file:///svc-a/app.py)` — route registration\n\n"
            "### 3.2. OUT-OF-SCOPE: Hard Prohibitions\n"
            "- **FORBIDDEN** to modify `svc-b/future_worker.py` (owned by sibling task).\n\n"
            "### 4.1. Implementation Plan\n"
            "- [ ] Implement logic in `svc-a/new_handler.py` and `svc-a/sub_module.py`\n"
            "- [ ] Update routing in `svc-a/app.py`\n"
            "- [ ] Add unit tests in `svc-a/test_new_handler.py`\n",
            encoding="utf-8",
        )

        res = preflight_run.plan_single_task("TASK-2", project_root=str(self.tmp))
        self.assertEqual(res["overall_preflight_status"], "ready", res)
        t = res["task"]
        self.assertEqual(t["missing_files"], [])
        self.assertEqual(t["referenced_files"], ["svc-a/app.py"])
        self.assertIn("svc-a/new_handler.py", t["new_files"])
        self.assertIn("svc-a/sub_module.py", t["new_files"])
        self.assertNotIn("svc-b/future_worker.py", t["referenced_files"])

        # Same subtask spec must also agree 1:1 with validate_delta_compliance (Scope Creep Gate)
        declared = validate_delta_compliance.parse_declared_files_from_prd(
            str(task2_spec), project_root=str(self.tmp)
        )
        self.assertEqual(declared, {"svc-a/new_handler.py", "svc-a/sub_module.py", "svc-a/app.py"})

        art_dir = self.tmp / "docs" / "active" / "TASK-2_svc_a_handler"
        art_dir.mkdir(parents=True, exist_ok=True)
        (art_dir / "task.md").write_text(
            "---\ntask_id: TASK-2\ntrack: epic_slice\nsource_spec: docs/epics/EP-10_poly_wave/tasks/TASK-2_svc_a_handler.md\n---\n",
            encoding="utf-8",
        )
        db.init_task("TASK-2", "feat/task-2", track="epic_slice", artifact_dir="docs/active/TASK-2_svc_a_handler")
        wt_svc_a = self.tmp / ".ngpowers" / "workspaces" / "TASK-2" / "svc-a"
        _git(self.tmp / "svc-a", "worktree", "add", "-b", "feat/task-2", str(wt_svc_a))
        (wt_svc_a / "new_handler.py").write_text("def handle():\n    return 200\n", encoding="utf-8")
        (wt_svc_a / "sub_module.py").write_text("VAL = 1\n", encoding="utf-8")
        (wt_svc_a / "app.py").write_text("def run_a():\n    return 2\n", encoding="utf-8")
        db.register_task_worktree(
            task_id="TASK-2",
            repo_dir="svc-a",
            branch_name="feat/task-2",
            worktree_path=str(wt_svc_a),
            component="svc-a",
        )
        db.close()

        dc_res = validate_delta_compliance.validate_delta_compliance(
            "TASK-2", project_root=str(self.tmp), db_path=str(db_path)
        )
        self.assertTrue(dc_res["passed"], dc_res)

    def test_case_i_legacy_new_tag_and_section_headers_stay_consistent_across_gates(self):
        db = state_db.StateDB(str(self.tmp / ".ngpowers" / "state.db"))
        db.init_task("TASK-1", "feat/task-1", track="epic_slice")
        db.update_task_state("TASK-1", status="completed")
        db.close()

        task2_spec = self.epic_dir / "tasks" / "TASK-2_svc_a_handler.md"
        task2_spec.write_text(
            "# TASK-2 — Svc A handler\n\n"
            "* **Wave & Dependencies:** `Wave 1` | **Depends On:** `TASK-1` | **Mode:** `[Parallel Subagent]`\n"
            "* **Stack & Type:** `Python` (`svc-a`)\n\n"
            "### [ADDED] New Modules\n"
            "- `svc-a/section_added.py`\n\n"
            "### Delta Specs\n"
            "- [NEW] `svc-a/legacy_new.py` — fallback alias\n"
            "- **[MODIFIED]** `svc-a/app.py` — hook\n",
            encoding="utf-8",
        )

        res = preflight_run.plan_single_task("TASK-2", project_root=str(self.tmp))
        self.assertEqual(res["overall_preflight_status"], "ready", res)
        self.assertEqual(res["task"]["missing_files"], [])
        self.assertIn("svc-a/section_added.py", res["task"]["new_files"])
        self.assertIn("svc-a/legacy_new.py", res["task"]["new_files"])

        declared = validate_delta_compliance.parse_declared_files_from_prd(
            str(task2_spec), project_root=str(self.tmp)
        )
        self.assertIn("svc-a/legacy_new.py", declared)
        self.assertIn("svc-a/app.py", declared)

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
                "-m", "ngpowers.cli.main",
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

    def test_default_max_parallel_5_default_parallel_mode_shared_locks_and_dag_ready_queue(self):
        # Remove explicit circuit_breaker cap and explicit [Parallel Subagent] marker on Wave 2 task
        cfg_file = self.tmp / ".ngpowers" / "config.yml"
        cfg_file.write_text(
            "version: '2.0'\n"
            "project:\n  name: poly-test\n  type: polyrepo\n  primary_language: python\n"
            "components:\n"
            "  sdk:\n    path: sdk\n"
            "  svc-a:\n    path: svc-a\n"
            "  svc-b:\n    path: svc-b\n",
            encoding="utf-8",
        )
        # Add shared lock file in svc-a and a Wave 2 task depending only on TASK-1 (not blocked by Wave 1)
        (self.tmp / "svc-a" / "pyproject.toml").write_text("[project]\nname='svc-a'\n", encoding="utf-8")
        _git(self.tmp / "svc-a", "add", "pyproject.toml")
        _git(
            self.tmp / "svc-a",
            "commit",
            "-m",
            "add pyproject",
            env_extra={"GIT_AUTHOR_DATE": "2026-01-01T10:00:00Z", "GIT_COMMITTER_DATE": "2026-01-01T10:00:00Z"},
        )
        tasks_dir = self.epic_dir / "tasks"
        (tasks_dir / "TASK-4_svc_a_other.md").write_text(
            "# TASK-4 — Svc A pyproject & other\n\n"
            "* **Wave & Dependencies:** `Wave 1` | **Depends On:** `TASK-1`\n"
            "* **Stack & Type:** `Python` (`svc-a`)\n\n"
            "## Delta Specs\n"
            "- Modify [pyproject.toml](file:///svc-a/pyproject.toml)\n",
            encoding="utf-8",
        )
        (tasks_dir / "TASK-2_svc_a_handler.md").write_text(
            "# TASK-2 — Svc A handler + pyproject\n\n"
            "* **Wave & Dependencies:** `Wave 1` | **Depends On:** `TASK-1`\n"
            "* **Stack & Type:** `Python` (`svc-a`)\n\n"
            "## Delta Specs\n"
            "- **[MODIFIED]** `[app.py](file:///svc-a/app.py)` — handler\n"
            "- **[MODIFIED]** `[pyproject.toml](file:///svc-a/pyproject.toml)` — deps\n",
            encoding="utf-8",
        )
        (tasks_dir / "TASK-5_wave2_unblocked.md").write_text(
            "# TASK-5 — Wave 2 unblocked slice\n\n"
            "* **Wave & Dependencies:** `Wave 2` | **Depends On:** `TASK-1`\n"
            "* **Stack & Type:** `Python` (`svc-b`)\n\n"
            "## Delta Specs\n"
            "- **[ADDED]** `svc-b/wave2.py` — independent wave 2 feature\n",
            encoding="utf-8",
        )
        spec_ts = 1769940000
        for md in tasks_dir.glob("*.md"):
            os.utime(md, (spec_ts, spec_ts))

        db = state_db.StateDB(str(self.tmp / ".ngpowers" / "state.db"))
        db.init_task("TASK-1", "feat/task-1", track="epic_slice")
        db.update_task_state("TASK-1", status="completed")
        db.close()

        res = preflight_run.plan_epic_wave(str(self.epic_dir), project_root=str(self.tmp))
        self.assertEqual(res["max_parallel_dev_subagents"], 5)
        self.assertEqual(res["dispatch_slots_available"], 5)
        # Wave 1 TASK-2 and TASK-4 default to parallel mode even without [Parallel Subagent] tag,
        # but serialize due to shared_lock_overlap / file_overlap on pyproject.toml
        t4 = next(t for t in res["tasks"] if t["task_id"] == "TASK-4")
        self.assertEqual(t4["mode"], "parallel")
        self.assertTrue(any(c["task_id"] == "TASK-2" for c in t4["conflicts_with"]))
        # Continuous DAG ready_queue pulls unblocked Wave 2 TASK-5 immediately alongside Wave 1!
        rq_ids = [r["task_id"] for r in res["ready_queue"]]
        self.assertIn("TASK-5", rq_ids)
        self.assertIn("TASK-2", rq_ids)
        self.assertIn("TASK-3", rq_ids)
        self.assertNotIn("TASK-4", rq_ids)

    def test_dotfile_and_relative_parent_links_not_mangled(self):
        tasks_dir = self.epic_dir / "tasks"
        spec_file = tasks_dir / "TASK-6_dotfile_check.md"
        spec_file.write_text(
            "# TASK-6 — Dotfile preservation\n\n"
            "* **Wave & Dependencies:** `Wave 1` | **Depends On:** `TASK-1`\n"
            "* **Stack & Type:** `Python` (`sdk`)\n\n"
            "## Delta Specs\n"
            "- **[MODIFIED]** `.ngpowers/config.yml` — dotfile path should stay ignored\n"
            "- **[MODIFIED]** [lib.py](../../../../sdk/lib.py) — relative link from tasks dir\n",
            encoding="utf-8",
        )
        parsed = preflight_run.parse_subtask_spec(
            str(spec_file),
            str(self.tmp),
            [{"name": "sdk", "raw_path": "sdk"}],
        )
        self.assertNotIn("ngpowers/config.yml", parsed["referenced_files"])
        self.assertIn("sdk/lib.py", parsed["referenced_files"])

    def test_wave_parsing_prefers_frontmatter_and_strips_depends_on(self):
        tasks_dir = self.epic_dir / "tasks"
        fm_spec = tasks_dir / "TASK-7_frontmatter_wave.md"
        fm_spec.write_text(
            "---\n"
            "task_id: TASK-7\n"
            "parent_id: EPIC-1\n"
            "item_type: task\n"
            "wave: 2\n"
            "depends_on:\n"
            "  - TASK-1\n"
            "---\n"
            "# TASK-7 — E2E Smoke\n\n"
            "Consumes schemas from Wave 0 and Wave 1.\n",
            encoding="utf-8",
        )
        parsed_fm = preflight_run.parse_subtask_spec(str(fm_spec), str(self.tmp), [])
        self.assertEqual(parsed_fm["wave"], 2)
        self.assertEqual(parsed_fm["depends_on"], ["TASK-1"])

        hdr_spec = tasks_dir / "TASK-8_header_wave.md"
        hdr_spec.write_text(
            "# TASK-8 — Read API\n\n"
            "* **Wave & Dependencies:** `Wave 1` | **Depends On:** `TASK-100` (Wave 0)\n\n"
            "Uses contracts from Wave 0.\n",
            encoding="utf-8",
        )
        parsed_hdr = preflight_run.parse_subtask_spec(str(hdr_spec), str(self.tmp), [])
        self.assertEqual(parsed_hdr["wave"], 1)
        self.assertEqual(parsed_hdr["depends_on"], ["TASK-100"])


if __name__ == "__main__":
    unittest.main()

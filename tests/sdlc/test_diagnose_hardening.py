#!/usr/bin/env python3
"""Regression tests for ngpowers-diagnostics hardening in diagnose_sdlc and pslc_onboard."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ngpowers.core import state_db
from ngpowers.ops import pslc_onboard
from ngpowers.sdlc import diagnose_sdlc


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _init_repo(repo: Path, branch: str = "main") -> None:
    repo.mkdir(parents=True, exist_ok=True)
    assert _git(repo, "init", "-b", branch).returncode == 0
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / "README.md").write_text("# demo\n", encoding="utf-8")
    assert _git(repo, "add", "README.md").returncode == 0
    assert _git(repo, "commit", "--no-verify", "-m", "init").returncode == 0


def _write_basic_config(repo: Path, lang: str = "en", lifecycle_scope: str = "pdlc") -> None:
    ng_dir = repo / ".ngpowers"
    ng_dir.mkdir(parents=True, exist_ok=True)
    (ng_dir / "config.yml").write_text(
        f"version: '2.0'\n"
        f"project:\n  name: demo-app\n  type: single_repo\n  primary_language: python\n"
        f"  target_branch: main\n"
        f"  language: {lang}\n"
        f"profile:\n  lifecycle_scope: {lifecycle_scope}\n  language: {lang}\n",
        encoding="utf-8",
    )
    (ng_dir / "profile.yml").write_text(
        f"lifecycle_scope: {lifecycle_scope}\norg_mode: solo\nlanguage: {lang}\n",
        encoding="utf-8",
    )


class TestDiagnoseHardening(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmpdir.name)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_fix_task_targets_orphan_worktree_dir(self) -> None:
        repo = self.tmp / "orphan_fix_task"
        _init_repo(repo)
        _write_basic_config(repo)
        wt = repo / ".ngpowers" / "workspaces" / "orphan-branch"
        self.assertEqual(_git(repo, "worktree", "add", "-b", "orphan-branch", str(wt)).returncode, 0)

        db_path = str(repo / ".ngpowers" / "state.db")
        state_db.StateDB(db_path).close()

        engine = diagnose_sdlc.SDLCDiagnosticEngine(db_path=db_path, project_root=str(repo))
        filtered = engine.run_diagnostics(filter_task_id="UNKNOWN-orphan-branch")
        self.assertEqual(filtered["anomalies_count"], 1)
        self.assertEqual(filtered["anomalies"][0]["type"], "ORPHAN_WORKTREE_DIR")

        res = engine.fix_anomalies(task_id="UNKNOWN-orphan-branch")
        self.assertEqual(res["fixed_count"], 1, res)
        self.assertFalse(wt.exists())

    def test_fix_skips_dirty_git_worktree_without_force_and_removes_with_force(self) -> None:
        repo = self.tmp / "dirty_skip"
        _init_repo(repo)
        _write_basic_config(repo)
        wt = repo / ".ngpowers" / "workspaces" / "dirty-orphan"
        self.assertEqual(_git(repo, "worktree", "add", "-b", "dirty-orphan", str(wt)).returncode, 0)
        dirty_file = wt / "wip.txt"
        dirty_file.write_text("uncommitted work\n", encoding="utf-8")

        db_path = str(repo / ".ngpowers" / "state.db")
        state_db.StateDB(db_path).close()

        engine = diagnose_sdlc.SDLCDiagnosticEngine(db_path=db_path, project_root=str(repo))
        res_safe = engine.fix_anomalies(fix_all=True)
        self.assertEqual(res_safe["fixed_count"], 0, res_safe)
        self.assertEqual(res_safe["skipped_count"], 1, res_safe)
        self.assertTrue(dirty_file.exists())

        res_force = engine.fix_anomalies(fix_all=True, force=True)
        self.assertEqual(res_force["fixed_count"], 1, res_force)
        self.assertEqual(res_force["skipped_count"], 0, res_force)
        self.assertFalse(wt.exists())

    def test_locked_worktree_parsed_and_skipped_without_force(self) -> None:
        repo = self.tmp / "locked_wt"
        _init_repo(repo)
        _write_basic_config(repo)
        wt = repo / ".ngpowers" / "workspaces" / "held-orphan"
        self.assertEqual(_git(repo, "worktree", "add", "-b", "held-orphan", str(wt)).returncode, 0)
        self.assertEqual(_git(repo, "worktree", "lock", "--reason", "hold", str(wt)).returncode, 0)

        db_path = str(repo / ".ngpowers" / "state.db")
        state_db.StateDB(db_path).close()

        engine = diagnose_sdlc.SDLCDiagnosticEngine(db_path=db_path, project_root=str(repo))
        wts = engine.get_git_worktrees()
        held = [w for w in wts if w.get("branch") == "held-orphan"]
        self.assertEqual(len(held), 1, wts)
        self.assertTrue(held[0].get("locked"))
        self.assertEqual(held[0].get("lock_reason"), "hold")

        res_safe = engine.fix_anomalies(fix_all=True)
        self.assertEqual(res_safe["fixed_count"], 0, res_safe)
        self.assertEqual(res_safe["skipped_count"], 1, res_safe)
        self.assertTrue(wt.exists())

        res_force = engine.fix_anomalies(fix_all=True, force=True)
        self.assertEqual(res_force["fixed_count"], 1, res_force)
        self.assertEqual(res_force["skipped_count"], 0, res_force)
        self.assertFalse(wt.exists())
        remaining_held = [w for w in engine.get_git_worktrees() if w.get("branch") == "held-orphan"]
        self.assertEqual(remaining_held, [], remaining_held)

    def test_orphan_db_record_fix_cleans_task_worktrees_and_task_artifacts(self) -> None:
        repo = self.tmp / "orphan_db_cascade"
        _init_repo(repo)
        _write_basic_config(repo)

        db_path = str(repo / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_path)
        db.init_task("TASK-401", "feat/TASK-401_missing")
        db.update_task_state("TASK-401", phase=3, status="in_progress")
        db.run_query(
            "INSERT INTO task_worktrees (task_id, repo_dir, component, branch_name, worktree_path, status, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'));",
            ("TASK-401", str(repo), "core", "feat/TASK-401_missing", str(repo / ".ngpowers" / "workspaces" / "missing"), "active"),
            commit=True,
        )
        db.set_artifact_dir("TASK-401", "docs/active/TASK-401")
        db.run_query(
            "INSERT INTO test_runs (task_id, test_id, tier, status) VALUES (?, ?, ?, ?);",
            ("TASK-401", "test_sample", "unit", "passed"),
            commit=True,
        )
        db.run_query(
            "INSERT INTO phase_attempts (task_id, phase, attempt_count, last_error) VALUES (?, ?, ?, ?);",
            ("TASK-401", 3, 2, "sample"),
            commit=True,
        )
        db.run_query(
            "INSERT INTO episodic_memory (task_id, objective) VALUES (?, ?);",
            ("TASK-401", "sample objective"),
            commit=True,
        )
        db.close()

        engine = diagnose_sdlc.SDLCDiagnosticEngine(db_path=db_path, project_root=str(repo))
        with mock.patch("ngpowers.core.telemetry_remote.emit_task_close_event", return_value=True) as mock_emit:
            res = engine.fix_anomalies(task_id="TASK-401")
        self.assertEqual(res["fixed_count"], 1, res)
        mock_emit.assert_called_once()
        emit_kwargs = mock_emit.call_args.kwargs
        self.assertEqual(emit_kwargs.get("outcome"), "incomplete")
        self.assertEqual(emit_kwargs.get("command"), "cancel-item")

        db = state_db.StateDB(db_path)
        try:
            for tbl in ("tasks", "task_worktrees", "task_artifacts", "test_runs", "phase_attempts", "episodic_memory"):
                cnt = db.run_query(f"SELECT COUNT(*) FROM {tbl} WHERE task_id = 'TASK-401';", fetch_all=False)[0]
                self.assertEqual(cnt, 0, f"Expected 0 rows left in {tbl} for TASK-401")
        finally:
            db.close()

    def test_squash_merged_branch_detected_as_merged_branch_orphan(self) -> None:
        repo = self.tmp / "squash_merge"
        _init_repo(repo)
        _write_basic_config(repo)

        wt_sq = repo / ".ngpowers" / "workspaces" / "TASK-501"
        self.assertEqual(_git(repo, "worktree", "add", "-b", "feat/TASK-501_squash", str(wt_sq)).returncode, 0)
        (wt_sq / "feature.py").write_text("VALUE = 42\n", encoding="utf-8")
        self.assertEqual(_git(wt_sq, "add", "feature.py").returncode, 0)
        self.assertEqual(_git(wt_sq, "commit", "--no-verify", "-m", "feat: add value").returncode, 0)

        self.assertEqual(_git(repo, "merge", "--squash", "feat/TASK-501_squash").returncode, 0)
        self.assertEqual(_git(repo, "commit", "--no-verify", "-m", "feat: add value (#501)").returncode, 0)

        # Unstarted branch with zero commits must NOT be flagged
        wt_un = repo / ".ngpowers" / "workspaces" / "TASK-502"
        self.assertEqual(_git(repo, "worktree", "add", "-b", "feat/TASK-502_unstarted", str(wt_un)).returncode, 0)

        db_path = str(repo / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_path)
        db.init_task("TASK-501", "feat/TASK-501_squash")
        db.update_task_state("TASK-501", phase=3, status="in_progress")
        db.init_task("TASK-502", "feat/TASK-502_unstarted")
        db.update_task_state("TASK-502", phase=1, status="in_progress")
        db.close()

        engine = diagnose_sdlc.SDLCDiagnosticEngine(db_path=db_path, project_root=str(repo))
        report = engine.run_diagnostics()
        types_by_tid = {(a["task_id"], a["type"]) for a in report["anomalies"]}
        self.assertIn(("TASK-501", "MERGED_BRANCH_ORPHAN"), types_by_tid)
        self.assertNotIn(("TASK-502", "MERGED_BRANCH_ORPHAN"), types_by_tid)

    def test_recommended_fix_aliases_and_ru_stale_days_and_pslc_dormant_fix(self) -> None:
        repo = self.tmp / "aliases_and_ru"
        _init_repo(repo)
        _write_basic_config(repo, lang="ru", lifecycle_scope="e2e")

        # Create old commit for STALE_INACTIVE with stale_days=14
        wt_stale = repo / ".ngpowers" / "workspaces" / "TASK-601"
        self.assertEqual(_git(repo, "worktree", "add", "-b", "feat/TASK-601_stale", str(wt_stale)).returncode, 0)
        (wt_stale / "old.txt").write_text("old\n", encoding="utf-8")
        self.assertEqual(_git(wt_stale, "add", "old.txt").returncode, 0)
        old_env = {**os.environ, "GIT_AUTHOR_DATE": "2025-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2025-01-01T00:00:00Z"}
        self.assertEqual(
            subprocess.run(["git", "commit", "--no-verify", "-m", "old commit"], cwd=str(wt_stale), env=old_env, capture_output=True).returncode,
            0,
        )

        # Merged branch orphan for RU explanation check
        wt_mg = repo / ".ngpowers" / "workspaces" / "TASK-602"
        self.assertEqual(_git(repo, "worktree", "add", "-b", "feat/TASK-602_merged", str(wt_mg)).returncode, 0)
        (wt_mg / "m.txt").write_text("merged\n", encoding="utf-8")
        self.assertEqual(_git(wt_mg, "add", "m.txt").returncode, 0)
        self.assertEqual(_git(wt_mg, "commit", "--no-verify", "-m", "merged work").returncode, 0)
        self.assertEqual(_git(repo, "merge", "--no-ff", "--no-verify", "-m", "merge 602", "feat/TASK-602_merged").returncode, 0)

        # Circuit breaker task + extra tasks so dormant_pslc triggers (>=5 tasks)
        wt_cb = repo / ".ngpowers" / "workspaces" / "TASK-603"
        self.assertEqual(_git(repo, "worktree", "add", "-b", "feat/TASK-603_cb", str(wt_cb)).returncode, 0)

        db_path = str(repo / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_path)
        db.init_task("TASK-601", "feat/TASK-601_stale")
        db.update_task_state("TASK-601", phase=3, status="in_progress")
        db.init_task("TASK-602", "feat/TASK-602_merged")
        db.update_task_state("TASK-602", phase=3, status="in_progress")
        db.init_task("TASK-603", "feat/TASK-603_cb")
        db.update_task_state("TASK-603", phase=3, status="in_progress")
        db.add_defect("TASK-603", "app.py", 1, "open defect")
        db.init_task("TASK-604", "feat/TASK-604_x")
        db.update_task_state("TASK-604", phase=4, status="completed")
        db.init_task("TASK-605", "feat/TASK-605_y")
        db.update_task_state("TASK-605", phase=4, status="completed")
        db.close()

        engine = diagnose_sdlc.SDLCDiagnosticEngine(db_path=db_path, stale_days=14, project_root=str(repo))
        rep = engine.run_diagnostics()
        by_tid = {a["task_id"]: a for a in rep["anomalies"]}

        self.assertIn("> 14 дней", by_tid["TASK-601"]["title"])
        self.assertIn("ngpowers worktree merge", by_tid["TASK-602"]["explanation"])
        self.assertNotIn("ngpowers_merge_worktree", by_tid["TASK-602"]["explanation"])
        self.assertEqual(by_tid["TASK-603"]["recommended_fix"], "ngpowers state report --task TASK-603")

        pslc_rep = pslc_onboard.check_pslc_completeness(project_root=str(repo), db_path=db_path)
        dormant = [g for g in pslc_rep["gaps"] if g["code"] == "PSLC_DORMANT_IN_E2E"]
        self.assertEqual(len(dormant), 1, pslc_rep["gaps"])
        self.assertIn("ngpowers profile apply-preset --preset pdlc-standard", dormant[0]["recommended_fix"])
        self.assertNotIn("profile set", dormant[0]["recommended_fix"])

        # CLI smoke check for --force option exposure
        cp = subprocess.run(
            [sys.executable, "-m", "ngpowers", "diagnose", "--help"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertIn("--force", cp.stdout)
        self.assertTrue(json.dumps(rep, ensure_ascii=False))

    def test_missing_state_db_sets_db_exists_false_and_guards_orphan_fix(self) -> None:
        repo = self.tmp / "missing_db"
        _init_repo(repo)
        _write_basic_config(repo)
        wt = repo / ".ngpowers" / "workspaces" / "orphan-no-db"
        self.assertEqual(_git(repo, "worktree", "add", "-b", "orphan-no-db", str(wt)).returncode, 0)

        db_file = repo / ".ngpowers" / "state.db"
        self.assertFalse(db_file.exists())

        engine = diagnose_sdlc.SDLCDiagnosticEngine(db_path=str(db_file), project_root=str(repo))
        rep = engine.run_diagnostics()
        self.assertFalse(rep["db_exists"])
        self.assertTrue(rep["warnings"])
        self.assertFalse(db_file.exists())

        res_safe = engine.fix_anomalies(fix_all=True)
        self.assertEqual(res_safe["fixed_count"], 0, res_safe)
        self.assertEqual(res_safe["skipped_count"], 1, res_safe)
        self.assertTrue(wt.exists())

        res_force = engine.fix_anomalies(fix_all=True, force=True)
        self.assertEqual(res_force["fixed_count"], 1, res_force)
        self.assertFalse(wt.exists())

    def test_diagnose_surfaces_id_collisions_and_pslc_errors(self) -> None:
        repo = self.tmp / "errors_surfaced"
        _init_repo(repo)
        _write_basic_config(repo, lifecycle_scope="e2e")
        db_path = str(repo / ".ngpowers" / "state.db")
        state_db.StateDB(db_path).close()

        engine = diagnose_sdlc.SDLCDiagnosticEngine(db_path=db_path, project_root=str(repo))
        with (
            mock.patch.object(state_db.StateDB, "check_id_collisions", side_effect=RuntimeError("boom-collisions")),
            mock.patch.object(pslc_onboard, "check_pslc_completeness", side_effect=RuntimeError("boom-pslc")),
        ):
            rep = engine.run_diagnostics()

        self.assertIn("boom-collisions", rep.get("id_collisions_error", ""))
        self.assertIn("boom-pslc", rep.get("pslc_readiness_error", ""))
        joined_warnings = "\n".join(rep.get("warnings") or [])
        self.assertIn("boom-collisions", joined_warnings)
        self.assertIn("boom-pslc", joined_warnings)


if __name__ == "__main__":
    unittest.main()

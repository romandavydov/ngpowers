#!/usr/bin/env python3
"""
Regression tests for all 7 NGPowers polyrepo, status, spec drift, and entry-doc URI bugfixes.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from ngpowers.specs import detect_spec_drift
from ngpowers.sdlc import diagnose_sdlc
import ngpowers.cli.installer as install_agent_env
from ngpowers.ops import metrics_exporter
from ngpowers.ops import portfolio_radar
from ngpowers.cli import profile_manager
from ngpowers.specs import spec_diff
from ngpowers.core import state_db
from ngpowers.specs import validate_spec
from ngpowers.sdlc import worktree_dashboard


def _git(repo_dir: Path, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo_dir),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _init_git_repo(
    repo_dir: Path,
    branch: str = "master",
    files: dict[str, str] | None = None,
    author_name: str = "Test User",
    author_email: str = "test@example.com",
    commit_date: str | None = None,
) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", branch], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", author_name], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "config", "user.email", author_email], cwd=str(repo_dir), check=True)
    for rel, content in (files or {"README.md": "# init\n"}).items():
        fp = repo_dir / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")
    env = os.environ.copy()
    if commit_date:
        env["GIT_AUTHOR_DATE"] = commit_date
        env["GIT_COMMITTER_DATE"] = commit_date
    subprocess.run(["git", "add", "."], cwd=str(repo_dir), env=env, check=True, capture_output=True)
    subprocess.run(["git", "commit", "--no-verify", "-m", "init"], cwd=str(repo_dir), env=env, check=True, capture_output=True)


class TestPolyrepo7Bugs(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_7bugs_"))
        self.ng_home = self.tmp / "ng_home"
        self.ng_home.mkdir(parents=True, exist_ok=True)
        self._old_home = os.environ.get("NGPOWERS_HOME")
        os.environ["NGPOWERS_HOME"] = str(self.ng_home)

    def tearDown(self):
        if self._old_home is None:
            os.environ.pop("NGPOWERS_HOME", None)
        else:
            os.environ["NGPOWERS_HOME"] = self._old_home
        for root, dirs, _ in os.walk(self.tmp, topdown=False):
            for d in dirs:
                p = os.path.join(root, d)
                if install_agent_env.is_junction_or_symlink(p):
                    install_agent_env.remove_single_link(p)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _make_polyrepo(self, name: str = "poly_ws") -> tuple[Path, Path, Path]:
        poly = self.tmp / name
        poly.mkdir(parents=True, exist_ok=True)
        (poly / ".ngpowers").mkdir(parents=True, exist_ok=True)
        sdk = poly / "core-sdk"
        e2e = poly / "e2e"
        _init_git_repo(sdk, branch="master", files={"Cargo.toml": "[package]\nname='sdk'\n", "src/lib.rs": "pub fn f() {}\n"})
        _init_git_repo(e2e, branch="master", files={"src/main.rs": "fn main() {}\n"})
        cfg = {
            "version": "2.0",
            "git": {"target_branch": "master"},
            "components": {
                "core-sdk": {"path": "core-sdk", "spec": "service_spec.md"},
                "e2e": {"path": "e2e", "spec": "service_spec.md"},
            },
        }
        (poly / ".ngpowers" / "config.yml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
        return poly, sdk, e2e

    def test_bug1_diagnose_polyrepo_task_worktrees_active_statuses_and_safe_fix(self):
        poly, sdk, e2e = self._make_polyrepo("bug1_poly")
        ws_root = poly / ".ngpowers" / "workspaces"

        # TASK-10: plan_done with sub-worktree in TASK-10/core-sdk
        wt10 = ws_root / "TASK-10" / "core-sdk"
        self.assertEqual(_git(sdk, "worktree", "add", "-b", "feat/TASK-10_parity", str(wt10)).returncode, 0)
        (wt10 / ".ngpowers_task.json").write_text(
            json.dumps({"task_id": "TASK-10", "branch": "feat/TASK-10_parity"}),
            encoding="utf-8",
        )

        # TASK-12: verify_done with sub-worktrees in TASK-12/{core-sdk,e2e}
        wt12_sdk = ws_root / "TASK-12" / "core-sdk"
        wt12_e2e = ws_root / "TASK-12" / "e2e"
        self.assertEqual(_git(sdk, "worktree", "add", "-b", "feat/TASK-12_perf", str(wt12_sdk)).returncode, 0)
        self.assertEqual(_git(e2e, "worktree", "add", "-b", "feat/TASK-12_perf", str(wt12_e2e)).returncode, 0)

        db_path = str(poly / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_path)
        # Completed task sharing stale branch_name with TASK-12 must NOT claim TASK-12's worktree
        db.init_task("TASK-9", "feat/TASK-12_perf")
        db.update_task_state("TASK-9", phase=4, status="completed")
        db.init_task("TASK-10", "feat/TASK-10_parity")
        db.update_task_state("TASK-10", phase=2, status="plan_done")
        db.init_task("TASK-12", "feat/TASK-12_perf")
        db.update_task_state("TASK-12", phase=4, status="verify_done")
        db.close()

        engine = diagnose_sdlc.SDLCDiagnosticEngine(db_path=db_path, project_root=str(poly))
        worktrees = engine.get_git_worktrees()
        self.assertEqual(len(worktrees), 5)  # 2 base + 3 linked worktrees
        report = engine.run_diagnostics()
        self.assertEqual(report["total_worktrees_active"], 3)
        self.assertEqual(report["anomalies_count"], 0, report)

        # Active phase statuses trigger Circuit Breaker / Merged / Stale checks (not ignored as != 'active')
        db = state_db.StateDB(db_path)
        db.add_defect("TASK-12", "src/lib.rs", 10, "Open phase defect")
        db.close()
        db = state_db.StateDB(db_path)
        db.init_task("TASK-14", "feat/TASK-14_merged")
        db.update_task_state("TASK-14", phase=3, status="in_progress")
        wt14 = ws_root / "TASK-14" / "e2e"
        self.assertEqual(_git(e2e, "worktree", "add", "-b", "feat/TASK-14_merged", str(wt14)).returncode, 0)
        (wt14 / "merged_work.txt").write_text("implemented\n", encoding="utf-8")
        self.assertEqual(_git(wt14, "add", "merged_work.txt").returncode, 0)
        self.assertEqual(_git(wt14, "commit", "--no-verify", "-m", "feat: task 14 work").returncode, 0)
        self.assertEqual(
            _git(e2e, "merge", "--no-ff", "--no-verify", "-m", "merge task 14", "feat/TASK-14_merged").returncode,
            0,
        )

        # Terminal statuses must NOT trigger Check B..E
        db.init_task("TASK-15", "feat/TASK-15_cancelled")
        db.update_task_state("TASK-15", phase=1, status="cancelled")
        db.close()

        # Genuine untracked polyrepo workspace TASK-99 -> ORPHAN_WORKTREE_DIR
        wt99 = ws_root / "TASK-99" / "core-sdk"
        self.assertEqual(_git(sdk, "worktree", "add", "-b", "feat/TASK-99_orphan", str(wt99)).returncode, 0)

        report2 = engine.run_diagnostics()
        types_by_tid = {(a["task_id"], a["type"]) for a in report2["anomalies"]}
        self.assertIn(("TASK-12", "CIRCUIT_BREAKER_TRIPPED"), types_by_tid)
        self.assertIn(("TASK-14", "MERGED_BRANCH_ORPHAN"), types_by_tid)
        self.assertIn(("UNKNOWN-TASK-99", "ORPHAN_WORKTREE_DIR"), types_by_tid)
        self.assertNotIn(("UNKNOWN-TASK-10", "ORPHAN_WORKTREE_DIR"), types_by_tid)
        self.assertNotIn(("UNKNOWN-TASK-12", "ORPHAN_WORKTREE_DIR"), types_by_tid)
        self.assertNotIn(("TASK-15", "ORPHAN_DB_RECORD"), types_by_tid)

        # --fix-all removes TASK-99 safely while preserving active TASK-10 and TASK-12 workspaces
        engine.fix_anomalies(fix_all=True)
        self.assertFalse((ws_root / "TASK-99").exists())
        self.assertTrue(wt10.exists())
        self.assertTrue(wt12_sdk.exists())

    def test_bug1_single_repo_slash_branch_not_flagged_as_orphan(self):
        repo = self.tmp / "single_slash"
        _init_git_repo(repo, branch="main")
        wt = repo / ".ngpowers" / "workspaces" / "feat" / "TASK-55"
        self.assertEqual(_git(repo, "worktree", "add", "-b", "feat/TASK-55", str(wt)).returncode, 0)
        db = state_db.StateDB(str(repo / ".ngpowers" / "state.db"))
        db.init_task("TASK-55", "feat/TASK-55")
        db.update_task_state("TASK-55", phase=2, status="plan_done")
        db.close()

        report = diagnose_sdlc.SDLCDiagnosticEngine(project_root=str(repo)).run_diagnostics()
        self.assertEqual(report["anomalies_count"], 0, report)

    def test_bug2_profile_detect_rel_depth_and_target_branch_in_polyrepo(self):
        poly, _, _ = self._make_polyrepo("bug2_poly")
        detected = profile_manager.detect_repo_profile(str(poly))
        self.assertTrue(detected["has_git"])
        self.assertEqual(detected["default_branch"], "master")
        self.assertEqual(detected["repo_branches"].get("core-sdk"), "master")
        self.assertEqual(detected["repo_branches"].get("e2e"), "master")

        install_agent_env.install_ngpowers(
            str(poly),
            selected_envs=["antigravity"],
            install_cli=False,
            preset="e2e-strict",
            quiet=True,
        )
        cfg = yaml.safe_load((poly / ".ngpowers" / "config.yml").read_text(encoding="utf-8"))
        self.assertEqual(cfg["git"]["target_branch"], "master")
        self.assertEqual(cfg["components"]["core-sdk"]["target_branch"], "master")
        self.assertEqual(cfg["components"]["e2e"]["target_branch"], "master")

    def test_bug3_worktree_dashboard_polyrepo_worktrees_and_task_id_matching(self):
        poly, sdk, e2e = self._make_polyrepo("bug3_poly")
        ws_root = poly / ".ngpowers" / "workspaces"

        wt_sdk = ws_root / "TASK-12" / "core-sdk"
        wt_e2e = ws_root / "TASK-12" / "e2e"
        self.assertEqual(_git(sdk, "worktree", "add", "-b", "feat/TASK-12_perf", str(wt_sdk)).returncode, 0)
        self.assertEqual(_git(e2e, "worktree", "add", "-b", "feat/TASK-12_perf", str(wt_e2e)).returncode, 0)
        (wt_sdk / ".ngpowers_task.json").write_text(
            json.dumps({"task_id": "TASK-12", "branch": "feat/TASK-12_perf", "title": "Perf V4"}),
            encoding="utf-8",
        )
        # Also simulate standalone clone inside .ngpowers/workspaces/TASK-12/engine-core
        engine_clone = ws_root / "TASK-12" / "engine-core"
        _init_git_repo(engine_clone, branch="master")

        # Modifying service_spec.md in two different component repos must NOT create a false overlap
        (wt_sdk / "service_spec.md").write_text("# sdk\n", encoding="utf-8")
        (wt_e2e / "service_spec.md").write_text("# e2e\n", encoding="utf-8")

        db_path = str(poly / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_path)
        db.init_task("TASK-10", "feat/TASK-12_perf")
        db.update_task_state("TASK-10", phase=4, status="completed")
        db.init_task("TASK-12", "feat/TASK-12_perf")
        db.update_task_state("TASK-12", phase=4, status="verify_done")
        db.close()

        active_wts = worktree_dashboard.get_active_worktrees(str(poly))
        self.assertEqual(len(active_wts), 3)

        dash = worktree_dashboard.generate_dashboard_data(str(poly))
        self.assertEqual(len(dash["worktrees"]), 3)
        self.assertEqual(dash["overlaps"], {})
        for item in dash["worktrees"]:
            self.assertEqual(item["task_id"], "TASK-12")
            self.assertEqual(item["status"], "verify_done")
            self.assertEqual(item["phase"], "Phase 4")

        # Real overlap when a second task edits the same file in the same component repo (core-sdk)
        wt_sdk_13 = ws_root / "TASK-13" / "core-sdk"
        self.assertEqual(_git(sdk, "worktree", "add", "-b", "feat/TASK-13_fix", str(wt_sdk_13)).returncode, 0)
        (wt_sdk_13 / "service_spec.md").write_text("# sdk v2\n", encoding="utf-8")
        overlaps = worktree_dashboard.get_cross_worktree_overlaps(str(poly))
        self.assertIn("core-sdk/service_spec.md", overlaps)
        self.assertEqual(overlaps["core-sdk/service_spec.md"], ["TASK-12/core-sdk", "TASK-13/core-sdk"])

    def test_bug4_active_tasks_counts_all_non_terminal_statuses(self):
        proj = self.tmp / "bug4_status"
        (proj / ".ngpowers").mkdir(parents=True, exist_ok=True)
        db_path = str(proj / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_path)

        active_statuses = [
            "active",
            "purpose_done",
            "design_done",
            "plan_done",
            "code_done",
            "verify_done",
            "in_progress",
        ]
        terminal_statuses = ["completed", "archived", "closed", "merged", "cancelled"]
        for i, st in enumerate(active_statuses, 1):
            tid = f"ACT-{i}"
            db.init_task(tid, f"feat/{tid}")
            db.update_task_state(tid, phase=2, status=st)
        for i, st in enumerate(terminal_statuses, 1):
            tid = f"TERM-{i}"
            db.init_task(tid, f"feat/{tid}")
            db.update_task_state(tid, phase=4, status=st)
        db.close()

        diff_res = spec_diff.batch_status(project_root=str(proj), db_path=db_path)
        self.assertEqual(diff_res["total_tasks"], len(active_statuses) + len(terminal_statuses))
        self.assertEqual(diff_res["active_tasks"], len(active_statuses))

        radar = portfolio_radar.scan_portfolio(repo_paths=[str(proj)])
        self.assertEqual(radar["total_active_tasks"], len(active_statuses))
        self.assertEqual(radar["repositories"][0]["active_tasks"], len(active_statuses))

    def test_bug5_metrics_git_authors_supports_polyrepo_and_nested_subdirs(self):
        poly = self.tmp / "bug5_metrics"
        (poly / ".ngpowers").mkdir(parents=True, exist_ok=True)

        ds = poly / "design-system"
        _init_git_repo(ds, branch="master", files={"tokens.css": ":root {}\n"}, author_name="Alice", author_email="alice@example.com")
        (ds / "tokens.css").write_text(":root { --x: 1; }\n", encoding="utf-8")
        _git(ds, "config", "user.name", "Bob")
        _git(ds, "config", "user.email", "bob@example.com")
        _git(ds, "add", "tokens.css")
        _git(ds, "commit", "-m", "update tokens")

        sdk = poly / "core-sdk"
        _init_git_repo(sdk, branch="master", files={"crates/core/lib.rs": "pub fn x() {}\n"}, author_name="Carol", author_email="carol@example.com")

        cfg = {
            "version": "2.0",
            "components": {
                "design-system": {"path": "design-system"},
                "sdk-core": {"path": "core-sdk/crates/core"},
            },
        }
        (poly / ".ngpowers" / "config.yml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
        db_path = str(poly / ".ngpowers" / "state.db")
        state_db.StateDB(db_path).close()

        m = metrics_exporter.compute_metrics(project_root=str(poly), db_path=db_path)
        bf = m["competency"]["bus_factor_by_component"]
        self.assertEqual(bf["design-system"], 2)
        self.assertEqual(bf["sdk-core"], 1)
        self.assertEqual(m["competency"]["spof_count"], 1)
        self.assertEqual(m["competency"]["spof_warnings"][0]["component"], "sdk-core")

    def test_bug6_detect_spec_drift_ignores_build_dirs_child_specs_and_uses_nearest_git(self):
        for expected_dir in ("target", "bin", "obj", ".venv", ".pytest_cache"):
            self.assertIn(expected_dir, detect_spec_drift._IGNORED_DRIFT_DIRS)

        poly = self.tmp / "bug6_drift"
        poly.mkdir(parents=True, exist_ok=True)

        # Workspace master index at root
        (poly / "service_spec.md").write_text(
            "---\nid: ws-idx\ntype: workspace\n---\n# Workspace Master Index\n",
            encoding="utf-8",
        )
        # Child component with *.spec.md inside non-git subfolder + .venv / .pytest_cache noise
        cap_dir = poly / "services" / "auth"
        _init_git_repo(
            cap_dir,
            branch="master",
            files={
                "auth.spec.md": "---\nservice: auth\n---\n# Auth\n- [auth.py](file:///services/auth/auth.py)\n",
                "auth.py": "def ok(): return True\n",
            },
            commit_date="2026-11-01T10:00:00Z",
        )
        for noise in (
            cap_dir / ".venv" / "lib" / "pkg.py",
            cap_dir / ".pytest_cache" / "cached.py",
            cap_dir / "bin" / "out.cs",
            cap_dir / "obj" / "tmp.cs",
            cap_dir / "target" / "debug" / "gen.rs",
        ):
            noise.parent.mkdir(parents=True, exist_ok=True)
            noise.write_text("x = 1\n", encoding="utf-8")

        # Also a sub-spec without .git inside poly/modules/billing/billing.spec.md
        bill_dir = poly / "modules" / "billing"
        bill_dir.mkdir(parents=True)
        (bill_dir / "billing.spec.md").write_text("---\nservice: billing\n---\n# Billing\n- [bill.py](file:///modules/billing/bill.py)\n", encoding="utf-8")
        (bill_dir / "bill.py").write_text("def pay(): pass\n", encoding="utf-8")

        res_clean = detect_spec_drift.detect_all_spec_drift(str(poly))
        by_spec = {r["spec_file"]: r for r in res_clean["results"]}
        self.assertEqual(by_spec["service_spec.md"]["unpointed_code_files"], [])
        self.assertEqual(by_spec["services/auth/auth.spec.md"]["unpointed_code_files"], [])

        # Direct call to get_git_commit_time with cwd=project_root resolves child git repo
        (cap_dir / "auth.py").write_text("def ok(): return False\n", encoding="utf-8")
        _git(
            cap_dir,
            "add",
            "auth.py",
        )
        env_t1 = os.environ.copy()
        env_t1["GIT_AUTHOR_DATE"] = "2026-11-01T12:00:00Z"
        env_t1["GIT_COMMITTER_DATE"] = "2026-11-01T12:00:00Z"
        subprocess.run(["git", "commit", "--no-verify", "-m", "update auth"], cwd=str(cap_dir), env=env_t1, check=True, capture_output=True)

        spec_ts = detect_spec_drift.get_git_commit_time("services/auth/auth.spec.md", str(poly))
        code_ts = detect_spec_drift.get_git_commit_time("services/auth/auth.py", str(poly))
        self.assertGreater(code_ts, spec_ts + 60)

        res_drift = detect_spec_drift.detect_all_spec_drift(str(poly))
        by_spec_after = {r["spec_file"]: r for r in res_drift["results"]}
        self.assertIn("services/auth/auth.py", by_spec_after["services/auth/auth.spec.md"]["newer_code_files"])

    def test_bug7_render_entry_doc_block_emits_portable_relative_links(self):
        proj = self.tmp / "bug7_gemini uri"
        proj.mkdir(parents=True, exist_ok=True)
        install_agent_env.install_ngpowers(
            str(proj),
            selected_envs=["antigravity", "cursor"],
            install_cli=False,
            preset="e2e-strict",
            quiet=True,
        )
        gemini_txt = (proj / "GEMINI.md").read_text(encoding="utf-8")
        cursor_txt = (proj / ".cursor" / "rules" / "ngpowers.mdc").read_text(encoding="utf-8")

        for doc_txt in (gemini_txt, cursor_txt):
            self.assertNotIn("file:///", doc_txt)
        self.assertIn("[.ngpowers/rules/ngpowers/RULES.md](.ngpowers/rules/ngpowers/RULES.md)", gemini_txt)
        self.assertIn("[.ngpowers/skills/ngpowers-agent-team/SKILL.md](.ngpowers/skills/ngpowers-agent-team/SKILL.md)", gemini_txt)
        self.assertIn("[.ngpowers/rules/ngpowers/RULES.md](../../.ngpowers/rules/ngpowers/RULES.md)", cursor_txt)
        self.assertIn("[.ngpowers/skills/ngpowers-agent-team/SKILL.md](../../.ngpowers/skills/ngpowers-agent-team/SKILL.md)", cursor_txt)

        # Verify validate_spec accepts the generated portable links in strict mode (no BROKEN_GROUND_TRUTH_LINK)
        val = validate_spec.validate_spec_file(str(proj / "GEMINI.md"), project_root=str(proj), strict=True)
        broken = [iss for iss in val["issues"] if iss["rule"] == "BROKEN_GROUND_TRUTH_LINK"]
        self.assertEqual(broken, [], f"Broken ground-truth links in GEMINI.md: {broken}")

    def test_bug8_diagnose_workspace_dir_ngpowers_preserves_internal_dirs_and_counts_linked_only(self):
        poly, sdk, e2e = self._make_polyrepo("bug8_ngp_ws")
        cfg = yaml.safe_load((poly / ".ngpowers" / "config.yml").read_text(encoding="utf-8"))
        cfg["worktrees"] = {"mandatory": True, "workspace_dir": ".ngpowers"}
        (poly / ".ngpowers" / "config.yml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")

        install_agent_env.install_ngpowers(
            str(poly),
            selected_envs=["antigravity", "cursor"],
            install_cli=False,
            preset="pdlc-standard",
            quiet=True,
        )

        ngp_dir = poly / ".ngpowers"
        reserved_dirs = (
            "memory_bank",
            "reports",
            "rules",
            ""
            "skills",
            "templates",
            "workspaces",
            "agents",
            "runs",
            "policies",
            "runbooks",
            "scratchpads",
            "stores",
            "plugins",
        )
        for dname in reserved_dirs:
            dpath = ngp_dir / dname
            if not dpath.exists() and not install_agent_env.is_junction_or_symlink(str(dpath)):
                dpath.mkdir(parents=True, exist_ok=True)
            if not install_agent_env.is_junction_or_symlink(str(dpath)):
                (dpath / ".keep").write_text("keep\n", encoding="utf-8")

        # Also place an external target junction and an internal git repo inside plugins/
        ext_target = self.tmp / "external_junction_target"
        ext_target.mkdir(parents=True, exist_ok=True)
        (ext_target / "sentinel.txt").write_text("do not delete\n", encoding="utf-8")
        custom_junction = ngp_dir / "custom_junction"
        install_agent_env.create_symlink(str(ext_target), str(custom_junction), is_dir=True)
        _init_git_repo(ngp_dir / "plugins" / "sample-plugin", branch="main")

        db_path = str(ngp_dir / "state.db")
        engine = diagnose_sdlc.SDLCDiagnosticEngine(db_path=db_path, project_root=str(poly))

        # Base repo roots exist in git worktree list, but 0 linked worktrees are active
        self.assertEqual(len(engine.get_git_worktrees()), 2)
        report_clean = engine.run_diagnostics()
        self.assertEqual(report_clean["total_worktrees_active"], 0)
        self.assertEqual(report_clean["anomalies_count"], 0, report_clean)

        # --fix-all must leave every NGPowers internal dir and junction completely intact
        engine.fix_anomalies(fix_all=True)
        for dname in reserved_dirs:
            dpath = ngp_dir / dname
            self.assertTrue(
                dpath.exists() or install_agent_env.is_junction_or_symlink(str(dpath)),
                f"Reserved NGPowers dir missing after diagnose --fix-all: {dpath}",
            )
        self.assertTrue((ext_target / "sentinel.txt").is_file())
        self.assertTrue((ROOT / "rules" / "ngpowers" / "RULES.md").is_file())

        # Create 1 active linked worktree (.ngpowers/wt-active) and 1 genuine orphan dir (.ngpowers/wt-orphan)
        wt_active = ngp_dir / "wt-active"
        self.assertEqual(_git(sdk, "worktree", "add", "-b", "feat/TASK-80", str(wt_active)).returncode, 0)
        db = state_db.StateDB(db_path)
        db.init_task("TASK-80", "feat/TASK-80")
        db.close()

        wt_orphan = ngp_dir / "wt-orphan"
        wt_orphan.mkdir(parents=True, exist_ok=True)
        (wt_orphan / "scratch.txt").write_text("orphan\n", encoding="utf-8")

        report_with_wt = engine.run_diagnostics()
        self.assertEqual(report_with_wt["total_worktrees_active"], 1)
        orphan_anomalies = [a for a in report_with_wt["anomalies"] if a["type"] == "ORPHAN_WORKTREE_DIR"]
        self.assertEqual(len(orphan_anomalies), 1, orphan_anomalies)
        self.assertEqual(orphan_anomalies[0]["branch"], "wt-orphan")

        engine.fix_anomalies(fix_all=True)
        self.assertFalse(wt_orphan.exists())
        self.assertTrue(wt_active.exists())
        for dname in reserved_dirs:
            dpath = ngp_dir / dname
            self.assertTrue(dpath.exists() or install_agent_env.is_junction_or_symlink(str(dpath)))
        self.assertTrue((ext_target / "sentinel.txt").is_file())

    def test_bug9_detect_spec_drift_and_validate_spec_ignore_coverage_dirs(self):
        for expected_dir in ("coverage", ".nyc_output", "htmlcov"):
            self.assertIn(expected_dir, detect_spec_drift._IGNORED_DRIFT_DIRS)

        ws = self.tmp / "bug9_coverage"
        web_app = ws / "web" / "console-web"
        _init_git_repo(
            web_app,
            branch="main",
            files={
                "service_spec.md": (
                    "---\nservice: console-web\nrevision: 1.0.0\n---\n"
                    "# Console Web\n\n"
                    "## 6. System Behavior Scenarios (Living BDD Baseline)\n\n"
                    "- [app.ts](file:///web/console-web/src/app.ts)\n"
                ),
                "src/app.ts": "export const app = 1;\n",
            },
        )
        for cov_file in (
            web_app / "coverage" / "lcov-report" / "sorter.js",
            web_app / "coverage" / "lcov-report" / "prettify.js",
            web_app / "coverage" / "fake.spec.md",
            web_app / ".nyc_output" / "report.js",
            web_app / "htmlcov" / "coverage_html.js",
        ):
            cov_file.parent.mkdir(parents=True, exist_ok=True)
            cov_file.write_text("console.log('generated coverage asset');\n", encoding="utf-8")

        drift = detect_spec_drift.detect_all_spec_drift(str(ws))
        self.assertFalse(drift["has_drift"], drift)
        self.assertEqual(drift["results"][0]["unpointed_code_files"], [])
        self.assertEqual(drift["results"][0]["newer_code_files"], [])

        val = validate_spec.validate_all_specs(project_root=str(ws), strict=True)
        checked = {r["file"] for r in val["results"]}
        self.assertEqual(checked, {"web/console-web/service_spec.md"})
        self.assertTrue(val["passed"], val)

    def test_polyrepo_task_dir_prevents_false_orphan_db_record(self):
        poly = self.tmp / "poly_task_dir_orphan"
        ws_root = poly / ".ngpowers" / "workspaces"
        ws_root.mkdir(parents=True, exist_ok=True)

        # TASK-223: branch_name is feat/TASK-223_layout_toggle, worktree is polyrepo <ws>/<task_id>/web-ui
        (ws_root / "TASK-223" / "web-ui").mkdir(parents=True, exist_ok=True)
        (ws_root / "TASK-223" / "web-ui" / ".git").write_text("gitdir: ../../web-ui/.git/worktrees/TASK-223\n", encoding="utf-8")

        # TASK-224: empty <ws>/TASK-224 dir without any .git -> SHOULD report ORPHAN_DB_RECORD
        (ws_root / "TASK-224").mkdir(parents=True, exist_ok=True)

        # TASK-225: <ws>/TASK-225/.git directly -> should NOT report ORPHAN_DB_RECORD
        (ws_root / "TASK-225" / ".git").mkdir(parents=True, exist_ok=True)

        db_path = str(poly / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_path)
        db.init_task("TASK-223", "feat/TASK-223_layout_toggle")
        db.update_task_state("TASK-223", phase=3, status="in_progress")
        db.init_task("TASK-224", "feat/TASK-224_deleted_wt")
        db.update_task_state("TASK-224", phase=3, status="in_progress")
        db.init_task("TASK-225", "feat/TASK-225_direct_git")
        db.update_task_state("TASK-225", phase=3, status="in_progress")
        db.close()

        engine = diagnose_sdlc.SDLCDiagnosticEngine(db_path=db_path, project_root=str(poly))
        report = engine.run_diagnostics()
        orphan_tids = {a["task_id"] for a in report["anomalies"] if a["type"] == "ORPHAN_DB_RECORD"}
        self.assertNotIn("TASK-223", orphan_tids)
        self.assertNotIn("TASK-225", orphan_tids)
        self.assertIn("TASK-224", orphan_tids)


if __name__ == "__main__":
    unittest.main()

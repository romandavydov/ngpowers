#!/usr/bin/env python3
"""
Regression tests for 6 reproducible NGPowers v2.0 framework bugs:
1. Cursor .cursor/rules junction overwriting FRAMEWORK_ROOT/rules/ngpowers.mdc
2. change_risk.py --help crashing on unescaped '%' in argparse help string
3. profile_manager skipping depth-1 repos in repo_branches and depth-2 repos in _detect_default_git_branch
4. detect_spec_drift.py & validate_spec.py hanging on Rust target/ and polyrepo root master index
5. pre_commit_gate.py resolving .agents/state.db instead of .ngpowers/state.db and failing in polyrepos
6. diagnose_sdlc.py hardcoding .ngpowers/workspaces and ignoring polyrepo component git worktrees/branches
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from ngpowers.specs import detect_spec_drift
from ngpowers.sdlc import diagnose_sdlc
import ngpowers.cli.installer as install_agent_env
from ngpowers.quality import pre_commit_gate
from ngpowers.cli import profile_manager
from ngpowers.core import state_db
from ngpowers.specs import validate_spec


def _git(repo_dir: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _init_git_repo(repo_dir: Path, branch: str = "main", files: dict | None = None) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", branch], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo_dir, check=True)
    for rel, content in (files or {"README.md": "# init\n"}).items():
        fpath = repo_dir / rel
        fpath.parent.mkdir(parents=True, exist_ok=True)
        fpath.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "commit", "--no-verify", "-m", "init"], cwd=repo_dir, check=True, capture_output=True)


class TestPolyrepoAndCursorRegressions(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="ngp_6fixes_"))
        self.ng_home = self.tmp_dir / "ngpowers_home"
        self.ng_home.mkdir(parents=True, exist_ok=True)
        self._old_home = os.environ.get("NGPOWERS_HOME")
        os.environ["NGPOWERS_HOME"] = str(self.ng_home)

    def tearDown(self):
        if self._old_home is None:
            os.environ.pop("NGPOWERS_HOME", None)
        else:
            os.environ["NGPOWERS_HOME"] = self._old_home
        for root, dirs, _ in os.walk(self.tmp_dir, topdown=False):
            for d in dirs:
                p = os.path.join(root, d)
                if install_agent_env.is_junction_or_symlink(p):
                    install_agent_env.remove_single_link(p)
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_bug1_cursor_rules_isolated_from_framework_and_migrates_legacy_junction(self):
        fw_mdc = ROOT / "rules" / "ngpowers.mdc"
        fw_rules_md = ROOT / "rules" / "ngpowers" / "RULES.md"
        original_fw_mdc = fw_mdc.read_text(encoding="utf-8")
        self.assertNotIn(install_agent_env.MARKER_START, original_fw_mdc)
        self.assertNotIn(install_agent_env.MARKER_END, original_fw_mdc)

        proj = self.tmp_dir / "cursor_iso_proj"
        _init_git_repo(proj, branch="main")

        # Simulate legacy broken installation where .cursor/rules is a junction to FRAMEWORK_ROOT/rules
        legacy_cursor_rules = proj / ".cursor" / "rules"
        install_agent_env.create_symlink(str(ROOT / "rules"), str(legacy_cursor_rules), is_dir=True)
        self.assertTrue(install_agent_env.is_junction_or_symlink(str(legacy_cursor_rules)))

        # Direct upsert/strip must refuse/skip writing through symlink/junction into FRAMEWORK_ROOT
        with self.assertRaises(RuntimeError):
            install_agent_env.upsert_entry_doc(str(legacy_cursor_rules / "ngpowers.mdc"), "blocked")
        install_agent_env.strip_entry_doc(str(legacy_cursor_rules / "ngpowers.mdc"))
        self.assertEqual(fw_mdc.read_text(encoding="utf-8"), original_fw_mdc)

        # Install with cursor -> must unlink legacy junction, create real .cursor/rules, link ngpowers subdir, and materialize ngpowers.mdc
        res = install_agent_env.install_ngpowers(
            str(proj),
            selected_envs=["cursor"],
            install_cli=False,
            preset="pdlc-lite",
            quiet=True,
        )
        self.assertEqual(res["status"], "success")
        self.assertTrue(legacy_cursor_rules.is_dir())
        self.assertFalse(install_agent_env.is_junction_or_symlink(str(legacy_cursor_rules)))

        ng_sub = legacy_cursor_rules / "ngpowers"
        self.assertTrue(install_agent_env.is_junction_or_symlink(str(ng_sub)))
        self.assertTrue((ng_sub / "RULES.md").is_file())

        local_mdc = legacy_cursor_rules / "ngpowers.mdc"
        self.assertTrue(local_mdc.is_file())
        self.assertFalse(install_agent_env.is_junction_or_symlink(str(local_mdc)))
        local_txt = local_mdc.read_text(encoding="utf-8")
        self.assertIn("# NGPowers Framework Rules", local_txt)
        self.assertIn(install_agent_env.MARKER_START, local_txt)
        self.assertIn("pdlc_depth=lite", local_txt)

        # Framework rules/ngpowers.mdc must remain completely untouched
        self.assertEqual(fw_mdc.read_text(encoding="utf-8"), original_fw_mdc)
        self.assertTrue(fw_rules_md.is_file())

        # Custom user rule in .cursor/rules must survive update and uninstall
        custom_rule = legacy_cursor_rules / "team-custom.mdc"
        custom_rule.write_text("# Team Rule\nKeep me.\n", encoding="utf-8")

        install_agent_env.update_ngpowers(
            str(proj),
            selected_envs=["cursor"],
            preset="pdlc-standard",
            quiet=True,
        )
        self.assertIn("pdlc_depth=standard", local_mdc.read_text(encoding="utf-8"))
        self.assertEqual(fw_mdc.read_text(encoding="utf-8"), original_fw_mdc)
        self.assertTrue(custom_rule.is_file())

        # Uninstall cleans NGPowers files/links, preserves user rule and framework files
        install_agent_env.uninstall_ngpowers(str(proj))
        self.assertFalse(ng_sub.exists())
        self.assertFalse(local_mdc.exists())
        self.assertTrue(custom_rule.is_file())
        self.assertEqual(fw_mdc.read_text(encoding="utf-8"), original_fw_mdc)
        self.assertTrue(fw_rules_md.is_file())

        # Clean project without custom rules removes .cursor completely on uninstall
        clean_proj = self.tmp_dir / "cursor_clean_uninstall"
        _init_git_repo(clean_proj, branch="main")
        install_agent_env.install_ngpowers(
            str(clean_proj),
            selected_envs=["cursor"],
            install_cli=False,
            preset="pdlc-lite",
            quiet=True,
        )
        install_agent_env.uninstall_ngpowers(str(clean_proj))
        self.assertFalse((clean_proj / ".cursor").exists())
        self.assertEqual(fw_mdc.read_text(encoding="utf-8"), original_fw_mdc)

    def test_bug2_change_risk_help_with_escaped_percent(self):
        env = os.environ.copy()
        env["FRAMEWORK_ROOT"] = str(ROOT)
        env["PYTHONUTF8"] = "1"
        for cmd in (
            [sys.executable, "-m", "ngpowers.ops.change_risk", "--help"],
            [sys.executable, "-m", "ngpowers", "change", "--help"],
        ):
            proc = subprocess.run(cmd, cwd=self.tmp_dir, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.assertEqual(proc.returncode, 0, f"Help command failed: {cmd}\n{proc.stderr}")
            self.assertIn("--observed-error-rate", proc.stdout)
            self.assertIn("(%)", proc.stdout)

    def test_bug3_profile_manager_detects_depth1_and_depth2_polyrepo_branches(self):
        poly = self.tmp_dir / "polyrepo_branches"
        poly.mkdir(parents=True, exist_ok=True)
        _init_git_repo(poly / "docs", branch="master")
        _init_git_repo(poly / "devops", branch="develop")
        _init_git_repo(poly / "proto", branch="main")
        _init_git_repo(poly / "services" / "edge-exchange", branch="develop")
        _init_git_repo(poly / "services" / "billing-core", branch="develop")

        detected = profile_manager.detect_repo_profile(str(poly))
        self.assertTrue(detected["has_git"])
        self.assertEqual(detected["default_branch"], "develop")
        self.assertEqual(detected["repo_branches"].get("docs"), "master")
        self.assertEqual(detected["repo_branches"].get("devops"), "develop")
        self.assertEqual(detected["repo_branches"].get("proto"), "main")
        self.assertEqual(detected["repo_branches"].get("services/edge-exchange"), "develop")
        self.assertEqual(detected["repo_branches"].get("services/billing-core"), "develop")

        # Verify install_ngpowers applies per-component target_branch from depth-1 & depth-2 repos
        (poly / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (poly / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\n"
            "components:\n"
            "  docs:\n"
            "    path: docs\n"
            "  proto:\n"
            "    path: ./proto\n"
            "  edge:\n"
            "    path: services/edge-exchange\n",
            encoding="utf-8",
        )
        install_agent_env.install_ngpowers(
            str(poly),
            selected_envs=["antigravity"],
            install_cli=False,
            preset="pdlc-lite",
            quiet=True,
        )
        import yaml
        cfg = yaml.safe_load((poly / ".ngpowers" / "config.yml").read_text(encoding="utf-8"))
        self.assertEqual(cfg["components"]["docs"]["target_branch"], "master")
        self.assertEqual(cfg["components"]["proto"]["target_branch"], "main")
        self.assertEqual(cfg["components"]["edge"]["target_branch"], "develop")

    def test_bug4_detect_spec_drift_and_validate_spec_ignore_target_and_polyrepo(self):
        poly = self.tmp_dir / "poly_rust_drift"
        poly.mkdir(parents=True, exist_ok=True)

        # Workspace master index at root (no root .git)
        (poly / "service_spec.md").write_text(
            "---\nid: ws-master\ntype: workspace_index\n---\n"
            "# Workspace Master Index\n"
            "- [rust-svc](file:///services/rust-svc/service_spec.md)\n",
            encoding="utf-8",
        )

        # Child rust git repository with heavy build/cache directories
        rust_svc = poly / "services" / "rust-svc"
        _init_git_repo(
            rust_svc,
            branch="main",
            files={
                "Cargo.toml": "[package]\nname = 'rust-svc'\nversion = '0.1.0'\n",
                "src/main.rs": "fn main() {}\n",
                "service_spec.md": (
                    "---\nservice: rust-svc\nrevision: 1.0.0\n---\n"
                    "# Rust Service\n\n"
                    "## 6. Сценарии поведения системы (Living BDD Baseline)\n\n"
                    "- [main.rs](file:///services/rust-svc/src/main.rs)\n"
                ),
            },
        )
        # Child git repo without service_spec.md should also be skipped by root master index
        other_svc = poly / "services" / "other-svc"
        _init_git_repo(other_svc, branch="main", files={"src/lib.rs": "pub fn x() {}\n"})

        # Populate target/, .venv/, cache, bin/, obj/, vendor/, dist/, build/ with code & fake specs
        ignored_noise = [
            rust_svc / "target" / "debug" / "deps" / "generated.rs",
            rust_svc / "target" / "debug" / "service_spec.md",
            rust_svc / ".venv" / "lib" / "site.py",
            rust_svc / ".mypy_cache" / "cached.py",
            rust_svc / ".ruff_cache" / "ruff.py",
            rust_svc / ".pytest_cache" / "p.py",
            rust_svc / "bin" / "out.cs",
            rust_svc / "obj" / "tmp.cs",
            rust_svc / "vendor" / "dep.go",
            rust_svc / "dist" / "bundle.js",
            rust_svc / "build" / "artifact.js",
            rust_svc / "build" / "bad.spec.md",
        ]
        for p in ignored_noise:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("# noisy build artifact\n", encoding="utf-8")

        val_res = validate_spec.validate_all_specs(project_root=str(poly), strict=True)
        checked_files = {r["file"] for r in val_res["results"]}
        self.assertIn("services/rust-svc/service_spec.md", checked_files)
        self.assertFalse(any("target/" in f or "build/" in f for f in checked_files))

        drift_res = detect_spec_drift.detect_all_spec_drift(str(poly))
        by_spec = {r["spec_file"]: r for r in drift_res["results"]}
        self.assertIn("service_spec.md", by_spec)
        self.assertIn("services/rust-svc/service_spec.md", by_spec)

        root_entry = by_spec["service_spec.md"]
        self.assertEqual(root_entry["unpointed_code_files"], [])
        self.assertEqual(root_entry["newer_code_files"], [])

        rust_entry = by_spec["services/rust-svc/service_spec.md"]
        self.assertEqual(rust_entry["unpointed_code_files"], [])
        self.assertEqual(rust_entry["broken_pointers"], [])

        # Modify main.rs in a newer commit in rust-svc and verify get_git_commit_time uses rust_svc as cwd
        (rust_svc / "src" / "main.rs").write_text("fn main() { println!(\"v2\"); }\n", encoding="utf-8")
        _git(rust_svc, "add", "src/main.rs")
        env_git = os.environ.copy()
        env_git["GIT_AUTHOR_DATE"] = "2030-01-01T00:00:00Z"
        env_git["GIT_COMMITTER_DATE"] = "2030-01-01T00:00:00Z"
        subprocess.run(
            ["git", "commit", "--no-verify", "-m", "feat: update main"],
            cwd=rust_svc,
            env=env_git,
            check=True,
            capture_output=True,
        )
        drift_after = detect_spec_drift.detect_all_spec_drift(str(poly))
        rust_after = next(r for r in drift_after["results"] if r["spec_file"] == "services/rust-svc/service_spec.md")
        self.assertIn("services/rust-svc/src/main.rs", rust_after["newer_code_files"])

    def test_bug5_pre_commit_gate_prefers_ngpowers_db_over_agents_and_works_in_polyrepo(self):
        # Case A: .agents directory exists alongside .ngpowers (Antigravity) -> must still query .ngpowers/state.db
        mono = self.tmp_dir / "mono_agents_db"
        _init_git_repo(mono, branch="feat/GATE-1", files={"app.py": "x = 1\n"})
        (mono / ".agents").mkdir(parents=True, exist_ok=True)
        (mono / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (mono / ".ngpowers" / "config.yml").write_text("version: '2.0'\ngit:\n  target_branch: main\n", encoding="utf-8")
        db_mono = state_db.StateDB(str(mono / ".ngpowers" / "state.db"))
        db_mono.init_task("GATE-1", "feat/GATE-1")
        db_mono.add_defect("GATE-1", "app.py", 1, "Unresolved bug in state.db")
        db_mono.close()

        (mono / "app.py").write_text("x = 2\n", encoding="utf-8")
        _git(mono, "add", "app.py")

        clean_env = {k: v for k, v in os.environ.items() if k != "PROJECT_ROOT"}
        clean_env["FRAMEWORK_ROOT"] = str(ROOT)
        clean_env["PYTHONUTF8"] = "1"
        proc_mono = subprocess.run(
            [sys.executable, "-m", "ngpowers.quality.pre_commit_gate"],
            cwd=mono,
            env=clean_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertNotEqual(proc_mono.returncode, 0)
        self.assertIn("Unresolved bug in state.db", proc_mono.stderr)

        # Case B: Polyrepo without root .git; commit runs inside services/edge-exchange/.git
        poly = self.tmp_dir / "poly_gate"
        poly.mkdir(parents=True, exist_ok=True)
        (poly / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (poly / ".agents").mkdir(parents=True, exist_ok=True)
        (poly / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\ngovernance:\n  fail_mode: closed\ngit:\n  target_branch: main\n",
            encoding="utf-8",
        )
        edge = poly / "services" / "edge-exchange"
        _init_git_repo(edge, branch="feat/POLY-GATE", files={"src/lib.rs": "pub fn ok() -> i32 { 1 }\n"})

        # B1: Open defect in root .ngpowers/state.db blocks commit inside child repo
        db_poly = state_db.StateDB(str(poly / ".ngpowers" / "state.db"))
        db_poly.init_task("POLY-GATE", "feat/POLY-GATE")
        db_poly.add_defect("POLY-GATE", "src/lib.rs", 1, "Polyrepo QA defect")
        db_poly.close()

        (edge / "src" / "lib.rs").write_text("pub fn ok() -> i32 { 2 }\n", encoding="utf-8")
        _git(edge, "add", "src/lib.rs")
        proc_poly_defect = subprocess.run(
            [sys.executable, "-m", "ngpowers.quality.pre_commit_gate"],
            cwd=edge,
            env=clean_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertNotEqual(proc_poly_defect.returncode, 0)
        self.assertIn("Polyrepo QA defect", proc_poly_defect.stderr)

        # B2: Resolve DB defect, stage secret in child repo -> CISO scanner checks child repo file and blocks
        db_poly = state_db.StateDB(str(poly / ".ngpowers" / "state.db"))
        db_poly.run_query("UPDATE defects SET status = 'resolved' WHERE task_id = 'POLY-GATE';", commit=True)
        db_poly.close()
        (edge / "src" / "lib.rs").write_text('pub const AWS_KEY: &str = "AKIA1234567890ABCDEF";\n', encoding="utf-8")
        _git(edge, "add", "src/lib.rs")
        proc_poly_sec = subprocess.run(
            [sys.executable, "-m", "ngpowers.quality.pre_commit_gate"],
            cwd=edge,
            env=clean_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertNotEqual(proc_poly_sec.returncode, 0)
        self.assertIn("CISO-A04-001", proc_poly_sec.stderr)

    def test_bug6_diagnose_sdlc_reads_workspace_dir_and_scans_polyrepo_components(self):
        poly = self.tmp_dir / "poly_diagnose"
        (poly / ".ngpowers").mkdir(parents=True, exist_ok=True)
        custom_ws_root = poly / ".custom_worktrees"
        custom_ws_root.mkdir(parents=True, exist_ok=True)

        edge = poly / "services" / "edge"
        _init_git_repo(edge, branch="develop", files={"README.md": "# Edge\n"})

        (poly / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\n"
            "git:\n"
            "  target_branch: develop\n"
            "worktrees:\n"
            "  workspace_dir: .custom_worktrees\n"
            "components:\n"
            "  edge:\n"
            "    path: services/edge\n"
            "    target_branch: develop\n",
            encoding="utf-8",
        )

        wt_active = custom_ws_root / "feat-poly-wt"
        wt_proc = _git(edge, "worktree", "add", "-b", "feat/POLY-WT", str(wt_active))
        self.assertEqual(wt_proc.returncode, 0, wt_proc.stderr)
        _git(edge, "branch", "merged-outside", "develop")

        orphan_dir = custom_ws_root / "orphan-wt"
        orphan_dir.mkdir(parents=True, exist_ok=True)

        db = state_db.StateDB(str(poly / ".ngpowers" / "state.db"))
        db.init_task("POLY-1", "feat/POLY-WT")
        db.close()

        engine = diagnose_sdlc.SDLCDiagnosticEngine(project_root=str(poly))
        self.assertEqual(os.path.abspath(engine.workspaces_dir), os.path.abspath(custom_ws_root))

        worktrees = engine.get_git_worktrees()
        wt_paths = {os.path.normcase(w["path"]) for w in worktrees}
        self.assertIn(os.path.normcase(os.path.abspath(edge)), wt_paths)
        self.assertIn(os.path.normcase(os.path.abspath(wt_active)), wt_paths)

        merged = engine.get_git_merged_branches()
        self.assertIn("merged-outside", merged)

        report = engine.run_diagnostics()
        anomaly_types = {a["type"]: a for a in report["anomalies"]}
        self.assertIn("ORPHAN_WORKTREE_DIR", anomaly_types)
        self.assertEqual(anomaly_types["ORPHAN_WORKTREE_DIR"]["branch"], "orphan-wt")
        self.assertNotIn("ORPHAN_DB_RECORD", anomaly_types)


if __name__ == "__main__":
    unittest.main()

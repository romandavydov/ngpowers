#!/usr/bin/env python3
"""
Unit tests for Task 5 (Diff-First Verify & Risk-Adaptive CISO):
1. Risk-Adaptive CISO: low-risk UI/CSS diff -> minimal/balanced; high-risk auth/trading/removed-controls -> maximum; fail-closed on missing ledger.
2. Diff-First validate_test_honesty: default CLI / diff_only=True ignores legacy broken tests while keeping sibling helper recognition, --full catches legacy violations.
3. Diff-First detect_spec_drift: diff_only=True / CLI default ignores legacy unpointed files while catching drift on changed files; --full catches legacy drift.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for rel_p in ("",):
    abs_p = str(ROOT / rel_p)
    if abs_p not in sys.path:
        sys.path.insert(0, abs_p)

import ngpowers.specs.detect_spec_drift as dsd
import ngpowers.security.surface_mapper as ssm
import ngpowers.security.validate_audit as vsa
import ngpowers.quality.validate_test_honesty as vth
from ngpowers.core.state_db import StateDB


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


class TestDiffFirstVerifyAndAdaptiveCiso(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_t5_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_risk_adaptive_ciso_low_risk_ui_diff_vs_high_risk_trading_diff(self):
        repo = self.tmp / "ciso_repo"
        (repo / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (repo / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\n"
            "project:\n  name: quant-test\n  type: monorepo\n  primary_language: rust\n"
            "git:\n  target_branch: master\n",
            encoding="utf-8",
        )
        _init_repo(
            repo,
            {
                "apps/web/styles.css": "body { color: #111; }\n",
                "services/trading/order_exec.rs": "pub fn submit() -> bool { true }\n",
            },
        )
        db_path = str(repo / ".ngpowers" / "state.db")
        StateDB(db_path)

        # 1. Low-risk pure CSS/UI branch -> risk_profile="low", recommended_strictness="minimal"
        _git(repo, "checkout", "-b", "feat/ui-tweak")
        (repo / "apps" / "web" / "styles.css").write_text("body { color: #222; }\n", encoding="utf-8")
        surf_low = ssm.build_security_surface(project_root=str(repo), base_ref="master", diff_only=True)
        self.assertEqual(surf_low["summary"]["scan_mode"], "differential")
        self.assertEqual(surf_low["summary"]["risk_profile"], "low")
        self.assertEqual(surf_low["summary"]["recommended_strictness"], "minimal")

        res_low = vsa.validate_security_audit(
            report={"findings": [], "missing_scanners": [{"tool": "semgrep"}]},
            ledger=surf_low,
            task_id="TASK-201",
            strictness="adaptive",
            project_root=str(repo),
            db_path=db_path,
        )
        self.assertEqual(res_low["verdict"], "PASSED", res_low)
        self.assertEqual(res_low["strictness"], "minimal")
        self.assertEqual(res_low["strictness_reason"], "adaptive_minimal_from_differential_ledger")

        # 2. High-risk trading path diff -> risk_profile="high", recommended_strictness="maximum"
        _git(repo, "checkout", "master")
        _git(repo, "checkout", "-b", "feat/order-exec")
        (repo / "services" / "trading" / "order_exec.rs").write_text(
            "pub fn submit(amt: u64) -> bool { amt > 0 }\n", encoding="utf-8"
        )
        surf_high = ssm.build_security_surface(project_root=str(repo), base_ref="master", diff_only=True)
        self.assertEqual(surf_high["summary"]["risk_profile"], "high")
        self.assertEqual(surf_high["summary"]["recommended_strictness"], "maximum")
        self.assertIn("services/trading/order_exec.rs", surf_high["summary"]["high_risk_paths_touched"])

        # Adaptive blocks incomplete audit on high-risk path
        res_high = vsa.validate_security_audit(
            report={"findings": [], "missing_scanners": [{"tool": "semgrep"}]},
            ledger=surf_high,
            task_id="TASK-202",
            strictness="adaptive",
            project_root=str(repo),
            db_path=db_path,
        )
        self.assertEqual(res_high["strictness"], "maximum")
        self.assertEqual(res_high["verdict"], "BLOCKED")

        # 3. Fail-closed to maximum when no differential ledger is provided
        res_fc = vsa.validate_security_audit(
            report={"findings": [], "missing_scanners": [{"tool": "semgrep"}]},
            ledger=None,
            task_id="TASK-203",
            strictness="adaptive",
            project_root=str(repo),
            db_path=db_path,
        )
        self.assertEqual(res_fc["strictness"], "maximum")
        self.assertEqual(res_fc["strictness_reason"], "adaptive_fail_closed_no_diff_ledger")
        self.assertEqual(res_fc["verdict"], "BLOCKED")

    def test_diff_first_validate_test_honesty_preserves_sibling_helpers(self):
        repo = self.tmp / "honesty_repo"
        (repo / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (repo / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\ngit:\n  target_branch: master\n",
            encoding="utf-8",
        )
        _init_repo(
            repo,
            {
                "legacy/bad_test.go": (
                    "package legacy\nimport \"testing\"\n"
                    "func TestEmpty(t *testing.T) { _ = 1 }\n"
                ),
                "svc/helpers_test.go": (
                    "package svc\nimport \"testing\"\n"
                    "func assertPositive(t *testing.T, v int) { if v <= 0 { t.Fatal(\"bad\") } }\n"
                ),
            },
        )

        # Feature branch adds clean svc/new_test.go calling helper from sibling helpers_test.go
        _git(repo, "checkout", "-b", "feat/clean-test")
        (repo / "svc" / "new_test.go").write_text(
            "package svc\nimport \"testing\"\n"
            "func TestGood(t *testing.T) { assertPositive(t, 5) }\n",
            encoding="utf-8",
        )

        diff_res = vth.run_audit(str(repo), [], diff_only=True, base_ref="master")
        self.assertEqual(diff_res["scan_mode"], "diff")
        self.assertEqual(diff_res["scanned_go_test_files"], 1)
        self.assertTrue(diff_res["passed"], diff_res)

        full_res = vth.run_audit(str(repo), [], diff_only=False)
        self.assertEqual(full_res["scan_mode"], "full")
        self.assertFalse(full_res["passed"])
        self.assertTrue(any(v["file"] == "legacy/bad_test.go" for v in full_res["violations"]))

        # CLI defaults to diff-first when branch has changes, --full scans everything
        cp_def = subprocess.run(
            [sys.executable, "-m", "ngpowers.quality.validate_test_honesty", "--root", str(repo), "--base", "master", "--json"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
        )
        self.assertEqual(cp_def.returncode, 0, cp_def.stdout + cp_def.stderr)
        self.assertEqual(json.loads(cp_def.stdout)["scan_mode"], "diff")

        cp_full = subprocess.run(
            [sys.executable, "-m", "ngpowers.quality.validate_test_honesty", "--root", str(repo), "--full", "--json"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
        )
        self.assertEqual(cp_full.returncode, 1)
        self.assertEqual(json.loads(cp_full.stdout)["scan_mode"], "full")

    def test_diff_first_detect_spec_drift_ignores_legacy_unpointed_files(self):
        repo = self.tmp / "drift_repo"
        (repo / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (repo / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\ngit:\n  target_branch: master\ncomponents:\n  api:\n    path: api\n    spec: service_spec.md\n",
            encoding="utf-8",
        )
        _init_repo(
            repo,
            {
                "api/legacy.py": "def old(): pass\n",
                "api/service_spec.md": "# API Spec\n\nExisting spec.\n",
            },
        )

        # Feature branch adds api/new_endpoint.py AND links it in api/service_spec.md
        _git(repo, "checkout", "-b", "feat/new-endpoint")
        (repo / "api" / "new_endpoint.py").write_text("def handle(): return 200\n", encoding="utf-8")
        (repo / "api" / "service_spec.md").write_text(
            "# API Spec\n\n- [new_endpoint.py](file:///api/new_endpoint.py)\n",
            encoding="utf-8",
        )
        _git(repo, "add", "-A")
        _git(repo, "commit", "-m", "add new endpoint and spec pointer")

        diff_res = dsd.detect_all_spec_drift(str(repo), diff_only=True, base_ref="master")
        self.assertEqual(diff_res["scan_mode"], "diff")
        self.assertFalse(diff_res["has_drift"], diff_res)

        full_res = dsd.detect_all_spec_drift(str(repo), diff_only=False)
        self.assertEqual(full_res["scan_mode"], "full")
        self.assertTrue(full_res["has_drift"])
        self.assertIn("api/legacy.py", full_res["results"][0]["unpointed_code_files"])

    def test_auto_diff_clean_polyrepo_does_not_fallback_to_full_and_catches_branch_changes(self):
        meta = self.tmp / "poly_clean"
        svc_a = meta / "svc_a"
        svc_b = meta / "svc_b"
        (meta / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (meta / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\n"
            "git:\n  target_branch: master\n"
            "components:\n"
            "  svc_a: { path: svc_a }\n"
            "  svc_b: { path: svc_b }\n",
            encoding="utf-8",
        )
        _init_repo(
            svc_a,
            {
                "tests/test_legacy_a.py": "import unittest\nclass A(unittest.TestCase):\n    def test_old(self): _ = 1\n",
                "README.md": "# svc_a\n",
            },
        )
        _init_repo(
            svc_b,
            {
                "tests/test_legacy_b.py": "import unittest\nclass B(unittest.TestCase):\n    def test_old(self): _ = 2\n",
            },
        )

        # 1. Clean merged polyrepo: diff_only="auto" must stay in diff mode (0 violations), NOT fall back to full
        auto_clean = vth.run_audit(str(meta), [], diff_only="auto")
        self.assertTrue(auto_clean["passed"], auto_clean)
        self.assertEqual(auto_clean["scan_mode"], "diff")
        self.assertEqual(auto_clean["total_violations"], 0)

        diff_clean = vth.run_audit(str(meta), [], diff_only=True)
        self.assertTrue(diff_clean["passed"], diff_clean)
        self.assertEqual(diff_clean["scan_mode"], "diff")
        self.assertEqual(diff_clean["total_violations"], 0)

        # Explicit --full still scans all legacy polyrepo files
        full_res = vth.run_audit(str(meta), [], diff_only=False)
        self.assertFalse(full_res["passed"])
        self.assertEqual(full_res["scan_mode"], "full")
        self.assertEqual(full_res["total_violations"], 2)

        # 2. Only docs modified on a task branch -> diff_only="auto" returns 0 violations in diff mode
        _git(svc_a, "checkout", "-b", "feat/docs-only")
        (svc_a / "README.md").write_text("# svc_a updated\n", encoding="utf-8")
        _git(svc_a, "add", "README.md")
        _git(svc_a, "commit", "-m", "docs update")

        auto_docs = vth.run_audit(str(meta), [], diff_only="auto")
        self.assertTrue(auto_docs["passed"], auto_docs)
        self.assertEqual(auto_docs["scan_mode"], "diff")
        self.assertEqual(auto_docs["total_violations"], 0)

        # 3. Dishonest test committed on task branch in svc_b -> caught in diff mode without touching svc_a legacy
        _git(svc_b, "checkout", "-b", "feat/bad-test")
        (svc_b / "tests" / "test_new_b.py").write_text(
            "import unittest\nclass NewB(unittest.TestCase):\n    def test_empty(self): _ = 3\n",
            encoding="utf-8",
        )
        _git(svc_b, "add", "tests/test_new_b.py")
        _git(svc_b, "commit", "-m", "add dishonest test")

        auto_bad = vth.run_audit(str(meta), [], diff_only="auto")
        self.assertFalse(auto_bad["passed"])
        self.assertEqual(auto_bad["scan_mode"], "diff")
        self.assertEqual(auto_bad["total_violations"], 1)
        self.assertEqual(auto_bad["violations"][0]["file"], "svc_b/tests/test_new_b.py")

        # 4. Non-git directory still falls back to full scan in diff_only="auto"
        non_git = self.tmp / "non_git_honesty"
        (non_git / "tests").mkdir(parents=True, exist_ok=True)
        (non_git / "tests" / "test_bad.py").write_text(
            "import unittest\nclass NG(unittest.TestCase):\n    def test_empty(self): _ = 1\n",
            encoding="utf-8",
        )
        auto_nongit = vth.run_audit(str(non_git), [], diff_only="auto")
        self.assertFalse(auto_nongit["passed"])
        self.assertEqual(auto_nongit["scan_mode"], "full")
        self.assertEqual(auto_nongit["total_violations"], 1)


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Regression tests for multi-repo support, CLI help handling, testing_tiers preservation,
Workspace Master Index validation, and spec drift detection.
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
import ngpowers.cli.installer as install_agent_env
import ngpowers.core.config as load_config
from ngpowers.cli import profile_manager
from ngpowers.specs import validate_spec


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


def _init_git_repo(repo_dir: Path, branch: str = "master") -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", branch], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo_dir), check=True)


def _run_cli(cwd: Path, *args: str, ng_home: str = "") -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["FRAMEWORK_ROOT"] = str(ROOT)
    env["PYTHONPATH"] = str(ROOT)
    env["PROJECT_ROOT"] = str(cwd)
    if ng_home:
        env["NGPOWERS_HOME"] = ng_home
    return subprocess.run(
        [sys.executable, "-m", "ngpowers", *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


class TestMultirepoAndCLIFixes(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_mr_fixes_"))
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

    def test_change_and_triage_help_flags_exit_zero(self):
        proj = self.tmp / "help_proj"
        proj.mkdir(parents=True, exist_ok=True)

        for flag in ("--help", "-h"):
            cp_chg = _run_cli(proj, "change", flag, ng_home=str(self.ng_home))
            self.assertEqual(cp_chg.returncode, 0, f"change {flag} failed: {cp_chg.stderr}")
            self.assertIn("Observed error rate (%)", cp_chg.stdout)

            cp_sec = _run_cli(proj, "triage-security", flag, ng_home=str(self.ng_home))
            self.assertEqual(cp_sec.returncode, 0, f"triage-security {flag} failed: {cp_sec.stderr}")
            self.assertIn("usage: ngpowers triage-security", cp_sec.stdout.lower())
            self.assertNotIn("vulnerabilities_found", cp_sec.stdout)

            cp_db = _run_cli(proj, "triage-db", flag, ng_home=str(self.ng_home))
            self.assertEqual(cp_db.returncode, 0, f"triage-db {flag} failed: {cp_db.stderr}")
            self.assertIn("usage: ngpowers triage-db", cp_db.stdout.lower())
            self.assertNotIn("No SQL migration files found", cp_db.stdout)

    def test_update_preserves_user_testing_tiers_and_detects_multirepo_components(self):
        ws = self.tmp / "demo-ngpowers"
        ext_repo = self.tmp / "demo-platform"
        _init_git_repo(ext_repo, branch="master")

        svc_dir = ext_repo / "services" / "admin-svc"
        ui_dir = ext_repo / "web" / "web-ui"
        e2e_dir = ext_repo / "test" / "e2e"
        (svc_dir / "migrations").mkdir(parents=True)
        ui_dir.mkdir(parents=True)
        (e2e_dir / "qaapi").mkdir(parents=True)

        (svc_dir / "go.mod").write_text("module example.com/admin\ngo 1.22\n", encoding="utf-8")
        (svc_dir / "handler_test.go").write_text("package main\n", encoding="utf-8")
        (svc_dir / "migrations" / "001_init.sql").write_text("CREATE TABLE users(id INT);\n", encoding="utf-8")
        (ui_dir / "package.json").write_text('{"devDependencies": {"@playwright/test": "^1.40.0"}}', encoding="utf-8")
        (ui_dir / "playwright.config.ts").write_text("export default {};\n", encoding="utf-8")
        (e2e_dir / "qaapi" / "sim_test.go").write_text("package qaapi\n", encoding="utf-8")

        _git(ext_repo, "add", ".")
        _git(ext_repo, "commit", "-m", "init ext repo")

        ws.mkdir(parents=True, exist_ok=True)
        (ws / ".ngpowers").mkdir(parents=True, exist_ok=True)
        # First verify detection when config.yml has components (and missing path is safely ignored)
        cfg_payload = {
            "version": "2.0",
            "components": {
                "admin-svc": {"path": "../demo-platform/services/admin-svc", "spec": "service_spec.md"},
                "web-ui": {"path": "../demo-platform/web/web-ui", "spec": "service_spec.md"},
                "e2e": {"path": "../demo-platform/test/e2e", "spec": "service_spec.md"},
                "missing-comp": {"path": "../demo-platform/does-not-exist", "spec": "service_spec.md"},
            },
            "verify": {
                "testing_tiers": {
                    "unit": {"enabled": True, "min_coverage": 85.0},
                    "api_e2e": {"enabled": True, "path": "", "command": "go test ./qaapi/..."},
                    "ui_e2e": {"enabled": False, "path": "../demo-platform/web/web-ui", "command": "npx playwright test"},
                }
            },
        }
        (ws / ".ngpowers" / "config.yml").write_text(yaml.safe_dump(cfg_payload, sort_keys=False), encoding="utf-8")

        detected = profile_manager.detect_repo_profile(str(ws))
        self.assertEqual(detected["default_branch"], "master")
        self.assertTrue(detected["has_git"])
        self.assertIn("go", detected["detected_stacks"])
        self.assertIn("frontend", detected["detected_stacks"])
        self.assertIn("playwright-e2e", detected["detected_stacks"])
        self.assertIn("sql", detected["detected_stacks"])
        self.assertTrue(detected["detected_testing"]["unit"])
        self.assertTrue(detected["detected_testing"]["api_e2e"])
        self.assertTrue(detected["detected_testing"]["ui_e2e"])
        self.assertEqual(detected["repo_branches"].get("../demo-platform/services/admin-svc"), "master")

        # Update must preserve user-configured testing_tiers (enabled=True with empty path, and explicit enabled=False)
        upd = install_agent_env.update_ngpowers(
            str(ws),
            selected_envs=["cursor"],
            preset="e2e-strict",
            quiet=True,
        )
        self.assertEqual(upd["status"], "success")
        updated_cfg = load_config.load_config(str(ws))
        tiers = updated_cfg["verify"]["testing_tiers"]
        self.assertEqual(tiers["unit"]["min_coverage"], 85.0)
        self.assertTrue(tiers["api_e2e"]["enabled"])
        self.assertEqual(tiers["api_e2e"]["path"], "")
        self.assertEqual(tiers["api_e2e"]["command"], "go test ./qaapi/...")
        self.assertFalse(tiers["ui_e2e"]["enabled"])
        self.assertEqual(tiers["ui_e2e"]["path"], "../demo-platform/web/web-ui")
        # api_e2e.path was empty while e2e candidate exists -> verification item surfaced for user confirmation
        verif = upd.get("testing_tiers_verification") or []
        self.assertTrue(any(v["tier"] == "api_e2e" and v["reason"] == "unconfirmed_candidate" for v in verif), verif)

        # Fresh config without testing_tiers section falls back to multirepo auto-detection
        ws_fresh = self.tmp / "fresh-multirepo"
        (ws_fresh / ".ngpowers").mkdir(parents=True)
        (ws_fresh / ".ngpowers" / "config.yml").write_text(
            yaml.safe_dump({
                "version": "2.0",
                "components": {
                    "admin-svc": {"path": "../demo-platform/services/admin-svc"},
                    "web-ui": {"path": "../demo-platform/web/web-ui"},
                    "e2e": {"path": "../demo-platform/test/e2e"},
                },
            }, sort_keys=False),
            encoding="utf-8",
        )
        fresh_res = install_agent_env.install_ngpowers(str(ws_fresh), selected_envs=["cursor"], preset="e2e-strict", quiet=True)
        fresh_cfg = load_config.load_config(str(ws_fresh))
        self.assertTrue(fresh_cfg["verify"]["testing_tiers"]["api_e2e"]["enabled"])
        self.assertTrue(fresh_cfg["verify"]["testing_tiers"]["ui_e2e"]["enabled"])
        self.assertEqual(fresh_cfg["git"]["target_branch"], "master")
        fresh_verif = fresh_res.get("testing_tiers_verification") or []
        self.assertTrue(any(v["reason"] == "auto_detected_unconfirmed" for v in fresh_verif), fresh_verif)

    def test_validate_spec_workspace_master_index_and_multirepo_scan(self):
        ws = self.tmp / "ws-specs"
        ext_repo = self.tmp / "ext-services"
        svc_a = ext_repo / "services" / "svc-a"
        ui_b = ext_repo / "web" / "ui-b"
        (svc_a / "cmd").mkdir(parents=True)
        (ui_b / "src" / "app" / "[locale]").mkdir(parents=True)
        (svc_a / "cmd" / "main.go").write_text("package main\nfunc main() {}\n", encoding="utf-8")
        (ui_b / "src" / "app" / "[locale]" / "page.tsx").write_text("export default function Page() { return null; }\n", encoding="utf-8")

        (ws / ".ngpowers").mkdir(parents=True)
        (ws / ".ngpowers" / "config.yml").write_text(
            yaml.safe_dump({
                "version": "2.0",
                "components": {
                    "svc-a": {"path": "../ext-services/services/svc-a", "spec": "service_spec.md"},
                    "ui-b": {"path": "../ext-services/web/ui-b", "spec": "service_spec.md"},
                },
            }),
            encoding="utf-8",
        )

        # Legacy Workspace Master Index (no YAML frontmatter, no Section 6) must pass strict validation
        master_spec = ws / "service_spec.md"
        master_spec.write_text(
            "# Workspace Master Specification: Demo (Global Index)\n\n"
            "> Global specification index for this workspace (Workspace Master Specification).\n\n"
            "## 🧭 Component & Specification Map\n\n"
            f"* [Service A](file:///{(svc_a / 'service_spec.md').as_posix()})\n",
            encoding="utf-8",
        )

        # Component specs (valid Service A with Section 6, and bracketed Next.js route in UI-B)
        (svc_a / "service_spec.md").write_text(
            "---\nservice: svc-a\nversion: 1.0.0\n---\n\n"
            "# Living Specification: Service A\n\n"
            "## 2. Topology\n"
            "* [main.go](file:///cmd/main.go)\n\n"
            "## 🧪 6. System Behavior Scenarios (Living BDD Baseline)\n",
            encoding="utf-8",
        )
        (ui_b / "service_spec.md").write_text(
            "---\nservice: ui-b\nversion: 1.0.0\n---\n\n"
            "# Master Specification: UI-B\n\n"
            "## 2. Topology\n"
            "* [page.tsx](file:///src/app/[locale]/page.tsx)\n\n"
            "## 🧪 6. System Behavior Scenarios (Living BDD Baseline)\n",
            encoding="utf-8",
        )

        master_res = validate_spec.validate_spec_file(str(master_spec), project_root=str(ws), strict=True)
        self.assertTrue(master_res["passed"], f"Master index failed strict validation: {master_res['issues']}")
        self.assertFalse(any(i["rule"] == "MISSING_LIVING_BDD_SECTION" for i in master_res["issues"]))
        self.assertTrue(any(i["rule"] == "MISSING_FRONTMATTER" and i["severity"] == "warning" for i in master_res["issues"]))

        # Template-style Workspace Master Index with type: workspace_index passes with zero warnings/errors
        master_spec.write_text(
            "---\nid: SPEC-WORKSPACE-001\ntype: workspace_index\nversion: 1.0.0\nstatus: active\n---\n\n"
            "# Workspace Master Specification: Demo\n",
            encoding="utf-8",
        )
        typed_res = validate_spec.validate_spec_file(str(master_spec), project_root=str(ws), strict=True)
        self.assertTrue(typed_res["passed"], typed_res["issues"])
        self.assertEqual(typed_res["warning_count"], 0)

        # Non-root leaf component spec without Section 6 STILL fails even if titled "Master Specification"
        (ui_b / "service_spec.md").write_text(
            "# Master Specification: UI-B\n\n## 1. Overview\nNo Section 6.\n",
            encoding="utf-8",
        )
        leaf_bad = validate_spec.validate_spec_file(str(ui_b / "service_spec.md"), project_root=str(ws), strict=True)
        self.assertFalse(leaf_bad["passed"])
        self.assertTrue(any(i["rule"] == "MISSING_LIVING_BDD_SECTION" for i in leaf_bad["issues"]))

        # Restore valid Section 6 on ui-b and verify validate_all_specs scans root + external components
        (ui_b / "service_spec.md").write_text(
            "---\nservice: ui-b\nversion: 1.0.0\n---\n\n"
            "# UI-B\n\n"
            "* [page.tsx](file:///src/app/[locale]/page.tsx)\n\n"
            "## 🧪 6. System Behavior Scenarios (Living BDD Baseline)\n",
            encoding="utf-8",
        )
        all_res = validate_spec.validate_all_specs(project_root=str(ws), strict=True)
        self.assertEqual(all_res["checked_files"], 3)
        self.assertTrue(all_res["passed"], all_res["results"])

        # Template workspace_master_spec.md ships with workspace_index YAML frontmatter
        tmpl_txt = (ROOT / "templates" / "workspace_master_spec.md").read_text(encoding="utf-8")
        self.assertIn("type: workspace_index", tmpl_txt)

    def test_detect_spec_drift_ignores_scratch_and_scans_multirepo_with_comp_git_cwd(self):
        ws = self.tmp / "drift-ws"
        ext_repo = self.tmp / "ext-git-repo"
        _init_git_repo(ext_repo, branch="master")

        svc_a = ext_repo / "services" / "svc-a"
        svc_b = ext_repo / "services" / "svc-b"
        svc_a.mkdir(parents=True)
        svc_b.mkdir(parents=True)

        (svc_a / "handler.go").write_text("package svca\nfunc Run() {}\n", encoding="utf-8")
        (svc_a / "service_spec.md").write_text(
            "---\nservice: svc-a\n---\n# Svc A\n* [handler.go](file:///handler.go)\n",
            encoding="utf-8",
        )
        (svc_b / "worker.go").write_text("package svcb\nfunc Work() {}\n", encoding="utf-8")
        (svc_b / "service_spec.md").write_text(
            "---\nservice: svc-b\n---\n# Svc B\n* [worker.go](file:///worker.go)\n",
            encoding="utf-8",
        )

        # Commit code + specs at timestamp T0, ensuring spec is >= code timestamp
        env_t0 = os.environ.copy()
        env_t0["GIT_AUTHOR_DATE"] = "2026-11-01T10:00:00Z"
        env_t0["GIT_COMMITTER_DATE"] = "2026-11-01T10:00:00Z"
        _git(ext_repo, "add", ".", env=env_t0)
        _git(ext_repo, "commit", "-m", "initial commit", env=env_t0)

        # Workspace root is NOT a git repo, contains scratch/, .worktrees/, tmp/, docs/ with code-like files
        (ws / ".ngpowers").mkdir(parents=True)
        (ws / ".ngpowers" / "config.yml").write_text(
            yaml.safe_dump({
                "version": "2.0",
                "components": {
                    "svc-a": {"path": "../ext-git-repo/services/svc-a", "spec": "service_spec.md"},
                    "svc-b": {"path": "../ext-git-repo/services/svc-b", "spec": "service_spec.md"},
                },
            }),
            encoding="utf-8",
        )
        (ws / "scratch").mkdir()
        (ws / "scratch" / "probe.py").write_text("print('temp')\n", encoding="utf-8")
        (ws / ".worktrees").mkdir()
        (ws / ".worktrees" / "wt.py").write_text("x = 1\n", encoding="utf-8")
        (ws / "tmp").mkdir()
        (ws / "tmp" / "helper.go").write_text("package main\n", encoding="utf-8")
        (ws / "docs" / "active" / "TASK-1").mkdir(parents=True)
        (ws / "docs" / "active" / "TASK-1" / "migration.sql").write_text("SELECT 1;\n", encoding="utf-8")

        (ws / "service_spec.md").write_text(
            "# Workspace Master Specification: Demo (Global Index)\n\n"
            f"* [Svc A](file:///{(svc_a / 'service_spec.md').as_posix()})\n"
            f"* [Svc B](file:///{(svc_b / 'service_spec.md').as_posix()})\n",
            encoding="utf-8",
        )

        found_specs = detect_spec_drift.find_component_specs(str(ws))
        self.assertEqual(len(found_specs), 3)

        clean_drift = detect_spec_drift.detect_all_spec_drift(str(ws))
        self.assertEqual(clean_drift["total_specs_scanned"], 3)
        self.assertFalse(clean_drift["has_drift"], clean_drift)

        # Now commit a newer code file in svc-b (timestamp T0 + 1 hour) without updating svc-b/service_spec.md
        (svc_b / "worker.go").write_text("package svcb\nfunc Work() { println(1) }\n", encoding="utf-8")
        env_t1 = os.environ.copy()
        env_t1["GIT_AUTHOR_DATE"] = "2026-11-01T11:00:00Z"
        env_t1["GIT_COMMITTER_DATE"] = "2026-11-01T11:00:00Z"
        _git(ext_repo, "add", "services/svc-b/worker.go", env=env_t1)
        _git(ext_repo, "commit", "-m", "update worker", env=env_t1)

        drifted = detect_spec_drift.detect_all_spec_drift(str(ws))
        self.assertTrue(drifted["has_drift"])
        self.assertEqual(drifted["drifting_components_count"], 1)
        svc_b_res = next(r for r in drifted["results"] if "svc-b" in r["component_dir"])
        self.assertEqual(svc_b_res["newer_code_files_count"], 1)

    def test_detect_repo_profile_playwright_config_without_package_json(self):
        pw_only = self.tmp / "pw-config-only"
        pw_only.mkdir(parents=True, exist_ok=True)
        (pw_only / "playwright.config.ts").write_text("export default {};\n", encoding="utf-8")

        detected = profile_manager.detect_repo_profile(str(pw_only))
        self.assertIn("playwright-e2e", detected["detected_stacks"])
        self.assertTrue(detected["detected_testing"]["ui_e2e"])


if __name__ == "__main__":
    unittest.main()

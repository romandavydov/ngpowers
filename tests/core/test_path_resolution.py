#!/usr/bin/env python3
"""
Unit tests for robust path resolution, canonical task archiving, and multi-service spec discovery.
"""

import os
import sys
import unittest
import tempfile
import shutil

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from ngpowers.core.state_db import resolve_db_path, StateDB
from ngpowers.sdlc.archive_task import archive_task
from ngpowers.specs.detect_spec_drift import find_component_specs
from ngpowers.cli.installer import install_ngpowers, uninstall_ngpowers, is_junction_or_symlink
from ngpowers.core.config import get_framework_root, get_project_root
import subprocess
import json


class TestPathResolutionAndEcosystem(unittest.TestCase):
    def setUp(self):
        self.temp_root = tempfile.mkdtemp(prefix="ngp_test_path_")

    def tearDown(self):
        shutil.rmtree(self.temp_root, ignore_errors=True)

    def test_resolve_db_path_explicit(self):
        """Explicit db argument must always be respected and resolved to absolute path."""
        custom_db = os.path.join(self.temp_root, "custom", "custom.db")
        resolved = resolve_db_path(db_arg=custom_db)
        self.assertEqual(resolved, os.path.abspath(custom_db))

    def test_resolve_db_path_with_agents_folder(self):
        """When .agents exists in project_root, resolve_db_path must return path in .agents/state.db."""
        agents_dir = os.path.join(self.temp_root, ".agents")
        os.makedirs(agents_dir, exist_ok=True)
        resolved = resolve_db_path(project_root=self.temp_root)
        expected = os.path.join(self.temp_root, ".agents", "state.db")
        self.assertEqual(resolved, expected)

    def test_resolve_db_path_with_ngpowers_folder(self):
        """When .ngpowers exists in project_root, resolve_db_path must return path in .ngpowers/state.db."""
        ngpowers_dir = os.path.join(self.temp_root, ".ngpowers")
        os.makedirs(ngpowers_dir, exist_ok=True)
        resolved = resolve_db_path(project_root=self.temp_root)
        expected = os.path.join(self.temp_root, ".ngpowers", "state.db")
        self.assertEqual(resolved, expected)

    def test_resolve_db_path_arbitrary_repo_name(self):
        """Arbitrary repo names without 'ngpowers' substring must resolve cleanly without false assumptions."""
        random_repo = os.path.join(self.temp_root, "wrexham-arbitrary-service")
        os.makedirs(random_repo, exist_ok=True)
        resolved = resolve_db_path(project_root=random_repo)
        expected = os.path.join(random_repo, ".ngpowers", "state.db")
        self.assertEqual(resolved, expected)

    def test_archive_task_execution(self):
        """Canonical archive_task function must properly archive active task without path traversal errors."""
        # Setup mock active task directory
        active_task_dir = os.path.join(self.temp_root, "docs", "active", "TASK-ARCH-1")
        os.makedirs(active_task_dir, exist_ok=True)
        plan_file = os.path.join(active_task_dir, "plan.md")
        with open(plan_file, "w", encoding="utf-8") as f:
            f.write("# Archival Plan Content")

        # Setup state.db
        ngp_dir = os.path.join(self.temp_root, ".ngpowers")
        os.makedirs(ngp_dir, exist_ok=True)
        db_path = os.path.join(ngp_dir, "state.db")
        db = StateDB(db_path)
        db.init_task("TASK-ARCH-1", "feat/TASK-ARCH-1")
        db.set_artifact_dir("TASK-ARCH-1", "docs/active/TASK-ARCH-1")

        res = archive_task("TASK-ARCH-1", self.temp_root, db_path)
        self.assertEqual(res.get("status"), "success")

        # Verify old active dir is gone
        self.assertFalse(os.path.exists(active_task_dir))

        # Verify task is updated in DB
        task_st = db.get_task_status("TASK-ARCH-1")
        self.assertEqual(task_st.get("status"), "completed")
        self.assertEqual(task_st.get("current_phase"), 4)

    def test_detect_spec_drift_finds_all_spec_patterns(self):
        """find_component_specs must discover service_spec.md, frontend_spec.md, and *.spec.md."""
        services_dir = os.path.join(self.temp_root, "services", "auth")
        os.makedirs(services_dir, exist_ok=True)
        spec1 = os.path.join(services_dir, "auth_service.spec.md")
        with open(spec1, "w", encoding="utf-8") as f:
            f.write("# Auth Spec")

        legacy_spec = os.path.join(self.temp_root, "service_spec.md")
        with open(legacy_spec, "w", encoding="utf-8") as f:
            f.write("# Baseline Spec")

        specs = find_component_specs(self.temp_root)
        spec_basenames = [os.path.basename(s) for s in specs]
        self.assertIn("auth_service.spec.md", spec_basenames)
        self.assertIn("service_spec.md", spec_basenames)

    def test_external_project_install_junctions_and_cli_isolation(self):
        """
        End-to-end verification of Variant A (Editable CLI + Directory Junctions):
        1. Installs NGPowers into an external git repo.
        2. Verifies Directory Junctions are created (no file hardlinks) and Git hooks land in .git/hooks.
        3. Executes scripts via `python -m ngpowers`, `.agents/skills/...`, and `.ngpowers/scripts/...` with cwd=external_repo.
        4. Verifies state.db and config.yml are strictly isolated to external_repo and never leak to framework_root.
        """
        ext_repo = os.path.join(self.temp_root, "external-fintech-app")
        os.makedirs(os.path.join(ext_repo, ".git", "hooks"), exist_ok=True)

        res = install_ngpowers(ext_repo, selected_envs=["antigravity", "cursor"], install_cli=False)
        self.assertEqual(res.get("status"), "success")

        # 1. Verify Directory Junctions / Materialized Antigravity Copies (Windows) & preserve custom skills
        for sub in ("templates",):
            junction_path = os.path.join(ext_repo, ".agents", sub)
            self.assertTrue(os.path.exists(junction_path), f"Missing linked dir: {junction_path}")
            self.assertTrue(
                is_junction_or_symlink(junction_path),
                f"Expected Directory Junction/Symlink at {junction_path}",
            )
        self.assertFalse(os.path.exists(os.path.join(ext_repo, ".agents", "scripts")))
        self.assertFalse(os.path.exists(os.path.join(ext_repo, ".ngpowers", "scripts")))
        rules_dir = os.path.join(ext_repo, ".agents", "rules")
        rules_junction = os.path.join(rules_dir, "ngpowers")
        self.assertTrue(os.path.isdir(rules_dir), f"Missing rules dir: {rules_dir}")
        self.assertTrue(
            is_junction_or_symlink(rules_junction),
            f"Expected Directory Junction/Symlink at {rules_junction}",
        )
        cursor_skill_link = os.path.join(ext_repo, ".cursor", "skills", "ngpowers-coder")
        self.assertTrue(os.path.exists(cursor_skill_link), f"Missing cursor skill link: {cursor_skill_link}")
        self.assertTrue(
            is_junction_or_symlink(cursor_skill_link),
            f"Expected selective skill junction at {cursor_skill_link}",
        )
        ngp_skill_link = os.path.join(ext_repo, ".ngpowers", "skills", "ngpowers-coder")
        self.assertTrue(os.path.exists(ngp_skill_link), f"Missing .ngpowers skill link: {ngp_skill_link}")
        self.assertTrue(
            is_junction_or_symlink(ngp_skill_link),
            f"Expected selective skill junction at {ngp_skill_link}",
        )

        coder_skill_dir = os.path.join(ext_repo, ".agents", "skills", "ngpowers-coder")
        self.assertTrue(os.path.exists(coder_skill_dir), f"Missing Antigravity skill dir: {coder_skill_dir}")
        if sys.platform == "win32":
            self.assertTrue(os.path.isdir(coder_skill_dir))
            self.assertFalse(is_junction_or_symlink(coder_skill_dir))
            self.assertTrue(os.path.isfile(os.path.join(coder_skill_dir, "SKILL.md")))
            self.assertTrue(os.path.isfile(os.path.join(coder_skill_dir, ".ngpowers_managed")))
        else:
            self.assertTrue(
                is_junction_or_symlink(coder_skill_dir),
                f"Expected selective skill symlink at {coder_skill_dir}",
            )
        custom_skill_dir = os.path.join(ext_repo, ".agents", "skills", "my-custom-team-skill")
        os.makedirs(custom_skill_dir, exist_ok=True)
        with open(os.path.join(custom_skill_dir, "SKILL.md"), "w", encoding="utf-8") as cf:
            cf.write("---\nname: my-custom-team-skill\ndescription: Custom\n---\n")

        # 2. Verify Git pre-commit hook installed at .git/hooks/pre-commit (not .git/.git/hooks)
        hook_file = os.path.join(ext_repo, ".git", "hooks", "pre-commit")
        self.assertTrue(os.path.isfile(hook_file))
        self.assertFalse(os.path.exists(os.path.join(ext_repo, ".git", ".git")))

        # 3. Execute CLI command from external_repo: init-task
        cmd_cli = [
            sys.executable,
            "-m",
            "ngpowers",
            "state-db",
            "init-task",
            "--task",
            "EXT-777",
            "--branch",
            "feat/EXT-777",
        ]
        proc_cli = subprocess.run(cmd_cli, cwd=ext_repo, capture_output=True, text=True)
        self.assertEqual(proc_cli.returncode, 0, f"CLI failed: {proc_cli.stderr}")

        # 4. Execute CLI command `memory-bank` from external_repo
        cmd_skill = [
            sys.executable,
            "-m",
            "ngpowers",
            "memory-bank",
            "update",
            "--task",
            "EXT-777",
            "--focus",
            "verified_100_percent",
            "--json",
        ]
        proc_skill = subprocess.run(cmd_skill, cwd=ext_repo, capture_output=True, text=True)
        self.assertEqual(proc_skill.returncode, 0, f"CLI memory-bank failed: {proc_skill.stderr}")
        self.assertTrue(os.path.isfile(os.path.join(ext_repo, ".ngpowers", "memory_bank", "activeContext.md")))

        # 5. Execute `state-db` via `python -m ngpowers` from external_repo
        cmd_core = [sys.executable, "-m", "ngpowers", "state-db", "get-status", "--task", "EXT-777"]
        proc_core = subprocess.run(cmd_core, cwd=ext_repo, capture_output=True, text=True)
        self.assertEqual(proc_core.returncode, 0, f"CLI state-db failed: {proc_core.stderr}")
        status_data = json.loads(proc_core.stdout)
        self.assertEqual(status_data.get("task_id"), "EXT-777")

        # 6. Verify state.db was created inside ext_repo/.ngpowers/state.db and NOT in framework_root
        ext_db_path = os.path.join(ext_repo, ".ngpowers", "state.db")
        self.assertTrue(os.path.isfile(ext_db_path))

        # 7. Verify `python -m ngpowers doctor --json` in external_repo
        proc_doc = subprocess.run(
            [sys.executable, "-m", "ngpowers", "doctor", "--json"],
            cwd=ext_repo,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc_doc.returncode, 0, f"Doctor failed: {proc_doc.stderr}")
        doc_data = json.loads(proc_doc.stdout)
        self.assertEqual(doc_data.get("status"), "healthy")
        self.assertEqual(
            os.path.normcase(doc_data.get("project_root")),
            os.path.normcase(ext_repo),
        )
        self.assertNotEqual(
            os.path.normcase(doc_data.get("framework_root")),
            os.path.normcase(doc_data.get("project_root")),
        )
        env_links = next(
            c["environments"] for c in doc_data["checks"] if c.get("check") == "environment_links"
        )
        expected_agents_skills_mode = "materialized_copies" if sys.platform == "win32" else "selective_junctions"
        self.assertEqual(env_links[".agents"]["skills"], expected_agents_skills_mode)
        self.assertEqual(env_links[".cursor"]["skills"], "selective_junctions")

        # 8. Verify clean uninstallation preserves framework files, user custom skills, and target state.db
        un_res = uninstall_ngpowers(ext_repo)
        self.assertEqual(un_res.get("status"), "success")
        self.assertTrue(os.path.isfile(ext_db_path))
        self.assertTrue(os.path.isdir(os.path.join(get_framework_root(), "skills")))
        self.assertTrue(os.path.isfile(os.path.join(ext_repo, ".agents", "skills", "my-custom-team-skill", "SKILL.md")))
        self.assertFalse(os.path.exists(os.path.join(ext_repo, ".agents", "skills", "ngpowers-coder")))

    def test_deep_nested_project_and_subfolder_execution(self):
        """
        Verifies that when NGPowers is installed into a project at arbitrary folder nesting depth,
        and commands are executed from a deep sub-package inside that project (even with nested service_spec.md),
        FRAMEWORK_ROOT and PROJECT_ROOT never conflict.
        """
        nested_proj = os.path.join(self.temp_root, "company", "platform", "domains", "orders-monorepo")
        deep_subpkg = os.path.join(nested_proj, "services", "billing-svc", "internal", "handlers")
        os.makedirs(deep_subpkg, exist_ok=True)
        os.makedirs(os.path.join(nested_proj, ".git", "hooks"), exist_ok=True)

        # Create a component service_spec.md inside services/billing-svc to ensure it does not shadow nested_proj
        comp_spec = os.path.join(nested_proj, "services", "billing-svc", "service_spec.md")
        with open(comp_spec, "w", encoding="utf-8") as f:
            f.write("# Billing Component Spec\n")

        res = install_ngpowers(nested_proj, selected_envs=["antigravity"], install_cli=False)
        self.assertEqual(res.get("status"), "success")

        # Verify config.yml recorded both framework_root and project_root
        from ngpowers.core.config import load_config
        cfg = load_config(nested_proj)
        self.assertIn("paths", cfg)
        self.assertEqual(
            os.path.normcase(cfg["paths"]["framework_root"]),
            os.path.normcase(get_framework_root()),
        )
        self.assertEqual(
            os.path.normcase(cfg["paths"]["project_root"]),
            os.path.normcase(nested_proj.replace("\\", "/")),
        )

        # Run memory-bank via `python -m ngpowers` while CWD is deep inside services/billing-svc/internal/handlers
        proc = subprocess.run(
            [sys.executable, "-m", "ngpowers", "memory-bank", "update", "--task", "NEST-42", "--focus", "deep_cwd_test", "--json"],
            cwd=deep_subpkg,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, f"Execution from deep subpackage failed: {proc.stderr}")

        # Memory bank and state.db must be created in nested_proj/.ngpowers, NOT in services/billing-svc!
        self.assertTrue(os.path.isfile(os.path.join(nested_proj, ".ngpowers", "memory_bank", "activeContext.md")))
        self.assertFalse(os.path.exists(os.path.join(nested_proj, "services", "billing-svc", ".ngpowers")))

        uninstall_ngpowers(nested_proj)

    def test_resolve_testing_tiers_internal_external_missing_and_triage_plan(self):
        from ngpowers.core.config import resolve_testing_tiers, get_external_test_roots
        from ngpowers.cli.profile_manager import detect_repo_profile
        from ngpowers.quality import triage_qa

        app_dir = os.path.join(self.temp_root, "app-repo")
        sibling_ui = os.path.join(self.temp_root, "qa-ui-e2e")
        abs_api = os.path.join(self.temp_root, "qa-api-e2e")
        os.makedirs(os.path.join(app_dir, ".ngpowers"), exist_ok=True)
        os.makedirs(os.path.join(app_dir, ".git"), exist_ok=True)
        os.makedirs(os.path.join(sibling_ui, ".git"), exist_ok=True)
        os.makedirs(abs_api, exist_ok=True)

        # Config with sibling relative UI E2E (separate git repo) and absolute API E2E
        cfg_file = os.path.join(app_dir, ".ngpowers", "config.yml")
        with open(cfg_file, "w", encoding="utf-8") as f:
            f.write(
                'version: "2.0"\n'
                "verify:\n"
                '  default_execution_tier: "pr_gate"\n'
                "  testing_tiers:\n"
                "    unit: { enabled: true, min_coverage: 85 }\n"
                "    api_e2e:\n"
                "      enabled: true\n"
                f'      path: "{abs_api.replace(os.sep, "/")}"\n'
                '      repo_mode: "same_repo"\n'
                '      command: "pytest -q"\n'
                "    ui_e2e:\n"
                "      enabled: true\n"
                '      path: "../qa-ui-e2e"\n'
                '      repo_mode: "auto"\n'
                '      pr_command: "npx playwright test --grep \'{tags}\'"\n'
                '      release_command: "npx playwright test"\n'
            )

        tiers = resolve_testing_tiers(app_dir)
        self.assertEqual(tiers["default_execution_tier"], "pr_gate")
        self.assertEqual(tiers["unit"]["min_coverage"], 85.0)

        ui = tiers["ui_e2e"]
        self.assertTrue(ui["enabled"])
        self.assertTrue(ui["exists"])
        self.assertTrue(ui["is_external"])
        self.assertEqual(ui["repo_mode"], "separate_repo")
        self.assertEqual(os.path.normcase(ui["abs_path"]), os.path.normcase(os.path.abspath(sibling_ui)))
        self.assertEqual(os.path.normcase(ui["git_root"]), os.path.normcase(os.path.abspath(sibling_ui)))

        api = tiers["api_e2e"]
        self.assertTrue(api["enabled"])
        self.assertTrue(api["exists"])
        self.assertTrue(api["is_external"])
        self.assertEqual(api["repo_mode"], "same_repo")
        self.assertEqual(api["pr_command"], "pytest -q")
        self.assertEqual(api["release_command"], "pytest -q")

        ext_roots = get_external_test_roots(app_dir)
        self.assertEqual(len(ext_roots), 2)

        # triage_qa plans for PR with grep, PR without grep, and Release
        pr_plan = triage_qa.build_triage_plan("playwright", project_root=app_dir, grep="@smoke")
        self.assertEqual(pr_plan["status"], "ready")
        self.assertEqual(pr_plan["tier"], "pr")
        self.assertEqual(os.path.normcase(pr_plan["cwd"]), os.path.normcase(os.path.abspath(sibling_ui)))
        self.assertEqual(pr_plan["cmd"], ["npx", "playwright", "test", "--grep", "@smoke"])

        pr_empty = triage_qa.build_triage_plan("playwright", project_root=app_dir, grep="")
        self.assertEqual(pr_empty["cmd"], ["npx", "playwright", "test"])

        rel_plan = triage_qa.build_triage_plan("playwright", project_root=app_dir, tier="release")
        self.assertEqual(rel_plan["tier"], "release")
        self.assertEqual(rel_plan["cmd"], ["npx", "playwright", "test"])

        api_plan = triage_qa.build_triage_plan("api-e2e", project_root=app_dir)
        self.assertEqual(api_plan["status"], "ready")
        self.assertEqual(api_plan["cmd"], ["pytest", "-q"])

        # Missing configured path must block instead of silently falling back
        with open(cfg_file, "w", encoding="utf-8") as f:
            f.write(
                'version: "2.0"\n'
                "verify:\n"
                "  testing_tiers:\n"
                '    ui_e2e: { enabled: true, path: "../does-not-exist", command: "" }\n'
            )
        missing_tiers = resolve_testing_tiers(app_dir)
        self.assertFalse(missing_tiers["ui_e2e"]["exists"])
        self.assertTrue(missing_tiers["ui_e2e"]["is_external"])
        blocked_plan = triage_qa.build_triage_plan("playwright", project_root=app_dir)
        self.assertEqual(blocked_plan["status"], "blocked")

        # profile_manager detects testing paths while keeping booleans in detected_testing
        in_repo_e2e = os.path.join(app_dir, "tests", "e2e")
        os.makedirs(in_repo_e2e, exist_ok=True)
        with open(os.path.join(in_repo_e2e, "checkout.spec.ts"), "w", encoding="utf-8") as f:
            f.write("test('ok', () => {});\n")
        prof = detect_repo_profile(app_dir)
        self.assertIsInstance(prof["detected_testing"]["ui_e2e"], bool)
        self.assertTrue(prof["detected_testing"]["ui_e2e"])
        self.assertEqual(prof["detected_testing_paths"]["ui_e2e"], "tests/e2e")

    def test_get_component_test_roots_separated_from_e2e_tiers(self):
        from ngpowers.core.config import get_component_test_roots, get_external_test_roots

        meta_dir = os.path.join(self.temp_root, "meta-repo")
        sibling_svc = os.path.join(self.temp_root, "demo-platform", "services", "auth-svc")
        sibling_e2e = os.path.join(self.temp_root, "demo-platform", "test", "e2e")
        local_pkg = os.path.join(meta_dir, "packages", "shared")
        os.makedirs(os.path.join(meta_dir, ".ngpowers"), exist_ok=True)
        os.makedirs(sibling_svc, exist_ok=True)
        os.makedirs(sibling_e2e, exist_ok=True)
        os.makedirs(local_pkg, exist_ok=True)

        cfg_file = os.path.join(meta_dir, ".ngpowers", "config.yml")
        with open(cfg_file, "w", encoding="utf-8") as f:
            f.write(
                'version: "2.0"\n'
                "verify:\n"
                "  testing_tiers:\n"
                "    unit: { enabled: true, min_coverage: 80 }\n"
                "    api_e2e:\n"
                "      enabled: true\n"
                '      path: "../demo-platform/test/e2e"\n'
                "components:\n"
                '  core: { path: "." }\n'
                '  auth-svc: { path: "../demo-platform/services/auth-svc" }\n'
                '  shared: { path: "packages/shared" }\n'
                '  missing-svc: { path: "../demo-platform/services/missing-svc" }\n'
            )

        # E2E helper returns only verify.testing_tiers (not components)
        e2e_roots = get_external_test_roots(meta_dir)
        self.assertEqual(len(e2e_roots), 1)
        self.assertEqual(e2e_roots[0]["tier"], "api_e2e")

        # Component helper returns existing non-root components only
        comp_roots = get_component_test_roots(meta_dir)
        self.assertEqual([c["component"] for c in comp_roots], ["auth-svc", "shared"])
        self.assertTrue(comp_roots[0]["is_external"])
        self.assertFalse(comp_roots[1]["is_external"])
        self.assertEqual(comp_roots[0]["tier"], "unit")

        # Component filter works case-insensitively
        filtered = get_component_test_roots(meta_dir, components=["AUTH-SVC"])
        self.assertEqual([c["component"] for c in filtered], ["auth-svc"])

        # Disabling unit tier turns off component unit root discovery
        with open(cfg_file, "w", encoding="utf-8") as f:
            f.write(
                'version: "2.0"\n'
                "verify:\n"
                "  testing_tiers:\n"
                "    unit: { enabled: false }\n"
                "components:\n"
                '  auth-svc: { path: "../demo-platform/services/auth-svc" }\n'
            )
        self.assertEqual(get_component_test_roots(meta_dir), [])

    def test_inspect_testing_tier_path_and_embedded_frontend_detection(self):
        from ngpowers.core.config import inspect_testing_tier_path
        from ngpowers.cli.profile_manager import detect_repo_profile

        vitest_fe = os.path.join(self.temp_root, "vitest-fe")
        pw_dir = os.path.join(self.temp_root, "pw-e2e")
        empty_dir = os.path.join(self.temp_root, "empty-e2e")
        go_api = os.path.join(self.temp_root, "go-api")
        embedded_fe = os.path.join(self.temp_root, "embedded-fe")

        os.makedirs(vitest_fe, exist_ok=True)
        os.makedirs(pw_dir, exist_ok=True)
        os.makedirs(empty_dir, exist_ok=True)
        os.makedirs(go_api, exist_ok=True)
        os.makedirs(os.path.join(embedded_fe, ".ngpowers"), exist_ok=True)
        os.makedirs(os.path.join(embedded_fe, "e2e"), exist_ok=True)

        with open(os.path.join(vitest_fe, "package.json"), "w", encoding="utf-8") as f:
            f.write('{"dependencies": {"next": "16.0.0"}, "devDependencies": {"vitest": "^3.0.0"}}')
        with open(os.path.join(pw_dir, "package.json"), "w", encoding="utf-8") as f:
            f.write('{"devDependencies": {"@playwright/test": "^1.48.0"}}')
        with open(os.path.join(pw_dir, "playwright.config.ts"), "w", encoding="utf-8") as f:
            f.write("export default {};\n")
        with open(os.path.join(go_api, "go.mod"), "w", encoding="utf-8") as f:
            f.write("module example.com/qaapi\n")
        with open(os.path.join(go_api, "flow_test.go"), "w", encoding="utf-8") as f:
            f.write("package qaapi\n")

        res_vitest = inspect_testing_tier_path(vitest_fe, "ui_e2e")
        self.assertEqual(res_vitest["framework_status"], "mismatch")
        self.assertFalse(res_vitest["framework_valid"])
        self.assertEqual(res_vitest["unit_frameworks"], ["vitest"])

        res_pw = inspect_testing_tier_path(pw_dir, "ui_e2e")
        self.assertEqual(res_pw["framework_status"], "valid")
        self.assertTrue(res_pw["framework_valid"])
        self.assertIn("playwright", res_pw["detected_frameworks"])

        res_empty = inspect_testing_tier_path(empty_dir, "ui_e2e")
        self.assertEqual(res_empty["framework_status"], "unverified")
        self.assertFalse(res_empty["framework_valid"])

        res_api = inspect_testing_tier_path(go_api, "api_e2e")
        self.assertEqual(res_api["framework_status"], "valid")
        self.assertIn("gotest", res_api["detected_frameworks"])

        # Co-located UI E2E inside a frontend project should set embedded_in_frontend=True
        with open(os.path.join(embedded_fe, "package.json"), "w", encoding="utf-8") as f:
            f.write('{"dependencies": {"react": "^19.0.0"}, "devDependencies": {"@playwright/test": "^1.48.0", "vitest": "^3.0.0"}}')
        with open(os.path.join(embedded_fe, "e2e", "home.spec.ts"), "w", encoding="utf-8") as f:
            f.write("import { test, expect } from '@playwright/test';\n")
        prof = detect_repo_profile(embedded_fe)
        ui_cands = (prof.get("detected_testing_candidates") or {}).get("ui_e2e") or []
        self.assertTrue(any(c.get("embedded_in_frontend") for c in ui_cands), ui_cands)

    def test_state_init_task_uses_project_root_target_branch(self):
        tmp_proj = os.path.join(self.temp_root, "remote-branch-proj")
        other_cwd = os.path.join(self.temp_root, "other-cwd")
        os.makedirs(os.path.join(tmp_proj, ".ngpowers"), exist_ok=True)
        os.makedirs(other_cwd, exist_ok=True)
        with open(os.path.join(tmp_proj, ".ngpowers", "config.yml"), "w", encoding="utf-8") as f:
            f.write('version: "2.0"\ngit:\n  target_branch: "develop"\n')

        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "ngpowers",
                "state",
                "init-task",
                "--project-root",
                tmp_proj,
                "--task",
                "NGP-99",
            ],
            cwd=other_cwd,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, f"CLI init-task failed: {proc.stderr}")

        db_path = os.path.join(tmp_proj, ".ngpowers", "state.db")
        self.assertTrue(os.path.isfile(db_path))
        status = StateDB(db_path).get_task_status("NGP-99")
        self.assertEqual(status.get("branch_name"), "develop")


if __name__ == "__main__":
    unittest.main()

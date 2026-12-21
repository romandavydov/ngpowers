#!/usr/bin/env python3
"""
Unit tests for impact_analyzer.py (Monorepo blast radius & dependency propagation).
"""

import os
import sys
import unittest
import tempfile
import shutil
from unittest import mock

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from ngpowers.sdlc.impact_analyzer import ImpactAnalyzer


class TestImpactAnalyzer(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="ngp_test_impact_")
        self.analyzer = ImpactAnalyzer(project_root=self.temp_dir)

        # Setup mock monorepo structure:
        # services/auth-service (with specs/auth.spec.md, service_spec.md, and ignored node_modules)
        # services/billing-service (imports util/crypto)
        # services/noise-service (mentions crypto only in comment, not import, plus node_modules import)
        # util/crypto
        os.makedirs(os.path.join(self.temp_dir, "services", "auth-service", "specs"), exist_ok=True)
        with open(os.path.join(self.temp_dir, "services", "auth-service", "specs", "auth.spec.md"), "w", encoding="utf-8") as f:
            f.write("# Auth Spec")
        with open(os.path.join(self.temp_dir, "services", "auth-service", "service_spec.md"), "w", encoding="utf-8") as f:
            f.write("# Service Spec")
        os.makedirs(os.path.join(self.temp_dir, "services", "auth-service", "node_modules", "pkg"), exist_ok=True)
        with open(os.path.join(self.temp_dir, "services", "auth-service", "node_modules", "pkg", "service_spec.md"), "w", encoding="utf-8") as f:
            f.write("# Ignored")

        os.makedirs(os.path.join(self.temp_dir, "services", "billing-service"), exist_ok=True)
        with open(os.path.join(self.temp_dir, "services", "billing-service", "main.go"), "w", encoding="utf-8") as f:
            f.write('package main\nimport "myorg/util/crypto"\nfunc main() {}\n')

        os.makedirs(os.path.join(self.temp_dir, "services", "noise-service", "node_modules"), exist_ok=True)
        with open(os.path.join(self.temp_dir, "services", "noise-service", "main.py"), "w", encoding="utf-8") as f:
            f.write("# mentions crypto in a comment only\nx = 1\n")
        with open(os.path.join(self.temp_dir, "services", "noise-service", "node_modules", "dep.js"), "w", encoding="utf-8") as f:
            f.write('const c = require("util/crypto");\n')

        os.makedirs(os.path.join(self.temp_dir, "util", "crypto"), exist_ok=True)
        with open(os.path.join(self.temp_dir, "util", "crypto", "hash.go"), "w", encoding="utf-8") as f:
            f.write("package crypto\nfunc Hash() {}\n")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_direct_service_modification_and_spec_discovery(self):
        modified = ["services/auth-service/handler.go"]
        res = self.analyzer.analyze_impact(modified_files=modified)

        self.assertEqual(res.get("status"), "success")
        self.assertIn("auth-service", res.get("direct_services", []))
        self.assertEqual(res.get("risk_level"), "LOW")
        specs = res.get("affected_specs", [])
        self.assertTrue(any(s.endswith("auth.spec.md") for s in specs))
        self.assertTrue(any(s.endswith("services/auth-service/service_spec.md") for s in specs))
        self.assertFalse(any("node_modules" in s for s in specs))

        # Exact 2-segment path services/<name> resolves service name (kills >= 2 vs > 2)
        self.assertEqual(self.analyzer._get_service_name_from_path("services/auth-service"), "auth-service")
        self.assertIsNone(self.analyzer._get_service_name_from_path("README.md"))

    def test_shared_component_propagation_and_false_positive_filtering(self):
        modified = ["util/crypto/hash.go"]
        res = self.analyzer.analyze_impact(modified_files=modified)

        self.assertEqual(res.get("status"), "success")
        self.assertIn("crypto/hash.go", res.get("shared_modified", [])[0])
        # billing-service imports util/crypto; noise-service only has a comment and node_modules import
        self.assertIn("billing-service", res.get("indirect_services", []))
        self.assertNotIn("noise-service", res.get("indirect_services", []))
        self.assertEqual(res.get("risk_level"), "HIGH")

        # 2-char stem & dir must be skipped by len(t) > 2 filter (kills > 2 vs >= 2)
        self.assertEqual(self.analyzer._find_downstream_importers("ab/cd.go"), set())

    def test_get_diff_files_modes_and_fallback(self):
        fake_ok = mock.Mock(returncode=0, stdout="services\\auth-service\\a.go\n\n")
        fake_fail = mock.Mock(returncode=1, stdout="should_not_return.go\n")
        fake_empty = mock.Mock(returncode=0, stdout="   \n")

        # Non-HEAD diff_target appends target arg
        with mock.patch("ngpowers.sdlc.impact_analyzer.subprocess.run", return_value=fake_ok) as m_run:
            files = self.analyzer.get_diff_files(diff_target="origin/main", staged=False)
            self.assertEqual(files, ["services/auth-service/a.go"])
            called_cmd = m_run.call_args[0][0]
            self.assertEqual(called_cmd, ["git", "diff", "--name-only", "origin/main"])
            self.assertTrue(m_run.call_args[1]["capture_output"])
            self.assertTrue(m_run.call_args[1]["text"])
            self.assertFalse(m_run.call_args[1]["shell"])

        # HEAD diff_target does NOT append "HEAD"
        with mock.patch("ngpowers.sdlc.impact_analyzer.subprocess.run", return_value=fake_ok) as m_run:
            files = self.analyzer.get_diff_files(diff_target="HEAD", staged=False)
            self.assertEqual(files, ["services/auth-service/a.go"])
            self.assertEqual(m_run.call_args[0][0], ["git", "diff", "--name-only"])

        # Staged uses --cached
        with mock.patch("ngpowers.sdlc.impact_analyzer.subprocess.run", return_value=fake_ok) as m_run:
            files = self.analyzer.get_diff_files(staged=True)
            self.assertEqual(files, ["services/auth-service/a.go"])
            self.assertEqual(m_run.call_args[0][0], ["git", "diff", "--name-only", "--cached"])

        # Primary failure falls back to unstaged diff; both failing returns []
        with mock.patch("ngpowers.sdlc.impact_analyzer.subprocess.run", side_effect=[fake_fail, fake_ok]) as m_run:
            files = self.analyzer.get_diff_files(diff_target="origin/main")
            self.assertEqual(files, ["services/auth-service/a.go"])
            self.assertEqual(m_run.call_count, 2)

        with mock.patch("ngpowers.sdlc.impact_analyzer.subprocess.run", side_effect=[fake_empty, fake_fail]):
            self.assertEqual(self.analyzer.get_diff_files(diff_target="origin/main"), [])

    def test_tiered_pr_and_release_e2e_plans_with_external_paths(self):
        # 1. Disabled tiers produce no triage-qa commands
        res_disabled = self.analyzer.analyze_impact(modified_files=["services/auth-service/handler.go"])
        self.assertEqual(res_disabled["execution_tier_default"], "pr_gate")
        self.assertEqual(res_disabled["configured_e2e_paths"], {})
        self.assertFalse(any("triage-qa" in c for c in res_disabled["pr_recommended_tests"]))
        self.assertFalse(any("triage-qa" in c for c in res_disabled["release_recommended_tests"]))

        # 2. Add frontmatter id to auth.spec.md and configure external api_e2e + ui_e2e
        with open(os.path.join(self.temp_dir, "services", "auth-service", "specs", "auth.spec.md"), "w", encoding="utf-8") as f:
            f.write("---\nid: SPEC-AUTH-001\n---\n# Auth Spec\n")

        parent_dir = os.path.dirname(self.temp_dir)
        ext_api = os.path.join(parent_dir, "ngp_imp_ext_api")
        ext_ui = os.path.join(parent_dir, "ngp_imp_ext_ui")
        os.makedirs(ext_api, exist_ok=True)
        os.makedirs(ext_ui, exist_ok=True)
        self.addCleanup(lambda: shutil.rmtree(ext_api, ignore_errors=True))
        self.addCleanup(lambda: shutil.rmtree(ext_ui, ignore_errors=True))

        os.makedirs(os.path.join(self.temp_dir, ".ngpowers"), exist_ok=True)
        with open(os.path.join(self.temp_dir, ".ngpowers", "config.yml"), "w", encoding="utf-8") as f:
            f.write(
                'version: "2.0"\n'
                "verify:\n"
                '  default_execution_tier: "pr_gate"\n'
                "  testing_tiers:\n"
                '    api_e2e: { enabled: true, path: "../ngp_imp_ext_api", command: "pytest" }\n'
                '    ui_e2e: { enabled: true, path: "../ngp_imp_ext_ui", command: "npx playwright test" }\n'
            )

        res = self.analyzer.analyze_impact(modified_files=["services/auth-service/handler.go"])
        self.assertEqual(res["targeted_e2e_tags"], ["@smoke", "@spec:SPEC-AUTH-001"])
        self.assertTrue(res["configured_e2e_paths"]["api_e2e"]["is_external"])
        self.assertTrue(res["configured_e2e_paths"]["ui_e2e"]["is_external"])
        self.assertIn(
            'ngpowers triage-qa api-e2e --tier pr --grep "@smoke|@spec:SPEC-AUTH-001"',
            res["pr_recommended_tests"],
        )
        self.assertIn(
            'ngpowers triage-qa playwright --tier pr --grep "@smoke|@spec:SPEC-AUTH-001"',
            res["pr_recommended_tests"],
        )
        self.assertIn("ngpowers triage-qa api-e2e --tier release", res["release_recommended_tests"])
        self.assertIn("ngpowers triage-qa playwright --tier release", res["release_recommended_tests"])


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""
Unit tests for E2EGenerator (Playwright test stub generation).
"""

import os
import sys
import unittest
import tempfile
import shutil

# Ensure scripts and skills directories are in sys.path
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ngpowers.quality.e2e_generator import E2EGenerator


class TestE2EGenerator(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.generator = E2EGenerator(project_root=self.test_dir)

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_generate_playwright_test_file(self):
        spec_content = """---
id: SPEC-AUTH-001
title: User Authentication
version: 1.2.0
---

# Delta Spec

### [SCN-AUTH-001] Invalidate Session on Logout [ADDED]
- **Type:** E2E
- **Revision:** 1.2.0
- **Given** user is logged in
- **When** user clicks logout button
- **Then** user is redirected to /login

### [SCN-AUTH-002] Direct API Token Validation [ADDED]
- **Type:** Integration
- **Revision:** 1.2.0
- **Given** bearer token is expired
- **When** calling /api/v1/profile
- **Then** returns 401 Unauthorized
"""
        spec_path = os.path.join(self.test_dir, "auth.delta.md")
        with open(spec_path, "w", encoding="utf-8") as f:
            f.write(spec_content)

        out_file = os.path.join(self.test_dir, "tests", "e2e", "auth.spec.ts")
        res = self.generator.generate_for_spec(spec_path, output_file=out_file)

        self.assertEqual(res["status"], "success")
        self.assertEqual(res["generated_count"], 2)
        self.assertTrue(os.path.exists(out_file))

        with open(out_file, "r", encoding="utf-8") as f:
            content = f.read()

        # Check Playwright structure
        self.assertIn("import { test, expect } from '@playwright/test';", content)
        self.assertIn("test.describe('SPEC-AUTH-001:", content)

        # Check E2E test with { page }
        self.assertIn("test('SCN-AUTH-001: Invalidate Session on Logout', {", content)
        self.assertIn("tag: ['@spec:SPEC-AUTH-001', '@scenario:SCN-AUTH-001', '@rev:1.2.0']", content)
        self.assertIn("async ({ page }) => {", content)
        self.assertIn("// * Given user is logged in", content)

        # Check Integration test with { request }
        self.assertIn("test('SCN-AUTH-002: Direct API Token Validation', {", content)
        self.assertIn("tag: ['@spec:SPEC-AUTH-001', '@scenario:SCN-AUTH-002', '@rev:1.2.0']", content)
        self.assertIn("async ({ request }) => {", content)

    def test_append_scenarios_non_destructively(self):
        # 1. Existing test file with SCN-AUTH-001
        out_file = os.path.join(self.test_dir, "tests", "e2e", "auth.spec.ts")
        os.makedirs(os.path.dirname(out_file), exist_ok=True)
        initial_test = """import { test } from '@playwright/test';

test.describe('SPEC-AUTH-001: User Auth', () => {
  test('SCN-AUTH-001: Existing Test', {
    tag: ['@scenario:SCN-AUTH-001']
  }, async ({ page }) => {
    // Existing code
  });
});
"""
        with open(out_file, "w", encoding="utf-8") as f:
            f.write(initial_test)

        # 2. Delta spec with SCN-AUTH-001 and new SCN-AUTH-002
        spec_content = """---
id: SPEC-AUTH-001
version: 1.2.0
---
### [SCN-AUTH-001] Existing Test [ACTIVE]
- **Type:** E2E
- **Revision:** 1.2.0
- **Given** existing

### [SCN-AUTH-002] Brand New Scenario [ADDED]
- **Type:** E2E
- **Revision:** 1.2.0
- **Given** new condition
- **When** action
- **Then** outcome
"""
        spec_path = os.path.join(self.test_dir, "auth.delta.md")
        with open(spec_path, "w", encoding="utf-8") as f:
            f.write(spec_content)

        # 3. Generate
        res = self.generator.generate_for_spec(spec_path, output_file=out_file)
        self.assertEqual(res["generated_count"], 1)
        self.assertEqual(res["skipped_count"], 1)
        self.assertEqual(res["generated_scenarios"], ["SCN-AUTH-002"])
        self.assertEqual(res["skipped_scenarios"], ["SCN-AUTH-001"])

        with open(out_file, "r", encoding="utf-8") as f:
            final_content = f.read()

        # Both tests must exist
        self.assertIn("SCN-AUTH-001: Existing Test", final_content)
        self.assertIn("SCN-AUTH-002: Brand New Scenario", final_content)
        self.assertTrue(final_content.strip().endswith("});"))

    def test_skips_removed_and_deprecated_scenarios(self):
        spec_content = """---
id: SPEC-AUTH-001
version: 1.3.0
---
### [SCN-AUTH-001] Active Login [ACTIVE]
- **Type:** E2E
- **Revision:** 1.3.0
- **Given** user on login
- **When** submits valid form
- **Then** logged in

### [SCN-AUTH-002] Deleted Legacy Flow [REMOVED]
- **Type:** E2E
- **Revision:** 1.3.0

### [SCN-AUTH-003] Sunset Legacy Flow [DEPRECATED]
- **Type:** E2E
- **Revision:** 1.3.0
"""
        spec_path = os.path.join(self.test_dir, "auth.delta.md")
        with open(spec_path, "w", encoding="utf-8") as f:
            f.write(spec_content)

        out_file = os.path.join(self.test_dir, "tests", "e2e", "auth.spec.ts")
        res = self.generator.generate_for_spec(spec_path, output_file=out_file)
        self.assertEqual(res["generated_scenarios"], ["SCN-AUTH-001"])
        self.assertEqual(res["skipped_scenarios"], ["SCN-AUTH-002", "SCN-AUTH-003"])
        with open(out_file, "r", encoding="utf-8") as f:
            content = f.read()
        self.assertNotIn("SCN-AUTH-002", content)
        self.assertNotIn("SCN-AUTH-003", content)

    def test_placement_actions_and_external_tier_paths(self):
        app_dir = os.path.join(self.test_dir, "app")
        ext_ui = os.path.join(self.test_dir, "qa-ui-e2e")
        ext_api = os.path.join(self.test_dir, "qa-api-e2e")
        os.makedirs(os.path.join(app_dir, ".ngpowers"), exist_ok=True)
        os.makedirs(ext_ui, exist_ok=True)
        os.makedirs(ext_api, exist_ok=True)

        with open(os.path.join(app_dir, ".ngpowers", "config.yml"), "w", encoding="utf-8") as f:
            f.write(
                'version: "2.0"\n'
                "verify:\n"
                "  testing_tiers:\n"
                "    ui_e2e: { enabled: true, path: \"../qa-ui-e2e\" }\n"
                "    api_e2e: { enabled: true, path: \"../qa-api-e2e\" }\n"
            )

        gen = E2EGenerator(project_root=app_dir)
        self.assertEqual(
            os.path.normcase(gen.resolve_target_file("SPEC-CHK-01", test_type="E2E")),
            os.path.normcase(os.path.join(ext_ui, "spec-chk-01.spec.ts")),
        )
        self.assertEqual(
            os.path.normcase(gen.resolve_target_file("SPEC-CHK-01", test_type="API")),
            os.path.normcase(os.path.join(ext_api, "spec-chk-01.spec.ts")),
        )

        # Spec with 1 new E2E, 1 extend, 1 regression, 1 Unit, 1 Component -> only 1 stub generated in ext_ui
        mixed_spec = os.path.join(app_dir, "checkout.delta.md")
        with open(mixed_spec, "w", encoding="utf-8") as f:
            f.write(
                "---\nid: SPEC-CHK-01\nversion: 1.0.0\n---\n"
                "### [SCN-CHK-01] New Checkout Journey [ADDED]\n"
                "- **Type:** E2E\n- **Action:** new\n- **Given** cart\n\n"
                "### [SCN-CHK-02] Promo Badge [ADDED]\n"
                "- **Type:** E2E\n- **Action:** extend\n- **Target:** specs/existing_checkout.spec.ts\n\n"
                "### [SCN-CHK-03] Existing Order Guard [ADDED]\n"
                "- **Type:** E2E\n- **Action:** regression\n\n"
                "### [SCN-CHK-04] Discount Boundary Math [ADDED]\n"
                "- **Type:** Unit\n\n"
                "### [SCN-CHK-05] Form Dirty Warning [ADDED]\n"
                "- **Type:** Component\n"
            )

        res = gen.generate_for_spec(mixed_spec)
        self.assertEqual(res["generated_scenarios"], ["SCN-CHK-01"])
        self.assertEqual(res["extend_scenarios"], [{"scenario_id": "SCN-CHK-02", "target": "specs/existing_checkout.spec.ts"}])
        self.assertEqual(res["regression_scenarios"], ["SCN-CHK-03"])
        self.assertEqual(res["pushed_down_scenarios"], ["SCN-CHK-04", "SCN-CHK-05"])

        ext_ui_file = os.path.join(ext_ui, "spec-chk-01.spec.ts")
        self.assertTrue(os.path.isfile(ext_ui_file))
        with open(ext_ui_file, "r", encoding="utf-8") as f:
            ui_content = f.read()
        self.assertIn("SCN-CHK-01", ui_content)
        self.assertNotIn("SCN-CHK-02", ui_content)
        self.assertNotIn("SCN-CHK-03", ui_content)
        self.assertNotIn("SCN-CHK-04", ui_content)
        self.assertNotIn("SCN-CHK-05", ui_content)

        # Spec with only Unit + Regression -> must NOT create empty .spec.ts file
        unit_only_spec = os.path.join(app_dir, "math_only.delta.md")
        with open(unit_only_spec, "w", encoding="utf-8") as f:
            f.write(
                "---\nid: SPEC-MATH-99\nversion: 1.0.0\n---\n"
                "### [SCN-M-01] Pure Math [ADDED]\n- **Type:** Unit\n\n"
                "### [SCN-M-02] Regression Only [ADDED]\n- **Type:** E2E\n- **Action:** regression\n"
            )
        res_empty = gen.generate_for_spec(unit_only_spec)
        self.assertEqual(res_empty["generated_count"], 0)
        self.assertIsNone(res_empty["target_file"])
        self.assertEqual(res_empty["pushed_down_scenarios"], ["SCN-M-01"])
        self.assertEqual(res_empty["regression_scenarios"], ["SCN-M-02"])
        self.assertFalse(os.path.exists(os.path.join(ext_ui, "spec-math-99.spec.ts")))

    def test_auto_imports_project_fixtures_when_present(self):
        spec_content = (
            "---\nid: SPEC-FIX-01\nversion: 1.0.0\n---\n"
            "### [SCN-FIX-01] Uses Fixtures [ADDED]\n"
            "- **Type:** E2E\n- **Given** logged in\n"
        )
        spec_path = os.path.join(self.test_dir, "fix.delta.md")
        with open(spec_path, "w", encoding="utf-8") as f:
            f.write(spec_content)

        # Without utils/fixtures.ts -> defaults to '@playwright/test'
        out_default = os.path.join(self.test_dir, "tests", "e2e", "default.spec.ts")
        self.generator.generate_for_spec(spec_path, output_file=out_default)
        with open(out_default, "r", encoding="utf-8") as f:
            self.assertIn("import { test, expect } from '@playwright/test';", f.read())

        # With utils/fixtures.ts exporting test -> imports relative module without .ts
        fixtures_dir = os.path.join(self.test_dir, "utils")
        os.makedirs(fixtures_dir, exist_ok=True)
        with open(os.path.join(fixtures_dir, "fixtures.ts"), "w", encoding="utf-8") as f:
            f.write("import { test as base } from '@playwright/test';\nexport const test = base.extend({});\nexport { expect } from '@playwright/test';\n")

        out_with_fix = os.path.join(self.test_dir, "tests", "with_fix.spec.ts")
        self.generator.generate_for_spec(spec_path, output_file=out_with_fix)
        with open(out_with_fix, "r", encoding="utf-8") as f:
            content = f.read()
        self.assertIn("import { test, expect } from '../utils/fixtures';", content)


if __name__ == "__main__":
    unittest.main()

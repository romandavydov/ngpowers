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
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "scripts")))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "skills", "ngpowers-playwright-e2e", "scripts")))

from e2e_generator import E2EGenerator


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


if __name__ == "__main__":
    unittest.main()

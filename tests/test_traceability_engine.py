#!/usr/bin/env python3
"""
Unit tests for TraceabilityEngine and BDD Spec Parser.
"""

import os
import sys
import unittest
import tempfile
import shutil
import json

# Ensure scripts directory is in sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "scripts")))

from traceability_engine import (
    SpecParser,
    TestScanner,
    TraceabilityEngine,
    generate_markdown_report,
    Scenario,
    TestReference
)


class TestSpecParser(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_parse_frontmatter_and_scenarios(self):
        spec_content = """---
id: SPEC-AUTH-001
title: User Authentication
version: 1.2.0
module: identity-service
type: delta
---

# Delta Spec: v1.2.0

## 1. Изменения спецификации (Spec Diff)
- [ADD] `SCN-AUTH-003`: Captcha support
- [MOD] `SCN-AUTH-001`: Validation update
- [DEP] `SCN-AUTH-002`: Old captcha

---

## 2. Сценарии поведения (Given / When / Then)

### [SCN-AUTH-001] Login with invalid password [MODIFIED]
- **Type:** Integration
- **Revision:** 1.2.0
- **Given** user is on login page
- **When** user enters invalid password
- **Then** system returns 401 Unauthorized

### [SCN-AUTH-003] Brute force block [ADDED]
- **Type:** E2E
- **Revision:** 1.2.0
- **Given** user failed 3 login attempts
- **When** user sends 4th request
- **Then** system returns 429 Too Many Requests
- **And** requires captcha token
"""
        spec_path = os.path.join(self.test_dir, "auth.delta.md")
        with open(spec_path, "w", encoding="utf-8") as f:
            f.write(spec_content)

        scenarios = SpecParser.parse_spec_file(spec_path, self.test_dir)
        self.assertEqual(len(scenarios), 2)

        scn1 = next(s for s in scenarios if s.scenario_id == "SCN-AUTH-001")
        self.assertEqual(scn1.spec_id, "SPEC-AUTH-001")
        self.assertEqual(scn1.status, "MODIFIED")
        self.assertEqual(scn1.test_type, "Integration")
        self.assertEqual(scn1.revision, "1.2.0")
        self.assertEqual(len(scn1.steps), 3)
        self.assertTrue(len(scn1.content_hash) > 0)

        scn3 = next(s for s in scenarios if s.scenario_id == "SCN-AUTH-003")
        self.assertEqual(scn3.status, "ADDED")
        self.assertEqual(scn3.test_type, "E2E")
        self.assertEqual(len(scn3.steps), 4)

    def test_count_assertions_pytest_and_playwright_boundaries(self):
        # Empty / out-of-bounds start_idx -> 0
        self.assertEqual(TestScanner._count_assertions_in_block(["def test_a():"], 1, "pytest"), 0)

        # pytest: blank line inside body, nested assert, stops at dedent (indent <= base_indent)
        py_lines = [
            "    def test_one():",
            "",
            "        if True:",
            "            assert 1 == 1",
            "    def test_two():",
            "        assert 2 == 2",
        ]
        self.assertEqual(TestScanner._count_assertions_in_block(py_lines, 0, "pytest"), 1)

        # playwright: single-line arrow expression without braces, plus multiline body with brace
        pw_expr = ["test('a', () => expect(1).toBe(1));", "expect(2).toBe(2);"]
        self.assertEqual(TestScanner._count_assertions_in_block(pw_expr, 0, "playwright"), 1)

        pw_block = [
            "test('b', { tag: ['@x'] },",
            "  async ({ page }) => {",
            "    expect(1).toBe(1);",
            "    expect(2).toBe(2);",
            "  }",
            ");",
            "expect(3).toBe(3);",
        ]
        self.assertEqual(TestScanner._count_assertions_in_block(pw_block, 0, "playwright"), 2)


class TestTestScanner(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_scan_playwright_typescript(self):
        ts_content = """import { test, expect } from '@playwright/test';

test('SCN-AUTH-003: Captcha appears after 3 attempts', {
  tag: ['@spec:SPEC-AUTH-001', '@scenario:SCN-AUTH-003', '@rev:1.2.0']
}, async ({ page }) => {
  await page.goto('/login');
});
"""
        test_path = os.path.join(self.test_dir, "auth.spec.ts")
        with open(test_path, "w", encoding="utf-8") as f:
            f.write(ts_content)

        refs = TestScanner.scan_file(test_path, self.test_dir)
        self.assertEqual(len(refs), 1)
        ref = refs[0]
        self.assertEqual(ref.scenario_id, "SCN-AUTH-003")
        self.assertEqual(ref.spec_id, "SPEC-AUTH-001")
        self.assertEqual(ref.revision, "1.2.0")
        self.assertEqual(ref.framework, "playwright")

    def test_scan_python_pytest(self):
        py_content = """import pytest

@pytest.mark.scenario("SCN-AUTH-001")
# @spec:SPEC-AUTH-001 @rev:1.2.0
def test_login_invalid_password():
    assert 401 == 401
"""
        test_path = os.path.join(self.test_dir, "test_auth.py")
        with open(test_path, "w", encoding="utf-8") as f:
            f.write(py_content)

        refs = TestScanner.scan_file(test_path, self.test_dir)
        self.assertEqual(len(refs), 1)
        ref = refs[0]
        self.assertEqual(ref.scenario_id, "SCN-AUTH-001")
        self.assertEqual(ref.spec_id, "SPEC-AUTH-001")
        self.assertEqual(ref.revision, "1.2.0")
        self.assertEqual(ref.framework, "pytest")

    def test_scan_go_test(self):
        go_content = """package auth_test

import "testing"

// @spec:SPEC-AUTH-001 @scenario:SCN-AUTH-004 @rev:1.0.0
func Test_SCN_AUTH_004_TokenRefresh(t *testing.T) {
    // Test logic
}
"""
        test_path = os.path.join(self.test_dir, "auth_test.go")
        with open(test_path, "w", encoding="utf-8") as f:
            f.write(go_content)

        refs = TestScanner.scan_file(test_path, self.test_dir)
        self.assertEqual(len(refs), 1)
        ref = refs[0]
        self.assertEqual(ref.scenario_id, "SCN-AUTH-004")
        self.assertEqual(ref.revision, "1.0.0")
        self.assertEqual(ref.framework, "gotest")


class TestTraceabilityEngine(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.specs_dir = os.path.join(self.test_dir, "specs")
        self.tests_dir = os.path.join(self.test_dir, "tests")
        os.makedirs(self.specs_dir, exist_ok=True)
        os.makedirs(self.tests_dir, exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_matrix_correlation_and_drift(self):
        # 1. Write spec with 3 scenarios: COVERED, DRIFT_WARNING, UNCOVERED
        spec_content = """---
id: SPEC-DEMO-001
title: Demo Service
version: 2.0.0
---

# Demo Spec

### [SCN-DEMO-001] Covered Scenario [ACTIVE]
- **Type:** E2E
- **Revision:** 2.0.0
- **Given** state is good
- **When** action happens
- **Then** success

### [SCN-DEMO-002] Modified Drift Scenario [MODIFIED]
- **Type:** Integration
- **Revision:** 2.0.0
- **Given** modified state
- **When** request sent
- **Then** updated response

### [SCN-DEMO-003] Missing Test Scenario [ADDED]
- **Type:** E2E
- **Revision:** 2.0.0
- **Given** new feature
- **When** triggered
- **Then** works
"""
        with open(os.path.join(self.specs_dir, "demo.delta.md"), "w", encoding="utf-8") as f:
            f.write(spec_content)

        # 2. Write test file:
        # SCN-DEMO-001 matches rev 2.0.0 -> COVERED
        # SCN-DEMO-002 has old rev 1.0.0 -> DRIFT_WARNING
        # SCN-DEMO-999 doesn't exist in spec -> ORPHAN_TEST
        test_content = """import { test, expect } from '@playwright/test';

test('SCN-DEMO-001: OK', {
  tag: ['@scenario:SCN-DEMO-001', '@rev:2.0.0']
}, async () => {
  expect(true).toBe(true);
});

test('SCN-DEMO-002: Outdated', {
  tag: ['@scenario:SCN-DEMO-002', '@rev:1.0.0']
}, async () => {
  expect(1).toBe(1);
});

test('SCN-DEMO-999: Orphan', {
  tag: ['@scenario:SCN-DEMO-999']
}, async () => {});
"""
        with open(os.path.join(self.tests_dir, "demo.spec.ts"), "w", encoding="utf-8") as f:
            f.write(test_content)

        # 3. Run Engine
        engine = TraceabilityEngine(project_root=self.test_dir)
        report = engine.build_matrix(
            custom_specs_dirs=[self.specs_dir],
            custom_tests_dirs=[self.tests_dir]
        )

        s = report.summary
        self.assertEqual(s["total_scenarios"], 3)
        self.assertEqual(s["covered"], 1)
        self.assertEqual(s["drift_warning"], 1)
        self.assertEqual(s["uncovered"], 1)
        self.assertEqual(s["orphan_tests"], 1)
        self.assertFalse(s["passed"])

        # Check item statuses
        items_by_id = {item.scenario_id: item for item in report.items}
        self.assertEqual(items_by_id["SCN-DEMO-001"].status, "COVERED")
        self.assertEqual(items_by_id["SCN-DEMO-002"].status, "DRIFT_WARNING")
        self.assertEqual(items_by_id["SCN-DEMO-003"].status, "UNCOVERED")

        # Check markdown generation
        md = generate_markdown_report(report)
        self.assertIn("NGPowers Traceability Matrix", md)
        self.assertIn("SCN-DEMO-001", md)
        self.assertIn("DRIFT_WARNING", md)
        self.assertIn("SCN-DEMO-999", md)

    def test_tautology_warning_zero_assertions(self):
        spec_content = """---
id: SPEC-TAUT-001
version: 1.0.0
---
### [SCN-TAUT-001] Empty Test Scenario [ACTIVE]
- **Type:** E2E
- **Revision:** 1.0.0
- **Given** condition
- **When** action
- **Then** outcome
"""
        with open(os.path.join(self.specs_dir, "taut.spec.md"), "w", encoding="utf-8") as f:
            f.write(spec_content)

        # Write test with 0 assertions
        test_content = """import { test } from '@playwright/test';
test('SCN-TAUT-001: Empty test without assertions', {
  tag: ['@scenario:SCN-TAUT-001', '@rev:1.0.0']
}, async ({ page }) => {
  // Navigation only, no expect / assert!
  await page.goto('/home');
});
"""
        with open(os.path.join(self.tests_dir, "taut.spec.ts"), "w", encoding="utf-8") as f:
            f.write(test_content)

        engine = TraceabilityEngine(project_root=self.test_dir)
        report = engine.build_matrix(
            custom_specs_dirs=[self.specs_dir],
            custom_tests_dirs=[self.tests_dir]
        )

        s = report.summary
        self.assertEqual(s["tautology_warning"], 1)
        item = report.items[0]
        self.assertEqual(item.status, "TAUTOLOGY_WARNING")
        self.assertEqual(item.assertions_count, 0)
        self.assertIn("0 assertions", item.reasons[0])
        self.assertFalse(s["passed"])

    def test_semver_revision_comparison_multi_digit(self):
        spec_content = """---
id: SPEC-VER-001
version: 1.2.0
---
### [SCN-VER-001] Multi-digit SemVer Check [MODIFIED]
- **Type:** E2E
- **Revision:** 1.2.0
- **Given** version 1.2.0
- **When** tested with 1.10.0
- **Then** no drift warning
"""
        with open(os.path.join(self.specs_dir, "ver.delta.md"), "w", encoding="utf-8") as f:
            f.write(spec_content)

        test_content = """import { test, expect } from '@playwright/test';
test('SCN-VER-001: SemVer', {
  tag: ['@scenario:SCN-VER-001', '@rev:1.10.0']
}, async () => {
  expect(true).toBe(true);
});
"""
        with open(os.path.join(self.tests_dir, "ver.spec.ts"), "w", encoding="utf-8") as f:
            f.write(test_content)

        engine = TraceabilityEngine(project_root=self.test_dir)
        report = engine.build_matrix(
            custom_specs_dirs=[self.specs_dir],
            custom_tests_dirs=[self.tests_dir]
        )
        self.assertEqual(report.items[0].status, "COVERED")
        self.assertTrue(report.summary["passed"])

    def test_playwright_inline_tag_and_custom_helper_assertion(self):
        spec_content = """---
id: SPEC-INLINE-001
version: 1.0.0
---
### [SCN-INLINE-001] Single line tag object with custom verify helper [ACTIVE]
- **Type:** E2E
- **Revision:** 1.0.0
- **Given** user opens dashboard
- **When** widgets load
- **Then** custom helper verifies state
"""
        with open(os.path.join(self.specs_dir, "inline.delta.md"), "w", encoding="utf-8") as f:
            f.write(spec_content)

        # Notice '{ tag: [...] }' closes on line 2 before 'async ({ page }) => {'
        test_content = """import { test } from '@playwright/test';
test('SCN-INLINE-001: Dashboard check', { tag: ['@scenario:SCN-INLINE-001', '@rev:1.0.0'] }, async ({ page }) => {
  await page.goto('/dashboard');
  await verifyDashboardWidgets(page);
});
"""
        with open(os.path.join(self.tests_dir, "inline.spec.ts"), "w", encoding="utf-8") as f:
            f.write(test_content)

        engine = TraceabilityEngine(project_root=self.test_dir)
        report = engine.build_matrix(
            custom_specs_dirs=[self.specs_dir],
            custom_tests_dirs=[self.tests_dir]
        )
        self.assertEqual(report.items[0].status, "COVERED")
        self.assertGreaterEqual(report.items[0].assertions_count, 1)
        self.assertTrue(report.summary["passed"])

    def test_removed_status_distinct_from_deprecated_and_flagged_if_tested(self):
        spec_content = """---
id: SPEC-REM-001
version: 2.0.0
type: delta_spec
---

## 1. Изменения спецификации (Spec Diff)
- **[REM]** `SCN-REM-001`: Deleted scenario
- **[DEP]** `SCN-DEP-001`: Sunset scenario

## 2. Сценарии поведения
### [SCN-REM-001] Removed Feature
- **Type:** E2E
- **Revision:** 2.0.0

### [SCN-REM-002] Still Tested Removed Feature [REMOVED]
- **Type:** E2E
- **Revision:** 2.0.0

### [SCN-DEP-001] Sunset Feature
- **Type:** E2E
- **Revision:** 2.0.0
"""
        with open(os.path.join(self.specs_dir, "rem.delta.md"), "w", encoding="utf-8") as f:
            f.write(spec_content)

        test_content = """import { test, expect } from '@playwright/test';
test('SCN-REM-002: Stale test', { tag: ['@scenario:SCN-REM-002', '@rev:2.0.0'] }, async () => {
  expect(true).toBe(true);
});
"""
        with open(os.path.join(self.tests_dir, "rem.spec.ts"), "w", encoding="utf-8") as f:
            f.write(test_content)

        engine = TraceabilityEngine(project_root=self.test_dir)
        report = engine.build_matrix(custom_specs_dirs=[self.specs_dir], custom_tests_dirs=[self.tests_dir])
        items_by_id = {item.scenario_id: item for item in report.items}

        self.assertEqual(items_by_id["SCN-REM-001"].spec_status, "REMOVED")
        self.assertEqual(items_by_id["SCN-REM-001"].status, "REMOVED")
        self.assertEqual(items_by_id["SCN-REM-002"].spec_status, "REMOVED")
        self.assertEqual(items_by_id["SCN-REM-002"].status, "REMOVED_COVERED")
        self.assertEqual(items_by_id["SCN-DEP-001"].spec_status, "DEPRECATED")
        self.assertEqual(items_by_id["SCN-DEP-001"].status, "DEPRECATED")
        self.assertTrue(report.summary["passed"])
        self.assertEqual(report.summary["deprecated_covered"], 1)

    def test_parses_prd_subtask_bullets_unspecified_type_and_external_test_root(self):
        app_dir = os.path.join(self.test_dir, "svc-app")
        ext_e2e = os.path.join(self.test_dir, "external-e2e")
        os.makedirs(os.path.join(app_dir, ".ngpowers"), exist_ok=True)
        os.makedirs(os.path.join(app_dir, "docs", "active", "TASK-9"), exist_ok=True)
        os.makedirs(os.path.join(app_dir, "docs", "epics", "EPIC-1", "tasks"), exist_ok=True)
        os.makedirs(os.path.join(ext_e2e, "specs"), exist_ok=True)

        with open(os.path.join(app_dir, ".ngpowers", "config.yml"), "w", encoding="utf-8") as f:
            f.write(
                'version: "2.0"\n'
                "verify:\n"
                "  testing_tiers:\n"
                "    ui_e2e:\n"
                "      enabled: true\n"
                '      path: "../external-e2e"\n'
            )

        prd_path = os.path.join(app_dir, "docs", "active", "TASK-9", "prd.md")
        with open(prd_path, "w", encoding="utf-8") as f:
            f.write(
                "# PRD\n\n"
                "### [SCN-PRD-001] Checkout without explicit type\n"
                "- **Given:** cart has item\n"
                "- **When:** user submits order\n"
                "- **Then:** order created\n"
            )

        subtask_path = os.path.join(app_dir, "docs", "epics", "EPIC-1", "tasks", "TASK-10_orders.md")
        with open(subtask_path, "w", encoding="utf-8") as f:
            f.write(
                "# Subtask\n\n"
                "* **[SCN-SUB-01] Успешный сценарий:**\n"
                "  - **Given:** auth ok\n"
                "  - **When:** POST /orders\n"
                "  - **Then:** 201 Created\n"
            )

        ext_test = os.path.join(ext_e2e, "specs", "orders.spec.ts")
        with open(ext_test, "w", encoding="utf-8") as f:
            f.write(
                "import { test, expect } from '@playwright/test';\n"
                "test('checkout', { tag: ['@scenario:SCN-PRD-001'] }, async ({ page }) => {\n"
                "  await expect(page).toHaveURL('/done');\n"
                "});\n"
                "test('subtask', { tag: ['@scenario:SCN-SUB-01'] }, async ({ request }) => {\n"
                "  expect(201).toBe(201);\n"
                "});\n"
            )

        engine = TraceabilityEngine(project_root=app_dir)
        report = engine.build_matrix()
        by_id = {item.scenario_id: item for item in report.items}

        self.assertIn("SCN-PRD-001", by_id)
        self.assertIn("SCN-SUB-01", by_id)
        self.assertEqual(by_id["SCN-PRD-001"].test_type, "UNSPECIFIED")
        self.assertEqual(by_id["SCN-PRD-001"].status, "COVERED")
        self.assertEqual(by_id["SCN-SUB-01"].status, "COVERED")
        self.assertEqual(len(SpecParser.parse_spec_file(subtask_path, app_dir)[0].steps), 3)
        self.assertTrue(report.summary["passed"])

    def test_section_level_delta_ops_and_inline_bullet_status(self):
        # Non-.delta.md file with frontmatter type: delta_spec + section-level [ADD]/[MOD]/[REM]/[DEP] headers
        spec_path = os.path.join(self.specs_dir, "section_ops.spec.md")
        with open(spec_path, "w", encoding="utf-8") as f:
            f.write(
                "---\n"
                "id: SPEC-SEC-01\n"
                "type: delta_spec\n"
                "---\n\n"
                "## [ADDED] Added Section\n"
                "### [SCN-S-01] Via ADDED\n\n"
                "## [ADD] Add Short\n"
                "### [SCN-S-02] Via ADD\n\n"
                "## [MODIFIED] Mod Section\n"
                "### [SCN-S-03] Via MODIFIED\n\n"
                "## [MOD] Mod Short\n"
                "### [SCN-S-04] Via MOD\n\n"
                "## [REMOVED] Rem Section\n"
                "### [SCN-S-05] Via REMOVED\n\n"
                "## [REM] Rem Short\n"
                "### [SCN-S-06] Via REM\n\n"
                "## [DELETED] Del Section\n"
                "### [SCN-S-07] Via DELETED\n\n"
                "## [DEL] Del Short\n"
                "### [SCN-S-08] Via DEL\n\n"
                "## [DEPRECATED] Dep Section\n"
                "### [SCN-S-09] Via DEPRECATED\n\n"
                "## [DEP] Dep Short\n"
                "### [SCN-S-10] Via DEP\n\n"
                "## Regular Section\n"
                "* **[SCN-S-11] Inline bold status [ADDED]:**\n"
                "* **[SCN-S-12] Trailing bold status** [MODIFIED]\n"
            )

        parsed = {s.scenario_id: s for s in SpecParser.parse_spec_file(spec_path, self.test_dir)}
        self.assertEqual(parsed["SCN-S-01"].status, "ADDED")
        self.assertEqual(parsed["SCN-S-02"].status, "ADDED")
        self.assertEqual(parsed["SCN-S-03"].status, "MODIFIED")
        self.assertEqual(parsed["SCN-S-04"].status, "MODIFIED")
        self.assertEqual(parsed["SCN-S-05"].status, "REMOVED")
        self.assertEqual(parsed["SCN-S-06"].status, "REMOVED")
        self.assertEqual(parsed["SCN-S-07"].status, "REMOVED")
        self.assertEqual(parsed["SCN-S-08"].status, "REMOVED")
        self.assertEqual(parsed["SCN-S-09"].status, "DEPRECATED")
        self.assertEqual(parsed["SCN-S-10"].status, "DEPRECATED")
        self.assertEqual(parsed["SCN-S-11"].status, "ADDED")
        self.assertEqual(parsed["SCN-S-11"].title, "Inline bold status")
        self.assertEqual(parsed["SCN-S-12"].status, "MODIFIED")
        self.assertEqual(parsed["SCN-S-12"].title, "Trailing bold status")

    def test_parses_action_target_and_placement_table_fallbacks(self):
        prd_path = os.path.join(self.specs_dir, "prd.md")
        with open(prd_path, "w", encoding="utf-8") as f:
            f.write(
                "# PRD\n\n"
                "## 7. Инварианты тестирования (QA)\n"
                "| SCN-ID | Слой | Действие | Цель / Существующий тест | Техника |\n"
                "| :--- | :--- | :--- | :--- | :--- |\n"
                "| `SCN-PL-01` | `UI-E2E` | `extend` | `tests/e2e/checkout.spec.ts` | Happy + 422 |\n"
                "| `SCN-PL-02` | `Unit` | `push_down` | `internal/rules_test.go` | BVA |\n\n"
                "### [SCN-PL-01] Extend from table\n"
                "- **Given:** cart\n\n"
                "### [SCN-PL-02] Push down from table\n"
                "- **Given:** rule\n\n"
                "### [SCN-PL-03] Explicit action and target\n"
                "- **Type:** E2E\n"
                "- **Action:** regression\n"
                "- **Target:** tests/e2e/smoke.spec.ts\n"
                "- **Given:** smoke\n"
            )

        parsed = {s.scenario_id: s for s in SpecParser.parse_spec_file(prd_path, self.test_dir)}
        self.assertEqual(parsed["SCN-PL-01"].test_type, "UI-E2E")
        self.assertEqual(parsed["SCN-PL-01"].action, "extend")
        self.assertEqual(parsed["SCN-PL-01"].target_test, "tests/e2e/checkout.spec.ts")

        self.assertEqual(parsed["SCN-PL-02"].test_type, "Unit")
        self.assertEqual(parsed["SCN-PL-02"].action, "push_down")
        self.assertEqual(parsed["SCN-PL-02"].target_test, "internal/rules_test.go")

        self.assertEqual(parsed["SCN-PL-03"].test_type, "E2E")
        self.assertEqual(parsed["SCN-PL-03"].action, "regression")
        self.assertEqual(parsed["SCN-PL-03"].target_test, "tests/e2e/smoke.spec.ts")

    def test_multi_scenario_per_test_and_direct_vs_transitive_coverage(self):
        prd_path = os.path.join(self.specs_dir, "prd.md")
        with open(prd_path, "w", encoding="utf-8") as f:
            f.write(
                "---\nid: SPEC-CJ-01\nversion: 1.0.0\n---\n"
                "## 7. Инварианты тестирования (QA)\n"
                "| SCN-ID | Слой | Действие | Цель / Существующий тест | Техника | Охват сервиса |\n"
                "| :--- | :--- | :--- | :--- | :--- | :--- |\n"
                "| `SCN-M-01` | `UI-E2E` | `extend` | `tests/e2e/cj.spec.ts` | CJ | `DIRECT: web`, `TRANSITIVE: orders, billing` |\n"
                "| `SCN-M-02` | `UI-E2E` | `extend` | `tests/e2e/cj.spec.ts` | CJ | `TRANSITIVE: billing` |\n"
                "| `SCN-P-01` | `Unit` | `new` | `tests/test_orders.py` | BVA | `DIRECT: orders` |\n\n"
                "### [SCN-M-01] Checkout UI Step\n"
                "- **Given:** cart\n\n"
                "### [SCN-M-02] Billing Banner on Checkout\n"
                "- **Given:** billing active\n\n"
                "### [SCN-P-01] Order Total Math\n"
                "- **Given:** items\n\n"
                "### [SCN-P-02] Order Currency Guard\n"
                "- **Type:** Unit\n"
                "- **Scope:** DIRECT: orders\n"
                "- **Given:** currency\n"
            )

        with open(os.path.join(self.tests_dir, "cj.spec.ts"), "w", encoding="utf-8") as f:
            f.write(
                "import { test, expect } from '@playwright/test';\n"
                "test('checkout journey', { tag: ['@scenario:SCN-M-01', '@scenario:SCN-M-02'] }, async ({ page }) => {\n"
                "  await expect(page).toHaveURL('/ok');\n"
                "});\n"
            )

        with open(os.path.join(self.tests_dir, "test_orders.py"), "w", encoding="utf-8") as f:
            f.write(
                "import pytest\n"
                "@pytest.mark.scenario('SCN-P-01')\n"
                "# @scenario: SCN-P-02\n"
                "def test_orders_math_and_currency():\n"
                "    assert 10 == 10\n"
            )

        engine = TraceabilityEngine(project_root=self.test_dir)
        report = engine.build_matrix(custom_specs_dirs=[self.specs_dir], custom_tests_dirs=[self.tests_dir])
        by_id = {item.scenario_id: item for item in report.items}

        self.assertTrue(report.summary["passed"])
        self.assertEqual(by_id["SCN-M-01"].status, "COVERED")
        self.assertEqual(by_id["SCN-M-02"].status, "COVERED")
        self.assertEqual(by_id["SCN-P-01"].status, "COVERED")
        self.assertEqual(by_id["SCN-P-02"].status, "COVERED")

        self.assertEqual(by_id["SCN-M-01"].coverage_kind, "MIXED")
        self.assertEqual(by_id["SCN-M-02"].coverage_kind, "TRANSITIVE")
        self.assertEqual(by_id["SCN-P-01"].coverage_kind, "DIRECT")

        svc_cov = report.summary["service_coverage"]
        self.assertEqual(svc_cov["web"]["direct_covered"], 1)
        self.assertFalse(svc_cov["web"]["transitive_only"])
        self.assertEqual(svc_cov["orders"]["direct_covered"], 2)
        self.assertEqual(svc_cov["orders"]["transitive_covered"], 1)
        self.assertFalse(svc_cov["orders"]["transitive_only"])
        self.assertEqual(svc_cov["billing"]["direct_covered"], 0)
        self.assertEqual(svc_cov["billing"]["transitive_covered"], 2)
        self.assertTrue(svc_cov["billing"]["transitive_only"])
        self.assertEqual(report.summary["transitive_only_services"], ["billing"])

        md = generate_markdown_report(report)
        self.assertIn("## Service Coverage (Direct vs Transitive)", md)
        self.assertIn("`TRANSITIVE_ONLY`", md)
        self.assertIn("`DIRECT_OK`", md)


if __name__ == "__main__":
    unittest.main()

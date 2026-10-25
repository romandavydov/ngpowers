#!/usr/bin/env python3
"""
Unit tests for DeltaSpecSyncer (merging delta specs into baseline living specification).
"""

import os
import sys
import unittest
import tempfile
import shutil

# Ensure scripts directory is in sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "scripts")))

from sync_delta_spec import DeltaSpecSyncer


class TestDeltaSpecSyncer(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.syncer = DeltaSpecSyncer(project_root=self.test_dir)

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_sync_added_modified_deprecated_scenarios(self):
        # 1. Baseline specification
        baseline_content = """# Living Specification: Sample Service

## 1. Обзор сервиса
Бизнес логика

---

## 🧭 6. Сценарии поведения системы (Living BDD Baseline)
> [!NOTE]
> Сценарии

### [SCN-AUTH-001] Old Login Logic [ACTIVE]
- **Type:** Integration
- **Revision:** 1.0.0
- **Given** user is on login page
- **When** credentials valid
- **Then** success 200

### [SCN-AUTH-002] Deprecated Legacy Flow [ACTIVE]
- **Type:** E2E
- **Revision:** 1.0.0
- **Given** old flow
- **When** triggered
- **Then** works
"""
        baseline_path = os.path.join(self.test_dir, "service_spec.md")
        with open(baseline_path, "w", encoding="utf-8") as f:
            f.write(baseline_content)

        # 2. Delta spec:
        # SCN-AUTH-001: MODIFIED
        # SCN-AUTH-002: DEPRECATED
        # SCN-AUTH-003: ADDED
        delta_content = """---
id: SPEC-AUTH-001
title: Auth Updates
version: 1.1.0
target_spec: service_spec.md
---

# Delta Spec: v1.1.0

### [SCN-AUTH-001] Updated Login Logic with MFA [MODIFIED]
- **Type:** Integration
- **Revision:** 1.1.0
- **Given** user is on login page
- **When** credentials valid
- **Then** requires MFA code

### [SCN-AUTH-002] Deprecated Legacy Flow [DEPRECATED]
- **Type:** E2E
- **Revision:** 1.1.0
- **Given** old flow

### [SCN-AUTH-003] Block IP After Brute Force [ADDED]
- **Type:** E2E
- **Revision:** 1.1.0
- **Given** IP failed 3 attempts
- **When** 4th request received
- **Then** returns 429 Too Many Requests
"""
        delta_path = os.path.join(self.test_dir, "auth.delta.md")
        with open(delta_path, "w", encoding="utf-8") as f:
            f.write(delta_content)

        # 3. Perform Dry-Run
        dry_res = self.syncer.sync_scenarios(delta_path, baseline_path=baseline_path, dry_run=True)
        self.assertEqual(dry_res["status"], "success")
        self.assertEqual(dry_res["added_count"], 1)
        self.assertEqual(dry_res["modified_count"], 1)
        self.assertEqual(dry_res["deprecated_count"], 1)

        # Baseline file should NOT be changed on dry-run
        with open(baseline_path, "r", encoding="utf-8") as f:
            self.assertEqual(f.read(), baseline_content)

        # 4. Perform Real Sync
        real_res = self.syncer.sync_scenarios(delta_path, baseline_path=baseline_path, dry_run=False)
        self.assertEqual(real_res["status"], "success")
        self.assertEqual(real_res["added_scenarios"], ["SCN-AUTH-003"])
        self.assertEqual(real_res["modified_scenarios"], ["SCN-AUTH-001"])
        self.assertEqual(real_res["deprecated_scenarios"], ["SCN-AUTH-002"])

        with open(baseline_path, "r", encoding="utf-8") as f:
            updated_content = f.read()

        # Check SCN-AUTH-001 was modified
        self.assertIn("### [SCN-AUTH-001] Updated Login Logic with MFA [ACTIVE]", updated_content)
        self.assertIn("- **Revision:** 1.1.0", updated_content)
        self.assertIn("- **Then** requires MFA code", updated_content)

        # Check SCN-AUTH-002 was marked DEPRECATED
        self.assertIn("### [SCN-AUTH-002] Deprecated Legacy Flow [DEPRECATED]", updated_content)

        # Check SCN-AUTH-003 was added as ACTIVE
        self.assertIn("### [SCN-AUTH-003] Block IP After Brute Force [ACTIVE]", updated_content)
        self.assertIn("- **Then** returns 429 Too Many Requests", updated_content)


if __name__ == "__main__":
    unittest.main()

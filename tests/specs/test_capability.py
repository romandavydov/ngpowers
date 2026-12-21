#!/usr/bin/env python3
"""
Unit tests for Capability-Based Specifications and Multi-Service Topology:
- Discovery of capability specs (*.spec.md) across multi-service folders
- Metadata parsing (service, capability)
- Markdown report rendering with Service / Capability column
- Synchronization of delta specs into capability specs
"""

import os
import sys
import unittest
import tempfile
import shutil

# Ensure scripts directory is in sys.path
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ngpowers.specs.traceability_engine import (
    SpecParser,
    TestScanner,
    TraceabilityEngine,
    generate_markdown_report,
)
from ngpowers.specs.sync_delta_spec import DeltaSpecSyncer


class TestCapabilitySpecs(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.project_root = self.test_dir

        # Setup multi-service co-located topology:
        # services/auth-service/service_spec.md
        # services/auth-service/specs/login.spec.md
        # services/billing-service/specs/invoicing.spec.md
        self.auth_svc_dir = os.path.join(self.project_root, "services", "auth-service")
        self.auth_specs_dir = os.path.join(self.auth_svc_dir, "specs")
        self.billing_svc_dir = os.path.join(self.project_root, "services", "billing-service")
        self.billing_specs_dir = os.path.join(self.billing_svc_dir, "specs")
        self.tests_dir = os.path.join(self.project_root, "tests")

        os.makedirs(self.auth_specs_dir, exist_ok=True)
        os.makedirs(self.billing_specs_dir, exist_ok=True)
        os.makedirs(self.tests_dir, exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_multi_service_capability_discovery_and_matrix(self):
        # 1. Create capability spec for auth-service
        auth_cap_content = """---
id: SPEC-AUTH-CAP-001
service: auth-service
capability: login
version: 1.0.0
type: capability
---

# Capability Spec: User Login

## 4. System Behavior Scenarios (Living BDD Baseline)

### [SCN-AUTH-001] Password authentication [ACTIVE]
- **Type:** E2E
- **Revision:** 1.0.0
- **Given** credentials are correct
- **When** user submits form
- **Then** JWT token is returned
"""
        auth_spec_path = os.path.join(self.auth_specs_dir, "login.spec.md")
        with open(auth_spec_path, "w", encoding="utf-8") as f:
            f.write(auth_cap_content)

        # 2. Create capability spec for billing-service
        billing_cap_content = """---
id: SPEC-BILL-CAP-001
service: billing-service
capability: invoicing
version: 2.1.0
type: capability
---

# Capability Spec: Invoicing

## 4. System Behavior Scenarios (Living BDD Baseline)

### [SCN-BILL-001] Monthly invoice generation [ACTIVE]
- **Type:** Integration
- **Revision:** 2.1.0
- **Given** customer has active subscription
- **When** billing cycle closes
- **Then** invoice is generated
"""
        billing_spec_path = os.path.join(self.billing_specs_dir, "invoicing.spec.md")
        with open(billing_spec_path, "w", encoding="utf-8") as f:
            f.write(billing_cap_content)

        # 3. Create test covering SCN-AUTH-001
        test_content = """import { test, expect } from '@playwright/test';

test('SCN-AUTH-001: Login OK', {
  tag: ['@scenario:SCN-AUTH-001', '@rev:1.0.0']
}, async () => {
  expect(true).toBe(true);
});
"""
        test_path = os.path.join(self.tests_dir, "auth.spec.ts")
        with open(test_path, "w", encoding="utf-8") as f:
            f.write(test_content)

        # 4. Run TraceabilityEngine
        engine = TraceabilityEngine(project_root=self.project_root)
        specs = engine.find_all_specs()

        # Both capability specs must be discovered
        self.assertIn(auth_spec_path, specs)
        self.assertIn(billing_spec_path, specs)

        report = engine.build_matrix()
        self.assertEqual(report.summary["total_scenarios"], 2)
        self.assertEqual(report.summary["covered"], 1)
        self.assertEqual(report.summary["uncovered"], 1)

        items_by_id = {item.scenario_id: item for item in report.items}
        auth_item = items_by_id["SCN-AUTH-001"]
        self.assertEqual(auth_item.service, "auth-service")
        self.assertEqual(auth_item.capability, "login")
        self.assertEqual(auth_item.status, "COVERED")

        bill_item = items_by_id["SCN-BILL-001"]
        self.assertEqual(bill_item.service, "billing-service")
        self.assertEqual(bill_item.capability, "invoicing")
        self.assertEqual(bill_item.status, "UNCOVERED")

        # Check Markdown table contains Service / Capability column
        md = generate_markdown_report(report)
        self.assertIn("Service / Capability", md)
        self.assertIn("`auth-service/login`", md)
        self.assertIn("`billing-service/invoicing`", md)

    def test_sync_delta_spec_into_capability_spec(self):
        # 1. Setup existing capability spec
        cap_content = """---
id: SPEC-AUTH-CAP-001
service: auth-service
capability: login
version: 1.0.0
type: capability
---

# Capability Spec: Login

## 🧭 4. System Behavior Scenarios (Living BDD Baseline)
> Base scenarios.

### [SCN-AUTH-001] Basic Login [ACTIVE]
- **Type:** E2E
- **Revision:** 1.0.0
- **Given** valid credentials
- **When** login requested
- **Then** status 200
"""
        cap_file_path = os.path.join(self.auth_specs_dir, "login.spec.md")
        with open(cap_file_path, "w", encoding="utf-8") as f:
            f.write(cap_content)

        # 2. Setup delta spec with automatic capability resolution (service + capability)
        delta_dir = os.path.join(self.project_root, "docs", "active", "TASK-42")
        os.makedirs(delta_dir, exist_ok=True)

        delta_content = """---
id: DELTA-TASK-42
service: auth-service
capability: login
version: 1.1.0
type: delta
---

# Delta Spec: TASK-42

### [SCN-AUTH-001] Basic Login with 2FA [MODIFIED]
- **Type:** E2E
- **Revision:** 1.1.0
- **Given** valid credentials
- **When** login requested
- **Then** prompts for 2FA code

### [SCN-AUTH-002] Rate Limit Login [ADDED]
- **Type:** Integration
- **Revision:** 1.1.0
- **Given** 5 failed attempts
- **When** 6th attempt made
- **Then** returns 429 Too Many Requests
"""
        delta_path = os.path.join(delta_dir, "login.delta.md")
        with open(delta_path, "w", encoding="utf-8") as f:
            f.write(delta_content)

        # 3. Run DeltaSpecSyncer without explicit baseline_path (auto-resolution by service/capability)
        syncer = DeltaSpecSyncer(project_root=self.project_root)
        res = syncer.sync_scenarios(delta_path=delta_path, dry_run=False)

        self.assertEqual(res["status"], "success")
        self.assertEqual(res["modified_scenarios"], ["SCN-AUTH-001"])
        self.assertEqual(res["added_scenarios"], ["SCN-AUTH-002"])

        # Check updated capability spec content
        with open(cap_file_path, "r", encoding="utf-8") as f:
            updated_content = f.read()

        self.assertIn("### [SCN-AUTH-001] Basic Login with 2FA [ACTIVE]", updated_content)
        self.assertIn("- **Revision:** 1.1.0", updated_content)
        self.assertIn("- **Then** prompts for 2FA code", updated_content)
        self.assertIn("### [SCN-AUTH-002] Rate Limit Login [ACTIVE]", updated_content)
        self.assertIn("- **Then** returns 429 Too Many Requests", updated_content)


if __name__ == "__main__":
    unittest.main()

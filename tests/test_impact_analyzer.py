#!/usr/bin/env python3
"""
Unit tests for impact_analyzer.py (Monorepo blast radius & dependency propagation).
"""

import os
import sys
import unittest
import tempfile
import shutil

_scripts_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "scripts"))
if _scripts_dir not in sys.path:
    sys.path.insert(0, _scripts_dir)

from impact_analyzer import ImpactAnalyzer


class TestImpactAnalyzer(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="ngp_test_impact_")
        self.analyzer = ImpactAnalyzer(project_root=self.temp_dir)

        # Setup mock monorepo structure:
        # services/auth-service (with specs/auth.spec.md)
        # services/billing-service (imports util/crypto)
        # util/crypto
        os.makedirs(os.path.join(self.temp_dir, "services", "auth-service", "specs"), exist_ok=True)
        with open(os.path.join(self.temp_dir, "services", "auth-service", "specs", "auth.spec.md"), "w", encoding="utf-8") as f:
            f.write("# Auth Spec")

        os.makedirs(os.path.join(self.temp_dir, "services", "billing-service"), exist_ok=True)
        with open(os.path.join(self.temp_dir, "services", "billing-service", "main.go"), "w", encoding="utf-8") as f:
            f.write('package main\nimport "myorg/util/crypto"\nfunc main() {}\n')

        os.makedirs(os.path.join(self.temp_dir, "util", "crypto"), exist_ok=True)
        with open(os.path.join(self.temp_dir, "util", "crypto", "hash.go"), "w", encoding="utf-8") as f:
            f.write('package crypto\nfunc Hash() {}\n')

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_direct_service_modification(self):
        modified = ["services/auth-service/handler.go"]
        res = self.analyzer.analyze_impact(modified_files=modified)
        
        self.assertEqual(res.get("status"), "success")
        self.assertIn("auth-service", res.get("direct_services", []))
        self.assertEqual(res.get("risk_level"), "LOW")
        self.assertTrue(any("auth.spec.md" in s for s in res.get("affected_specs", [])))

    def test_shared_component_propagation(self):
        modified = ["util/crypto/hash.go"]
        res = self.analyzer.analyze_impact(modified_files=modified)

        self.assertEqual(res.get("status"), "success")
        self.assertIn("crypto/hash.go", res.get("shared_modified", [])[0])
        # billing-service imports util/crypto, so it must be identified as indirect downstream
        self.assertIn("billing-service", res.get("indirect_services", []))
        self.assertEqual(res.get("risk_level"), "HIGH")  # Shared modified -> HIGH risk


if __name__ == "__main__":
    unittest.main()

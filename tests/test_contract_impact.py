#!/usr/bin/env python3
import os
import sys
import shutil
import tempfile
import unittest
import yaml

_test_dir = os.path.dirname(os.path.abspath(__file__))
_scripts_dir = os.path.abspath(os.path.join(_test_dir, "..", "scripts"))
if _scripts_dir not in sys.path:
    sys.path.insert(0, _scripts_dir)

from impact_analyzer import ImpactAnalyzer


class TestContractImpact(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.ng_dir = os.path.join(self.temp_dir, ".ngpowers")
        os.makedirs(self.ng_dir, exist_ok=True)

        # Create directories
        os.makedirs(os.path.join(self.temp_dir, "proto"), exist_ok=True)
        os.makedirs(os.path.join(self.temp_dir, "services", "orders"), exist_ok=True)

        config_data = {
            "version": "1.0",
            "project": {"name": "TestMonorepo"},
            "components": {
                "orders-svc": {
                    "path": "services/orders",
                    "depends_on": ["proto/v1", "pkg/common"]
                },
                "proto/v1": {
                    "path": "proto",
                    "depends_on": []
                }
            }
        }
        with open(os.path.join(self.ng_dir, "config.yml"), "w", encoding="utf-8") as f:
            yaml.dump(config_data, f)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_proto_contract_detection_and_depends_on(self):
        analyzer = ImpactAnalyzer(project_root=self.temp_dir)
        modified_files = ["proto/order_service.proto"]

        res = analyzer.analyze_impact(modified_files=modified_files)
        self.assertEqual(res["status"], "success")
        self.assertIn("proto/order_service.proto", res["contracts_modified"])
        # orders-svc declared depends_on: ["proto/v1"]
        self.assertIn("orders-svc", res["indirect_services"])
        self.assertEqual(res["risk_level"], "HIGH")

    def test_openapi_contract_detection(self):
        analyzer = ImpactAnalyzer(project_root=self.temp_dir)
        self.assertTrue(analyzer._is_contract_file("api/openapi.yaml"))
        self.assertTrue(analyzer._is_contract_file("services/swagger.json"))
        self.assertTrue(analyzer._is_contract_file("schemas/event.avsc"))
        self.assertFalse(analyzer._is_contract_file("services/orders/main.go"))


if __name__ == "__main__":
    unittest.main()

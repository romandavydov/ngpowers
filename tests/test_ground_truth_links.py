#!/usr/bin/env python3
import os
import sys
import shutil
import tempfile
import unittest

_test_dir = os.path.dirname(os.path.abspath(__file__))
_verify_scripts = os.path.abspath(os.path.join(_test_dir, "..", "skills", "ngpowers-verify", "scripts"))
if _verify_scripts not in sys.path:
    sys.path.insert(0, _verify_scripts)

from detect_spec_drift import check_spec_drift_for_component


class TestGroundTruthLinks(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.svc_dir = os.path.join(self.temp_dir, "services", "billing")
        os.makedirs(self.svc_dir, exist_ok=True)

        # Create real code file
        self.code_file = os.path.join(self.svc_dir, "billing.go")
        with open(self.code_file, "w", encoding="utf-8") as f:
            f.write("package billing\n")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_broken_pointer_detection(self):
        spec_path = os.path.join(self.svc_dir, "service_spec.md")
        # Link points to existing billing.go AND non-existent missing_file.go
        with open(spec_path, "w", encoding="utf-8") as f:
            f.write("""# Billing Spec
- [Billing Service](file:///services/billing/billing.go#L1-L10)
- [Broken Handler](file:///services/billing/non_existent_handler.go#L20-L30)
""")

        res = check_spec_drift_for_component(spec_path, self.temp_dir)
        self.assertTrue(res["has_drift"])
        self.assertEqual(res["broken_pointers_count"], 1)
        self.assertIn("services/billing/non_existent_handler.go", res["broken_pointers"][0])


if __name__ == "__main__":
    unittest.main()

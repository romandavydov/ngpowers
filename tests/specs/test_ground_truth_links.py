#!/usr/bin/env python3
import os
import sys
import shutil
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from ngpowers.specs.detect_spec_drift import check_spec_drift_for_component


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

    def test_absolute_uri_with_spaces_and_component_relative_link(self):
        spec = Path(self.svc_dir) / "service_spec.md"
        doc = Path(self.temp_dir) / "shared notes.md"
        doc.touch()
        spec.write_text(f"[notes]({doc.as_uri()}#intro) [code](file:///billing.go)", encoding="utf-8")
        result = check_spec_drift_for_component(str(spec), self.temp_dir)
        self.assertEqual(result["broken_pointers"], [])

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

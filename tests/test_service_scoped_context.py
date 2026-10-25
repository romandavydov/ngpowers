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

from load_config import get_component_scope, get_component_spec
from repo_skeletonizer import RepoSkeletonizer


class TestServiceScopedContext(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.ng_dir = os.path.join(self.temp_dir, ".ngpowers")
        os.makedirs(self.ng_dir, exist_ok=True)

        # Create service directories and sample files
        self.svc_auth = os.path.join(self.temp_dir, "services", "auth")
        self.pkg_common = os.path.join(self.temp_dir, "pkg", "common")
        os.makedirs(self.svc_auth, exist_ok=True)
        os.makedirs(self.pkg_common, exist_ok=True)

        with open(os.path.join(self.svc_auth, "auth.py"), "w", encoding="utf-8") as f:
            f.write("def login(user: str, pwd: str) -> bool:\n    # implementation\n    return True\n")

        with open(os.path.join(self.pkg_common, "utils.py"), "w", encoding="utf-8") as f:
            f.write("def hash_pwd(pwd: str) -> str:\n    # implementation\n    return 'hashed'\n")

        with open(os.path.join(self.svc_auth, "service_spec.md"), "w", encoding="utf-8") as f:
            f.write("# Auth Service Spec\nInvariant: Passwords must be hashed.\n")

        # Create config.yml with depends_on
        config_data = {
            "version": "1.0",
            "project": {"name": "TestMonorepo"},
            "components": {
                "auth-svc": {
                    "path": "services/auth",
                    "depends_on": ["pkg/common"],
                    "spec": "service_spec.md"
                },
                "pkg/common": {
                    "path": "pkg/common",
                    "depends_on": []
                }
            }
        }
        with open(os.path.join(self.ng_dir, "config.yml"), "w", encoding="utf-8") as f:
            yaml.dump(config_data, f)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_get_component_scope(self):
        scope = get_component_scope("auth-svc", project_root=self.temp_dir)
        self.assertIn("services/auth", scope)
        self.assertIn("pkg/common", scope)

    def test_get_component_spec(self):
        spec_path = get_component_spec("auth-svc", project_root=self.temp_dir)
        self.assertIsNotNone(spec_path)
        self.assertTrue(os.path.isfile(spec_path))
        self.assertTrue(spec_path.endswith("service_spec.md"))

    def test_repo_skeletonizer_service_scope(self):
        skeletonizer = RepoSkeletonizer(project_root=self.temp_dir)
        scope_paths = get_component_scope("auth-svc", project_root=self.temp_dir)
        res = skeletonizer.skeletonize_paths(scope_paths)

        self.assertEqual(res["files_count"], 2)
        skeletons = res["skeletons"]
        self.assertIn("services/auth/auth.py", skeletons)
        self.assertIn("pkg/common/utils.py", skeletons)
        self.assertIn("login", skeletons["services/auth/auth.py"])


if __name__ == "__main__":
    unittest.main()

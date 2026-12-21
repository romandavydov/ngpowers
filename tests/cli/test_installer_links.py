#!/usr/bin/env python3
"""Fast unit tests for ngpowers.cli.installer_links."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ngpowers.cli import installer_links


class TestInstallerLinks(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_links_"))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))

    def test_get_ngpowers_home_respects_env_and_default(self):
        custom = str(self.tmp / "custom_home")
        with mock.patch.dict(os.environ, {"NGPOWERS_HOME": custom}):
            self.assertEqual(installer_links.get_ngpowers_home(), os.path.abspath(custom))

        env_clean = {k: v for k, v in os.environ.items() if k != "NGPOWERS_HOME"}
        with mock.patch.dict(os.environ, env_clean, clear=True):
            home = installer_links.get_ngpowers_home()
            self.assertEqual(os.path.basename(home), ".ngpowers")

    def test_create_detect_and_remove_links_and_empty_dirs(self):
        target_dir = self.tmp / "target_dir"
        target_dir.mkdir()
        (target_dir / "file.txt").write_text("hello\n", encoding="utf-8")

        link_dir = self.tmp / "link_dir"
        installer_links.create_symlink(str(target_dir), str(link_dir), is_dir=True)
        self.assertTrue(installer_links.is_junction_or_symlink(str(link_dir)))
        self.assertFalse(installer_links.is_junction_or_symlink(str(target_dir)))
        self.assertTrue((link_dir / "file.txt").is_file())

        # _remove_dir_if_empty must preserve junctions and non-empty real dirs
        installer_links._remove_dir_if_empty(str(link_dir))
        self.assertTrue(installer_links.is_junction_or_symlink(str(link_dir)))
        installer_links._remove_dir_if_empty(str(target_dir))
        self.assertTrue(target_dir.is_dir())

        empty_dir = self.tmp / "empty_dir"
        empty_dir.mkdir()
        installer_links._remove_dir_if_empty(str(empty_dir))
        self.assertFalse(empty_dir.exists())

        # Unlinking junction must preserve target_dir contents
        installer_links.remove_single_link(str(link_dir))
        self.assertFalse(os.path.lexists(str(link_dir)))
        self.assertTrue((target_dir / "file.txt").is_file())

    def test_is_managed_skill_copy_and_cleanup_legacy_scripts_link(self):
        fw_root = self.tmp / "fw_root"
        fw_root.mkdir()
        legacy_target = str(fw_root / "scripts")  # does not exist -> dangling

        skill_copy = self.tmp / "ngpowers-demo"
        skill_copy.mkdir()
        self.assertFalse(installer_links._is_managed_skill_copy(str(skill_copy)))
        (skill_copy / installer_links.MANAGED_SKILL_MARKER).write_text("{}", encoding="utf-8")
        self.assertTrue(installer_links._is_managed_skill_copy(str(skill_copy)))

        env_legacy = self.tmp / "env_legacy"
        env_legacy.mkdir()
        installer_links.create_symlink(legacy_target, str(env_legacy / "scripts"), is_dir=True)
        self.assertTrue(installer_links.cleanup_legacy_scripts_link(str(env_legacy), str(fw_root)))
        self.assertFalse(os.path.lexists(str(env_legacy / "scripts")))
        self.assertFalse(installer_links.cleanup_legacy_scripts_link(str(env_legacy), str(fw_root)))

        # External link & real user scripts directory are untouched
        ext_target = self.tmp / "ext_scripts"
        ext_target.mkdir()
        env_ext = self.tmp / "env_ext"
        env_ext.mkdir()
        installer_links.create_symlink(str(ext_target), str(env_ext / "scripts"), is_dir=True)
        self.assertFalse(installer_links.cleanup_legacy_scripts_link(str(env_ext), str(fw_root)))
        self.assertTrue(installer_links.is_junction_or_symlink(str(env_ext / "scripts")))

        env_real = self.tmp / "env_real"
        (env_real / "scripts").mkdir(parents=True)
        self.assertFalse(installer_links.cleanup_legacy_scripts_link(str(env_real), str(fw_root)))
        self.assertTrue((env_real / "scripts").is_dir())

    def test_auto_discover_envs_manifest_and_managed_gitignore(self):
        proj = self.tmp / "proj"
        proj.mkdir()
        self.assertEqual(installer_links.auto_discover_envs(str(proj)), ["antigravity"])

        (proj / ".cursor").mkdir()
        (proj / ".claude").mkdir()
        discovered = installer_links.auto_discover_envs(str(proj))
        self.assertEqual(discovered, ["cursor", "claude"])

        # Manifest load/save roundtrip & corrupt fallback
        ngp_dir = proj / ".ngpowers"
        ngp_dir.mkdir()
        self.assertEqual(installer_links._load_manifest(str(ngp_dir)), {})
        (ngp_dir / ".installed_manifest.json").write_text("{bad json", encoding="utf-8")
        self.assertEqual(installer_links._load_manifest(str(ngp_dir)), {})
        sample = {"install_scope": "project", "managed_skills": ["ngpowers-plan"]}
        installer_links._save_manifest(str(ngp_dir), sample)
        self.assertEqual(installer_links._load_manifest(str(ngp_dir)), sample)

        # Managed gitignore skipped without .git, active when .git exists
        installer_links._sync_managed_gitignore(str(proj), ["cursor", "antigravity"])
        self.assertFalse((proj / ".gitignore").exists())

        (proj / ".git").mkdir()
        (proj / ".gitignore").write_text("dist/\n", encoding="utf-8")
        installer_links._sync_managed_gitignore(str(proj), ["cursor", "antigravity"])
        gi_text = (proj / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("dist/", gi_text)
        self.assertIn(".cursor/rules/ngpowers/", gi_text)
        self.assertIn(".agents/skills/", gi_text)
        self.assertNotIn("scripts/", gi_text)

        installer_links._strip_managed_gitignore(str(proj))
        self.assertEqual((proj / ".gitignore").read_text(encoding="utf-8"), "dist/\n")

    def test_has_non_framework_entries_safe_replace_and_sync_shared_subdir(self):
        src = self.tmp / "fw_rules"
        (src / "sub").mkdir(parents=True)
        (src / "core.md").write_text("# core\n", encoding="utf-8")
        (src / "sub" / "extra.md").write_text("# sub\n", encoding="utf-8")

        # 1. Pure mirror (even with nested junction) -> _has_non_framework_entries is False
        nested_target = self.tmp / "nested_target"
        nested_target.mkdir()
        (nested_target / "untouched.txt").write_text("safe\n", encoding="utf-8")

        dst_pure = self.tmp / "dst_pure"
        (dst_pure / "sub").mkdir(parents=True)
        (dst_pure / "core.md").write_text("# old copy\n", encoding="utf-8")
        installer_links.create_symlink(str(nested_target), str(dst_pure / "sub" / "nested_lnk"), is_dir=True)
        # Missing folder inside src or extra subdir -> True; let's add sub/nested_lnk dir to src too
        (src / "sub" / "nested_lnk").mkdir()

        self.assertFalse(installer_links._has_non_framework_entries(str(dst_pure), str(src)))

        # Extra file, extra subdir, or subdir missing in src -> True
        dst_extra_file = self.tmp / "dst_extra_file"
        dst_extra_file.mkdir()
        (dst_extra_file / "custom.md").write_text("# custom\n", encoding="utf-8")
        self.assertTrue(installer_links._has_non_framework_entries(str(dst_extra_file), str(src)))

        dst_extra_dir = self.tmp / "dst_extra_dir"
        (dst_extra_dir / "user_dir").mkdir(parents=True)
        self.assertTrue(installer_links._has_non_framework_entries(str(dst_extra_dir), str(src)))

        missing_src = self.tmp / "missing_src"
        self.assertTrue(installer_links._has_non_framework_entries(str(dst_pure), str(missing_src)))

        # 2. _sync_shared_subdir replaces pure copy with junction (without deleting nested_target!)
        installer_links._sync_shared_subdir(str(src), str(dst_pure))
        self.assertTrue(installer_links.is_junction_or_symlink(str(dst_pure)))
        self.assertTrue((nested_target / "untouched.txt").is_file())
        self.assertTrue((dst_pure / "sub" / "extra.md").is_file())

        # 3. _sync_shared_subdir preserves dir with custom user files (creates no overwrite)
        installer_links._sync_shared_subdir(str(src), str(dst_extra_file))
        self.assertFalse(installer_links.is_junction_or_symlink(str(dst_extra_file)))
        self.assertTrue((dst_extra_file / "custom.md").is_file())


if __name__ == "__main__":
    unittest.main()

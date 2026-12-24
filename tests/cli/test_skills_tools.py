#!/usr/bin/env python3
"""Unit tests for ngpowers.skills_tools (init_skill, quick_validate, package_skill)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from ngpowers.skills_tools import init_skill, package_skill, quick_validate

ROOT = Path(__file__).resolve().parents[2]


class TestSkillsTools(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_skills_tools_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_init_skill_rejects_invalid_and_traversal_names(self) -> None:
        target = self.tmp / "skills"
        target.mkdir(parents=True, exist_ok=True)
        bad_names = [
            "",
            "../escape",
            "a/b",
            "a\\b",
            "MySkill",
            "my_skill",
            "-leading",
            "trailing-",
            "double--hyphen",
            "a" * 65,
            "valid-name\n",
        ]
        for bad in bad_names:
            with self.subTest(name=bad):
                self.assertIsNotNone(init_skill.validate_skill_name(bad))
                self.assertIsNone(init_skill.init_skill(bad, str(target)))
        self.assertEqual(list(target.iterdir()), [])
        self.assertFalse((self.tmp / "escape").exists())

    def test_init_skill_valid_max_len_and_neutral_template(self) -> None:
        target = self.tmp / "skills"
        name_64 = "a" * 64
        created = init_skill.init_skill(name_64, str(target))
        self.assertIsNotNone(created)
        assert created is not None
        self.assertTrue((created / "SKILL.md").is_file())
        self.assertTrue((created / "references" / "api_reference.md").is_file())
        self.assertTrue((created / "assets" / "example_asset.txt").is_file())
        self.assertFalse((created / "scripts").exists())

        content = (created / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("author: [TODO: Your Name or Team]", content)
        self.assertNotIn("Roman Davydov", content)
        self.assertNotIn("Claude", content)
        self.assertNotIn(
            "Claude",
            (created / "references" / "api_reference.md").read_text(encoding="utf-8"),
        )
        self.assertNotIn(
            "Claude",
            (created / "assets" / "example_asset.txt").read_text(encoding="utf-8"),
        )

        custom_dir = init_skill.init_skill("team-helper", str(target), author="Platform Team")
        self.assertIsNotNone(custom_dir)
        assert custom_dir is not None
        custom_md = (custom_dir / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("author: Platform Team", custom_md)

    def test_init_skill_cli_help_no_py_leak(self) -> None:
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT)
        env["FRAMEWORK_ROOT"] = str(ROOT)
        cp = subprocess.run(
            [sys.executable, "-m", "ngpowers", "init-skill", "--help"],
            cwd=str(self.tmp),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertIn("ngpowers init-skill", cp.stdout)
        self.assertIn("64", cp.stdout)
        self.assertNotIn(".py", cp.stdout)

    def test_quick_validate_name_dir_match_length_and_todo(self) -> None:
        # Freshly scaffolded skill passes loose validation, fails --strict due to [TODO:
        created = init_skill.init_skill("fresh-skill", str(self.tmp / "skills"))
        self.assertIsNotNone(created)
        assert created is not None
        ok_loose, _ = quick_validate.validate_skill(created, strict=False)
        self.assertTrue(ok_loose)
        ok_strict, msg_strict = quick_validate.validate_skill(created, strict=True)
        self.assertFalse(ok_strict)
        self.assertIn("[TODO", msg_strict)

        # Name/dir mismatch rejected
        mismatch_dir = self.tmp / "skills" / "dir-a"
        mismatch_dir.mkdir(parents=True, exist_ok=True)
        (mismatch_dir / "SKILL.md").write_text(
            "---\nname: dir-b\ndescription: Valid desc.\n---\n# Title\nNever fail silently.\n",
            encoding="utf-8",
        )
        ok_mm, msg_mm = quick_validate.validate_skill(mismatch_dir)
        self.assertFalse(ok_mm)
        self.assertIn("does not match directory", msg_mm)

        # Name > 64 chars rejected
        long_name = "b" * 65
        long_dir = self.tmp / "skills" / long_name
        long_dir.mkdir(parents=True, exist_ok=True)
        (long_dir / "SKILL.md").write_text(
            f"---\nname: {long_name}\ndescription: Valid desc.\n---\n# Title\nNever fail silently.\n",
            encoding="utf-8",
        )
        ok_len, msg_len = quick_validate.validate_skill(long_dir)
        self.assertFalse(ok_len)
        self.assertIn("max length", msg_len)

        # [TODO: in body also warns and fails --strict
        todo_body = self.tmp / "skills" / "todo-body"
        todo_body.mkdir(parents=True, exist_ok=True)
        (todo_body / "SKILL.md").write_text(
            "---\nname: todo-body\ndescription: Valid desc.\n---\n# Title\nNever fail. [TODO: finish]\n",
            encoding="utf-8",
        )
        ok_tb, msg_tb = quick_validate.validate_skill(todo_body, strict=True)
        self.assertFalse(ok_tb)
        self.assertIn("[TODO", msg_tb)

        # Quoted [TODO: inside inline code or fenced code block does not warn
        quoted_todo = self.tmp / "skills" / "quoted-todo"
        quoted_todo.mkdir(parents=True, exist_ok=True)
        (quoted_todo / "SKILL.md").write_text(
            "---\nname: quoted-todo\ndescription: Valid desc.\n---\n"
            "# Title\nMUST NOT leave `[TODO:` markers in prose.\n\n"
            "```markdown\n[TODO: example inside fence]\n```\n",
            encoding="utf-8",
        )
        ok_qt, msg_qt, warns_qt = quick_validate.inspect_skill(quoted_todo)
        self.assertTrue(ok_qt, msg_qt)
        self.assertEqual(warns_qt, [])
        ok_qt_strict, msg_qt_strict = quick_validate.validate_skill(quoted_todo, strict=True)
        self.assertTrue(ok_qt_strict, msg_qt_strict)

        # Target skill passes --strict with zero warnings
        valid, msg, warns = quick_validate.inspect_skill(ROOT / "skills" / "ngpowers-skill-creator")
        self.assertTrue(valid, msg)
        self.assertEqual(warns, [])

    def test_quick_validate_guardrail_ignores_fenced_and_inline_code(self) -> None:
        code_only = self.tmp / "skills" / "code-only-guardrail"
        code_only.mkdir(parents=True, exist_ok=True)
        (code_only / "SKILL.md").write_text(
            "---\nname: code-only-guardrail\ndescription: Valid concise desc.\n---\n"
            "# Title\nStatus badge: `BLOCKED`.\n\n"
            "```markdown\n- Fixed upload failures.\nstatus=error\n```\n",
            encoding="utf-8",
        )
        ok_code, msg_code, warns_code = quick_validate.inspect_skill(code_only)
        self.assertTrue(ok_code, msg_code)
        self.assertTrue(any("guardrail" in w.lower() for w in warns_code), warns_code)

        prose_ok = self.tmp / "skills" / "prose-guardrail"
        prose_ok.mkdir(parents=True, exist_ok=True)
        (prose_ok / "SKILL.md").write_text(
            "---\nname: prose-guardrail\ndescription: Valid concise desc.\n---\n"
            "# Title\nMUST NOT modify files when input is empty; stop and report the error.\n",
            encoding="utf-8",
        )
        ok_prose, msg_prose, warns_prose = quick_validate.inspect_skill(prose_ok)
        self.assertTrue(ok_prose, msg_prose)
        self.assertEqual(warns_prose, [])

    def test_package_skill_strict_filtering_and_size_limit(self) -> None:
        dist = self.tmp / "dist"
        skill_dir = self.tmp / "skills" / "warn-pkg"
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(
            "---\nname: warn-pkg\ndescription: " + ("x" * 260) + "\n---\n# Title\nNever fail.\n",
            encoding="utf-8",
        )
        # Default strict=True rejects warnings
        self.assertIsNone(package_skill.package_skill(skill_dir, dist))
        self.assertFalse((dist / "warn-pkg.zip").exists())

        # strict=False permits warnings
        z_loose = package_skill.package_skill(skill_dir, dist, strict=False)
        self.assertIsNotNone(z_loose)
        assert z_loose is not None and z_loose.is_file()

        # Clean skill filtering test
        clean_dir = self.tmp / "skills" / "clean-pkg"
        (clean_dir / "references").mkdir(parents=True, exist_ok=True)
        (clean_dir / "__pycache__").mkdir(parents=True, exist_ok=True)
        (clean_dir / "SKILL.md").write_text(
            "---\nname: clean-pkg\ndescription: Valid concise skill.\n---\n# Title\nStop on error.\n",
            encoding="utf-8",
        )
        (clean_dir / "references" / "guide.md").write_text("# Guide\n", encoding="utf-8")
        (clean_dir / "__pycache__" / "mod.pyc").write_bytes(b"bytecode")
        (clean_dir / "extra.pyc").write_bytes(b"bytecode")
        (clean_dir / ".DS_Store").write_bytes(b"junk")
        (clean_dir / "Thumbs.db").write_bytes(b"junk")

        outside = self.tmp / "outside.txt"
        outside.write_text("secret", encoding="utf-8")
        link_created = False
        try:
            os.symlink(outside, clean_dir / "leak.txt")
            link_created = True
        except (OSError, NotImplementedError):
            pass

        z_clean = package_skill.package_skill(clean_dir, dist)
        self.assertIsNotNone(z_clean)
        assert z_clean is not None
        with zipfile.ZipFile(z_clean, "r") as zf:
            names = set(zf.namelist())
        self.assertIn("clean-pkg/SKILL.md", names)
        self.assertIn("clean-pkg/references/guide.md", names)
        self.assertFalse(any("__pycache__" in n or n.endswith(".pyc") for n in names), names)
        self.assertFalse(any(n.endswith((".DS_Store", "Thumbs.db")) for n in names), names)
        if link_created:
            self.assertNotIn("clean-pkg/leak.txt", names)

        # Oversized file fails closed with no partial zip
        big_dir = self.tmp / "skills" / "big-pkg"
        big_dir.mkdir(parents=True, exist_ok=True)
        (big_dir / "SKILL.md").write_text(
            "---\nname: big-pkg\ndescription: Valid concise skill.\n---\n# Title\nStop on error.\n",
            encoding="utf-8",
        )
        (big_dir / "blob.bin").write_bytes(b"0" * 128)
        with patch.object(package_skill, "MAX_PACKAGE_FILE_BYTES", 64):
            res = package_skill.package_skill(big_dir, dist)
        self.assertIsNone(res)
        self.assertFalse((dist / "big-pkg.zip").exists())

    def test_package_skill_skips_symlinked_files_and_dirs_deterministically(self) -> None:
        dist = self.tmp / "dist"
        skill_dir = self.tmp / "skills" / "sym-pkg"
        (skill_dir / "linked_dir").mkdir(parents=True, exist_ok=True)
        (skill_dir / "real_dir").mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(
            "---\nname: sym-pkg\ndescription: Valid concise skill.\n---\n# Title\nStop on error.\n",
            encoding="utf-8",
        )
        (skill_dir / "real_dir" / "keep.md").write_text("# Keep\n", encoding="utf-8")
        (skill_dir / "linked_dir" / "secret.md").write_text("# Linked dir secret\n", encoding="utf-8")
        (skill_dir / "linked_file.txt").write_text("linked file secret\n", encoding="utf-8")

        fake_symlinks = {
            os.path.normcase(os.path.abspath(str(skill_dir / "linked_dir"))),
            os.path.normcase(os.path.abspath(str(skill_dir / "linked_file.txt"))),
        }
        orig_is_symlink = Path.is_symlink

        def _fake_is_symlink(path_self: Path) -> bool:
            if os.path.normcase(os.path.abspath(str(path_self))) in fake_symlinks:
                return True
            return orig_is_symlink(path_self)

        with patch.object(Path, "is_symlink", autospec=True, side_effect=_fake_is_symlink):
            z_sym = package_skill.package_skill(skill_dir, dist)
        self.assertIsNotNone(z_sym)
        assert z_sym is not None
        with zipfile.ZipFile(z_sym, "r") as zf:
            names = set(zf.namelist())
        self.assertIn("sym-pkg/SKILL.md", names)
        self.assertIn("sym-pkg/real_dir/keep.md", names)
        self.assertNotIn("sym-pkg/linked_file.txt", names)
        self.assertFalse(any("linked_dir" in n for n in names), names)


if __name__ == "__main__":
    unittest.main()

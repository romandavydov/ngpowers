#!/usr/bin/env python3
"""
Unit tests for fast_lint.py (In-process syntax and delimiter validation).
"""

import os
import sys
import unittest
import tempfile
import shutil

_scripts_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "scripts"))
if _scripts_dir not in sys.path:
    sys.path.insert(0, _scripts_dir)

from fast_lint import FastLinter, fast_lint_file


class TestFastLint(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="ngp_test_lint_")
        self.linter = FastLinter(project_root=self.temp_dir)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_valid_python_syntax(self):
        py_file = os.path.join(self.temp_dir, "valid.py")
        with open(py_file, "w", encoding="utf-8") as f:
            f.write("def add(a: int, b: int) -> int:\n    return a + b\n")

        res = self.linter.lint_file(py_file)
        self.assertEqual(res.get("status"), "ok")
        self.assertEqual(len(res.get("errors", [])), 0)
        self.assertEqual(res.get("language"), "python")

    def test_invalid_python_syntax(self):
        py_file = os.path.join(self.temp_dir, "invalid.py")
        with open(py_file, "w", encoding="utf-8") as f:
            f.write("def add(a: int, b: int)\n    return a + b\n")  # Missing colon

        res = self.linter.lint_file(py_file)
        self.assertEqual(res.get("status"), "syntax_error")
        self.assertTrue(len(res.get("errors", [])) > 0)

    def test_valid_json_syntax(self):
        json_file = os.path.join(self.temp_dir, "valid.json")
        with open(json_file, "w", encoding="utf-8") as f:
            f.write('{"name": "test", "active": true}')

        res = self.linter.lint_file(json_file)
        self.assertEqual(res.get("status"), "ok")

    def test_invalid_json_syntax(self):
        json_file = os.path.join(self.temp_dir, "invalid.json")
        with open(json_file, "w", encoding="utf-8") as f:
            f.write('{"name": "test", "active": true,}')  # Trailing comma

        res = self.linter.lint_file(json_file)
        self.assertEqual(res.get("status"), "syntax_error")

    def test_unclosed_delimiter_typescript(self):
        ts_file = os.path.join(self.temp_dir, "unclosed.ts")
        with open(ts_file, "w", encoding="utf-8") as f:
            f.write("function test() {\n    console.log('hello';\n")  # Missing ')' and '}'

        res = self.linter.lint_file(ts_file)
        self.assertEqual(res.get("status"), "syntax_error")
        self.assertTrue(any("Unclosed delimiter" in e for e in res.get("errors", [])))

    def test_delimiters_inside_strings_and_comments_ignored(self):
        ts_file = os.path.join(self.temp_dir, "valid_strings.ts")
        with open(ts_file, "w", encoding="utf-8") as f:
            f.write(
                "function formatMsg(): string {\n"
                "    const s = 'unmatched ) and [ inside string';\n"
                "    const t = `template { literal`; // inline comment with (\n"
                "    /* block comment with } and ] */\n"
                "    return s + t;\n"
                "}\n"
            )

        res = self.linter.lint_file(ts_file)
        self.assertEqual(res.get("status"), "ok", msg=f"Unexpected lint errors: {res.get('errors')}")


if __name__ == "__main__":
    unittest.main()

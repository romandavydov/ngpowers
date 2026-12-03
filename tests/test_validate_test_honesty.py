import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import validate_test_honesty as vth


class TestValidateTestHonesty(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ngp_vth_")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_load_test_honesty_config_merges_custom_lists(self):
        (self.root / ".ngpowers").mkdir()
        (self.root / ".ngpowers" / "config.yml").write_text(
            'version: "2.0"\n'
            'test_honesty:\n'
            '  business_api_tokens: ["/v2/", "  ", "/orders"]\n'
            '  forbidden_sql_tables: ["users"]\n'
            '  swallowed_try_markers: "not_a_list"\n',
            encoding="utf-8",
        )
        cfg = vth.load_test_honesty_config(str(self.root))
        self.assertEqual(cfg["business_api_tokens"], ["/v2/", "/orders"])
        self.assertEqual(cfg["forbidden_sql_tables"], ["users"])
        # Non-list custom value keeps default
        self.assertEqual(cfg["swallowed_try_markers"], ["expect"])

    def test_extract_brace_block_comments_strings_backticks_and_nesting(self):
        code = (
            "func f() {\n"
            "  // line comment with } brace\n"
            "  /* block comment with } and * / inside */\n"
            '  s := "escaped \\"} quote"\n'
            "  raw := `raw \\` + \"}\"\n"
            "  if ok { a := 1 / 2 }\n"
            "} trailing"
        )
        start = code.index("{")
        block, end_idx = vth.extract_brace_block(code, start)
        self.assertTrue(block.startswith("{"))
        self.assertTrue(block.endswith("}"))
        self.assertIn("a := 1 / 2", block)
        self.assertEqual(code[end_idx:].strip(), "trailing")

        # Backtick raw string does NOT treat backslash as escape before closing backtick
        raw_code = "{ s := `abc\\`; x := 1 } after"
        raw_block, raw_end = vth.extract_brace_block(raw_code, 0)
        self.assertEqual(raw_block, "{ s := `abc\\`; x := 1 }")
        self.assertEqual(raw_code[raw_end:].strip(), "after")

        # Unterminated block returns to end of text
        unterm = "{ a := 1"
        u_block, u_end = vth.extract_brace_block(unterm, 0)
        self.assertEqual(u_block, unterm)
        self.assertEqual(u_end, len(unterm))

        # line_number_at accuracy
        self.assertEqual(vth.line_number_at("a\nb\nc", 0), 1)
        self.assertEqual(vth.line_number_at("a\nb\nc", 2), 2)
        self.assertEqual(vth.line_number_at("a\nb\nc", 4), 3)

    def test_scan_go_helper_assert_funcs_and_go_package_rules(self):
        pkg = self.root / "pkg"
        pkg.mkdir()
        helper_src = (
            "package demo\n"
            "import \"testing\"\n"
            "func TestIgnoredAsHelper(t *testing.T) {\n"
            "    t.Fatal(\"boom\")\n"
            "}\n"
            "func mustEqual(t *testing.T, a, b int) {\n"
            "    if a != b { t.Fatalf(\"%d != %d\", a, b) }\n"
            "}\n"
            "func noopHelper(t *testing.T) {\n"
            "    _ = 1\n"
            "}\n"
            "func checkMock(t *testing.T, m any) {\n"
            "    _ = \"ExpectationsWereMet\"\n"
            "}\n"
        )
        helpers = vth.scan_go_helper_assert_funcs([("pkg/h_test.go", helper_src)])
        self.assertIn("mustEqual", helpers)
        self.assertIn("checkMock", helpers)
        self.assertNotIn("TestIgnoredAsHelper", helpers)
        self.assertNotIn("noopHelper", helpers)

        bad_go = (
            "package demo\n"
            "import \"testing\"\n"
            "func TestSwallowAndEmpty(t *testing.T) {\n"
            "    defer func() { recover() }()\n"
            "    _ = 1\n"
            "}\n"
        )
        (pkg / "bad_test.go").write_text(bad_go, encoding="utf-8")
        viols = vth.scan_go_package("pkg", ["pkg/bad_test.go"], str(self.root))
        rules = {v["rule"] for v in viols}
        self.assertIn("GO_RECOVER_SWALLOW", rules)
        self.assertIn("GO_ZERO_ASSERT", rules)


if __name__ == "__main__":
    unittest.main()

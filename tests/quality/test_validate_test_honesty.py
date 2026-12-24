import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import ngpowers.quality.validate_test_honesty as vth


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
            "  /* block comment with / and * and } before * / inside */\n"
            '  /*x*//*}*/\n'
            '  s := "plain } still in string \\"}"\n'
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

    def test_new_honesty_rules_waits_conditional_visible_and_go_sleep(self):
        # Go test with time.Sleep vs commented time.Sleep
        pkg = self.root / "pkg"
        pkg.mkdir()
        go_src = (
            "package demo\n"
            'import ("testing"; "time")\n'
            "func TestWithSleep(t *testing.T) {\n"
            "    // time.Sleep(10 * time.Millisecond)\n"
            "    time.Sleep(10 * time.Millisecond)\n"
            "    if 1 != 1 { t.Fatal(\"fail\") }\n"
            "}\n"
        )
        (pkg / "sleep_test.go").write_text(go_src, encoding="utf-8")
        go_viols = vth.scan_go_package("pkg", ["pkg/sleep_test.go"], str(self.root))
        sleep_viols = [v for v in go_viols if v["rule"] == "GO_HARDCODED_SLEEP"]
        self.assertEqual(len(sleep_viols), 1)
        self.assertEqual(sleep_viols[0]["line"], 5)

        # Playwright spec with waitForTimeout, conditional isVisible without else, and valid if/else
        e2e_dir = self.root / "tests"
        e2e_dir.mkdir()
        spec_src = (
            "import { test, expect } from '@playwright/test';\n"
            "test('flaky patterns', async ({ page }) => {\n"
            "  // await page.waitForTimeout(100);\n"
            "  await page.waitForTimeout(500);\n"
            "  if (await page.getByRole('button').isVisible()) {\n"
            "    await expect(page.getByRole('button')).toBeEnabled();\n"
            "  }\n"
            "  if (await page.getByText('ok').isVisible()) {\n"
            "    await expect(page.getByText('ok')).toBeVisible();\n"
            "  } else {\n"
            "    await expect(page.getByText('empty')).toBeVisible();\n"
            "  }\n"
            "});\n"
        )
        spec_path = e2e_dir / "ui.spec.ts"
        spec_path.write_text(spec_src, encoding="utf-8")
        e2e_viols = vth.scan_e2e_spec("tests/ui.spec.ts", str(self.root))
        e2e_rules = [v["rule"] for v in e2e_viols]
        self.assertEqual(e2e_rules.count("E2E_HARDCODED_WAIT"), 1)
        self.assertEqual(e2e_rules.count("E2E_CONDITIONAL_VISIBLE_SKIP"), 1)

    def test_external_e2e_root_scanned_in_full_and_diff_modes(self):
        import subprocess

        app_dir = self.root / "app"
        ext_e2e = self.root / "qa-e2e"
        (app_dir / ".ngpowers").mkdir(parents=True)
        (ext_e2e / "specs").mkdir(parents=True)

        (app_dir / ".ngpowers" / "config.yml").write_text(
            'version: "2.0"\n'
            "verify:\n"
            "  testing_tiers:\n"
            "    ui_e2e:\n"
            "      enabled: true\n"
            '      path: "../qa-e2e"\n',
            encoding="utf-8",
        )

        bad_spec = ext_e2e / "specs" / "checkout.spec.ts"
        bad_spec.write_text(
            "test('bad', async ({ page }) => {\n"
            "  await page.waitForTimeout(200);\n"
            "});\n",
            encoding="utf-8",
        )

        # Full audit scans external directory
        full_res = vth.run_audit(str(app_dir), [], diff_only=False)
        self.assertFalse(full_res["passed"])
        self.assertEqual(full_res["scanned_e2e_spec_files"], 1)
        self.assertEqual(full_res["violations"][0]["rule"], "E2E_HARDCODED_WAIT")

        # Separate git repo in external E2E: committed clean file vs untracked dirty file in diff mode
        subprocess.run(["git", "init", "-b", "main"], cwd=str(ext_e2e), check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(ext_e2e), check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=str(ext_e2e), check=True, capture_output=True)

        clean_spec = ext_e2e / "specs" / "legacy.spec.ts"
        clean_spec.write_text("test('legacy', async ({ page }) => { await page.waitForTimeout(50); });\n", encoding="utf-8")
        subprocess.run(["git", "add", "specs/legacy.spec.ts"], cwd=str(ext_e2e), check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=str(ext_e2e), check=True, capture_output=True)

        # Now only checkout.spec.ts is untracked/changed in external repo
        diff_res = vth.run_audit(str(app_dir), [], diff_only=True)
        self.assertEqual(diff_res["scan_mode"], "diff")
        self.assertEqual(diff_res["scanned_e2e_spec_files"], 1)
        self.assertIn("checkout.spec.ts", diff_res["violations"][0]["file"])

    def test_python_test_honesty_ast_rules_helpers_and_opt_outs(self):
        tdir = self.root / "tests"
        tdir.mkdir()
        (tdir / "test_py_rules.py").write_text(
            "import asyncio, time, unittest\n"
            "\n"
            "def verify_ok(a, b):\n"
            "    assert a == b\n"
            "\n"
            "def transitive_helper(x):\n"
            "    verify_ok(x, 1)\n"
            "\n"
            "class Suite(unittest.TestCase):\n"
            "    def test_valid_via_helper_and_fixture_strings(self):\n"
            "        fake_fixture = '''def test_zero(): pass\ntime.sleep(99)'''\n"
            "        transitive_helper(1)\n"
            "        self.assertIn('test_zero', fake_fixture)\n"
            "\n"
            "    @unittest.skipIf(False, 'conditional is fine')\n"
            "    def test_conditional_skip_ok(self):\n"
            "        self.assertEqual(len([1, 2]), 2)\n"
            "\n"
            "    # @allow-zero-assert\n"
            "    def test_smoke_opt_out(self):\n"
            "        _ = 42\n"
            "\n"
            "    def test_zero_assert(self):\n"
            "        _ = 1 + 2\n"
            "\n"
            "    def test_swallowed_and_tautology_and_sleep(self):\n"
            "        try:\n"
            "            assert 1 == 2\n"
            "        except AssertionError:\n"
            "            pass\n"
            "        assert True\n"
            "        self.assertEqual(5, 5)\n"
            "        time.sleep(0.01)\n"
            "\n"
            "    @unittest.skip('no reason')\n"
            "    def test_unconditional_skip(self):\n"
            "        self.assertTrue(False)\n"
            "\n"
            "    # @allow-skip\n"
            "    @unittest.skip('allowed')\n"
            "    def test_allowed_skip(self):\n"
            "        self.assertFalse(True)\n",
            encoding="utf-8",
        )
        res = vth.run_audit(str(self.root), [], diff_only=False)
        self.assertFalse(res["passed"])
        self.assertEqual(res["scanned_python_test_files"], 1)
        by_rule = res["by_rule"]
        self.assertEqual(by_rule.get("PY_ZERO_ASSERT"), 1)
        self.assertEqual(by_rule.get("PY_SWALLOWED_ASSERT"), 1)
        self.assertEqual(by_rule.get("PY_TAUTOLOGY_ASSERT"), 2)
        self.assertEqual(by_rule.get("PY_HARDCODED_SLEEP"), 1)
        self.assertEqual(by_rule.get("PY_SKIPPED_TEST"), 1)

    def test_polyglot_ts_rust_and_csharp_honesty_rules(self):
        # 1. TS/JS unit test
        ts_dir = self.root / "web"
        ts_dir.mkdir()
        (ts_dir / "math.test.ts").write_text(
            "function checkRes(v: number) { expect(v).toBeGreaterThan(0); }\n"
            "test('uses helper', () => { checkRes(5); });\n"
            "test('empty test', () => { const x = 1; });\n"
            "it.skip('skipped', () => { expect(1).toBe(1); });\n"
            "test('tautology and swallow and sleep', async () => {\n"
            "  try { expect(1).toBe(2); } catch (e) {}\n"
            "  expect(true).toBe(true);\n"
            "  await new Promise((r) => setTimeout(r, 10));\n"
            "});\n",
            encoding="utf-8",
        )

        # 2. Rust unit/integration test
        rs_dir = self.root / "crates" / "core" / "tests"
        rs_dir.mkdir(parents=True)
        (rs_dir / "engine_test.rs").write_text(
            "fn assert_positive(x: i32) { assert!(x > 0); }\n"
            "#[test]\n"
            "fn test_ok_helper() { assert_positive(2); }\n"
            "#[test]\n"
            "#[should_panic]\n"
            "fn test_panic_ok() { panic!(\"boom\"); }\n"
            "#[test]\n"
            "fn test_zero() { let _x = 1; }\n"
            "#[test]\n"
            "#[ignore]\n"
            "fn test_bad_sleep_and_tautology() {\n"
            "    assert!(true);\n"
            "    std::thread::sleep(std::time::Duration::from_millis(5));\n"
            "}\n",
            encoding="utf-8",
        )

        # 3. C# xUnit/NUnit test
        cs_dir = self.root / "dotnet" / "Tests"
        cs_dir.mkdir(parents=True)
        (cs_dir / "BillingTests.cs").write_text(
            "public class BillingTests {\n"
            "  private void VerifyTotal(int x) { Assert.True(x > 0); }\n"
            "  [Fact]\n"
            "  public void Good_Helper_Test() { VerifyTotal(10); }\n"
            "  [Fact]\n"
            "  public void Zero_Assert_Test() { var x = 1; }\n"
            "  [Fact(Skip = \"wip\")]\n"
            "  public void Skipped_Test() { Assert.True(true); }\n"
            "  [Fact]\n"
            "  public void Swallow_And_Sleep_Test() {\n"
            "    try { Assert.Equal(1, 2); } catch (Exception) {}\n"
            "    Thread.Sleep(50);\n"
            "  }\n"
            "}\n",
            encoding="utf-8",
        )

        res = vth.run_audit(str(self.root), [], diff_only=False)
        self.assertFalse(res["passed"])
        self.assertEqual(res["scanned_ts_unit_test_files"], 1)
        self.assertEqual(res["scanned_rust_test_files"], 1)
        self.assertEqual(res["scanned_csharp_test_files"], 1)
        rules = res["by_rule"]
        for expected in (
            "TS_UNIT_ZERO_ASSERT",
            "TS_UNIT_SKIPPED_TEST",
            "TS_UNIT_SWALLOWED_EXPECT",
            "TS_UNIT_TAUTOLOGY_ASSERT",
            "TS_UNIT_HARDCODED_SLEEP",
            "RUST_ZERO_ASSERT",
            "RUST_IGNORED_TEST",
            "RUST_TAUTOLOGY_ASSERT",
            "RUST_HARDCODED_SLEEP",
            "CS_ZERO_ASSERT",
            "CS_SKIPPED_TEST",
            "CS_TAUTOLOGY_ASSERT",
            "CS_SWALLOWED_ASSERT",
            "CS_HARDCODED_SLEEP",
        ):
            self.assertGreaterEqual(rules.get(expected, 0), 1, f"Missing rule {expected}: {rules}")

    def _init_git_repo(self, repo_dir: Path, files: dict[str, str], branch: str = "master") -> None:
        repo_dir.mkdir(parents=True, exist_ok=True)
        for cmd in (
            ["git", "init", "-b", branch],
            ["git", "config", "user.email", "test@ngpowers.local"],
            ["git", "config", "user.name", "NGPowers Test"],
        ):
            subprocess.run(cmd, cwd=str(repo_dir), check=True, capture_output=True)
        for rel, content in files.items():
            fp = repo_dir / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(content, encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=str(repo_dir), check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo_dir), check=True, capture_output=True)

    def test_diff_hunk_filtering_modified_rust_file_ignores_legacy_and_catches_new_or_deleted_asserts(self):
        repo = self.root / "rust_hunk_repo"
        test_file = repo / "tests" / "auth_test.rs"
        legacy_src = (
            "#[test]\n"
            "#[ignore]\n"
            "fn legacy_ignored_and_sleep() {\n"
            "    tokio::time::sleep(std::time::Duration::from_millis(5));\n"
            "    assert_eq!(2 + 2, 4);\n"
            "}\n"
            "\n"
            "#[test]\n"
            "fn existing_assert_test() {\n"
            "    let val = 42;\n"
            "    assert!(val == 42);\n"
            "}\n"
        )
        self._init_git_repo(repo, {"tests/auth_test.rs": legacy_src})

        # (a) Add a clean new #[test] to the tracked Rust file -> diff_only=True passes, diff_only=False fails
        clean_added = legacy_src + (
            "\n#[test]\n"
            "fn new_clean_test() {\n"
            "    assert_eq!(10 - 3, 7);\n"
            "}\n"
        )
        test_file.write_text(clean_added, encoding="utf-8")

        diff_clean = vth.run_audit(str(repo), [], diff_only=True, base_ref="master")
        self.assertTrue(diff_clean["passed"], diff_clean)
        self.assertEqual(diff_clean["scan_mode"], "diff")
        self.assertEqual(diff_clean["total_violations"], 0)

        full_res = vth.run_audit(str(repo), [], diff_only=False)
        self.assertFalse(full_res["passed"])
        self.assertEqual(full_res["by_rule"].get("RUST_IGNORED_TEST"), 1)
        self.assertEqual(full_res["by_rule"].get("RUST_HARDCODED_SLEEP"), 1)
        for v in full_res["violations"]:
            self.assertFalse(any(k.startswith("_") for k in v), f"Internal key leaked: {v}")

        # (b) Add a new #[ignore] and tokio::time::sleep inside diff hunk -> caught by diff_only=True
        bad_added = legacy_src + (
            "\n#[test]\n"
            "#[ignore]\n"
            "fn new_bad_test() {\n"
            "    tokio::time::sleep(std::time::Duration::from_millis(10));\n"
            "    assert!(true == false || 1 == 1);\n"
            "}\n"
        )
        test_file.write_text(bad_added, encoding="utf-8")

        diff_bad = vth.run_audit(str(repo), [], diff_only=True, base_ref="master")
        self.assertFalse(diff_bad["passed"])
        self.assertEqual(diff_bad["by_rule"].get("RUST_IGNORED_TEST"), 1)
        self.assertEqual(diff_bad["by_rule"].get("RUST_HARDCODED_SLEEP"), 1)
        self.assertEqual(diff_bad["total_violations"], 2)

        # (c) Delete assert!(...) from existing Rust test -> caught as RUST_ZERO_ASSERT in diff_only=True
        deleted_assert_src = legacy_src.replace("    assert!(val == 42);\n", "")
        test_file.write_text(deleted_assert_src, encoding="utf-8")

        diff_del = vth.run_audit(str(repo), [], diff_only=True, base_ref="master")
        self.assertFalse(diff_del["passed"])
        self.assertEqual(diff_del["total_violations"], 1)
        self.assertEqual(diff_del["by_rule"].get("RUST_ZERO_ASSERT"), 1)
        self.assertIn("existing_assert_test", diff_del["violations"][0]["detail"])
        for v in diff_del["violations"]:
            self.assertFalse(any(k.startswith("_") for k in v), f"Internal key leaked: {v}")

    def test_rust_lifetimes_and_char_literals_do_not_break_brace_extraction(self):
        rust_src = (
            "fn helper_with_lifetime<'a>(s: &'a str) -> &'a str {\n"
            "    let _b = b'x';\n"
            "    let _q = '\\'';\n"
            "    let _brace = '}';\n"
            "    let _uni = '\\u{1F600}';\n"
            "    assert!(!s.is_empty());\n"
            "    s\n"
            "}\n"
            "\n"
            "#[test]\n"
            "fn test_with_static_lifetime_and_chars() {\n"
            "    let label: &'static str = \"ok\";\n"
            "    'outer: loop {\n"
            "        let ch = b'z';\n"
            "        let esc = '\\'';\n"
            "        if ch == b'z' && esc == '\\'' {\n"
            "            break 'outer;\n"
            "        }\n"
            "    }\n"
            "    assert_eq!(helper_with_lifetime(label), \"ok\");\n"
            "}\n"
            "\n"
            "#[test]\n"
            "fn test_subsequent_clean_test() {\n"
            "    let res = helper_with_lifetime(\"abc\");\n"
            "    assert_eq!(res, \"abc\");\n"
            "}\n"
        )
        start = rust_src.index("{")
        block, end_idx = vth.extract_brace_block(rust_src, start, rust_mode=True)
        self.assertTrue(block.endswith("}"))
        self.assertIn("assert!(!s.is_empty())", block)
        self.assertNotIn("test_with_static_lifetime_and_chars", block)
        self.assertTrue(rust_src[end_idx:].lstrip().startswith("#[test]"))

        tdir = self.root / "rust_lt" / "tests"
        tdir.mkdir(parents=True)
        (tdir / "lifetime_test.rs").write_text(rust_src, encoding="utf-8")
        viols = vth.scan_rust_test("rust_lt/tests/lifetime_test.rs", str(self.root))
        self.assertEqual(viols, [])

    def test_e2e_route_mocks_and_support_files_coverage(self):
        e2e_dir = self.root / "e2e"
        pages_dir = e2e_dir / "pages"
        utils_dir = e2e_dir / "utils"
        pages_dir.mkdir(parents=True)
        utils_dir.mkdir(parents=True)

        spec_src = (
            "import { test, expect } from '@playwright/test';\n"
            "test('route mock matrix', async ({ page, context }) => {\n"
            "  // 1. Happy-path 200 mock even with @fault-injection -> flagged\n"
            "  // @fault-injection\n"
            "  await page.route('**/api/orders', async (route) => {\n"
            "    await route.fulfill({ status: 200, body: '{}' });\n"
            "  });\n"
            "  // 2. context.route expression-body arrow 200 -> flagged\n"
            "  await context.route('**/api/cart', (route) => route.fulfill({ body: 'ok' }));\n"
            "  // 3. Sync arrow 500 WITHOUT @fault-injection -> flagged\n"
            "  await page.route('**/api/pay', (route) => { route.fulfill({ status: 500 }); });\n"
            "  // 4. abort() WITHOUT @fault-injection -> flagged\n"
            "  await page.route('**/api/profile', (route) => route.abort());\n"
            "  // 5. 503 WITH @fault-injection -> allowed\n"
            "  // @fault-injection\n"
            "  await page.route('**/api/billing', async (route) => {\n"
            "    await route.fulfill({ status: 503 });\n"
            "  });\n"
            "  // 6. abort() WITH @fault-injection -> allowed\n"
            "  // @fault-injection\n"
            "  await context.route('**/api/stream', (route) => route.abort());\n"
            "  // 7. Non-business tracker route using fallback() -> allowed\n"
            "  await page.route('**/*', async (route) => { await route.fallback(); });\n"
            "  await expect(page.getByRole('main')).toBeVisible();\n"
            "});\n"
        )
        (e2e_dir / "routes.spec.ts").write_text(spec_src, encoding="utf-8")

        # Support files: hidden /api/ mock in fixture and waitForTimeout in Page Object
        (pages_dir / "AuthPage.ts").write_text(
            "export class AuthPage {\n"
            "  constructor(private readonly page: any) {}\n"
            "  async wait() { await this.page.waitForTimeout(250); }\n"
            "}\n",
            encoding="utf-8",
        )
        (utils_dir / "fixtures.ts").write_text(
            "export const setupMocks = async (page: any) => {\n"
            "  await page.route('**/api/user', (route: any) => route.fulfill({ status: 200 }));\n"
            "};\n",
            encoding="utf-8",
        )

        # Full mode scans spec + support files without inflating scanned_e2e_spec_files
        full_res = vth.run_audit(str(self.root), [], diff_only=False)
        self.assertFalse(full_res["passed"])
        self.assertEqual(full_res["scanned_e2e_spec_files"], 1)

        spec_viols = [v for v in full_res["violations"] if v["file"].endswith("routes.spec.ts")]
        self.assertEqual(len(spec_viols), 4, spec_viols)
        self.assertTrue(all(v["rule"] == "E2E_BUSINESS_API_MOCK_200" for v in spec_viols))
        unmarked_faults = [v for v in spec_viols if "without '// @fault-injection'" in v["detail"]]
        self.assertEqual(len(unmarked_faults), 2, spec_viols)

        page_viols = [v for v in full_res["violations"] if v["file"].endswith("AuthPage.ts")]
        self.assertEqual([v["rule"] for v in page_viols], ["E2E_HARDCODED_WAIT"])
        fix_viols = [v for v in full_res["violations"] if v["file"].endswith("fixtures.ts")]
        self.assertEqual([v["rule"] for v in fix_viols], ["E2E_BUSINESS_API_MOCK_200"])

        # Diff mode also scans changed support files
        repo = self.root / "diff_sup_repo"
        self._init_git_repo(repo, {"e2e/pages/CleanPage.ts": "export class CleanPage {}\n"})
        (repo / "e2e" / "pages" / "BadPage.ts").write_text(
            "export class BadPage { async f(page: any) { await page.waitForTimeout(100); } }\n",
            encoding="utf-8",
        )
        diff_res = vth.run_audit(str(repo), [], diff_only=True, base_ref="master")
        self.assertFalse(diff_res["passed"])
        self.assertEqual(diff_res["scan_mode"], "diff")
        self.assertEqual(diff_res["by_rule"].get("E2E_HARDCODED_WAIT"), 1)
        self.assertEqual(diff_res["scanned_e2e_spec_files"], 0)


if __name__ == "__main__":
    unittest.main()

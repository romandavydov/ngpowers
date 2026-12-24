#!/usr/bin/env python3
# ngpowers: skip-scanner-rules
"""
Unit and integration tests for NGPowers C# / .NET ecosystem support:
- skills/ngpowers-csharp (SKILL.md, references/) and ngpowers/quality/triage_csharp.py
- CSharpSkeletonizer in repo_skeletonizer.py
- C# FastLinter (verbatim/raw string & preprocessor awareness) in fast_lint.py
- C# Devil's Advocate SAST rules in run_code_review.py
- C# xUnit & VerifyHarness awareness in enforce_test_coverage.py and traceability_engine.py
- C# ASP.NET Core / Indicator routes, classes, records, and methods in reverse_spec_gen.py
"""

import os
import sys
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ngpowers.quality.fast_lint import FastLinter
from ngpowers.sdlc.repo_skeletonizer import RepoSkeletonizer, CSharpSkeletonizer
from ngpowers.quality.run_code_review import CodeReviewer
from ngpowers.specs.traceability_engine import TestScanner
from ngpowers.cli.main import resolve_module_target
from ngpowers.quality import triage_csharp
from ngpowers.quality import enforce_test_coverage
from ngpowers.specs import reverse_spec_gen


class TestCSharpSupport(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="ngp_test_csharp_")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_skill_package_and_progressive_disclosure_integrity(self):
        skill_dir = str(ROOT / "skills" / "ngpowers-csharp")
        skill_md = os.path.join(skill_dir, "SKILL.md")
        self.assertTrue(os.path.isfile(skill_md), "SKILL.md must exist in skills/ngpowers-csharp")

        with open(skill_md, "r", encoding="utf-8") as f:
            content = f.read()
        lines = content.splitlines()
        self.assertTrue(content.startswith("---\nname: ngpowers-csharp"))
        self.assertLessEqual(len(lines), 220, "SKILL.md must stay concise under Progressive Disclosure")

        for ref_name in (
            "architecture-and-project-layout.md",
            "memory-gc-and-concurrency.md",
            "testing-and-domain-invariants.md",
        ):
            ref_path = os.path.join(skill_dir, "references", ref_name)
            self.assertTrue(os.path.isfile(ref_path), f"Missing reference file: {ref_name}")

        for alias in ("triage-csharp", "triage-dotnet"):
            resolved = resolve_module_target(alias, framework_root=str(ROOT))
            self.assertEqual(resolved, "ngpowers.quality.triage_csharp")

    def test_csharp_skeletonizer_strips_bodies_and_private_backing_fields(self):
        cs_code = '''using System;
using System.Collections.Generic;
using System.Runtime.Serialization;

namespace MyOrg.PluginHost.Indicators
{
    public enum MarkerPlacementMode
    {
        ExactOnCandleWithPin = 0,
        CandleExtreme = 1,
    }

    public readonly record struct EventKey(long TsMs, long PriceTicks, byte Side);

    /// <summary>
    /// Thin DirectX plugin adapter.
    /// </summary>
    [DataContract(Name = "HubPlugin")]
    [Indicator("X_Analytics_Hub", "Analytics: Universal Hub", true)]
    public sealed partial class HubPlugin
    {
        public const int MaxVisibleMarkers = 256;
        private int _sp1Opacity = 90;
        private string _internalSecretNote = "{hidden_brace}";

        public HubPlugin()
        {
            InitializeDefaults();
        }

        [OnDeserializing]
        private void OnDeserializing(StreamingContext ctx)
        {
            InitializeDefaults();
        }

        [DataMember(Name = "AccessToken")]
        public string AccessToken
        {
            get { return _internalSecretNote; }
            set { _internalSecretNote = value ?? string.Empty; }
        }

        public bool CheckNeedRedraw(
            long latestVersion,
            string symbol)
        {
            var path = @"C:\\Temp\\trailing_slash\\";
            return latestVersion > 0 && path.Length > 0 && symbol.Length > 0;
        }

        private void HelperShouldBeOmitted(int count)
        {
            if (count > 0)
            {
                Console.WriteLine(count);
            }
        }
    }
}
'''
        skel = CSharpSkeletonizer.skeletonize(cs_code)
        self.assertIn("namespace MyOrg.PluginHost.Indicators", skel)
        self.assertIn("public enum MarkerPlacementMode", skel)
        self.assertIn("ExactOnCandleWithPin = 0,", skel)
        self.assertIn("public readonly record struct EventKey(long TsMs, long PriceTicks, byte Side);", skel)
        self.assertIn('[Indicator("X_Analytics_Hub", "Analytics: Universal Hub", true)]', skel)
        self.assertIn("public const int MaxVisibleMarkers = 256;", skel)
        self.assertNotIn("_sp1Opacity", skel)
        self.assertNotIn("hidden_brace", skel)
        self.assertNotIn("HelperShouldBeOmitted", skel)
        self.assertIn("[OnDeserializing]", skel)
        self.assertIn("public string AccessToken { ... }", skel)
        self.assertIn("public bool CheckNeedRedraw(long latestVersion, string symbol) { ... }", skel)

        cs_file = os.path.join(self.temp_dir, "HubIndicator.cs")
        obj_dir = os.path.join(self.temp_dir, "obj", "Debug")
        os.makedirs(obj_dir, exist_ok=True)
        with open(cs_file, "w", encoding="utf-8") as f:
            f.write(cs_code)
        with open(os.path.join(obj_dir, "Generated.g.cs"), "w", encoding="utf-8") as f:
            f.write("public class IgnoredObj {}\n")

        repo_skel = RepoSkeletonizer(project_root=self.temp_dir)
        out = repo_skel.skeletonize_paths([self.temp_dir])
        self.assertEqual(out["files_count"], 1)
        self.assertIn("```csharp", out["markdown"])

    def test_fast_lint_csharp_verbatim_strings_and_unclosed_braces(self):
        linter = FastLinter(project_root=self.temp_dir)

        valid_cs = os.path.join(self.temp_dir, "Valid.cs")
        with open(valid_cs, "w", encoding="utf-8") as f:
            f.write(
                "#nullable enable\n"
                "namespace Demo;\n"
                "public sealed class PathHelper\n"
                "{\n"
                '    public static string Root => @"C:\\Program Files (x86)\\DesktopHost\\";\n'
                '    public static string EscapedQuote => @"Say ""Hello"" {not_a_block";\n'
                "}\n"
            )
        res_ok = linter.lint_file(valid_cs)
        self.assertEqual(res_ok["status"], "ok", msg=f"Unexpected C# lint errors: {res_ok['errors']}")
        self.assertEqual(res_ok["language"], "csharp")

        broken_cs = os.path.join(self.temp_dir, "Broken.cs")
        with open(broken_cs, "w", encoding="utf-8") as f:
            f.write("namespace Demo {\n    public class Broken {\n        public void Run() { var a = (1 + 2;\n    }\n}\n")
        res_err = linter.lint_file(broken_cs)
        self.assertEqual(res_err["status"], "syntax_error")
        self.assertGreater(len(res_err["errors"]), 0)

    def test_triage_csharp_roslyn_and_test_parsers(self):
        roslyn_out = (
            "Microsoft (R) Visual C# Compiler version 4.12.0\n"
            "plugins\\src\\Services\\StreamDataService.cs(142,17): warning CS8600: Converting null literal or possible null value to non-nullable type. [D:\\proj\\App.csproj]\n"
            "plugins\\src\\Indicators\\HubIndicator.cs(88,29): error CS0103: The name '_missingField' does not exist in the current context [D:\\proj\\App.csproj]\n"
        )
        errs_default = triage_csharp.parse_csharp_diagnostics(roslyn_out, "", include_warnings=False)
        self.assertEqual(len(errs_default), 1)
        self.assertEqual(errs_default[0]["file"], "plugins/src/Indicators/HubIndicator.cs")
        self.assertEqual(errs_default[0]["line"], 88)
        self.assertEqual(errs_default[0]["code"], "CS0103")

        errs_strict = triage_csharp.parse_csharp_diagnostics(roslyn_out, "", include_warnings=True)
        self.assertEqual(len(errs_strict), 2)

        xunit_out = (
            "  Failed Demo.Tests.TimeSyncTests.BinarySearch_RejectsPreHistorySignal [8 ms]\n"
            "  Error Message:\n"
            "   Assert.Equal() Failure: Expected -1, Actual 0\n"
            "  Stack Trace:\n"
            "     at Demo.Tests.TimeSyncTests.BinarySearch_RejectsPreHistorySignal() in D:\\repo\\tests\\TimeSyncTests.cs:line 54\n"
        )
        t_errs = triage_csharp.parse_csharp_test_output(xunit_out, "")
        self.assertEqual(len(t_errs), 1)
        self.assertEqual(t_errs[0]["file"], "D:/repo/tests/TimeSyncTests.cs")
        self.assertEqual(t_errs[0]["line"], 54)
        self.assertIn("BinarySearch_RejectsPreHistorySignal", t_errs[0]["message"])

    def test_code_review_csharp_rules(self):
        reviewer = CodeReviewer(project_root=self.temp_dir)

        bad_diff = """diff --git a/src/Services/StreamClient.cs b/src/Services/StreamClient.cs
--- a/src/Services/StreamClient.cs
+++ b/src/Services/StreamClient.cs
@@ -20,3 +20,6 @@
+    handler.ServerCertificateCustomValidationCallback = (msg, cert, chain, errs) => true;
+    var payload = FetchBootstrapAsync(ct).GetAwaiter().GetResult();
+    public async void BackgroundPump() { await Task.Delay(10); }
"""
        res_bad = reviewer.review_diff(bad_diff)
        self.assertEqual(res_bad["verdict"], "CHANGES_REQUESTED")
        rules_hit = {f["rule"] for f in res_bad["findings"]}
        self.assertIn("TLS Validation Disabled (InsecureSkipVerify)", rules_hit)
        self.assertIn("C# Sync-over-Async Deadlock Risk", rules_hit)
        self.assertIn("C# Unobserved Crash (async void)", rules_hit)

        good_diff = """diff --git a/tests/StreamClientTests.cs b/tests/StreamClientTests.cs
--- a/tests/StreamClientTests.cs
+++ b/tests/StreamClientTests.cs
@@ -10,2 +10,6 @@
+    [Fact(Skip = "Pending staging endpoint")]
+    public void SkippedCheck() {}
"""
        res_good = reviewer.review_diff(good_diff)
        self.assertEqual(res_good["verdict"], "APPROVED")
        self.assertEqual(res_good["high_severity_count"], 0)
        self.assertEqual(res_good["medium_severity_count"], 1)
        self.assertEqual(res_good["findings"][0]["rule"], "Skipped Test Marker")

    def test_enforce_coverage_traceability_and_reverse_spec_for_csharp(self):
        src_dir = os.path.join(self.temp_dir, "plugin", "src", "Services")
        tests_dir = os.path.join(self.temp_dir, "plugin", "tests")
        bin_dir = os.path.join(self.temp_dir, "plugin", "bin", "Release")
        os.makedirs(src_dir, exist_ok=True)
        os.makedirs(tests_dir, exist_ok=True)
        os.makedirs(bin_dir, exist_ok=True)

        with open(os.path.join(bin_dir, "Leak.cs"), "w", encoding="utf-8") as f:
            f.write("public class IgnoredBin {}\n")

        with open(os.path.join(src_dir, "AssemblyInfo.cs"), "w", encoding="utf-8") as f:
            f.write('[assembly: System.Reflection.AssemblyTitle("Demo")]\n')

        with open(os.path.join(src_dir, "SymbolNormalizer.cs"), "w", encoding="utf-8") as f:
            f.write(
                "namespace Demo.Services;\n"
                '[Route("/api/v1/normalize")]\n'
                "public sealed class SymbolNormalizer\n"
                "{\n"
                "    public static string Normalize(string raw) => raw.Trim().ToUpperInvariant();\n"
                "}\n"
            )

        with open(os.path.join(tests_dir, "VerifyHarness.cs"), "w", encoding="utf-8") as f:
            f.write(
                "namespace Demo.Tests;\n"
                "public static class VerifyHarness\n"
                "{\n"
                "    // @scenario: SCN-NORM-001\n"
                "    [Fact]\n"
                "    public static void VerifySymbolNormalizer()\n"
                "    {\n"
                '        Assert.Equal("DEMOKEY", SymbolNormalizer.Normalize(" demokey "));\n'
                "    }\n"
                "}\n"
            )

        cov = enforce_test_coverage.measure_coverage(self.temp_dir)
        self.assertTrue(cov["passed"], msg=f"Untested C# files falsely flagged: {cov['untested_files']}")
        self.assertEqual(cov["untested_files"], [])

        refs = TestScanner.scan_directory(self.temp_dir, self.temp_dir)
        self.assertEqual(len(refs), 1)
        self.assertEqual(refs[0].scenario_id, "SCN-NORM-001")
        self.assertEqual(refs[0].framework, "xunit")
        self.assertGreaterEqual(refs[0].assertions_count, 1)

        symbols = reverse_spec_gen.scan_codebase_symbols(self.temp_dir)
        routes = {r["route"] for r in symbols["routes"]}
        classes = {c["name"] for c in symbols["classes_structs"]}
        funcs = {fn["name"] for fn in symbols["functions"]}
        self.assertIn("/api/v1/normalize", routes)
        self.assertIn("SymbolNormalizer", classes)
        self.assertIn("Normalize", funcs)
        self.assertNotIn("IgnoredBin", classes)

    def test_triage_csharp_mtp_detection_and_command_plan(self):
        mtp_root = os.path.join(self.temp_dir, "mtp_repo")
        sub_proj = os.path.join(mtp_root, "tests", "Demo.Tests")
        os.makedirs(sub_proj, exist_ok=True)
        with open(os.path.join(mtp_root, "global.json"), "w", encoding="utf-8") as f:
            f.write('{"test": {"runner": "Microsoft.Testing.Platform"}}\n')

        self.assertTrue(triage_csharp.detect_mtp_runner(sub_proj))
        with mock.patch.object(triage_csharp, "has_dotnet_sdk", return_value=True), \
             mock.patch("shutil.which", return_value="dotnet"):
            plan = triage_csharp.resolve_execution_plan("test", ["--with-coverage"], cwd=sub_proj)
        self.assertIsNotNone(plan)
        cmd, backend = plan
        self.assertEqual(backend, "dotnet-sdk-mtp")
        self.assertNotIn("--collect:XPlat Code Coverage", cmd)
        self.assertNotIn("--verbosity", cmd)
        sep_idx = cmd.index("--")
        mtp_tail = cmd[sep_idx + 1 :]
        self.assertIn("--coverage", mtp_tail)
        self.assertIn("--coverage-output-format", mtp_tail)
        self.assertIn("cobertura", mtp_tail)
        self.assertIn("--results-directory", mtp_tail)

        vstest_root = os.path.join(self.temp_dir, "vstest_repo")
        os.makedirs(vstest_root, exist_ok=True)
        self.assertFalse(triage_csharp.detect_mtp_runner(vstest_root))
        with mock.patch.object(triage_csharp, "has_dotnet_sdk", return_value=True), \
             mock.patch("shutil.which", return_value="dotnet"):
            v_plan = triage_csharp.resolve_execution_plan("test", ["--with-coverage"], cwd=vstest_root)
        self.assertIsNotNone(v_plan)
        v_cmd, v_backend = v_plan
        self.assertEqual(v_backend, "dotnet-sdk")
        self.assertIn("--collect:XPlat Code Coverage", v_cmd)
        self.assertIn("--verbosity", v_cmd)

    def test_triage_csharp_find_msbuild_vswhere_and_vs2026_fallback(self):
        fake_vs2026 = os.path.join(
            self.temp_dir,
            "Microsoft Visual Studio",
            "2026",
            "BuildTools",
            "MSBuild",
            "Current",
            "Bin",
            "amd64",
            "MSBuild.exe",
        )
        os.makedirs(os.path.dirname(fake_vs2026), exist_ok=True)
        with open(fake_vs2026, "w", encoding="utf-8") as f:
            f.write("")

        fake_vswhere = os.path.join(
            self.temp_dir,
            "Microsoft Visual Studio",
            "Installer",
            "vswhere.exe",
        )
        os.makedirs(os.path.dirname(fake_vswhere), exist_ok=True)
        with open(fake_vswhere, "w", encoding="utf-8") as f:
            f.write("")

        # Path 1: vswhere.exe discovers MSBuild.exe
        with mock.patch.object(triage_csharp.sys, "platform", "win32"), \
             mock.patch("shutil.which", return_value=None), \
             mock.patch.dict(os.environ, {"ProgramFiles": self.temp_dir, "ProgramFiles(x86)": self.temp_dir}), \
             mock.patch.object(triage_csharp, "run_command", return_value=(0, fake_vs2026 + "\n", "")):
            found_vswhere = triage_csharp.find_msbuild_exe()
        self.assertEqual(found_vswhere, fake_vs2026)

        # Path 2: vswhere unavailable -> static VS 2026 fallback
        os.remove(fake_vswhere)
        with mock.patch.object(triage_csharp.sys, "platform", "win32"), \
             mock.patch("shutil.which", return_value=None), \
             mock.patch.dict(os.environ, {"ProgramFiles": self.temp_dir, "ProgramFiles(x86)": self.temp_dir}):
            found_fallback = triage_csharp.find_msbuild_exe()
        self.assertEqual(found_fallback, fake_vs2026)

    def test_fast_lint_csharp_raw_and_interpolated_raw_strings(self):
        linter = FastLinter(project_root=self.temp_dir)

        valid_raw = os.path.join(self.temp_dir, "RawStrings.cs")
        with open(valid_raw, "w", encoding="utf-8") as f:
            f.write(
                "namespace Demo;\n"
                "public sealed class RawExamples\n"
                "{\n"
                '    public static string Simple => """\n'
                '        { "unclosed": "(["\n'
                '        """;\n'
                '    public static string Nested => """"\n'
                '        inner """ {unbalanced\n'
                '        """";\n'
                '    public static string Interp(string v) => $$"""\n'
                '        {"key": "{{v}}", "raw": "{unclosed"}\n'
                '        """;\n'
                "}\n"
            )
        res_ok = linter.lint_file(valid_raw)
        self.assertEqual(res_ok["status"], "ok", msg=f"Unexpected C# raw lint errors: {res_ok['errors']}")

        broken_after_raw = os.path.join(self.temp_dir, "BrokenAfterRaw.cs")
        with open(broken_after_raw, "w", encoding="utf-8") as f:
            f.write(
                "namespace Demo;\n"
                "public sealed class BrokenAfterRaw\n"
                "{\n"
                '    public static string Json(string v) => $$"""{"k": "{{v}}"}""";\n'
                "    public void Run() { var x = (1 + 2; }\n"
                "}\n"
            )
        res_err = linter.lint_file(broken_after_raw)
        self.assertEqual(res_err["status"], "syntax_error")
        self.assertGreater(len(res_err["errors"]), 0)

    def test_triage_csharp_mtp_failure_parser_and_clean_usage(self):
        mtp_combined = (
            "[xUnit.net 00:00:00.35] MyFirstUnitTests.UnitTest1.FailingTest [FAIL]\n"
            "[xUnit.net 00:00:00.35] Assert.Equal() Failure: Values differ\n"
            "[xUnit.net 00:00:00.35] Expected: 5\n"
            "[xUnit.net 00:00:00.35] Actual: 4\n"
            "[xUnit.net 00:00:00.35] Stack Trace:\n"
            "[xUnit.net 00:00:00.35] UnitTest1.cs(14,0): at MyFirstUnitTests.UnitTest1.FailingTest()\n"
            "\n"
            "MyFirstUnitTests test failed with 1 error(s) (0.7s)\n"
            "UnitTest1.cs(14): error TESTERROR: MyFirstUnitTests.UnitTest1.FailingTest (2ms): "
            "Error Message: Assert.Equal() Failure: Values differ\n"
        )
        errs_mtp = triage_csharp.parse_csharp_test_output(mtp_combined, "")
        self.assertEqual(len(errs_mtp), 1)
        self.assertEqual(errs_mtp[0]["file"], "UnitTest1.cs")
        self.assertEqual(errs_mtp[0]["line"], 14)
        self.assertEqual(errs_mtp[0]["code"], "test_failure")
        self.assertIn("FailingTest", errs_mtp[0]["message"])

        xunit_v3_only = (
            "[xUnit.net 00:00:00.12] Demo.Tests.OrderTests.RejectsNegative [FAIL]\n"
            "[xUnit.net 00:00:00.12] Assert.Throws() Failure: No exception was thrown\n"
            "[xUnit.net 00:00:00.12] Stack Trace:\n"
            "[xUnit.net 00:00:00.12] OrderTests.cs(42,0): at Demo.Tests.OrderTests.RejectsNegative()\n"
        )
        errs_v3 = triage_csharp.parse_csharp_test_output(xunit_v3_only, "")
        self.assertEqual(len(errs_v3), 1)
        self.assertEqual(errs_v3[0]["file"], "OrderTests.cs")
        self.assertEqual(errs_v3[0]["line"], 42)
        self.assertEqual(errs_v3[0]["code"], "test_failure")
        self.assertIn("RejectsNegative", errs_v3[0]["message"])
        self.assertIn("No exception was thrown", errs_v3[0]["message"])

        buf = __import__("io").StringIO()
        with mock.patch.object(sys, "argv", ["triage-csharp", "--help"]), \
             mock.patch("sys.stdout", buf):
            with self.assertRaises(SystemExit) as cm:
                triage_csharp.main()
        self.assertEqual(cm.exception.code, 0)
        usage_out = buf.getvalue()
        self.assertIn("ngpowers triage-csharp", usage_out)
        self.assertIn("[--with-coverage]", usage_out)
        self.assertIn("[--dir DIR]", usage_out)
        self.assertNotIn(".py", usage_out)

    def test_triage_csharp_dir_flag_forwards_cwd(self):
        target = os.path.join(self.temp_dir, "cs_target")
        os.makedirs(target, exist_ok=True)
        buf = __import__("io").StringIO()
        with mock.patch.object(sys, "argv", ["ngpowers triage-csharp", "build", "--dir", target]), \
             mock.patch.object(triage_csharp, "resolve_execution_plan", return_value=(["dotnet", "build"], "dotnet-sdk")) as mock_plan, \
             mock.patch.object(triage_csharp, "run_command", return_value=(0, "", "")) as mock_run, \
             mock.patch("sys.stdout", buf):
            with self.assertRaises(SystemExit) as cm:
                triage_csharp.main()
        self.assertEqual(cm.exception.code, 0)
        self.assertEqual(mock_plan.call_args.kwargs.get("cwd"), os.path.abspath(target))
        self.assertEqual(mock_run.call_args.kwargs.get("cwd"), os.path.abspath(target))


if __name__ == "__main__":
    unittest.main()

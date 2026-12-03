#!/usr/bin/env python3
"""
Unit and integration tests for NGPowers C# / .NET ecosystem support:
- skills/ngpowers-csharp (SKILL.md, references/, scripts/triage_csharp.py)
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

_repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
_scripts_dir = os.path.join(_repo_root, "scripts")
_csharp_skill_scripts = os.path.join(_repo_root, "skills", "ngpowers-csharp", "scripts")
_verify_scripts = os.path.join(_repo_root, "skills", "ngpowers-verify", "scripts")
_reverse_scripts = os.path.join(_repo_root, "skills", "ngpowers-artifact-reverse-generator", "scripts")

for p in (_scripts_dir, _csharp_skill_scripts, _verify_scripts, _reverse_scripts):
    if p not in sys.path:
        sys.path.insert(0, p)

from fast_lint import FastLinter
from repo_skeletonizer import RepoSkeletonizer, CSharpSkeletonizer
from run_code_review import CodeReviewer
from traceability_engine import TestScanner
from ngpowers_cli import resolve_script_target
import triage_csharp
import enforce_test_coverage
import reverse_spec_gen


class TestCSharpSupport(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="ngp_test_csharp_")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_skill_package_and_progressive_disclosure_integrity(self):
        skill_dir = os.path.join(_repo_root, "skills", "ngpowers-csharp")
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
            resolved = resolve_script_target(alias, framework_root=_repo_root)
            self.assertIsNotNone(resolved)
            self.assertTrue(resolved.endswith("triage_csharp.py"))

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


if __name__ == "__main__":
    unittest.main()

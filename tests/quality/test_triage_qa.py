"""Unit tests for ngpowers.quality.triage_qa."""

from __future__ import annotations

import io
import json
import subprocess
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from ngpowers.quality import triage_qa


def _sample_playwright_report(fail_count: int = 5) -> dict:
    specs = []
    for idx in range(1, fail_count + 1):
        specs.append({
            "title": f"scenario {idx}",
            "file": f"tests/e2e/flow_{idx}.spec.ts",
            "line": 10 + idx,
            "tests": [{
                "status": "unexpected",
                "results": [{
                    "status": "failed",
                    "error": {
                        "message": f"\x1b[31mError: expected {idx} to equal 0\x1b[0m\nline 2 detail",
                        "location": {"file": f"tests/e2e/flow_{idx}.spec.ts", "line": 20 + idx},
                    },
                }],
            }],
        })
    return {
        "errors": [],
        "suites": [{
            "title": "Checkout",
            "suites": [{
                "title": "Payment",
                "specs": specs,
            }],
        }],
    }


class TestTriageQA(unittest.TestCase):
    def test_extract_playwright_failures_nested_and_ansi_stripped(self) -> None:
        report = _sample_playwright_report(fail_count=5)
        count, top = triage_qa.extract_playwright_failures(report, limit=3)
        self.assertEqual(count, 5)
        self.assertEqual(len(top), 3)
        self.assertEqual(top[0]["title"], "Checkout > Payment > scenario 1")
        self.assertEqual(top[0]["file"], "tests/e2e/flow_1.spec.ts")
        self.assertEqual(top[0]["line"], 21)
        self.assertNotIn("\x1b[", top[0]["error"])
        self.assertIn("expected 1 to equal 0", top[0]["error"])

    def test_extract_playwright_top_level_errors(self) -> None:
        report = {
            "errors": [{"message": "\x1b[31mSyntaxError in config\x1b[0m", "location": {"file": "playwright.config.ts", "line": 4}}],
            "suites": [],
        }
        count, top = triage_qa.extract_playwright_failures(report, limit=3)
        self.assertEqual(count, 1)
        self.assertEqual(top[0]["title"], "config/setup error")
        self.assertEqual(top[0]["file"], "playwright.config.ts")
        self.assertEqual(top[0]["line"], 4)
        self.assertNotIn("\x1b[", top[0]["error"])

    def test_extract_go_json_failures_tests_and_package_compile(self) -> None:
        ndjson_lines = []
        for idx in range(1, 5):
            test_name = f"TestOrder{idx}"
            ndjson_lines.append(json.dumps({"Action": "run", "Package": "demo/orders", "Test": test_name}))
            ndjson_lines.append(json.dumps({
                "Action": "output",
                "Package": "demo/orders",
                "Test": test_name,
                "Output": f"    order_test.go:{idx * 10}: got {idx}, want 0\n",
            }))
            ndjson_lines.append(json.dumps({"Action": "fail", "Package": "demo/orders", "Test": test_name}))
        ndjson_lines.append(json.dumps({"Action": "fail", "Package": "demo/orders"}))

        count, top = triage_qa.extract_go_json_failures("\n".join(ndjson_lines), "", limit=3)
        self.assertEqual(count, 4)
        self.assertEqual(len(top), 3)
        self.assertEqual(top[0]["package"], "demo/orders")
        self.assertEqual(top[0]["test"], "TestOrder1")
        self.assertIn("order_test.go:10", top[0]["error"])

        pkg_only = "\n".join([
            json.dumps({"Action": "output", "Package": "demo/billing", "Output": "billing.go:12: undefined: Foo\n"}),
            json.dumps({"Action": "fail", "Package": "demo/billing"}),
        ])
        p_count, p_top = triage_qa.extract_go_json_failures(pkg_only, "", limit=3)
        self.assertEqual(p_count, 1)
        self.assertEqual(p_top[0]["package"], "demo/billing")
        self.assertEqual(p_top[0]["test"], "")
        self.assertIn("undefined: Foo", p_top[0]["error"])

    def test_triage_qa_playwright_failure_is_compact_without_raw_report(self) -> None:
        raw_json = json.dumps(_sample_playwright_report(fail_count=5))
        fake_res = subprocess.CompletedProcess(args=["npx"], returncode=1, stdout=raw_json, stderr="")
        out = io.StringIO()
        with patch.object(triage_qa.subprocess, "run", return_value=fake_res), \
             patch.object(triage_qa, "build_triage_plan", return_value={
                 "status": "ready", "command": "playwright", "tier": "pr", "cwd": ".", "cmd": ["npx", "playwright", "test"]
             }):
            with redirect_stdout(out):
                with self.assertRaises(SystemExit) as cm:
                    triage_qa.triage_qa("playwright")
        self.assertEqual(cm.exception.code, 1)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["status"], "failed_tests")
        self.assertEqual(payload["failed_count"], 5)
        self.assertEqual(len(payload["top_failures"]), 3)
        self.assertNotIn("report", payload)

    def test_triage_qa_go_test_failure_ndjson(self) -> None:
        ndjson = "\n".join([
            json.dumps({"Action": "output", "Package": "demo/api", "Test": "TestHealth", "Output": "    api_test.go:7: status 500\n"}),
            json.dumps({"Action": "fail", "Package": "demo/api", "Test": "TestHealth"}),
        ])
        fake_res = subprocess.CompletedProcess(args=["go"], returncode=1, stdout=ndjson, stderr="")
        out = io.StringIO()
        with patch.object(triage_qa.subprocess, "run", return_value=fake_res), \
             patch.object(triage_qa, "build_triage_plan", return_value={
                 "status": "ready", "command": "go-test", "tier": "pr", "cwd": ".", "cmd": ["go", "test", "-json", "./..."]
             }):
            with redirect_stdout(out):
                with self.assertRaises(SystemExit) as cm:
                    triage_qa.triage_qa("go-test")
        self.assertEqual(cm.exception.code, 1)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["status"], "failed_tests")
        self.assertEqual(payload["failed_count"], 1)
        self.assertEqual(payload["top_failures"][0]["test"], "TestHealth")

    def test_triage_qa_playwright_success(self) -> None:
        fake_res = subprocess.CompletedProcess(args=["npx"], returncode=0, stdout="{}", stderr="")
        out = io.StringIO()
        with patch.object(triage_qa.subprocess, "run", return_value=fake_res), \
             patch.object(triage_qa, "build_triage_plan", return_value={
                 "status": "ready", "command": "playwright", "tier": "pr", "cwd": ".", "cmd": ["npx", "playwright", "test"]
             }):
            with redirect_stdout(out):
                with self.assertRaises(SystemExit) as cm:
                    triage_qa.triage_qa("playwright")
        self.assertEqual(cm.exception.code, 0)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["status"], "success")

    def test_extract_playwright_flaky_passed_not_counted(self) -> None:
        report = {
            "errors": [],
            "suites": [{
                "title": "Auth",
                "specs": [
                    {
                        "title": "flaky then passes",
                        "file": "tests/e2e/auth.spec.ts",
                        "line": 5,
                        "tests": [{
                            "status": "flaky",
                            "results": [
                                {"status": "failed", "error": {"message": "transient glitch"}},
                                {"status": "passed"},
                            ],
                        }],
                    },
                    {
                        "title": "real failure",
                        "file": "tests/e2e/auth.spec.ts",
                        "line": 20,
                        "tests": [{
                            "status": "unexpected",
                            "results": [{"status": "failed", "error": {"message": "real assertion failed"}}],
                        }],
                    },
                ],
            }],
        }
        count, top = triage_qa.extract_playwright_failures(report, limit=3)
        self.assertEqual(count, 1)
        self.assertEqual(top[0]["title"], "Auth > real failure")
        self.assertIn("real assertion failed", top[0]["error"])

    def test_build_triage_plan_forwards_workers_without_duplicates(self) -> None:
        default_plan = triage_qa.build_triage_plan("playwright", workers="4")
        self.assertEqual(default_plan["status"], "ready")
        self.assertIn("--workers=4", default_plan["cmd"])

        custom_tiers = {
            "default_execution_tier": "pr_gate",
            "api_e2e": {"enabled": False, "raw_path": "", "abs_path": "", "exists": False, "command": "", "pr_command": "", "release_command": ""},
            "ui_e2e": {
                "enabled": True,
                "raw_path": "",
                "abs_path": "",
                "exists": False,
                "command": "npx playwright test --workers=2",
                "pr_command": "npx playwright test --workers=2",
                "release_command": "npx playwright test --workers=2",
            },
        }
        with patch("ngpowers.core.config.resolve_testing_tiers", return_value=custom_tiers):
            plan = triage_qa.build_triage_plan("playwright", workers="4")
        self.assertEqual(plan["cmd"].count("--workers=2"), 1)
        self.assertNotIn("--workers=4", plan["cmd"])

    def test_triage_qa_api_e2e_unconfigured(self) -> None:
        out = io.StringIO()
        with patch.object(triage_qa, "build_triage_plan", return_value={
            "status": "error",
            "command": "api-e2e",
            "tier": "pr",
            "cwd": ".",
            "message": "No command configured for verify.testing_tiers.api_e2e",
        }):
            with redirect_stdout(out):
                with self.assertRaises(SystemExit) as cm:
                    triage_qa.triage_qa("api-e2e")
        self.assertEqual(cm.exception.code, 1)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["status"], "error")


if __name__ == "__main__":
    unittest.main()

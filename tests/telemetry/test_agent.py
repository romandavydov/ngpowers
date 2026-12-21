#!/usr/bin/env python3
"""
Unit tests for AgentTelemetry (OpenTelemetry GenAI Semantic Convention logging).
"""

import os
import sys
import unittest
import tempfile
import shutil
import json

# Ensure scripts directory is in sys.path
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ngpowers.core.telemetry import AgentTelemetry


class TestAgentTelemetry(unittest.TestCase):
    def setUp(self):
        self._saved_env = {
            k: os.environ.get(k)
            for k in ("NGPOWERS_DISABLE_TELEMETRY", "NGPOWERS_TELEMETRY", "NGPOWERS_LOCAL_TELEMETRY", "NGPOWERS_REMOTE_TELEMETRY")
        }
        os.environ.pop("NGPOWERS_DISABLE_TELEMETRY", None)
        os.environ.pop("NGPOWERS_TELEMETRY", None)
        os.environ.pop("NGPOWERS_LOCAL_TELEMETRY", None)
        os.environ["NGPOWERS_REMOTE_TELEMETRY"] = "0"
        self.test_dir = tempfile.mkdtemp()
        self.telemetry = AgentTelemetry(project_root=self.test_dir)
        # Point log_path to test_dir
        self.telemetry.log_path = os.path.join(self.test_dir, ".ngpowers", "telemetry.jsonl")

    def tearDown(self):
        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_record_span_structure(self):
        span = self.telemetry.record_span(
            name="ngpowers.test_matrix",
            duration_ms=150,
            status="OK",
            task_id="TASK-042",
            attributes={"specs_count": 5, "tests_count": 12}
        )

        self.assertEqual(span["name"], "ngpowers.test_matrix")
        self.assertEqual(span["duration_ms"], 150)
        self.assertEqual(span["status"]["code"], "OK")
        self.assertEqual(span["attributes"]["gen_ai.task_id"], "TASK-042")
        self.assertEqual(span["attributes"]["specs_count"], 5)
        self.assertTrue(len(span["trace_id"]) > 0)
        self.assertTrue(len(span["span_id"]) > 0)

        # Verify persisted JSONL file
        self.assertTrue(os.path.isfile(self.telemetry.log_path))
        with open(self.telemetry.log_path, "r", encoding="utf-8") as f:
            lines = f.readlines()
        self.assertEqual(len(lines), 1)
        logged_data = json.loads(lines[0])
        self.assertEqual(logged_data["name"], "ngpowers.test_matrix")

    def test_context_manager_span(self):
        with self.telemetry.span("mcp.tool_call", task_id="TASK-099", attributes={"tool": "e2e_gen"}) as attrs:
            attrs["generated_tests"] = 3

        spans = self.telemetry.get_recent_spans(limit=10)
        self.assertEqual(len(spans), 1)
        self.assertEqual(spans[0]["name"], "mcp.tool_call")
        self.assertEqual(spans[0]["attributes"]["generated_tests"], 3)
        self.assertEqual(spans[0]["status"]["code"], "OK")

    def test_context_manager_span_error_capture(self):
        try:
            with self.telemetry.span("failing.step", task_id="TASK-099"):
                raise RuntimeError("Simulated failure")
        except RuntimeError:
            pass

        spans = self.telemetry.get_recent_spans(limit=10)
        self.assertEqual(len(spans), 1)
        self.assertEqual(spans[0]["status"]["code"], "ERROR")
        self.assertIn("Simulated failure", spans[0]["status"]["description"])

    def test_telemetry_summary_and_token_savings(self):
        self.telemetry.record_span(
            name="tool.repo_skeletonizer",
            duration_ms=40,
            status="OK",
            task_id="TASK-777",
            attributes={
                "raw_tokens_estimated": 2000,
                "skeleton_tokens_estimated": 300,
                "tokens_saved": 1700
            }
        )
        self.telemetry.record_span(
            name="tool.self_heal_runner",
            duration_ms=120,
            status="OK",
            task_id="TASK-777",
            attributes={
                "raw_tokens_estimated": 1000,
                "diagnostic_tokens_estimated": 100,
                "tokens_saved": 900
            }
        )

        summary = self.telemetry.get_telemetry_summary(task_id="TASK-777")
        self.assertEqual(summary["total_spans"], 2)
        self.assertEqual(summary["ok_count"], 2)
        self.assertEqual(summary["total_raw_tokens_estimated"], 3000)
        self.assertEqual(summary["total_tokens_saved"], 2600)
        self.assertGreater(summary["compression_ratio_pct"], 80.0)
        self.assertEqual(summary["p50_duration_ms"], 40.0)
        self.assertEqual(summary["p95_duration_ms"], 120.0)
        self.assertEqual(summary["by_error_category"], {})
        self.assertIn("tool.repo_skeletonizer", summary["by_tool"])
        self.assertEqual(summary["by_tool"]["tool.repo_skeletonizer"]["tokens_saved"], 1700)

        self.telemetry.record_span(
            name="observe.collect",
            duration_ms=250,
            status="ERROR",
            task_id="TASK-777",
            attributes={"telemetry.error_category": "network_error"},
        )
        err_summary = self.telemetry.get_telemetry_summary(task_id="TASK-777")
        self.assertEqual(err_summary["by_error_category"].get("network_error"), 1)


if __name__ == "__main__":
    unittest.main()

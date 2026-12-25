#!/usr/bin/env python3
"""Integration tests for CLI wiring, agent stdout purity, and non-blocking execution."""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ngpowers.core.telemetry_remote import _CI_ENV_KEYS


def _unused_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _run_ngpowers(cwd: Path, *args: str, env_extra: dict, input_text: str = "") -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["FRAMEWORK_ROOT"] = str(ROOT)
    env["PYTHONPATH"] = str(ROOT)
    env["PROJECT_ROOT"] = str(cwd)
    for key in (
        "NGPOWERS_DISABLE_TELEMETRY",
        "NGPOWERS_REMOTE_TELEMETRY",
        "NGPOWERS_TELEMETRY",
        "NGPOWERS_OFFLINE",
        "DO_NOT_TRACK",
        *_CI_ENV_KEYS,
    ):
        env.pop(key, None)
    env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-m", "ngpowers", *args],
        cwd=str(cwd),
        env=env,
        input=input_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
    )


class TestNetworkCliIntegration(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_net_int_"))
        self.cache_dir = self.tmp / "cache"
        self.proj_dir = self.tmp / "proj"
        (self.proj_dir / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (self.proj_dir / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\nproject:\n  name: int-demo\n",
            encoding="utf-8",
        )
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        # Seed cached update notice to ensure machine outputs never emit it
        (self.cache_dir / "update_state.json").write_text(
            json.dumps({
                "schema_version": 1,
                "checked_at": time.time(),
                "latest_version": "9.9.0",
                "release_url": "https://ngpowers.ru/changelog",
                "last_notified_at": 0.0,
                "mirror": "ru",
                "error": "",
            }),
            encoding="utf-8",
        )

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_json_hooks_and_help_stdout_purity_under_dead_endpoints(self):
        dead_ep = f"http://127.0.0.1:{_unused_port()}/v1/events"
        env_extra = {
            "NGPOWERS_CACHE_DIR": str(self.cache_dir),
            "NGPOWERS_TELEMETRY_ENDPOINT": dead_ep,
            "NGPOWERS_OFFLINE": "1",
        }

        cp_help = _run_ngpowers(self.proj_dir, "--help", env_extra=env_extra)
        self.assertEqual(cp_help.returncode, 0, cp_help.stderr)
        self.assertLessEqual(len(cp_help.stdout.strip().splitlines()), 45)
        self.assertNotIn("Update available", cp_help.stdout)
        self.assertNotIn("Update available", cp_help.stderr)

        cp_doc = _run_ngpowers(self.proj_dir, "doctor", "--json", env_extra=env_extra)
        self.assertEqual(cp_doc.returncode, 0, cp_doc.stderr)
        doc_data = json.loads(cp_doc.stdout)
        checks = {c["check"]: c for c in doc_data["checks"]}
        self.assertIn("network_mirror_readiness", checks)
        self.assertEqual(checks["network_mirror_readiness"]["status"], "ok")

        cp_hook = _run_ngpowers(
            self.proj_dir,
            "agy-hooks",
            "--format",
            "antigravity",
            "--event",
            "SessionStart",
            env_extra=env_extra,
            input_text="{}",
        )
        self.assertEqual(cp_hook.returncode, 0, cp_hook.stderr)
        hook_data = json.loads(cp_hook.stdout)
        self.assertIn("injectSteps", hook_data)
        self.assertEqual(cp_hook.stderr.strip(), "")

        cp_net = _run_ngpowers(self.proj_dir, "network", "status", "--json", env_extra=env_extra)
        self.assertEqual(cp_net.returncode, 0, cp_net.stderr)
        net_data = json.loads(cp_net.stdout)
        self.assertEqual(net_data["mirror_mode"], "off")

        cp_help_net = _run_ngpowers(self.proj_dir, "help", "network", env_extra=env_extra)
        self.assertEqual(cp_help_net.returncode, 0, cp_help_net.stderr)
        self.assertIn("ngpowers network", cp_help_net.stdout)

    def test_detached_worker_does_not_block_capture_output_under_dead_telemetry_endpoint(self):
        dead_ep = f"http://127.0.0.1:{_unused_port()}/v1/events"
        t0 = time.monotonic()
        cp = _run_ngpowers(
            self.proj_dir,
            "doctor",
            "--json",
            env_extra={
                "NGPOWERS_CACHE_DIR": str(self.cache_dir),
                "NGPOWERS_TELEMETRY_ENDPOINT": dead_ep,
                "NGPOWERS_DISABLE_UPDATE_NOTIFIER": "1",
            },
        )
        elapsed = time.monotonic() - t0
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertLess(elapsed, 8.0)
        doc_data = json.loads(cp.stdout)
        self.assertEqual(doc_data["status"], "healthy")
        self.assertTrue((self.cache_dir / "telemetry_queue.jsonl").is_file())


if __name__ == "__main__":
    unittest.main()

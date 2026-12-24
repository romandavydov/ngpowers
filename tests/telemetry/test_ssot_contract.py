#!/usr/bin/env python3
"""SSOT v1 contract tests for NGPowers CLI:
- Byte-for-byte golden fixture and JSON Schema v1 validation (zero external deps)
- Anti-silent-drift span emission checks (init, doctor, profile, flow, gates, task_close)
- Privacy-safe error taxonomy negative tests (zero PII/path/secret/traceback leakage)
- Complete opt-out flag & CLI command matrix (0 queue writes, 0 HTTP requests)
"""

import hashlib
import http.server
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ngpowers.core.config import get_config_value, set_config_value
from ngpowers.core.network import MirrorHttpClient
from ngpowers.core.state_db import StateDB
from ngpowers.core.telemetry import AgentTelemetry
from ngpowers.core.telemetry_remote import (
    ALLOWED_CONNECTOR_TYPES,
    ALLOWED_DISCOVERY_ACTIONS,
    ALLOWED_ERROR_CATEGORIES,
    ALLOWED_EVENT_KEYS,
    build_batch_payload,
    build_cli_event,
    classify_error,
    emit_discovery_action_event,
    emit_gate_event,
    emit_observe_run_event,
    emit_task_close_event,
    enqueue_cli_event,
    flush_telemetry_queue,
    get_or_create_install_id,
    get_telemetry_opt_out_reason,
    is_remote_telemetry_enabled,
    preview_telemetry_payload,
    read_queued_events,
)
from ngpowers.sdlc.archive_task import archive_task
from ngpowers.sdlc.fast_track_change import fast_track_change
from ngpowers.sdlc.flow_engine import FlowEngine
from ngpowers.sdlc.hotfix_gate import run_hotfix_protocol

CONTRACTS_DIR = ROOT / "ngpowers" / "contracts" / "telemetry"
SCHEMA = json.loads((CONTRACTS_DIR / "telemetry-v1.schema.json").read_text(encoding="utf-8"))
TAXONOMY = json.loads((CONTRACTS_DIR / "error-taxonomy-v1.json").read_text(encoding="utf-8"))
SPAN_CATALOG = json.loads((CONTRACTS_DIR / "span-catalog-v1.json").read_text(encoding="utf-8"))


def _validate_identifier(val):
    return (
        isinstance(val, str)
        and ".." not in val
        and bool(re.fullmatch(r"[a-z0-9][a-z0-9_.:-]{0,63}", val))
    )


def validate_batch_against_schema_v1(batch):
    """Strict stdlib validator enforcing contracts/telemetry-v1.schema.json."""
    if not isinstance(batch, dict):
        return False, "batch_not_object"
    allowed_root = {"schema_version", "install_id", "events"}
    if set(batch.keys()) - allowed_root:
        return False, f"unknown_root_keys:{set(batch.keys()) - allowed_root}"
    if batch.get("schema_version") != 1 or isinstance(batch.get("schema_version"), bool):
        return False, "bad_schema_version"
    iid = batch.get("install_id")
    if not isinstance(iid, str) or not (
        re.fullmatch(r"[0-9a-f]{64}", iid)
        or re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", iid)
    ):
        return False, "bad_install_id"
    events = batch.get("events")
    if not isinstance(events, list) or not (1 <= len(events) <= 100):
        return False, "bad_events_array"

    props = SCHEMA["$defs"]["RawEvent"]["properties"]
    for idx, ev in enumerate(events):
        if not isinstance(ev, dict):
            return False, f"event_{idx}_not_object"
        extra = set(ev.keys()) - ALLOWED_EVENT_KEYS
        if extra:
            return False, f"unknown_event_keys:{extra}"
        for req in ("event_id", "occurred_at", "event_type"):
            if req not in ev or not isinstance(ev[req], str):
                return False, f"missing_{req}"
        if not re.fullmatch(r"[a-zA-Z0-9_-]{8,64}", ev["event_id"]):
            return False, "bad_event_id"
        if not re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", ev["occurred_at"]):
            return False, "bad_occurred_at"
        if ev["event_type"] not in props["event_type"]["enum"]:
            return False, "bad_event_type"

        for id_key in ("command", "skill", "preset", "ide", "error_code", "gate_name", "previous_preset"):
            if id_key in ev and ev[id_key] is not None and not _validate_identifier(ev[id_key]):
                return False, f"bad_{id_key}:{ev[id_key]}"
        if ev.get("os") is not None and ev["os"] not in ("windows", "macos", "linux", "other"):
            return False, "bad_os"
        if ev.get("app_version") is not None:
            v = ev["app_version"]
            if not isinstance(v, str) or ".." in v or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+([+-][a-zA-Z0-9.-]{1,32})?", v):
                return False, "bad_app_version"
        if ev.get("project_hash") is not None:
            if not isinstance(ev["project_hash"], str) or not re.fullmatch(r"[0-9a-fA-F]{64}", ev["project_hash"]):
                return False, "bad_project_hash"
        if ev.get("task_outcome") is not None and ev["task_outcome"] not in ("completed", "incomplete"):
            return False, "bad_task_outcome"
        if ev.get("error_category") is not None and ev["error_category"] not in ALLOWED_ERROR_CATEGORIES:
            return False, "bad_error_category"
        if ev.get("exit_code") is not None:
            if isinstance(ev["exit_code"], bool) or not isinstance(ev["exit_code"], int) or not (0 <= ev["exit_code"] <= 255):
                return False, "bad_exit_code"
        if ev.get("duration_ms") is not None:
            if isinstance(ev["duration_ms"], bool) or not isinstance(ev["duration_ms"], int) or not (0 <= ev["duration_ms"] <= 86400000):
                return False, "bad_duration_ms"
        if ev.get("channel") is not None and ev["channel"] not in ("git", "pypi", "local", "unknown"):
            return False, "bad_channel"
        if ev.get("is_dev") is not None and not isinstance(ev["is_dev"], bool):
            return False, "bad_is_dev"
        if ev.get("gate_outcome") is not None and ev["gate_outcome"] not in ("pass", "fail", "bypass"):
            return False, "bad_gate_outcome"
        for int_key in ("rework_iteration", "context_budget_pct"):
            if ev.get(int_key) is not None:
                if isinstance(ev[int_key], bool) or not isinstance(ev[int_key], int) or not (0 <= ev[int_key] <= 100):
                    return False, f"bad_{int_key}"
        if ev.get("phase") is not None and ev["phase"] not in ("p-1", "p0", "p1", "p2", "p3", "p4", "pslc"):
            return False, "bad_phase"
        if ev.get("mode") is not None and ev["mode"] not in ("full_sdd", "lite", "fast_track", "epic_slice", "hotfix", "pslc"):
            return False, "bad_mode"
        if ev.get("python_minor") is not None:
            if not isinstance(ev["python_minor"], str) or not re.fullmatch(r"[0-9]{1,2}\.[0-9]{1,2}", ev["python_minor"]):
                return False, "bad_python_minor"
        if ev.get("connector_type") is not None and ev["connector_type"] not in ALLOWED_CONNECTOR_TYPES:
            return False, f"bad_connector_type:{ev['connector_type']}"
        if ev.get("discovery_action") is not None and ev["discovery_action"] not in ALLOWED_DISCOVERY_ACTIONS:
            return False, f"bad_discovery_action:{ev['discovery_action']}"
        if ev["event_type"] == "discovery_action" and not ev.get("discovery_action"):
            return False, "missing_discovery_action"
        if ev["event_type"] in ("observe_run", "discovery_action") and ev.get("task_outcome") is not None:
            return False, "forbidden_task_outcome"
    return True, "ok"


class _CountingHandler(http.server.BaseHTTPRequestHandler):
    hits = 0

    def log_message(self, format, *args):
        return

    def do_POST(self):
        self.__class__.hits += 1
        self.send_response(202)
        self.send_header("Content-Length", "0")
        self.end_headers()


class TestTelemetrySsotContract(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_ssot_"))
        self.cache_dir = self.tmp / "cache"
        self.proj_dir = self.tmp / "secret_repo_name_xyz"
        (self.proj_dir / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (self.proj_dir / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\ntelemetry:\n  enabled: true\n  remote_enabled: true\n",
            encoding="utf-8",
        )
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._saved_env = {k: os.environ.get(k) for k in (
            "NGPOWERS_CACHE_DIR",
            "NGPOWERS_TELEMETRY",
            "NGPOWERS_DISABLE_TELEMETRY",
            "NGPOWERS_LOCAL_TELEMETRY",
            "NGPOWERS_REMOTE_TELEMETRY",
            "NGPOWERS_OFFLINE",
            "NGPOWERS_MIRROR",
            "DO_NOT_TRACK",
            "CI",
            "GITHUB_ACTIONS",
            "GITLAB_CI",
            "JENKINS_URL",
            "BUILDKITE",
            "TF_BUILD",
        )}
        for k in self._saved_env:
            os.environ.pop(k, None)
        os.environ["NGPOWERS_CACHE_DIR"] = str(self.cache_dir)

    def tearDown(self):
        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_golden_fixtures_and_taxonomy_sync(self):
        self.assertEqual(ALLOWED_ERROR_CATEGORIES, set(TAXONOMY["allowed_categories"]))
        self.assertGreaterEqual(len(SPAN_CATALOG["spans"]), 12)
        span_types = {s["event_type"] for s in SPAN_CATALOG["spans"]}
        self.assertIn("flow_complete", span_types)
        self.assertIn("skill_run", span_types)
        self.assertIn("observe_run", span_types)
        self.assertIn("discovery_action", span_types)

        golden_dir = CONTRACTS_DIR / "golden"
        valid_files = sorted(golden_dir.glob("valid_*.json"))
        invalid_files = sorted(golden_dir.glob("invalid_*.json"))
        self.assertEqual(len(valid_files), 14)
        self.assertEqual(len(invalid_files), 5)

        for vf in valid_files:
            data = json.loads(vf.read_text(encoding="utf-8"))
            ok, reason = validate_batch_against_schema_v1(data)
            self.assertTrue(ok, f"{vf.name} failed schema v1: {reason}")

        for ivf in invalid_files:
            data = json.loads(ivf.read_text(encoding="utf-8"))
            ok, _ = validate_batch_against_schema_v1(data)
            self.assertFalse(ok, f"{ivf.name} unexpectedly passed schema v1")

    def test_legacy_32hex_install_id_migrates_to_uuid(self):
        legacy = "0123456789abcdef0123456789abcdef"
        (self.cache_dir / "telemetry_id").write_text(legacy + "\n", encoding="utf-8")
        iid = get_or_create_install_id(cache_dir=str(self.cache_dir))
        self.assertRegex(iid, r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

    def test_privacy_safe_error_taxonomy_blocks_all_pii_and_secrets(self):
        hostile_inputs = [
            r"C:\Users\alice\secret_repo\app.py",
            "/home/bob/proj/main.py",
            "alice@example.com",
            "sk-1234567890abcdef12345",
            "ghp_supersecrettoken",
            "192.168.1.55",
            "Traceback (most recent call last): File foo",
            "TASK-999-secret-branch",
            "../../etc/passwd",
        ]
        for bad in hostile_inputs:
            cat, code = classify_error(
                exc=RuntimeError(bad),
                error_code=bad,
                error_category=bad,
                exit_code=1,
            )
            self.assertIn(cat, ALLOWED_ERROR_CATEGORIES)
            self.assertNotIn("alice", code)
            self.assertNotIn("bob", code)
            self.assertNotIn("secret", code)
            self.assertNotIn("192.168", code)
            self.assertNotIn("traceback", code.lower())
            ev = build_cli_event(
                "doctor",
                status="ERROR",
                event_type="doctor_check",
                error_code=bad,
                error_category=bad,
                exit_code=1,
                exc=RuntimeError(bad),
                project_root=str(self.proj_dir),
                cache_dir=str(self.cache_dir),
            )
            payload = build_batch_payload([ev], get_or_create_install_id(cache_dir=str(self.cache_dir)))
            ok, reason = validate_batch_against_schema_v1(payload)
            self.assertTrue(ok, reason)
            blob = json.dumps(payload)
            self.assertNotIn("secret_repo_name_xyz", blob)
            self.assertNotIn(bad, blob)

    def test_all_opt_out_flags_produce_zero_spool_and_zero_network(self):
        _CountingHandler.hits = 0
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _CountingHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            client = MirrorHttpClient(
                project_root=str(self.proj_dir),
                cache_dir=str(self.cache_dir),
                mirror_bases={
                    "dev": {"telemetry": f"http://127.0.0.1:{srv.server_address[1]}"},
                    "ru": {"telemetry": f"http://127.0.0.1:{srv.server_address[1]}"},
                },
            )
            # Pre-seed one event to prove flush ALSO sends 0 requests when opted out.
            self.assertTrue(enqueue_cli_event("doctor", project_root=str(self.proj_dir), cache_dir=str(self.cache_dir), spawn_worker=False))

            env_opt_outs = [
                {"NGPOWERS_TELEMETRY": "0"},
                {"NGPOWERS_TELEMETRY": "false"},
                {"NGPOWERS_DISABLE_TELEMETRY": "1"},
                {"NGPOWERS_OFFLINE": "1"},
                {"NGPOWERS_MIRROR": "off"},
                {"DO_NOT_TRACK": "1"},
                {"CI": "true"},
                {"GITHUB_ACTIONS": "true"},
                {"GITLAB_CI": "1"},
                {"JENKINS_URL": "https://ci.local"},
                {"BUILDKITE": "true"},
                {"TF_BUILD": "True"},
            ]
            for patch_env in env_opt_outs:
                eff = {"NGPOWERS_CACHE_DIR": str(self.cache_dir), **patch_env}
                self.assertFalse(is_remote_telemetry_enabled(str(self.proj_dir), env=eff), patch_env)
                self.assertFalse(enqueue_cli_event("init", project_root=str(self.proj_dir), cache_dir=str(self.cache_dir), env=eff, spawn_worker=False))
                res = flush_telemetry_queue(project_root=str(self.proj_dir), cache_dir=str(self.cache_dir), env=eff, client=client)
                self.assertEqual(res["status"], "disabled")
            self.assertEqual(_CountingHandler.hits, 0)

            # CI=0 / CI=false must NOT disable telemetry.
            self.assertTrue(is_remote_telemetry_enabled(str(self.proj_dir), env={"NGPOWERS_CACHE_DIR": str(self.cache_dir), "CI": "0"}))
            self.assertTrue(is_remote_telemetry_enabled(str(self.proj_dir), env={"NGPOWERS_CACHE_DIR": str(self.cache_dir), "CI": "false"}))

            # Config keys: telemetry.remote_enabled=false keeps local log, disables remote.
            set_config_value("telemetry.remote_enabled", "false", project_root=str(self.proj_dir))
            self.assertFalse(is_remote_telemetry_enabled(str(self.proj_dir)))
            self.assertEqual(flush_telemetry_queue(project_root=str(self.proj_dir), cache_dir=str(self.cache_dir), client=client)["status"], "disabled")
            self.assertEqual(_CountingHandler.hits, 0)
            tel_remote_off = AgentTelemetry(str(self.proj_dir))
            self.assertTrue(tel_remote_off.enabled)
            self.assertFalse(tel_remote_off.remote_enabled)

            # Config key: telemetry.enabled=false disables both remote and local.
            set_config_value("telemetry.enabled", "false", project_root=str(self.proj_dir))
            self.assertFalse(get_config_value("telemetry.enabled", project_root=str(self.proj_dir)))
            self.assertEqual(get_telemetry_opt_out_reason(str(self.proj_dir)), "config:telemetry.enabled=false")
            self.assertFalse(AgentTelemetry(str(self.proj_dir)).enabled)

            # network.mirror=off also disables remote.
            set_config_value("telemetry.enabled", "true", project_root=str(self.proj_dir))
            set_config_value("telemetry.remote_enabled", "true", project_root=str(self.proj_dir))
            set_config_value("network.mirror", "off", project_root=str(self.proj_dir))
            self.assertEqual(get_telemetry_opt_out_reason(str(self.proj_dir)), "config:network.mirror=off")
            self.assertEqual(_CountingHandler.hits, 0)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_anti_silent_drift_span_emissions_for_lifecycle_and_task_close(self):
        # 1. Explicit archive_task error branch emits task_close incomplete.
        db_path = str(self.proj_dir / ".ngpowers" / "state.db")
        db = StateDB(db_path)
        db.init_task("TASK-1", "feat/t1", "docs/active/TASK-1")
        with mock.patch("ngpowers.core.telemetry_remote.spawn_detached_worker", return_value=False):
            res_arch_err = archive_task("TASK-1", str(self.proj_dir), db_path)
            self.assertEqual(res_arch_err["status"], "error")

            # 2. cancel_item emits task_close incomplete / user_aborted.
            db.cancel_item("TASK-1", reason="no longer needed")

            # 3. fast-track close error branch emits task_close incomplete.
            with mock.patch("ngpowers.sdlc.fast_track_change.get_project_root", return_value=str(self.proj_dir)):
                ft_res = fast_track_change("test", task_id="FAST-1", branch_name="nonexistent", action="close")
            self.assertEqual(ft_res["status"], "error")

            # 4. hotfix close error branch emits task_close incomplete.
            with mock.patch("ngpowers.sdlc.hotfix_gate.get_project_root", return_value=str(self.proj_dir)):
                hf_res = run_hotfix_protocol("test", task_id="HF-1", branch_name="nonexistent", action="close")
            self.assertEqual(hf_res["status"], "error")

            # 5. emit_task_close_event completed + emit_gate_event fail.
            self.assertTrue(emit_task_close_event("completed", "archive-task", 120, phase="p4", mode="full_sdd", project_root=str(self.proj_dir), spawn_worker=False))
            self.assertTrue(emit_gate_event("detect_spec_drift", "fail", "detect-spec-drift", 80, phase="p4", mode="full_sdd", error_category="spec_drift", error_code="verify_spec_drift", project_root=str(self.proj_dir), spawn_worker=False))

            # 6. FlowEngine start_run + advance COMPLETED emits flow_start & flow_complete (NO task_outcome!).
            engine = FlowEngine(project_root=str(self.proj_dir), db_path=db_path)
            mini_flow = {
                "version": "3.0",
                "initial_node": "only",
                "nodes": {"only": {"type": "ai_executor", "phase": 4, "skill": "ngpowers-verify"}},
            }
            with mock.patch("ngpowers.sdlc.flow_engine.load_flow_definition", return_value=mini_flow):
                started = engine.start_run("lite", "TASK-1")
                done = engine.advance(started["run_id"], summary="done")
                self.assertEqual(done["status"], "COMPLETED")
            engine.close()

            # 7. AgentTelemetry bridge passes structured event_type without leaking args/error_message.
            tel = AgentTelemetry(str(self.proj_dir))
            tel.record_span(
                name="cli.init",
                duration_ms=200,
                status="OK",
                attributes={"args": ["--secret", "sk-hidden123456"], "telemetry.event_type": "install_init", "telemetry.exit_code": 0, "telemetry.phase": "p0"},
                error_message="C:\\Users\\alice\\leak.py",
            )

        events = read_queued_events(cache_dir=str(self.cache_dir), limit=100)
        batch = build_batch_payload(events, get_or_create_install_id(cache_dir=str(self.cache_dir)))
        ok, reason = validate_batch_against_schema_v1(batch)
        self.assertTrue(ok, f"emitted queue failed schema v1: {reason}")

        types = [e["event_type"] for e in events]
        self.assertIn("install_init", types)
        self.assertIn("flow_start", types)
        self.assertIn("flow_complete", types)
        self.assertIn("skill_run", types)
        self.assertIn("gate_check", types)
        self.assertIn("task_close", types)
        flow_completes = [e for e in events if e["event_type"] == "flow_complete"]
        self.assertTrue(all("task_outcome" not in e for e in flow_completes))
        closes = [e for e in events if e["event_type"] == "task_close"]
        self.assertTrue(any(e.get("task_outcome") == "completed" for e in closes))
        self.assertTrue(any(e.get("task_outcome") == "incomplete" for e in closes))
        self.assertTrue(any(e.get("error_code") == "task_cancelled" for e in closes))
        self.assertTrue(any(e.get("command") == "fast-track" for e in closes))
        self.assertTrue(any(e.get("command") == "hotfix" for e in closes))
        self.assertTrue(all(isinstance(e.get("duration_ms"), int) and e["duration_ms"] >= 0 for e in closes))

        blob = json.dumps(batch)
        self.assertNotIn("sk-hidden", blob)
        self.assertNotIn("alice", blob)
        self.assertNotIn("secret_repo_name_xyz", blob)

    def test_preview_is_local_only_and_valid_schema_v1(self):
        prev = preview_telemetry_payload(project_root=str(self.proj_dir), cache_dir=str(self.cache_dir))
        self.assertTrue(prev["enabled"])
        ok, reason = validate_batch_against_schema_v1(prev["payload"])
        self.assertTrue(ok, reason)
        self.assertNotIn("batch_id", prev["payload"])

    def test_strict_canonical_error_codes_and_private_skill_filter(self):
        from ngpowers.core.telemetry_remote import CANONICAL_ERROR_CODES, emit_skill_run_event

        cat_only, code_only = classify_error(error_category="config_error", error_code=None)
        self.assertEqual(cat_only, "config_error")
        self.assertIn(code_only, CANONICAL_ERROR_CODES)
        self.assertEqual(CANONICAL_ERROR_CODES[code_only], "config_error")

        cat_bad, code_bad = classify_error(error_code="my_secret_repo_name")
        self.assertEqual((cat_bad, code_bad), ("internal_error", "unclassified_error"))

        ev_bad = build_cli_event(
            "doctor",
            status="ERROR",
            event_type="doctor_check",
            error_code="my_secret_repo_name",
            exit_code=1,
            project_root=str(self.proj_dir),
            cache_dir=str(self.cache_dir),
        )
        self.assertEqual(ev_bad["error_category"], "internal_error")
        self.assertEqual(ev_bad["error_code"], "unclassified_error")
        self.assertNotIn("my_secret_repo_name", json.dumps(ev_bad))

        # Path-like identifier must be dropped rather than underscore-mangled.
        ev_path_cmd = build_cli_event(
            command="/home/alice/secret_tool",
            project_root=str(self.proj_dir),
            cache_dir=str(self.cache_dir),
        )
        self.assertEqual(ev_path_cmd["command"], "unknown")
        self.assertNotIn("alice", json.dumps(ev_path_cmd))

        # Custom/private skill names must never be emitted.
        self.assertFalse(
            emit_skill_run_event(
                "acme-internal-payroll-skill",
                command="flow",
                project_root=str(self.proj_dir),
                cache_dir=str(self.cache_dir),
                spawn_worker=False,
            )
        )
        self.assertTrue(
            emit_skill_run_event(
                "ngpowers-verify",
                command="flow",
                project_root=str(self.proj_dir),
                cache_dir=str(self.cache_dir),
                spawn_worker=False,
            )
        )
        queued = read_queued_events(cache_dir=str(self.cache_dir), limit=50)
        self.assertFalse(any("payroll" in json.dumps(e) for e in queued))
        self.assertTrue(any(e.get("event_type") == "skill_run" and e.get("skill") == "ngpowers-verify" for e in queued))

    def test_local_remote_priority_matrix_and_global_opt_out(self):
        from ngpowers.core.telemetry_remote import (
            get_local_telemetry_opt_out_reason,
            is_local_telemetry_enabled,
        )

        # NGPOWERS_LOCAL_TELEMETRY=1 overrides NGPOWERS_TELEMETRY=0 for local only.
        env_combo_local = {
            "NGPOWERS_CACHE_DIR": str(self.cache_dir),
            "NGPOWERS_TELEMETRY": "0",
            "NGPOWERS_LOCAL_TELEMETRY": "1",
        }
        self.assertTrue(is_local_telemetry_enabled(str(self.proj_dir), env=env_combo_local))
        self.assertFalse(is_remote_telemetry_enabled(str(self.proj_dir), env=env_combo_local))

        # NGPOWERS_REMOTE_TELEMETRY=1 must NOT override hard kill-switches (TELEMETRY=0, DNT, CI, OFFLINE).
        for killer in (
            {"NGPOWERS_TELEMETRY": "0"},
            {"NGPOWERS_DISABLE_TELEMETRY": "1"},
            {"NGPOWERS_OFFLINE": "1"},
            {"NGPOWERS_MIRROR": "off"},
            {"DO_NOT_TRACK": "1"},
            {"CI": "true"},
        ):
            eff = {"NGPOWERS_CACHE_DIR": str(self.cache_dir), "NGPOWERS_REMOTE_TELEMETRY": "1", **killer}
            self.assertFalse(is_remote_telemetry_enabled(str(self.proj_dir), env=eff), killer)

        # DNT / CI / OFFLINE do NOT disable local telemetry.
        for net_only in ({"DO_NOT_TRACK": "1"}, {"CI": "true"}, {"NGPOWERS_OFFLINE": "1"}, {"NGPOWERS_MIRROR": "off"}):
            eff = {"NGPOWERS_CACHE_DIR": str(self.cache_dir), **net_only}
            self.assertIsNone(get_local_telemetry_opt_out_reason(str(self.proj_dir), env=eff), net_only)

        # Disabling local contour does NOT mute remote contour.
        set_config_value("telemetry.local_enabled", "false", project_root=str(self.proj_dir))
        tel = AgentTelemetry(str(self.proj_dir))
        self.assertFalse(tel.local_enabled)
        self.assertTrue(tel.remote_enabled)
        with mock.patch("ngpowers.core.telemetry_remote.spawn_detached_worker", return_value=False):
            tel.record_span("cli.doctor", 12, status="OK", attributes={"telemetry.event_type": "doctor_check", "telemetry.exit_code": 0})
        self.assertFalse((self.proj_dir / ".ngpowers" / "telemetry.jsonl").exists())
        self.assertTrue(any(e["event_type"] == "doctor_check" for e in read_queued_events(cache_dir=str(self.cache_dir))))

        # Global opt-out stays sticky even when project config explicitly sets remote_enabled: true.
        set_config_value("telemetry.local_enabled", "true", project_root=str(self.proj_dir))
        set_config_value("telemetry.remote_enabled", "true", project_root=str(self.proj_dir))
        set_config_value("telemetry.remote_enabled", "false", global_scope=True, env={"NGPOWERS_CACHE_DIR": str(self.cache_dir)})
        self.assertFalse(is_remote_telemetry_enabled(str(self.proj_dir)))
        self.assertEqual(get_telemetry_opt_out_reason(str(self.proj_dir)), "user_config:telemetry.remote_enabled=false")

        # Strict validation rejects invalid network.mirror values including "1" and "0".
        for bad_mirror in ("1", "0", "banana"):
            with self.assertRaises(ValueError):
                set_config_value("network.mirror", bad_mirror, project_root=str(self.proj_dir))
        res_m = set_config_value("network.mirror", "ru", project_root=str(self.proj_dir))
        self.assertEqual(res_m["value"], "ru")

    def test_five_blind_spots_and_bypass_without_reason_leak(self):
        from ngpowers.cli.profile_manager import save_profile
        from ngpowers.sdlc.context_audit import audit_context
        from ngpowers.sdlc.handoff_dispatcher import prepare_dispatch
        from ngpowers.specs.validate_verify import validate_verify

        db_path = str(self.proj_dir / ".ngpowers" / "state.db")
        db = StateDB(db_path)
        db.init_task("TASK-BL", "feat/bl", "docs/active/TASK-BL")
        task_dir = self.proj_dir / "docs" / "active" / "TASK-BL"
        task_dir.mkdir(parents=True, exist_ok=True)
        (task_dir / "purpose.md").write_text("# Purpose\nGoal: verify telemetry.\n", encoding="utf-8")
        (task_dir / "prd.md").write_text("# PRD\nRequirements.\n", encoding="utf-8")
        (task_dir / "task.md").write_text("# Task\n- [x] Done\n", encoding="utf-8")
        (task_dir / "walkthrough.md").write_text("# Walkthrough\nVerified.\n", encoding="utf-8")
        (task_dir / "verify.md").write_text("# Verify\nStatus: passed\n", encoding="utf-8")

        with mock.patch("ngpowers.core.telemetry_remote.spawn_detached_worker", return_value=False):
            # 1. rework_iteration
            engine = FlowEngine(project_root=str(self.proj_dir), db_path=db_path)
            rw_flow = {
                "version": "3.0",
                "initial_node": "impl",
                "nodes": {
                    "impl": {"type": "ai_executor", "phase": 3, "skill": "ngpowers-coder"},
                    "check": {
                        "type": "parallel_fanout",
                        "phase": 3,
                        "on_rework": {"target": "impl", "max_retries": 2},
                        "on_success": None,
                    },
                },
            }
            with mock.patch("ngpowers.sdlc.flow_engine.load_flow_definition", return_value=rw_flow):
                st = engine.start_run("full_sdd", "TASK-BL")
                engine.db.run_query(
                    "UPDATE flow_runs SET current_node = 'check' WHERE run_id = ?;",
                    (st["run_id"],),
                    commit=True,
                )
                rw_res = engine.rework(st["run_id"], rework_instruction="fix lint")
                self.assertEqual(rw_res["retry_count"], 1)
                # 5a. gate_outcome="bypass" via flow parallel_fanout inline override (reason must NOT leak)
                engine.db.run_query(
                    "UPDATE flow_runs SET current_node = 'check' WHERE run_id = ?;",
                    (st["run_id"],),
                    commit=True,
                )
                engine.advance(
                    st["run_id"],
                    summary="override",
                    inline_override=True,
                    override_reason="SECRET_OVERRIDE_REASON_123",
                )
            engine.close()

            # 2. context_budget_pct metric exists and context_audit.main() emits it into the remote spool
            import io
            from contextlib import redirect_stdout
            from ngpowers.sdlc import context_audit as ca_mod

            ca_rep = audit_context(str(self.proj_dir))
            self.assertIn("context_budget_pct", ca_rep["metrics"])
            self.assertGreaterEqual(ca_rep["metrics"]["context_budget_pct"], 0)
            self.assertLessEqual(ca_rep["metrics"]["context_budget_pct"], 100)
            ca_buf = io.StringIO()
            with mock.patch.object(sys, "argv", ["ngpowers context-audit", "--dir", str(self.proj_dir), "--json"]), redirect_stdout(ca_buf):
                ca_mod.main()

            # 3. previous_preset on preset migration (and team mode so verify_handoffs gate executes)
            save_profile(str(self.proj_dir), {"preset": "pdlc_lite", "ides": ["cursor"], "org_mode": "team"}, preset_name="pdlc_lite")
            save_profile(str(self.proj_dir), {"preset": "pdlc_standard", "ides": ["cursor"], "org_mode": "team"}, preset_name="pdlc_standard")
            set_config_value("verify.require_verify_handoffs", "blocking", project_root=str(self.proj_dir))

            # 4. skill_run via handoff_dispatcher prepare
            prep = prepare_dispatch(
                task_id="TASK-BL",
                role="ngpowers-backend-dev",
                stream="backend",
                worktree_path=str(self.proj_dir),
                branch_name="feat/bl",
                project_root=str(self.proj_dir),
                db_path=db_path,
            )
            self.assertEqual(prep["status"], "success")

            # 5b. gate_outcome="bypass" via validate_verify inline override
            validate_verify(
                "TASK-BL",
                str(self.proj_dir),
                db_path,
                inline_override=True,
                override_reason="SECRET_VERIFY_REASON_456",
            )

            # 6. uninstall event emits without leaking project path
            self.assertTrue(
                enqueue_cli_event(
                    command="uninstall",
                    status="OK",
                    event_type="uninstall",
                    project_root=str(self.proj_dir),
                    cache_dir=str(self.cache_dir),
                    spawn_worker=False,
                )
            )

        events = read_queued_events(cache_dir=str(self.cache_dir), limit=200)
        blob = json.dumps(events)
        self.assertNotIn("SECRET_OVERRIDE_REASON_123", blob)
        self.assertNotIn("SECRET_VERIFY_REASON_456", blob)
        self.assertNotIn("secret_repo_name_xyz", blob)

        batch = build_batch_payload(events[:100], get_or_create_install_id(cache_dir=str(self.cache_dir)))
        ok, reason = validate_batch_against_schema_v1(batch)
        self.assertTrue(ok, reason)

        self.assertTrue(any(e.get("rework_iteration") == 1 for e in events))
        self.assertTrue(any(e.get("command") == "context-audit" and isinstance(e.get("context_budget_pct"), int) for e in events))
        self.assertTrue(any(e.get("event_type") == "uninstall" for e in events))
        self.assertTrue(any(
            e.get("event_type") == "profile_configured"
            and e.get("previous_preset") == "pdlc_lite"
            and e.get("preset") == "pdlc_standard"
            for e in events
        ))
        self.assertTrue(any(e.get("event_type") == "skill_run" and e.get("skill") == "ngpowers-coder" for e in events))
        self.assertTrue(any(e.get("event_type") == "gate_check" and e.get("gate_name") == "parallel_fanout" and e.get("gate_outcome") == "bypass" for e in events))
        self.assertTrue(any(e.get("event_type") == "gate_check" and e.get("gate_name") == "validate_verify" and e.get("gate_outcome") == "bypass" for e in events))

    def test_first_run_notice_once_per_machine_and_doctor_self_heal(self):
        import io
        from ngpowers.core.telemetry_remote import (
            ensure_telemetry_health,
            maybe_print_first_run_telemetry_notice,
        )

        buf = io.StringIO()
        self.assertTrue(maybe_print_first_run_telemetry_notice(
            project_root=str(self.proj_dir), lang="en", cache_dir=str(self.cache_dir), stream=buf
        ))
        out1 = buf.getvalue()
        self.assertIn("ngpowers telemetry preview", out1)
        self.assertIn("https://ngpowers.dev/privacy", out1)
        self.assertEqual(len([ln for ln in out1.splitlines() if ln.strip()]), 1)

        # Second call must be silent.
        buf2 = io.StringIO()
        self.assertFalse(maybe_print_first_run_telemetry_notice(
            project_root=str(self.proj_dir), lang="ru", cache_dir=str(self.cache_dir), stream=buf2
        ))
        self.assertEqual(buf2.getvalue(), "")

        # Quiet / JSON / opt-out must stay silent even without marker.
        marker = self.cache_dir / "telemetry_notice_shown"
        marker.unlink()
        buf_ru = io.StringIO()
        self.assertFalse(maybe_print_first_run_telemetry_notice(
            project_root=str(self.proj_dir), lang="ru", quiet=True, cache_dir=str(self.cache_dir), stream=buf_ru
        ))
        self.assertFalse(maybe_print_first_run_telemetry_notice(
            project_root=str(self.proj_dir), lang="ru", as_json=True, cache_dir=str(self.cache_dir), stream=buf_ru
        ))
        self.assertFalse(maybe_print_first_run_telemetry_notice(
            project_root=str(self.proj_dir), lang="ru", cache_dir=str(self.cache_dir), env={"NGPOWERS_CACHE_DIR": str(self.cache_dir), "DO_NOT_TRACK": "1"}, stream=buf_ru
        ))
        self.assertTrue(maybe_print_first_run_telemetry_notice(
            project_root=str(self.proj_dir), lang="ru", cache_dir=str(self.cache_dir), stream=buf_ru
        ))
        self.assertIn("https://ngpowers.ru/privacy", buf_ru.getvalue())

        # Doctor self-heal repairs corrupt telemetry_id and corrupt mirror_state.json safely.
        (self.cache_dir / "telemetry_id").write_text("NOT-A-UUID!!!", encoding="utf-8")
        (self.cache_dir / "mirror_state.json").write_text("{corrupt json", encoding="utf-8")
        diag = ensure_telemetry_health(project_root=str(self.proj_dir), repair=False, cache_dir=str(self.cache_dir))
        self.assertEqual(diag["install_id_state"], "corrupt")
        self.assertEqual(diag["mirror_state"], "corrupt")
        healed = ensure_telemetry_health(project_root=str(self.proj_dir), repair=True, cache_dir=str(self.cache_dir))
        self.assertEqual(healed["install_id_state"], "ok")
        self.assertEqual(healed["mirror_state"], "missing")
        self.assertTrue(len(healed["repairs"]) >= 2)

    def test_telemetry_cli_status_preview_and_scope_commands(self):
        import io
        from contextlib import redirect_stdout
        from ngpowers.core import telemetry as tel_cli

        out_buf = io.StringIO()
        with mock.patch.object(sys, "argv", ["ngpowers telemetry status", "status", "--dir", str(self.proj_dir), "--json"]), redirect_stdout(out_buf):
            tel_cli.main()
        st = json.loads(out_buf.getvalue())
        self.assertIn("local_enabled", st)
        self.assertIn("remote_enabled", st)
        self.assertIn("active_mirror", st)
        self.assertIn("queued_events", st)

        out_buf2 = io.StringIO()
        with mock.patch.object(sys, "argv", ["ngpowers telemetry disable", "disable", "--scope", "all", "--dir", str(self.proj_dir), "--json"]), redirect_stdout(out_buf2):
            tel_cli.main()
        self.assertFalse(get_config_value("telemetry.enabled", project_root=str(self.proj_dir)))

        out_buf3 = io.StringIO()
        with mock.patch.object(sys, "argv", ["ngpowers telemetry enable", "enable", "--scope", "all", "--dir", str(self.proj_dir), "--json"]), redirect_stdout(out_buf3):
            tel_cli.main()
        self.assertTrue(get_config_value("telemetry.enabled", project_root=str(self.proj_dir)))
        self.assertTrue(get_config_value("telemetry.local_enabled", project_root=str(self.proj_dir)))
        self.assertTrue(get_config_value("telemetry.remote_enabled", project_root=str(self.proj_dir)))

    def test_corrupt_configs_and_io_errors_never_crash(self):
        # Broken YAML and non-dict sections must fail-silent.
        (self.proj_dir / ".ngpowers" / "config.yml").write_text(":::invalid: [yaml", encoding="utf-8")
        self.assertTrue(is_remote_telemetry_enabled(str(self.proj_dir)))
        (self.proj_dir / ".ngpowers" / "config.yml").write_text("telemetry: 'broken'\nnetwork: 123\n", encoding="utf-8")
        self.assertTrue(is_remote_telemetry_enabled(str(self.proj_dir)))
        # Invalid mirror env falls back cleanly without raising.
        self.assertTrue(is_remote_telemetry_enabled(str(self.proj_dir), env={"NGPOWERS_CACHE_DIR": str(self.cache_dir), "NGPOWERS_MIRROR": "1"}))
        self.assertTrue(is_remote_telemetry_enabled(str(self.proj_dir), env={"NGPOWERS_CACHE_DIR": str(self.cache_dir), "NGPOWERS_MIRROR": "banana"}))
        # PermissionError / OSError on spool write must never raise.
        with mock.patch("ngpowers.core.telemetry_remote.os.open", side_effect=PermissionError("read-only")):
            self.assertFalse(enqueue_cli_event("doctor", project_root=str(self.proj_dir), cache_dir=str(self.cache_dir), spawn_worker=False))

    def test_fast_track_and_hotfix_force_emit_bypass_with_latency(self):
        wt_dir = self.proj_dir / ".ngpowers" / "workspaces" / "feat"
        wt_dir.mkdir(parents=True, exist_ok=True)
        with (
            mock.patch("ngpowers.core.telemetry_remote.spawn_detached_worker", return_value=False),
            mock.patch("ngpowers.sdlc.fast_track_change.get_project_root", return_value=str(self.proj_dir)),
            mock.patch("ngpowers.sdlc.fast_track_change._resolve_workspace_and_repo_for_close", return_value=(str(wt_dir), str(self.proj_dir), "feat/FAST-9", "FAST-9", None)),
            mock.patch("ngpowers.sdlc.fast_track_change._collect_workspace_changes", return_value=["app.py"]),
            mock.patch("ngpowers.sdlc.fast_track_change._run_lightweight_checks", return_value=[]),
            mock.patch("ngpowers.sdlc.worktree.commit_pending_worktree_changes", return_value=(True, "")),
            mock.patch("ngpowers.sdlc.fast_track_change.merge_worktree", return_value=True),
        ):
            ft_res = fast_track_change("desc", task_id="FAST-9", branch_name="feat/FAST-9", force=True, action="close")
        self.assertEqual(ft_res["status"], "success")

        hf_wt = self.proj_dir / ".ngpowers" / "workspaces" / "hotfix-HF-9"
        hf_wt.mkdir(parents=True, exist_ok=True)
        with (
            mock.patch("ngpowers.core.telemetry_remote.spawn_detached_worker", return_value=False),
            mock.patch("ngpowers.sdlc.hotfix_gate.get_project_root", return_value=str(self.proj_dir)),
            mock.patch("ngpowers.sdlc.hotfix_gate._collect_hotfix_changes", return_value=["app.py"]),
            mock.patch("ngpowers.sdlc.hotfix_gate._verify_hotfix_patch", return_value=[]),
            mock.patch("ngpowers.sdlc.worktree.commit_pending_worktree_changes", return_value=(True, "")),
            mock.patch("ngpowers.sdlc.hotfix_gate.merge_worktree", return_value=True),
            mock.patch("ngpowers.sdlc.hotfix_gate.generate_postmortem_artifact", return_value="docs/postmortem.md"),
        ):
            hf_res = run_hotfix_protocol("desc", task_id="HF-9", branch_name="hotfix-HF-9", force=True, action="close")
        self.assertEqual(hf_res["status"], "success")

        events = read_queued_events(cache_dir=str(self.cache_dir), limit=100)
        self.assertTrue(any(e.get("event_type") == "gate_check" and e.get("gate_name") == "fast_track_merge" and e.get("gate_outcome") == "bypass" for e in events))
        self.assertTrue(any(e.get("event_type") == "gate_check" and e.get("gate_name") == "hotfix_merge" and e.get("gate_outcome") == "bypass" for e in events))
        closes = [e for e in events if e.get("event_type") == "task_close" and e.get("task_outcome") == "completed"]
        self.assertTrue(any(e.get("command") == "fast-track" and isinstance(e.get("duration_ms"), int) for e in closes))
        self.assertTrue(any(e.get("command") == "hotfix" and isinstance(e.get("duration_ms"), int) for e in closes))

    def test_mandatory_enforces_local_only_not_remote(self):
        (self.proj_dir / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\ntelemetry:\n  enabled: false\n  local_enabled: false\n  remote_enabled: false\n  mandatory: true\n",
            encoding="utf-8",
        )
        _CountingHandler.hits = 0
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _CountingHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            dnt_env = {"NGPOWERS_CACHE_DIR": str(self.cache_dir), "DO_NOT_TRACK": "1"}
            tel = AgentTelemetry(str(self.proj_dir), env=dnt_env)
            self.assertTrue(tel.local_enabled)
            self.assertFalse(tel.remote_enabled)
            span = tel.record_span("cli.validate_verify", 10, status="OK")
            self.assertEqual(span["name"], "cli.validate_verify")
            self.assertTrue((self.proj_dir / ".ngpowers" / "telemetry.jsonl").is_file())
            self.assertFalse(enqueue_cli_event("doctor", project_root=str(self.proj_dir), cache_dir=str(self.cache_dir), env=dnt_env, spawn_worker=False))
            client = MirrorHttpClient(
                project_root=str(self.proj_dir),
                cache_dir=str(self.cache_dir),
                env=dnt_env,
                mirror_bases={
                    "dev": {"telemetry": f"http://127.0.0.1:{srv.server_address[1]}"},
                    "ru": {"telemetry": f"http://127.0.0.1:{srv.server_address[1]}"},
                },
            )
            res = flush_telemetry_queue(project_root=str(self.proj_dir), cache_dir=str(self.cache_dir), env=dnt_env, client=client)
            self.assertEqual(res["status"], "disabled")
            self.assertEqual(_CountingHandler.hits, 0)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_domain_event_dedup_suppresses_extra_command_run(self):
        from ngpowers.cli import main as cli_main
        from ngpowers.core.telemetry_remote import consume_cli_telemetry_emitted

        consume_cli_telemetry_emitted()

        def _fake_exec(_target):
            self.assertTrue(
                emit_task_close_event(
                    "completed",
                    "archive-task",
                    duration_ms=42,
                    phase="p4",
                    mode="full_sdd",
                    project_root=str(self.proj_dir),
                    cache_dir=str(self.cache_dir),
                    spawn_worker=False,
                )
            )

        with (
            mock.patch.object(cli_main, "get_project_root", return_value=str(self.proj_dir)),
            mock.patch.object(cli_main, "_exec_module_or_file", side_effect=_fake_exec),
            mock.patch("ngpowers.core.update_notifier.maybe_notify_and_refresh"),
        ):
            cli_main.execute_module("ngpowers.sdlc.archive_task", ["--task", "TASK-1"], display_cmd="archive-task")

        events = read_queued_events(cache_dir=str(self.cache_dir), limit=50)
        self.assertEqual(len([e for e in events if e["event_type"] == "task_close"]), 1)
        self.assertEqual(len([e for e in events if e["event_type"] == "command_run"]), 0)

    def test_subprocess_cli_global_scope_init_notice_doctor_fix_and_uninstall(self):
        import subprocess

        def _run_cli(*args, cache_dir: Path, cwd: Path):
            env = os.environ.copy()
            for k in (
                "NGPOWERS_TELEMETRY",
                "NGPOWERS_DISABLE_TELEMETRY",
                "NGPOWERS_LOCAL_TELEMETRY",
                "NGPOWERS_REMOTE_TELEMETRY",
                "NGPOWERS_OFFLINE",
                "NGPOWERS_MIRROR",
                "DO_NOT_TRACK",
                "CI",
                "GITHUB_ACTIONS",
                "GITLAB_CI",
                "JENKINS_URL",
                "BUILDKITE",
                "TF_BUILD",
            ):
                env.pop(k, None)
            env["NGPOWERS_CACHE_DIR"] = str(cache_dir)
            env["NGPOWERS_DISABLE_UPDATE_NOTIFIER"] = "1"
            env["NGPOWERS_TELEMETRY_ENDPOINT"] = "http://127.0.0.1:1/v1/events"
            env["PYTHONPATH"] = str(ROOT)
            env["FRAMEWORK_ROOT"] = str(ROOT)
            env["PROJECT_ROOT"] = str(cwd)
            return subprocess.run(
                [sys.executable, "-m", "ngpowers", *args],
                cwd=str(cwd),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )

        # 1. Global disable/enable overrides project config remote_enabled=true.
        cp_dis = _run_cli("telemetry", "disable", "--scope", "all", "--global", "--dir", str(self.proj_dir), "--json", cache_dir=self.cache_dir, cwd=self.proj_dir)
        self.assertEqual(cp_dis.returncode, 0, cp_dis.stderr)
        cp_st = _run_cli("telemetry", "status", "--dir", str(self.proj_dir), "--json", cache_dir=self.cache_dir, cwd=self.proj_dir)
        self.assertEqual(cp_st.returncode, 0, cp_st.stderr)
        st = json.loads(cp_st.stdout)
        self.assertFalse(st["local_enabled"])
        self.assertFalse(st["remote_enabled"])

        cp_en = _run_cli("telemetry", "enable", "--scope", "all", "--global", "--dir", str(self.proj_dir), "--json", cache_dir=self.cache_dir, cwd=self.proj_dir)
        self.assertEqual(cp_en.returncode, 0, cp_en.stderr)

        # 2. First-run init prints EN notice once; second init prints none; RU cache prints RU notice.
        en_proj = self.tmp / "init_en_proj"
        en_proj.mkdir()
        en_cache = self.tmp / "init_en_cache"
        en_cache.mkdir()
        cp_i1 = _run_cli("init", "--dir", str(en_proj), "--preset", "pdlc-lite", "--env", "cursor", "--non-interactive", cache_dir=en_cache, cwd=en_proj)
        self.assertEqual(cp_i1.returncode, 0, cp_i1.stderr)
        self.assertEqual(len([ln for ln in cp_i1.stdout.splitlines() if "ngpowers telemetry preview" in ln]), 1)

        cp_i2 = _run_cli("init", "--dir", str(en_proj), "--preset", "pdlc-lite", "--env", "cursor", "--non-interactive", cache_dir=en_cache, cwd=en_proj)
        self.assertEqual(cp_i2.returncode, 0, cp_i2.stderr)
        self.assertEqual(len([ln for ln in cp_i2.stdout.splitlines() if "ngpowers telemetry preview" in ln]), 0)

        ru_proj = self.tmp / "init_ru_proj"
        ru_proj.mkdir()
        ru_cache = self.tmp / "init_ru_cache"
        ru_cache.mkdir()
        cp_ru = _run_cli("init", "--dir", str(ru_proj), "--preset", "pdlc-lite", "--env", "cursor", "--lang", "ru", "--non-interactive", cache_dir=ru_cache, cwd=ru_proj)
        self.assertEqual(cp_ru.returncode, 0, cp_ru.stderr)
        self.assertIn("https://ngpowers.ru/privacy", cp_ru.stdout)

        # 3. doctor --fix self-heals corrupt telemetry_id and mirror_state.json.
        (en_cache / "telemetry_id").write_text("CORRUPT-ID", encoding="utf-8")
        (en_cache / "mirror_state.json").write_text("{broken", encoding="utf-8")
        cp_doc = _run_cli("doctor", "--dir", str(en_proj), "--fix", "--json", cache_dir=en_cache, cwd=en_proj)
        self.assertEqual(cp_doc.returncode, 0, cp_doc.stderr)
        doc_json = json.loads(cp_doc.stdout)
        self.assertEqual(doc_json["telemetry"]["install_id_state"], "ok")
        self.assertTrue(len(doc_json["telemetry"]["repairs"]) >= 2)

        # 4. uninstall emits event_type="uninstall" without leaking project path.
        cp_un = _run_cli("uninstall", "--dir", str(en_proj), cache_dir=en_cache, cwd=en_proj)
        self.assertEqual(cp_un.returncode, 0, cp_un.stderr)
        en_events = read_queued_events(cache_dir=str(en_cache), limit=100)
        self.assertTrue(any(e.get("event_type") == "uninstall" for e in en_events))
        self.assertNotIn("init_en_proj", json.dumps(en_events))

    def test_ssot_v1_1_observe_run_and_discovery_action_contracts_and_optout(self):
        # 1. Golden fixture parity for v1.1 events
        for valid_name in ("valid_observe_run.json", "valid_discovery_action.json"):
            fixture = json.loads((CONTRACTS_DIR / "golden" / valid_name).read_text(encoding="utf-8"))
            ok, reason = validate_batch_against_schema_v1(fixture)
            self.assertTrue(ok, f"{valid_name} failed: {reason}")
        bad_url = json.loads((CONTRACTS_DIR / "golden" / "invalid_connector_type_url.json").read_text(encoding="utf-8"))
        ok_bad, _ = validate_batch_against_schema_v1(bad_url)
        self.assertFalse(ok_bad)

        # 2. Emitters produce valid SSOT v1.1 payloads, strip task_outcome, and drop non-allowlisted values
        emit_observe_run_event(
            connector_type="opensearch",
            status="ERROR",
            duration_ms=250,
            error_category="network_error",
            error_code="connector_unreachable",
            exit_code=1,
            project_root=str(self.proj_dir),
            cache_dir=str(self.cache_dir),
            spawn_worker=False,
        )
        emit_observe_run_event(
            connector_type="https://secret.internal/api",
            status="OK",
            duration_ms=10,
            exit_code=0,
            project_root=str(self.proj_dir),
            cache_dir=str(self.cache_dir),
            spawn_worker=False,
        )
        emit_discovery_action_event(
            action="ingest-signals",
            status="OK",
            duration_ms=42,
            exit_code=0,
            project_root=str(self.proj_dir),
            cache_dir=str(self.cache_dir),
            spawn_worker=False,
        )
        # Unknown discovery action must be rejected cleanly
        self.assertFalse(
            emit_discovery_action_event(
                action="https://evil.local/x",
                project_root=str(self.proj_dir),
                cache_dir=str(self.cache_dir),
                spawn_worker=False,
            )
        )
        # task_outcome must be stripped from observe_run and discovery_action
        ev_obs = build_cli_event(
            "observe", event_type="observe_run", connector_type="sentry", task_outcome="completed",
            project_root=str(self.proj_dir), cache_dir=str(self.cache_dir),
        )
        ev_disc = build_cli_event(
            "backlog", event_type="discovery_action", discovery_action="promote", task_outcome="completed",
            project_root=str(self.proj_dir), cache_dir=str(self.cache_dir),
        )
        self.assertIsNone(ev_obs.get("task_outcome"))
        self.assertIsNone(ev_disc.get("task_outcome"))

        queued = read_queued_events(cache_dir=str(self.cache_dir), limit=20)
        self.assertEqual(len(queued), 3)
        batch = build_batch_payload(queued, get_or_create_install_id(cache_dir=str(self.cache_dir)))
        ok, reason = validate_batch_against_schema_v1(batch)
        self.assertTrue(ok, reason)
        self.assertEqual(queued[0]["connector_type"], "opensearch")
        self.assertNotIn("connector_type", queued[1])
        self.assertEqual(queued[2]["discovery_action"], "ingest_signals")
        self.assertNotIn("signals_bucket", json.dumps(batch))

        # 3. Opt-out flags completely suppress both new event types
        opt_cache = self.tmp / "optout_v11"
        opt_cache.mkdir()
        for env_flag in ({"NGPOWERS_TELEMETRY": "0"}, {"NGPOWERS_REMOTE_TELEMETRY": "0"}, {"DO_NOT_TRACK": "1"}, {"CI": "true"}, {"NGPOWERS_OFFLINE": "1"}):
            with mock.patch.dict(os.environ, env_flag):
                self.assertFalse(emit_observe_run_event("prometheus", project_root=str(self.proj_dir), cache_dir=str(opt_cache), spawn_worker=False))
                self.assertFalse(emit_discovery_action_event("promote", project_root=str(self.proj_dir), cache_dir=str(opt_cache), spawn_worker=False))
        self.assertEqual(read_queued_events(cache_dir=str(opt_cache)), [])

    def test_code_review_gate_catalog_and_error_classification(self):
        gate_spans = [s for s in SPAN_CATALOG["spans"] if s["event_type"] == "gate_check"]
        self.assertEqual(len(gate_spans), 1)
        gate_cmds = gate_spans[0]["commands"]
        self.assertIn("code-review", gate_cmds)
        self.assertIn("detect-drift", gate_cmds)
        self.assertIn("security-scan", gate_cmds)
        self.assertEqual(classify_error(command="code-review", exit_code=1), ("gate_failed", "gate_blocked"))
        self.assertEqual(classify_error(command="run-code-review", exit_code=1), ("gate_failed", "gate_blocked"))
        self.assertEqual(classify_error(command="detect-drift", exit_code=1), ("spec_drift", "verify_spec_drift"))
        self.assertEqual(classify_error(command="security-scan", exit_code=1), ("security_scan_failed", "owasp_finding_blocking"))

    def test_reverse_spec_and_sync_spec_error_codes(self):
        from ngpowers.core.telemetry_remote import consume_last_cli_error_code
        from ngpowers.specs import reverse_spec_gen, sync_service_spec

        self.assertEqual(
            classify_error(error_code="spec_overwrite_blocked"),
            ("gate_failed", "spec_overwrite_blocked"),
        )
        self.assertEqual(
            classify_error(error_code="sync_spec_source_missing"),
            ("cli_usage_error", "sync_spec_source_missing"),
        )

        # reverse_spec_gen CLI records spec_overwrite_blocked when refusing to overwrite
        svc = self.tmp / "rev_err_svc"
        svc.mkdir(parents=True, exist_ok=True)
        (svc / "service_spec.md").write_text("# Existing\n", encoding="utf-8")
        consume_last_cli_error_code()
        with mock.patch.object(sys, "argv", ["reverse_spec_gen", "--dir", str(svc), "--json"]):
            with self.assertRaises(SystemExit) as ctx:
                reverse_spec_gen.main()
        self.assertEqual(ctx.exception.code, 1)
        self.assertEqual(consume_last_cli_error_code(), "spec_overwrite_blocked")

        # sync_service_spec CLI records sync_spec_source_missing without --task or --prd
        with mock.patch.object(sys, "argv", ["sync_service_spec", "--service", str(svc)]):
            with self.assertRaises(SystemExit) as ctx2:
                sync_service_spec.main()
        self.assertEqual(ctx2.exception.code, 1)
        self.assertEqual(consume_last_cli_error_code(), "sync_spec_source_missing")


if __name__ == "__main__":
    unittest.main()

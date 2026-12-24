#!/usr/bin/env python3
"""
Unit tests for Task 6 (Knowledge Mesh content-hash deduplication & pragmatic PSLC):
1. Unchanged seed sync emits only 1 `knowledge_node_upserted` audit event and preserves `last_reviewed_at`.
2. Modifying a seeded node re-triggers upsert and emits a new audit event; seed entries without `node_id` derive stable IDs.
3. Lightweight `record_release_deployment` records into `deployments`, emits `release_deployment_recorded`, and feeds DORA metrics.
4. `run_pslc_doctor` detects dormant PSLC in `e2e` projects with >= 5 tasks and clears when deployment activity exists.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ngpowers.ops import knowledge_mesh
from ngpowers.ops import metrics_exporter
from ngpowers.core import policy_engine
from ngpowers.ops import pslc_bridge
from ngpowers.ops import pslc_onboard
from ngpowers.core import state_db


def _read_audit_events(project_root: Path) -> list[dict]:
    log_p = project_root / ".ngpowers" / "audit.jsonl"
    if not log_p.is_file():
        return []
    events = []
    for ln in log_p.read_text(encoding="utf-8").splitlines():
        ln = ln.strip()
        if ln:
            events.append(json.loads(ln))
    return events


class TestKnowledgeDedupAndPragmaticPslc(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_t6_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_sync_seed_file_content_hash_eliminates_audit_spam_and_preserves_review_ts(self):
        proj = self.tmp / "km_proj"
        (proj / ".ngpowers" / "knowledge").mkdir(parents=True, exist_ok=True)
        seed_path = proj / ".ngpowers" / "knowledge" / "seed.yml"
        seed = {
            "nodes": [
                {
                    "node_id": "KM-OPS-01",
                    "node_type": "ops_guide",
                    "service_id": "orders",
                    "title": "PostgreSQL Connection Pool Cap",
                    "summary": "Keep max_conns <= 50 per replica.",
                    "tags": ["postgres", "pool"],
                    "review_sla_days": 30,
                }
            ]
        }
        seed_path.write_text(yaml.safe_dump(seed, sort_keys=False), encoding="utf-8")
        db_path = str(proj / ".ngpowers" / "state.db")

        # 1st sync -> inserts node & emits 1 event
        s1 = knowledge_mesh.sync_seed_file(str(seed_path), project_root=str(proj), db_path=db_path)
        self.assertEqual(s1["synced_count"], 1)
        self.assertEqual(s1["changed_count"], 1)
        self.assertEqual(s1["unchanged_count"], 0)

        # Backdate last_reviewed_at to verify unchanged syncs do NOT overwrite review timestamp
        db = state_db.StateDB(db_path)
        db.run_query(
            "UPDATE knowledge_mesh_nodes SET last_reviewed_at = '2020-01-01 00:00:00' WHERE node_id = 'KM-OPS-01';",
            commit=True,
        )

        # 2nd and 3rd syncs on identical seed -> ZERO extra audit events, review timestamp intact
        s2 = knowledge_mesh.sync_seed_file(str(seed_path), project_root=str(proj), db_path=db_path)
        s3 = knowledge_mesh.sync_seed_file(str(seed_path), project_root=str(proj), db_path=db_path)
        self.assertEqual(s2["changed_count"], 0)
        self.assertEqual(s2["unchanged_count"], 1)
        self.assertEqual(s3["changed_count"], 0)
        self.assertEqual(s3["unchanged_count"], 1)

        events_before = [e for e in _read_audit_events(proj) if e.get("event_type") == "knowledge_node_upserted"]
        self.assertEqual(len(events_before), 1, f"Expected 1 audit event, got {len(events_before)}")
        ts_row = db.run_query("SELECT last_reviewed_at FROM knowledge_mesh_nodes WHERE node_id = 'KM-OPS-01';", fetch_all=False)
        self.assertEqual(ts_row[0], "2020-01-01 00:00:00")

        # Actual content edit -> emits 2nd audit event
        seed["nodes"][0]["summary"] = "Keep max_conns <= 40 per replica."
        seed_path.write_text(yaml.safe_dump(seed, sort_keys=False), encoding="utf-8")
        s4 = knowledge_mesh.sync_seed_file(str(seed_path), project_root=str(proj), db_path=db_path)
        self.assertEqual(s4["changed_count"], 1)
        events_after = [e for e in _read_audit_events(proj) if e.get("event_type") == "knowledge_node_upserted"]
        self.assertEqual(len(events_after), 2)
        chain = policy_engine.verify_audit_chain(project_root=str(proj))
        self.assertTrue(chain["valid"])

    def test_sync_seed_file_derives_deterministic_id_when_omitted(self):
        proj = self.tmp / "km_noid"
        (proj / ".ngpowers" / "knowledge").mkdir(parents=True, exist_ok=True)
        seed_path = proj / ".ngpowers" / "knowledge" / "seed.yml"
        seed_path.write_text(
            yaml.safe_dump({"nodes": [{"title": "Redis Eviction Rule", "service_id": "cache", "summary": "allkeys-lru"}]}, sort_keys=False),
            encoding="utf-8",
        )
        db_path = str(proj / ".ngpowers" / "state.db")

        for _ in range(3):
            knowledge_mesh.sync_seed_file(str(seed_path), project_root=str(proj), db_path=db_path)

        db = state_db.StateDB(db_path)
        cnt = db.run_query("SELECT COUNT(*) FROM knowledge_mesh_nodes;", fetch_all=False)[0]
        self.assertEqual(cnt, 1)
        events = [e for e in _read_audit_events(proj) if e.get("event_type") == "knowledge_node_upserted"]
        self.assertEqual(len(events), 1)

    def test_record_release_deployment_and_dormant_pslc_doctor(self):
        proj = self.tmp / "pslc_prag"
        (proj / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (proj / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\n"
            "project:\n  name: prag-app\n  type: monorepo\n  primary_language: python\n"
            "profile:\n  lifecycle_scope: e2e\n",
            encoding="utf-8",
        )
        (proj / ".ngpowers" / "profile.yml").write_text("lifecycle_scope: e2e\norg_mode: solo\n", encoding="utf-8")
        db_path = str(proj / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_path)
        for i in range(1, 6):
            db.init_task(f"TASK-{i}", f"feat/TASK-{i}", track="lite")

        doc_before = pslc_onboard.check_pslc_completeness(project_root=str(proj), db_path=db_path)
        self.assertTrue(doc_before["dormant_pslc"])
        self.assertIn("PSLC_DORMANT_IN_E2E", {g["code"] for g in doc_before["gaps"]})
        self.assertEqual(doc_before["metrics"]["tasks_count"], 5)

        # CLI `record-deploy` records release deployment cleanly
        cp = subprocess.run(
            [
                sys.executable,
                "-m", "ngpowers.ops.pslc_bridge",
                "record-deploy",
                "--service", "api",
                "--task", "TASK-5",
                "--env", "prod",
                "--status", "succeeded",
                "--commit", "abc1234",
                "--project-root", str(proj),
                "--json",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
        )
        self.assertEqual(cp.returncode, 0, cp.stderr + cp.stdout)
        rec = json.loads(cp.stdout)
        self.assertEqual(rec["status"], "recorded")
        self.assertEqual(rec["commit_sha"], "abc1234")

        m = metrics_exporter.compute_metrics(project_root=str(proj), db_path=db_path)
        self.assertEqual(m["dora"]["total_deployments"], 1)

        doc_after = pslc_onboard.check_pslc_completeness(project_root=str(proj), db_path=db_path)
        self.assertFalse(doc_after["dormant_pslc"])
        self.assertNotIn("PSLC_DORMANT_IN_E2E", {g["code"] for g in doc_after["gaps"]})


class TestKnowledgeAndBridgeHardening(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_km_hard_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run_cli(self, module: str, args: list[str], cwd: Path) -> subprocess.CompletedProcess:
        env = {**os.environ, "PYTHONPATH": str(ROOT)}
        return subprocess.run(
            [sys.executable, "-m", module, *args],
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
        )

    def test_emit_feedback_preserves_open_incident_and_root_cause(self):
        proj = self.tmp / "inc_preserve"
        (proj / ".ngpowers").mkdir(parents=True, exist_ok=True)
        db_path = str(proj / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_path)
        db.run_query(
            "INSERT INTO incidents (incident_id, service_id, severity, title, root_cause, status) "
            "VALUES ('INC-OPEN-1', 'orders-api', 'sev1', 'Pool exhausted', 'Original root cause', 'open');",
            commit=True,
        )

        # Empty root_cause must preserve status='open', resolved_at=None, and existing root_cause
        pslc_bridge.emit_ops_feedback(
            incident_id="INC-OPEN-1",
            service_id="orders-api",
            category="reliability_risk",
            summary="Burst failure",
            root_cause="",
            project_root=str(proj),
            db_path=db_path,
        )
        row = db.run_query(
            "SELECT status, resolved_at, root_cause FROM incidents WHERE incident_id = 'INC-OPEN-1';",
            fetch_all=False,
        )
        self.assertEqual(row[0], "open")
        self.assertIsNone(row[1])
        self.assertEqual(row[2], "Original root cause")

        # Non-empty root_cause updates root_cause without flipping status
        pslc_bridge.emit_ops_feedback(
            incident_id="INC-OPEN-1",
            service_id="orders-api",
            category="reliability_risk",
            summary="Burst failure",
            root_cause="Updated root cause",
            project_root=str(proj),
            db_path=db_path,
        )
        row2 = db.run_query(
            "SELECT status, resolved_at, root_cause FROM incidents WHERE incident_id = 'INC-OPEN-1';",
            fetch_all=False,
        )
        self.assertEqual(row2[0], "open")
        self.assertIsNone(row2[1])
        self.assertEqual(row2[2], "Updated root cause")

    def test_bridge_cli_required_args_and_feedback_flags(self):
        proj = self.tmp / "bridge_cli"
        (proj / ".ngpowers").mkdir(parents=True, exist_ok=True)
        db_path = str(proj / ".ngpowers" / "state.db")

        for bad_args in (
            ["publish-readiness", "--service", "orders-api"],
            ["publish-readiness", "--task", "TASK-1"],
            ["emit-feedback", "--service", "orders-api"],
            ["emit-feedback", "--incident", "INC-9"],
            ["record-deploy"],
        ):
            cp = self._run_cli("ngpowers.ops.pslc_bridge", bad_args, proj)
            self.assertEqual(cp.returncode, 2, f"Expected exit 2 for {bad_args}, got {cp.returncode}: {cp.stderr}")

        ok = self._run_cli(
            "ngpowers.ops.pslc_bridge",
            [
                "emit-feedback",
                "--incident", "INC-CLI-21",
                "--service", "orders-api",
                "--root-cause", "Missing pool limit",
                "--sla-days", "21",
                "--summary", "Pool timeout",
                "--project-root", str(proj),
            ],
            proj,
        )
        self.assertEqual(ok.returncode, 0, ok.stderr + ok.stdout)
        payload = json.loads(ok.stdout)
        self.assertEqual(payload["root_cause"], "Missing pool limit")
        self.assertEqual(payload["review_sla_days"], 21)

        db = state_db.StateDB(db_path)
        km_row = db.run_query(
            "SELECT review_sla_days, summary FROM knowledge_mesh_nodes WHERE node_id = ?;",
            (payload["knowledge_mesh_node"],),
            fetch_all=False,
        )
        self.assertEqual(km_row[0], 21)
        self.assertEqual(km_row[1], "Missing pool limit")

    def test_ingest_exchange_idempotent_archive_and_fail_closed(self):
        proj = self.tmp / "ingest_proj"
        ex_dir = proj / ".ngpowers" / "exchange"
        ex_dir.mkdir(parents=True, exist_ok=True)
        (proj / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\nprofile:\n  lifecycle_scope: e2e\n  bridge_transport: file_exchange\n",
            encoding="utf-8",
        )
        db_path = str(proj / ".ngpowers" / "state.db")

        readiness = {
            "contract": "OpsReadinessPackage",
            "passport_id": "CP-TASK-77-AAAAAA",
            "task_id": "TASK-77",
            "service_id": "orders-api",
            "owner": "platform",
            "commit_sha": "deadbeef",
        }
        feedback = {
            "contract": "OpsFeedbackEvent",
            "event_id": "FB-7777AAAA",
            "incident_id": "INC-77",
            "service_id": "orders-api",
            "category": "reliability_risk",
            "summary": "Cache miss storm",
            "root_cause": "TTL jitter missing",
            "review_sla_days": 20,
        }
        (ex_dir / "ops_readiness_TASK-77.json").write_text(json.dumps(readiness), encoding="utf-8")
        (ex_dir / "ops_feedback_FB-7777AAAA.json").write_text(json.dumps(feedback), encoding="utf-8")

        r1 = pslc_bridge.ingest_exchange_packages(project_root=str(proj), db_path=db_path)
        self.assertEqual(r1["status"], "ok")
        self.assertEqual(r1["count"], 2)
        self.assertEqual(r1["skipped_duplicates"], [])

        r2 = pslc_bridge.ingest_exchange_packages(project_root=str(proj), db_path=db_path, archive_consumed=True)
        self.assertEqual(r2["status"], "ok")
        self.assertEqual(r2["count"], 0)
        self.assertEqual(len(r2["skipped_duplicates"]), 2)
        self.assertEqual(len(r2["archived_files"]), 2)
        self.assertTrue((ex_dir / "consumed" / "ops_readiness_TASK-77.json").is_file())
        self.assertTrue((ex_dir / "consumed" / "ops_feedback_FB-7777AAAA.json").is_file())

        db = state_db.StateDB(db_path)
        self.assertEqual(db.run_query("SELECT COUNT(*) FROM change_passports;", fetch_all=False)[0], 1)
        self.assertEqual(db.run_query("SELECT COUNT(*) FROM ops_feedback_events;", fetch_all=False)[0], 1)
        inc_rc = db.run_query("SELECT root_cause FROM incidents WHERE incident_id = 'INC-77';", fetch_all=False)[0]
        km_sla = db.run_query("SELECT review_sla_days FROM knowledge_mesh_nodes WHERE node_id = 'KM-INC-77';", fetch_all=False)[0]
        self.assertEqual(inc_rc, "TTL jitter missing")
        self.assertEqual(km_sla, 20)

        # Malformed JSON must fail closed (status='error', exit 1)
        (ex_dir / "broken.json").write_text("{not valid json", encoding="utf-8")
        cp = self._run_cli("ngpowers.ops.pslc_bridge", ["ingest", "--project-root", str(proj)], proj)
        self.assertEqual(cp.returncode, 1)
        bad_res = json.loads(cp.stdout)
        self.assertEqual(bad_res["status"], "error")
        self.assertEqual(len(bad_res["errors"]), 1)

    def test_pslc_onboard_rejects_apply_and_dry_run_together(self):
        proj = self.tmp / "onboard_mutex"
        (proj / ".ngpowers").mkdir(parents=True, exist_ok=True)
        cp = self._run_cli("ngpowers.ops.pslc_onboard", ["seed-knowledge", "--apply", "--dry-run", "--dir", str(proj)], proj)
        self.assertEqual(cp.returncode, 2)
        self.assertIn("mutually exclusive", cp.stderr)

    def test_knowledge_mesh_hardening_sync_query_lineage_and_sla(self):
        proj = self.tmp / "km_hard"
        km_dir = proj / ".ngpowers" / "knowledge"
        km_dir.mkdir(parents=True, exist_ok=True)
        db_path = str(proj / ".ngpowers" / "state.db")

        # Default SLA in sync_seed_file matches add_node (30 days)
        (km_dir / "valid.yml").write_text(
            yaml.safe_dump({"nodes": [{"node_id": "KM-SLA-30", "title": "Default SLA check", "service_id": "orders-api"}]}),
            encoding="utf-8",
        )
        ok_sync = knowledge_mesh.sync_seed_file(project_root=str(proj), db_path=db_path)
        self.assertEqual(ok_sync["status"], "synced")
        self.assertEqual(ok_sync["errors"], [])
        db = state_db.StateDB(db_path)
        self.assertEqual(
            db.run_query("SELECT review_sla_days FROM knowledge_mesh_nodes WHERE node_id = 'KM-SLA-30';", fetch_all=False)[0],
            30,
        )

        # Corrupt YAML fails closed via sync_seed_file & CLI exit 1
        (km_dir / "corrupt.yml").write_text("nodes: [\n  - bad: : yaml\n", encoding="utf-8")
        cp_bad = self._run_cli("ngpowers.ops.knowledge_mesh", ["sync", "--project-root", str(proj)], proj)
        self.assertEqual(cp_bad.returncode, 1)
        bad_sync = json.loads(cp_bad.stdout)
        self.assertEqual(bad_sync["status"], "error")
        self.assertEqual(len(bad_sync["errors"]), 1)

        # query_nodes tolerates corrupt tags_json / lineage_json
        db.run_query(
            "UPDATE knowledge_mesh_nodes SET tags_json = '{bad', lineage_json = '[bad' WHERE node_id = 'KM-SLA-30';",
            commit=True,
        )
        q_res = knowledge_mesh.query_nodes(service_id="orders-api", query="default sla", project_root=str(proj), db_path=db_path)
        self.assertEqual(q_res["count"], 1)
        self.assertEqual(q_res["nodes"][0]["tags"], [])
        self.assertEqual(q_res["nodes"][0]["lineage"], {})

        # CLI knowledge add --lineage validation & preservation across update
        bad_lin = self._run_cli(
            "ngpowers.ops.knowledge_mesh",
            ["add", "--id", "KM-LIN-1", "--title", "Lineage Node", "--lineage", "not-json", "--project-root", str(proj)],
            proj,
        )
        self.assertEqual(bad_lin.returncode, 2)

        ok_lin = self._run_cli(
            "ngpowers.ops.knowledge_mesh",
            [
                "add", "--id", "KM-LIN-1", "--service", "orders-api", "--title", "Lineage Node",
                "--lineage", '{"incident_id":"INC-7","suspected_passport":"CP-7"}',
                "--project-root", str(proj),
            ],
            proj,
        )
        self.assertEqual(ok_lin.returncode, 0, ok_lin.stderr + ok_lin.stdout)

        upd_no_lin = self._run_cli(
            "ngpowers.ops.knowledge_mesh",
            ["add", "--id", "KM-LIN-1", "--service", "orders-api", "--title", "Lineage Node v2", "--project-root", str(proj)],
            proj,
        )
        self.assertEqual(upd_no_lin.returncode, 0, upd_no_lin.stderr + upd_no_lin.stdout)

        db.run_query(
            "INSERT INTO problems (problem_id, service_id, title, status, recurrence_count) "
            "VALUES ('PRB-7', 'orders-api', 'Repeated timeouts', 'open', 3);",
            commit=True,
        )
        db.run_query(
            "INSERT INTO incidents (incident_id, service_id, severity, title, problem_id, status) "
            "VALUES ('INC-7', 'orders-api', 'sev1', 'Timeout', 'PRB-7', 'closed');",
            commit=True,
        )
        db.run_query(
            "INSERT INTO change_passports (passport_id, task_id, service_id, commit_sha, delta_spec_path) "
            "VALUES ('CP-7', 'TASK-7', 'orders-api', 'cafebabe', 'docs/active/TASK-7/d.md');",
            commit=True,
        )
        db.run_query(
            "INSERT INTO ops_feedback_events (event_id, incident_id, service_id, category, generated_delta_path, scenario_id, summary, status) "
            "VALUES ('FB-7', 'INC-7', 'orders-api', 'reliability_risk', 'docs/active/OPS-INC-7/ops_inc-7.delta.md', 'SCN-OPS-INC-7', 'Timeout', 'open');",
            commit=True,
        )
        lin = knowledge_mesh.get_lineage("KM-LIN-1", project_root=str(proj), db_path=db_path)
        self.assertEqual(lin["status"], "ok")
        self.assertEqual(lin["incident"]["incident_id"], "INC-7")
        self.assertEqual(lin["problem"]["problem_id"], "PRB-7")
        self.assertEqual(lin["change_passport"]["passport_id"], "CP-7")
        self.assertEqual(lin["ops_feedback"]["event_id"], "FB-7")
        self.assertEqual(lin["scenario_id"], "SCN-OPS-INC-7")
        self.assertEqual(lin["delta_spec"], "docs/active/OPS-INC-7/ops_inc-7.delta.md")

    def test_telemetry_classify_error_for_knowledge_bridge_pslc(self):
        from ngpowers.core.telemetry_remote import classify_error

        for cmd in ("knowledge", "bridge", "pslc-bridge"):
            self.assertEqual(classify_error(command=cmd, exit_code=1), ("validation_error", "validation_failed"))
        for cmd in ("pslc", "pslc-onboard", "pslc-doctor"):
            self.assertEqual(classify_error(command=cmd, exit_code=1), ("gate_failed", "gate_blocked"))

    def test_emit_feedback_rejects_traversal_and_ingest_dedups_idless_packages(self):
        proj = self.tmp / "bridge_sec_idless"
        ex_dir = proj / ".ngpowers" / "exchange"
        ex_dir.mkdir(parents=True, exist_ok=True)
        db_path = str(proj / ".ngpowers" / "state.db")

        with self.assertRaises(ValueError):
            pslc_bridge.emit_ops_feedback(
                incident_id="../INC-BAD",
                service_id="orders-api",
                project_root=str(proj),
                db_path=db_path,
            )
        with self.assertRaises(ValueError):
            pslc_bridge.emit_ops_feedback(
                incident_id="INC-1",
                service_id="../evil",
                project_root=str(proj),
                db_path=db_path,
            )

        # Third-party JSON without passport_id / event_id remains idempotent across repeat ingest
        readiness_no_id = {
            "contract": "OpsReadinessPackage",
            "task_id": "TASK-NOID",
            "service_id": "orders-api",
            "owner": "platform",
            "commit_sha": "1112223",
        }
        feedback_no_id = {
            "contract": "OpsFeedbackEvent",
            "incident_id": "INC-NOID",
            "service_id": "orders-api",
            "category": "reliability_risk",
            "summary": "Timeout spike",
        }
        (ex_dir / "readiness_noid.json").write_text(json.dumps(readiness_no_id), encoding="utf-8")
        (ex_dir / "feedback_noid.json").write_text(json.dumps(feedback_no_id), encoding="utf-8")

        r1 = pslc_bridge.ingest_exchange_packages(project_root=str(proj), db_path=db_path)
        self.assertEqual(r1["status"], "ok")
        self.assertEqual(r1["count"], 2)

        r2 = pslc_bridge.ingest_exchange_packages(project_root=str(proj), db_path=db_path)
        self.assertEqual(r2["status"], "ok")
        self.assertEqual(r2["count"], 0)
        self.assertEqual(len(r2["skipped_duplicates"]), 2)

        db = state_db.StateDB(db_path)
        self.assertEqual(db.run_query("SELECT COUNT(*) FROM change_passports;", fetch_all=False)[0], 1)
        self.assertEqual(db.run_query("SELECT COUNT(*) FROM ops_feedback_events;", fetch_all=False)[0], 1)

        # Traversal payload inside exchange JSON is caught in errors (fail-closed)
        bad_fb = {
            "contract": "OpsFeedbackEvent",
            "incident_id": "INC-TRAV",
            "service_id": "../escape",
            "summary": "bad",
        }
        (ex_dir / "traversal.json").write_text(json.dumps(bad_fb), encoding="utf-8")
        r3 = pslc_bridge.ingest_exchange_packages(project_root=str(proj), db_path=db_path)
        self.assertEqual(r3["status"], "error")
        self.assertTrue(any(e["file"] == "traversal.json" for e in r3["errors"]))

    def test_seed_deterministic_knowledge_uses_default_sla(self):
        proj = self.tmp / "seed_sla_30"
        rb_dir = proj / ".ngpowers" / "runbooks" / "custom"
        svc_dir = proj / ".ngpowers" / "services"
        rb_dir.mkdir(parents=True, exist_ok=True)
        svc_dir.mkdir(parents=True, exist_ok=True)
        (rb_dir / "orders-restart.yml").write_text(
            yaml.safe_dump({"runbook_id": "orders-restart", "service": "orders-api", "description": "Restart"}),
            encoding="utf-8",
        )
        (svc_dir / "orders-api.yml").write_text(
            yaml.safe_dump({"service_id": "orders-api", "tier": "tier1_high", "protected_processes": ["postgres"]}),
            encoding="utf-8",
        )
        (proj / "DEPLOYMENT.md").write_text(
            "# Deploy\nStandard production deployment and rollback instructions for orders-api.\n",
            encoding="utf-8",
        )
        db_path = str(proj / ".ngpowers" / "state.db")

        res = pslc_onboard.seed_deterministic_knowledge(project_root=str(proj), db_path=db_path)
        self.assertGreaterEqual(res["total_seed_nodes"], 3)
        db = state_db.StateDB(db_path)
        rows = db.run_query("SELECT review_sla_days FROM knowledge_mesh_nodes;", fetch_all=True) or []
        self.assertTrue(rows)
        for (sla_val,) in rows:
            self.assertEqual(sla_val, knowledge_mesh.DEFAULT_REVIEW_SLA_DAYS)


if __name__ == "__main__":
    unittest.main()

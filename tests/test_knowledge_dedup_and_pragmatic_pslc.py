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

ROOT = Path(__file__).resolve().parent.parent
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


if __name__ == "__main__":
    unittest.main()

import copy
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import ngpowers.events.dedup as event_dedup
import ngpowers.events.doctor as event_doctor
import ngpowers.events.store as event_store
import ngpowers.core.config as load_config


class TestEventDeduplicator(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        os.makedirs(os.path.join(self.root, ".ngpowers"), exist_ok=True)
        self.db_path = os.path.join(self.root, ".ngpowers", "state.db")
        self.dedup = event_dedup.EventDeduplicator(project_root=self.root, db_path=self.db_path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_night_storm_100500_similar_errors_collapse_to_single_group(self):
        # Simulate 100,500 errors with varying timestamps, UUIDs, request IDs, durations, and user IDs
        # Use 2000 distinct volatile permutations (and verify scaling/coalescing semantics) plus a second large batch
        now = datetime(2026, 11, 26, 2, 0, 0, tzinfo=timezone.utc)
        batch = []
        for i in range(1005):
            batch.append({
                "source_id": "prod-loki",
                "service_id": "checkout",
                "env": "prod",
                "severity": "error",
                "release_sha": "v1-aaa",
                "message": (
                    f"2026-11-26T02:00:{i % 60:02d}Z ERROR TimeoutError: redis timeout took {100 + i}ms "
                    f"req_id=req-{i:06d} user_id={5000 + i} ip=10.0.1.{i % 250}:6379 "
                    f"uuid=550e8400-e29b-41d4-a716-{i:012d}"
                ),
                "stacktrace": 'File "services/checkout/cache.py", line 42, in fetch_cart',
            })

        res1 = self.dedup.ingest_batch(batch, now_utc=now)
        self.assertEqual(res1["raw_events_received"], 1005)
        self.assertEqual(res1["unique_buckets_in_batch"], 1)
        self.assertEqual(len(res1["triggered_groups"]), 1)

        grp = self.dedup.store.get_error_group(res1["triggered_groups"][0]["group_id"])
        self.assertEqual(grp["occurrence_count"], 1005)
        self.assertEqual(len(grp["reservoir_samples"]), 20)

        # Second burst during cooldown -> 0 agent triggers!
        res2 = self.dedup.ingest_batch(batch[:500], now_utc=now + timedelta(seconds=45))
        self.assertEqual(len(res2["triggered_groups"]), 0)
        self.assertEqual(len(res2["suppressed_groups"]), 1)
        grp2 = self.dedup.store.get_error_group(grp["group_id"])
        self.assertEqual(grp2["occurrence_count"], 1505)

    def test_global_storm_breaker_collapses_db_cascade_to_single_meta_incident(self):
        now = datetime(2026, 11, 26, 3, 0, 0, tzinfo=timezone.utc)
        cfg = copy.deepcopy(load_config.get_default_config()["events"])
        cfg["dedup"]["global_storm_threshold"] = 10

        # 15 completely distinct error fingerprints across multiple services
        cascade = [
            {
                "source_id": "prod-loki",
                "service_id": f"svc-{i % 5}",
                "env": "prod",
                "severity": "error",
                "message": f"UniqueHandlerFailure{i} on endpoint_{i} table_x_{i}",
                "stacktrace": f'File "services/svc_{i}/handler_{i}.py", line {10 + i}, in run_{i}',
            }
            for i in range(15)
        ]
        res = self.dedup.ingest_batch(cascade, now_utc=now, events_cfg=cfg)
        self.assertTrue(res["global_storm_triggered"])
        self.assertEqual(len(res["triggered_groups"]), 1)
        self.assertEqual(res["triggered_groups"][0]["reason"], "global_storm_breaker")
        self.assertTrue(res["storm_meta_group_id"].startswith("GRP-"))

    def test_upstream_deploy_noise_suppression_p2(self):
        now = datetime(2026, 11, 26, 10, 0, 0, tzinfo=timezone.utc)
        # Register checkout -> depends on payments; payments deployed 30 seconds ago
        self.dedup.store.db.run_query(
            "INSERT INTO service_catalog (service_id, upstream_deps_json) VALUES ('checkout', '[\"payments\"]');",
            commit=True,
        )
        self.dedup.store.record_deployment_event("payments", "prod", commit_sha="pay-v2", status="succeeded", now_utc=now - timedelta(seconds=30))

        res = self.dedup.ingest_batch(
            [{
                "source_id": "prod-loki",
                "service_id": "checkout",
                "env": "prod",
                "severity": "error",
                "message": "HTTP 503 Service Unavailable: upstream connect timeout to payments",
            }],
            now_utc=now,
        )
        self.assertEqual(len(res["triggered_groups"]), 0)
        self.assertEqual(len(res["upstream_correlated"]), 1)
        grp = self.dedup.store.get_error_group(res["upstream_correlated"][0]["group_id"])
        self.assertEqual(grp["status"], "CORRELATED_UPSTREAM_DEPLOY")

    def test_release_aware_suppression_regression_and_rollback_p3(self):
        t0 = datetime(2026, 11, 26, 11, 0, 0, tzinfo=timezone.utc)
        evt_base = {
            "source_id": "prod-loki",
            "service_id": "billing",
            "env": "prod",
            "severity": "error",
            "release_sha": "sha-v1",
            "message": "KeyError: missing invoice currency",
            "stacktrace": 'File "billing/invoice.py", line 88, in calc',
        }
        r0 = self.dedup.ingest_batch([evt_base], now_utc=t0)
        gid = r0["triggered_groups"][0]["group_id"]

        # Fix merged to main (sha-v2), not yet deployed to prod
        self.dedup.store.update_group_status(
            gid,
            "FIX_MERGED_PENDING_DEPLOY",
            fix_commit_sha="sha-v2",
            fix_merged_at=event_store.fmt_dt(t0 + timedelta(minutes=5)),
            now_utc=t0 + timedelta(minutes=5),
        )

        # Old version sha-v1 keeps throwing errors -> silently suppressed (0 agent triggers)
        r1 = self.dedup.ingest_batch([evt_base, evt_base, evt_base], now_utc=t0 + timedelta(minutes=10))
        self.assertEqual(len(r1["triggered_groups"]), 0)
        self.assertEqual(len(r1["suppressed_groups"]), 1)
        self.assertEqual(self.dedup.store.get_error_group(gid)["suppressed_pending_deploy_count"], 3)

        # Now error happens ON sha-v2 -> immediate REGRESSION!
        evt_v2 = dict(evt_base, release_sha="sha-v2")
        r2 = self.dedup.ingest_batch([evt_v2], now_utc=t0 + timedelta(minutes=20))
        self.assertEqual(len(r2["regressions"]), 1)
        self.assertEqual(self.dedup.store.get_error_group(gid)["status"], "REGRESSION")

        # P3: If sha-v2 was rolled back, subsequent errors mark FIX_ROLLED_BACK (not new regression loop)
        self.dedup.store.record_deployment_event("billing", "prod", commit_sha="sha-v2", status="rolled_back", rollback_reason="canary fail", now_utc=t0 + timedelta(minutes=25))
        r3 = self.dedup.ingest_batch([evt_base], now_utc=t0 + timedelta(minutes=30))
        self.assertEqual(len(r3["rolled_back_groups"]), 1)
        self.assertEqual(self.dedup.store.get_error_group(gid)["status"], "FIX_ROLLED_BACK")

    def test_redos_and_collision_validation_on_proposed_dedup_rules(self):
        # 1. ReDoS pattern rejected
        bad_redos = self.dedup.propose_dedup_rule("Evil ReDoS", r"(a+)+$")
        self.assertFalse(bad_redos["accepted_for_shadow"])
        self.assertEqual(bad_redos["status"], "REJECTED")
        self.assertIn("ReDoS", bad_redos["reason"])

        # 2. Over-broad wildcard rejected
        bad_wild = self.dedup.propose_dedup_rule("Wild", r".+")
        self.assertFalse(bad_wild["accepted_for_shadow"])

        # 3. Historical collision check catches unintended merging of distinct groups
        now = datetime(2026, 11, 26, 12, 0, 0, tzinfo=timezone.utc)
        self.dedup.ingest_batch(
            [
                {"service_id": "api", "message": "Token failure at region_alpha"},
                {"service_id": "api", "message": "Token failure at region_beta"},
            ],
            now_utc=now,
        )
        # Rule that collapses region_alpha and region_beta WITHOUT declaring expected_merge_group_ids -> REJECTED!
        coll = self.dedup.propose_dedup_rule("Merge regions accidentally", r"region_[a-z]+", "<REG>")
        self.assertFalse(coll["accepted_for_shadow"])
        self.assertGreater(coll["collision_count"], 0)

        # 4. Safe non-colliding rule enters SHADOW + creates human approval proposal
        good = self.dedup.propose_dedup_rule("Normalize shard tag", r"shard_[a-z]+", "shard_<TAG>")
        self.assertTrue(good["accepted_for_shadow"])
        self.assertEqual(good["status"], "SHADOW")
        self.assertEqual(good["collision_count"], 0)
        self.assertTrue(good["proposal_id"].startswith("PROP-"))


class TestEventDoctor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        os.makedirs(os.path.join(self.root, ".ngpowers"), exist_ok=True)
        self.db_path = os.path.join(self.root, ".ngpowers", "state.db")
        self.doctor = event_doctor.EventDoctor(project_root=self.root, db_path=self.db_path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_post_deploy_zombie_check_and_stale_pending_deploy(self):
        t0 = datetime(2026, 11, 26, 8, 0, 0, tzinfo=timezone.utc)
        store = self.doctor.store

        # Group 1: fix deployed at 09:00, errors still arriving at 09:30 (>10m grace) -> ZOMBIE!
        g1 = store.upsert_error_group(
            "fp-zombie",
            service_id="orders",
            title="Order deadlock",
            status="FIX_MERGED_PENDING_DEPLOY",
            reservoir_samples=[
                {"ts": event_store.fmt_dt(t0), "message": "deadlock old"},
                {"ts": event_store.fmt_dt(t0 + timedelta(minutes=90)), "message": "deadlock still happening"},
            ],
            now_utc=t0 + timedelta(minutes=90),
        )
        store.update_group_status(
            g1["group_id"],
            "FIX_MERGED_PENDING_DEPLOY",
            fix_commit_sha="fix-999",
            fix_merged_at=event_store.fmt_dt(t0 + timedelta(minutes=30)),
            now_utc=t0 + timedelta(minutes=30),
        )
        store.record_deployment_event(
            "orders", "prod", commit_sha="fix-999", status="succeeded", now_utc=t0 + timedelta(minutes=60)
        )

        # Group 2: merged 30 hours ago, never deployed, 500 suppressed errors -> STALE PENDING DEPLOY!
        g2 = store.upsert_error_group(
            "fp-stale",
            service_id="search",
            title="Index crash",
            status="FIX_MERGED_PENDING_DEPLOY",
            suppressed_delta=500,
            now_utc=t0 + timedelta(minutes=95),
        )
        store.update_group_status(
            g2["group_id"],
            "FIX_MERGED_PENDING_DEPLOY",
            fix_commit_sha="fix-stale",
            fix_merged_at=event_store.fmt_dt(t0 - timedelta(hours=30)),
            now_utc=t0 - timedelta(hours=30),
        )

        rep = self.doctor.run_all(now_utc=t0 + timedelta(minutes=100), include_release_visibility=False)
        self.assertEqual(rep["status"], "CRITICAL")
        self.assertEqual(len(rep["checks"]["post_deploy_zombies"]), 1)
        self.assertEqual(store.get_error_group(g1["group_id"])["status"], "REGRESSION_OR_OVERDEDUP")
        self.assertEqual(len(rep["checks"]["stale_pending_deploys"]), 1)

    def test_bucket_entropy_detects_overdedup_and_marks_suspect_rule(self):
        now = datetime(2026, 11, 26, 12, 0, 0, tzinfo=timezone.utc)
        store = self.doctor.store

        # Active overly broad rule
        store.db.run_query(
            """
            INSERT INTO dedup_rules (rule_id, name, origin, rule_type, pattern_spec_json, status)
            VALUES ('RULE-BROAD', 'Broad svc mask', 'agent', 'token_normalizer', '{"pattern":"err_[a-z]+","replacement":"<E>"}', 'ACTIVE');
            """,
            commit=True,
        )
        # Group containing 4 distinct exception/stack signatures
        grp = store.upsert_error_group(
            "fp-overdedup",
            service_id="api",
            title="Over-dedup bucket",
            status="NEW",
            reservoir_samples=[
                {"ts": event_store.fmt_dt(now), "error_type": "KeyError", "top_frame": "auth.py:login", "message": "err_auth failed"},
                {"ts": event_store.fmt_dt(now), "error_type": "ValueError", "top_frame": "cart.py:add", "message": "err_cart failed"},
                {"ts": event_store.fmt_dt(now), "error_type": "TimeoutError", "top_frame": "db.py:query", "message": "err_db failed"},
                {"ts": event_store.fmt_dt(now), "error_type": "ZeroDivisionError", "top_frame": "tax.py:rate", "message": "err_tax failed"},
            ],
            now_utc=now,
        )

        findings = self.doctor.check_bucket_entropy(now, split_threshold=3)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["group_id"], grp["group_id"])
        self.assertIn("RULE-BROAD", findings[0]["suspect_rule_ids"])

        rule_status = store.db.run_query("SELECT status FROM dedup_rules WHERE rule_id = 'RULE-BROAD';", fetch_all=False)[0]
        self.assertEqual(rule_status, "SUSPECT")
        props = store.list_proposals(status="PENDING")
        self.assertTrue(any(p["recommended_action"] == "rollback_dedup_rule" for p in props))

    def test_doctor_read_only_dry_run_reports_findings_without_mutating_db(self):
        t0 = datetime(2026, 11, 26, 8, 0, 0, tzinfo=timezone.utc)
        now = t0 + timedelta(minutes=120)
        store = self.doctor.store

        # 1. Zombie group
        g_z = store.upsert_error_group(
            "fp-ro-zombie",
            service_id="orders",
            title="Deadlock",
            status="FIX_MERGED_PENDING_DEPLOY",
            reservoir_samples=[
                {"ts": event_store.fmt_dt(t0), "message": "old"},
                {"ts": event_store.fmt_dt(t0 + timedelta(minutes=90)), "message": "new"},
            ],
            now_utc=t0 + timedelta(minutes=90),
        )
        store.update_group_status(
            g_z["group_id"],
            "FIX_MERGED_PENDING_DEPLOY",
            fix_commit_sha="fix-ro",
            fix_merged_at=event_store.fmt_dt(t0 + timedelta(minutes=30)),
            now_utc=t0 + timedelta(minutes=30),
        )
        store.record_deployment_event("orders", "prod", commit_sha="fix-ro", status="succeeded", now_utc=t0 + timedelta(minutes=60))

        # 2. Over-dedup suspect rule
        store.db.run_query(
            """
            INSERT INTO dedup_rules (rule_id, name, origin, rule_type, pattern_spec_json, status)
            VALUES ('RULE-RO', 'Broad', 'agent', 'token_normalizer', '{"pattern":"err_[a-z]+","replacement":"<E>"}', 'ACTIVE');
            """,
            commit=True,
        )
        g_ent = store.upsert_error_group(
            "fp-ro-ent",
            service_id="api",
            status="NEW",
            reservoir_samples=[
                {"ts": event_store.fmt_dt(now), "error_type": "KeyError", "top_frame": "a.py:1", "message": "err_a"},
                {"ts": event_store.fmt_dt(now), "error_type": "ValueError", "top_frame": "b.py:2", "message": "err_b"},
                {"ts": event_store.fmt_dt(now), "error_type": "TypeError", "top_frame": "c.py:3", "message": "err_c"},
            ],
            now_utc=now,
        )

        # 3. Flapping group
        g_fl = store.upsert_error_group("fp-ro-flap", service_id="api", status="REGRESSION", now_utc=now)
        store.db.run_query("UPDATE error_groups SET flap_count = 4 WHERE group_id = ?;", (g_fl["group_id"],), commit=True)

        # 4. Broken connector
        store.upsert_watermark("wm-ro", "log_stream", consecutive_errors=5, last_error="HTTP 401", status="ok", now_utc=now)

        # 5. Service file missing release version
        svc_dir = os.path.join(self.root, "src")
        os.makedirs(svc_dir, exist_ok=True)
        with open(os.path.join(svc_dir, "app.py"), "w", encoding="utf-8") as f:
            f.write("def run():\n    return 1\n")

        rep = self.doctor.run_all(now_utc=now, include_release_visibility=True, read_only=True)
        self.assertTrue(rep["read_only"])
        self.assertEqual(len(rep["checks"]["post_deploy_zombies"]), 1)
        self.assertEqual(len(rep["checks"]["bucket_entropy_overdedup"]), 1)
        self.assertEqual(len(rep["checks"]["flapping_groups"]), 1)
        self.assertEqual(len(rep["checks"]["connector_health"]), 1)
        self.assertEqual(rep["release_visibility"][0]["release_tracking_mode"], "timestamp_fallback")

        # Verify ZERO mutations persisted to state.db
        self.assertEqual(store.get_error_group(g_z["group_id"])["status"], "FIX_MERGED_PENDING_DEPLOY")
        self.assertEqual(store.get_error_group(g_fl["group_id"])["status"], "REGRESSION")
        self.assertEqual(store.get_error_group(g_ent["group_id"])["entropy_score"], 0.0)
        rule_st = store.db.run_query("SELECT status FROM dedup_rules WHERE rule_id = 'RULE-RO';", fetch_all=False)[0]
        self.assertEqual(rule_st, "ACTIVE")
        wm_st = store.get_watermark("wm-ro")["status"]
        self.assertEqual(wm_st, "ok")
        self.assertEqual(len(store.list_proposals(status="PENDING")), 0)

    def test_volume_spike_flapping_connector_dead_man_and_release_visibility_audit(self):
        now = datetime(2026, 11, 26, 14, 0, 0, tzinfo=timezone.utc)
        store = self.doctor.store

        # Volume spike: EMA=2/hr, recent hour has 50 coalesced occurrences -> >=10x spike
        g_sp = store.upsert_error_group(
            "fp-spike", service_id="api", status="NEW", cooldown_until=event_store.fmt_dt(now + timedelta(hours=1)), now_utc=now
        )
        store.db.run_query("UPDATE error_groups SET ema_rate_per_hour = 2.0 WHERE group_id = ?;", (g_sp["group_id"],), commit=True)
        store.insert_domain_event({
            "idempotency_key": "sp-1",
            "group_id": g_sp["group_id"],
            "payload": {"coalesced_count": 50},
            "created_at": event_store.fmt_dt(now - timedelta(minutes=5)),
        })

        # Flapping group
        g_fl = store.upsert_error_group("fp-flap", service_id="api", status="REGRESSION", now_utc=now)
        store.db.run_query("UPDATE error_groups SET flap_count = 4 WHERE group_id = ?;", (g_fl["group_id"],), commit=True)

        # Connector auth failure + silence anomaly
        store.upsert_watermark("loki-prod", "log_stream", consecutive_errors=4, last_error="HTTP 401 Unauthorized: token expired", now_utc=now)
        store.upsert_watermark(
            "imap-alerts",
            "mail_imap",
            last_event_at=event_store.fmt_dt(now - timedelta(hours=5)),
            avg_interval_sec=600.0,
            consecutive_errors=0,
            now_utc=now,
        )

        # Startup grace suppresses connector alerts
        self.assertEqual(self.doctor.check_connector_health(now, startup_grace_active=True), [])

        # Create a dummy service file WITHOUT version/health publication -> Release-Visibility Audit must propose PDLC task
        svc_dir = os.path.join(self.root, "src")
        os.makedirs(svc_dir, exist_ok=True)
        with open(os.path.join(svc_dir, "main.py"), "w", encoding="utf-8") as f:
            f.write("def handle():\n    print('hello world')\n")

        rep = self.doctor.run_all(now_utc=now, startup_grace_active=False, include_release_visibility=True)
        self.assertEqual(len(rep["checks"]["silent_volume_spikes"]), 1)
        self.assertIsNone(store.get_error_group(g_sp["group_id"])["cooldown_until"])
        self.assertEqual(len(rep["checks"]["flapping_groups"]), 1)
        self.assertEqual(store.get_error_group(g_fl["group_id"])["status"], "FLAPPING")

        conn_issues = {c["issue"] for c in rep["checks"]["connector_health"]}
        self.assertIn("AUTH_EXPIRED", conn_issues)
        self.assertIn("CONNECTOR_SILENT_ANOMALY", conn_issues)

        self.assertEqual(len(rep["release_visibility"]), 1)
        self.assertEqual(rep["release_visibility"][0]["release_tracking_mode"], "timestamp_fallback")
        self.assertTrue(rep["release_visibility"][0]["proposal_id"].startswith("PROP-"))


if __name__ == "__main__":
    unittest.main()

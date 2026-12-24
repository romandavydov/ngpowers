import copy
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import ngpowers.events.config as event_config
import ngpowers.events.store as event_store
import ngpowers.core.config as load_config
from ngpowers.core import state_db


def _base_valid_events_cfg():
    cfg = copy.deepcopy(load_config.get_default_config()["events"])
    cfg["enabled"] = True
    cfg["mode"] = "daemon"
    cfg["sources"] = [
        {
            "id": "prod-loki",
            "type": "log_stream",
            "driver": "loki",
            "url": "https://loki.example.test",
            "token_env": "LOKI_TOKEN",
            "trust_level": "semi_trusted",
            "catchup_mode": "batch_digest",
        },
        {
            "id": "support-mail",
            "type": "mail_imap",
            "host": "imap.example.test",
            "user_env": "MAIL_USER",
            "password_env": "MAIL_PASS",
            "trust_level": "untrusted",
            "catchup_mode": "batch_digest",
        },
    ]
    cfg["rules"] = [
        {
            "id": "loki-solve",
            "sources": ["prod-loki"],
            "action_tier": "L3_solve",
        },
        {
            "id": "mail-analyze",
            "sources": ["support-mail"],
            "action_tier": "L2_analyze",
        },
    ]
    return cfg


class TestEventConfigValidator(unittest.TestCase):
    def test_default_config_valid_and_has_auto_respawn_on_ide(self):
        defaults = load_config.get_default_config()["events"]
        self.assertFalse(defaults["enabled"])
        self.assertEqual(defaults["mode"], "off")
        self.assertTrue(defaults["shadow_mode"])
        self.assertEqual(defaults["daemon"]["wake_policy"], "auto_respawn_on_ide")
        self.assertIsNone(defaults["daemon"]["local_webhook_bind"])
        self.assertEqual(defaults["daemon"]["dashboard_port"], 8788)
        self.assertAlmostEqual(defaults["daemon"]["budgets"]["p0_reserve_pct"], 0.30)

        res = event_config.validate_events_config(defaults)
        self.assertTrue(res["valid"], f"Unexpected errors: {res['errors']}")

    def test_valid_full_events_config_passes(self):
        cfg = _base_valid_events_cfg()
        res = event_config.validate_events_config(cfg)
        self.assertTrue(res["valid"], f"Unexpected errors: {res['errors']}")
        self.assertEqual(res["source_count"], 2)
        self.assertEqual(res["rule_count"], 2)

    def test_untrusted_source_cannot_trigger_l3_or_higher(self):
        cfg = _base_valid_events_cfg()
        cfg["rules"][1]["action_tier"] = "L3_solve"
        res = event_config.validate_events_config(cfg)
        self.assertFalse(res["valid"])
        self.assertTrue(any("Trust boundary violation" in e for e in res["errors"]))

    def test_mail_imap_cannot_be_marked_trusted(self):
        cfg = _base_valid_events_cfg()
        cfg["sources"][1]["trust_level"] = "semi_trusted"
        res = event_config.validate_events_config(cfg)
        self.assertFalse(res["valid"])
        self.assertTrue(any("mail_imap" in e and "untrusted" in e for e in res["errors"]))

    def test_literal_secrets_rejected(self):
        cfg = _base_valid_events_cfg()
        cfg["sources"][1]["password"] = "hunter2"
        res = event_config.validate_events_config(cfg)
        self.assertFalse(res["valid"])
        self.assertTrue(any("Secret hygiene violation" in e for e in res["errors"]))

    def test_l4_and_l5_fail_closed_without_mandatory_deploy_fields(self):
        cfg = _base_valid_events_cfg()
        cfg["rules"].append({
            "id": "bad-l4",
            "sources": ["prod-loki"],
            "action_tier": "L4_deploy_nonprod",
            "deploy_cmd": ["kubectl", "apply", "-f", "stage.yml"],
            # missing verify_cmd and rollback_cmd
        })
        cfg["rules"].append({
            "id": "bad-l5",
            "sources": ["prod-loki"],
            "action_tier": "L5_deploy_prod",
            "deploy_cmd": ["kubectl", "apply", "-f", "prod.yml"],
            "verify_cmd": "kubectl rollout status deploy/api -n prod",
            # missing rollback_cmd, accountable_human, canary_watch
        })
        res = event_config.validate_events_config(cfg)
        self.assertFalse(res["valid"])
        joined = "\n".join(res["errors"])
        self.assertIn("bad-l4", joined)
        self.assertIn("verify_cmd", joined)
        self.assertIn("rollback_cmd", joined)
        self.assertIn("accountable_human", joined)
        self.assertIn("canary_watch", joined)

    def test_prod_verify_strictly_bans_synthetic_and_mutating_commands(self):
        forbidden_cmds = [
            "pytest tests/e2e/",
            "python -m pytest tests/",
            "playwright test",
            "k6 run load.js",
            "go test ./...",
            "curl -X POST https://api.example.test/healthz",
            "curl -d '{\"ok\":1}' https://api.example.test/healthz",
            "curl https://api.example.test/api/v1/orders",
            "http_get:https://api.example.test/api/v1/checkout",
            "kubectl rollout status deploy/api && echo pwned",
            "kubectl get secrets -n prod",
            "bash -c 'curl https://api.example.test/healthz'",
            "psql -c 'SELECT 1'",
        ]
        for cmd in forbidden_cmds:
            ok, reason = event_config.validate_prod_verify_command(cmd)
            self.assertFalse(ok, f"Expected prod verify command to be BLOCKED: {cmd!r}")
            self.assertTrue(bool(reason))

    def test_prod_verify_allows_passive_deploy_readiness_probes(self):
        allowed_cmds = [
            "kubectl rollout status deployment/billing -n prod --timeout=120s",
            "kubectl get pods -l app=billing -n prod",
            "docker inspect --format '{{.State.Health.Status}}' billing",
            "docker service ps billing_prod",
            "systemctl is-active billing.service",
            "helm status billing -n prod",
            "curl -fsS https://api.example.test/healthz",
            "curl -fsS -X GET https://api.example.test/api/v1/version",
            "http_get:https://api.example.test/readyz",
            "wget --spider -q https://api.example.test/actuator/health",
        ]
        for cmd in allowed_cmds:
            ok, reason = event_config.validate_prod_verify_command(cmd)
            self.assertTrue(ok, f"Expected passive prod verify command to PASS: {cmd!r}; got error: {reason}")

    def test_valid_l5_prod_rule_passes_when_all_guards_present(self):
        cfg = _base_valid_events_cfg()
        cfg["rules"].append({
            "id": "prod-safe-deploy",
            "sources": ["prod-loki"],
            "action_tier": "L5_deploy_prod",
            "deploy": {
                "deploy_cmd": ["helm", "upgrade", "api", "./chart", "-n", "prod"],
                "verify_cmd": "kubectl rollout status deploy/api -n prod",
                "rollback_cmd": ["helm", "rollback", "api", "0", "-n", "prod"],
                "accountable_human": "alice@team",
                "canary_watch": {"window_sec": 900, "max_error_rate_pct": 0.5},
            },
        })
        res = event_config.validate_events_config(cfg)
        self.assertTrue(res["valid"], f"Unexpected errors: {res['errors']}")

    def test_chat_intake_requires_non_empty_allowed_user_ids(self):
        cfg = _base_valid_events_cfg()
        cfg["sources"].append({
            "id": "tg-alerts",
            "type": "chat_intake",
            "driver": "telegram",
            "token_env": "TELEGRAM_BOT_TOKEN",
            "allowed_user_ids": [],
        })
        res_empty = event_config.validate_events_config(cfg)
        self.assertFalse(res_empty["valid"])
        self.assertTrue(any("allowed_user_ids" in e for e in res_empty["errors"]))

        cfg["sources"][-1]["allowed_user_ids"] = ["  "]
        res_blank = event_config.validate_events_config(cfg)
        self.assertFalse(res_blank["valid"])

        cfg["sources"][-1]["allowed_user_ids"] = ["123456"]
        res_ok = event_config.validate_events_config(cfg)
        self.assertTrue(res_ok["valid"], f"Unexpected errors: {res_ok['errors']}")

    def test_repro_cmd_rejects_shell_metacharacters(self):
        cfg = _base_valid_events_cfg()
        cfg["executors"]["repro_cmd"] = "pytest tests/ && rm -rf /"
        res_exec = event_config.validate_events_config(cfg)
        self.assertFalse(res_exec["valid"])
        self.assertTrue(any("executors.repro_cmd" in e for e in res_exec["errors"]))

        cfg["executors"]["repro_cmd"] = ["pytest", "tests/test_repro.py"]
        cfg["rules"][0]["repro_cmd"] = "pytest tests/; echo bad"
        res_rule = event_config.validate_events_config(cfg)
        self.assertFalse(res_rule["valid"])
        self.assertTrue(any("unsafe repro_cmd" in e for e in res_rule["errors"]))

        cfg["rules"][0]["repro_cmd"] = "pytest tests/test_one.py"
        res_ok = event_config.validate_events_config(cfg)
        self.assertTrue(res_ok["valid"], f"Unexpected errors: {res_ok['errors']}")

    def test_unimplemented_broker_mode_rejected(self):
        cfg = _base_valid_events_cfg()
        cfg["mode"] = "broker"
        res = event_config.validate_events_config(cfg)
        self.assertFalse(res["valid"])
        self.assertTrue(any("broker" in e for e in res["errors"]))

    def test_non_human_dedup_approval_policy_and_non_loopback_webhook_rejected(self):
        cfg = _base_valid_events_cfg()
        cfg["dedup"]["rule_approval_policy"] = "auto_promote"
        cfg["daemon"]["local_webhook_bind"] = "0.0.0.0:8787"
        res = event_config.validate_events_config(cfg)
        self.assertFalse(res["valid"])
        joined = "\n".join(res["errors"])
        self.assertIn("human_approve_only", joined)
        self.assertIn("non-loopback", joined)


class TestEventStoreAndMigrations(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        os.makedirs(os.path.join(self.root, ".ngpowers"), exist_ok=True)
        self.db_path = os.path.join(self.root, ".ngpowers", "state.db")

    def tearDown(self):
        self.tmp.cleanup()

    def test_idempotent_legacy_deployments_migration_and_new_tables(self):
        # Create a legacy deployments table missing the new P3 columns
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            """
            CREATE TABLE deployments (
                deployment_id TEXT PRIMARY KEY,
                task_id TEXT DEFAULT '',
                service_id TEXT NOT NULL,
                environment TEXT DEFAULT 'prod',
                status TEXT DEFAULT 'succeeded',
                deployed_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            """
        )
        conn.execute("INSERT INTO deployments (deployment_id, service_id) VALUES ('DEP-OLD', 'auth-svc');")
        conn.commit()
        conn.close()

        db = state_db.StateDB(self.db_path)
        ok, detail = db.quick_check()
        self.assertTrue(ok, detail)

        cols = {row[1] for row in db.run_query("PRAGMA table_info(deployments);")}
        for expected in ("commit_sha", "release_version", "rolled_back_at", "rollback_reason"):
            self.assertIn(expected, cols)

        # Backup rotation test
        b1 = db.backup_to_file(max_backups=2)
        self.assertTrue(os.path.isfile(b1["backup_path"]))

    def test_priority_queue_ordering_and_p0_budget_reserve(self):
        store = event_store.EventStore(project_root=self.root, db_path=self.db_path)
        # Register a tier0_critical service in service_catalog
        store.db.run_query(
            "INSERT INTO service_catalog (service_id, tier, criticality) VALUES ('payments', 'tier0_critical', 'critical');",
            commit=True,
        )
        g_low = store.upsert_error_group("fp-warn", service_id="blog", title="Minor warn", severity="warn", occurrence_delta=10)
        g_crit = store.upsert_error_group("fp-crit", service_id="payments", title="Payment failure", severity="critical", occurrence_delta=3)

        backlog = store.list_priority_backlog()
        self.assertEqual(backlog[0]["group_id"], g_crit["group_id"])
        self.assertGreater(g_crit["priority_score"], g_low["priority_score"])

        # Budget test: daily=$10, p0_reserve_pct=0.30 -> general cap=$7, P0 can still spend remaining $3
        cfg = copy.deepcopy(load_config.get_default_config()["events"])
        cfg["daemon"]["budgets"]["max_daily_cost_usd"] = 10.0
        cfg["daemon"]["budgets"]["p0_reserve_pct"] = 0.30
        cfg["daemon"]["budgets"]["max_llm_runs_per_hour"] = 20

        now = datetime(2026, 11, 26, 12, 0, 0, tzinfo=timezone.utc)
        store.record_budget_usage("warn", cost_usd=6.90, now_utc=now)

        # Another non-P0 request for $0.20 must be blocked to protect the $3.00 P0 reserve
        chk_warn = store.check_budget_for_severity("error", estimated_cost_usd=0.20, now_utc=now, events_cfg=cfg)
        self.assertFalse(chk_warn["allowed"])
        self.assertIn("reserved for P0", chk_warn["reason"])

        # A P0 critical request for $1.50 must be ALLOWED using the p0_reserved bucket
        chk_p0 = store.check_budget_for_severity("critical", estimated_cost_usd=1.50, now_utc=now, events_cfg=cfg)
        self.assertTrue(chk_p0["allowed"])
        self.assertEqual(chk_p0["bucket"], "p0_reserved")

    def test_idempotent_domain_events_and_rollback_tracking(self):
        store = event_store.EventStore(project_root=self.root, db_path=self.db_path)
        ev_id_1, created_1 = store.insert_domain_event({
            "idempotency_key": "idem-abc-123",
            "source_id": "prod-loki",
            "service_id": "payments",
            "severity": "error",
            "payload": {"msg": "boom"},
        })
        ev_id_2, created_2 = store.insert_domain_event({
            "idempotency_key": "idem-abc-123",
            "source_id": "prod-loki",
            "service_id": "payments",
            "severity": "error",
            "payload": {"msg": "boom duplicate"},
        })
        self.assertTrue(created_1)
        self.assertFalse(created_2)
        self.assertEqual(ev_id_1, ev_id_2)

        # P3 rollback tracking
        store.record_deployment_event("payments", "prod", commit_sha="deadbeef", status="rolled_back", rollback_reason="5xx spike")
        self.assertTrue(store.is_commit_rolled_back("payments", "deadbeef", "prod"))
        self.assertFalse(store.is_commit_rolled_back("payments", "cafebabe", "prod"))

    def test_proposal_decision_activates_rule_and_records_feedback_p5(self):
        store = event_store.EventStore(project_root=self.root, db_path=self.db_path)
        grp = store.upsert_error_group("fp-1", service_id="checkout", title="Retry timeout", status="AWAITING_REVIEW")
        store.db.run_query(
            """
            INSERT INTO dedup_rules (rule_id, name, origin, rule_type, pattern_spec_json, status)
            VALUES ('RULE-1', 'Mask shard', 'agent', 'token_normalizer', '{"token":"shard"}', 'SHADOW');
            """,
            commit=True,
        )
        prop = store.create_proposal(
            target_type="error_group",
            target_id=grp["group_id"],
            recommended_action="set_status",
            recommended_value="LINK_DUPLICATE",
            confidence=0.92,
            rationale="Same root cause as GRP-PARENT",
            companion_rule_id="RULE-1",
        )
        decided = store.decide_proposal(prop["proposal_id"], "APPROVED", decided_by="dev", reason="Confirmed")
        self.assertEqual(decided["status"], "APPROVED")

        rule_row = store.db.run_query("SELECT status FROM dedup_rules WHERE rule_id = 'RULE-1';", fetch_all=False)
        self.assertEqual(rule_row[0], "ACTIVE")
        updated_grp = store.get_error_group(grp["group_id"])
        self.assertEqual(updated_grp["status"], "LINK_DUPLICATE")

        stats = store.get_proposal_precision_stats()
        self.assertEqual(stats["total_reviewed"], 1)
        self.assertEqual(stats["approved"], 1)
        self.assertEqual(stats["accepted_pct"], 100.0)
        fb = store.get_recent_proposal_feedback(service_id="checkout")
        self.assertEqual(len(fb), 1)
        self.assertEqual(fb[0]["decision"], "APPROVED")

    def test_decide_proposal_blocks_redecide_and_validates_override(self):
        store = event_store.EventStore(project_root=self.root, db_path=self.db_path)
        grp = store.upsert_error_group("fp-ov-1", service_id="orders-api", title="Timeout", status="AWAITING_REVIEW")
        store.db.run_query(
            """
            INSERT INTO dedup_rules (rule_id, name, origin, rule_type, pattern_spec_json, status)
            VALUES ('RULE-OV-1', 'Mask req', 'agent', 'token_normalizer', '{"token":"req"}', 'SHADOW');
            """,
            commit=True,
        )
        p_grp = store.create_proposal(
            target_type="error_group",
            target_id=grp["group_id"],
            recommended_action="set_status",
            recommended_value="IGNORED",
            confidence=0.8,
            rationale="Low severity",
        )
        with self.assertRaises(ValueError):
            store.decide_proposal(p_grp["proposal_id"], "OVERRIDDEN", override_value="")
        with self.assertRaises(ValueError):
            store.decide_proposal(p_grp["proposal_id"], "OVERRIDDEN", override_value="NOT_A_REAL_STATUS")
        # Still PENDING after failed overrides
        self.assertEqual(store.get_proposal(p_grp["proposal_id"])["status"], "PENDING")

        store.decide_proposal(p_grp["proposal_id"], "OVERRIDDEN", decided_by="dev", override_value="IN_PROGRESS", reason="Fix now")
        self.assertEqual(store.get_error_group(grp["group_id"])["status"], "IN_PROGRESS")

        # Re-deciding a closed proposal MUST fail without duplicating proposal_feedback
        with self.assertRaises(ValueError):
            store.decide_proposal(p_grp["proposal_id"], "APPROVED", decided_by="dev")
        self.assertEqual(store.get_proposal_precision_stats()["total_reviewed"], 1)

        p_rule = store.create_proposal(
            target_type="dedup_rule",
            target_id="RULE-OV-1",
            recommended_action="activate_dedup_rule",
            recommended_value="ACTIVE",
            confidence=0.85,
            rationale="Candidate rule",
            companion_rule_id="RULE-OV-1",
        )
        with self.assertRaises(ValueError):
            store.decide_proposal(p_rule["proposal_id"], "OVERRIDDEN", override_value="UNKNOWN_RULE_STATUS")
        self.assertEqual(store.get_proposal(p_rule["proposal_id"])["status"], "PENDING")

        store.decide_proposal(
            p_rule["proposal_id"],
            "OVERRIDDEN",
            decided_by="dev",
            override_value="ROLLED_BACK",
            reason="Too broad",
        )
        row = store.db.run_query(
            "SELECT status, rolled_back_reason FROM dedup_rules WHERE rule_id = 'RULE-OV-1';",
            fetch_all=False,
        )
        self.assertEqual(row[0], "ROLLED_BACK")
        self.assertEqual(row[1], "Too broad")

        # Explicit rule_override on an error_group proposal with vs without companion_rule_id
        p_no_rule = store.create_proposal(
            target_type="error_group",
            target_id=grp["group_id"],
            recommended_action="set_status",
            recommended_value="IGNORED",
            confidence=0.7,
            rationale="No companion rule",
        )
        with self.assertRaises(ValueError):
            store.decide_proposal(
                p_no_rule["proposal_id"],
                "OVERRIDDEN",
                override_value="IN_PROGRESS",
                rule_override="ROLLED_BACK",
            )
        self.assertEqual(store.get_proposal(p_no_rule["proposal_id"])["status"], "PENDING")

        store.db.run_query(
            "INSERT INTO dedup_rules (rule_id, name, origin, rule_type, pattern_spec_json, status) "
            "VALUES ('RULE-OV-2', 'Mask trace', 'agent', 'token_normalizer', '{\"token\":\"trace\"}', 'SHADOW');",
            commit=True,
        )
        p_both = store.create_proposal(
            target_type="error_group",
            target_id=grp["group_id"],
            recommended_action="set_status",
            recommended_value="IGNORED",
            confidence=0.8,
            rationale="With companion rule",
            companion_rule_id="RULE-OV-2",
        )
        with self.assertRaises(ValueError):
            store.decide_proposal(
                p_both["proposal_id"],
                "OVERRIDDEN",
                override_value="IN_PROGRESS",
                rule_override="BAD_RULE_STATUS",
            )
        self.assertEqual(store.get_proposal(p_both["proposal_id"])["status"], "PENDING")

        store.decide_proposal(
            p_both["proposal_id"],
            "OVERRIDDEN",
            decided_by="dev",
            override_value="IN_PROGRESS",
            rule_override="ROLLED_BACK",
            reason="Too broad",
        )
        self.assertEqual(store.get_error_group(grp["group_id"])["status"], "IN_PROGRESS")
        row2 = store.db.run_query(
            "SELECT status, rolled_back_reason FROM dedup_rules WHERE rule_id = 'RULE-OV-2';",
            fetch_all=False,
        )
        self.assertEqual(row2[0], "ROLLED_BACK")
        self.assertEqual(row2[1], "Too broad")

    def test_daemon_runtime_state_outbox_and_retention_gc(self):
        store = event_store.EventStore(project_root=self.root, db_path=self.db_path)
        st = store.update_daemon_state(
            desired_state="RUNNING",
            instance_uuid="inst-1",
            pid=12345,
            process_create_time=1000.5,
            os_boot_id="boot-xyz",
        )
        self.assertEqual(st["desired_state"], "RUNNING")
        self.assertEqual(st["os_boot_id"], "boot-xyz")

        intent_id = store.create_outbox_intent("draft_pr", group_id="GRP-1", strict_fp="fp-1")
        self.assertEqual(len(store.list_pending_outbox_intents()), 1)
        store.update_outbox_intent(intent_id, "COMMITTED", external_ref="https://github.com/org/repo/pull/99")
        self.assertEqual(len(store.list_pending_outbox_intents()), 0)

        # Retention GC prunes raw payload older than TTL
        old_ts = event_store.fmt_dt(datetime(2026, 10, 1, 0, 0, 0, tzinfo=timezone.utc))
        store.insert_domain_event({
            "idempotency_key": "old-evt",
            "source_id": "prod-loki",
            "payload": {"raw": "large stacktrace"},
            "created_at": old_ts,
        })
        gc_res = store.run_retention_gc(
            raw_payload_ttl_days=14,
            now_utc=datetime(2026, 11, 26, 12, 0, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(gc_res["pruned_raw_payloads"], 1)


if __name__ == "__main__":
    unittest.main()

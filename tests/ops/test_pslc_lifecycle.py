import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ngpowers.core import acp_gate
from ngpowers.ops import change_risk
from ngpowers.sdlc import flow_engine
from ngpowers.ops import incident_manager
from ngpowers.ops import knowledge_mesh
import ngpowers.mcp.server as mcp_server
from ngpowers.ops import metrics_exporter
from ngpowers.ops import ops_triage
from ngpowers.core import policy_engine
from ngpowers.ops import pslc_bridge
from ngpowers.ops import runbook_engine
from ngpowers.ops import service_lifecycle
from ngpowers.core import state_db


class TestPSLCv2FullServiceLifecycle(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ngp_pslc_v2_")
        self.addCleanup(self.tmp.cleanup)
        self.proj = os.path.join(self.tmp.name, "ops_proj")
        os.makedirs(os.path.join(self.proj, ".ngpowers"), exist_ok=True)
        os.makedirs(os.path.join(self.proj, "docs"), exist_ok=True)
        Path(self.proj, "docs", "rollback.md").write_text("# Rollback\nkubectl rollout undo\n", encoding="utf-8")
        Path(self.proj, "docs", "sunset.md").write_text("# Sunset Plan\nMigrate consumers.\n", encoding="utf-8")
        self.db_path = os.path.join(self.proj, ".ngpowers", "state.db")
        state_db.StateDB(self.db_path).close()

    def test_single_use_hitl_token_security_and_auto_rollback(self):
        # Register tier0_critical service -> prod R2+ requires HITL and irreversible is DENY
        service_lifecycle.upsert_service(
            "payments-core",
            owner="sre-lead",
            tier="tier0_critical",
            criticality="critical",
            project_root=self.proj,
            db_path=self.db_path,
        )
        irrev = acp_gate.evaluate_acp_action(
            "agent", "drop_idx", "payments-core", target_env="prod", reversibility="irreversible",
            project_root=self.proj, db_path=self.db_path,
        )
        self.assertEqual(irrev["decision"], "DENY")

        # Live prod runbook returns WAITING_HITL with single-use token
        wait = runbook_engine.execute_runbook(
            "base-service-restart",
            target_process="payments-core",
            target_env="prod",
            dry_run=False,
            project_root=self.proj,
            db_path=self.db_path,
        )
        self.assertEqual(wait["status"], "WAITING_HITL")
        token = wait["approval_token"]
        self.assertTrue(token.startswith("HITL-"))

        # Unapproved token is rejected
        unapp = runbook_engine.execute_runbook(
            "base-service-restart",
            target_process="payments-core",
            target_env="prod",
            dry_run=False,
            hitl_token=token,
            project_root=self.proj,
            db_path=self.db_path,
        )
        self.assertEqual(unapp["status"], "INVALID_HITL_TOKEN")
        self.assertEqual(unapp["code"], "TOKEN_NOT_APPROVED")

        # Approve token
        acp_gate.approve_hitl_token(token, approver="oncall-lead", rollback_plan="helm rollback", project_root=self.proj, db_path=self.db_path)

        # Wrong target_env / resource rejected (scope mismatch)
        mismatch = runbook_engine.execute_runbook(
            "base-service-restart",
            target_process="payments-core",
            target_env="stage",
            dry_run=False,
            hitl_token=token,
            project_root=self.proj,
            db_path=self.db_path,
        )
        self.assertEqual(mismatch["status"], "INVALID_HITL_TOKEN")
        self.assertEqual(mismatch["code"], "TOKEN_SCOPE_MISMATCH")

        # Valid single-use execution succeeds
        ok = runbook_engine.execute_runbook(
            "base-service-restart",
            target_process="payments-core",
            target_env="prod",
            dry_run=False,
            hitl_token=token,
            project_root=self.proj,
            db_path=self.db_path,
        )
        self.assertEqual(ok["status"], "SUCCEEDED")

        # Replay of already consumed token is blocked
        replay = runbook_engine.execute_runbook(
            "base-service-restart",
            target_process="payments-core",
            target_env="prod",
            dry_run=False,
            hitl_token=token,
            project_root=self.proj,
            db_path=self.db_path,
        )
        self.assertEqual(replay["status"], "INVALID_HITL_TOKEN")
        self.assertEqual(replay["code"], "TOKEN_ALREADY_CONSUMED")

        # Expired token is blocked
        exp_req = acp_gate.evaluate_acp_action("agent", "restart_svc", "payments-core", target_env="prod", project_root=self.proj, db_path=self.db_path)
        exp_tok = exp_req["approval_token"]
        acp_gate.approve_hitl_token(exp_tok, approver="oncall-lead", project_root=self.proj, db_path=self.db_path)
        db = state_db.StateDB(self.db_path)
        db.run_query("UPDATE acp_audit_log SET token_expires_at = '2020-01-01 00:00:00' WHERE approval_token = ?;", (exp_tok,), commit=True)
        expired = acp_gate.verify_hitl_token(exp_tok, "payments-core", "prod", project_root=self.proj, db_path=self.db_path)
        self.assertFalse(expired["valid"])
        self.assertEqual(expired["code"], "TOKEN_EXPIRED")

        # Auto-rollback triggers when post_verify fails
        rb_fail_verify = runbook_engine.propose_dynamic_runbook(
            "dyn-auto-rb",
            service="orders-api",
            action_cmd=f'"{sys.executable}" -c "print(\'patched\')"',
            rollback_cmd=f'"{sys.executable}" -c "print(\'rolled_back\')"',
            verify_cmd=f'"{sys.executable}" -c "import sys; sys.exit(1)"',
            project_root=self.proj,
        )
        self.assertEqual(rb_fail_verify["status"], "CANDIDATE")
        runbook_engine.execute_runbook("dyn-auto-rb", target_process="orders-api", target_env="local", dry_run=True, project_root=self.proj, db_path=self.db_path)
        runbook_engine.approve_dynamic_runbook("dyn-auto-rb", "sre-lead", project_root=self.proj)
        failed_exec = runbook_engine.execute_runbook("dyn-auto-rb", target_process="orders-api", target_env="local", dry_run=False, project_root=self.proj, db_path=self.db_path)
        self.assertEqual(failed_exec["status"], "FAILED")
        self.assertEqual(failed_exec["rollback_outcome"], "rollback_succeeded")

        # Safe AST condition blocks unsafe function call expressions
        with self.assertRaises(ValueError):
            runbook_engine.eval_safe_condition("__import__('os').system('echo x')", {})
        self.assertTrue(runbook_engine.eval_safe_condition("target_env != 'prod' and 'api' not in protected_processes", {"target_env": "local", "protected_processes": ["postgres"]}))

        # All 5 shipped base runbook templates pass dry-run
        for base_id in (
            "base-service-restart",
            "base-release-rollback",
            "base-db-lock-diagnostics",
            "base-container-diagnostics",
            "base-post-deploy-verify",
        ):
            r_base = runbook_engine.execute_runbook(base_id, target_process="orders-api", target_env="local", dry_run=True, project_root=self.proj, db_path=self.db_path)
            self.assertEqual(r_base["status"], "DRY_RUN_PASSED", f"Base runbook {base_id} failed dry-run: {r_base}")

    def test_day0_orr_dependency_graph_configurable_policy_and_dayN_sunset(self):
        # Create Git-as-Code service passport
        passport_path = os.path.join(self.proj, "checkout_passport.yml")
        Path(passport_path).write_text(
            "service_id: checkout-svc\n"
            "owner: alice\n"
            "tier: tier1_high\n"
            "criticality: high\n"
            "lifecycle_stage: incubating\n"
            "slo:\n  availability_pct: 99.9\n  latency_p99_ms: 200\n  error_rate_pct: 0.1\n"
            "error_budget_policy:\n  window_days: 30\n  slo_availability_pct: 99.9\n  burn_freeze_threshold_pct: 100\n"
            "dependencies:\n  upstream: [postgres-db]\n  downstream_consumers: [web-bff]\n"
            "protected_processes: [postgres]\n"
            "runbook_refs: [base-service-restart, base-release-rollback]\n"
            "rollback_plan_ref: docs/rollback.md\n"
            "observability:\n  health_endpoint: /healthz\n  alerts_ref: alerts/checkout.yml\n"
            "disaster_recovery:\n  rpo_minutes: 15\n  rto_minutes: 30\n",
            encoding="utf-8",
        )
        synced = service_lifecycle.sync_service_passport(passport_path, project_root=self.proj, db_path=self.db_path)
        self.assertEqual(synced["status"], "synced")

        # Register downstream consumer chain: checkout-svc -> web-bff -> mobile-app
        service_lifecycle.upsert_service(
            "web-bff",
            owner="bob",
            upstream_deps=["checkout-svc"],
            downstream_consumers=["mobile-app"],
            project_root=self.proj,
            db_path=self.db_path,
        )

        # Configurable ORR enforcement in policy_engine:
        # 1) always -> blocks even in standard depth
        Path(self.proj, ".ngpowers", "config.yml").write_text(
            'version: "2.0"\nprofile:\n  pdlc_depth: "standard"\ngovernance:\n  fail_mode: "closed"\npslc:\n  orr_enforcement: "always"\n',
            encoding="utf-8",
        )
        g_always = policy_engine.guardian_check(project_root=self.proj, db_path=self.db_path)
        self.assertEqual(g_always["status"], "blocked")
        self.assertTrue(any(f["policy_id"] == "POL-OPS-001" for f in g_always["findings"]))

        # 2) advisory -> non-blocking warning
        Path(self.proj, ".ngpowers", "config.yml").write_text(
            'version: "2.0"\nprofile:\n  pdlc_depth: "standard"\ngovernance:\n  fail_mode: "closed"\npslc:\n  orr_enforcement: "advisory"\n',
            encoding="utf-8",
        )
        g_adv = policy_engine.guardian_check(project_root=self.proj, db_path=self.db_path)
        self.assertTrue(g_adv["passed"])
        self.assertTrue(len(g_adv.get("advisory_warnings", [])) >= 1)

        # 3) unset ("") -> flags needs_configuration
        Path(self.proj, ".ngpowers", "config.yml").write_text(
            'version: "2.0"\nprofile:\n  pdlc_depth: "standard"\ngovernance:\n  fail_mode: "closed"\npslc:\n  orr_enforcement: ""\n',
            encoding="utf-8",
        )
        g_unset = policy_engine.guardian_check(project_root=self.proj, db_path=self.db_path)
        self.assertIn("pslc.orr_enforcement", g_unset.get("needs_configuration", []))

        # Run ORR gate -> passes and promotes incubating -> ready -> active
        orr = service_lifecycle.evaluate_orr("checkout-svc", strict=False, project_root=self.proj, db_path=self.db_path)
        self.assertTrue(orr["passed"], f"ORR failed unexpectedly: {orr}")
        self.assertEqual(orr["lifecycle_stage"], "ready")
        act = service_lifecycle.transition_stage("checkout-svc", "active", project_root=self.proj, db_path=self.db_path)
        self.assertEqual(act["to"], "active")

        # Transitive blast radius includes both web-bff and mobile-app
        graph = service_lifecycle.build_dependency_graph("checkout-svc", project_root=self.proj, db_path=self.db_path)
        self.assertEqual(graph["transitive_downstream_blast_radius"], ["mobile-app", "web-bff"])

        # Day N Sunset: deprecate lists consumers; decommission blocks until consumers are cleared
        dep = service_lifecycle.deprecate_service("checkout-svc", "docs/sunset.md", project_root=self.proj, db_path=self.db_path)
        self.assertEqual(dep["status"], "deprecated")
        self.assertIn("web-bff", dep["consumers_to_migrate"])

        blk_dec = service_lifecycle.decommission_service("checkout-svc", project_root=self.proj, db_path=self.db_path)
        self.assertEqual(blk_dec["status"], "BLOCKED_DECOMMISSION")

        # Clear downstream dependency + index a Knowledge Mesh node -> decommission succeeds & archives node
        knowledge_mesh.add_node("Checkout Ops Guide", service_id="checkout-svc", project_root=self.proj, db_path=self.db_path)
        service_lifecycle.upsert_service("checkout-svc", owner="alice", lifecycle_stage="deprecated", downstream_consumers=[], sunset_plan_ref="docs/sunset.md", project_root=self.proj, db_path=self.db_path)
        service_lifecycle.upsert_service("web-bff", owner="bob", upstream_deps=[], project_root=self.proj, db_path=self.db_path)
        ok_dec = service_lifecycle.decommission_service("checkout-svc", project_root=self.proj, db_path=self.db_path)
        self.assertEqual(ok_dec["status"], "decommissioned")
        self.assertEqual(ok_dec["archived_knowledge_nodes"], 1)

    def test_day1_change_risk_day2_incident_problem_knowledge_and_slide19_metrics(self):
        service_lifecycle.upsert_service(
            "orders-svc",
            owner="alice",
            tier="tier0_critical",
            criticality="critical",
            lifecycle_stage="active",
            slo={"availability_pct": 99.9, "latency_p99_ms": 200, "error_rate_pct": 0.1},
            error_budget_policy={"window_days": 30, "slo_availability_pct": 99.9, "burn_freeze_threshold_pct": 100},
            downstream_consumers=["billing-svc", "notifications-svc"],
            protected_processes=["postgres"],
            runbook_refs=["base-service-restart", "base-release-rollback"],
            rollback_plan_ref="docs/rollback.md",
            observability={"health_endpoint": "/healthz", "alerts_ref": "alerts/orders.yml"},
            dr={"rpo_minutes": 10, "rto_minutes": 20},
            project_root=self.proj,
            db_path=self.db_path,
        )
        service_lifecycle.evaluate_orr("orders-svc", project_root=self.proj, db_path=self.db_path)
        pslc_bridge.publish_ops_readiness(
            task_id="TASK-500",
            service_id="orders-svc",
            commit_sha="abc999",
            changed_files=["services/orders/retry.py"],
            protected_processes=["postgres"],
            rollback_plan_ref="docs/rollback.md",
            owner="alice",
            project_root=self.proj,
            db_path=self.db_path,
        )

        # Day 2 Incident #1: open -> multi-source JSON+stacktrace triage -> mitigate -> postmortem approve -> close
        inc1 = incident_manager.open_incident("orders-svc", "Redis pool exhaustion", severity="sev1", env="local", commander="alice", project_root=self.proj, db_path=self.db_path)
        self.assertEqual(inc1["status"], "open")

        json_and_stack = "\n".join([
            '{"timestamp":"2026-11-25T10:00:01Z","level":"error","msg":"redis pool exhausted conn=0x1a2b","trace_id":"t-1"}',
            "  File \"services/orders/retry.py\", line 44, in call_redis",
            "    at pool.acquire()",
            '{"timestamp":"2026-11-25T10:00:02Z","level":"error","msg":"redis pool exhausted conn=0x9f00","trace_id":"t-2"}',
        ])
        tr1 = incident_manager.triage_incident(
            inc1["incident_id"],
            raw_log_text=json_and_stack,
            affected_files=["services/orders/retry.py"],
            project_root=self.proj,
            db_path=self.db_path,
        )
        self.assertEqual(tr1["incident"]["status"], "triaged")
        self.assertEqual(tr1["triage_digest"]["error_count"], 2)
        self.assertEqual(len(tr1["triage_digest"]["top_signatures"]), 1)

        mit1 = incident_manager.mitigate_incident(inc1["incident_id"], "base-service-restart", env="local", project_root=self.proj, db_path=self.db_path)
        self.assertEqual(mit1["incident_status"], "mitigated")

        pm1 = incident_manager.generate_postmortem(inc1["incident_id"], root_cause="Unbounded retry storm", approve=True, approver="sre-lead", project_root=self.proj, db_path=self.db_path)
        self.assertEqual(pm1["status"], "approved")
        self.assertTrue(os.path.isfile(os.path.join(self.proj, pm1["postmortem_path"])))

        cl1 = incident_manager.close_incident(inc1["incident_id"], emit_feedback=True, project_root=self.proj, db_path=self.db_path)
        self.assertEqual(cl1["status"], "closed")
        self.assertIsNotNone(cl1["feedback_event"])

        # Incident #2 with identical signature triggers automatic Problem Management clustering
        inc2 = incident_manager.open_incident("orders-svc", "Redis pool exhaustion again", severity="sev1", env="local", project_root=self.proj, db_path=self.db_path)
        incident_manager.triage_incident(inc2["incident_id"], raw_log_text=json_and_stack, affected_files=["services/orders/retry.py"], project_root=self.proj, db_path=self.db_path)
        cl2 = incident_manager.close_incident(inc2["incident_id"], emit_feedback=False, project_root=self.proj, db_path=self.db_path)
        self.assertEqual(len(cl2["detected_problems"]), 1)
        self.assertEqual(cl2["detected_problems"][0]["recurrence_count"], 2)

        # Day 1 Change Risk Assessment detects hotspot + migration + tier0 + error budget burn
        assess = change_risk.assess_change_risk(
            "orders-svc",
            changed_files=["services/orders/retry.py", "migrations/004_alter.sql"],
            target_env="prod",
            rollback_plan_ref="docs/rollback.md",
            project_root=self.proj,
            db_path=self.db_path,
        )
        self.assertIn(assess["risk_level"], ("HIGH", "CRITICAL"))
        self.assertIn("services/orders/retry.py", assess["matched_hotspots"])

        # Post-deploy verification detects SLO breach
        dep = metrics_exporter.record_deployment("orders-svc", task_id="TASK-500", environment="prod", status="succeeded", project_root=self.proj, db_path=self.db_path)
        post = change_risk.verify_post_deploy(
            "orders-svc",
            deployment_id=dep["deployment_id"],
            observed_error_rate_pct=2.5,
            observed_p99_ms=450,
            project_root=self.proj,
            db_path=self.db_path,
        )
        self.assertFalse(post["passed"])
        self.assertEqual(post["status"], "DEGRADED")
        self.assertIn("base-release-rollback", post["recommended_rollback"])

        # Knowledge Mesh query, stale detection, review, and lineage
        km_q = knowledge_mesh.query_nodes(service_id="orders-svc", query="redis retry", project_root=self.proj, db_path=self.db_path)
        self.assertGreaterEqual(km_q["count"], 1)
        first_node_id = km_q["nodes"][0]["node_id"]
        db = state_db.StateDB(self.db_path)
        db.run_query("UPDATE knowledge_mesh_nodes SET last_reviewed_at = '2020-01-01 00:00:00' WHERE node_id = ?;", (first_node_id,), commit=True)
        stale_before = knowledge_mesh.list_stale_nodes(service_id="orders-svc", project_root=self.proj, db_path=self.db_path)
        self.assertGreaterEqual(stale_before["stale_count"], 1)
        knowledge_mesh.review_node(first_node_id, reviewer="alice", project_root=self.proj, db_path=self.db_path)
        stale_after = knowledge_mesh.list_stale_nodes(service_id="orders-svc", project_root=self.proj, db_path=self.db_path)
        self.assertLess(stale_after["stale_count"], stale_before["stale_count"])

        # Slide-19 PSLC metrics exported across JSON, OTLP, and HTML
        met = metrics_exporter.compute_metrics(project_root=self.proj, db_path=self.db_path)
        self.assertIn("pslc", met)
        self.assertGreaterEqual(met["pslc"]["open_problems_count"], 1)
        self.assertGreater(met["pslc"]["incident_recurrence_rate_pct"], 0.0)
        otlp = metrics_exporter.to_otlp_json(met)
        metric_names = {m["name"] for m in otlp["resourceMetrics"][0]["scopeMetrics"][0]["metrics"]}
        self.assertIn("ngpowers.pslc.acp_autonomous_allow_pct", metric_names)
        self.assertIn("ngpowers.pslc.orr_ready_services_pct", metric_names)
        self.assertIn("ngpowers.pslc.manual_task_quota_pct", metric_names)
        self.assertIn("ngpowers.pslc.no_ai_drill_overdue", metric_names)
        html_out = metrics_exporter.to_html_report(met)
        self.assertIn("AI-PSLC Operational Health", html_out)
        self.assertIn("Manual Task Quota", html_out)

        # Declarative YAML flows for Day 0, Day 1, and Day 2 load and start cleanly
        fe = flow_engine.FlowEngine(project_root=self.proj, db_path=self.db_path)
        for fname in ("pslc-service-onboarding", "pslc-change-release", "pslc-triage"):
            started = fe.start_run(fname, "OPS-TEST")
            self.assertEqual(started["status"], "RUNNING")

        # MCP 2.0 resources and catalog bridge replace legacy per-domain PSLC facades
        from ngpowers.cli.catalog import build_command_aliases

        aliases = build_command_aliases()
        for cmd in ("ops-triage", "runbook", "change", "pslc-bridge"):
            self.assertIn(cmd, aliases)
        self.assertEqual(mcp_server.get_tools_for_mode("bridge"), ["ngpowers_cli"])
        self.assertIn("ngpowers://status", mcp_server.MCP_RESOURCE_URIS)
        self.assertIn("ngpowers://events/inbox", mcp_server.MCP_RESOURCE_URIS)


if __name__ == "__main__":
    unittest.main()

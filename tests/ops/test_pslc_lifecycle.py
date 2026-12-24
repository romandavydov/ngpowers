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

    def test_day1_change_risk_day2_incident_problem_knowledge_and_pslc_metrics(self):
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

        # PSLC operational metrics exported across JSON, OTLP, and HTML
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

    def test_incident_validation_exit_codes_and_postmortem_sla(self):
        import subprocess

        # 1. Invalid severity rejected fail-closed
        bad_sev = incident_manager.open_incident(
            "orders-api", "Bad severity", severity="urgent", project_root=self.proj, db_path=self.db_path
        )
        self.assertEqual(bad_sev["status"], "error")
        self.assertEqual(bad_sev["error_code"], "validation_failed")

        # 2. Agent/bot approver rejected on postmortem --approve
        inc = incident_manager.open_incident(
            "orders-api", "Pool leak", severity="sev1", env="prod", project_root=self.proj, db_path=self.db_path
        )
        inc_id = inc["incident_id"]
        bad_pm = incident_manager.generate_postmortem(
            inc_id, root_cause="Leak", approve=True, approver="agent", project_root=self.proj, db_path=self.db_path
        )
        self.assertEqual(bad_pm["status"], "error")
        self.assertEqual(bad_pm["error_code"], "validation_failed")

        # 3. update_problem validates non-empty status and preserves current status when empty
        inc2 = incident_manager.open_incident(
            "orders-api", "Pool leak", severity="sev2", env="prod", project_root=self.proj, db_path=self.db_path
        )
        det = incident_manager.detect_recurring_problems(service_id="orders-api", project_root=self.proj, db_path=self.db_path)
        self.assertEqual(det["detected_count"], 1)
        prb_id = det["problems"][0]["problem_id"]
        bad_prb = incident_manager.update_problem(
            prb_id, status="bogus_status", project_root=self.proj, db_path=self.db_path
        )
        self.assertEqual(bad_prb["status"], "error")
        self.assertEqual(bad_prb["error_code"], "validation_failed")
        keep_prb = incident_manager.update_problem(
            prb_id, status="", linked_task_id="TASK-99", project_root=self.proj, db_path=self.db_path
        )
        self.assertEqual(keep_prb["status"], "updated")
        self.assertEqual(keep_prb["problem_status"], "open")

        # 4. CLI exit codes for mitigate: 0 on WAITING_HITL, 1 on BLOCKED_*/FAILED/INVALID_HITL_TOKEN
        service_lifecycle.upsert_service(
            "orders-api",
            owner="alice",
            tier="tier0_critical",
            criticality="critical",
            protected_processes=["postgres"],
            project_root=self.proj,
            db_path=self.db_path,
        )
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT)

        def _run_cli(*args):
            return subprocess.run(
                [sys.executable, "-m", "ngpowers", *args],
                cwd=self.proj,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )

        wait_proc = _run_cli("incident", "mitigate", "--id", inc_id, "--runbook", "base-service-restart", "--env", "prod", "--json")
        self.assertEqual(wait_proc.returncode, 0, wait_proc.stdout + wait_proc.stderr)
        wait_json = json.loads(wait_proc.stdout)
        self.assertEqual(wait_json["runbook_result"]["status"], "WAITING_HITL")
        token = wait_json["runbook_result"]["approval_token"]

        bad_tok_proc = _run_cli(
            "incident", "mitigate", "--id", inc_id, "--runbook", "base-service-restart",
            "--env", "prod", "--hitl-token", token, "--json",
        )
        self.assertEqual(bad_tok_proc.returncode, 1, bad_tok_proc.stdout + bad_tok_proc.stderr)
        self.assertEqual(json.loads(bad_tok_proc.stdout)["error_code"], "gate_blocked")

        prot_proc = _run_cli(
            "incident", "mitigate", "--id", inc_id, "--runbook", "base-service-restart",
            "--process", "postgres", "--env", "local", "--json",
        )
        self.assertEqual(prot_proc.returncode, 1, prot_proc.stdout + prot_proc.stderr)
        self.assertEqual(json.loads(prot_proc.stdout)["runbook_result"]["status"], "BLOCKED_PROTECTED_PROCESS")
        self.assertEqual(json.loads(prot_proc.stdout)["error_code"], "gate_blocked")

        runbook_engine.propose_dynamic_runbook(
            "dyn-inc-cand",
            service="orders-api",
            action_cmd=f'"{sys.executable}" -c "print(1)"',
            rollback_cmd=f'"{sys.executable}" -c "print(2)"',
            verify_cmd=f'"{sys.executable}" -c "import sys; sys.exit(1)"',
            project_root=self.proj,
        )
        cand_proc = _run_cli(
            "incident", "mitigate", "--id", inc_id, "--runbook", "dyn-inc-cand", "--env", "local", "--json"
        )
        self.assertEqual(cand_proc.returncode, 1, cand_proc.stdout + cand_proc.stderr)
        self.assertEqual(json.loads(cand_proc.stdout)["runbook_result"]["status"], "BLOCKED_CANDIDATE")
        self.assertEqual(json.loads(cand_proc.stdout)["error_code"], "gate_blocked")

        runbook_engine.execute_runbook("dyn-inc-cand", target_process="orders-api", target_env="local", dry_run=True, project_root=self.proj, db_path=self.db_path)
        runbook_engine.approve_dynamic_runbook("dyn-inc-cand", "sre-lead", project_root=self.proj)
        fail_proc = _run_cli(
            "incident", "mitigate", "--id", inc_id, "--runbook", "dyn-inc-cand", "--env", "local", "--json"
        )
        self.assertEqual(fail_proc.returncode, 1, fail_proc.stdout + fail_proc.stderr)
        self.assertEqual(json.loads(fail_proc.stdout)["runbook_result"]["status"], "FAILED")
        self.assertEqual(json.loads(fail_proc.stdout)["error_code"], "verify_failed")

        # 5. metrics_exporter counts postmortem approved after mitigated_at and before closed_at
        db = state_db.StateDB(self.db_path)
        db.run_query(
            "UPDATE incidents SET mitigated_at = '2026-12-01 10:00:00', "
            "postmortem_approved_at = '2026-12-01 12:30:00', "
            "closed_at = '2026-12-01 14:00:00' WHERE incident_id = ?;",
            (inc_id,),
            commit=True,
        )
        met = metrics_exporter.compute_metrics(project_root=self.proj, db_path=self.db_path)
        pm_key = next(k for k in met["pslc"] if "postmortem" in k)
        self.assertEqual(met["pslc"][pm_key], 2.5)

    def test_runbook_exit_codes_unified_hotfix_pm_strict_fsm_and_overlap_clustering(self):
        import subprocess
        from ngpowers.sdlc import hotfix_gate

        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT)

        def _run_cli(*args):
            return subprocess.run(
                [sys.executable, "-m", "ngpowers", *args],
                cwd=self.proj,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )

        # 1. runbook_engine CLI exits 1 on DENY, INVALID_COMMAND, and INVALID_EXPR
        rb_dir = Path(self.proj, ".ngpowers", "runbooks", "custom")
        rb_dir.mkdir(parents=True, exist_ok=True)
        (rb_dir / "rb-deny-test.yml").write_text(
            "id: rb-deny-test\nservice: orders-api\ntier: custom\nstatus: APPROVED\n"
            "nodes:\n"
            "  - id: act\n    type: acp_action\n    op: drop_table\n    reversibility: irreversible\n"
            "    command: echo noop\n",
            encoding="utf-8",
        )
        deny_proc = _run_cli("runbook", "exec", "--id", "rb-deny-test", "--service", "orders-api", "--env", "prod", "--json")
        self.assertEqual(deny_proc.returncode, 1, deny_proc.stdout + deny_proc.stderr)
        self.assertEqual(json.loads(deny_proc.stdout)["status"], "FAILED")
        self.assertEqual(json.loads(deny_proc.stdout)["trace"][-1]["status"], "DENY")

        (rb_dir / "rb-bad-expr.yml").write_text(
            "id: rb-bad-expr\nservice: orders-api\ntier: custom\nstatus: APPROVED\n"
            "nodes:\n"
            "  - id: cond\n    type: condition\n    expr: __import__('os').system('echo x')\n",
            encoding="utf-8",
        )
        expr_proc = _run_cli("runbook", "exec", "--id", "rb-bad-expr", "--service", "orders-api", "--dry-run", "--json")
        self.assertEqual(expr_proc.returncode, 1, expr_proc.stdout + expr_proc.stderr)
        self.assertEqual(json.loads(expr_proc.stdout)["trace"][-1]["status"], "INVALID_EXPR")

        (rb_dir / "rb-bad-cmd.yml").write_text(
            "id: rb-bad-cmd\nservice: orders-api\ntier: custom\nstatus: APPROVED\n"
            "nodes:\n"
            "  - id: act\n    type: acp_action\n    op: restart_svc\n    command: echo ok && whoami\n",
            encoding="utf-8",
        )
        cmd_proc = _run_cli("runbook", "exec", "--id", "rb-bad-cmd", "--service", "orders-api", "--dry-run", "--json")
        self.assertEqual(cmd_proc.returncode, 1, cmd_proc.stdout + cmd_proc.stderr)
        self.assertEqual(json.loads(cmd_proc.stdout)["trace"][-1]["status"], "INVALID_COMMAND")

        # 2. hotfix_gate uses unified templates/postmortem.md & archive/postmortems/<ID>_postmortem.md
        pm_rel = hotfix_gate.generate_postmortem_artifact(
            "HF-UNIFIED-1",
            "Checkout timeout",
            "Missing pool timeout",
            "Added 3s client timeout",
            self.proj,
            service_id="checkout-svc",
            changed_files=["services/checkout/client.py"],
        )
        self.assertTrue(pm_rel.endswith("postmortems/HF-UNIFIED-1_postmortem.md"), pm_rel)
        pm_text = Path(self.proj, pm_rel).read_text(encoding="utf-8")
        self.assertIn("RCA Confidence", pm_text)
        self.assertIn("Owner", pm_text)
        self.assertIn("Due Date", pm_text)
        self.assertIn("services/checkout/client.py", pm_text)

        # 3. Incident FSM guards: closed rejects triage/mitigate; strict_fsm enforces order & approved PM
        inc = incident_manager.open_incident(
            "orders-api", "Strict flow", severity="sev1", env="local", project_root=self.proj, db_path=self.db_path
        )
        inc_id = inc["incident_id"]
        bad_close = incident_manager.close_incident(inc_id, emit_feedback=False, strict_fsm=True, project_root=self.proj, db_path=self.db_path)
        self.assertEqual(bad_close["status"], "error")
        self.assertEqual(bad_close["error_code"], "validation_failed")

        incident_manager.triage_incident(inc_id, raw_log_text="ERROR boom", strict_fsm=True, project_root=self.proj, db_path=self.db_path)
        incident_manager.mitigate_incident(inc_id, "base-service-restart", env="local", strict_fsm=True, project_root=self.proj, db_path=self.db_path)
        no_pm_close = incident_manager.close_incident(inc_id, emit_feedback=False, strict_fsm=True, project_root=self.proj, db_path=self.db_path)
        self.assertEqual(no_pm_close["status"], "error")
        self.assertEqual(no_pm_close["error_code"], "validation_failed")

        incident_manager.generate_postmortem(inc_id, root_cause="Boom", approve=True, approver="oncall-lead", strict_fsm=True, project_root=self.proj, db_path=self.db_path)
        ok_close = incident_manager.close_incident(inc_id, emit_feedback=False, strict_fsm=True, project_root=self.proj, db_path=self.db_path)
        self.assertEqual(ok_close["status"], "closed")

        re_triage = incident_manager.triage_incident(inc_id, raw_log_text="ERROR late", project_root=self.proj, db_path=self.db_path)
        self.assertEqual(re_triage["status"], "error")
        self.assertEqual(re_triage["error_code"], "validation_failed")
        re_mit = incident_manager.mitigate_incident(inc_id, "base-service-restart", env="local", project_root=self.proj, db_path=self.db_path)
        self.assertEqual(re_mit["status"], "error")
        self.assertEqual(re_mit["error_code"], "validation_failed")

        # 4. detect_recurring_problems groups incidents with overlapping/swapped signatures
        db = state_db.StateDB(self.db_path)
        i_a = incident_manager.open_incident("billing-svc", "A", severity="sev2", env="prod", project_root=self.proj, db_path=self.db_path)["incident_id"]
        i_b = incident_manager.open_incident("billing-svc", "B", severity="sev2", env="prod", project_root=self.proj, db_path=self.db_path)["incident_id"]
        db.run_query("UPDATE incidents SET signatures_json = ? WHERE incident_id = ?;", (json.dumps(["err_timeout", "err_pool"]), i_a), commit=True)
        db.run_query("UPDATE incidents SET signatures_json = ? WHERE incident_id = ?;", (json.dumps(["err_pool", "err_dns"]), i_b), commit=True)
        det_overlap = incident_manager.detect_recurring_problems(service_id="billing-svc", project_root=self.proj, db_path=self.db_path)
        self.assertEqual(det_overlap["detected_count"], 1)
        self.assertEqual(det_overlap["problems"][0]["recurrence_count"], 2)
        self.assertEqual(set(det_overlap["problems"][0]["linked_incidents"]), {i_a, i_b})


if __name__ == "__main__":
    unittest.main()

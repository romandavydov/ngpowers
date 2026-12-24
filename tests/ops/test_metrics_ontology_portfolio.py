import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from ngpowers.ops import metrics_exporter
from ngpowers.ops import portfolio_radar
from ngpowers.ops import pslc_bridge
from ngpowers.ops import semantic_context
from ngpowers.core import state_db
from ngpowers.specs import validate_purpose


class TestWave4MetricsOntologyPortfolio(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ngp_w4_")
        self.addCleanup(self.tmp.cleanup)
        self.proj = os.path.join(self.tmp.name, "repo_a")
        os.makedirs(os.path.join(self.proj, ".ngpowers"), exist_ok=True)
        self.db_path = os.path.join(self.proj, ".ngpowers", "state.db")
        state_db.StateDB(self.db_path).close()

    def test_metrics_dora_sdd_bus_factor_otel_and_dashboard(self):
        db = state_db.StateDB(self.db_path)
        db.init_task("T-1", "feat/T-1", track="full", accountable_human="alice", sdd_spec_id="services/auth/service_spec.md")
        db.update_task_state("T-1", phase=4, status="completed")
        db.init_task("T-2", "fix/T-2", track="fast_track", accountable_human="bob")

        metrics_exporter.record_deployment("auth-svc", task_id="T-1", status="succeeded", project_root=self.proj, db_path=self.db_path)
        metrics_exporter.record_deployment("auth-svc", task_id="T-2", status="failed", project_root=self.proj, db_path=self.db_path)

        metrics_exporter.register_competency("auth-svc", "alice", project_root=self.proj, db_path=self.db_path)
        metrics_exporter.register_competency("billing-svc", "alice", project_root=self.proj, db_path=self.db_path)
        metrics_exporter.register_competency("billing-svc", "bob", project_root=self.proj, db_path=self.db_path)

        m = metrics_exporter.compute_metrics(project_root=self.proj, db_path=self.db_path)
        self.assertEqual(m["sdd"]["total_tasks"], 2)
        self.assertEqual(m["sdd"]["completed_tasks"], 1)
        self.assertEqual(m["sdd"]["sdd_task_ratio_pct"], 50.0)
        self.assertEqual(m["dora"]["total_deployments"], 2)
        self.assertEqual(m["dora"]["change_failure_rate_pct"], 50.0)
        self.assertEqual(m["competency"]["spof_count"], 1)
        self.assertEqual(m["competency"]["spof_warnings"][0]["component"], "auth-svc")

        otlp = json.loads(metrics_exporter.export_metrics("otel", project_root=self.proj, db_path=self.db_path))
        metric_names = {x["name"] for x in otlp["resourceMetrics"][0]["scopeMetrics"][0]["metrics"]}
        self.assertIn("ngpowers.dora.lead_time_hours", metric_names)
        self.assertIn("ngpowers.competency.spof_count", metric_names)
        self.assertIn("ngpowers.product.evidence_backed_backlog_pct", metric_names)
        self.assertIn("ngpowers.product.outcome_review_coverage_pct", metric_names)
        self.assertIn("ngpowers.observability.configured_connectors_count", metric_names)
        self.assertIn("evidence_backed_backlog_pct", m["product"])
        self.assertIn("signals_by_source", m["product"])
        self.assertIn("configured_connectors", m["observability"])

        # Multiple outcome reviews on the same completed task must not inflate coverage above distinct count
        db.init_task("T-3", "feat/T-3", track="full", accountable_human="alice")
        db.update_task_state("T-3", phase=4, status="completed")
        db.run_query(
            "INSERT INTO outcome_reviews (review_id, task_id, verdict, reviewed_by) VALUES ('REV-1', 'T-1', 'iterate', 'alice');",
            commit=True,
        )
        db.run_query(
            "INSERT INTO outcome_reviews (review_id, task_id, verdict, reviewed_by) VALUES ('REV-2', 'T-1', 'outcome_verified', 'alice');",
            commit=True,
        )
        m2 = metrics_exporter.compute_metrics(project_root=self.proj, db_path=self.db_path)
        self.assertEqual(m2["sdd"]["completed_tasks"], 2)
        self.assertEqual(m2["product"]["outcome_reviews_count"], 2)
        self.assertEqual(m2["product"]["outcome_review_coverage_pct"], 50.0)

        html_out = os.path.join(self.proj, ".ngpowers", "reports", "metrics.html")
        metrics_exporter.export_metrics("html", output_path=html_out, project_root=self.proj, db_path=self.db_path)
        self.assertTrue(os.path.isfile(html_out))

        dash_path = os.path.join(self.proj, ".ngpowers", "reports", "sdlc_dashboard.html")
        db.export_html_dashboard(dash_path)
        dash_html = Path(dash_path).read_text(encoding="utf-8")
        self.assertIn("DORA Lead Time", dash_html)
        self.assertIn("SDD Coverage / SPOF", dash_html)

    def test_discovery_intent_lite_and_semantic_ontology(self):
        intent_bad = os.path.join(self.proj, "intent_bad.md")
        Path(intent_bad).write_text("# Draft\n* **Accountable Human:** [Name / Role]\n", encoding="utf-8")
        res_bad = validate_purpose.validate_product_intent(intent_bad)
        self.assertFalse(res_bad["passed"])

        intent_ok = os.path.join(self.proj, "intent_ok.md")
        Path(intent_ok).write_text(
            "# Intent-Lite: Cache Auth Tokens\n"
            "* **Accountable Human:** alice\n"
            "## Hypothesis & Problem\nReduce DB load by caching JWT lookups.\n"
            "## KPI\nLatency p99 < 40ms\n"
            "## Acceptance Criteria\nGiven valid JWT, When auth check, Then cache hit < 5ms.\n",
            encoding="utf-8",
        )
        res_ok = validate_purpose.validate_product_intent(intent_ok)
        self.assertTrue(res_ok["passed"], f"Expected valid intent_lite, got {res_ok}")

        # Validate template ONTOLOGY.yml and query ContextProvider
        ont_tmpl = ROOT / "templates" / "ONTOLOGY.yml"
        v_ont = semantic_context.validate_ontology(str(ont_tmpl))
        self.assertTrue(v_ont["passed"], f"Template ONTOLOGY.yml failed validation: {v_ont}")

        Path(self.proj, "ONTOLOGY.yml").write_text(ont_tmpl.read_text(encoding="utf-8"), encoding="utf-8")
        pslc_bridge.emit_ops_feedback(
            incident_id="INC-90", service_id="orders", summary="Cache stampede", project_root=self.proj, db_path=self.db_path
        )
        ctx = semantic_context.ContextProvider(project_root=self.proj, db_path=self.db_path).query(entity="Incident")
        self.assertIn("Incident", ctx["entities"])
        self.assertEqual(len(ctx["knowledge_mesh_nodes"]), 1)

    def test_portfolio_radar_multi_repo_aggregation(self):
        repo_b = os.path.join(self.tmp.name, "repo_b")
        os.makedirs(os.path.join(repo_b, ".ngpowers"), exist_ok=True)
        db_b_path = os.path.join(repo_b, ".ngpowers", "state.db")

        db_a = state_db.StateDB(self.db_path)
        db_a.init_task("A-1", "feat/A-1", accountable_human="alice")
        db_a.run_query("UPDATE tasks SET status = 'blocked' WHERE task_id = 'A-1';", commit=True)

        db_b = state_db.StateDB(db_b_path)
        db_b.init_task("B-1", "feat/B-1", accountable_human="bob")
        metrics_exporter.register_competency("gateway", "bob", project_root=repo_b, db_path=db_b_path)

        radar = portfolio_radar.scan_portfolio(repo_paths=[self.proj, repo_b])
        self.assertEqual(radar["repo_count"], 2)
        self.assertEqual(radar["blocker_count"], 1)
        self.assertEqual(radar["blockers"][0]["blocker_id"], "A-1")
        self.assertEqual(radar["blockers"][0]["owner"], "alice")
        self.assertIn("blocked_days", radar["blockers"][0])
        self.assertEqual(radar["total_spof_warnings"], 1)

    def test_metrics_cli_export_format_otel_with_json_flag(self):
        proc = subprocess.run(
            [sys.executable, "-m", "ngpowers.ops.metrics_exporter", "export", "--format", "otel", "--json"],
            cwd=self.proj,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        otlp = json.loads(proc.stdout)
        self.assertIn("resourceMetrics", otlp)
        metric_names = {x["name"] for x in otlp["resourceMetrics"][0]["scopeMetrics"][0]["metrics"]}
        self.assertIn("ngpowers.dora.lead_time_hours", metric_names)
        self.assertIn("ngpowers.dora.deployment_rework_rate_pct", metric_names)
        self.assertIn("ngpowers.dora.failed_deployment_recovery_time_hours", metric_names)

    def test_feature_report_integrity_warning_and_filename_sanitization(self):
        db = state_db.StateDB(self.db_path)
        db.init_task("TASK-P0", "feat/TASK-P0", track="full")
        db.add_vulnerability("TASK-P0", "medium", "app.py", 10, "False positive test")
        vid = db.get_vulnerabilities("TASK-P0")[0]["id"]
        db.mitigate_vulnerability(vid, status="false_positive")

        rep = db.get_feature_report("TASK-P0")["feature_report"]
        self.assertEqual(rep["gate_verdict"], "PASSED")
        self.assertEqual(rep["gate_scope"], "defects_and_vulns_only")
        self.assertFalse(rep["is_phase_verified"])
        self.assertEqual(rep["lifecycle_readiness"], "INCOMPLETE_PHASE")

        en_out = os.path.join(self.proj, ".ngpowers", "reports", "p0_en.html")
        db.export_feature_html_report("TASK-P0", output_path=en_out, lang="en")
        en_html = Path(en_out).read_text(encoding="utf-8")
        self.assertNotIn("{t[", en_html)
        self.assertIn("Handoff Timeline", en_html)
        self.assertIn("1 False Positive", en_html)
        self.assertIn("warning-banner", en_html)
        self.assertIn("validate-verify", en_html)

        ru_out = os.path.join(self.proj, ".ngpowers", "reports", "p0_ru.html")
        db.export_feature_html_report("TASK-P0", output_path=ru_out, lang="ru")
        ru_html = Path(ru_out).read_text(encoding="utf-8")
        self.assertNotIn("{t[", ru_html)
        self.assertIn("Handoff Timeline (Передача ответственности)", ru_html)
        self.assertIn("1 Ложнополож.", ru_html)

        # Defense-in-depth: filename token sanitizer neutralizes traversal chars,
        # and export_feature_html_report rejects unsafe task_ids via get_artifact_dir.
        from ngpowers.core.state_db_reports import _safe_filename_token
        self.assertEqual(_safe_filename_token("TASK/../../bad"), "TASK_.._.._bad")
        self.assertEqual(_safe_filename_token("../../.."), "unknown")
        self.assertEqual(_safe_filename_token("TASK 1:2\\3"), "TASK_1_2_3")
        db.run_query(
            "INSERT INTO tasks (task_id, branch_name, current_phase, status) VALUES (?, ?, ?, ?);",
            ("TASK/../../bad", "feat/bad", 0, "active"),
            commit=True,
        )
        with self.assertRaises(ValueError):
            db.export_feature_html_report("TASK/../../bad", lang="en")
        db.close()

    def test_dashboard_offline_empty_data_ru_i18n_and_metrics_warning(self):
        # Empty DB must show N/A instead of 100%/0% and never reference external CDN
        db = state_db.StateDB(self.db_path)
        stats = db.get_analytics_stats()["sdlc_analytics"]
        self.assertFalse(stats["has_task_data"])
        self.assertIsNone(stats["completion_rate_percent"])

        empty_dash = os.path.join(self.proj, ".ngpowers", "reports", "empty_dash.html")
        db.export_html_dashboard(empty_dash, lang="en")
        empty_html = Path(empty_dash).read_text(encoding="utf-8")
        self.assertNotIn("cdn.jsdelivr.net", empty_html)
        self.assertNotIn("chart.js", empty_html.lower())
        self.assertIn("0 (N/A)", empty_html)
        self.assertIn("N/A / N/A", empty_html)

        # RU locale translates modal tabs, status badges, and DORA/SDD cards
        db.init_task("T-RU", "feat/T-RU", track="full", status="planned")
        ru_dash = os.path.join(self.proj, ".ngpowers", "reports", "ru_dash.html")
        db.export_html_dashboard(ru_dash, lang="ru")
        ru_html = Path(ru_dash).read_text(encoding="utf-8")
        self.assertIn("Передачи (Handoff)", ru_html)
        self.assertIn("Безопасность CISO", ru_html)
        self.assertIn("Дефекты QA", ru_html)
        self.assertIn("Артефакты", ru_html)
        self.assertIn("Запланировано", ru_html)
        self.assertIn("Покрытие SDD / SPOF", ru_html)
        self.assertIn("Частота деплоев / CFR", ru_html)

        # Non-standard DB path works cleanly and metrics error renders visible warning banner
        alt_db_path = os.path.join(self.tmp.name, "external_state.db")
        with state_db.StateDB(alt_db_path) as alt_db:
            alt_out = os.path.join(self.tmp.name, "alt_dash.html")
            alt_db.export_html_dashboard(alt_out, lang="en")
            self.assertTrue(os.path.isfile(alt_out))

        from unittest.mock import patch
        with patch.object(metrics_exporter, "compute_metrics", side_effect=OSError("simulated boom")):
            warn_out = os.path.join(self.proj, ".ngpowers", "reports", "warn_dash.html")
            db.export_html_dashboard(warn_out, lang="en")
            warn_html = Path(warn_out).read_text(encoding="utf-8")
            self.assertIn("warning-banner", warn_html)
            self.assertIn("simulated boom", warn_html)

        # Unified completed_tasks: phase=4 with status!='completed' must NOT count as completed
        db.init_task("T-P4", "feat/T-P4", track="full")
        db.update_phase("T-P4", 4, status="in_progress")
        stats_p4 = db.get_analytics_stats()["sdlc_analytics"]
        self.assertEqual(stats_p4["total_tasks"], 1)
        self.assertEqual(stats_p4["completed_tasks"], 0)
        self.assertEqual(stats_p4["completion_rate_percent"], 0.0)
        db.close()

    def test_state_db_cli_missing_task_exits_nonzero(self):
        for subcmd in ("report", "export-feature-report"):
            proc = subprocess.run(
                [sys.executable, "-m", "ngpowers.core.state_db", "--db", self.db_path, subcmd, "--task", "NOPE-999"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            self.assertEqual(proc.returncode, 1, f"{subcmd} should fail-closed with exit 1: {proc.stdout}")
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["status"], "error")

    def test_metrics_5_dora_rework_fdrt_empty_flags_and_cli_args(self):
        empty = metrics_exporter.compute_metrics(project_root=self.proj, db_path=self.db_path)
        self.assertFalse(empty["dora"]["has_lead_time_data"])
        self.assertFalse(empty["dora"]["has_deployment_data"])
        self.assertFalse(empty["dora"]["has_incident_data"])
        self.assertFalse(empty["dora"]["has_failed_deploy_recovery_data"])
        self.assertFalse(empty["sdd"]["has_task_data"])
        empty_html = metrics_exporter.to_html_report(empty)
        self.assertIn("Deployment Rework Rate (%)", empty_html)
        self.assertIn("Failed Deploy Recovery (hrs)", empty_html)
        self.assertIn(">N/A<", empty_html)

        # CLI --project-root, --db, and --trigger-type
        alt_dir = os.path.join(self.tmp.name, "alt_proj")
        os.makedirs(alt_dir, exist_ok=True)
        alt_db = os.path.join(alt_dir, "custom.db")
        state_db.StateDB(alt_db).close()

        from ngpowers.ops.deployments_repo import record_deployment_unified
        record_deployment_unified(
            "orders-svc",
            environment="prod",
            status="failed",
            trigger_type="deploy",
            deployed_at="2026-12-01 10:00:00",
            project_root=alt_dir,
            db_path=alt_db,
        )
        record_deployment_unified(
            "orders-svc",
            environment="prod",
            status="succeeded",
            trigger_type="hotfix",
            deployed_at="2026-12-01 12:00:00",
            project_root=alt_dir,
            db_path=alt_db,
        )
        with state_db.StateDB(alt_db) as db:
            db.run_query(
                "INSERT INTO incidents (incident_id, service_id, suspected_passport_id, created_at, resolved_at) "
                "VALUES ('INC-1', 'orders-svc', 'PASS-1', '2026-12-01 10:00:00', '2026-12-01 14:00:00');",
                commit=True,
            )

        proc_rec = subprocess.run(
            [
                sys.executable, "-m", "ngpowers.ops.metrics_exporter",
                "record-deploy",
                "--service", "orders-svc",
                "--env", "prod",
                "--status", "rolled_back",
                "--trigger-type", "rollback",
                "--project-root", alt_dir,
                "--db", alt_db,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(proc_rec.returncode, 0, proc_rec.stderr)

        proc_exp = subprocess.run(
            [
                sys.executable, "-m", "ngpowers.ops.metrics_exporter",
                "export", "--format", "json", "--project-root", alt_dir, "--db", alt_db,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(proc_exp.returncode, 0, proc_exp.stderr)
        m = json.loads(proc_exp.stdout)
        self.assertTrue(m["dora"]["has_deployment_data"])
        self.assertTrue(m["dora"]["has_incident_data"])
        self.assertTrue(m["dora"]["has_failed_deploy_recovery_data"])
        self.assertEqual(m["dora"]["rework_deployments"], 2)
        self.assertEqual(m["dora"]["deployment_rework_rate_pct"], 66.7)
        # FDRT samples: deploy failure->hotfix (2.0h) + deployment-linked incident (4.0h) => avg 3.0h
        self.assertEqual(m["dora"]["failed_deployment_recovery_time_hours"], 3.0)

    def test_metrics_exporter_matches_state_db_planning_status_filtering(self):
        with state_db.StateDB(self.db_path) as db:
            db.init_task("T-PLAN", "feat/plan", status="planned")
            db.init_task("T-ACT", "feat/act", status="in_progress")
            db.init_task("T-DONE", "feat/done", status="completed")
            stats = db.get_analytics_stats()["sdlc_analytics"]

        m = metrics_exporter.compute_metrics(project_root=self.proj, db_path=self.db_path)
        self.assertEqual(stats["total_tasks"], 2)
        self.assertEqual(stats["completed_tasks"], 1)
        self.assertEqual(stats["planned_items"], 1)
        self.assertEqual(m["sdd"]["total_tasks"], stats["total_tasks"])
        self.assertEqual(m["sdd"]["completed_tasks"], stats["completed_tasks"])
        self.assertEqual(m["sdd"]["planned_tasks"], stats["planned_items"])


if __name__ == "__main__":
    unittest.main()

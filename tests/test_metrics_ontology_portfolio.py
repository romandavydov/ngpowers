import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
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
        Path(intent_bad).write_text("# Draft\n* **Ответственный владелец (Accountable Human):** [Имя / Роль]\n", encoding="utf-8")
        res_bad = validate_purpose.validate_product_intent(intent_bad)
        self.assertFalse(res_bad["passed"])

        intent_ok = os.path.join(self.proj, "intent_ok.md")
        Path(intent_ok).write_text(
            "# Intent-Lite: Cache Auth Tokens\n"
            "* **Ответственный владелец (Accountable Human):** alice\n"
            "## Гипотеза и проблема\nReduce DB load by caching JWT lookups.\n"
            "## KPI\nLatency p99 < 40ms\n"
            "## Acceptance Criteria\nДано valid JWT, Когда auth check, Тогда cache hit < 5ms.\n",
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


if __name__ == "__main__":
    unittest.main()

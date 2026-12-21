import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import ngpowers.sdlc.backlog_engine as be
from ngpowers.ops import metrics_exporter
from ngpowers.ops import pslc_bridge
from ngpowers.specs import validate_purpose
from ngpowers.core.state_db import StateDB


class TestProductOwnerBacklog(unittest.TestCase):
    def _init_temp_project(self, tmp: str, depth: str = "standard"):
        ng_dir = os.path.join(tmp, ".ngpowers")
        sig_dir = os.path.join(tmp, "docs", "signals")
        os.makedirs(ng_dir, exist_ok=True)
        os.makedirs(sig_dir, exist_ok=True)
        cfg = {
            "version": "2.0",
            "profile": {"lifecycle_scope": "e2e", "pdlc_depth": depth},
            "product": {
                "scoring_model": "hybrid",
                "weights": {"value": 0.4, "engagement": 0.3, "quality": 0.3},
                "require_evidence_for_promotion": True,
                "outcome_review_after_days": 14,
            },
        }
        with open(os.path.join(ng_dir, "config.yml"), "w", encoding="utf-8") as f:
            yaml.safe_dump(cfg, f)
        with open(os.path.join(sig_dir, "ux.csv"), "w", encoding="utf-8") as f:
            f.write("service_id,category,severity,summary\ncheckout,ux_friction,high,42% drop-off on address validation step\n")
        db_path = os.path.join(ng_dir, "state.db")
        StateDB(db_path)
        return db_path

    def test_full_po_discovery_to_promote_and_outcome_review_loop(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = self._init_temp_project(tmp, depth="standard")

            # 1. PSLC emits incident feedback -> automatically creates product_signal
            fb = pslc_bridge.emit_ops_feedback(
                incident_id="INC-PO-42",
                service_id="checkout",
                category="reliability_risk",
                summary="Timeout spikes during checkout confirmation",
                project_root=tmp,
                db_path=db_path,
            )
            self.assertIn("product_signal_id", fb)

            # 2. Ingest all signals (local CSV + PSLC)
            ing = be.ingest_signals(service_id="checkout", project_root=tmp, db_path=db_path)
            self.assertGreaterEqual(ing["total_collected"], 2)
            sigs = be.list_signals(service_id="checkout", project_root=tmp, db_path=db_path)["signals"]
            sig_ids = [s["signal_id"] for s in sigs]

            # 3. Create OST opportunity linked to signals
            opp = be.add_opportunity(
                outcome_metric="Checkout Conversion Rate +8%",
                title="Eliminate checkout confirmation drop-off and timeouts",
                service_id="checkout",
                linked_signal_ids=sig_ids[:2],
                project_root=tmp,
                db_path=db_path,
            )
            self.assertEqual(len(opp["linked_signal_ids"]), 2)

            # 4. Add validated quick-win, unvalidated hypothesis, and money-pit item
            qw = be.add_backlog_item(
                title="Add resilient checkout retry & instant address autocomplete",
                service_id="checkout",
                category="value",
                opportunity_id=opp["opportunity_id"],
                appetite="S",
                reach=500,
                impact=2.0,
                confidence=0.85,
                effort=1.0,
                value_lift=9.0,
                engagement_lift=8.0,
                quality_lift=8.0,
                target_kpi="Checkout conversion >= 62%, p99 < 250ms",
                project_root=tmp,
                db_path=db_path,
            )
            self.assertFalse(qw["unvalidated_hypothesis"])
            self.assertEqual(qw["scores"]["quadrant"], "quick_win")

            unval = be.add_backlog_item(
                title="Speculative AI mascot animation on footer",
                service_id="checkout",
                category="engagement",
                appetite="L",
                evidence_refs=[],
                reach=20,
                impact=0.5,
                confidence=0.9,
                effort=6.0,
                value_lift=2.0,
                engagement_lift=3.0,
                quality_lift=1.0,
                project_root=tmp,
                db_path=db_path,
            )
            self.assertTrue(unval["unvalidated_hypothesis"])
            self.assertEqual(unval["status"], "needs_validation")
            self.assertLessEqual(unval["scores"]["effective_confidence"], 0.5)
            self.assertEqual(unval["scores"]["quadrant"], "money_pit")

            # 5. Prioritize ranks quick_win above money_pit and flags pruning candidate
            prio = be.prioritize_backlog(service_id="checkout", project_root=tmp, db_path=db_path)
            self.assertEqual(prio["ranked_backlog"][0]["item_id"], qw["item_id"])
            self.assertTrue(any(p["item_id"] == unval["item_id"] for p in prio["pruning_candidates"]))

            # 6. Evidence Gate enforces POL-PROD-001 in standard track
            blocked_no_hitl = be.promote_backlog_item(item_id=qw["item_id"], project_root=tmp, db_path=db_path)
            self.assertEqual(blocked_no_hitl["status"], "blocked")
            self.assertEqual(blocked_no_hitl["policy_id"], "POL-GOV-001")

            blocked_unval = be.promote_backlog_item(
                item_id=unval["item_id"], approver="alice-po", project_root=tmp, db_path=db_path
            )
            self.assertEqual(blocked_unval["status"], "blocked")
            self.assertEqual(blocked_unval["policy_id"], "POL-PROD-001")

            # Explicit experiment override works
            allowed_exp = be.promote_backlog_item(
                item_id=unval["item_id"], approver="alice-po", allow_experiment=True, project_root=tmp, db_path=db_path
            )
            self.assertEqual(allowed_exp["status"], "promoted")
            self.assertEqual(allowed_exp["track"], "full")
            self.assertEqual(allowed_exp["recommended_next_skill"], "ngpowers-decompose")

            # 7. Approve & Promote validated quick-win (appetite="S") -> routes automatically to lite track
            app = be.approve_backlog_item(item_id=qw["item_id"], approver="alice-po", project_root=tmp, db_path=db_path)
            self.assertEqual(app["status"], "approved")

            promo = be.promote_backlog_item(item_id=qw["item_id"], project_root=tmp, db_path=db_path)
            self.assertEqual(promo["status"], "promoted")
            self.assertEqual(promo["track"], "lite")
            purpose_abs = os.path.join(tmp, promo["purpose_path"])
            self.assertTrue(os.path.isfile(purpose_abs))
            val_res = validate_purpose.validate_purpose(purpose_abs)
            self.assertTrue(val_res.get("passed"), f"Generated purpose.md failed validation: {val_res}")

            # 8. Simulate deployment & Post-Release Outcome Review -> iterate creates follow-up item
            metrics_exporter.record_deployment(
                service_id="checkout", task_id=promo["task_id"], environment="prod", status="succeeded",
                project_root=tmp, db_path=db_path,
            )
            due = be.get_outcome_reviews_due(include_recent=True, project_root=tmp, db_path=db_path)
            self.assertTrue(any(d["task_id"] == promo["task_id"] for d in due["due_reviews"]))

            rev = be.record_outcome_review(
                task_id=promo["task_id"],
                verdict="iterate",
                reviewer="alice-po",
                observed_kpi={"conversion_pct": 57.5, "p99_ms": 210},
                notes="Latency target met, mobile autocomplete still needs keyboard polish",
                create_followup=True,
                project_root=tmp,
                db_path=db_path,
            )
            self.assertEqual(rev["verdict"], "iterate")
            self.assertTrue(rev["follow_up_item_id"].startswith("BL-"))

            # 9. Export Russian Markdown & verify metrics_exporter product block
            exp = be.export_product_markdown(project_root=tmp, db_path=db_path)
            self.assertTrue(os.path.isfile(os.path.join(tmp, exp["backlog_file"])))
            self.assertTrue(os.path.isfile(os.path.join(tmp, exp["ost_file"])))

            m = metrics_exporter.compute_metrics(project_root=tmp, db_path=db_path)
            self.assertIn("product", m)
            self.assertGreaterEqual(m["product"]["outcome_reviews_count"], 1)

    def test_evidence_gate_is_advisory_in_lite_depth(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = self._init_temp_project(tmp, depth="lite")
            unval = be.add_backlog_item(
                title="Quick copy experiment on onboarding banner",
                service_id="web",
                appetite="XS",
                evidence_refs=[],
                project_root=tmp,
                db_path=db_path,
            )
            promo = be.promote_backlog_item(
                item_id=unval["item_id"], approver="solo-founder", project_root=tmp, db_path=db_path
            )
            self.assertEqual(promo["status"], "promoted")
            self.assertTrue(any("advisory" in w.lower() for w in promo["warnings"]))

    def test_auto_detect_and_zero_friction_setup(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, ".ngpowers"), exist_ok=True)
            with open(os.path.join(tmp, "docker-compose.yml"), "w", encoding="utf-8") as f:
                f.write(
                    "services:\n"
                    "  prometheus:\n    image: prom/prometheus:latest\n"
                    "  grafana:\n    image: grafana/grafana:latest\n"
                    "  loki:\n    image: grafana/loki:latest\n"
                )
            det1 = be.setup_product_and_observability(detect_only=True, project_root=tmp)
            self.assertTrue(det1["needs_setup"])
            self.assertFalse(det1["product_context_exists"])
            self.assertFalse(det1["observability_configured"])
            self.assertTrue(det1["detected_observability"]["prometheus"]["detected"])
            self.assertTrue(det1["detected_observability"]["grafana"]["detected"])
            self.assertTrue(det1["detected_observability"]["loki"]["detected"])

            applied = be.setup_product_and_observability(
                detect_only=False,
                owner="alice-po",
                north_star="WAU completing core workflow >= 500",
                prometheus_url="http://localhost:9090",
                grafana_url="http://localhost:3000",
                project_root=tmp,
            )
            self.assertTrue(applied["product_context_created"])
            self.assertTrue(applied["observability_configured"])
            self.assertEqual(sorted(applied["enabled_connectors"]), ["grafana", "prometheus"])
            self.assertTrue(os.path.isfile(os.path.join(tmp, "docs", "product", "product_context.md")))
            self.assertTrue(os.path.isdir(os.path.join(tmp, "docs", "signals")))

            det2 = be.setup_product_and_observability(detect_only=True, project_root=tmp)
            self.assertFalse(det2["needs_setup"])
            self.assertTrue(det2["product_context_exists"])
            self.assertTrue(det2["observability_configured"])

    def test_doctor_product_discovery_skip_observability_hint_and_ok(self):
        import io
        import contextlib
        from ngpowers.cli import main as cli_main

        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, ".ngpowers"), exist_ok=True)
            with open(os.path.join(tmp, ".ngpowers", "config.yml"), "w", encoding="utf-8") as f:
                f.write("version: '2.0'\n")

            # Create product_context.md without finalizing observability
            be.setup_product_and_observability(detect_only=False, project_root=tmp)
            buf1 = io.StringIO()
            with contextlib.redirect_stdout(buf1):
                cli_main.run_doctor(target_dir=tmp, as_json=True)
            rep1 = json.loads(buf1.getvalue())
            po1 = next(c for c in rep1["checks"] if c["check"] == "product_discovery_readiness")
            self.assertEqual(po1["status"], "warning")
            self.assertTrue(po1["product_context_exists"])
            self.assertFalse(po1["observability_configured"])
            self.assertTrue(po1["needs_setup"])
            self.assertIn("--skip-observability", po1["action_hint"])

            # Finalize onboarding via skip_observability=True
            be.setup_product_and_observability(
                detect_only=False,
                skip_observability=True,
                project_root=tmp,
            )
            buf2 = io.StringIO()
            with contextlib.redirect_stdout(buf2):
                cli_main.run_doctor(target_dir=tmp, as_json=True)
            rep2 = json.loads(buf2.getvalue())
            po2 = next(c for c in rep2["checks"] if c["check"] == "product_discovery_readiness")
            self.assertEqual(po2["status"], "ok")
            self.assertFalse(po2["needs_setup"])
            self.assertTrue(po2["observability_configured"])


if __name__ == "__main__":
    unittest.main()

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ngpowers.sdlc import flow_engine
from ngpowers.core import state_db


class TestFlowEngine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ngp_flow_")
        self.addCleanup(self.tmp.cleanup)
        self.proj = os.path.join(self.tmp.name, "proj")
        os.makedirs(os.path.join(self.proj, ".ngpowers", "flows"), exist_ok=True)
        self.db_path = os.path.join(self.proj, ".ngpowers", "state.db")
        state_db.StateDB(self.db_path).close()

    def test_load_flow_definition_custom_and_invalid(self):
        # Invalid custom YAML without 'nodes' is skipped -> raises FileNotFoundError for unknown flow
        Path(self.proj, ".ngpowers", "flows", "broken.yaml").write_text("name: broken\n", encoding="utf-8")
        with self.assertRaises(FileNotFoundError):
            flow_engine.load_flow_definition("broken", project_root=self.proj)

        # Valid custom flow overrides templates
        Path(self.proj, ".ngpowers", "flows", "mini.yaml").write_text(
            "version: '2.1'\n"
            "initial_node: start\n"
            "nodes:\n"
            "  start:\n"
            "    type: ai_executor\n"
            "    skill: ngpowers-coder\n"
            "    on_success: gate\n"
            "  gate:\n"
            "    type: human_gate\n"
            "    on_success: finish\n"
            "  finish:\n"
            "    type: ai_executor\n",
            encoding="utf-8",
        )
        loaded = flow_engine.load_flow_definition("mini", project_root=self.proj)
        self.assertEqual(loaded["initial_node"], "start")

    def test_full_lifecycle_console_bundles_and_db_persistence(self):
        Path(self.proj, ".ngpowers", "flows", "mini.yaml").write_text(
            "version: '2.1'\n"
            "initial_node: start\n"
            "nodes:\n"
            "  start:\n"
            "    type: ai_executor\n"
            "    skill: ngpowers-coder\n"
            "    on_success: gate\n"
            "  gate:\n"
            "    type: human_gate\n"
            "    on_success: finish\n"
            "  finish:\n"
            "    type: ai_executor\n",
            encoding="utf-8",
        )

        # Omit db_path so project_root drives DB resolution
        eng = flow_engine.FlowEngine(project_root=self.proj)
        started = eng.start_run("mini", "TASK-1", initial_context={"note": "привет"})
        run_id = started["run_id"]
        bundle = Path(started["run_console_dir"])

        # Verify Run Console artifacts.json preserves UTF-8 and initial_context
        art_raw = (bundle / "artifacts.json").read_text(encoding="utf-8")
        self.assertIn("привет", art_raw)
        self.assertEqual(json.loads(art_raw), {"note": "привет"})
        self.assertEqual((bundle / "summary.md").read_text(encoding="utf-8"), "Flow started")

        # Verify flow_runs and flow_node_history persisted (kills commit=True -> False)
        row = eng._get_run_row(run_id)
        self.assertEqual(row["context"], {"note": "привет"})
        hist = eng.db.run_query(
            "SELECT status, artifacts_json FROM flow_node_history WHERE run_id = ? AND node_id = 'start';",
            (run_id,),
            fetch_all=False,
        )
        self.assertIsNotNone(hist)
        self.assertEqual(hist[0], "ENTERED")
        self.assertEqual(json.loads(hist[1]), {"note": "привет"})

        # Advance with empty summary -> default "Node succeeded" in history, fallback summary.md, and "Transitioned"
        s1 = eng.advance(run_id, summary="", artifacts={"step": 1})
        self.assertEqual(s1["current_node"], "gate")
        self.assertEqual(s1["status"], "WAITING_HUMAN")

        start_summary_md = (bundle / "summary.md").read_text(encoding="utf-8")
        self.assertIn("Node `start` state: `SUCCEEDED`", start_summary_md)

        h_start = eng.db.run_query(
            "SELECT status, summary FROM flow_node_history WHERE run_id = ? AND node_id = 'start';",
            (run_id,),
            fetch_all=False,
        )
        self.assertEqual(h_start, ("SUCCEEDED", "Node succeeded"))

        h_gate = eng.db.run_query(
            "SELECT summary FROM flow_node_history WHERE run_id = ? AND node_id = 'gate';",
            (run_id,),
            fetch_all=False,
        )
        self.assertEqual(h_gate, ("Transitioned",))

        # Agent blocked on human_gate; human passes -> finish -> COMPLETED persisted in DB
        self.assertEqual(eng.advance(run_id, actor="agent")["status"], "WAITING_HUMAN")
        s2 = eng.advance(run_id, actor="human", summary="LGTM")
        self.assertEqual(s2["current_node"], "finish")
        done = eng.advance(run_id, summary="All done")
        self.assertEqual(done["status"], "COMPLETED")
        self.assertEqual(eng._get_run_row(run_id)["status"], "COMPLETED")
        # Advancing an already COMPLETED run returns COMPLETED idempotently
        self.assertEqual(eng.advance(run_id)["status"], "COMPLETED")


if __name__ == "__main__":
    unittest.main()

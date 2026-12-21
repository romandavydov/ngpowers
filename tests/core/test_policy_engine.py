import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ngpowers.core import policy_engine
from ngpowers.core import state_db


class TestPolicyEngine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ngp_pol_")
        self.addCleanup(self.tmp.cleanup)
        self.proj = os.path.join(self.tmp.name, "proj")
        os.makedirs(os.path.join(self.proj, ".ngpowers", "policies"), exist_ok=True)
        self.db_path = os.path.join(self.proj, ".ngpowers", "state.db")
        state_db.StateDB(self.db_path).close()

    def test_compute_entry_hash_deterministic_and_utf8_audit_chain(self):
        # Unsorted dict keys must produce identical hash (kills sort_keys=True -> False)
        h1 = policy_engine._compute_entry_hash("GENESIS", "2026-01-01T00:00:00Z", "ev", {"b": 2, "a": "café"})
        h2 = policy_engine._compute_entry_hash("GENESIS", "2026-01-01T00:00:00Z", "ev", {"a": "café", "b": 2})
        self.assertEqual(h1, h2)

        # Missing audit log is valid with 0 entries (kills line 96 True -> False)
        empty = policy_engine.verify_audit_chain(project_root=self.proj)
        self.assertTrue(empty["valid"])
        self.assertEqual(empty["entries"], 0)

        # Append two UTF-8 events and check raw file keeps non-ASCII UTF-8 unescaped (kills ensure_ascii=False -> True)
        r1 = policy_engine.append_audit_event("e1", {"msg": "naïve"}, project_root=self.proj)
        r2 = policy_engine.append_audit_event("e2", {"msg": "résumé"}, project_root=self.proj)
        self.assertEqual(r2["prev_hash"], r1["hash"])

        audit_file = Path(self.proj, ".ngpowers", "audit.jsonl")
        raw = audit_file.read_text(encoding="utf-8")
        self.assertIn("naïve", raw)
        self.assertTrue(policy_engine.verify_audit_chain(project_root=self.proj)["valid"])

        # Tamper prev_hash on line 2 -> prev_hash mismatch (kills line 112 False -> True)
        lines = raw.splitlines()
        rec2 = json.loads(lines[1])
        rec2["prev_hash"] = "0" * 64
        lines[1] = json.dumps(rec2, ensure_ascii=False)
        audit_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        bad_prev = policy_engine.verify_audit_chain(project_root=self.proj)
        self.assertFalse(bad_prev["valid"])
        self.assertEqual(bad_prev["reason"], "prev_hash mismatch")

        # Invalid JSON line -> Invalid JSON error (kills line 109 False -> True)
        audit_file.write_text("{broken json\n", encoding="utf-8")
        bad_json = policy_engine.verify_audit_chain(project_root=self.proj)
        self.assertFalse(bad_json["valid"])
        self.assertIn("Invalid JSON", bad_json["reason"])

    def test_load_and_filter_applicable_policies_strictly(self):
        # Custom policy file with valid policy, invalid non-dict entry, and missing policy_id
        custom_yml = Path(self.proj, ".ngpowers", "policies", "custom.yml")
        custom_yml.write_text(
            "policies:\n"
            "  - not_a_dict\n"
            "  - title: missing_id\n"
            "  - policy_id: POL-CUSTOM-STRICT\n"
            "    pep_points: [deploy]\n"
            "    environments: [prod]\n"
            "    tracks: [strict]\n",
            encoding="utf-8",
        )
        # Configure profile pdlc_depth = lite
        Path(self.proj, ".ngpowers", "profile.yml").write_text(
            'version: "1.0"\npdlc_depth: "lite"\n', encoding="utf-8"
        )

        loaded = policy_engine.load_policies(project_root=self.proj)
        ids = {p["policy_id"] for p in loaded}
        self.assertIn("POL-CUSTOM-STRICT", ids)

        # Exact match on stage + env + track -> included
        matched = policy_engine.get_applicable_policies(
            "deploy", component="payments", env="prod", track="strict", project_root=self.proj
        )
        custom_hits = [p for p in matched if p["policy_id"] == "POL-CUSTOM-STRICT"]
        self.assertEqual(len(custom_hits), 1)
        self.assertEqual(custom_hits[0]["component"], "payments")

        # Mismatch on ANY single dimension (env, track, or stage) MUST exclude POL-CUSTOM-STRICT (kills line 172 and -> or)
        wrong_env = policy_engine.get_applicable_policies("deploy", env="local", track="strict", project_root=self.proj)
        self.assertFalse(any(p["policy_id"] == "POL-CUSTOM-STRICT" for p in wrong_env))

        wrong_track = policy_engine.get_applicable_policies("deploy", env="prod", track="lite", project_root=self.proj)
        self.assertFalse(any(p["policy_id"] == "POL-CUSTOM-STRICT" for p in wrong_track))

        wrong_stage = policy_engine.get_applicable_policies("design", env="prod", track="strict", project_root=self.proj)
        self.assertFalse(any(p["policy_id"] == "POL-CUSTOM-STRICT" for p in wrong_stage))

        # track=None falls back to profile pdlc_depth ("lite"), so strict-only policy is excluded
        from_profile = policy_engine.get_applicable_policies("deploy", env="prod", track=None, project_root=self.proj)
        self.assertFalse(any(p["policy_id"] == "POL-CUSTOM-STRICT" for p in from_profile))

    def test_evaluate_policy_and_risk_acceptance_and_hooks(self):
        Path(self.proj, ".ngpowers", "config.yml").write_text(
            'version: "2.0"\n'
            'governance:\n'
            '  fail_mode: "closed"\n'
            '  external_policy_hooks:\n'
            '    - name: ok-cli\n'
            '      type: cli\n'
            f'      command: \'{sys.executable} -c "print(\\\"hook-ok\\\")"\'\n',
            encoding="utf-8",
        )

        # Passing check -> ALLOW
        ok = policy_engine.evaluate_policy("POL-QUAL-001", passed=True, task_id="T-1", project_root=self.proj)
        self.assertEqual(ok["decision"], "ALLOW")

        # Failing check in closed mode -> BLOCK
        blk = policy_engine.evaluate_policy("POL-QUAL-001", passed=False, details="cov 50%", task_id="T-1", project_root=self.proj)
        self.assertEqual(blk["decision"], "BLOCK")

        # Risk acceptance unlocks ALLOW_WITH_RISK_ACCEPTANCE
        policy_engine.resolve_violation_fork(
            "POL-QUAL-001",
            "risk_acceptance",
            task_id="T-1",
            risk_owner="lead",
            justification="temporary",
            expires_at="2099-12-31",
            project_root=self.proj,
        )
        acc = policy_engine.evaluate_policy("POL-QUAL-001", passed=False, details="cov 50%", task_id="T-1", project_root=self.proj)
        self.assertEqual(acc["decision"], "ALLOW_WITH_RISK_ACCEPTANCE")

        # External CLI hook dispatched cleanly
        hook_res = policy_engine.dispatch_external_hooks({"event": "test"}, project_root=self.proj)
        self.assertEqual(len(hook_res), 1)
        self.assertTrue(hook_res[0]["ok"])
        self.assertIn("hook-ok", hook_res[0]["stdout"])


if __name__ == "__main__":
    unittest.main()

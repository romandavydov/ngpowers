import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from ngpowers.sdlc import context_slice
from ngpowers.sdlc import hygiene
from ngpowers.sdlc import learn_context
from ngpowers.sdlc import worktree_fs
import ngpowers.cli.main as ngpowers_cli
from ngpowers.core import policy_engine
from ngpowers.sdlc import repo_skeletonizer
from ngpowers.cli import run_compact
from ngpowers.ops import service_lifecycle
from ngpowers.core import state_db
from ngpowers.core import task_lifecycle
from ngpowers.specs import validate_spec
from ngpowers.sdlc.archive_task import archive_task


class TestAuditDedupAndHygiene(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ngp_hyg_")
        self.addCleanup(self.tmp.cleanup)
        self.repo = os.path.join(self.tmp.name, "repo")
        os.makedirs(os.path.join(self.repo, ".ngpowers"), exist_ok=True)

    def test_service_upsert_dedup_audit_event(self):
        db_path = os.path.join(self.repo, ".ngpowers", "state.db")
        service_lifecycle.upsert_service("orders", owner="team-a", tier="tier1_high", project_root=self.repo, db_path=db_path)
        service_lifecycle.upsert_service("orders", owner="team-a", tier="tier1_high", project_root=self.repo, db_path=db_path)
        service_lifecycle.upsert_service("orders", owner="team-a", tier="tier1_high", project_root=self.repo, db_path=db_path)

        audit_file = os.path.join(self.repo, ".ngpowers", "audit.jsonl")
        lines = [ln for ln in Path(audit_file).read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertEqual(len(lines), 1)

        # Updating a meaningful field appends exactly 1 new event
        service_lifecycle.upsert_service("orders", owner="team-b", tier="tier1_high", project_root=self.repo, db_path=db_path)
        lines2 = [ln for ln in Path(audit_file).read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertEqual(len(lines2), 2)

    def test_log_rotation_empty_worktree_prune_and_memory_bank_refresh(self):
        # Log rotation preserves valid audit hash chain
        audit_file = os.path.join(self.repo, ".ngpowers", "audit.jsonl")
        with open(audit_file, "w", encoding="utf-8") as f:
            f.write("x" * 2048)
        gz = hygiene.rotate_jsonl_if_needed(audit_file, max_bytes=512)
        self.assertIsNotNone(gz)
        self.assertTrue(os.path.isfile(gz))
        self.assertEqual(os.path.getsize(audit_file), 0)

        policy_engine.append_audit_event("test_event", {"ok": True}, project_root=self.repo)
        self.assertTrue(policy_engine.verify_audit_chain(project_root=self.repo)["valid"])

        # Empty worktree dir pruning skips active git worktrees and build/cache trees
        empty_wt = os.path.join(self.repo, ".ngpowers", "workspaces", "feat", "stale-empty")
        non_empty_wt = os.path.join(self.repo, ".ngpowers", "workspaces", "feat", "active")
        git_wt_out = os.path.join(self.repo, ".ngpowers", "workspaces", "TASK-15", "core-sdk", "target", "debug", "out")
        os.makedirs(empty_wt, exist_ok=True)
        os.makedirs(non_empty_wt, exist_ok=True)
        os.makedirs(git_wt_out, exist_ok=True)
        Path(non_empty_wt, "file.txt").write_text("keep", encoding="utf-8")
        Path(self.repo, ".ngpowers", "workspaces", "TASK-15", "core-sdk", ".git").write_text("gitdir: ...\n", encoding="utf-8")

        prune_res = hygiene.prune_empty_worktrees(self.repo)
        self.assertGreaterEqual(prune_res["count"], 1)
        self.assertFalse(os.path.exists(empty_wt))
        self.assertTrue(os.path.isdir(non_empty_wt))
        self.assertTrue(os.path.isdir(git_wt_out))

        # Task transition & archive auto-refresh activeContext.md
        db_path = os.path.join(self.repo, ".ngpowers", "state.db")
        db = state_db.StateDB(db_path)
        db.init_task("TASK-12", "feat/TASK-12")
        task_dir = os.path.join(self.repo, "docs", "active", "TASK-12")
        os.makedirs(task_dir, exist_ok=True)
        db.set_artifact_dir("TASK-12", "docs/active/TASK-12")
        db.close()

        prev_root = os.environ.get("PROJECT_ROOT")
        os.environ["PROJECT_ROOT"] = self.repo
        try:
            fsm = task_lifecycle.TaskLifecycleFSM(project_root=self.repo)
            fsm.init_task("TASK-12", "Test")
            fsm.transition("TASK-12", "SPEC_DRAFTED", note="Drafting PRD")
            act_txt = Path(self.repo, ".ngpowers", "memory_bank", "activeContext.md").read_text(encoding="utf-8")
            self.assertIn("TASK-12", act_txt)
            self.assertIn("Drafting PRD", act_txt)

            arch = archive_task("TASK-12", self.repo, db_path)
            self.assertEqual(arch["status"], "success")
            act_after = Path(self.repo, ".ngpowers", "memory_bank", "activeContext.md").read_text(encoding="utf-8")
            self.assertIn("archived", act_after.lower())
        finally:
            if prev_root is None:
                os.environ.pop("PROJECT_ROOT", None)
            else:
                os.environ["PROJECT_ROOT"] = prev_root

    def test_code_map_oversized_spec_warning_memory_ttl_context_slice_and_run_compact(self):
        # Code map + oversized service_spec.md warning
        svc_dir = os.path.join(self.repo, "services", "billing")
        os.makedirs(svc_dir, exist_ok=True)
        Path(svc_dir, "AGENTS.md").write_text("# Billing Local Rules\nUse decimal math.\n", encoding="utf-8")
        Path(svc_dir, "invoice.py").write_text("class Invoice:\n    def total(self) -> int:\n        return 1\n", encoding="utf-8")
        with open(os.path.join(self.repo, ".ngpowers", "config.yml"), "w", encoding="utf-8") as f:
            f.write("version: '2.0'\ncomponents:\n  billing:\n    path: services/billing\n")

        cm = repo_skeletonizer.generate_code_map("billing", project_root=self.repo)
        self.assertTrue(os.path.isfile(cm["output_path"]))
        self.assertIn("Invoice", Path(cm["output_path"]).read_text(encoding="utf-8"))

        big_spec = os.path.join(svc_dir, "service_spec.md")
        Path(big_spec).write_text("---\nservice: billing\n---\n\n# Big\n" + ("word " * 7000), encoding="utf-8")
        val = validate_spec.validate_spec_file(big_spec, project_root=self.repo, strict=False)
        self.assertTrue(any(i["rule"] == "OVERSIZED_SERVICE_SPEC" for i in val["issues"]))

        # Layered memory TTL
        learn_context.record_lesson("Old Rule", "Verify cache keys.", scope="skill", last_verified="2020-01-01", project_root=self.repo)
        learn_context.record_lesson("Fresh Rule", "Use strict types.", scope="repo", project_root=self.repo)
        entries = learn_context.scan_memory_entries(self.repo, stale_days=30)
        stale_titles = {e["title"] for e in entries if e["stale"]}
        self.assertIn("Old Rule", stale_titles)
        self.assertNotIn("Fresh Rule", stale_titles)

        # Context slice local AGENTS.md + max_tokens cap
        db_path = os.path.join(self.repo, ".ngpowers", "state.db")
        db = state_db.StateDB(db_path)
        db.init_task("TASK-20", "feat/TASK-20")
        tdir = os.path.join(self.repo, "docs", "active", "TASK-20")
        os.makedirs(tdir, exist_ok=True)
        Path(tdir, "task.md").write_text("- [ ] item\n" * 500, encoding="utf-8")
        Path(tdir, "prd.md").write_text("Delta Specs\n" + ("detail " * 500), encoding="utf-8")
        db.set_artifact_dir("TASK-20", "docs/active/TASK-20")
        db.close()

        sl = context_slice.get_phase_context_payload("TASK-20", 3, service="billing", project_root=self.repo, db_path=db_path, max_tokens=200)
        self.assertLessEqual(sl["estimated_tokens"], 200)
        self.assertTrue(sl["truncated"])

        sl_full = context_slice.get_phase_context_payload("TASK-20", 3, service="billing", project_root=self.repo, db_path=db_path, max_tokens=8000)
        self.assertIn("Billing Local Rules", sl_full["payload"])

        # run_compact
        rc = run_compact.run_compact_command(
            [sys.executable, "-c", "print('line1'); import sys; print('ERROR: boom', file=sys.stderr); sys.exit(2)"],
            project_root=self.repo,
        )
        self.assertEqual(rc["exit_code"], 2)
        self.assertTrue(os.path.isfile(rc["log_path"]))
        self.assertTrue(any("ERROR: boom" in ln for ln in rc["tail_lines"]))

    def test_compact_text_output_respects_threshold_and_persists_full_log(self):
        small, was_comp, log_rel = run_compact.compact_text_output(
            "short clean output\n",
            project_root=self.repo,
            label="triage_rust",
            max_bytes=512,
        )
        self.assertFalse(was_comp)
        self.assertIsNone(log_rel)
        self.assertEqual(small, "short clean output\n")

        noisy = "\n".join(f"compiling crate_{i} ... ok" for i in range(120)) + "\nERROR: assertion failed at lib.rs:42\n"
        compacted, was_comp, log_rel = run_compact.compact_text_output(
            noisy,
            project_root=self.repo,
            label="triage_rust",
            exit_code=1,
            max_bytes=600,
        )
        self.assertTrue(was_comp)
        self.assertIsNotNone(log_rel)
        self.assertLessEqual(len(compacted.encode("utf-8")), 600)
        self.assertIn("[NGPowers Auto-Compact] triage_rust", compacted)
        self.assertIn("ERROR: assertion failed at lib.rs:42", compacted)
        full_log = os.path.join(self.repo, log_rel)
        self.assertTrue(os.path.isfile(full_log))
        self.assertIn("compiling crate_0", Path(full_log).read_text(encoding="utf-8"))

    def test_ngpowers_cli_auto_compacts_heavy_scripts_and_respects_opt_outs(self):
        self.assertTrue(ngpowers_cli._should_auto_compact("/tmp/triage_rust.py", []))
        self.assertFalse(ngpowers_cli._should_auto_compact("/tmp/state_db.py", []))
        self.assertFalse(ngpowers_cli._should_auto_compact("/tmp/triage_rust.py", ["--json"]))
        self.assertFalse(ngpowers_cli._should_auto_compact("/tmp/triage_rust.py", ["--format", "json"]))
        self.assertFalse(ngpowers_cli._should_auto_compact("/tmp/triage_rust.py", ["--no-compact"]))

        fake_script = os.path.join(self.tmp.name, "triage_qa.py")
        Path(fake_script).write_text(
            "import sys\n"
            "for i in range(150):\n"
            "    print(f'verbose line {i} ' + ('x' * 40))\n"
            "if '--fail' in sys.argv:\n"
            "    print('ERROR: test failure line', file=sys.stderr)\n"
            "    sys.exit(2)\n",
            encoding="utf-8",
        )
        Path(self.repo, ".ngpowers", "config.yml").write_text(
            "version: '2.0'\ncontext_budget:\n  max_cli_output_bytes: 512\n",
            encoding="utf-8",
        )

        with patch.dict(os.environ, {"PROJECT_ROOT": self.repo}, clear=False):
            # 1. Heavy output auto-compacted while preserving exit code 2
            buf_out, buf_err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
                with self.assertRaises(SystemExit) as cm:
                    ngpowers_cli.execute_module(fake_script, ["--fail"])
            self.assertEqual(cm.exception.code, 2)
            out_txt = buf_out.getvalue()
            self.assertIn("[NGPowers Auto-Compact] triage_qa", out_txt)
            self.assertIn("ERROR: test failure line", out_txt)
            self.assertLessEqual(len(out_txt.encode("utf-8")), 520)

            # 2. --no-compact strips flag and returns raw full output
            buf_out2, buf_err2 = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(buf_out2), contextlib.redirect_stderr(buf_err2):
                ngpowers_cli.execute_module(fake_script, ["--no-compact"])
            self.assertIn("verbose line 0", buf_out2.getvalue())
            self.assertIn("verbose line 149", buf_out2.getvalue())
            self.assertNotIn("[NGPowers Auto-Compact]", buf_out2.getvalue())

    def test_prune_empty_worktrees_unlinks_orphaned_junctions_safely(self):
        orders_target = os.path.join(self.repo, "orders-api")
        os.makedirs(orders_target, exist_ok=True)
        target_file = Path(orders_target, "keep.txt")
        target_file.write_text("keep target contents", encoding="utf-8")

        billing_target = os.path.join(self.repo, "billing-api")
        os.makedirs(billing_target, exist_ok=True)
        billing_file = Path(billing_target, "keep_billing.txt")
        billing_file.write_text("keep billing contents", encoding="utf-8")

        # (a) Workspace directory containing only junctions/symlinks is pruned without touching targets
        orphan_dir = os.path.join(self.repo, ".ngpowers", "workspaces", "task-orphan")
        os.makedirs(orphan_dir, exist_ok=True)
        orphan_link_orders = os.path.join(orphan_dir, "orders-api")
        orphan_link_billing = os.path.join(orphan_dir, "billing-api")
        self.assertTrue(worktree_fs.create_junction(orders_target, orphan_link_orders, quiet=True))
        self.assertTrue(worktree_fs.create_junction(billing_target, orphan_link_billing, quiet=True))

        # (b) Workspace directory containing a real subdir/file plus a junction stays intact
        mixed_dir = os.path.join(self.repo, ".ngpowers", "workspaces", "task-mixed")
        mixed_real_sub = os.path.join(mixed_dir, "checkout-svc")
        os.makedirs(mixed_real_sub, exist_ok=True)
        Path(mixed_real_sub, "service.py").write_text("print('active')\n", encoding="utf-8")
        mixed_link = os.path.join(mixed_dir, "orders-api")
        self.assertTrue(worktree_fs.create_junction(orders_target, mixed_link, quiet=True))

        mixed_file_dir = os.path.join(self.repo, ".ngpowers", "workspaces", "task-mixed-file")
        os.makedirs(mixed_file_dir, exist_ok=True)
        Path(mixed_file_dir, "notes.txt").write_text("keep dir\n", encoding="utf-8")
        mixed_file_link = os.path.join(mixed_file_dir, "orders-api")
        self.assertTrue(worktree_fs.create_junction(orders_target, mixed_file_link, quiet=True))

        # Register cleanup for remaining links before TemporaryDirectory deletes targets
        self.addCleanup(worktree_fs.remove_junction_or_link, mixed_link)
        self.addCleanup(worktree_fs.remove_junction_or_link, mixed_file_link)
        self.addCleanup(worktree_fs.remove_junction_or_link, orphan_link_orders)
        self.addCleanup(worktree_fs.remove_junction_or_link, orphan_link_billing)

        prune_res = hygiene.prune_empty_worktrees(self.repo)
        self.assertIn(".ngpowers/workspaces/task-orphan", prune_res["pruned_dirs"])
        self.assertFalse(os.path.exists(orphan_dir))
        self.assertTrue(os.path.isdir(orders_target))
        self.assertEqual(target_file.read_text(encoding="utf-8"), "keep target contents")
        self.assertTrue(os.path.isdir(billing_target))
        self.assertEqual(billing_file.read_text(encoding="utf-8"), "keep billing contents")

        self.assertTrue(os.path.isdir(mixed_dir))
        self.assertTrue(hygiene.is_junction_or_symlink(mixed_link))
        self.assertTrue(os.path.isdir(mixed_real_sub))
        self.assertTrue(os.path.isdir(mixed_file_dir))
        self.assertTrue(hygiene.is_junction_or_symlink(mixed_file_link))

    def test_context_slice_phase3_loads_epic_slice_source_spec(self):
        db_path = os.path.join(self.repo, ".ngpowers", "state.db")
        spec_rel = "docs/epics/EPIC-1/tasks/TASK-21_slice.md"
        spec_abs = os.path.join(self.repo, spec_rel)
        os.makedirs(os.path.dirname(spec_abs), exist_ok=True)
        Path(spec_abs).write_text(
            "# TASK-21\n\n"
            "## Delta Specs\n"
            "- **[MODIFIED]** `services/orders/handler.py` — Add validation\n\n"
            "## Acceptance Criteria\n- Returns 400 on bad input.\n",
            encoding="utf-8",
        )
        tdir = os.path.join(self.repo, "docs", "active", "TASK-21_slice")
        os.makedirs(tdir, exist_ok=True)
        Path(tdir, "task.md").write_text(
            f"---\ntask_id: TASK-21\ntrack: epic_slice\nsource_spec: {spec_rel}\n---\n"
            "## Phase 3\n- [ ] Update handler\n",
            encoding="utf-8",
        )
        db = state_db.StateDB(db_path)
        db.init_task("TASK-21", "feat/TASK-21", track="epic_slice", spec_path=spec_rel)
        db.set_artifact_dir("TASK-21", "docs/active/TASK-21_slice")
        db.close()

        sl = context_slice.get_phase_context_payload(
            "TASK-21", 3, project_root=self.repo, db_path=db_path, max_tokens=4000
        )
        self.assertEqual(sl["status"], "success")
        self.assertIn(spec_rel, sl["payload"])
        self.assertIn("services/orders/handler.py", sl["payload"])


if __name__ == "__main__":
    unittest.main()

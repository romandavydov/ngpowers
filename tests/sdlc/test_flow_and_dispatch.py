import gc
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from ngpowers.sdlc import flow_engine
from ngpowers.sdlc import handoff_dispatcher
import ngpowers.sdlc.worktree as manage_worktree
from ngpowers.core import policy_engine
from ngpowers.core import state_db
from ngpowers.specs import validate_verify


class TestFlowV3AndDispatch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ngp_v3_", ignore_cleanup_errors=True)
        self.addCleanup(self._cleanup_tmp)
        self.proj = Path(self.tmp.name) / "proj"
        (self.proj / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (self.proj / ".ngpowers" / "config.yml").write_text(
            'version: "2.0"\n'
            'profile:\n'
            '  org_mode: "small_team"\n'
            '  pdlc_depth: "standard"\n'
            'components:\n'
            '  api:\n'
            '    path: "services/api"\n'
            '    language: "python"\n'
            '    test_cmd: "pytest"\n'
            '  web:\n'
            '    path: "web"\n'
            '    language: "typescript"\n'
            '    test_cmd: "npm test"\n',
            encoding="utf-8",
        )
        self.db_path = str(self.proj / ".ngpowers" / "state.db")
        self.db = state_db.StateDB(self.db_path)

        # Seed active task with spec
        art_dir = self.proj / "docs" / "active" / "TASK-301_orders"
        art_dir.mkdir(parents=True, exist_ok=True)
        (art_dir / "prd.md").write_text(
            "# PRD: TASK-301\n\n"
            "## Delta Specs\n"
            "- [ADDED] `services/api/orders.py` — Orders handler\n"
            "- [ADDED] `web/src/OrdersPage.tsx` — Orders UI\n"
            "- [ADDED] `tests/test_orders_contract.py` — Contract tests\n\n"
            "## API Contracts\n"
            "POST /api/orders -> 201 Created\n\n"
            "- [SCN-01] Create order returns 201\n"
            "- [SCN-SEC-01] Unauthenticated request returns 401\n",
            encoding="utf-8",
        )
        (art_dir / "task.md").write_text("# Checklist TASK-301\n", encoding="utf-8")
        self.db.init_task("TASK-301", "feat/task-301", track="full", artifact_dir="docs/active/TASK-301_orders")

    def _cleanup_tmp(self):
        try:
            self.db.close()
        except Exception:
            pass
        gc.collect()
        self.tmp.cleanup()

    def test_dispatch_prepare_partitioning_model_tier_and_complete(self):
        prep_be = handoff_dispatcher.prepare_dispatch(
            "TASK-301",
            role="backend-dev",
            stream="backend",
            project_root=str(self.proj),
            db_path=self.db_path,
        )
        self.assertEqual(prep_be["status"], "success")
        self.assertEqual(prep_be["role"], "ngpowers-backend-dev")
        self.assertEqual(prep_be["model_tier"], "inherit")
        self.assertIn("services/api/orders.py", prep_be["in_scope_files"])
        self.assertIn("web/src/OrdersPage.tsx", prep_be["out_of_scope_files"])
        self.assertTrue(any("[SCN-01]" in s for s in prep_be["bdd_scenarios"]))

        prep_qa = handoff_dispatcher.prepare_dispatch(
            "TASK-301",
            role="qa",
            stream="tests",
            project_root=str(self.proj),
            db_path=self.db_path,
        )
        self.assertEqual(prep_qa["model_tier"], "flash")
        self.assertIn("tests/test_orders_contract.py", prep_qa["in_scope_files"])
        self.assertIn("services/api/orders.py", prep_qa["out_of_scope_files"])

        # NEEDS_CONTRACT_CHANGE triggers explicit orchestrator escalation
        comp_cc = handoff_dispatcher.complete_dispatch(
            prep_be["handoff_id"],
            status="needs_contract_change",
            summary="Need idempotency_key header in POST /api/orders",
            contract_diff="Add Idempotency-Key header",
            project_root=str(self.proj),
            db_path=self.db_path,
        )
        self.assertEqual(comp_cc["orchestrator_action"], "PAUSE_STREAMS_AND_SYNC_CONTRACT")

        # Complete with >200 words truncates cleanly
        long_summary = " ".join(f"w{i}" for i in range(250))
        comp_qa = handoff_dispatcher.complete_dispatch(
            prep_qa["handoff_id"],
            status="done",
            summary=long_summary,
            commit_sha="abc1234",
            changed_files=["tests/test_orders_contract.py"],
            project_root=str(self.proj),
            db_path=self.db_path,
        )
        self.assertTrue(comp_qa["summary_truncated"])
        self.assertLessEqual(len(comp_qa["summary"].split()), 202)

        st = handoff_dispatcher.dispatch_status("TASK-301", project_root=str(self.proj), db_path=self.db_path)
        self.assertEqual(st["total"], 2)
        self.assertEqual(st["counts"]["needs_contract_change"], 1)
        self.assertEqual(st["counts"]["done"], 1)
        self.assertFalse(st["all_completed"])

    def test_epic_slice_flow_blocks_unmet_fanout_and_allows_inline_override_audit(self):
        eng = flow_engine.FlowEngine(project_root=str(self.proj), db_path=self.db_path)
        started = eng.start_run("epic-slice", "TASK-301")
        run_id = started["run_id"]
        self.assertEqual(started["current_node"], "preflight_gate")
        self.assertEqual(self.db.get_task_status("TASK-301")["status"], "plan_done")

        # Move to implement_fanout
        s1 = eng.advance(run_id, summary="Preflight passed")
        self.assertEqual(s1["current_node"], "implement_fanout")
        self.assertEqual(self.db.get_task_status("TASK-301")["status"], "in_progress")

        # flow next recommends dispatch prepare
        nxt = eng.next_action(task_id="TASK-301")
        self.assertEqual(nxt["current_node"], "implement_fanout")
        self.assertTrue(any("dispatch prepare" in cmd for cmd in nxt["recommended_commands"]))

        # Advancing without completing any handoff -> BLOCKED_HANDOFFS
        blocked = eng.advance(run_id, summary="Trying to skip subagent")
        self.assertEqual(blocked["status"], "BLOCKED_HANDOFFS")
        self.assertFalse(blocked["passed"])

        # Prepare and leave incomplete -> still BLOCKED_HANDOFFS
        p_be = handoff_dispatcher.prepare_dispatch(
            "TASK-301", role="ngpowers-backend-dev", stream="backend", run_id=run_id, node_id="implement_fanout",
            project_root=str(self.proj), db_path=self.db_path,
        )
        blocked2 = eng.advance(run_id)
        self.assertEqual(blocked2["status"], "BLOCKED_HANDOFFS")

        # Complete handoff -> advance succeeds to refinery_merge -> verify_parallel
        handoff_dispatcher.complete_dispatch(
            p_be["handoff_id"], status="done", summary="Implemented backend", project_root=str(self.proj), db_path=self.db_path
        )
        s2 = eng.advance(run_id, summary="Implement done")
        self.assertEqual(s2["current_node"], "refinery_merge")
        self.assertEqual(self.db.get_task_status("TASK-301")["status"], "code_done")

        s3 = eng.advance(run_id, summary="Refinery green")
        self.assertEqual(s3["current_node"], "verify_parallel")
        self.assertEqual(self.db.get_task_status("TASK-301")["status"], "in_review")

        # verify_parallel requires all 3 roles (code-reviewer, qa, security)
        blocked_v = eng.advance(run_id)
        self.assertEqual(blocked_v["status"], "BLOCKED_HANDOFFS")
        self.assertEqual(set(blocked_v["missing_roles"]), {"ngpowers-code-reviewer", "ngpowers-qa", "ngpowers-security"})

        # Explicit inline_override without reason fails; with reason succeeds and writes audit.jsonl
        with self.assertRaises(ValueError):
            eng.advance(run_id, inline_override=True, override_reason="")
        s4 = eng.advance(run_id, inline_override=True, override_reason="Emergency local verification")
        self.assertEqual(s4["current_node"], "consolidate_and_archive")
        audit_res = policy_engine.verify_audit_chain(project_root=str(self.proj))
        self.assertTrue(audit_res["valid"])
        self.assertGreaterEqual(audit_res["entries"], 1)

    def test_stream_worktrees_and_refinery_merge_streams_clean_and_conflict(self):
        git_repo = Path(self.tmp.name) / "git_proj"
        git_repo.mkdir(parents=True, exist_ok=True)
        (git_repo / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (git_repo / ".ngpowers" / "config.yml").write_text(
            'version: "2.0"\ngit:\n  target_branch: "main"\n',
            encoding="utf-8",
        )

        def _git(*args, cwd=git_repo):
            proc = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True)
            return proc.stdout.strip()

        _git("init", "-b", "main")
        _git("config", "user.name", "Test")
        _git("config", "user.email", "test@example.com")
        (git_repo / "README.md").write_text("base\n", encoding="utf-8")
        _git("add", ".")
        _git("commit", "-m", "init")
        (git_repo / ".env").write_text("PORT=18100\nAPP_ENV=test\n", encoding="utf-8")

        old_proj = os.environ.get("PROJECT_ROOT")
        os.environ["PROJECT_ROOT"] = str(git_repo)
        try:
            self.assertTrue(manage_worktree.spawn_worktree("feat/task-401", task_id="TASK-401", repo_dir=str(git_repo), stream="backend"))
            self.assertTrue(manage_worktree.spawn_worktree("feat/task-401", task_id="TASK-401", repo_dir=str(git_repo), stream="frontend"))
            self.assertTrue(manage_worktree.spawn_worktree("feat/task-401", task_id="TASK-401", repo_dir=str(git_repo), stream="tests"))

            ws_root = git_repo / ".ngpowers" / "workspaces"
            ws_be = ws_root / "feat" / "task-401--backend"
            ws_fe = ws_root / "feat" / "task-401--frontend"
            ws_qa = ws_root / "feat" / "task-401--tests"
            self.assertTrue(ws_be.is_dir())
            self.assertTrue(ws_fe.is_dir())
            self.assertTrue(ws_qa.is_dir())

            (ws_be / "api.py").write_text("def endpoint():\n    return 200\n", encoding="utf-8")
            _git("add", "api.py", cwd=ws_be)
            _git("commit", "-m", "backend stream", cwd=ws_be)

            (ws_fe / "ui.tsx").write_text("export const View = () => null;\n", encoding="utf-8")
            _git("add", "ui.tsx", cwd=ws_fe)
            _git("commit", "-m", "frontend stream", cwd=ws_fe)

            (ws_qa / "test_contract.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
            _git("add", "test_contract.py", cwd=ws_qa)
            _git("commit", "-m", "tests stream", cwd=ws_qa)

            # Attach an internal junction/symlink inside ws_be pointing to a shared external dir
            shared_cache = Path(self.tmp.name) / "shared_venv_target"
            shared_cache.mkdir(parents=True, exist_ok=True)
            sentinel = shared_cache / "keep.txt"
            sentinel.write_text("preserve-me\n", encoding="utf-8")
            self.assertTrue(manage_worktree.create_junction(str(shared_cache), str(ws_be / ".venv"), quiet=True))
            manage_worktree._ensure_git_info_exclude(str(ws_be), ".venv")

            res = manage_worktree.merge_streams("TASK-401", project_root=str(git_repo))
            self.assertTrue(res["passed"], res)
            self.assertEqual(len(res["merged_streams"]), 3)
            integ_ws = Path(res["integration_worktrees"][0]["worktree_path"])
            self.assertTrue((integ_ws / "api.py").is_file())
            self.assertTrue((integ_ws / "ui.tsx").is_file())
            self.assertTrue((integ_ws / "test_contract.py").is_file())
            self.assertFalse(ws_be.exists())
            self.assertTrue(sentinel.is_file(), "Shared junction target contents must survive merge_streams teardown")
            self.assertTrue((integ_ws / ".ngpowers_task.json").is_file(), "Integration worktree must contain task manifest")
            self.assertTrue((integ_ws / ".env").is_file(), "Integration worktree must be hydrated with .env")
            self.assertIn("APP_ENV=test", (integ_ws / ".env").read_text(encoding="utf-8"))
            self.assertNotIn("PORT=18100", (integ_ws / ".env").read_text(encoding="utf-8"))

            # Conflict preflight must abort cleanly without mutating branches
            self.assertTrue(manage_worktree.spawn_worktree("feat/task-402", task_id="TASK-402", repo_dir=str(git_repo), stream="backend"))
            self.assertTrue(manage_worktree.spawn_worktree("feat/task-402", task_id="TASK-402", repo_dir=str(git_repo), stream="frontend"))
            c_be = ws_root / "feat" / "task-402--backend"
            c_fe = ws_root / "feat" / "task-402--frontend"
            (c_be / "README.md").write_text("backend edit\n", encoding="utf-8")
            _git("add", "README.md", cwd=c_be)
            _git("commit", "-m", "be conflict", cwd=c_be)
            (c_fe / "README.md").write_text("frontend edit\n", encoding="utf-8")
            _git("add", "README.md", cwd=c_fe)
            _git("commit", "-m", "fe conflict", cwd=c_fe)

            conf_res = manage_worktree.merge_streams("TASK-402", project_root=str(git_repo))
            self.assertFalse(conf_res["passed"])
            self.assertEqual(conf_res["status"], "conflict")
            self.assertTrue(c_be.is_dir())
            self.assertTrue(c_fe.is_dir())
        finally:
            if old_proj is None:
                os.environ.pop("PROJECT_ROOT", None)
            else:
                os.environ["PROJECT_ROOT"] = old_proj
            shutil.rmtree(git_repo, ignore_errors=True)

    def test_validate_verify_gate6_handoffs_blocking_override_and_solo_bypass(self):
        v_repo = Path(self.tmp.name) / "v_repo"
        (v_repo / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (v_repo / ".ngpowers" / "config.yml").write_text(
            'version: "2.0"\n'
            'profile:\n'
            '  org_mode: "small_team"\n'
            '  pdlc_depth: "standard"\n'
            'verify:\n'
            '  require_verify_handoffs: "auto"\n'
            '  enforce_test_honesty: false\n'
            '  enforce_traceability: false\n'
            '  enforce_diff_coverage: false\n'
            '  enforce_contract_diff: false\n',
            encoding="utf-8",
        )
        (v_repo / ".ngpowers" / "profile.yml").write_text(
            'org_mode: "small_team"\npdlc_depth: "standard"\n',
            encoding="utf-8",
        )
        art_dir = v_repo / "docs" / "active" / "TASK-501_verify"
        art_dir.mkdir(parents=True, exist_ok=True)
        (art_dir / "purpose.md").write_text("# Purpose\nConcrete goal.\n", encoding="utf-8")
        (art_dir / "prd.md").write_text("# PRD\nConcrete spec.\n", encoding="utf-8")
        (art_dir / "task.md").write_text("- `[x]` Done item\n", encoding="utf-8")
        (art_dir / "walkthrough.md").write_text(
            "# Walkthrough TASK-501\n\n## Changes\n- Added module X.\n\n## Tests\n- pytest passed 5/5.\n\n## Security\n- STRIDE clean.\n",
            encoding="utf-8",
        )
        db_p = str(v_repo / ".ngpowers" / "state.db")
        vdb = state_db.StateDB(db_p)
        vdb.init_task("TASK-501", "feat/task-501", track="full", artifact_dir="docs/active/TASK-501_verify")
        vdb.update_task_worktree_status("TASK-501", "feat/task-501", "removed")

        # Without independent verify handoffs -> blocked in standard mode
        res_blk = validate_verify.validate_verify("TASK-501", str(v_repo), db_p)
        self.assertFalse(res_blk["passed"])
        self.assertTrue(any("Verification Handoffs Gate" in iss for iss in res_blk["issues"]))

        # Explicit inline_override passes and records audit entry
        res_ov = validate_verify.validate_verify(
            "TASK-501", str(v_repo), db_p, inline_override=True, override_reason="Manual hotcheck"
        )
        self.assertTrue(res_ov["passed"], res_ov)
        self.assertEqual(res_ov.get("verify_handoffs", {}).get("status"), "inline_override")

        # Complete all 3 verify handoffs -> passes cleanly
        for rname in ("ngpowers-qa", "ngpowers-code-reviewer", "ngpowers-security"):
            hd = vdb.create_dispatch_handoff("TASK-501", rname, stream="verify")
            vdb.complete_dispatch_handoff(hd["handoff_id"], "pass", summary=f"{rname} ok")
        res_ok = validate_verify.validate_verify("TASK-501", str(v_repo), db_p)
        self.assertTrue(res_ok["passed"], res_ok)

        # Solo mode bypasses even without verify handoffs
        vdb.init_task("TASK-502", "feat/task-502", track="full", artifact_dir="docs/active/TASK-501_verify")
        (v_repo / ".ngpowers" / "profile.yml").write_text(
            'org_mode: "solo"\npdlc_depth: "standard"\n',
            encoding="utf-8",
        )
        res_solo = validate_verify.validate_verify("TASK-502", str(v_repo), db_p)
        self.assertTrue(res_solo["passed"], res_solo)

    def test_resolve_model_tier_and_unmounted_specialist_dispatch(self):
        # risk_adaptive resolves security.strictness instead of returning literal "risk_adaptive"
        self.assertEqual(
            handoff_dispatcher.resolve_model_tier(
                "ngpowers-security",
                requested_tier="risk_adaptive",
                cfg={"security": {"strictness": "balanced"}},
            ),
            "flash",
        )
        self.assertEqual(
            handoff_dispatcher.resolve_model_tier(
                "ngpowers-security",
                requested_tier="risk_adaptive",
                cfg={"security": {"strictness": "maximum"}},
            ),
            "inherit",
        )
        self.assertEqual(
            handoff_dispatcher.resolve_model_tier("ngpowers-backend-dev", requested_tier="pro"),
            "pro",
        )
        self.assertEqual(
            handoff_dispatcher.resolve_model_tier("micro", requested_tier="auto"),
            "flash",
        )
        self.assertEqual(
            handoff_dispatcher.resolve_model_tier("spec-sync", requested_tier="auto"),
            "flash",
        )

        # prepare_dispatch succeeds for specialist roles omitted from lean .ngpowers/agents/
        ng_agents = self.proj / ".ngpowers" / "agents"
        ng_agents.mkdir(parents=True, exist_ok=True)
        (ng_agents / "ngpowers-backend-dev.md").write_text("---\nname: ngpowers-backend-dev\n---\n", encoding="utf-8")
        for role_name, stream_name in (("ngpowers-dba", "dba"), ("ngpowers-architect", "")):
            self.assertFalse((ng_agents / f"{role_name}.md").exists())
            prep = handoff_dispatcher.prepare_dispatch(
                "TASK-301",
                role=role_name,
                stream=stream_name,
                project_root=str(self.proj),
                db_path=self.db_path,
            )
            self.assertEqual(prep["status"], "success")
            self.assertEqual(prep["role"], role_name)
            self.assertEqual(prep["model_tier"], "inherit")
            self.assertIn(f"Role: `{role_name}`", prep["prompt_brief"])

    def test_python_stack_dispatch_and_profile_skill_filtering(self):
        # Component without explicit test_cmd/lint_cmd falls back to pytest and ngpowers-python
        py_repo = Path(self.tmp.name) / "py_proj"
        (py_repo / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (py_repo / ".ngpowers" / "config.yml").write_text(
            'version: "2.0"\n'
            'project:\n'
            '  primary_language: "python"\n'
            'components:\n'
            '  api:\n'
            '    path: "services/api"\n'
            '    language: "python"\n',
            encoding="utf-8",
        )
        art_dir = py_repo / "docs" / "active" / "TASK-601_py"
        art_dir.mkdir(parents=True, exist_ok=True)
        (art_dir / "prd.md").write_text("# PRD\n## Delta Specs\n- [ADDED] `services/api/app.py`\n", encoding="utf-8")
        (art_dir / "task.md").write_text("# Task\n", encoding="utf-8")
        py_db = str(py_repo / ".ngpowers" / "state.db")
        with state_db.StateDB(py_db) as db:
            db.init_task("TASK-601", "feat/task-601", track="full", artifact_dir="docs/active/TASK-601_py")

        prep_py = handoff_dispatcher.prepare_dispatch(
            "TASK-601",
            role="ngpowers-backend-dev",
            stream="backend",
            project_root=str(py_repo),
            db_path=py_db,
        )
        self.assertIn("ngpowers-python", prep_py["skills_to_load"])
        self.assertIn("ngpowers-coder", prep_py["skills_to_load"])
        self.assertEqual(prep_py["omitted_skills"], [])
        self.assertIn("ngpowers triage-python", prep_py["verify_commands"])

        # With pdlc-discovery profile, omitted delivery/stack skills move to omitted_skills
        (py_repo / ".ngpowers" / "profile.yml").write_text(
            'lifecycle_scope: pdlc\npdlc_subscope: discovery\npdlc_depth: standard\nstacks: []\n',
            encoding="utf-8",
        )
        prep_disc = handoff_dispatcher.prepare_dispatch(
            "TASK-601",
            role="ngpowers-backend-dev",
            stream="backend",
            project_root=str(py_repo),
            db_path=py_db,
        )
        self.assertNotIn("ngpowers-python", prep_disc["skills_to_load"])
        self.assertNotIn("ngpowers-coder", prep_disc["skills_to_load"])
        self.assertIn("ngpowers-python", prep_disc["omitted_skills"])
        self.assertIn("ngpowers-coder", prep_disc["omitted_skills"])

    def test_merge_worktree_fails_closed_on_verify_exception(self):
        from unittest import mock

        m_repo = Path(self.tmp.name) / "merge_fail_closed"
        (m_repo / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (m_repo / ".ngpowers" / "config.yml").write_text(
            'version: "2.0"\n'
            'git:\n  target_branch: "main"\n  use_pull_requests: false\n'
            'governance:\n  fail_mode: "closed"\n',
            encoding="utf-8",
        )
        subprocess.run(["git", "-C", str(m_repo), "init", "-b", "main"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(m_repo), "config", "user.name", "Test"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(m_repo), "config", "user.email", "test@example.com"], check=True, capture_output=True)
        (m_repo / "README.md").write_text("base\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(m_repo), "add", "."], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(m_repo), "commit", "--no-verify", "-m", "init"], check=True, capture_output=True)

        db_path = str(m_repo / ".ngpowers" / "state.db")
        with state_db.StateDB(db_path) as db:
            db.init_task("TASK-701", "feat/task-701", track="full")

        with mock.patch("ngpowers.specs.validate_verify.validate_verify", side_effect=RuntimeError("boom")):
            ok = manage_worktree.merge_worktree("feat/task-701", repo_dir=str(m_repo), local_merge=True)
        self.assertFalse(ok)

    def test_extract_delta_files_strips_file_uri_root_and_skips_prose_tokens(self):
        proj_root = r"D:\workspace\demo-org\demo-polyrepo" if os.name == "nt" else "/tmp/demo-polyrepo"
        uri_base = "file:///d:/workspace/demo-org/demo-polyrepo" if os.name == "nt" else "file:///tmp/demo-polyrepo"
        md = (
            "### 3.1. IN-SCOPE: Allowed Files (`Delta Specs`)\n"
            f"- **[MODIFIED]** [orders-sdk/crates/orders-contracts/src/pat.rs]({uri_base}/orders-sdk/crates/orders-contracts/src/pat.rs) — add scope.\n"
            f"- **[MODIFIED]** [orders-sdk/.gitlab-ci.yml]({uri_base}/orders-sdk/.gitlab-ci.yml) — add CI job.\n"
            f"- **[MODIFIED]** [strategy-architecture-ssot.md]({uri_base}/docs/standards/strategy-architecture-ssot.md) and "
            f"[modular_constructor_playbook.md]({uri_base}/.agents/skills/demo-optimizer/references/modular_constructor_playbook.md).\n"
            "\n"
            "### 3.3. OUT-OF-SCOPE: Hard Prohibitions\n"
            "- **FORBIDDEN** to edit demo-core, or add new guards/features (Waves 1-2).\n"
            "- **FORBIDDEN** to edit `orders-sdk/crates/orders-contracts/src/blocked.rs`, contracts/, or crates/legacy/*.\n"
        )
        in_scope, out_scope = handoff_dispatcher._extract_delta_files(md, stream="backend", project_root=proj_root)
        self.assertIn("orders-sdk/crates/orders-contracts/src/pat.rs", in_scope)
        self.assertIn("orders-sdk/.gitlab-ci.yml", in_scope)
        self.assertIn(".agents/skills/demo-optimizer/references/modular_constructor_playbook.md", in_scope)
        self.assertFalse(any(p.startswith("demo-polyrepo/") for p in in_scope), f"Unexpected project prefix in {in_scope}")
        self.assertFalse(any(p.startswith("docs/") for p in in_scope), f"docs/ should be excluded: {in_scope}")
        self.assertEqual(in_scope.count("orders-sdk/crates/orders-contracts/src/pat.rs"), 1)

        self.assertNotIn("guards/features", out_scope)
        self.assertIn("orders-sdk/crates/orders-contracts/src/blocked.rs", out_scope)
        self.assertIn("contracts/", out_scope)
        self.assertIn("crates/legacy/*", out_scope)

    def test_audit_scope_violations_polyrepo_worktree(self):
        poly_root = Path(self.tmp.name) / "demo-polyrepo"
        sdk_repo = poly_root / "orders-sdk"
        wt_dir = poly_root / ".ngpowers" / "workspaces" / "TASK-362" / "orders-sdk"
        (poly_root / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (sdk_repo / ".git").mkdir(parents=True, exist_ok=True)
        wt_dir.mkdir(parents=True, exist_ok=True)
        (poly_root / ".ngpowers" / "config.yml").write_text(
            'version: "2.0"\n'
            'worktrees:\n  mandatory: true\n  workspace_dir: ".ngpowers/workspaces"\n'
            'components:\n  orders-sdk:\n    path: "orders-sdk"\n    language: "rust"\n',
            encoding="utf-8",
        )

        in_pats = [
            "orders-sdk/crates/orders-contracts/src/pat.rs",
            "demo-polyrepo/orders-sdk/crates/orders-contracts/src/lib.rs",
        ]
        out_pats = ["orders-sdk/crates/orders-contracts/src/blocked.rs"]

        # Valid polyrepo diff -> zero violations
        ok_viols = handoff_dispatcher._audit_scope_violations(
            ["crates/orders-contracts/src/pat.rs", "crates/orders-contracts/src/lib.rs"],
            in_pats,
            out_pats,
            worktree_path=str(wt_dir),
            project_root=str(poly_root),
            repo_dir="orders-sdk",
        )
        self.assertEqual(ok_viols, [])

        # Real out-of-scope and outside-in-scope diffs -> flagged accurately
        bad_viols = handoff_dispatcher._audit_scope_violations(
            [
                "crates/orders-contracts/src/pat.rs",
                "crates/orders-contracts/src/unrelated.rs",
                "crates/orders-contracts/src/blocked.rs",
            ],
            in_pats,
            out_pats,
            worktree_path=str(wt_dir),
            project_root=str(poly_root),
            repo_dir="orders-sdk",
        )
        reasons = {v["file"]: v["reason"] for v in bad_viols}
        self.assertEqual(reasons, {
            "crates/orders-contracts/src/unrelated.rs": "outside_in_scope",
            "crates/orders-contracts/src/blocked.rs": "out_of_scope",
        })

        # End-to-end complete_dispatch with polyrepo task_worktrees row
        poly_db_path = str(poly_root / ".ngpowers" / "state.db")
        with state_db.StateDB(poly_db_path) as pdb:
            pdb.init_task("TASK-362", "feat/task-362", track="epic_slice")
            pdb.register_task_worktree("TASK-362", "orders-sdk", "feat/task-362", str(wt_dir), status="active")
        prep = handoff_dispatcher.prepare_dispatch(
            "TASK-362",
            role="ngpowers-backend-dev",
            stream="backend",
            worktree_path=str(wt_dir),
            files=in_pats,
            out_of_scope=out_pats,
            project_root=str(poly_root),
            db_path=poly_db_path,
        )
        comp = handoff_dispatcher.complete_dispatch(
            prep["handoff_id"],
            status="done",
            summary="Updated pat.rs and lib.rs",
            changed_files=["crates/orders-contracts/src/pat.rs", "crates/orders-contracts/src/lib.rs"],
            project_root=str(poly_root),
            db_path=poly_db_path,
        )
        self.assertTrue(comp["scope_audit_passed"], comp)
        self.assertEqual(comp["orchestrator_action"], "PROCEED")

    def test_parse_task_streams_dba_partition_and_flow_streams_from_task_md(self):
        # 1. EN and RU stream parsing ignores empty / placeholder lines
        en_md = (
            "## Execution Streams (Phase 3)\n"
            "* **`Stream A [ngpowers-backend-dev | --stream backend]`:** `services/api/orders.py`\n"
            "* **`Stream B [ngpowers-frontend-dev | --stream frontend]`:** `[frontend files; empty if N/A]`\n"
            "* **`Stream C [ngpowers-qa | --stream tests | Red-TDD]`:** `[contract, integration, E2E, and [SCN-SEC-*] tests against frozen contracts]`\n"
            "* **`Stream D [ngpowers-dba | --stream dba]`:** `db/migrations/002_idx.sql`\n"
            "---\n"
        )
        self.assertEqual(handoff_dispatcher.parse_task_streams(en_md), ["backend", "dba"])

        ru_md = (
            "## Потоки исполнения (Execution Streams — Фаза 3)\n"
            "* **`Stream A [ngpowers-backend-dev | --stream backend]`:** `internal/orders/svc.go`\n"
            "* **`Stream B [ngpowers-frontend-dev | --stream frontend]`:** `web/src/Orders.tsx`\n"
            "* **`Stream C [ngpowers-qa | --stream tests | Red-TDD]`:** пусто\n"
            "* **`Stream D [ngpowers-dba | --stream dba]`:** `[файлы миграций БД; пусто если нет]`\n"
        )
        self.assertEqual(handoff_dispatcher.parse_task_streams(ru_md), ["backend", "frontend"])

        # 2. _filter_files_for_stream excludes DBA files from backend only when exclude_dba=True
        candidates = ["services/api/orders.py", "db/migrations/002_idx.sql", "web/src/Orders.tsx"]
        owned_default, other_default = handoff_dispatcher._filter_files_for_stream(
            candidates, "backend", "ngpowers-backend-dev", exclude_dba=False
        )
        self.assertIn("db/migrations/002_idx.sql", owned_default)
        self.assertNotIn("db/migrations/002_idx.sql", other_default)

        owned_split, other_split = handoff_dispatcher._filter_files_for_stream(
            candidates, "backend", "ngpowers-backend-dev", exclude_dba=True
        )
        self.assertEqual(owned_split, ["services/api/orders.py"])
        self.assertIn("db/migrations/002_idx.sql", other_split)

        # 3. prepare_dispatch + FlowEngine honor declared streams_from: "task_streams"
        art_dir = self.proj / "docs" / "active" / "TASK-301_orders"
        (art_dir / "prd.md").write_text(
            "# PRD: TASK-301\n\n"
            "## Delta Specs\n"
            "- [ADDED] `services/api/orders.py` — Orders handler\n"
            "- [ADDED] `db/migrations/002_idx.sql` — Orders index\n"
            "- [ADDED] `web/src/OrdersPage.tsx` — Orders UI\n",
            encoding="utf-8",
        )
        (art_dir / "task.md").write_text(
            "# Task Checklist: TASK-301\n\n"
            "## Execution Streams (Phase 3)\n"
            "* **`Stream A [ngpowers-backend-dev | --stream backend]`:** `services/api/orders.py`\n"
            "* **`Stream B [ngpowers-frontend-dev | --stream frontend]`:** `web/src/OrdersPage.tsx`\n"
            "* **`Stream C [ngpowers-qa | --stream tests | Red-TDD]`:** N/A\n"
            "* **`Stream D [ngpowers-dba | --stream dba]`:** `db/migrations/002_idx.sql`\n",
            encoding="utf-8",
        )

        prep_be = handoff_dispatcher.prepare_dispatch(
            "TASK-301", role="ngpowers-backend-dev", stream="backend",
            project_root=str(self.proj), db_path=self.db_path,
        )
        self.assertIn("services/api/orders.py", prep_be["in_scope_files"])
        self.assertNotIn("db/migrations/002_idx.sql", prep_be["in_scope_files"])
        self.assertIn("db/migrations/002_idx.sql", prep_be["out_of_scope_files"])

        prep_dba = handoff_dispatcher.prepare_dispatch(
            "TASK-301", role="ngpowers-dba", stream="dba",
            project_root=str(self.proj), db_path=self.db_path,
        )
        self.assertEqual(prep_dba["in_scope_files"], ["db/migrations/002_idx.sql"])
        self.assertIn("services/api/orders.py", prep_dba["out_of_scope_files"])

        eng = flow_engine.FlowEngine(project_root=str(self.proj), db_path=self.db_path)
        started = eng.start_run("epic-slice", "TASK-301")
        run_id = started["run_id"]
        eng.advance(run_id, summary="Preflight passed")

        nxt = eng.next_action(run_id=run_id)
        req_streams = [d["stream"] for d in nxt["required_dispatches"]]
        self.assertEqual(req_streams, ["backend", "frontend", "dba"])
        self.assertTrue(any("--role ngpowers-dba --stream dba" in c for c in nxt["recommended_commands"]))

        # Completing only backend leaves frontend and dba missing -> BLOCKED_HANDOFFS
        prep_be_run = handoff_dispatcher.prepare_dispatch(
            "TASK-301", role="ngpowers-backend-dev", stream="backend",
            run_id=run_id, node_id="implement_fanout",
            project_root=str(self.proj), db_path=self.db_path,
        )
        handoff_dispatcher.complete_dispatch(
            prep_be_run["handoff_id"], status="done", summary="Backend done",
            project_root=str(self.proj), db_path=self.db_path,
        )
        blocked = eng.advance(run_id, summary="Trying early advance")
        self.assertEqual(blocked["status"], "BLOCKED_HANDOFFS")
        self.assertEqual(set(blocked["missing_roles"]), {"ngpowers-frontend-dev"})
        self.assertEqual(
            [(h["role"], h["status"]) for h in blocked["incomplete_handoffs"]],
            [("ngpowers-dba", "dispatched")],
        )

        prep_fe = handoff_dispatcher.prepare_dispatch(
            "TASK-301", role="ngpowers-frontend-dev", stream="frontend",
            run_id=run_id, node_id="implement_fanout",
            project_root=str(self.proj), db_path=self.db_path,
        )
        prep_dba_run = handoff_dispatcher.prepare_dispatch(
            "TASK-301", role="ngpowers-dba", stream="dba",
            run_id=run_id, node_id="implement_fanout",
            project_root=str(self.proj), db_path=self.db_path,
        )
        handoff_dispatcher.complete_dispatch(
            prep_fe["handoff_id"], status="done", summary="Frontend done",
            project_root=str(self.proj), db_path=self.db_path,
        )
        handoff_dispatcher.complete_dispatch(
            prep_dba_run["handoff_id"], status="done", summary="Migration done",
            project_root=str(self.proj), db_path=self.db_path,
        )
        advanced = eng.advance(run_id, summary="All streams done")
        self.assertEqual(advanced["current_node"], "refinery_merge")

    def test_mixed_scoped_unscoped_handoffs_and_source_spec_stream_fallback(self):
        # 1. Mixed unscoped + scoped handoffs in implement_fanout stay visible,
        #    while Phase 3 QA (stream='tests') does NOT satisfy Phase 4 verify_parallel.
        art_dir = self.proj / "docs" / "active" / "TASK-301_orders"
        (art_dir / "task.md").write_text(
            "# Task Checklist: TASK-301\n\n"
            "## Execution Streams (Phase 3)\n"
            "* **`Stream A [ngpowers-backend-dev | --stream backend]`:** `services/api/orders.py`\n"
            "* **`Stream B [ngpowers-frontend-dev | --stream frontend]`:** `web/src/OrdersPage.tsx`\n"
            "* **`Stream C [ngpowers-qa | --stream tests | Red-TDD]`:** `tests/test_orders_contract.py`\n",
            encoding="utf-8",
        )

        eng = flow_engine.FlowEngine(project_root=str(self.proj), db_path=self.db_path)
        started = eng.start_run("epic-slice", "TASK-301")
        run_id = started["run_id"]
        eng.advance(run_id, summary="Preflight passed")

        # Unscoped backend + tests handoffs (no run_id/node_id)
        p_be = handoff_dispatcher.prepare_dispatch(
            "TASK-301", role="ngpowers-backend-dev", stream="backend",
            project_root=str(self.proj), db_path=self.db_path,
        )
        p_qa_tdd = handoff_dispatcher.prepare_dispatch(
            "TASK-301", role="ngpowers-qa", stream="tests",
            project_root=str(self.proj), db_path=self.db_path,
        )
        # Scoped frontend handoff (with run_id and node_id)
        p_fe = handoff_dispatcher.prepare_dispatch(
            "TASK-301", role="ngpowers-frontend-dev", stream="frontend",
            run_id=run_id, node_id="implement_fanout",
            project_root=str(self.proj), db_path=self.db_path,
        )
        for h_id in (p_be["handoff_id"], p_qa_tdd["handoff_id"], p_fe["handoff_id"]):
            handoff_dispatcher.complete_dispatch(
                h_id, status="done", summary="Done",
                project_root=str(self.proj), db_path=self.db_path,
            )

        adv_merge = eng.advance(run_id, summary="All mixed handoffs complete")
        self.assertEqual(adv_merge["current_node"], "refinery_merge", adv_merge)

        adv_verify = eng.advance(run_id, summary="Merged green")
        self.assertEqual(adv_verify["current_node"], "verify_parallel", adv_verify)

        # Phase 3 unscoped ngpowers-qa (stream='tests') MUST NOT satisfy verify_parallel
        blocked_v = eng.advance(run_id, summary="Try skipping verify")
        self.assertEqual(blocked_v["status"], "BLOCKED_HANDOFFS")
        self.assertEqual(
            set(blocked_v["missing_roles"]),
            {"ngpowers-code-reviewer", "ngpowers-qa", "ngpowers-security"},
        )

        # 2. _resolve_task_streams falls back to source_spec when slim task.md omits Execution Streams
        spec_dir = self.proj / "docs" / "epics" / "EPIC-70" / "tasks"
        spec_dir.mkdir(parents=True, exist_ok=True)
        spec_path = spec_dir / "TASK-302_billing.md"
        spec_path.write_text(
            "---\ntask_id: TASK-302\nparent_id: EPIC-70\n---\n"
            "# Subtask Spec: TASK-302 — Billing\n\n"
            "### 3.2. Execution Streams (Phase 3)\n"
            "- **`Stream A [ngpowers-backend-dev | --stream backend]`:** `services/billing/svc.py`\n"
            "- **`Stream B [ngpowers-frontend-dev | --stream frontend]`:** `[frontend files; N/A if unused]`\n"
            "- **`Stream D [ngpowers-dba | --stream dba]`:** `db/migrations/010_billing.sql`\n",
            encoding="utf-8",
        )
        t302_dir = self.proj / "docs" / "active" / "TASK-302_billing"
        t302_dir.mkdir(parents=True, exist_ok=True)
        (t302_dir / "task.md").write_text(
            "---\ntask_id: TASK-302\ntrack: epic_slice\nsource_spec: docs/epics/EPIC-70/tasks/TASK-302_billing.md\n---\n"
            "# Task Checklist: TASK-302 — Billing\n",
            encoding="utf-8",
        )
        self.db.init_task(
            "TASK-302", "feat/task-302", track="epic_slice",
            artifact_dir="docs/active/TASK-302_billing",
            spec_path="docs/epics/EPIC-70/tasks/TASK-302_billing.md",
        )
        resolved = eng._resolve_task_streams("TASK-302", {"streams_from": "task_streams"})
        self.assertEqual(resolved, ["backend", "dba"])

    def test_all_flow_templates_have_valid_node_targets(self):
        import yaml

        flows_dir = ROOT / "templates" / "flows"
        yaml_files = sorted(flows_dir.glob("*.yaml")) + sorted(flows_dir.glob("*.yml"))
        self.assertTrue(yaml_files, "Expected at least one flow template")
        for flow_file in yaml_files:
            data = yaml.safe_load(flow_file.read_text(encoding="utf-8"))
            self.assertIsInstance(data, dict, f"{flow_file.name}: invalid YAML root")
            nodes = data.get("nodes") or {}
            self.assertIsInstance(nodes, dict, f"{flow_file.name}: missing nodes map")
            self.assertIn(data.get("initial_node"), nodes, f"{flow_file.name}: invalid initial_node")
            for nid, cfg in nodes.items():
                on_ok = cfg.get("on_success")
                if on_ok is not None:
                    self.assertIn(on_ok, nodes, f"{flow_file.name}:{nid} dangling on_success '{on_ok}'")
                on_cc = cfg.get("on_contract_change")
                if on_cc is not None:
                    self.assertIn(on_cc, nodes, f"{flow_file.name}:{nid} dangling on_contract_change '{on_cc}'")
                on_rw = cfg.get("on_rework")
                if isinstance(on_rw, dict) and on_rw.get("target") is not None:
                    self.assertIn(on_rw["target"], nodes, f"{flow_file.name}:{nid} dangling on_rework target")

    def test_epic_slice_on_contract_change_routing(self):
        art_dir = self.proj / "docs" / "active" / "TASK-301_orders"
        (art_dir / "task.md").write_text(
            "# Task Checklist: TASK-301\n\n"
            "## Execution Streams (Phase 3)\n"
            "* **`Stream A [ngpowers-backend-dev | --stream backend]`:** `services/api/orders.py`\n"
            "* **`Stream B [ngpowers-frontend-dev | --stream frontend]`:** `web/src/OrdersPage.tsx`\n",
            encoding="utf-8",
        )
        eng = flow_engine.FlowEngine(project_root=str(self.proj), db_path=self.db_path)
        started = eng.start_run("epic-slice", "TASK-301")
        run_id = started["run_id"]
        eng.advance(run_id, summary="Preflight passed")

        p_be = handoff_dispatcher.prepare_dispatch(
            "TASK-301", role="ngpowers-backend-dev", stream="backend",
            run_id=run_id, node_id="implement_fanout",
            project_root=str(self.proj), db_path=self.db_path,
        )
        p_fe = handoff_dispatcher.prepare_dispatch(
            "TASK-301", role="ngpowers-frontend-dev", stream="frontend",
            run_id=run_id, node_id="implement_fanout",
            project_root=str(self.proj), db_path=self.db_path,
        )
        handoff_dispatcher.complete_dispatch(
            p_be["handoff_id"], status="needs_contract_change",
            summary="Missing idempotency key header",
            contract_diff="Add Idempotency-Key header",
            project_root=str(self.proj), db_path=self.db_path,
        )
        handoff_dispatcher.complete_dispatch(
            p_fe["handoff_id"], status="done",
            summary="Frontend ready",
            project_root=str(self.proj), db_path=self.db_path,
        )

        # flow next surfaces contract_change_escalations and prepends contract-sync + advance
        nxt = eng.next_action(run_id=run_id)
        self.assertEqual(len(nxt["contract_change_escalations"]), 1)
        self.assertEqual(nxt["contract_change_escalations"][0]["handoff_id"], p_be["handoff_id"])
        self.assertIn("--mode contract-sync", nxt["recommended_commands"][0])
        self.assertIn("flow advance", nxt["recommended_commands"][1])

        # flow advance routes to contract_sync (WAITING_HUMAN + board status + human prompt)
        esc = eng.advance(run_id, summary="Route contract escalation")
        self.assertEqual(esc["status"], "WAITING_HUMAN")
        self.assertEqual(esc["transition"], "on_contract_change")
        self.assertEqual(esc["current_node"], "contract_sync")
        self.assertEqual(self.db.get_task_status("TASK-301")["status"], "waiting_human")
        prompts = self.db.list_human_prompts(task_id="TASK-301", status="PENDING", run_id=run_id, node_id="contract_sync")
        self.assertEqual(len(prompts), 1)

        # flow next on contract_sync recommends contract-sync dispatch before human approval
        nxt_cs = eng.next_action(run_id=run_id)
        self.assertIn("--mode contract-sync", nxt_cs["recommended_commands"][0])
        self.assertIn("--actor human", nxt_cs["recommended_commands"][-1])

        # Completing contract-sync handoff (even without explicit stream) clears the recommendation
        p_cs = handoff_dispatcher.prepare_dispatch(
            "TASK-301", role="ngpowers-architect", mode="contract-sync",
            run_id=run_id, node_id="contract_sync",
            project_root=str(self.proj), db_path=self.db_path,
        )
        handoff_dispatcher.complete_dispatch(
            p_cs["handoff_id"], status="done", summary="Contract reconciled",
            project_root=str(self.proj), db_path=self.db_path,
        )
        nxt_cs_done = eng.next_action(run_id=run_id)
        self.assertFalse(any("--mode contract-sync" in c for c in nxt_cs_done["recommended_commands"]))
        self.assertTrue(any("--actor human" in c for c in nxt_cs_done["recommended_commands"]))

        # Agent cannot bypass contract_sync; human approval returns to implement_fanout
        self.assertEqual(eng.advance(run_id, actor="agent")["status"], "WAITING_HUMAN")
        ret = eng.advance(run_id, actor="human", summary="Contract updated")
        self.assertEqual(ret["current_node"], "implement_fanout")
        self.assertEqual(ret["status"], "RUNNING")

        # Advancing before re-dispatching the escalated stream returns BLOCKED_HANDOFFS (no bounce loop)
        blocked_after_cs = eng.advance(run_id, summary="Try early advance")
        self.assertEqual(blocked_after_cs["status"], "BLOCKED_HANDOFFS")

        # A NEW needs_contract_change handoff still routes back to contract_sync
        p_be_esc2 = handoff_dispatcher.prepare_dispatch(
            "TASK-301", role="ngpowers-backend-dev", stream="backend",
            run_id=run_id, node_id="implement_fanout",
            project_root=str(self.proj), db_path=self.db_path,
        )
        handoff_dispatcher.complete_dispatch(
            p_be_esc2["handoff_id"], status="needs_contract_change",
            summary="Second contract gap", contract_diff="Add Retry-After",
            project_root=str(self.proj), db_path=self.db_path,
        )
        esc2 = eng.advance(run_id, summary="Route second escalation")
        self.assertEqual(esc2["transition"], "on_contract_change")
        self.assertEqual(esc2["current_node"], "contract_sync")
        eng.advance(run_id, actor="human", summary="Second contract update approved")

        # Re-dispatching backend and completing with done clears the escalation cleanly
        p_be2 = handoff_dispatcher.prepare_dispatch(
            "TASK-301", role="ngpowers-backend-dev", stream="backend",
            run_id=run_id, node_id="implement_fanout",
            project_root=str(self.proj), db_path=self.db_path,
        )
        handoff_dispatcher.complete_dispatch(
            p_be2["handoff_id"], status="done", summary="Updated to new contract",
            project_root=str(self.proj), db_path=self.db_path,
        )
        nxt_clean = eng.next_action(run_id=run_id)
        self.assertNotIn("contract_change_escalations", nxt_clean)
        adv_ref = eng.advance(run_id, summary="All streams done")
        self.assertEqual(adv_ref["current_node"], "refinery_merge")

    def test_full_sdd_on_contract_change_routes_to_spec_design(self):
        art_dir = self.proj / "docs" / "active" / "TASK-301_orders"
        (art_dir / "task.md").write_text(
            "# Task Checklist: TASK-301\n\n"
            "## Execution Streams (Phase 3)\n"
            "* **`Stream A [ngpowers-backend-dev | --stream backend]`:** `services/api/orders.py`\n",
            encoding="utf-8",
        )
        eng = flow_engine.FlowEngine(project_root=str(self.proj), db_path=self.db_path)
        started = eng.start_run("full-sdd", "TASK-301")
        run_id = started["run_id"]
        # parallel_research -> purpose_discovery -> spec_design -> spec_approval -> plan_streams -> implement_fanout
        p_res = handoff_dispatcher.prepare_dispatch(
            "TASK-301", role="research", stream="research",
            run_id=run_id, node_id="parallel_research",
            project_root=str(self.proj), db_path=self.db_path,
        )
        handoff_dispatcher.complete_dispatch(
            p_res["handoff_id"], status="done", summary="Research complete",
            project_root=str(self.proj), db_path=self.db_path,
        )
        eng.advance(run_id, summary="Research done")
        eng.advance(run_id, summary="Purpose done")
        eng.advance(run_id, summary="Design done")
        eng.advance(run_id, actor="human", summary="Spec approved")
        eng.advance(run_id, summary="Plan done")

        p_be = handoff_dispatcher.prepare_dispatch(
            "TASK-301", role="ngpowers-backend-dev", stream="backend",
            run_id=run_id, node_id="implement_fanout",
            project_root=str(self.proj), db_path=self.db_path,
        )
        handoff_dispatcher.complete_dispatch(
            p_be["handoff_id"], status="needs_contract_change",
            summary="Missing pagination cursor", contract_diff="Add cursor param",
            project_root=str(self.proj), db_path=self.db_path,
        )
        nxt = eng.next_action(run_id=run_id)
        self.assertEqual(len(nxt["contract_change_escalations"]), 1)
        esc = eng.advance(run_id, summary="Escalate to spec_design")
        self.assertEqual(esc["status"], "RUNNING")
        self.assertEqual(esc["transition"], "on_contract_change")
        self.assertEqual(esc["current_node"], "spec_design")

    def test_validate_verify_reports_base_branch_drift_advisory(self):
        v_repo = Path(self.tmp.name) / "v_drift"
        (v_repo / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (v_repo / ".ngpowers" / "config.yml").write_text(
            'version: "2.0"\n'
            'git:\n  target_branch: "main"\n'
            'profile:\n  org_mode: "solo"\n  pdlc_depth: "standard"\n'
            'verify:\n'
            '  enforce_test_honesty: false\n'
            '  enforce_traceability: false\n'
            '  enforce_diff_coverage: false\n'
            '  enforce_contract_diff: false\n',
            encoding="utf-8",
        )
        (v_repo / ".ngpowers" / "profile.yml").write_text('org_mode: "solo"\npdlc_depth: "standard"\n', encoding="utf-8")

        def _g(*args):
            subprocess.run(["git", "-C", str(v_repo), *args], check=True, capture_output=True)

        _g("init", "-b", "main")
        _g("config", "user.name", "Test")
        _g("config", "user.email", "test@example.com")
        (v_repo / "app.py").write_text("x = 1\n", encoding="utf-8")
        _g("add", ".")
        _g("commit", "--no-verify", "-m", "base")
        _g("checkout", "-b", "feat/task-drift")
        (v_repo / "feat.py").write_text("y = 2\n", encoding="utf-8")
        _g("add", ".")
        _g("commit", "--no-verify", "-m", "feat")
        _g("checkout", "main")
        (v_repo / "other.py").write_text("z = 3\n", encoding="utf-8")
        _g("add", ".")
        _g("commit", "--no-verify", "-m", "advance main")

        art_dir = v_repo / "docs" / "active" / "TASK-801_drift"
        art_dir.mkdir(parents=True, exist_ok=True)
        (art_dir / "task.md").write_text("- `[x]` Done\n", encoding="utf-8")
        (art_dir / "walkthrough.md").write_text(
            "# Walkthrough TASK-801\n\n## Changes\n- Added feat.py.\n\n## Tests\n- Passed.\n",
            encoding="utf-8",
        )
        db_p = str(v_repo / ".ngpowers" / "state.db")
        with state_db.StateDB(db_p) as vdb:
            vdb.init_task("TASK-801", "feat/task-drift", track="lite", artifact_dir="docs/active/TASK-801_drift")
            vdb.register_task_worktree("TASK-801", ".", "feat/task-drift", str(v_repo), status="active")

        res = validate_verify.validate_verify("TASK-801", str(v_repo), db_p)
        self.assertTrue(res["passed"], res)
        self.assertEqual(len(res.get("base_branch_drift") or []), 1)
        self.assertEqual(res["base_branch_drift"][0]["behind_commits"], 1)
        self.assertTrue(any("Base-Branch Drift" in w for w in (res.get("warnings") or [])))


if __name__ == "__main__":
    unittest.main()

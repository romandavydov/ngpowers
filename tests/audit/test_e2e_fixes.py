"""
Regression tests for all 9 defects discovered during E2E validation (DEF-01 .. DEF-09):
- DEF-01: manage_worktree CLI returns non-zero exit code when merge/remove gate blocks.
- DEF-02: worktree_dashboard.check_worktree_modified_files preserves first char of git status --porcelain paths and ignores .ngpowers_task.json.
- DEF-03: validate-purpose auto-detects intent_lite.md / type: intent_lite without requiring --mode product.
- DEF-04: validate_delta_compliance parses backtick-wrapped paths and trailing descriptions in prd.md.
- DEF-05: SpecParser inherits [ADDED]/[MODIFIED]/[DEPRECATED] from enclosing ## section headers and .delta.md defaults so spec-diff and sync-delta-spec actually merge scenarios.
- DEF-06: state_db.init_task does not let post-merge hydration on main/master clobber a task's feature branch_name, and merge_worktree does not mask archival errors with [OK].
- DEF-07: reverse_spec_gen generates SDD 2.0 compliant service_spec.md (YAML frontmatter + Living BDD Baseline) passing validate-spec --strict.
- DEF-08: state_db.init_task accepts --artifact-dir and get_artifact_dir auto-heals missing default docs/active/<TASK> to existing docs/active/<TASK>_<slug>.
- DEF-09: README.md and docs/adoption-modes.md stay in sync with actual disk skill count and MCP tool counts.
"""
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLI = [sys.executable, "-m", "ngpowers"]

sys.path.insert(0, str(ROOT))
import ngpowers.mcp.server as mcp_server
from ngpowers.cli import hooks, profile_manager
from ngpowers.specs import reverse_spec_gen
from ngpowers.core import state_db
from ngpowers.specs import sync_delta_spec
from ngpowers.specs import traceability_engine
from ngpowers.specs import validate_delta_compliance
from ngpowers.specs import validate_spec
from ngpowers.sdlc import worktree_dashboard


def _init_git(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=path, check=True)


def _cli_env() -> dict:
    env = os.environ.copy()
    env.pop("PROJECT_ROOT", None)
    env.pop("NGPOWERS_PROJECT_ROOT", None)
    env["FRAMEWORK_ROOT"] = str(ROOT)
    # Child processes start in temporary repositories outside this checkout.
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(ROOT), env.get("PYTHONPATH"))))
    env["PYTHONUTF8"] = "1"
    return env


class TestE2EAuditRegressions(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_reg_fixes_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_persistent_hook_prefers_installer_python_over_path_alias(self):
        executable = "C:/Dev Tools/Team's env/Scripts/python.exe"
        with mock.patch.object(hooks, "is_ephemeral_uvx_runtime", return_value=False), \
                mock.patch.object(sys, "executable", executable):
            self.assertTrue(hooks.install_hook_file(str(self.tmp), "post-checkout",
                                                   "ngpowers.sdlc.hydrate_state", "hydrate-state", str(ROOT)))
        script = (self.tmp / "post-checkout").read_text(encoding="utf-8")
        installer = script.index("PYTHON_EXEC=" + shlex.quote(executable))
        self.assertLess(script.index("$VIRTUAL_ENV/Scripts/python.exe"), installer)
        self.assertLess(installer, script.index("command -v python3"))

    def test_def01_worktree_merge_returns_nonzero_when_phase4_gate_blocks(self):
        repo = self.tmp / "def01_repo"
        _init_git(repo)
        (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=repo, check=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

        subprocess.run(
            CLI + ["install", "--dir", ".", "--preset", "pdlc-standard", "--env", "cursor", "--non-interactive"],
            cwd=repo, env=_cli_env(), check=True, capture_output=True,
        )
        subprocess.run(
            CLI + ["worktree", "spawn", "feat/DEF01", "--task-id", "DEF-01", "--title", "Gate test"],
            cwd=repo, env=_cli_env(), check=True, capture_output=True,
        )
        # Missing Phase 0/1/2/4 artifacts -> Phase 4 Verification Gate MUST fail with rc != 0
        res = subprocess.run(
            CLI + ["worktree", "merge", "feat/DEF01", "--local-merge"],
            cwd=repo, env=_cli_env(), capture_output=True, text=True,
        )
        self.assertNotEqual(res.returncode, 0, "worktree merge must exit non-zero when Phase 4 gate blocks")
        self.assertIn("Phase 4 Verification Gate failed", res.stderr)

    def test_def02_worktree_overlaps_preserves_full_filename_and_ignores_task_manifest(self):
        repo = self.tmp / "def02_repo"
        _init_git(repo)
        (repo / "shared.py").write_text("A = 1\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=repo, check=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

        subprocess.run(
            CLI + ["install", "--dir", ".", "--preset", "pdlc-lite", "--env", "cursor", "--non-interactive"],
            cwd=repo, env=_cli_env(), check=True, capture_output=True,
        )
        subprocess.run(
            CLI + ["worktree", "spawn", "feat/W1", "--task-id", "W-1", "--title", "W1"],
            cwd=repo, env=_cli_env(), check=True, capture_output=True,
        )
        subprocess.run(
            CLI + ["worktree", "spawn", "feat/W2", "--task-id", "W-2", "--title", "W2"],
            cwd=repo, env=_cli_env(), check=True, capture_output=True,
        )
        wt1 = repo / ".ngpowers" / "workspaces" / "feat" / "W1"
        wt2 = repo / ".ngpowers" / "workspaces" / "feat" / "W2"
        # Clean worktrees must NOT report .ngpowers_task.json as an overlap
        clean_overlaps = worktree_dashboard.get_cross_worktree_overlaps(str(repo))
        self.assertNotIn(".ngpowers_task.json", clean_overlaps)

        # Uncommitted edit to shared.py in both worktrees produces ' M shared.py' in git status --porcelain
        (wt1 / "shared.py").write_text("A = 2\n", encoding="utf-8")
        (wt2 / "shared.py").write_text("A = 3\n", encoding="utf-8")
        overlaps = worktree_dashboard.get_cross_worktree_overlaps(str(repo))
        self.assertIn("shared.py", overlaps, f"Expected full 'shared.py', got {overlaps}")
        self.assertNotIn("hared.py", overlaps)
        self.assertNotIn(".ngpowers_task.json", overlaps)

    def test_def03_validate_purpose_autodetects_intent_lite(self):
        intent_file = self.tmp / "intent_lite.md"
        intent_file.write_text(
            "---\ntype: intent_lite\noutcome_verified: false\n---\n"
            "# Intent-Lite: Fast Feature\n"
            "* **Accountable Human:** alice\n"
            "## Hypothesis & Problem\nReduce latency.\n"
            "## KPI\np99 < 100ms.\n"
            "## Acceptance Criteria\nGiven request, When served, Then < 100ms.\n",
            encoding="utf-8",
        )
        res = subprocess.run(
            CLI + ["validate-purpose", "--file", str(intent_file)],
            cwd=self.tmp, env=_cli_env(), capture_output=True, text=True,
        )
        self.assertEqual(res.returncode, 0, f"Intent-Lite should pass without --mode product: {res.stdout} {res.stderr}")
        payload = json.loads(res.stdout)
        self.assertTrue(payload["passed"])
        self.assertEqual(payload.get("mode"), "product")

    def test_def04_validate_delta_compliance_parses_backtick_paths(self):
        prd = self.tmp / "prd.md"
        prd.write_text(
            "## 1.1. Delta Specs\n"
            "- **[ADDED]** `services/orders/internal/usecase/promo.py` — promo engine\n"
            "- **[MODIFIED]** `services/orders/internal/usecase/order.py` (hook promo)\n"
            "- **[MODIFIED]** [handler.py](file:///services/orders/handler.py)\n"
            "- **[ADDED]** `services/orders/a.py`, `services/orders/b-c.py` — add `OrderService` and `PromoCalc`\n"
            "- **[MODIFIED]** services/orders/c.py, services/orders/d.py — update `Helper`\n"
            "- **[ADDED]** `services/orders/x.py`, `services/orders/y.py`: adds `FooService` and `BarHelper`\n"
            "- **[MODIFIED]** services/orders/z.py: updates handler\n"
            "- **[REMOVED]** `services/orders/legacy.py` — removed obsolete endpoint\n"
            "- **[ADDED]** `[services/orders/linked_new.py](file:///services/orders/linked_new.py#L1-L20)` — linked new file\n"
            "- [NEW] `services/orders/fallback_new.py` — legacy fallback alias\n"
            "* Prose mentioning [ADDED] mid-sentence should not create `services/orders/ignored_prose.py`.\n",
            encoding="utf-8",
        )
        declared = validate_delta_compliance.parse_declared_files_from_prd(str(prd))
        self.assertIn("services/orders/internal/usecase/promo.py", declared)
        self.assertIn("services/orders/internal/usecase/order.py", declared)
        self.assertIn("services/orders/handler.py", declared)
        self.assertIn("services/orders/a.py", declared)
        self.assertIn("services/orders/b-c.py", declared)
        self.assertIn("services/orders/c.py", declared)
        self.assertIn("services/orders/d.py", declared)
        self.assertIn("services/orders/x.py", declared)
        self.assertIn("services/orders/y.py", declared)
        self.assertIn("services/orders/z.py", declared)
        self.assertIn("services/orders/legacy.py", declared)
        self.assertIn("services/orders/linked_new.py", declared)
        self.assertIn("services/orders/fallback_new.py", declared)
        self.assertNotIn("services/orders/ignored_prose.py", declared)
        self.assertNotIn("OrderService", declared)
        self.assertNotIn("PromoCalc", declared)
        self.assertNotIn("Helper", declared)
        self.assertNotIn("FooService", declared)
        self.assertNotIn("BarHelper", declared)
        self.assertNotIn("services/orders/z.py: updates handler", declared)
        for item in declared:
            self.assertNotIn("`", item)

    def test_def05_delta_spec_section_headers_sync_into_baseline(self):
        proj = self.tmp / "def05_proj"
        (proj / "services" / "orders").mkdir(parents=True)
        (proj / "docs" / "active" / "T5").mkdir(parents=True)

        baseline = proj / "services" / "orders" / "service_spec.md"
        baseline.write_text(
            "---\nid: orders-svc\ntype: service_spec\nversion: 1.0.0\nowner: team\nstatus: active\n---\n"
            "# Orders\n\n## 🧪 6. System Behavior Scenarios (Living BDD Baseline)\n\n"
            "### [SCN-ORD-BASE-01] Base\n- **Given** a\n- **When** b\n- **Then** c\n",
            encoding="utf-8",
        )
        delta = proj / "docs" / "active" / "T5" / "promo.delta.md"
        delta.write_text(
            "---\nid: T5-promo\ntype: delta_spec\ntask_id: T5\ntarget_spec: services/orders/service_spec.md\nstatus: proposed\n---\n"
            "# Delta\n\n## [ADDED] Scenarios\n\n"
            "### [SCN-ORD-PROMO-01] Promo cap 90%\n"
            "- **Given** total 100\n- **When** 95% promo\n- **Then** System MUST cap total at 10\n",
            encoding="utf-8",
        )
        parsed = traceability_engine.SpecParser.parse_spec_file(str(delta), str(proj))
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0].status, "ADDED")

        syncer = sync_delta_spec.DeltaSpecSyncer(project_root=str(proj))
        sync_res = syncer.sync_scenarios(str(delta))
        self.assertEqual(sync_res["added_count"], 1)
        self.assertIn("SCN-ORD-PROMO-01", sync_res["added_scenarios"])
        self.assertIn("SCN-ORD-PROMO-01", baseline.read_text(encoding="utf-8"))

    def test_def06_and_def08_state_db_preserves_feature_branch_and_autoheals_artifact_dir(self):
        proj = self.tmp / "def06_proj"
        (proj / ".ngpowers").mkdir(parents=True)
        slug_dir = proj / "docs" / "active" / "TASK-42_promo_codes"
        slug_dir.mkdir(parents=True)

        db_path = str(proj / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_path)

        # DEF-06: feature branch MUST NOT be clobbered by subsequent hydration on 'main'
        db.init_task("TASK-42", "feat/TASK-42", track="standard")
        db.init_task("TASK-42", "main", track="standard")
        self.assertEqual(db.get_task_branch("TASK-42"), "feat/TASK-42")

        # DEF-08a: explicit artifact_dir on init_task
        db.init_task("TASK-43", "feat/TASK-43", track="standard", artifact_dir="docs/active/TASK-43_custom")
        self.assertEqual(db.get_artifact_dir("TASK-43")["artifact_dir"], "docs/active/TASK-43_custom")

        # DEF-08b: stale non-existent docs/active/TASK-42 auto-heals to existing docs/active/TASK-42_promo_codes
        db.set_artifact_dir("TASK-42", "docs/active/TASK-42", overwrite=True)
        resolved = db.get_artifact_dir("TASK-42")
        self.assertEqual(resolved["artifact_dir"], "docs/active/TASK-42_promo_codes")

    def test_def07_reverse_spec_passes_strict_validate_spec(self):
        proj = self.tmp / "def07_proj"
        svc = proj / "services" / "payments"
        svc.mkdir(parents=True)
        (proj / ".ngpowers").mkdir()
        (svc / "processor.go").write_text("package payments\nfunc ProcessPayment() error { return nil }\n", encoding="utf-8")

        old_cwd = os.getcwd()
        try:
            os.chdir(proj)
            res = reverse_spec_gen.generate_baseline_spec(str(svc), spec_type="service")
        finally:
            os.chdir(old_cwd)

        spec_path = Path(res["output_path"])
        self.assertTrue(spec_path.is_file())
        spec_txt = spec_path.read_text(encoding="utf-8")
        self.assertNotIn("Delta Log", spec_txt)
        self.assertNotIn("Дельта-история изменений", spec_txt)
        self.assertNotIn("INITIAL_IMPORT", spec_txt)
        val = validate_spec.validate_spec_file(str(spec_path), project_root=str(proj), strict=True)
        self.assertTrue(val["passed"], f"reverse-spec output failed strict validate-spec: {val['issues']}")
        self.assertEqual(val["warning_count"], 0, f"Unexpected warnings in reverse-spec output: {val['issues']}")

    def test_validate_spec_warns_on_in_spec_changelog_and_allows_removed_without_gwt(self):
        proj = self.tmp / "changelog_warn_proj"
        svc = proj / "services" / "auth"
        svc.mkdir(parents=True)
        spec_file = svc / "service_spec.md"
        spec_file.write_text(
            "---\nid: auth\nservice: auth\nversion: 1.0.0\n---\n"
            "# Auth\n\n## 5. Delta Log\n- added X\n\n"
            "## 6. System Behavior Scenarios (Living BDD Baseline)\n\n"
            "### [SCN-AUTH-001] Old [REMOVED]\n- **Type:** E2E\n- **Revision:** 1.0.0\n",
            encoding="utf-8",
        )
        res = validate_spec.validate_spec_file(str(spec_file), project_root=str(proj), strict=True)
        self.assertTrue(res["passed"], f"Unexpected strict error: {res['issues']}")
        rules = {iss["rule"] for iss in res["issues"]}
        self.assertIn("IN_SPEC_CHANGELOG_DETECTED", rules)
        self.assertNotIn("INCOMPLETE_BDD_SCENARIO", rules)

    def test_sync_service_spec_handles_added_modified_and_removed(self):
        from ngpowers.specs import sync_service_spec

        proj = self.tmp / "svc_sync_proj"
        svc = proj / "services" / "orders"
        (svc / "internal").mkdir(parents=True)
        (svc / "internal" / "handler.go").write_text("package internal\n", encoding="utf-8")
        (svc / "internal" / "auth_handler.go").write_text("package internal\n", encoding="utf-8")
        (svc / "internal" / "repo.go").write_text("package internal\n", encoding="utf-8")

        spec_file = svc / "service_spec.md"
        spec_file.write_text(
            "---\nid: orders\nservice: orders\nversion: 1.0.0\n---\n"
            "# Orders\n\n"
            "## 2. Codebase Topology, Packages & Key Files\n"
            "* **[internal/handler.go](file:///internal/handler.go)** — Legacy handler\n"
            "* **[internal/auth_handler.go](file:///internal/auth_handler.go)** — Auth middleware\n\n"
            "## 6. System Behavior Scenarios (Living BDD Baseline)\n",
            encoding="utf-8",
        )

        prd_file = proj / "prd.md"
        prd_file.write_text(
            "## 1.1. Delta Specs\n"
            "- **[ADDED]** `[internal/repo.go](file:///internal/repo.go)` — Order repository\n"
            "- **[ADDED]** `internal/new-helper.go` — Hyphenated helper module\n"
            "- [NEW] `internal/fallback_new.go` — Legacy fallback entry\n"
            "- **[MODIFIED]** `[internal/auth_handler.go](file:///internal/auth_handler.go)` — Updated JWT auth\n"
            "- **[REMOVED]** `[internal/handler.go](file:///internal/handler.go)` — Removed legacy handler\n",
            encoding="utf-8",
        )

        deltas = sync_service_spec.parse_delta_specs_from_prd(str(prd_file))
        self.assertEqual([d["action"] for d in deltas], ["ADDED", "ADDED", "ADDED", "MODIFIED", "REMOVED"])
        self.assertEqual(deltas[1]["file"], "internal/new-helper.go")
        self.assertEqual(deltas[2]["file"], "internal/fallback_new.go")
        res = sync_service_spec.sync_service_spec(str(svc), deltas)
        self.assertTrue(res["updated"])
        self.assertEqual(len(res["entries_added"]), 3)
        self.assertEqual(len(res["entries_updated"]), 1)
        self.assertEqual(res["entries_removed"], ["internal/handler.go"])

        updated_txt = spec_file.read_text(encoding="utf-8")
        self.assertNotIn("internal/handler.go", updated_txt)
        self.assertIn("internal/auth_handler.go", updated_txt)
        self.assertIn("Updated JWT auth", updated_txt)
        self.assertNotIn("Auth middleware", updated_txt)
        self.assertIn("internal/repo.go", updated_txt)
        self.assertIn("internal/new-helper.go", updated_txt)
        self.assertIn("internal/fallback_new.go", updated_txt)

    def test_reverse_spec_gen_overwrite_guard_tsx_lang_and_sync_compat(self):
        import json
        import subprocess
        import sys
        from ngpowers.specs import sync_service_spec

        proj = self.tmp / "rev_guard_proj"
        svc = proj / "services" / "web"
        svc.mkdir(parents=True)
        (proj / ".ngpowers").mkdir()
        (svc / "App.tsx").write_text("export function App() { return null; }\n", encoding="utf-8")
        (svc / "handler.go").write_text("package web\nfunc Serve() error { return nil }\n", encoding="utf-8")

        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT)

        first = subprocess.run(
            [sys.executable, "-m", "ngpowers", "reverse-spec", "--dir", str(svc), "--type", "service", "--json"],
            cwd=str(proj),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        first_data = json.loads(first.stdout)
        self.assertEqual(first_data["status"], "success")
        self.assertTrue(first_data["passed"])

        spec_path = Path(first_data["output_path"])
        spec_txt = spec_path.read_text(encoding="utf-8")
        self.assertIn("## 2. Codebase Topology & Key Files", spec_txt)
        self.assertIn("App.tsx", spec_txt)
        val = validate_spec.validate_spec_file(str(spec_path), project_root=str(proj), strict=True)
        self.assertTrue(val["passed"], val["issues"])
        self.assertEqual(val["warning_count"], 0, val["issues"])

        # Custom edit must be preserved when --force is omitted
        custom_txt = spec_txt + "\n<!-- curated marker -->\n"
        spec_path.write_text(custom_txt, encoding="utf-8")
        blocked = subprocess.run(
            [sys.executable, "-m", "ngpowers", "reverse-spec", "--dir", str(svc), "--type", "service", "--json"],
            cwd=str(proj),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertNotEqual(blocked.returncode, 0)
        blocked_data = json.loads(blocked.stdout)
        self.assertEqual(blocked_data["status"], "blocked")
        self.assertIn("curated marker", spec_path.read_text(encoding="utf-8"))

        # --force --lang ru overwrites with Russian Topology heading
        forced_ru = subprocess.run(
            [sys.executable, "-m", "ngpowers", "reverse-spec", "--dir", str(svc), "--type", "service", "--lang", "ru", "--force", "--json"],
            cwd=str(proj),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(forced_ru.returncode, 0, forced_ru.stdout + forced_ru.stderr)
        ru_txt = spec_path.read_text(encoding="utf-8")
        self.assertIn("## 2. Топология кодовой базы и ключевые файлы", ru_txt)

        # sync_service_spec must directly update reverse-spec-generated service_spec.md
        prd_file = proj / "prd.md"
        prd_file.write_text(
            "## 1.1. Delta Specs\n"
            "- **[ADDED]** `services/web/new_view.tsx` — Added view\n"
            "- **[MODIFIED]** `services/web/App.tsx` — Updated layout\n"
            "- **[REMOVED]** `services/web/handler.go` — Removed legacy handler\n",
            encoding="utf-8",
        )
        deltas = sync_service_spec.parse_delta_specs_from_prd(str(prd_file))
        sync_res = sync_service_spec.sync_service_spec(str(svc), deltas)
        self.assertTrue(sync_res["updated"], sync_res)
        self.assertNotIn("not found", sync_res.get("message", "").lower())
        synced_txt = spec_path.read_text(encoding="utf-8")
        self.assertIn("new_view.tsx", synced_txt)
        self.assertIn("Updated layout", synced_txt)
        self.assertNotIn("handler.go", synced_txt.split("## 3.")[0])

    def test_sync_service_spec_preserves_h3_subsections_and_cli_fails_closed_without_prd_or_task(self):
        import json
        import subprocess
        import sys
        from ngpowers.specs import sync_service_spec

        proj = self.tmp / "sync_h3_proj"
        svc = proj / "services" / "api"
        svc.mkdir(parents=True)
        (proj / ".ngpowers").mkdir()
        spec_file = svc / "service_spec.md"
        spec_file.write_text(
            "---\nid: api\nservice: api\nversion: 1.0.0\n---\n"
            "# API\n\n"
            "## 2. Codebase Topology, Packages & Key Files\n"
            "### Packages, Subpackages & Key Modules\n"
            "* **[internal/app.go](file:///internal/app.go)** — Old entrypoint\n\n"
            "## 3. Data Storage & Schema Pointers\n"
            "* PostgreSQL\n\n"
            "## 6. System Behavior Scenarios (Living BDD Baseline)\n",
            encoding="utf-8",
        )

        deltas = [
            {"action": "MODIFIED", "file": "internal/app.go", "link": "file:///internal/app.go", "description": "Refactored entrypoint"},
            {"action": "ADDED", "file": "internal/health.go", "link": "file:///internal/health.go", "description": "Healthcheck"},
        ]
        res = sync_service_spec.sync_service_spec(str(svc), deltas)
        self.assertTrue(res["updated"], res)
        updated = spec_file.read_text(encoding="utf-8")
        self.assertIn("### Packages, Subpackages & Key Modules", updated)
        self.assertIn("Refactored entrypoint", updated)
        self.assertIn("internal/health.go", updated)
        self.assertIn("## 3. Data Storage & Schema Pointers", updated)
        self.assertIn("* PostgreSQL", updated)

        # CLI must fail closed when neither --task nor --prd is provided
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT)
        cli_res = subprocess.run(
            [sys.executable, "-m", "ngpowers", "sync-spec", "--service", str(svc)],
            cwd=str(proj),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertNotEqual(cli_res.returncode, 0)
        cli_data = json.loads(cli_res.stdout)
        self.assertEqual(cli_data["status"], "error")
        self.assertFalse(cli_data["passed"])

    def test_def09_readme_and_adoption_modes_counts_match_codebase(self):
        disk_skills = len([d for d in (ROOT / "skills").iterdir() if d.is_dir() and d.name.startswith("ngpowers-")])
        self.assertEqual(mcp_server.get_tools_for_mode("off"), [])
        res_uris = mcp_server.get_resources_for_mode("resources")
        bridge_tools = mcp_server.get_tools_for_mode("bridge")
        self.assertEqual(len(res_uris), 5)
        self.assertEqual(bridge_tools, ["ngpowers_cli"])

        readme_en = (ROOT / "README.md").read_text(encoding="utf-8")
        readme_ru = (ROOT / "README.ru.md").read_text(encoding="utf-8")
        adoption_en = (ROOT / "docs" / "adoption-modes.md").read_text(encoding="utf-8")
        adoption_ru = (ROOT / "docs" / "adoption-modes.ru.md").read_text(encoding="utf-8")

        self.assertIn(f"`{disk_skills}`", readme_en)
        self.assertIn(f"`{disk_skills}`", readme_ru)
        self.assertIn("`off` (0) / `resources` (5 URI) / `bridge` (1 tool)", readme_en)
        self.assertRegex(readme_ru, r"`off` \(0\) / `resources` \(5 URI\) / `bridge` \(1 (?:тул|инструмент)\)")
        self.assertIn(f"of {disk_skills}", adoption_en)
        self.assertIn(f"из {disk_skills}", adoption_ru)

        for preset_name in profile_manager.PRESETS:
            expected_n = len(profile_manager.resolve_enabled_skills(
                profile_manager.apply_preset(preset_name, {"stacks": []}),
                str(ROOT),
            ))
            for doc_label, doc_txt in (("docs/adoption-modes.md", adoption_en), ("docs/adoption-modes.ru.md", adoption_ru)):
                self.assertIn(
                    f"| **`{preset_name}`**",
                    doc_txt,
                    f"Preset {preset_name} missing from {doc_label}",
                )
                self.assertIn(f"| **{expected_n}** |", doc_txt)

    def test_packaging_hygiene_and_new_readonly_pslc_mcp_tools(self):
        from ngpowers.cli.catalog import build_command_aliases

        # No stray .ngpowers runtime dir inside skills/
        self.assertFalse((ROOT / "skills" / "ngpowers-coder" / ".ngpowers").exists())
        setup_txt = (ROOT / "setup.py").read_text(encoding="utf-8")
        self.assertIn('".ngpowers"', setup_txt)

        # PSLC/Bridge operational commands live in CLI catalog & read-only status lives in MCP Resources
        aliases = build_command_aliases()
        for cmd in ("ops-triage", "runbook", "change", "pslc-bridge", "service", "drill"):
            self.assertIn(cmd, aliases, f"Missing PSLC CLI command '{cmd}' in catalog")
        self.assertEqual(len(mcp_server.MCP_RESOURCE_URIS), 5)
        self.assertIn("ngpowers://status", mcp_server.MCP_RESOURCE_URIS)
        self.assertIn("ngpowers://events/inbox", mcp_server.MCP_RESOURCE_URIS)
        self.assertTrue(callable(mcp_server.resource_status))
        self.assertTrue(callable(mcp_server.resource_events_inbox))
        self.assertEqual(mcp_server.get_tools_for_mode("bridge"), ["ngpowers_cli"])


if __name__ == "__main__":
    unittest.main()

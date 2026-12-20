"""Comprehensive tests for EN-first localization and reusable project/global template packs."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock
import yaml

from ngpowers.cli import installer, templates_cli
from ngpowers.core import config, state_db, task_lifecycle, template_packs, tracker_detector
from ngpowers.quality import qa_verdict
from ngpowers.sdlc import activate_subtask, backlog_engine, diagnose_sdlc
from ngpowers.specs import (
    reverse_spec_gen,
    sync_delta_spec,
    sync_service_spec,
    traceability_engine,
    validate_plan,
    validate_prd,
    validate_purpose,
    validate_spec,
)


def _set_project_lang(root: Path, lang: str, pack: str | None = None) -> None:
    ng = root / ".ngpowers"
    ng.mkdir(parents=True, exist_ok=True)
    cfg = {
        "version": "2.0",
        "project": {"name": "demo", "primary_language": "python"},
        "profile": {"language": lang, "lifecycle_scope": "pdlc", "pdlc_depth": "standard"},
        "templates": {"pack": pack or ("ru" if lang == "ru" else "en")},
    }
    (ng / "config.yml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")


class TestTemplatePacksAndI18N(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_root = Path(self._tmp.name)
        self.ng_home = self.tmp_root / "global_home"
        self.ng_home.mkdir(parents=True, exist_ok=True)
        self.project = self.tmp_root / "project"
        self.project.mkdir(parents=True, exist_ok=True)
        self._env_patch = mock.patch.dict(os.environ, {"NGPOWERS_HOME": str(self.ng_home)})
        self._env_patch.start()
        self._old_cwd = os.getcwd()
        os.chdir(str(self.project))

    def tearDown(self):
        os.chdir(self._old_cwd)
        self._env_patch.stop()
        self._tmp.cleanup()

    def test_builtin_packs_validate(self):
        for pack_name in ("en", "ru"):
            res = template_packs.validate_template_pack(pack_name, project_root=str(self.project))
            self.assertTrue(res["passed"], f"Built-in pack '{pack_name}' failed: {res}")
            self.assertEqual(res["missing"], [])
            self.assertEqual(res["resolved_count"], len(template_packs.DOCUMENT_TEMPLATE_FILES))

    def test_default_install_uses_en_and_ru_flag_switches_pack(self):
        res_en = installer.install_ngpowers(
            str(self.project),
            selected_envs=["cursor"],
            install_cli=False,
            quiet=True,
        )
        self.assertEqual(res_en["language"], "en")
        self.assertEqual(res_en["template_pack"], "en")
        self.assertEqual(config.resolve_project_language(str(self.project)), "en")
        self.assertEqual(config.resolve_template_pack_name(str(self.project)), "en")
        purpose_en = (self.project / ".ngpowers" / "templates" / "purpose.md").read_text(encoding="utf-8")
        self.assertIn("Business Goals & Concept", purpose_en)

        # Switch to Russian pack while keeping shared engine assets intact
        res_ru = installer.install_ngpowers(
            str(self.project),
            selected_envs=["cursor"],
            install_cli=False,
            language="ru",
            quiet=True,
        )
        self.assertEqual(res_ru["language"], "ru")
        self.assertEqual(res_ru["template_pack"], "ru")
        purpose_ru = (self.project / ".ngpowers" / "templates" / "purpose.md").read_text(encoding="utf-8")
        self.assertIn("Бизнес-цели и концепт", purpose_ru)
        self.assertTrue((self.project / ".ngpowers" / "templates" / "config.yml").is_file())
        self.assertTrue((self.project / ".ngpowers" / "templates" / "security" / "INDEX.md").is_file())
        self.assertTrue((self.project / ".cursor" / "templates" / "security" / "go.md").is_file())

    def test_global_fork_manual_copy_rename_and_partial_inheritance(self):
        # Fork EN into global scope
        fork_res = template_packs.fork_template_pack(
            "en",
            "acme-team",
            scope="global",
            project_root=str(self.project),
        )
        self.assertEqual(fork_res["scope"], "global")
        acme_dir = Path(fork_res["path"])
        self.assertTrue((acme_dir / "pack.yml").is_file())

        # Manually copy & rename directory WITHOUT editing pack.yml
        beta_dir = self.ng_home / "template-packs" / "beta-team"
        shutil.copytree(acme_dir, beta_dir)
        # Keep only one customized template file to verify inheritance of all others from 'en'
        for md in list(beta_dir.glob("*.md")):
            if md.name != "purpose.md":
                md.unlink()
        (beta_dir / "purpose.md").write_text("# Custom Beta Purpose\n\nCustom content.\n", encoding="utf-8")

        packs = template_packs.discover_template_packs(project_root=str(self.project))
        self.assertIn("beta-team", packs)
        self.assertEqual(packs["beta-team"]["scope"], "global")

        resolved = template_packs.resolve_template_pack("beta-team", project_root=str(self.project))
        self.assertEqual(resolved["overrides"], ["purpose.md"])
        self.assertIn("prd.md", resolved["files"])
        self.assertIn("task.md", resolved["files"])

        # Install using renamed global pack
        res = installer.install_ngpowers(
            str(self.project),
            selected_envs=["cursor"],
            install_cli=False,
            template_pack="beta-team",
            quiet=True,
        )
        self.assertEqual(res["template_pack"], "beta-team")
        self.assertIn(
            "Custom Beta Purpose",
            (self.project / ".ngpowers" / "templates" / "purpose.md").read_text(encoding="utf-8"),
        )
        self.assertIn(
            "Technical Design (PRD)",
            (self.project / ".ngpowers" / "templates" / "prd.md").read_text(encoding="utf-8"),
        )

    def test_project_overrides_global_use_preserves_custom_files_and_uninstall(self):
        # Create global pack named 'corp'
        template_packs.fork_template_pack("en", "corp", scope="global", project_root=str(self.project))
        (self.ng_home / "template-packs" / "corp" / "purpose.md").write_text("# Global Corp Purpose\n", encoding="utf-8")

        # Create project pack with the SAME name 'corp'
        template_packs.fork_template_pack("en", "corp", scope="project", project_root=str(self.project))
        (self.project / ".ngpowers" / "template-packs" / "corp" / "purpose.md").write_text(
            "# Project Corp Purpose\n", encoding="utf-8"
        )

        packs = template_packs.discover_template_packs(project_root=str(self.project))
        self.assertEqual(packs["corp"]["scope"], "project")
        self.assertIn("global", packs["corp"]["shadowed_scopes"])

        # Install EN first, place a custom user file inside .ngpowers/templates, then switch via CLI `templates use`
        installer.install_ngpowers(
            str(self.project),
            selected_envs=["cursor"],
            install_cli=False,
            language="en",
            quiet=True,
        )
        # Switch to 'corp' via CLI
        rc = templates_cli.main(["use", "corp", "--dir", str(self.project)])
        self.assertEqual(rc, 0)
        custom_file = self.project / ".ngpowers" / "templates" / "custom_company_template.md"
        custom_file.write_text("# Custom User File\n", encoding="utf-8")
        self.assertIn(
            "Project Corp Purpose",
            (self.project / ".ngpowers" / "templates" / "purpose.md").read_text(encoding="utf-8"),
        )

        # Switch back to 'en' — custom user file MUST survive
        rc = templates_cli.main(["use", "en", "--dir", str(self.project)])
        self.assertEqual(rc, 0)
        self.assertTrue(custom_file.is_file())
        self.assertIn(
            "Business Goals & Concept",
            (self.project / ".ngpowers" / "templates" / "purpose.md").read_text(encoding="utf-8"),
        )

        # Switch to 'ru' then uninstall — custom user file MUST survive
        rc = templates_cli.main(["use", "ru", "--dir", str(self.project)])
        self.assertEqual(rc, 0)
        installer.uninstall_ngpowers(str(self.project))
        self.assertTrue(custom_file.is_file())
        self.assertFalse((self.project / ".ngpowers" / "templates" / "purpose.md").exists())

    def test_validators_support_en_ru_and_custom_pack_overrides(self):
        art_dir = self.project / "docs" / "active" / "NGP-1_demo"
        art_dir.mkdir(parents=True, exist_ok=True)
        (self.project / "app.py").write_text("print('ok')\n", encoding="utf-8")

        # 1. English artifacts
        en_purpose = art_dir / "purpose.md"
        en_purpose.write_text(
            "# Business Goals & Concept: NGP-1 Demo\n\n"
            "* **Accountable Human:** Alice\n\n"
            "## 1. Goals\n* **Problem Statement:** Users wait 5s.\n* **Business Value:** Cut latency.\n\n"
            "### 1.1. Explicit Exclusions (Out-of-Scope)\n* **Excluded functionality:** No billing.\n\n"
            "## 2. User Stories\n* As a developer, I want fast builds, so that I ship quicker.\n\n"
            "## 3. User Experience (UX) & Non-Functional Requirements\n* **Expected Performance:** p95 < 200ms.\n\n"
            "## 4. Success Metrics & Analytics\n* **Key Metrics (KPIs):** p95 180ms.\n\n"
            "## 5. Business Acceptance Criteria\n* Given traffic, When queried, Then respond < 200ms.\n",
            encoding="utf-8",
        )
        self.assertTrue(validate_purpose.validate_purpose(str(en_purpose), str(self.project))["passed"])

        en_prd = art_dir / "prd.md"
        en_prd.write_text(
            "# Technical Design (PRD): NGP-1 Demo\n\n* **Accountable Human:** Alice\n\n"
            "### 1.1. Delta Specs\n- **[MODIFIED]** `app.py` — optimize startup.\n\n"
            "## 2. System Architecture & Topology\n```mermaid\nflowchart LR\nA-->B\n```\n\n"
            "## 3. API Contracts\n* `GET /health`\n\n"
            "## 4. Database Schema & Indexes\n* None.\n\n"
            "## 5. Finite State Machine (FSM)\n* `Draft` -> `Active`\n\n"
            "## 6. Security & Threat Model\n* Authentication via Bearer token.\n\n"
            "## 7. Testing Invariants (QA)\n| SCN-01 | Unit | new | test_app.py | BVA | DIRECT: app |\n",
            encoding="utf-8",
        )
        self.assertTrue(validate_prd.validate_prd(str(en_prd), str(self.project))["passed"])

        en_task = art_dir / "task.md"
        en_task.write_text(
            "# Task Checklist: NGP-1 Demo\n\n"
            "## Implementation Preparation\n* **Affected Services:** core\n* **Rollback Strategy:** git revert\n\n"
            "- [x] Phase 0: Business Goals\n- [x] Phase 1: Architecture\n- [x] Phase 2: Plan\n"
            "- [ ] Phase 3: Local Implementation\n    - [ ] Update app.py\n- [ ] Phase 4: Verification\n",
            encoding="utf-8",
        )
        self.assertTrue(validate_plan.validate_plan(str(en_task), str(self.project))["passed"])

        # 2. English service_spec & sync_service_spec
        en_spec = self.project / "service_spec.md"
        en_spec.write_text(
            "---\nid: SPEC-DEMO-001\nservice: demo\nversion: 1.0.0\ntype: service\nstatus: active\n---\n\n"
            "# Living Specification: Demo\n\n"
            "## 2. Codebase Topology, Packages & Key Files\n\n* **[app.py](app.py)** — entry.\n\n"
            "## 6. System Behavior Scenarios (Living BDD Baseline)\n\n"
            "### [SCN-01] Works [ACTIVE]\n- **Type:** Unit\n- **Revision:** 1.0.0\n- **Given** a running service\n- **When** called\n- **Then** returns OK.\n",
            encoding="utf-8",
        )
        val_spec = validate_spec.validate_spec_file(str(en_spec), project_root=str(self.project), strict=True)
        self.assertTrue(val_spec["passed"], f"EN service_spec failed: {val_spec}")
        sync_res = sync_service_spec.sync_service_spec(str(self.project), [])
        self.assertNotIn("not found", sync_res.get("message", "").lower())

        # 3. Custom 3rd-language pack with pack.yml validation overrides
        de_dir = self.project / ".ngpowers" / "template-packs" / "de-custom"
        de_dir.mkdir(parents=True, exist_ok=True)
        (de_dir / "pack.yml").write_text(
            yaml.safe_dump(
                {
                    "language": "de",
                    "extends": "en",
                    "validation": {
                        "purpose": {
                            "replace_keywords": True,
                            "required_keywords": {
                                "Ziele": ["1\\.\\s*ziele"],
                                "Akzeptanz": ["akzeptanzkriterien"],
                            },
                            "forbidden_placeholders": ["\\[Platzhalter\\]"],
                        }
                    },
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        (de_dir / "purpose.md").write_text("# Ziele: [Platzhalter]\n", encoding="utf-8")
        _set_project_lang(self.project, "de", pack="de-custom")

        de_purpose = art_dir / "purpose.md"
        de_purpose.write_text(
            "# Geschäftsziele: Demo\n\n## 1. Ziele\nSchnellere Antwortzeiten unter 200 ms.\n\n"
            "## 2. Akzeptanzkriterien\nAntwortzeit liegt stabil unter 200 ms bei 100 RPS.\n",
            encoding="utf-8",
        )
        self.assertTrue(validate_purpose.validate_purpose(str(de_purpose), str(self.project))["passed"])

    def test_python_generators_default_en_and_switch_to_ru(self):
        # --- Default EN ---
        _set_project_lang(self.project, "en")
        (self.project / "svc").mkdir(parents=True, exist_ok=True)
        (self.project / "svc" / "main.py").write_text("def hello():\n    return 1\n", encoding="utf-8")

        spec_en = reverse_spec_gen.generate_baseline_spec("svc")
        spec_en_txt = Path(spec_en["output_path"]).read_text(encoding="utf-8")
        self.assertIn("# Living Service Specification:", spec_en_txt)

        sub_spec = self.project / "docs" / "epics" / "NGP-10_epic" / "tasks" / "NGP-11_slice.md"
        sub_spec.parent.mkdir(parents=True, exist_ok=True)
        sub_spec.write_text("# Subtask Spec: NGP-11 — Slice\n\n- [ ] Edit svc/main.py\n", encoding="utf-8")
        parsed_en = activate_subtask.SubtaskSpecParser.parse_file(str(sub_spec), lang="en")
        task_en_txt = activate_subtask.SubtaskArtifactBuilder.build_task_md(parsed_en, "docs/epics/NGP-10_epic/tasks/NGP-11_slice.md", lang="en")
        self.assertIn("# Task Checklist:", task_en_txt)
        self.assertIn("Phase 3: Local Implementation", task_en_txt)

        snippet_en = qa_verdict._format_walkthrough_snippet({"verdict": "PASSED", "executionTier": "L1_PR"}, {"passed": True}, {}, lang="en")
        self.assertIn("Test honesty", snippet_en)

        delta_obj = sync_delta_spec.DeltaSpecSyncer()
        merged_en, _ = delta_obj.apply_scenarios_to_content(
            "# Spec\n",
            [
                sync_delta_spec.Scenario(
                    scenario_id="SCN-1",
                    spec_id="SPEC-1",
                    title="Test",
                    spec_file="service_spec.md",
                    test_type="Unit",
                    status="ADDED",
                    revision="1.0.0",
                    steps=["Given x"],
                )
            ],
            lang="en",
        )
        self.assertIn("System Behavior Scenarios (Living BDD Baseline)", merged_en)

        md_trace_en = traceability_engine.generate_markdown_report(
            traceability_engine.MatrixReport(
                summary={"passed": True, "coverage_percentage": 100.0, "total_scenarios": 0, "covered": 0, "uncovered": 0, "drift_warning": 0},
                items=[],
                orphan_tests=[],
            ),
            lang="en",
        )
        self.assertIn("## 1. Scenario Coverage Matrix", md_trace_en)

        tracker_en = tracker_detector.detect_tracker_topology(str(self.project))
        self.assertIn("No external tracker detected", tracker_en["onboarding_questions"][0]["question"])

        fsm_en = task_lifecycle.TaskLifecycleFSM(str(self.project))
        fsm_en.record_adr("NGP-11", "Use cache", "Slow DB", "Add Redis", "Faster reads")
        adr_txt_en = Path(fsm_en._get_decisions_path("NGP-11")).read_text(encoding="utf-8")
        self.assertIn("### 1. Context", adr_txt_en)

        db_path = self.project / ".ngpowers" / "state.db"
        db = state_db.StateDB(str(db_path))
        db.init_task("NGP-11", "feat/NGP-11", artifact_dir="docs/active/NGP-11")
        dash_en = self.project / ".ngpowers" / "reports" / "dash_en.html"
        db.export_html_dashboard(str(dash_en))
        dash_en_html = dash_en.read_text(encoding="utf-8")
        self.assertIn('<html lang="en">', dash_en_html)
        self.assertIn("Total SDLC Tasks", dash_en_html)

        rep_en = self.project / ".ngpowers" / "reports" / "feat_en.html"
        db.export_feature_html_report("NGP-11", str(rep_en))
        self.assertIn("Task Details", rep_en.read_text(encoding="utf-8"))

        # Backlog promote & export EN
        bl_id = backlog_engine.add_backlog_item(
            title="Fast search",
            hypothesis="Caching improves latency",
            service_id="core",
            project_root=str(self.project),
            db_path=str(db_path),
        )["item_id"]
        backlog_engine.promote_backlog_item(
            bl_id,
            allow_experiment=True,
            approver="Alice",
            project_root=str(self.project),
            db_path=str(db_path),
        )
        exp_en = backlog_engine.export_product_markdown(project_root=str(self.project), db_path=str(db_path))
        self.assertIn("Product Backlog (Evidence-Based)", (self.project / exp_en["backlog_file"]).read_text(encoding="utf-8"))
        db.close()

        # Diagnose EN
        diag_en = diagnose_sdlc.SDLCDiagnosticEngine(project_root=str(self.project), db_path=str(db_path)).run_diagnostics()
        self.assertEqual(diag_en["language"], "en")

        # --- Switch to RU ---
        _set_project_lang(self.project, "ru")
        spec_ru = reverse_spec_gen.generate_baseline_spec("svc")
        self.assertIn("# Живая Спецификация Сервиса:", Path(spec_ru["output_path"]).read_text(encoding="utf-8"))

        parsed_ru = activate_subtask.SubtaskSpecParser.parse_file(str(sub_spec), lang="ru")
        task_ru_txt = activate_subtask.SubtaskArtifactBuilder.build_task_md(parsed_ru, "docs/epics/NGP-10_epic/tasks/NGP-11_slice.md", lang="ru")
        self.assertIn("# Чек-лист задач:", task_ru_txt)

        snippet_ru = qa_verdict._format_walkthrough_snippet({"verdict": "PASSED", "executionTier": "L1_PR"}, {"passed": True}, {}, lang="ru")
        self.assertIn("Честность тестов", snippet_ru)

        tracker_ru = tracker_detector.detect_tracker_topology(str(self.project))
        self.assertIn("Внешний трекер в Git не обнаружен", tracker_ru["onboarding_questions"][0]["question"])

        db2 = state_db.StateDB(str(db_path))
        dash_ru = self.project / ".ngpowers" / "reports" / "dash_ru.html"
        db2.export_html_dashboard(str(dash_ru))
        dash_ru_html = dash_ru.read_text(encoding="utf-8")
        self.assertIn('<html lang="ru">', dash_ru_html)
        self.assertIn("Всего задач SDLC", dash_ru_html)
        db2.close()

        diag_ru = diagnose_sdlc.SDLCDiagnosticEngine(project_root=str(self.project), db_path=str(db_path)).run_diagnostics()
        self.assertEqual(diag_ru["language"], "ru")

    def test_product_context_setup_i18n_and_system_map_clean(self):
        # EN default
        _set_project_lang(self.project, "en")
        res_en = backlog_engine.setup_product_and_observability(
            detect_only=False,
            owner="Alice",
            north_star="Weekly Active Devs",
            skip_observability=True,
            project_root=str(self.project),
        )
        self.assertTrue(res_en["product_context_created"])
        ctx_en_path = self.project / res_en["product_context_path"]
        ctx_en = ctx_en_path.read_text(encoding="utf-8")
        self.assertIn("# Product Context:", ctx_en)
        self.assertIn("## 1. Mission & North Star Metric", ctx_en)

        # RU mode
        ctx_en_path.unlink()
        _set_project_lang(self.project, "ru")
        res_ru = backlog_engine.setup_product_and_observability(
            detect_only=False,
            owner="Алиса",
            north_star="WAU",
            skip_observability=True,
            project_root=str(self.project),
        )
        self.assertTrue(res_ru["product_context_created"])
        ctx_ru = (self.project / res_ru["product_context_path"]).read_text(encoding="utf-8")
        self.assertIn("# Продуктовый контекст (Product Context):", ctx_ru)

        # EN SYSTEM_MAP has no stale v1 MCP tool names
        sys_map_en = (Path(config.get_framework_root()) / "templates" / "SYSTEM_MAP.md").read_text(encoding="utf-8")
        self.assertNotIn("ngpowers_spawn_worktree", sys_map_en)
        self.assertNotIn("ngpowers_impact_analysis", sys_map_en)
        self.assertIn("ngpowers worktree spawn", sys_map_en)

    def test_global_use_syncs_home_and_validate_catches_bad_regex_extends_and_mismatch(self):
        # Global install + templates use updates NGPOWERS_HOME/templates
        installer.install_ngpowers(
            str(self.project),
            selected_envs=["cursor"],
            install_cli=False,
            install_scope="global",
            language="en",
            quiet=True,
        )
        rc = templates_cli.main(["use", "ru", "--dir", str(self.project)])
        self.assertEqual(rc, 0)
        home_purpose = (self.ng_home / "templates" / "purpose.md").read_text(encoding="utf-8")
        self.assertIn("Бизнес-цели и концепт", home_purpose)

        # Invalid extends target
        bad_ext = self.project / ".ngpowers" / "template-packs" / "bad-ext"
        bad_ext.mkdir(parents=True, exist_ok=True)
        (bad_ext / "pack.yml").write_text(
            yaml.safe_dump({"language": "en", "extends": "nonexistent-parent"}, sort_keys=False),
            encoding="utf-8",
        )
        (bad_ext / "purpose.md").write_text("# Purpose\n", encoding="utf-8")
        res_ext = template_packs.validate_template_pack("bad-ext", project_root=str(self.project))
        self.assertFalse(res_ext["passed"])
        self.assertTrue(any("nonexistent-parent" in iss for iss in res_ext["issues"]))

        # Invalid regex in validation overrides
        bad_rx = self.project / ".ngpowers" / "template-packs" / "bad-rx"
        bad_rx.mkdir(parents=True, exist_ok=True)
        (bad_rx / "pack.yml").write_text(
            yaml.safe_dump(
                {
                    "language": "en",
                    "extends": "en",
                    "validation": {"purpose": {"required_keywords": {"Goals": ["[unclosed"]}}},
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        (bad_rx / "purpose.md").write_text("# Purpose\n", encoding="utf-8")
        res_rx = template_packs.validate_template_pack("bad-rx", project_root=str(self.project))
        self.assertFalse(res_rx["passed"])
        self.assertTrue(any("Invalid regex" in iss for iss in res_rx["issues"]))

        # Language mismatch warning (profile.language=ru vs active templates.pack=en)
        _set_project_lang(self.project, "ru", pack="en")
        res_warn = template_packs.validate_template_pack("en", project_root=str(self.project))
        self.assertTrue(res_warn["passed"])
        self.assertTrue(res_warn["warnings"], "Expected language mismatch warning")

    def test_check_links_health_template_pack_config_hint_and_global_isolation(self):
        from ngpowers.cli.installer_links import inspect_env_links

        # 1. inspect_env_links reports 'template_pack' for RU composite mount
        installer.install_ngpowers(
            str(self.project),
            selected_envs=["cursor"],
            install_cli=False,
            install_scope="global",
            language="ru",
            quiet=True,
        )
        health = inspect_env_links(str(self.project))
        self.assertEqual(health["environments"][".ngpowers"]["templates"], "template_pack")

        # 2. Generated .ngpowers/config.yml preserves self-documenting custom_name hint and stays valid YAML
        raw_cfg_txt = (self.project / ".ngpowers" / "config.yml").read_text(encoding="utf-8")
        self.assertIn('#   pack: "custom_name"', raw_cfg_txt)
        self.assertIn(".ngpowers/template-packs/", raw_cfg_txt)
        parsed_cfg = yaml.safe_load(raw_cfg_txt)
        self.assertEqual(parsed_cfg["templates"]["pack"], "ru")

        # 3. Project-scoped pack activated under global scope must NOT overwrite NGPOWERS_HOME/templates
        template_packs.fork_template_pack("en", "proj-only", scope="project", project_root=str(self.project))
        proj_purpose = self.project / ".ngpowers" / "template-packs" / "proj-only" / "purpose.md"
        proj_purpose.write_text("# Isolated Project Purpose\n", encoding="utf-8")
        rc = templates_cli.main(["use", "proj-only", "--dir", str(self.project)])
        self.assertEqual(rc, 0)
        self.assertIn(
            "Isolated Project Purpose",
            (self.project / ".ngpowers" / "templates" / "purpose.md").read_text(encoding="utf-8"),
        )
        self.assertNotIn(
            "Isolated Project Purpose",
            (self.ng_home / "templates" / "purpose.md").read_text(encoding="utf-8"),
        )

    def test_cyclic_extends_no_manifest_and_cli_subcommands(self):
        import contextlib
        import io

        # 1. Cyclic extends detection
        for a, b in (("cyc-a", "cyc-b"), ("cyc-b", "cyc-a")):
            d = self.project / ".ngpowers" / "template-packs" / a
            d.mkdir(parents=True, exist_ok=True)
            (d / "pack.yml").write_text(yaml.safe_dump({"language": "en", "extends": b}, sort_keys=False), encoding="utf-8")
            (d / "purpose.md").write_text(f"# {a}\n", encoding="utf-8")
        res_cyc = template_packs.validate_template_pack("cyc-a", project_root=str(self.project))
        self.assertFalse(res_cyc["passed"])
        self.assertTrue(any("Cyclic 'extends'" in iss for iss in res_cyc["issues"]))

        # 2. Pure folder drop-in without pack.yml
        no_man = self.project / ".ngpowers" / "template-packs" / "no-manifest"
        no_man.mkdir(parents=True, exist_ok=True)
        (no_man / "purpose.md").write_text("# Drop-in Purpose\n", encoding="utf-8")
        packs = template_packs.discover_template_packs(project_root=str(self.project))
        self.assertIn("no-manifest", packs)
        self.assertFalse(packs["no-manifest"]["has_manifest"])
        resolved = template_packs.resolve_template_pack("no-manifest", project_root=str(self.project))
        self.assertIn("prd.md", resolved["files"])
        self.assertTrue(template_packs.validate_template_pack("no-manifest", project_root=str(self.project))["passed"])

        # 3. Invalid pack name rejected
        with self.assertRaises(ValueError):
            template_packs.validate_pack_name("../evil")

        # 4. CLI subcommands (list/show/fork/validate --json + nonexistent error exit 1)
        def _run_cli(argv):
            buf = io.StringIO()
            err = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
                code = templates_cli.main(argv)
            return code, buf.getvalue(), err.getvalue()

        code, out, _ = _run_cli(["list", "--dir", str(self.project), "--json"])
        self.assertEqual(code, 0)
        self.assertIn("no-manifest", [p["name"] for p in json.loads(out)["packs"]])

        code, out, _ = _run_cli(["show", "en", "--dir", str(self.project), "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["name"], "en")

        code, out, _ = _run_cli(["fork", "en", "cli-fork", "--scope", "project", "--dir", str(self.project), "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["name"], "cli-fork")

        code, out, _ = _run_cli(["validate", "cli-fork", "--dir", str(self.project), "--json"])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["passed"])

        code, out, _ = _run_cli(["show", "does-not-exist", "--dir", str(self.project), "--json"])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["status"], "error")

    def test_global_install_integrity_isolation_and_split_workspace_pack_forwarding(self):
        from ngpowers.cli.installer_links import _repair_split_workspace_roots

        # 1. install_ngpowers with project pack under global scope must NOT leak into ng_home/templates
        template_packs.fork_template_pack("en", "proj-leak-check", scope="project", project_root=str(self.project))
        (self.project / ".ngpowers" / "template-packs" / "proj-leak-check" / "purpose.md").write_text(
            "# Project Only Leak Guard\n", encoding="utf-8"
        )
        # Seed ng_home/templates as a partial RU pack to trigger ng_home_integrity repair
        installer.install_ngpowers(
            str(self.project),
            selected_envs=["cursor"],
            install_cli=False,
            install_scope="global",
            language="ru",
            quiet=True,
        )
        home_task = self.ng_home / "templates" / "task.md"
        if home_task.exists():
            home_task.unlink()
        installer.install_ngpowers(
            str(self.project),
            selected_envs=["cursor"],
            install_cli=False,
            install_scope="global",
            template_pack="proj-leak-check",
            quiet=True,
        )
        self.assertIn(
            "Project Only Leak Guard",
            (self.project / ".ngpowers" / "templates" / "purpose.md").read_text(encoding="utf-8"),
        )
        self.assertNotIn(
            "Project Only Leak Guard",
            (self.ng_home / "templates" / "purpose.md").read_text(encoding="utf-8"),
        )

        # 2. Split-workspace repair forwards active_pack='ru' to sibling repo
        sibling = self.tmp_root / "sibling-svc"
        sib_agents = sibling / ".agents"
        (sib_agents / "skills" / "ngpowers-coder").mkdir(parents=True, exist_ok=True)
        (sib_agents / "skills" / "ngpowers-coder" / "SKILL.md").write_text("---\nname: ngpowers-coder\n---\n", encoding="utf-8")
        (sib_agents / "templates").mkdir(parents=True, exist_ok=True)
        ws_file = self.project / "multi.code-workspace"
        ws_file.write_text(json.dumps({"folders": [{"path": "."}, {"path": str(sibling)}]}), encoding="utf-8")
        _repair_split_workspace_roots(str(self.project), config.get_framework_root(), active_pack="ru")
        self.assertIn(
            "Бизнес-цели и концепт",
            (sib_agents / "templates" / "purpose.md").read_text(encoding="utf-8"),
        )

    def test_config_writers_preserve_hint_idempotency_and_preset_preserves_lang(self):
        from ngpowers.cli import profile_manager
        from ngpowers.core import config_migration

        # 1. dump_project_config_yaml idempotency
        cfg = config.get_default_config()
        dumped_1 = config.dump_project_config_yaml(cfg)
        dumped_2 = config.dump_project_config_yaml(yaml.safe_load(dumped_1))
        self.assertEqual(dumped_1, dumped_2)
        self.assertIn('#   pack: "custom_name"', dumped_1)

        # 2. Secondary config.yml writers keep hint intact
        cfg_path = self.project / ".ngpowers" / "config.yml"
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(dumped_1, encoding="utf-8")

        config_migration.migrate_project_config(str(self.project))
        self.assertIn('#   pack: "custom_name"', cfg_path.read_text(encoding="utf-8"))

        profile_manager.save_profile(str(self.project), {"language": "ru", "lifecycle_scope": "pdlc"}, preset_name="pdlc-standard")
        self.assertIn('#   pack: "custom_name"', cfg_path.read_text(encoding="utf-8"))

        backlog_engine.setup_product_and_observability(
            detect_only=False, owner="Bob", skip_observability=True, project_root=str(self.project)
        )
        raw_after = cfg_path.read_text(encoding="utf-8")
        self.assertIn('#   pack: "custom_name"', raw_after)
        self.assertIsInstance(yaml.safe_load(raw_after), dict)

        # 3. apply_preset preserves language & template_pack
        updated_prof = profile_manager.apply_preset("pdlc-strict", {"language": "ru", "template_pack": "acme"})
        self.assertEqual(updated_prof["language"], "ru")
        self.assertEqual(updated_prof["template_pack"], "acme")

    def test_negative_placeholders_and_ru_generator_branches_plus_diagnose_report(self):
        import contextlib
        import io

        art_dir = self.project / "docs" / "active" / "NGP-2_neg"
        art_dir.mkdir(parents=True, exist_ok=True)

        # 1. Raw EN templates MUST fail validators due to unreplaced placeholders
        fw_tpl = Path(config.get_framework_root()) / "templates"
        self.assertFalse(validate_purpose.validate_purpose(str(fw_tpl / "purpose.md"), str(self.project))["passed"])
        # Need purpose.md present for prd/task prereq checks
        (art_dir / "purpose.md").write_text("# temp\n", encoding="utf-8")
        prd_copy = art_dir / "prd.md"
        prd_copy.write_text((fw_tpl / "prd.md").read_text(encoding="utf-8"), encoding="utf-8")
        self.assertFalse(validate_prd.validate_prd(str(prd_copy), str(self.project))["passed"])
        task_copy = art_dir / "task.md"
        task_copy.write_text((fw_tpl / "task.md").read_text(encoding="utf-8"), encoding="utf-8")
        self.assertFalse(validate_plan.validate_plan(str(task_copy), str(self.project))["passed"])

        # Custom DE forbidden placeholder
        de_dir = self.project / ".ngpowers" / "template-packs" / "de-ph"
        de_dir.mkdir(parents=True, exist_ok=True)
        (de_dir / "pack.yml").write_text(
            yaml.safe_dump(
                {
                    "language": "de",
                    "extends": "en",
                    "validation": {
                        "purpose": {
                            "replace_keywords": True,
                            "required_keywords": {"Ziele": ["1\\.\\s*ziele"]},
                            "forbidden_placeholders": ["\\[Platzhalter\\]"],
                        }
                    },
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        _set_project_lang(self.project, "de", pack="de-ph")
        bad_de = art_dir / "purpose.md"
        bad_de.write_text("# Demo\n\n## 1. Ziele\n" + ("Detail " * 20) + "[Platzhalter]\n", encoding="utf-8")
        res_de = validate_purpose.validate_purpose(str(bad_de), str(self.project))
        self.assertFalse(res_de["passed"])

        # 2. Remaining RU branches of Python generators + diagnose real anomaly & print_human_report
        _set_project_lang(self.project, "ru")
        fsm_ru = task_lifecycle.TaskLifecycleFSM(str(self.project))
        fsm_ru.record_adr("NGP-22", "Кэш", "Медленная БД", "Redis", "Быстрее чтение")
        self.assertIn("### 1. Контекст", Path(fsm_ru._get_decisions_path("NGP-22")).read_text(encoding="utf-8"))

        merged_ru, _ = sync_delta_spec.DeltaSpecSyncer().apply_scenarios_to_content(
            "# Спека\n",
            [
                sync_delta_spec.Scenario(
                    scenario_id="SCN-RU-1",
                    spec_id="SPEC-RU",
                    title="Тест",
                    spec_file="service_spec.md",
                    test_type="Unit",
                    status="ADDED",
                    revision="1.0.0",
                    steps=["Дано x"],
                )
            ],
            lang="ru",
        )
        self.assertIn("Сценарии поведения системы", merged_ru)

        md_trace_ru = traceability_engine.generate_markdown_report(
            traceability_engine.MatrixReport(
                summary={"passed": True, "coverage_percentage": 100.0, "total_scenarios": 0, "covered": 0, "uncovered": 0, "drift_warning": 0},
                items=[],
                orphan_tests=[],
            ),
            lang="ru",
        )
        self.assertIn("Матрица покрытия сценариев", md_trace_ru)

        db_path = self.project / ".ngpowers" / "state.db"
        db = state_db.StateDB(str(db_path))
        db.init_task("NGP-22", "feat/NGP-22", artifact_dir="docs/active/NGP-22")
        rep_ru = self.project / ".ngpowers" / "reports" / "feat_ru.html"
        db.export_feature_html_report("NGP-22", str(rep_ru))
        self.assertIn("Сведения о задаче", rep_ru.read_text(encoding="utf-8"))

        bl_ru = backlog_engine.add_backlog_item(
            title="Быстрый поиск",
            hypothesis="Кэш ускорит поиск",
            service_id="core",
            project_root=str(self.project),
            db_path=str(db_path),
        )["item_id"]
        promo_ru = backlog_engine.promote_backlog_item(
            bl_ru,
            allow_experiment=True,
            approver="Алиса",
            project_root=str(self.project),
            db_path=str(db_path),
        )
        self.assertIn(
            "Бизнес-цели и концепт",
            (self.project / promo_ru["artifact_dir"] / "purpose.md").read_text(encoding="utf-8"),
        )
        exp_ru = backlog_engine.export_product_markdown(project_root=str(self.project), db_path=str(db_path))
        self.assertIn("Продуктовый бэклог", (self.project / exp_ru["backlog_file"]).read_text(encoding="utf-8"))
        db.close()

        # Real orphan worktree anomaly in both EN and RU + print_human_report
        orphan = self.project / ".ngpowers" / "workspaces" / "orphan-branch"
        orphan.mkdir(parents=True, exist_ok=True)
        for lang_code, expected_marker in (("en", "missing from state.db"), ("ru", "отсутствует в state.db")):
            _set_project_lang(self.project, lang_code)
            diag = diagnose_sdlc.SDLCDiagnosticEngine(project_root=str(self.project), db_path=str(db_path)).run_diagnostics()
            self.assertEqual(diag["language"], lang_code)
            self.assertTrue(diag["anomalies"])
            self.assertTrue(any(expected_marker in a["title"] for a in diag["anomalies"]), diag["anomalies"])
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                diagnose_sdlc.print_cli_report(diag)
            self.assertIn(expected_marker, buf.getvalue())

    def test_no_hardcoded_russian_directives_in_skills_and_rules(self):
        import re

        fw_root = Path(config.get_framework_root())
        pat = re.compile(r"\b(in russian|written in russian|на русском)\b", re.IGNORECASE)
        offenders = []
        candidates = (
            list((fw_root / "skills").glob("*/SKILL.md"))
            + [p for p in (fw_root / "skills").glob("*/references/*.md") if p.name != "slop-patterns-ru.md"]
            + [fw_root / "rules" / "ngpowers" / "RULES.md", fw_root / "rules" / "ngpowers.mdc"]
        )
        for p in candidates:
            txt = p.read_text(encoding="utf-8", errors="replace")
            for ln, line in enumerate(txt.splitlines(), 1):
                if pat.search(line):
                    offenders.append(f"{p.relative_to(fw_root)}:{ln}: {line.strip()}")
        self.assertEqual(offenders, [], f"Hardcoded Russian directives found:\n" + "\n".join(offenders))

    def test_cli_human_output_fork_force_and_materialize_copies(self):
        import contextlib
        import io

        def _run_cli(argv):
            out_buf = io.StringIO()
            err_buf = io.StringIO()
            with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                code = templates_cli.main(argv)
            return code, out_buf.getvalue(), err_buf.getvalue()

        # 1. Human-readable list / show / fork / duplicate error / --force / use error
        code, out, _ = _run_cli(["list", "--dir", str(self.project)])
        self.assertEqual(code, 0)
        self.assertIn("Active template pack:", out)

        code, out, _ = _run_cli(["show", "en", "--dir", str(self.project)])
        self.assertEqual(code, 0)
        self.assertIn("Chain", out)

        code, out, _ = _run_cli(["show", "missing-pack", "--dir", str(self.project)])
        self.assertEqual(code, 1)

        code, out, _ = _run_cli(["fork", "en", "dup-pack", "--scope", "project", "--dir", str(self.project)])
        self.assertEqual(code, 0)
        self.assertIn("Forked 'en' -> 'dup-pack'", out)

        code, _, err = _run_cli(["fork", "en", "dup-pack", "--scope", "project", "--dir", str(self.project)])
        self.assertEqual(code, 1)
        self.assertIn("already exists", err)

        code, out, _ = _run_cli(["fork", "ru", "dup-pack", "--scope", "project", "--force", "--dir", str(self.project)])
        self.assertEqual(code, 0)
        self.assertIn("Forked 'ru' -> 'dup-pack'", out)

        code, _, err = _run_cli(["use", "missing-pack", "--dir", str(self.project)])
        self.assertEqual(code, 1)
        self.assertIn("Unknown template pack", err)

        # Invalid scope rejected
        with self.assertRaises(ValueError):
            template_packs.fork_template_pack("en", "bad-scope", scope="invalid", project_root=str(self.project))

        # 2. Malformed validation block schema & invalid regex in forbidden_placeholders
        cases = [
            ("bad-kind", {"purpose": "not-a-dict"}, "must be a mapping"),
            ("bad-reqkw", {"purpose": {"required_keywords": ["not-a-dict"]}}, "required_keywords must be a mapping"),
            ("bad-replace-kw", {"purpose": {"replace_keywords": True, "required_keywords": ["not-a-dict"]}}, "required_keywords must be a mapping"),
            ("bad-top-val", "not-a-dict", "validation must be a mapping"),
            ("bad-fp-type", {"purpose": {"forbidden_placeholders": "not-a-list"}}, "forbidden_placeholders must be a list"),
            ("bad-fp-rx", {"purpose": {"forbidden_placeholders": ["[unclosed"]}}, "Invalid regex"),
        ]
        for pname, val_block, expected in cases:
            pdir = self.project / ".ngpowers" / "template-packs" / pname
            pdir.mkdir(parents=True, exist_ok=True)
            (pdir / "pack.yml").write_text(
                yaml.safe_dump({"language": "en", "extends": "en", "validation": val_block}, sort_keys=False),
                encoding="utf-8",
            )
            (pdir / "purpose.md").write_text("# Test\n", encoding="utf-8")
            res = template_packs.validate_template_pack(pname, project_root=str(self.project))
            self.assertFalse(res["passed"])
            self.assertTrue(any(expected in iss for iss in res["issues"]), f"{pname}: {res}")

        # Child pack inheriting broken regex from parent must fail validation
        child_dir = self.project / ".ngpowers" / "template-packs" / "child-inherits-bad"
        child_dir.mkdir(parents=True, exist_ok=True)
        (child_dir / "pack.yml").write_text(
            yaml.safe_dump({"language": "en", "extends": "bad-fp-rx"}, sort_keys=False),
            encoding="utf-8",
        )
        (child_dir / "purpose.md").write_text("# Test\n", encoding="utf-8")
        child_res = template_packs.validate_template_pack("child-inherits-bad", project_root=str(self.project))
        self.assertFalse(child_res["passed"])
        self.assertTrue(
            any("bad-fp-rx" in iss and "Invalid regex" in iss for iss in child_res["issues"]),
            f"child-inherits-bad: {child_res}",
        )

        # Human-readable validate output (warning + failure)
        _set_project_lang(self.project, "ru", pack="en")
        code, out, _ = _run_cli(["validate", "--dir", str(self.project)])
        self.assertEqual(code, 1)
        self.assertIn("[FAIL]", out)
        self.assertIn("[WARN]", out)

        code, out, _ = _run_cli(["validate", "en", "--dir", str(self.project)])
        self.assertEqual(code, 0)
        self.assertIn("[OK] en", out)
        self.assertIn("[WARN]", out)

        # 3. materialize_copies=True (ephemeral uvx copy mode) + clean uninstall
        copy_dst = self.project / "ephemeral_tpl"
        sync_res = template_packs.sync_templates_dir(
            str(copy_dst),
            "ru",
            project_root=str(self.project),
            framework_root=config.get_framework_root(),
            materialize_copies=True,
        )
        self.assertEqual(sync_res["mode"], "pack_copy")
        self.assertFalse(config.is_junction_or_symlink(str(copy_dst / "security")))
        self.assertTrue((copy_dst / "security" / "go.md").is_file())
        self.assertIn("Бизнес-цели и концепт", (copy_dst / "purpose.md").read_text(encoding="utf-8"))
        self.assertTrue(template_packs.remove_managed_templates_dir(str(copy_dst)))
        self.assertFalse(copy_dst.exists())


if __name__ == "__main__":
    unittest.main()

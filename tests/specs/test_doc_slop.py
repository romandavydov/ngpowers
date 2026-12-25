import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from ngpowers.specs import check_doc_slop
import ngpowers.mcp.server as mcp_server
import ngpowers.cli.main as ngpowers_cli
from ngpowers.skills_tools import quick_validate
from ngpowers.specs import validate_plan
from ngpowers.specs import validate_prd
from ngpowers.specs import validate_purpose
from ngpowers.specs import validate_verify
from ngpowers.core.state_db import StateDB


class TestDocSlopAndCraft(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ngp_doc_slop_")
        self.addCleanup(self.tmp.cleanup)

    def _write(self, rel_path: str, content: str) -> Path:
        p = Path(self.tmp.name) / rel_path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return p

    def test_russian_slop_detection(self):
        sloppy_ru = (
            "# 🎯 Цели и концепт\n\n"
            "В современном мире важно отметить, что данный функционал позволяет пользователям "
            "осуществлять бесшовную интеграцию и играет ключевую роль. Это не просто сервис, "
            "а целый прорывной подход, который работает быстро и имеет высокую производительность.\n\n"
            "- **Пункт 1:** описание.\n"
            "- **Пункт 2:** описание.\n"
            "- **Пункт 3:** описание.\n"
            "- **Пункт 4:** описание.\n"
            "- **Пункт 5:** описание.\n"
            "- **Пункт 6:** описание.\n"
            "- **Пункт 7:** описание.\n\n"
            "Таким образом, данное решение является свидетельством успешной реализации.\n"
        )
        p = self._write("purpose.md", sloppy_ru)
        res = check_doc_slop.check_doc_slop(str(p))
        self.assertEqual(res["language"], "ru")
        self.assertEqual(res["profile"], "purpose")
        self.assertGreater(res["slop_score"], 30)
        cats = set(res["summary_by_category"].keys())
        self.assertTrue({"ru_calque", "ru_bureaucracy", "binary_contrast", "weasel_words", "structural_slop"}.issubset(cats))
        self.assertTrue(any(f["line"] == 1 and f["category"] == "structural_slop" for f in res["findings"]))

    def test_english_slop_detection(self):
        sloppy_en = (
            "# Project Overview\n\n"
            "In today's fast-paced world, it's worth noting that this comprehensive solution "
            "empowers teams to delve into a vibrant landscape. It's not just a tool, it's a "
            "game-changer that leverages seamless workflows and plays a crucial role.\n\n"
            "In conclusion, hope this helps.\n"
        )
        p = self._write("README.md", sloppy_en)
        res = check_doc_slop.check_doc_slop(str(p))
        self.assertEqual(res["language"], "en")
        self.assertEqual(res["profile"], "readme")
        self.assertGreater(res["slop_score"], 30)
        cats = set(res["summary_by_category"].keys())
        self.assertIn("en_buzzword", cats)
        self.assertIn("en_filler", cats)
        self.assertIn("binary_contrast", cats)

    def test_clean_ru_and_en_docs_pass(self):
        clean_ru = (
            "# Итоговый отчёт верификации: TASK-101\n\n"
            "* **Задача:** `TASK-101`\n\n"
            "## 1. Сводка изменений\n\n"
            "Добавлен ограничитель запросов в `internal/middleware/ratelimit.go` (100 req/min на IP). "
            "Задержка p95 эндпоинта `/api/v1/orders` остаётся ниже 45 мс при 500 RPS.\n\n"
            "## 2. Результаты проверок\n\n"
            "| Проверка | Команда | Результат |\n"
            "| :--- | :--- | :--- |\n"
            "| Юнит-тесты | `go test -race ./...` | PASSED (18 тестов, покрытие 88%) |\n"
        )
        p_ru = self._write("walkthrough.md", clean_ru)
        res_ru = check_doc_slop.check_doc_slop(str(p_ru))
        self.assertLessEqual(res_ru["slop_score"], 15, f"Unexpected slop in clean RU doc: {res_ru}")
        self.assertEqual(res_ru["grade"], "clean")

        clean_en = (
            "---\nname: sample-skill\ndescription: Validate HTTP contracts.\n---\n\n"
            "# Sample Skill\n\n"
            "Run contract checks against local OpenAPI specs before opening a PR.\n\n"
            "## Procedure\n\n"
            "1. Execute `ngpowers validate-api --diff`.\n"
            "2. Fix schema mismatches in `api/openapi.yaml`.\n"
            "3. Stop and report if the file is missing.\n"
        )
        p_en = self._write("SKILL.md", clean_en)
        res_en = check_doc_slop.check_doc_slop(str(p_en))
        self.assertLessEqual(res_en["slop_score"], 15, f"Unexpected slop in clean EN doc: {res_en}")
        self.assertEqual(res_en["grade"], "clean")

    def test_protect_list_ignores_code_links_mermaid_and_delta_dashes(self):
        target = self._write("internal/orders/handler.go", "package orders\n")
        protected_doc = (
            "---\n"
            "title: delve into seamless tapestry\n"
            "---\n\n"
            "# Technical Design (PRD): TASK-200\n\n"
            "### 1.1. Delta Specs\n"
            f"- **[ADDED]** `[handler.go](file:///{target.as_posix()})` — order creation handler\n"
            f"- **[MODIFIED]** `[handler2.go](file:///{target.as_posix()})` — route update\n"
            f"- **[REMOVED]** `[old.go](file:///{target.as_posix()})` — remove legacy handler\n"
            f"- **[MODIFIED]** `[routes.go](file:///{target.as_posix()})` — endpoint registration\n\n"
            "```python\n"
            "# delve tapestry seamless pivotal In today's fast-paced world\n"
            "def стоит_отметить():\n"
            "    return 'осуществляется реализация'\n"
            "```\n\n"
            "```mermaid\n"
            "flowchart LR\n"
            "    A[Delve] -->|seamless| B[Tapestry]\n"
            "```\n\n"
            "Use identifier `delve_tapestry_seamless` and command `ngpowers validate-prd`.\n"
            "Service throughput — 1200 RPS at p95 <= 80 ms.\n"
        )
        p = self._write("prd.md", protected_doc)
        res = check_doc_slop.check_doc_slop(str(p))
        self.assertEqual(res["slop_score"], 0, f"Protected spans triggered false positives: {res}")
        self.assertEqual(res["findings_count"], 0)

    def _build_valid_artifacts(self, proj: Path, extra_slop: str = "") -> tuple:
        ng_dir = proj / ".ngpowers"
        ng_dir.mkdir(parents=True, exist_ok=True)
        src_file = proj / "internal" / "app.go"
        src_file.parent.mkdir(parents=True, exist_ok=True)
        src_file.write_text("package internal\n", encoding="utf-8")

        art_dir = proj / "docs" / "active" / "TASK-77_demo"
        art_dir.mkdir(parents=True, exist_ok=True)

        purpose_text = (
            "# Purpose: TASK-77 — Rate Limiting\n\n"
            "* **Accountable Human:** Alice Smith\n\n"
            "## 1. Goals (Why & For Whom)\n"
            "* **Problem:** Brute force on `/api/v1/login` overloads the database.\n"
            "* **Business Value:** Reduce DB load by 40%.\n\n"
            "### 1.1. Out-of-Scope\n"
            "* Do not change the `users` table schema.\n\n"
            "## 2. User Stories\n"
            "* As an operator, I want to block more than 10 login attempts per minute.\n\n"
            "## 3. UX & Non-Functional Requirements\n"
            "* Performance: check latency < 5 ms.\n\n"
            "## 4. Success Metrics & Analytics\n"
            "* KPI: 429 block ratio and latency p95 <= 50 ms.\n\n"
            "## 5. Business Acceptance Criteria / Definition of Done\n"
            "* Given 10 requests from one IP, When the 11th arrives, Then return 429.\n"
            f"{extra_slop}"
        )
        prd_text = (
            "# Technical Design (PRD): TASK-77\n\n"
            "* **Accountable Human:** Alice Smith\n\n"
            "## 1. Specifications & Requirements\n"
            "### 1.1. Delta Specs\n"
            f"- **[MODIFIED]** `[app.go](file:///{src_file.as_posix()})` — rate limit middleware.\n\n"
            "## 2. System Architecture & Topology\n"
            "```mermaid\nflowchart LR\n  Client --> API --> Store\n```\n\n"
            "## 3. API Contracts & Schemas\n"
            "* REST API: `POST /api/v1/login` returns `429 Too Many Requests`.\n\n"
            "## 4. Database Schema & Indexes\n"
            "* Database schema: uses a Redis TTL key, no SQL migrations.\n\n"
            "## 5. State Machine (FSM)\n"
            "* States: `ALLOWED` -> `THROTTLED`.\n\n"
            "## 6. Security & Threat Model\n"
            "* Auth and rate limiting by IP + X-Forwarded-For.\n\n"
            "## 7. QA Testing Invariants\n"
            "* 11th request within 60 seconds receives status 429.\n"
            f"{extra_slop}"
        )
        task_text = (
            "# Task Checklist: TASK-77\n\n"
            "## Implementation Preparation\n"
            "* **Affected Services/Paths:** `internal/app.go`\n"
            "* **Rollback Strategy:** revert the branch commit.\n\n"
            "## SDLC Phase Gates\n"
            "- `[x]` Phase 0: purpose.md ready\n"
            "- `[x]` Phase 1: prd.md ready\n"
            "- `[x]` Phase 2: plan ready\n"
            "- `[x]` Phase 3: update `internal/app.go`\n"
            "- `[x]` Phase 4: run tests and produce `walkthrough.md`\n"
            f"{extra_slop}"
        )
        walkthrough_text = (
            "# Verification Walkthrough: TASK-77\n\n"
            "Updated `internal/app.go`: added token-bucket limiter (10 req/min per IP).\n"
            "Tests `go test ./...` passed (86% coverage); 11th request returns HTTP 429 at p95 <= 50 ms.\n"
            f"{extra_slop}"
        )

        p_file = art_dir / "purpose.md"
        prd_file = art_dir / "prd.md"
        t_file = art_dir / "task.md"
        w_file = art_dir / "walkthrough.md"
        p_file.write_text(purpose_text, encoding="utf-8")
        prd_file.write_text(prd_text, encoding="utf-8")
        t_file.write_text(task_text, encoding="utf-8")
        w_file.write_text(walkthrough_text, encoding="utf-8")

        db_path = str(ng_dir / "state.db")
        db = StateDB(db_path)
        db.init_task("TASK-77", "feat/TASK-77", artifact_dir="docs/active/TASK-77_demo")
        return p_file, prd_file, t_file, w_file, db_path

    def test_validator_integration_advisory_and_strict_modes(self):
        slop_tail = (
            "\nIn today's fast-paced world, it's worth noting that this comprehensive solution "
            "empowers teams to delve into a vibrant landscape. "
            "It's not just a change, it's a game-changer that leverages seamless workflows "
            "and plays a crucial role. In conclusion, hope this helps.\n"
        )
        proj = Path(self.tmp.name) / "proj_val"
        p_file, prd_file, t_file, w_file, db_path = self._build_valid_artifacts(proj, extra_slop=slop_tail)

        # 1. Default advisory mode: passes with warnings and slop_score > 25
        cfg_path = proj / ".ngpowers" / "config.yml"
        cfg_path.write_text("version: '2.0'\ndocumentation:\n  anti_slop:\n    mode: advisory\n    max_score: 25\n", encoding="utf-8")

        r_pur = validate_purpose.validate_purpose(str(p_file), project_root=str(proj))
        self.assertTrue(r_pur["passed"])
        self.assertGreater(r_pur["slop_score"], 25)
        self.assertTrue(r_pur.get("warnings"))

        r_prd = validate_prd.validate_prd(str(prd_file), str(proj))
        self.assertTrue(r_prd["passed"])
        self.assertGreater(r_prd["slop_score"], 25)
        self.assertTrue(r_prd.get("warnings"))

        r_plan = validate_plan.validate_plan(str(t_file), project_root=str(proj))
        self.assertTrue(r_plan["passed"])
        self.assertGreater(r_plan["slop_score"], 25)
        self.assertTrue(r_plan.get("warnings"))

        r_ver = validate_verify.validate_verify("TASK-77", str(proj), db_path)
        self.assertTrue(r_ver["passed"])
        self.assertGreater(r_ver["slop_score"], 25)
        self.assertTrue(r_ver.get("warnings"))

        # 2. Strict mode: blocks all 4 validators
        cfg_path.write_text("version: '2.0'\ndocumentation:\n  anti_slop:\n    mode: strict\n    max_score: 25\n", encoding="utf-8")
        self.assertFalse(validate_purpose.validate_purpose(str(p_file), project_root=str(proj))["passed"])
        self.assertFalse(validate_prd.validate_prd(str(prd_file), str(proj))["passed"])
        self.assertFalse(validate_plan.validate_plan(str(t_file), project_root=str(proj))["passed"])
        self.assertFalse(validate_verify.validate_verify("TASK-77", str(proj), db_path)["passed"])

        # 3. Off mode: passes with no slop warnings
        cfg_path.write_text("version: '2.0'\ndocumentation:\n  anti_slop:\n    mode: off\n    max_score: 25\n", encoding="utf-8")
        r_off = validate_purpose.validate_purpose(str(p_file), project_root=str(proj))
        self.assertTrue(r_off["passed"])
        self.assertEqual(r_off.get("slop_mode"), "off")
        self.assertFalse(r_off.get("warnings"))

    def test_mcp_spec_check_slop_action_and_cli_alias(self):
        self.assertEqual(ngpowers_cli.COMMAND_ALIASES.get("check-doc-slop"), "ngpowers.specs.check_doc_slop")
        self.assertEqual(ngpowers_cli.COMMAND_ALIASES.get("deslop"), "ngpowers.specs.check_doc_slop")

        sample = self._write("README.md", "# Clean Readme\n\nRun `ngpowers doctor` to check setup.\n")
        raw_out = mcp_server.ngpowers_cli("check-doc-slop", ["--file", str(sample), "--json"])
        parsed = json.loads(raw_out)
        self.assertTrue(parsed["passed"])
        self.assertIn("slop_score", parsed)
        self.assertEqual(parsed["grade"], "clean")

    def test_skill_strict_validation_and_templates_clean(self):
        ok, msg = quick_validate.validate_skill(str(ROOT / "skills" / "ngpowers-doc-craft"), strict=True)
        self.assertTrue(ok, msg)

        wt_template = ROOT / "templates" / "walkthrough.md"
        self.assertTrue(wt_template.is_file(), "templates/walkthrough.md must exist")
        res = check_doc_slop.check_doc_slop(str(wt_template))
        self.assertEqual(res["grade"], "clean", f"templates/walkthrough.md not clean: {res}")

    def test_artifact_size_budget_advisory_strict_and_off(self):
        proj = Path(self.tmp.name) / "proj_budget"
        p_file, prd_file, t_file, w_file, db_path = self._build_valid_artifacts(proj)
        cfg_path = proj / ".ngpowers" / "config.yml"

        # 1. Advisory mode with tiny budget: warns but passes
        cfg_path.write_text(
            "version: '2.0'\ndocumentation:\n  anti_slop:\n    mode: off\n"
            "  size_budgets:\n    mode: advisory\n    purpose_max_bytes: 200\n    prd_max_bytes: 200\n    task_max_bytes: 200\n    walkthrough_max_bytes: 200\n",
            encoding="utf-8",
        )
        r_pur = validate_purpose.validate_purpose(str(p_file), project_root=str(proj))
        self.assertTrue(r_pur["passed"])
        self.assertTrue(r_pur["doc_budget_exceeded"])
        self.assertTrue(any("size budget" in w.lower() for w in r_pur.get("warnings", [])))

        # 2. Strict mode with tiny budget: blocks oversized docs
        cfg_path.write_text(
            "version: '2.0'\ndocumentation:\n  anti_slop:\n    mode: off\n"
            "  size_budgets:\n    mode: strict\n    purpose_max_bytes: 200\n    prd_max_bytes: 200\n    task_max_bytes: 200\n    walkthrough_max_bytes: 200\n",
            encoding="utf-8",
        )
        self.assertFalse(validate_purpose.validate_purpose(str(p_file), project_root=str(proj))["passed"])
        self.assertFalse(validate_prd.validate_prd(str(prd_file), str(proj))["passed"])
        self.assertFalse(validate_plan.validate_plan(str(t_file), project_root=str(proj))["passed"])
        self.assertFalse(validate_verify.validate_verify("TASK-77", str(proj), db_path)["passed"])

        # 3. Off mode: passes with no budget warnings
        cfg_path.write_text(
            "version: '2.0'\ndocumentation:\n  anti_slop:\n    mode: off\n"
            "  size_budgets:\n    mode: off\n    purpose_max_bytes: 200\n",
            encoding="utf-8",
        )
        r_off = validate_purpose.validate_purpose(str(p_file), project_root=str(proj))
        self.assertTrue(r_off["passed"])
        self.assertFalse(r_off["doc_budget_exceeded"])
        self.assertEqual(r_off["doc_budget_mode"], "off")

    def test_epic_and_subtask_spec_profiles_and_budgets(self):
        self.assertEqual(check_doc_slop.detect_profile("docs/epics/NGP-1_demo/epic_decomposition.md"), "epic")
        self.assertEqual(check_doc_slop.detect_profile("templates/subtask_spec.md"), "subtask_spec")
        self.assertEqual(check_doc_slop.detect_profile("docs/epics/NGP-1_demo/tasks/NGP-2_api.md"), "subtask_spec")
        self.assertEqual(check_doc_slop.detect_profile("epics/NGP-1_demo/tasks/NGP-2_api.md"), "subtask_spec")

        proj = Path(self.tmp.name) / "proj_epic_budget"
        cfg_dir = proj / ".ngpowers"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        (cfg_dir / "config.yml").write_text(
            "version: '2.0'\ndocumentation:\n  size_budgets:\n    mode: strict\n",
            encoding="utf-8",
        )
        # 15 KB exceeds subtask_spec_max_bytes (12288) but stays within epic_max_bytes (24576)
        payload = "# Spec\n" + ("x" * 15000)
        epic_f = self._write("proj_epic_budget/docs/epics/NGP-1_demo/epic_decomposition.md", payload)
        sub_f = self._write("proj_epic_budget/docs/epics/NGP-1_demo/tasks/NGP-2_api.md", payload)

        meta_e, warn_e, err_e = check_doc_slop.evaluate_doc_size_budget(str(epic_f), "epic", project_root=str(proj))
        self.assertEqual(meta_e["doc_budget_bytes"], 24576)
        self.assertFalse(meta_e["doc_budget_exceeded"])
        self.assertEqual((warn_e, err_e), ([], []))

        meta_s, _warn_s, err_s = check_doc_slop.evaluate_doc_size_budget(str(sub_f), "subtask_spec", project_root=str(proj))
        self.assertEqual(meta_s["doc_budget_bytes"], 12288)
        self.assertTrue(meta_s["doc_budget_exceeded"])
        self.assertTrue(err_s)

        # Direct check_doc_slop() enforces/surfaces size budgets in strict and advisory modes
        res_epic = check_doc_slop.check_doc_slop(str(epic_f), project_root=str(proj))
        self.assertTrue(res_epic["passed"])
        self.assertFalse(res_epic["doc_budget_exceeded"])

        res_sub_strict = check_doc_slop.check_doc_slop(str(sub_f), project_root=str(proj))
        self.assertFalse(res_sub_strict["passed"])
        self.assertEqual(res_sub_strict["status"], "blocked")
        self.assertTrue(res_sub_strict["doc_budget_exceeded"])
        self.assertTrue(any("size budget" in w.lower() for w in res_sub_strict["warnings"]))

        (cfg_dir / "config.yml").write_text(
            "version: '2.0'\ndocumentation:\n  size_budgets:\n    mode: advisory\n",
            encoding="utf-8",
        )
        res_sub_adv = check_doc_slop.check_doc_slop(str(sub_f), project_root=str(proj))
        self.assertTrue(res_sub_adv["passed"])
        self.assertTrue(res_sub_adv["doc_budget_exceeded"])
        self.assertTrue(any("size budget" in w.lower() for w in res_sub_adv["warnings"]))

    def test_fact_lock_passes_on_fact_preserving_rewrite(self):
        from ngpowers.specs import doc_fact_lock

        before = self._write(
            "before.md",
            (
                "# Service Update\n\n"
                "In today's fast-paced world, this service handles 500 RPS at p95 <= 120 ms as of 2026-12-23 14:12 UTC.\n"
                "- [MODIFIED] [handler.go](file:///src/handler.go) — [SCN-SEC-01] check\n"
                "Requests MUST NOT bypass auth.\n\n"
                "```go\nreturn 429\n```\n"
            ),
        )
        after = self._write(
            "after.md",
            (
                "# Service Update\n\n"
                "Handles 500 RPS at p95 <= 120 ms (measured 2026-12-23 14:12 UTC).\n"
                "- [MODIFIED] [handler.go](file:///src/handler.go) — [SCN-SEC-01] rate limit check\n"
                "Requests MUST NOT bypass auth.\n\n"
                "```go\nreturn 429\n```\n"
            ),
        )
        rep = doc_fact_lock.check_fact_lock(str(before), str(after))
        self.assertTrue(rep["passed"], f"Unexpected fact-lock failure: {rep}")
        self.assertEqual(rep["dropped"], {})
        self.assertFalse(rep["fenced_blocks_changed"])
        self.assertEqual(rep["unicode_issues"], [])

    def test_fact_lock_blocks_dropped_facts_and_unicode_homoglyphs(self):
        from ngpowers.specs import doc_fact_lock

        before = self._write(
            "fl_before.md",
            (
                "Latency <= 120 ms on 2026-12-23.\n"
                "See [spec](file:///docs/spec.md) and [SCN-SEC-01].\n"
                "Requests MUST verify tokens.\n"
                "```python\nx = 1\n```\n"
            ),
        )
        after_bad = self._write(
            "fl_after_bad.md",
            (
                "Latency is fast on 2026-12-23.\n"
                "See spec.\n"
                "Requests should verify tokens.\n"
                "```python\nx = 2\n```\n"
                "Check \u200bаpi endpoint.\n"
            ),
        )
        rep = doc_fact_lock.check_fact_lock(str(before), str(after_bad))
        self.assertFalse(rep["passed"])
        self.assertEqual(rep["status"], "failed")
        self.assertIn("numbers", rep["dropped"])
        self.assertIn("links", rep["dropped"])
        self.assertIn("scn_ids", rep["dropped"])
        self.assertIn("rfc2119_keywords", rep["dropped"])
        self.assertTrue(rep["fenced_blocks_changed"])
        kinds = {u["kind"] for u in rep["unicode_issues"]}
        self.assertIn("hidden_unicode", kinds)
        self.assertIn("mixed_script_homoglyph", kinds)

    def test_fact_lock_cli_fail_closed_on_missing_file(self):
        import subprocess

        valid = self._write("fl_ok.md", "Keeps 99.9% SLA on 2026-12-23.\n")
        missing = str(Path(self.tmp.name) / "does_not_exist.md")
        binary = self._write("fl_bin.md", "data")
        binary.write_bytes(b"hello\x00world")

        r_miss = subprocess.run(
            [sys.executable, "-m", "ngpowers", "check-doc-slop", "--fact-lock", str(valid), missing, "--json"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertNotEqual(r_miss.returncode, 0)
        self.assertEqual(json.loads(r_miss.stdout)["status"], "error")

        r_bin = subprocess.run(
            [sys.executable, "-m", "ngpowers", "check-doc-slop", "--fact-lock", str(valid), str(binary), "--json"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertNotEqual(r_bin.returncode, 0)
        self.assertEqual(json.loads(r_bin.stdout)["status"], "error")

        r_ok = subprocess.run(
            [sys.executable, "-m", "ngpowers", "check-doc-slop", "--fact-lock", str(valid), str(valid), "--json"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(r_ok.returncode, 0, r_ok.stdout + r_ok.stderr)
        self.assertTrue(json.loads(r_ok.stdout)["passed"])

    def test_doc_craft_skill_dir_passes_strict_slop_check(self):
        skill_dir = ROOT / "skills" / "ngpowers-doc-craft"
        md_files = sorted(skill_dir.rglob("*.md"))
        self.assertEqual(len(md_files), 5)
        for md_file in md_files:
            res = check_doc_slop.check_doc_slop(str(md_file), mode="strict")
            self.assertTrue(res["passed"], f"{md_file} failed strict check: {res}")
            self.assertEqual(res["slop_score"], 0, f"{md_file} unexpected slop: {res}")
            self.assertEqual(res["grade"], "clean", f"{md_file} not clean: {res}")

    def test_detect_profile_adr_avoids_substring_false_positives(self):
        self.assertEqual(check_doc_slop.detect_profile("micro_adr.md"), "adr")
        self.assertEqual(check_doc_slop.detect_profile("docs/adr/001-cache.md"), "adr")
        self.assertEqual(check_doc_slop.detect_profile("adr/002-queue.md"), "adr")
        self.assertEqual(check_doc_slop.detect_profile("adr-001.md"), "adr")
        self.assertEqual(check_doc_slop.detect_profile("001_adr.md"), "adr")
        self.assertEqual(check_doc_slop.detect_profile("docs/address.md"), "generic")
        self.assertEqual(check_doc_slop.detect_profile("quadrant.md"), "generic")

    def test_fact_lock_ignores_ordered_list_renumbering_but_locks_headings_and_metrics(self):
        from ngpowers.specs import doc_fact_lock

        before = self._write(
            "fl_list_before.md",
            (
                "## 1. Goals\n\n"
                "1. Keep latency under 120 ms.\n"
                "2. Cap retries at 3 attempts.\n"
                "3. Return HTTP 429 when throttled.\n"
            ),
        )
        after_renum = self._write(
            "fl_list_after_ok.md",
            (
                "## 1. Goals\n\n"
                "1. Keep latency under 120 ms and cap retries at 3 attempts.\n"
                "2. Return HTTP 429 when throttled.\n"
            ),
        )
        rep_ok = doc_fact_lock.check_fact_lock(str(before), str(after_renum))
        self.assertTrue(rep_ok["passed"], f"List renumbering should pass: {rep_ok}")

        after_bad_heading = self._write(
            "fl_list_after_bad.md",
            (
                "## Goals\n\n"
                "1. Keep latency under 120 ms and cap retries at 3 attempts.\n"
                "2. Return HTTP 429 when throttled.\n"
            ),
        )
        rep_bad = doc_fact_lock.check_fact_lock(str(before), str(after_bad_heading))
        self.assertFalse(rep_bad["passed"])
        self.assertIn("numbers", rep_bad["dropped"])

        after_bad_metric = self._write(
            "fl_list_after_bad_metric.md",
            (
                "## 1. Goals\n\n"
                "1. Keep latency low and cap retries at 3 attempts.\n"
                "2. Return HTTP 429 when throttled.\n"
            ),
        )
        rep_bad_m = doc_fact_lock.check_fact_lock(str(before), str(after_bad_metric))
        self.assertFalse(rep_bad_m["passed"])
        self.assertIn("120", rep_bad_m["dropped"]["numbers"])

    def test_check_doc_slop_facade_exports_patterns_and_scanners(self):
        self.assertTrue(isinstance(check_doc_slop.RU_CALQUE_PATTERNS, list))
        self.assertTrue(isinstance(check_doc_slop.CATEGORY_WEIGHTS, dict))
        self.assertTrue(callable(check_doc_slop.mask_protected_spans))
        self.assertTrue(callable(check_doc_slop.detect_language))

    def test_validate_purpose_blocks_extended_placeholders(self):
        proj = Path(self.tmp.name) / "proj_ph"
        p_file, _prd, _task, _wt, _db = self._build_valid_artifacts(proj)
        base_text = p_file.read_text(encoding="utf-8")

        for placeholder in (
            "[Имя / Роль]",
            "[Specify modules, functions, or APIs that agents must not refactor or change in this task]",
            "[Specify capabilities explicitly deferred outside this task]",
            "[Укажите модули, функции или API, которые ИИ-ассистенту категорически запрещено рефакторить или изменять в рамках данной задачи]",
            "[Что явно вынесено за рамки текущей задачи и не должно реализовываться]",
        ):
            p_file.write_text(f"{base_text}\n* Placeholder: {placeholder}\n", encoding="utf-8")
            res = validate_purpose.validate_purpose(str(p_file), project_root=str(proj))
            self.assertFalse(res["passed"], f"Expected placeholder to be rejected: {placeholder}")
            self.assertTrue(any("placeholder" in iss.lower() for iss in res.get("issues", [])))

    def test_all_phase_validators_surface_doc_gate_errors(self):
        from unittest.mock import patch

        proj = Path(self.tmp.name) / "proj_gate_err"
        p_file, prd_file, t_file, _w_file, db_path = self._build_valid_artifacts(proj)

        with patch("ngpowers.specs.check_doc_slop.evaluate_doc_slop", side_effect=RuntimeError("boom-slop")):
            results = {
                "purpose": validate_purpose.validate_purpose(str(p_file), project_root=str(proj)),
                "prd": validate_prd.validate_prd(str(prd_file), str(proj)),
                "plan": validate_plan.validate_plan(str(t_file), project_root=str(proj)),
                "verify": validate_verify.validate_verify("TASK-77", str(proj), db_path),
            }

        for name, res in results.items():
            self.assertTrue(res["passed"], f"{name} should pass when doc gate throws: {res}")
            self.assertEqual(res.get("doc_gates_error"), "boom-slop", f"{name} missing doc_gates_error: {res}")
            self.assertTrue(
                any("boom-slop" in w for w in res.get("warnings", [])),
                f"{name} missing warning: {res}",
            )

    def test_en_ru_placeholder_symmetry_and_walkthrough_clean(self):
        en_sample = self._write(
            "en_task.md",
            "# Task Checklist: [Feature ID / Feature Name]\n\n"
            "## Implementation Preparation\n"
            "* **Affected Services:** [Specify directories, e.g., services/api]\n"
            "* **Rollback Strategy:** [Brief rollback steps]\n",
        )
        ru_sample = self._write(
            "ru_task.md",
            "# Чек-лист задач: [Feature ID / Название фичи]\n\n"
            "## Подготовка к реализации\n"
            "* **Затронутые сервисы:** [Укажите каталоги, например, services/api]\n"
            "* **Стратегия отката:** [Кратко опишите откат]\n",
        )
        en_res = check_doc_slop.check_doc_slop(str(en_sample), profile="task")
        ru_res = check_doc_slop.check_doc_slop(str(ru_sample), profile="task")
        self.assertEqual(en_res["slop_score"], ru_res["slop_score"])
        self.assertEqual(en_res["findings_count"], 3)
        self.assertEqual(ru_res["findings_count"], 3)
        self.assertIn("Fill in or remove", en_res["findings"][0]["suggestion"])

        wt_res = check_doc_slop.check_doc_slop(str(ROOT / "templates" / "walkthrough.md"))
        self.assertEqual(wt_res["slop_score"], 0, wt_res)
        self.assertEqual(wt_res["grade"], "clean")


if __name__ == "__main__":
    unittest.main()

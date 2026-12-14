import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "skills" / "ngpowers-doc-craft" / "scripts"))
sys.path.insert(0, str(ROOT / "skills" / "ngpowers-purpose" / "scripts"))
sys.path.insert(0, str(ROOT / "skills" / "ngpowers-prd-generator" / "scripts"))
sys.path.insert(0, str(ROOT / "skills" / "ngpowers-plan" / "scripts"))
sys.path.insert(0, str(ROOT / "skills" / "ngpowers-verify" / "scripts"))
sys.path.insert(0, str(ROOT / "skills" / "ngpowers-skill-creator" / "scripts"))

import check_doc_slop
import mcp_server
import ngpowers_cli
import quick_validate
import validate_plan
import validate_prd
import validate_purpose
import validate_verify
from state_db import StateDB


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
            "1. Execute `ngpowers validate-api-contract`.\n"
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
            "# Техническое проектирование (PRD): TASK-200\n\n"
            "### 1.1. Дельта-спецификация изменений (Delta Specs)\n"
            f"- **[ADDED]** `[handler.go](file:///{target.as_posix()})` — обработчик создания заказа\n"
            f"- **[MODIFIED]** `[handler2.go](file:///{target.as_posix()})` — обновление маршрута\n"
            f"- **[REMOVED]** `[old.go](file:///{target.as_posix()})` — удаление старого хэндлера\n"
            f"- **[MODIFIED]** `[routes.go](file:///{target.as_posix()})` — регистрация эндпоинта\n\n"
            "```python\n"
            "# delve tapestry seamless pivotal In today's fast-paced world\n"
            "def стоит_отметить():\n"
            "    return 'осуществляется реализация'\n"
            "```\n\n"
            "```mermaid\n"
            "flowchart LR\n"
            "    A[Delve] -->|seamless| B[Tapestry]\n"
            "```\n\n"
            "Используйте идентификатор `delve_tapestry_seamless` и команду `ngpowers validate-prd`.\n"
            "Пропускная способность сервиса — 1200 RPS при p95 <= 80 ms.\n"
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
            "# Бизнес-цели и концепт: TASK-77 — Ограничение запросов\n\n"
            "* **Ответственный владелец (Accountable Human):** Иванов И.И.\n\n"
            "## 1. Цели (Зачем и Для кого)\n"
            "* **Проблематика:** Брутфорс на `/api/v1/login` перегружает БД.\n"
            "* **Бизнес-ценность:** Снизить нагрузку на БД на 40%.\n\n"
            "### 1.1. Явные ограничения (Out-of-Scope)\n"
            "* Запрещено менять схему таблицы `users`.\n\n"
            "## 2. Пользовательские сценарии (User Stories)\n"
            "* Как оператор, я хочу блокировать более 10 попыток входа в минуту.\n\n"
            "## 3. Пользовательский опыт (UX) и нефункциональные требования\n"
            "* Производительность: задержка проверки < 5 мс.\n\n"
            "## 4. Метрики успеха и аналитика\n"
            "* KPI: доля блокировок 429 и latency p95 <= 50 мс.\n\n"
            "## 5. Критерии приёмки бизнесом (Business Acceptance Criteria / Definition of Done)\n"
            "* Дано 10 запросов с одного IP, Когда приходит 11-й, Тогда возвращается 429.\n"
            f"{extra_slop}"
        )
        prd_text = (
            "# Техническое проектирование (PRD): TASK-77\n\n"
            "* **Ответственный владелец (Accountable Human):** Иванов И.И.\n\n"
            "## 1. Спецификации и требования\n"
            "### 1.1. Дельта-спецификация изменений (Delta Specs)\n"
            f"- **[MODIFIED]** `[app.go](file:///{src_file.as_posix()})` — middleware rate limit.\n\n"
            "## 2. Архитектура системы и топология\n"
            "```mermaid\nflowchart LR\n  Client --> API --> Store\n```\n\n"
            "## 3. API-контракты и схемы\n"
            "* REST API: `POST /api/v1/login` возвращает `429 Too Many Requests`.\n\n"
            "## 4. Схема базы данных и индексы\n"
            "* Схема БД и индексы: используется Redis TTL-ключ, без SQL-миграций.\n\n"
            "## 5. Конечный автомат (FSM)\n"
            "* Состояния: `ALLOWED` -> `THROTTLED`.\n\n"
            "## 6. Безопасность и модель угроз\n"
            "* Аутентификация и rate limiting по IP + X-Forwarded-For.\n\n"
            "## 7. Инварианты тестирования (QA)\n"
            "* 11-й запрос за 60 секунд получает код 429.\n"
            f"{extra_slop}"
        )
        task_text = (
            "# Чек-лист задач: TASK-77\n\n"
            "## Подготовка к реализации\n"
            "* **Затронутые сервисы/папки:** `internal/app.go`\n"
            "* **Стратегия отката:** откатить коммит ветки.\n\n"
            "## Фазовые гейты SDLC\n"
            "- `[x]` Фаза 0: purpose.md готов\n"
            "- `[x]` Фаза 1: prd.md готов\n"
            "- `[x]` Фаза 2: план готов\n"
            "- `[x]` Фаза 3: обновить `internal/app.go`\n"
            "- `[x]` Фаза 4: прогнать тесты и сформировать `walkthrough.md`\n"
            f"{extra_slop}"
        )
        walkthrough_text = (
            "# Итоговый отчёт верификации: TASK-77\n\n"
            "Обновлён `internal/app.go`: добавлен token-bucket лимитер (10 req/min).\n"
            "Тесты `go test ./...` пройдены (покрытие 86%).\n"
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
            "\nВ современном мире важно отметить, что данный функционал позволяет "
            "осуществлять бесшовную интеграцию и играет ключевую роль. "
            "Это не просто доработка, а целый прорывной шаг. "
            "Стоит отметить, что в рамках данного решения обеспечивается функционирование "
            "и открываются новые горизонты. Таким образом, данное решение работает быстро.\n"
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
        self.assertEqual(ngpowers_cli.COMMAND_ALIASES.get("check-doc-slop"), "check_doc_slop.py")
        self.assertEqual(ngpowers_cli.COMMAND_ALIASES.get("deslop"), "check_doc_slop.py")

        sample = self._write("README.md", "# Clean Readme\n\nRun `ngpowers doctor` to check setup.\n")
        raw_out = mcp_server.ngpowers_spec(action="check_slop", params={"file_path": str(sample)})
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


if __name__ == "__main__":
    unittest.main()

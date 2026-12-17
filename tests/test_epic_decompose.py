#!/usr/bin/env python3
"""
Unit tests for Optional On-Demand Epic Subtask Activator (activate_subtask.py)
and its integration with Phase 0-2 validators (validate_purpose, validate_prd, validate_plan).
"""

import os
import shutil
import sys
import tempfile
import unittest

_fw_root = os.path.abspath(os.path.join(os.path.dirname(os.path.realpath(__file__)), ".."))
if _fw_root not in sys.path:
    sys.path.insert(0, _fw_root)
from ngpowers.core.config import bootstrap_framework_paths

bootstrap_framework_paths()

from ngpowers.sdlc.activate_subtask import activate_subtask_spec, find_epic_subtask_specs
from ngpowers.core.config import find_epic_subtask_spec_by_task_id
from ngpowers.sdlc import preflight_run
from ngpowers.core.state_db import StateDB, resolve_db_path
from ngpowers.specs.validate_coder import validate_coder
from ngpowers.specs.validate_delta_compliance import parse_declared_files_from_prd, validate_delta_compliance
from ngpowers.specs.validate_plan import validate_plan
from ngpowers.specs.validate_verify import validate_verify


SAMPLE_SUBTASK_W0 = """# 🎯 Спецификация подзадачи: TASK-500 — Foundation: DB Schema & API Contracts

## 📋 1. Паспорт и Бизнес-цель среза (PO & Team Lead Context)
* **Родительский Эпик:** `EPIC-50` ([epic_decomposition.md](file:///docs/epics/EPIC-50_orders/epic_decomposition.md))
* **Волна и Зависимости:** `Wave 0` | **Depends On:** `Нет` | **Режим:** `Sequential`
* **Стек и Тип задачи:** `Foundation` | **Оценка размера:** `S`
* **Бизнес-суть инкремента (Зачем этот PR):** Подготовка DDL-миграции таблицы заказов и OpenAPI контракта для разблокировки параллельной разработки бэкенда и фронтенда.

---

## 🔌 2. Технический дизайн, Контракты и Логика (SA + Back/Front Lens)

### 2.1. Контракты интерфейса (API / DB / Events / UI Props)
* **Входные данные:** Схема заказа `OrderCreateRequest` (user_id, items, idempotency_key).
* **Выходные данные:** `OrderResponse` со статусом `CREATED`.

---

## 🛑 3. Границы изменений и Изоляция ворктри (Delta Specs & Scope Guard)

### 🟢 3.1. IN-SCOPE: Разрешенные к созданию и изменению файлы (`Delta Specs`)
- **[ADDED]** `[db/migrations/001_orders.sql](file:///db/migrations/001_orders.sql)` — Таблица заказов и уникальный индекс идемпотентности
- **[MODIFIED]** `[internal/domain/order.go](file:///internal/domain/order.go)` — Доменная структура заказа и статусы FSM

### 🔴 3.2. OUT-OF-SCOPE: Жесткие ограничения и запреты
- ❌ **ЗАПРЕЩЕНО** реализовывать HTTP-хэндлеры из Wave 1 (`TASK-501`).
- ❌ **ЗАПРЕЩЕНО** менять фронтенд-компоненты (`TASK-502`).

---

## ✅ 4. Пошаговый чек-лист разработки и Верификация (Implementation & QA Plan)

### 4.1. План реализации (Phase 3 Coder Checklist)
- [ ] Написать DDL-миграцию таблицы заказов в `db/migrations/001_orders.sql`
- [ ] Обновить доменную модель и константы статусов в `internal/domain/order.go`
- [ ] Добавить unit-тесты валидации статусов в `internal/domain/order_test.go`

### 4.2. Сценарии приёмки (BDD QA Invariants — Given / When / Then)
* **[SCN-01] Валидация переходов FSM заказа:**
  - **Given:** Заказ находится в финальном статусе `COMPLETED`
  - **When:** Вызывается метод смены статуса на `FAILED`
  - **Then:** Возвращается доменная ошибка `ErrInvalidStateTransition`

### 4.3. Команды самопроверки и Стратегия отката
* **Стратегия отката (Rollback):** Откат миграции `001_orders.sql` (down) и git revert коммита.
"""


SAMPLE_SUBTASK_W1 = """# 🎯 Спецификация подзадачи: TASK-501 — Checkout Mutation API

## 📋 1. Паспорт и Бизнес-цель среза (PO & Team Lead Context)
* **Родительский Эпик:** `EPIC-50`
* **Волна и Зависимости:** `Wave 1` | **Depends On:** `TASK-500` | **Режим:** `Parallel Subagent`
* **Стек и Тип задачи:** `Backend Slice` | **Оценка размера:** `M`

## 🛑 3. Границы изменений и Изоляция ворктри (Delta Specs & Scope Guard)
### 🟢 3.1. IN-SCOPE: Разрешенные к созданию и изменению файлы (`Delta Specs`)
- **[ADDED]** `[internal/usecase/checkout.go](file:///internal/usecase/checkout.go)` — UseCase оформления заказа
"""


class TestEpicDecomposeActivation(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="ngp_test_decompose_")
        os.makedirs(os.path.join(self.temp_dir, ".ngpowers"), exist_ok=True)
        os.makedirs(os.path.join(self.temp_dir, "internal", "domain"), exist_ok=True)
        with open(os.path.join(self.temp_dir, "internal", "domain", "order.go"), "w", encoding="utf-8") as f:
            f.write("package domain\n\ntype Order struct { ID string }\n")

        self.epic_tasks_dir = os.path.join(self.temp_dir, "docs", "epics", "EPIC-50_orders", "tasks")
        os.makedirs(self.epic_tasks_dir, exist_ok=True)

        self.spec_w0 = os.path.join(self.epic_tasks_dir, "TASK-500_foundation.md")
        self.spec_w1 = os.path.join(self.epic_tasks_dir, "TASK-501_checkout_api.md")
        with open(self.spec_w0, "w", encoding="utf-8") as f:
            f.write(SAMPLE_SUBTASK_W0)
        with open(self.spec_w1, "w", encoding="utf-8") as f:
            f.write(SAMPLE_SUBTASK_W1)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_wave_and_task_filtering(self):
        w0_specs = find_epic_subtask_specs("EPIC-50", wave_filter="0", project_root=self.temp_dir)
        self.assertEqual(len(w0_specs), 1)
        self.assertTrue(w0_specs[0].endswith("TASK-500_foundation.md"))

        w1_specs = find_epic_subtask_specs("EPIC-50", wave_filter="1", project_root=self.temp_dir)
        self.assertEqual(len(w1_specs), 1)
        self.assertTrue(w1_specs[0].endswith("TASK-501_checkout_api.md"))

        t500_specs = find_epic_subtask_specs("EPIC-50", task_filter="TASK-500", project_root=self.temp_dir)
        self.assertEqual(len(t500_specs), 1)

    def test_on_demand_activation_passes_all_validators(self):
        active_dir = os.path.join(self.temp_dir, "docs", "active")
        self.assertFalse(os.path.exists(active_dir), "docs/active must not exist before opt-in activation")

        with open(os.path.join(self.temp_dir, ".ngpowers", "config.yml"), "w", encoding="utf-8") as f:
            f.write("version: '2.0'\nworktrees:\n  mandatory: false\n")

        # Pre-flight must accept canonical **[ADDED]** and checklist test creation without false missing_files
        pf = preflight_run.plan_single_task("TASK-500", project_root=self.temp_dir)
        self.assertEqual(pf["overall_preflight_status"], "ready", pf)
        self.assertEqual(pf["task"]["missing_files"], [])
        self.assertIn("db/migrations/001_orders.sql", pf["task"]["new_files"])
        self.assertIn("internal/domain/order.go", pf["task"]["referenced_files"])

        res = activate_subtask_spec(self.spec_w0, project_root=self.temp_dir)
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["task_id"], "TASK-500")
        self.assertEqual(res["track"], "epic_slice")
        self.assertEqual(res["source_spec"], "docs/epics/EPIC-50_orders/tasks/TASK-500_foundation.md")
        self.assertEqual(res["current_phase"], 2)

        art_dir = os.path.join(self.temp_dir, res["artifact_dir"])
        purpose_file = os.path.join(art_dir, "purpose.md")
        prd_file = os.path.join(art_dir, "prd.md")
        task_file = os.path.join(art_dir, "task.md")
        walkthrough_file = os.path.join(art_dir, "walkthrough.md")

        # Zero-duplication guarantee: only task.md is created
        self.assertFalse(os.path.exists(purpose_file), "epic_slice must not duplicate purpose.md")
        self.assertFalse(os.path.exists(prd_file), "epic_slice must not duplicate prd.md")
        self.assertTrue(os.path.isfile(task_file))

        # Validate Phase 2 (task.md) against source_spec
        v_plan = validate_plan(task_file)
        self.assertTrue(v_plan["passed"], f"task.md failed validation: {v_plan}")

        # Validate Delta Compliance parser compatibility against source_spec
        db_path = resolve_db_path(project_root=self.temp_dir)
        db = StateDB(db_path)
        self.assertEqual(db.get_task_track("TASK-500"), "epic_slice")
        declared = parse_declared_files_from_prd(self.spec_w0, project_root=self.temp_dir)
        self.assertIn("db/migrations/001_orders.sql", declared)
        self.assertIn("internal/domain/order.go", declared)
        v_delta = validate_delta_compliance("TASK-500", project_root=self.temp_dir, db_path=db_path)
        self.assertTrue(v_delta["passed"], f"delta compliance failed: {v_delta}")

        # Complete Phase 3 items and verify Phase 3 gate passes without purpose/prd
        with open(task_file, "r", encoding="utf-8") as f:
            task_txt = f.read()
        with open(task_file, "w", encoding="utf-8") as f:
            f.write(task_txt.replace("- [ ]", "- [x]").replace("- `[ ]`", "- `[x]`"))

        v_coder = validate_coder("TASK-500", self.temp_dir, db_path)
        self.assertTrue(v_coder["passed"], f"validate_coder failed for epic_slice: {v_coder}")

        # Write concise walkthrough.md and verify Phase 4 gate passes without purpose/prd
        with open(walkthrough_file, "w", encoding="utf-8") as f:
            f.write(
                "# Отчёт верификации: TASK-500\n\n"
                "## 1. Сводка изменений\n"
                "* Реализована миграция `db/migrations/001_orders.sql` и обновлена модель `internal/domain/order.go`.\n\n"
                "## 2. Проверки\n"
                "* Unit-тесты `go test ./...` пройдены: 12/12 PASS.\n"
            )
        v_verify = validate_verify("TASK-500", self.temp_dir, db_path)
        self.assertTrue(v_verify["passed"], f"validate_verify failed for epic_slice: {v_verify}")

    def test_epic_slice_blocks_when_source_spec_missing(self):
        with open(os.path.join(self.temp_dir, ".ngpowers", "config.yml"), "w", encoding="utf-8") as f:
            f.write("version: '2.0'\nworktrees:\n  mandatory: false\n")

        # Pre-flight must accept canonical **[ADDED]** and checklist test creation without false missing_files
        pf = preflight_run.plan_single_task("TASK-500", project_root=self.temp_dir)
        self.assertEqual(pf["overall_preflight_status"], "ready", pf)
        self.assertEqual(pf["task"]["missing_files"], [])
        self.assertIn("db/migrations/001_orders.sql", pf["task"]["new_files"])
        self.assertIn("internal/domain/order.go", pf["task"]["referenced_files"])

        res = activate_subtask_spec(self.spec_w0, project_root=self.temp_dir)
        art_dir = os.path.join(self.temp_dir, res["artifact_dir"])
        task_file = os.path.join(art_dir, "task.md")
        walkthrough_file = os.path.join(art_dir, "walkthrough.md")
        with open(walkthrough_file, "w", encoding="utf-8") as f:
            f.write("# Отчёт верификации: TASK-500\n\nПроверены модульные тесты заказа и миграция.\n" * 3)
        db_path = resolve_db_path(project_root=self.temp_dir)

        os.remove(self.spec_w0)
        v_plan = validate_plan(task_file, project_root=self.temp_dir, task_id="TASK-500", resolved_db=db_path)
        self.assertFalse(v_plan["passed"])
        v_coder = validate_coder("TASK-500", self.temp_dir, db_path)
        self.assertFalse(v_coder["passed"])
        v_verify = validate_verify("TASK-500", self.temp_dir, db_path)
        self.assertFalse(v_verify["passed"])

    def test_find_epic_subtask_spec_by_task_id(self):
        found = find_epic_subtask_spec_by_task_id("TASK-501", project_root=self.temp_dir)
        self.assertIsNotNone(found)
        self.assertTrue(found.endswith("TASK-501_checkout_api.md"))
        self.assertIsNone(find_epic_subtask_spec_by_task_id("TASK-999", project_root=self.temp_dir))


if __name__ == "__main__":
    unittest.main()

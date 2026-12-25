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

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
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


SAMPLE_SUBTASK_W0 = """# Subtask Spec: TASK-500 — Foundation: DB Schema & API Contracts

## 1. Slice Passport & Business Goal (PO & Team Lead Context)
* **Parent Epic:** `EPIC-50` ([epic_decomposition.md](file:///docs/epics/EPIC-50_orders/epic_decomposition.md))
* **Wave & Dependencies:** `Wave 0` | **Depends On:** `None` | **Mode:** `Sequential`
* **Stack & Type:** `Foundation` | **Size:** `S`
* **Business Outcome:** Prepare DDL migration for the orders table and OpenAPI contract to unblock parallel backend and frontend development.

---

## 2. Technical Design, Contracts & Logic (SA + Back/Front Lens)

### 2.1. Interface Contracts (API / DB / Events / UI Props)
* **Input:** Order schema `OrderCreateRequest` (user_id, items, idempotency_key).
* **Output:** `OrderResponse` with status `CREATED`.

---

## 3. Change Boundaries & Worktree Isolation (Delta Specs & Scope Guard)

### 3.1. IN-SCOPE: Allowed Files (`Delta Specs`)
- **[ADDED]** `[db/migrations/001_orders.sql](file:///db/migrations/001_orders.sql)` — Orders table and unique idempotency index
- **[MODIFIED]** `[internal/domain/order.go](file:///internal/domain/order.go)` — Order domain struct and FSM statuses

### 3.2. OUT-OF-SCOPE: Hard Prohibitions
- **FORBIDDEN** to implement HTTP handlers from Wave 1 (`TASK-501`).
- **FORBIDDEN** to modify frontend components (`TASK-502`).

---

## 4. Implementation Checklist & Verification (Implementation & QA Plan)

### 4.1. Implementation Plan (Phase 3 Coder Checklist)
- [ ] Write DDL migration for the orders table in `db/migrations/001_orders.sql`
- [ ] Update domain model and status constants in `internal/domain/order.go`
- [ ] Add unit tests for status validation in `internal/domain/order_test.go`

### 4.2. Acceptance Scenarios (BDD QA Invariants — Given / When / Then)
* **[SCN-01] Order FSM transition validation:**
  - **Given:** Order is in terminal status `COMPLETED`
  - **When:** Status transition to `FAILED` is invoked
  - **Then:** Domain error `ErrInvalidStateTransition` is returned

### 4.3. Self-Check Commands & Rollback Strategy
* **Rollback Strategy:** Roll back migration `001_orders.sql` (down) and git revert the commit.
"""


SAMPLE_SUBTASK_W1 = """# Subtask Spec: TASK-501 — Checkout Mutation API

## 1. Slice Passport & Business Goal (PO & Team Lead Context)
* **Parent Epic:** `EPIC-50`
* **Wave & Dependencies:** `Wave 1` | **Depends On:** `TASK-500` | **Mode:** `Parallel Subagent`
* **Stack & Type:** `Backend Slice` | **Size:** `M`

## 3. Change Boundaries & Worktree Isolation (Delta Specs & Scope Guard)
### 3.1. IN-SCOPE: Allowed Files (`Delta Specs`)
- **[ADDED]** `[internal/usecase/checkout.go](file:///internal/usecase/checkout.go)` — Checkout use case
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

    def test_wave_filter_ignores_referenced_waves_and_prefers_frontmatter(self):
        spec_w1_ref = os.path.join(self.epic_tasks_dir, "TASK-502_mentions_w0.md")
        with open(spec_w1_ref, "w", encoding="utf-8") as f:
            f.write(
                "# Subtask Spec: TASK-502 — Read API\n\n"
                "* **Wave & Dependencies:** `Wave 1` | **Depends On:** `TASK-500` (Wave 0) | **Mode:** `Parallel Subagent`\n\n"
                "Uses schema created in Wave 0 foundation.\n"
            )

        spec_w2_fm = os.path.join(self.epic_tasks_dir, "TASK-503_frontmatter_w2.md")
        with open(spec_w2_fm, "w", encoding="utf-8") as f:
            f.write(
                "---\n"
                "task_id: TASK-503\n"
                "parent_id: EPIC-50\n"
                "item_type: task\n"
                "wave: 2\n"
                "---\n"
                "# Subtask Spec: TASK-503 — E2E Suite\n\n"
                "Depends on Wave 0 foundation and Wave 1 API slices.\n"
            )

        w0_names = [os.path.basename(p) for p in find_epic_subtask_specs("EPIC-50", wave_filter="0", project_root=self.temp_dir)]
        self.assertEqual(w0_names, ["TASK-500_foundation.md"])

        w1_names = [os.path.basename(p) for p in find_epic_subtask_specs("EPIC-50", wave_filter="1", project_root=self.temp_dir)]
        self.assertEqual(w1_names, ["TASK-501_checkout_api.md", "TASK-502_mentions_w0.md"])

        w2_names = [os.path.basename(p) for p in find_epic_subtask_specs("EPIC-50", wave_filter="2", project_root=self.temp_dir)]
        self.assertEqual(w2_names, ["TASK-503_frontmatter_w2.md"])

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
                "# Verification Walkthrough: TASK-500\n\n"
                "## 1. Change Summary\n"
                "* Implemented migration `db/migrations/001_orders.sql` and updated model `internal/domain/order.go`.\n\n"
                "## 2. Checks\n"
                "* Unit tests `go test ./...` passed: 12/12 PASS.\n"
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
            f.write("# Verification Walkthrough: TASK-500\n\nVerified order unit tests and migration.\n" * 3)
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

    def test_validate_plan_epic_slice_accepts_file_paths_in_source_spec(self):
        slim_dir = os.path.join(self.temp_dir, "docs", "active", "TASK-500_foundation")
        os.makedirs(slim_dir, exist_ok=True)
        task_file = os.path.join(slim_dir, "task.md")
        rel_spec = "docs/epics/EPIC-50_orders/tasks/TASK-500_foundation.md"
        with open(task_file, "w", encoding="utf-8") as f:
            f.write(
                "---\n"
                "task_id: TASK-500\n"
                "track: epic_slice\n"
                f"source_spec: {rel_spec}\n"
                "---\n"
                "# Task Checklist: TASK-500 — Foundation\n\n"
                "## Implementation Preparation\n"
                "* **Affected Services / Directories:** Per Delta Specs in source_spec.\n"
                "* **Rollback Strategy:** Revert branch commits.\n\n"
                "## SDLC Phase Gates\n"
                "- `[x]` Phase 0: Goals (delegated)\n"
                "- `[x]` Phase 1: Design (delegated)\n"
                "- `[x]` Phase 2: Plan created\n"
                "- `[ ]` Phase 3: Local Implementation\n"
                "    - `[ ]` Implement changes per source_spec and Delta Specs\n"
                "- `[ ]` Phase 4: Verification & Testing\n"
            )
        res = validate_plan(task_file, project_root=self.temp_dir, task_id="TASK-500")
        self.assertTrue(res["passed"], f"epic_slice task.md should resolve paths from source_spec: {res}")

    def test_activate_subtask_propagates_active_execution_streams_en_and_ru(self):
        from ngpowers.sdlc.activate_subtask import SubtaskArtifactBuilder, SubtaskSpecParser

        en_spec = os.path.join(self.temp_dir, "docs", "epics", "EPIC-50_orders", "tasks", "TASK-510_streams_en.md")
        with open(en_spec, "w", encoding="utf-8") as f:
            f.write(
                "---\ntask_id: TASK-510\nparent_id: EPIC-50\n---\n"
                "# Subtask Spec: TASK-510 — Streams EN\n\n"
                "### 3.2. Execution Streams (Phase 3)\n"
                "- **`Stream A [ngpowers-backend-dev | --stream backend]`:** `internal/orders/api.go`\n"
                "- **`Stream B [ngpowers-frontend-dev | --stream frontend]`:** `[frontend files; N/A if unused]`\n"
                "- **`Stream D [ngpowers-dba | --stream dba]`:** `db/migrations/005_orders.sql`\n\n"
                "### 4.1. Implementation Plan\n"
                "- [ ] Implement `internal/orders/api.go`\n"
            )
        parsed_en = SubtaskSpecParser.parse_file(en_spec, lang="en")
        task_en = SubtaskArtifactBuilder.build_task_md(parsed_en, "docs/epics/EPIC-50_orders/tasks/TASK-510_streams_en.md", lang="en")
        self.assertIn("## Execution Streams (Phase 3)", task_en)
        self.assertIn("--stream backend", task_en)
        self.assertIn("--stream dba", task_en)
        self.assertNotIn("--stream frontend", task_en)

        ru_spec = os.path.join(self.temp_dir, "docs", "epics", "EPIC-50_orders", "tasks", "TASK-511_streams_ru.md")
        with open(ru_spec, "w", encoding="utf-8") as f:
            f.write(
                "---\ntask_id: TASK-511\nparent_id: EPIC-50\n---\n"
                "# Спецификация подзадачи: TASK-511 — Потоки RU\n\n"
                "### 3.2. Потоки исполнения (Execution Streams — Фаза 3)\n"
                "- **`Stream A [ngpowers-backend-dev | --stream backend]`:** `internal/orders/svc.go`\n"
                "- **`Stream D [ngpowers-dba | --stream dba]`:** `[файлы миграций БД; N/A если не применимо]`\n\n"
                "### 4.1. План реализации\n"
                "- [ ] Реализовать `internal/orders/svc.go`\n"
            )
        parsed_ru = SubtaskSpecParser.parse_file(ru_spec, lang="ru")
        task_ru = SubtaskArtifactBuilder.build_task_md(parsed_ru, "docs/epics/EPIC-50_orders/tasks/TASK-511_streams_ru.md", lang="ru")
        self.assertIn("## Потоки исполнения (Execution Streams — Фаза 3)", task_ru)
        self.assertIn("--stream backend", task_ru)
        self.assertNotIn("--stream dba", task_ru)


if __name__ == "__main__":
    unittest.main()

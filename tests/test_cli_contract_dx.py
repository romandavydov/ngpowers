#!/usr/bin/env python3
"""
Unit tests for Task 4 Unified CLI Contract & DX:
1. --project-root / --root / --dir aliases across auditors and Phase 0-4 validators.
2. --json support across skill_audit.py, validators, and state_db.py.
3. Positional paths in check_doc_slop.py and positional task IDs in validate_coder / archive_task / validate_verify.
4. state_db.py common flags (--project-root, --root, --db, --json) before/after subcommand + typo hints.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import state_db


def _run_py(rel_script: str, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(ROOT / rel_script), *args],
        cwd=str(cwd or ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )


class TestCliContractDx(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_cli_dx_"))
        (self.tmp / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (self.tmp / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\n"
            "project:\n  name: cli-dx-test\n  type: monorepo\n  primary_language: python\n"
            "git:\n  target_branch: master\n  use_pull_requests: false\n"
            "worktrees:\n  mandatory: false\n",
            encoding="utf-8",
        )
        self.db_path = self.tmp / ".ngpowers" / "state.db"
        db = state_db.StateDB(str(self.db_path))
        art_rel = "docs/active/TASK-101_demo"
        (self.tmp / art_rel).mkdir(parents=True, exist_ok=True)
        (self.tmp / art_rel / "purpose.md").write_text(
            "# Цель: TASK-101\n\nКраткое описание цели задачи для проверки CLI.\n",
            encoding="utf-8",
        )
        (self.tmp / art_rel / "prd.md").write_text(
            "# PRD: TASK-101\n\n## Требования\n- Проверить CLI.\n",
            encoding="utf-8",
        )
        (self.tmp / art_rel / "task.md").write_text(
            "# План: TASK-101\n\n- [x] Фаза 3: Код\n- [x] Фаза 4: Проверка\n",
            encoding="utf-8",
        )
        (self.tmp / art_rel / "walkthrough.md").write_text(
            "# Отчёт: TASK-101\n\nПроверка CLI прошла успешно.\n",
            encoding="utf-8",
        )
        db.init_task("TASK-101", "feat/TASK-101_demo", track="lite", artifact_dir=art_rel)
        db.update_task_state("TASK-101", phase=4, status="active")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_auditors_accept_root_project_root_dir_aliases_and_json(self):
        root_flags = ["--project-root", "--root", "--dir"]

        for flag in root_flags:
            res_hon = _run_py("scripts/validate_test_honesty.py", flag, str(self.tmp), "--json")
            self.assertEqual(res_hon.returncode, 0, res_hon.stderr)
            self.assertTrue(json.loads(res_hon.stdout)["passed"])

            res_sec = _run_py("skills/ngpowers-security-ciso/scripts/security_owasp_scan.py", flag, str(self.tmp), "--json")
            self.assertEqual(res_sec.returncode, 0, res_sec.stderr)
            self.assertIn("verdict", json.loads(res_sec.stdout))

            res_drift = _run_py("skills/ngpowers-verify/scripts/detect_spec_drift.py", flag, str(self.tmp), "--json")
            self.assertEqual(res_drift.returncode, 0, res_drift.stderr)
            self.assertIsInstance(json.loads(res_drift.stdout), dict)

            res_ctx = _run_py("scripts/context_audit.py", flag, str(self.tmp), "--json")
            self.assertNotEqual(res_ctx.returncode, 2, res_ctx.stderr)
            self.assertIn("metrics", json.loads(res_ctx.stdout))

            res_hyg = _run_py("scripts/hygiene.py", flag, str(self.tmp), "--json")
            self.assertEqual(res_hyg.returncode, 0, res_hyg.stderr)
            self.assertIsInstance(json.loads(res_hyg.stdout), dict)

            res_surf = _run_py("scripts/security_surface_mapper.py", flag, str(self.tmp), "--json")
            self.assertEqual(res_surf.returncode, 0, res_surf.stderr)
            self.assertIn("summary", json.loads(res_surf.stdout))

    def test_skill_audit_accepts_root_and_json_flag(self):
        res = _run_py(
            "scripts/skill_audit.py",
            "--root", str(ROOT),
            "--skill", "ngpowers-worktrees",
            "--scanners", "native",
            "--json",
        )
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        payload = json.loads(res.stdout)
        self.assertEqual(payload["summary"]["total_skills"], 1)
        self.assertEqual(payload["skills"][0]["skill_name"], "ngpowers-worktrees")

    def test_check_doc_slop_accepts_positional_file_and_dir(self):
        art_dir = self.tmp / "docs" / "active" / "TASK-101_demo"
        res_file = _run_py("skills/ngpowers-doc-craft/scripts/check_doc_slop.py", str(art_dir / "task.md"), "--json")
        self.assertEqual(res_file.returncode, 0, res_file.stderr)
        payload_file = json.loads(res_file.stdout)
        self.assertTrue(payload_file["passed"])

        res_dir = _run_py("skills/ngpowers-doc-craft/scripts/check_doc_slop.py", str(art_dir), "--json")
        self.assertEqual(res_dir.returncode, 0, res_dir.stderr)
        payload_dir = json.loads(res_dir.stdout)
        self.assertTrue(payload_dir["passed"])
        self.assertGreaterEqual(payload_dir["files_checked"], 3)

    def test_phase_validators_and_archive_accept_positional_root_and_json(self):
        # Test parser acceptance & JSON output across all Phase 0-4 validators + archive_task
        for rel in (
            "skills/ngpowers-purpose/scripts/validate_purpose.py",
            "skills/ngpowers-prd-generator/scripts/validate_prd.py",
            "skills/ngpowers-plan/scripts/validate_plan.py",
        ):
            res = _run_py(rel, "--task", "TASK-101", "--project-root", str(self.tmp), "--json")
            self.assertNotEqual(res.returncode, 2, f"{rel} rejected --project-root/--json: {res.stderr}")
            self.assertIsInstance(json.loads(res.stdout), dict)

        res_coder = _run_py(
            "skills/ngpowers-coder/scripts/validate_coder.py",
            "TASK-101",
            "--root", str(self.tmp),
            "--json",
        )
        self.assertNotEqual(res_coder.returncode, 2, res_coder.stderr)
        self.assertIsInstance(json.loads(res_coder.stdout), dict)

        res_verify = _run_py(
            "skills/ngpowers-verify/scripts/validate_verify.py",
            "TASK-101",
            "--dir", str(self.tmp),
            "--json",
        )
        self.assertNotEqual(res_verify.returncode, 2, res_verify.stderr)
        self.assertIsInstance(json.loads(res_verify.stdout), dict)

        res_arc = _run_py(
            "skills/ngpowers-verify/scripts/archive_task.py",
            "TASK-101",
            "--project-root", str(self.tmp),
            "--json",
        )
        self.assertEqual(res_arc.returncode, 0, res_arc.stderr + res_arc.stdout)
        arc_payload = json.loads(res_arc.stdout)
        self.assertEqual(arc_payload["status"], "success")

    def test_state_db_parent_flags_positional_and_typo_hints(self):
        # Before and after subcommand + positional TASK-101 + no --dir clash on set-artifact-dir
        res_before = _run_py("scripts/state_db.py", "--project-root", str(self.tmp), "--json", "get-status", "TASK-101")
        self.assertEqual(res_before.returncode, 0, res_before.stderr)
        self.assertEqual(json.loads(res_before.stdout)["task_id"], "TASK-101")

        res_after = _run_py("scripts/state_db.py", "get-artifact-dir", "TASK-101", "--root", str(self.tmp), "--json")
        self.assertEqual(res_after.returncode, 0, res_after.stderr)
        self.assertEqual(json.loads(res_after.stdout)["artifact_dir"], "docs/active/TASK-101_demo")

        res_set = _run_py(
            "scripts/state_db.py",
            "set-artifact-dir",
            "--task", "TASK-101",
            "--dir", "docs/active/TASK-101_demo",
            "--project-root", str(self.tmp),
            "--json",
        )
        self.assertEqual(res_set.returncode, 0, res_set.stderr)

        res_typo = _run_py("scripts/state_db.py", "get-stat")
        self.assertEqual(res_typo.returncode, 2)
        self.assertIn("Did you mean:", res_typo.stderr)
        self.assertIn("get-status", res_typo.stderr)
        self.assertIn("Available commands:", res_typo.stderr)


if __name__ == "__main__":
    unittest.main()

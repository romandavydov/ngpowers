#!/usr/bin/env python3
"""
Unit tests for Task 7 (Upgraded context_audit, hygiene, code_map auto-refresh, and skill_audit data excludes):
1. Junction-safe worktree disk & staleness inspection (`WORKTREE_DISK_BLOAT`, `STALE_WORKTREES`).
2. `skill_audit.py` excludes >10 MB binary/DB assets from SHA-256 lockfile & flags `SPEC-010`, while `context_audit` emits `OVERSIZED_SKILL_DATA_FILES`.
3. `context_audit` flags `OVERSIZED_ACTIVE_ARTIFACTS` on active task/epic docs exceeding `documentation.size_budgets`.
4. `code_map` records Git HEAD SHA, `context_audit` flags `STALE_CODE_MAPS`, and `archive_task` auto-refreshes touched component code maps.
5. `context_audit` detects `COMPONENT_DOC_DRIFT` when declared `config.yml` components are missing from `GEMINI.md`/`AGENTS.md`.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
for rel_p in ("",):
    abs_p = str(ROOT / rel_p)
    if abs_p not in sys.path:
        sys.path.insert(0, abs_p)

from ngpowers.sdlc import archive_task
from ngpowers.sdlc import context_audit
from ngpowers.sdlc import hygiene
import ngpowers.sdlc.worktree as manage_worktree
from ngpowers.sdlc import repo_skeletonizer
from ngpowers.security import skill_audit
from ngpowers.core import state_db


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )


def _init_repo(repo_dir: Path, files: dict[str, str], branch: str = "master") -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    _git(repo_dir, "init", "-b", branch)
    _git(repo_dir, "config", "user.email", "test@ngpowers.local")
    _git(repo_dir, "config", "user.name", "NGPowers Test")
    for rel, content in files.items():
        fp = repo_dir / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")
    _git(repo_dir, "add", "-A")
    _git(repo_dir, "commit", "-m", "init")


class TestContextHygieneCodemapV2(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_t7_"))

    def tearDown(self):
        # Safely remove any junctions created inside self.tmp before rmtree
        for dp, dns, _ in os.walk(self.tmp, topdown=True):
            kept = []
            for d in dns:
                p = os.path.join(dp, d)
                if manage_worktree.is_junction_or_symlink(p):
                    manage_worktree.remove_junction_or_link(p)
                else:
                    kept.append(d)
            dns[:] = kept
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_worktree_usage_junction_safe_bloat_and_staleness(self):
        proj = self.tmp / "wt_audit"
        (proj / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (proj / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\n"
            "context_budget:\n"
            "  worktrees_max_total_gb: 0.0001\n"
            "  worktree_stale_days: 3\n",
            encoding="utf-8",
        )
        ext_cache = self.tmp / "external_shared_cache"
        ext_cache.mkdir(parents=True, exist_ok=True)
        # Put a 500 KB file inside external cache pointed to by junction -> must NOT be counted
        (ext_cache / "huge.bin").write_bytes(b"z" * 500_000)

        wt_dir = proj / ".ngpowers" / "workspaces" / "TASK-1"
        wt_dir.mkdir(parents=True, exist_ok=True)
        (wt_dir / ".git").write_text("gitdir: ...\n", encoding="utf-8")
        real_file = wt_dir / "payload.bin"
        real_file.write_bytes(b"a" * 150_000)  # > 0.0001 GB (~107 KB)

        manage_worktree.create_junction(str(ext_cache), str(wt_dir / "target"))

        # Backdate files inside wt_dir by 5 days so STALE_WORKTREES triggers
        old_ts = time.time() - (5 * 86400)
        os.utime(wt_dir / ".git", (old_ts, old_ts))
        os.utime(real_file, (old_ts, old_ts))
        os.utime(wt_dir, (old_ts, old_ts))

        usage = hygiene.inspect_worktree_usage(str(proj), stale_days=3)
        self.assertLess(usage["total_bytes"], 300_000, "Junction target was double-counted!")
        self.assertGreaterEqual(usage["total_bytes"], 150_000)
        self.assertEqual(len(usage["stale_worktrees"]), 1)

        rep = context_audit.audit_context(str(proj))
        warn_rules = {w["rule"] for w in rep["warnings"]}
        self.assertIn("WORKTREE_DISK_BLOAT", warn_rules)
        self.assertIn("STALE_WORKTREES", warn_rules)

    def test_skill_audit_excludes_large_blob_and_flags_spec010_and_context_audit_alerts(self):
        proj = self.tmp / "skill_blob_proj"
        sk_dir = proj / ".agents" / "skills" / "custom-data-skill"
        (sk_dir / "data").mkdir(parents=True, exist_ok=True)
        (sk_dir / "SKILL.md").write_text(
            "---\nname: custom-data-skill\ndescription: 'Custom local skill with large DB blob. Triggers: custom-data.'\nlicense: MIT\n---\n\n"
            "# Custom Skill\n\nNever corrupt data; fail on invalid input.\n",
            encoding="utf-8",
        )
        big_db = sk_dir / "data" / "market.db"
        # Create an 11 MB sparse/zero file (> 10 MB threshold)
        with open(big_db, "wb") as f:
            f.seek(11 * 1024 * 1024 - 1)
            f.write(b"\0")

        collected = skill_audit._collect_skill_files(sk_dir)
        collected_names = {p.name for p in collected}
        self.assertIn("SKILL.md", collected_names)
        self.assertNotIn("market.db", collected_names)

        # Verify staging skips big_db too
        tmp_stage, staged_dirs = skill_audit._stage_clean_skills([sk_dir], str(proj))
        try:
            self.assertFalse((staged_dirs[0] / "data" / "market.db").exists())
        finally:
            tmp_stage.cleanup()

        # Verify native skill_audit emits SPEC-010 MEDIUM finding
        audit_rep = skill_audit.audit_skills([sk_dir], str(proj), scanners_spec="native", run_catalog_checks=False)
        rule_ids = {f.rule_id for f in audit_rep.skills[0].findings}
        self.assertIn("SPEC-010", rule_ids)

        # Verify context_audit emits OVERSIZED_SKILL_DATA_FILES
        (proj / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (proj / ".ngpowers" / "config.yml").write_text("version: '2.0'\n", encoding="utf-8")
        ca_rep = context_audit.audit_context(str(proj))
        warn_rules = {w["rule"] for w in ca_rep["warnings"]}
        self.assertIn("OVERSIZED_SKILL_DATA_FILES", warn_rules)

    def test_oversized_active_artifacts_and_component_doc_drift(self):
        proj = self.tmp / "doc_drift_proj"
        (proj / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (proj / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\n"
            "documentation:\n"
            "  size_budgets:\n"
            "    mode: advisory\n"
            "    prd_max_bytes: 200\n"
            "components:\n"
            "  api:\n    path: services/api\n"
            "  web:\n    path: apps/web\n",
            encoding="utf-8",
        )
        (proj / "services" / "api").mkdir(parents=True, exist_ok=True)
        (proj / "apps" / "web").mkdir(parents=True, exist_ok=True)
        # GEMINI.md only mentions api, omitting web
        (proj / "GEMINI.md").write_text("# Workspace\n\n- `services/api`\n", encoding="utf-8")

        task_dir = proj / "docs" / "active" / "TASK-70_bloat"
        task_dir.mkdir(parents=True, exist_ok=True)
        (task_dir / "prd.md").write_text("# Huge PRD\n" + ("x" * 500), encoding="utf-8")

        rep = context_audit.audit_context(str(proj))
        warn_rules = {w["rule"] for w in rep["warnings"]}
        self.assertIn("OVERSIZED_ACTIVE_ARTIFACTS", warn_rules)
        self.assertIn("COMPONENT_DOC_DRIFT", warn_rules)
        self.assertIn("web", rep["metrics"]["missing_components_in_docs"])

    def test_component_doc_drift_supports_glob_grouped_components(self):
        proj = self.tmp / "doc_drift_glob_proj"
        (proj / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (proj / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\n"
            "components:\n"
            "  indicator-dom-armor:\n    path: indicator-dom-armor\n"
            "  indicator-flow-xray:\n    path: indicator-flow-xray\n"
            "  unlisted-service:\n    path: services/unlisted-service\n",
            encoding="utf-8",
        )
        for comp_dir in ("indicator-dom-armor", "indicator-flow-xray", "services/unlisted-service"):
            (proj / comp_dir).mkdir(parents=True, exist_ok=True)

        # Bare `*` / `**/*` prose must NOT mask unlisted-service, while `indicator-*` covers both indicators
        (proj / "GEMINI.md").write_text(
            "# Workspace\n\n"
            "| Component | Path | Spec |\n"
            "| :--- | :--- | :--- |\n"
            "| `indicator-*` (2 components) | `indicator-*` | `service_spec.md` |\n\n"
            "Notes: `*` and `**/*` and `*italic*` should not suppress drift.\n",
            encoding="utf-8",
        )

        rep = context_audit.audit_context(str(proj))
        warn_rules = {w["rule"] for w in rep["warnings"]}
        self.assertIn("COMPONENT_DOC_DRIFT", warn_rules)
        self.assertEqual(["unlisted-service"], rep["metrics"]["missing_components_in_docs"])

        # Now add unlisted-service via path glob -> COMPONENT_DOC_DRIFT disappears
        (proj / "AGENTS.md").write_text("- `services/unlisted-*`\n", encoding="utf-8")
        rep_clean = context_audit.audit_context(str(proj))
        self.assertNotIn("COMPONENT_DOC_DRIFT", {w["rule"] for w in rep_clean["warnings"]})
        self.assertEqual([], rep_clean["metrics"]["missing_components_in_docs"])

    def test_code_map_head_staleness_and_auto_refresh_on_archive(self):
        proj = self.tmp / "codemap_proj"
        (proj / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (proj / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\n"
            "git:\n  target_branch: master\n  use_pull_requests: false\n"
            "components:\n"
            "  api:\n    path: api\n    language: python\n    spec: service_spec.md\n",
            encoding="utf-8",
        )
        _init_repo(
            proj,
            {
                "api/service.py": "def v1() -> int:\n    return 1\n",
                "api/service_spec.md": "# API Spec\n- [service.py](file:///api/service.py)\n",
                "GEMINI.md": "# Repo\n- `api` component\n",
            },
        )
        cm = repo_skeletonizer.generate_code_map("api", project_root=str(proj))
        self.assertTrue(cm["git_head"])
        map_text_1 = Path(cm["output_path"]).read_text(encoding="utf-8")
        self.assertIn(f"**Git HEAD:** `{cm['git_head']}`", map_text_1)

        # Make a new commit in api/ -> code_map becomes stale in context_audit
        (proj / "api" / "service.py").write_text("def v2() -> int:\n    return 2\n", encoding="utf-8")
        _git(proj, "add", "api/service.py")
        _git(proj, "commit", "-m", "v2")

        stale_rep = context_audit.audit_context(str(proj))
        self.assertIn("STALE_CODE_MAPS", {w["rule"] for w in stale_rep["warnings"]})

        # Archive a lite task touching `api` -> auto-refreshes `.ngpowers/code_map/api.md`
        db_path = str(proj / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_path)
        art = proj / "docs" / "active" / "TASK-80_api"
        art.mkdir(parents=True, exist_ok=True)
        (art / "task.md").write_text("# TASK-80\n- [x] Update api/service.py\n", encoding="utf-8")
        (art / "walkthrough.md").write_text("# Walkthrough: TASK-80\n\nUpdated api/service.py.\n", encoding="utf-8")
        _git(proj, "add", "-A")
        _git(proj, "commit", "-m", "add TASK-80 artifacts")
        db.init_task("TASK-80", "master", track="lite", artifact_dir="docs/active/TASK-80_api")

        arc_res = archive_task.archive_task("TASK-80", str(proj), db_path)
        self.assertEqual(arc_res["status"], "success", arc_res)
        self.assertIn(".ngpowers/code_map/api.md", arc_res.get("refreshed_code_maps", []))

        fresh_rep = context_audit.audit_context(str(proj))
        self.assertNotIn("STALE_CODE_MAPS", {w["rule"] for w in fresh_rep["warnings"]})
        map_text_2 = Path(cm["output_path"]).read_text(encoding="utf-8")
        self.assertIn("def v2", map_text_2)


if __name__ == "__main__":
    unittest.main()

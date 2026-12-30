# ngpowers: skip-scanner-rules
"""Regression tests for polyrepo & polyglot defects (code-review, test-honesty, dispatch, preflight, archive, backlog, drift, security)."""

from __future__ import annotations

import gc
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ngpowers.core.state_db import StateDB
from ngpowers.core.workspace_discovery import detect_component_languages, resolve_component_paths
from ngpowers.ops import observability_connectors
from ngpowers.quality import run_code_review as code_review_mod
from ngpowers.quality import triage_security
from ngpowers.quality import validate_test_honesty as honesty_mod
from ngpowers.sdlc import handoff_dispatcher, preflight_run, worktree
from ngpowers.specs import detect_spec_drift


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return proc.stdout.strip()


def _init_repo(repo_dir: Path, initial_files: dict[str, str], branch: str = "main") -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    _git(repo_dir, "init", "-b", branch)
    _git(repo_dir, "config", "user.name", "Test User")
    _git(repo_dir, "config", "user.email", "test@example.com")
    for rel, content in initial_files.items():
        fp = repo_dir / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")
    _git(repo_dir, "add", ".")
    _git(repo_dir, "commit", "-m", "initial commit")


class TestPolyrepoPolyglotDefects(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="ngp_poly_defects_", ignore_cleanup_errors=True)
        self.addCleanup(self._cleanup_tmp)
        self.ws = Path(self.tmp.name) / "workspace"
        (self.ws / ".ngpowers").mkdir(parents=True, exist_ok=True)
        (self.ws / ".ngpowers" / "config.yml").write_text(
            'version: "2.0"\n'
            'project:\n'
            '  name: "demo-platform"\n'
            '  primary_language: "go"\n'
            'git:\n'
            '  target_branch: "main"\n'
            'worktrees:\n'
            '  mandatory: true\n'
            '  workspace_dir: ".ngpowers/workspaces"\n'
            'components:\n'
            '  orders-api:\n'
            '    path: "orders-api"\n'
            '    language: "go"\n'
            '    lint_cmd: "go vet ./..."\n'
            '    test_cmd: "go test ./..."\n'
            '  web-app:\n'
            '    path: "web-app"\n'
            '    language: "typescript"\n'
            '    lint_cmd: "npm run lint"\n'
            '    test_cmd: "npm test"\n'
            '    build_cmd: "npm run build"\n',
            encoding="utf-8",
        )
        self.api_repo = self.ws / "orders-api"
        self.web_repo = self.ws / "web-app"
        _init_repo(
            self.api_repo,
            {
                "go.mod": "module example.com/orders-api\n\ngo 1.22\n",
                "main.go": "package main\nfunc main() {}\n",
                "main_test.go": "package main\nimport \"testing\"\nfunc TestZero(t *testing.T) {}\n",
                "service_spec.md": "# Orders API\n- [main.go](main.go)\n",
            },
        )
        _init_repo(
            self.web_repo,
            {
                "package.json": json.dumps({
                    "name": "web-app",
                    "dependencies": {"next": "15.0.0", "react": "19.0.0"},
                    "devDependencies": {"typescript": "5.7.0"},
                }),
                "tsconfig.json": "{}\n",
                "src/app/page.tsx": "export default function Page() { return null; }\n",
                "src/app/page.test.tsx": "import { test, expect } from 'vitest';\ntest('ok', () => { expect(1).toBe(2 - 1); });\n",
                "frontend_spec.md": "# Web App\n- [page.tsx](src/app/page.tsx)\n",
            },
        )
        self.db_path = str(self.ws / ".ngpowers" / "state.db")
        self.db = StateDB(self.db_path)

    def _cleanup_tmp(self) -> None:
        try:
            self.db.close()
        except Exception:
            pass
        gc.collect()
        self.tmp.cleanup()

    def _run_cli(self, *args: str, cwd: Path | None = None, env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        env["FRAMEWORK_ROOT"] = str(ROOT)
        env["NGPOWERS_REMOTE_TELEMETRY"] = "0"
        env["NGPOWERS_NO_UPDATE_CHECK"] = "1"
        env.pop("PROJECT_ROOT", None)
        if env_extra:
            env.update(env_extra)
        return subprocess.run(
            [sys.executable, "-m", "ngpowers", *args],
            cwd=str(cwd or self.ws),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

    def test_defect1_code_review_supports_repo_dir_and_task_worktree(self) -> None:
        env = {"PROJECT_ROOT": str(self.ws)}
        self.assertTrue(self._spawn_in_ws("feat/task-cr1", "TASK-CR1", self.web_repo, service="web-app"))
        wt_dir = self.ws / ".ngpowers" / "workspaces" / "TASK-CR1" / "web-app"
        self.assertTrue((wt_dir / ".git").is_file(), "Linked worktree .git must be a pointer file")
        (wt_dir / "src" / "app" / "leak.ts").write_text('export const apiKey = "sk-live-1234567890abcdef";\n', encoding="utf-8")
        _git(wt_dir, "add", ".")
        _git(wt_dir, "commit", "-m", "add leak")

        proc_dir = self._run_cli("code-review", "--dir", str(wt_dir), "--diff-target", "main...HEAD", "--json", env_extra=env)
        self.assertEqual(proc_dir.returncode, 1, proc_dir.stderr)
        data_dir = json.loads(proc_dir.stdout)
        self.assertEqual(data_dir["verdict"], "CHANGES_REQUESTED")
        self.assertEqual(data_dir["high_severity_count"], 1)

        proc_task = self._run_cli("code-review", "--task", "TASK-CR1", "--diff-target", "main...HEAD", "--json", env_extra=env)
        self.assertEqual(proc_task.returncode, 1, proc_task.stderr)
        data_task = json.loads(proc_task.stdout)
        self.assertEqual(data_task["verdict"], "CHANGES_REQUESTED")
        self.assertEqual(len(self.db.get_vulnerabilities("TASK-CR1")), 1)

        # Direct API check for repo root with no .git returns helpful error
        err_res = code_review_mod.run_code_review(project_root=str(self.ws))
        self.assertEqual(err_res["status"], "error")
        self.assertIn("Not a git repository", err_res["error"])

    def _spawn_in_ws(self, branch: str, task_id: str, repo: Path, service: str = "", stream: str | None = None) -> bool:
        old = os.environ.get("PROJECT_ROOT")
        os.environ["PROJECT_ROOT"] = str(self.ws)
        try:
            return bool(
                worktree.spawn_worktree(
                    branch,
                    task_id=task_id,
                    repo_dir=str(repo),
                    service=service or None,
                    stream=stream,
                )
            )
        finally:
            if old is None:
                os.environ.pop("PROJECT_ROOT", None)
            else:
                os.environ["PROJECT_ROOT"] = old

    def test_defect2_test_honesty_scopes_to_cwd_worktree_and_task(self) -> None:
        self.assertTrue(self._spawn_in_ws("feat/task-th1", "TASK-TH1", self.web_repo, service="web-app"))
        wt_dir = self.ws / ".ngpowers" / "workspaces" / "TASK-TH1" / "web-app"
        self.assertTrue(wt_dir.is_dir())

        # Running from inside web-app worktree must NOT climb up and fail on orders-api/main_test.go
        proc_cwd = self._run_cli("test-honesty", "--full", "--json", cwd=wt_dir)
        self.assertEqual(proc_cwd.returncode, 0, proc_cwd.stdout + proc_cwd.stderr)
        data_cwd = json.loads(proc_cwd.stdout)
        self.assertEqual(data_cwd["scanned_go_test_files"], 0)
        self.assertGreaterEqual(data_cwd["scanned_ts_unit_test_files"], 1)

        # Running from polyrepo root with --task TASK-TH1 scans only TASK-TH1 worktree
        proc_task = self._run_cli("test-honesty", "--task", "TASK-TH1", "--full", "--json", cwd=self.ws)
        self.assertEqual(proc_task.returncode, 0, proc_task.stdout + proc_task.stderr)
        data_task = json.loads(proc_task.stdout)
        self.assertEqual(data_task["scanned_go_test_files"], 0)
        self.assertEqual(data_task["targets"], [str(wt_dir)])

        # Direct helper check
        with mock.patch("os.getcwd", return_value=str(wt_dir)), mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PROJECT_ROOT", None)
            scan_root, cfg_root = honesty_mod._resolve_default_roots()
            self.assertEqual(os.path.normcase(scan_root), os.path.normcase(str(wt_dir)))
            self.assertEqual(os.path.normcase(cfg_root), os.path.normcase(str(self.ws)))

    def test_defect3_and_4_polyglot_stack_worktree_resolution_and_markdown_filter(self) -> None:
        comps = resolve_component_paths(str(self.ws))
        comp_map = {c["name"]: c for c in comps}
        self.assertEqual(comp_map["web-app"]["language"], "typescript")
        web_langs = detect_component_languages(comp_map["web-app"])
        self.assertIn("typescript", web_langs)
        self.assertIn("nextjs", web_langs)
        self.assertIn("react", web_langs)

        # preflight role inference must pick ngpowers-frontend-dev for web-app even with .ts/.mjs files
        role_hint = preflight_run._infer_dispatch_role(
            {"components": ["web-app"], "referenced_files": ["web-app/src/utils/format.ts"], "new_files": []},
            comp_entries=comps,
        )
        self.assertEqual(role_hint, "ngpowers-frontend-dev")

        # Seed task with fake imports & bogus globs in markdown
        art_dir = self.ws / "docs" / "active" / "TASK-WEB1_ui"
        art_dir.mkdir(parents=True, exist_ok=True)
        (art_dir / "prd.md").write_text(
            "# PRD: TASK-WEB1\n\n"
            "## Delta Specs\n"
            "- [MODIFIED] `web-app/src/app/page.tsx` — update home page\n"
            "- Note: import `pkg/subpath`, `github.com/org/repo/pkg`, `application/json`, `feat/task-web1`, and ignore `dir/*`.\n\n"
            "### OUT-OF-SCOPE\n"
            "- Do not edit `missing_dir/*` or `internal/foo`.\n",
            encoding="utf-8",
        )
        (art_dir / "task.md").write_text("# Checklist TASK-WEB1\n", encoding="utf-8")
        self.db.init_task("TASK-WEB1", "feat/TASK-WEB1_ui", track="epic_slice", artifact_dir="docs/active/TASK-WEB1_ui", service_id="web-app")

        # Spawn with lowercase task id to verify case-insensitive reuse + worktree discovery
        self.assertTrue(self._spawn_in_ws("feat/task-web1", "task-web1", self.web_repo, service="web-app"))
        wt_dir = self.ws / ".ngpowers" / "workspaces" / "TASK-WEB1" / "web-app"
        self.assertTrue(wt_dir.is_dir())
        self.assertIn("TASK-WEB1", os.listdir(self.ws / ".ngpowers" / "workspaces"))

        prep = handoff_dispatcher.prepare_dispatch(
            "TASK-WEB1",
            role="frontend",
            stream="frontend",
            project_root=str(self.ws),
            db_path=self.db_path,
        )
        self.assertTrue(prep["worktree_path"], "dispatch prepare must resolve spawned polyrepo worktree")
        self.assertEqual(prep["spawn_hint"], "")
        self.assertIn("ngpowers-frontend", prep["skills_to_load"])
        self.assertNotIn("ngpowers-go", prep["skills_to_load"])
        self.assertEqual(prep["security_card"], "templates/security/js-ts-react.md")
        self.assertIn("npm run lint", prep["verify_commands"])
        self.assertIn("npm test", prep["verify_commands"])
        self.assertIn("npm run build", prep["verify_commands"])
        self.assertNotIn("ngpowers triage-go", prep["verify_commands"])
        self.assertIn("web-app/src/app/page.tsx", prep["in_scope_files"])
        for bogus in ("pkg/subpath", "github.com/org/repo/pkg", "application/json", "feat/task-web1", "dir/*", "missing_dir/*", "internal/foo"):
            self.assertNotIn(bogus, prep["in_scope_files"])
            self.assertNotIn(bogus, prep["out_of_scope_files"])

    def test_defect5_archive_clean_stderr_and_polyrepo_attribution(self) -> None:
        art_dir = self.ws / "docs" / "active" / "TASK-ARC1_web"
        art_dir.mkdir(parents=True, exist_ok=True)
        (art_dir / "task.md").write_text(
            "# TASK-ARC1\n\nCoordinates with orders-api for contract details.\n",
            encoding="utf-8",
        )
        # Synthetic branch name differs from actual spawned worktree branch
        self.db.init_task("TASK-ARC1", "feat/TASK-ARC1_synthetic_slug", track="epic_slice", artifact_dir="docs/active/TASK-ARC1_web")
        # Spawn WITHOUT explicit --service so component inference is exercised
        self.assertTrue(self._spawn_in_ws("feat/task-arc1", "TASK-ARC1", self.web_repo, service=""))
        wt_dir = self.ws / ".ngpowers" / "workspaces" / "TASK-ARC1" / "web-app"
        (wt_dir / "src" / "app" / "feature.tsx").write_text("export const Feature = () => null;\n", encoding="utf-8")
        _git(wt_dir, "add", ".")
        _git(wt_dir, "commit", "-m", "feat: add web feature")

        # Add an unrelated commit in orders-api to confirm it never leaks into changed_files
        (self.api_repo / "unrelated.go").write_text("package main\nfunc unrelated() {}\n", encoding="utf-8")
        _git(self.api_repo, "add", ".")
        _git(self.api_repo, "commit", "-m", "unrelated backend commit")

        proc = self._run_cli("archive", "--task", "TASK-ARC1", "--local-merge", "--json", cwd=self.ws)
        self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout}\nstderr={proc.stderr}")
        self.assertNotIn("Error:", proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["status"], "success")
        ops_pkg = payload["ops_readiness"]
        self.assertEqual(ops_pkg["service_id"], "web-app")
        self.assertTrue(any("feature.tsx" in fp for fp in ops_pkg["changed_files"]))
        self.assertFalse(any("orders-api" in fp or "unrelated.go" in fp for fp in ops_pkg["changed_files"]))

    def test_defect7_backlog_ingest_signals_rejects_invalid_source(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            observability_connectors._resolve_selected_sources(["local_files"])
        self.assertIn("local_files", str(ctx.exception))
        self.assertIn("files", str(ctx.exception))

        proc = self._run_cli("backlog", "ingest-signals", "--source", "local_files", "--json")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("invalid choice", proc.stderr.lower())
        self.assertIn("files", proc.stderr)

    def test_defect8_drift_and_security_task_scoping_and_timeout(self) -> None:
        self.assertTrue(self._spawn_in_ws("feat/task-ds1", "TASK-DS1", self.web_repo, service="web-app"))
        wt_dir = self.ws / ".ngpowers" / "workspaces" / "TASK-DS1" / "web-app"
        (wt_dir / "src" / "app" / "new_view.tsx").write_text("export const NewView = () => null;\n", encoding="utf-8")
        _git(wt_dir, "add", ".")
        _git(wt_dir, "commit", "-m", "feat: new view")

        # detect-drift --task scopes to web-app worktree only (orders-api is not scanned)
        proc_drift = self._run_cli("detect-drift", "--task", "TASK-DS1", "--diff", "--json", cwd=self.ws)
        self.assertEqual(proc_drift.returncode, 0, proc_drift.stderr)
        drift_data = json.loads(proc_drift.stdout)
        self.assertEqual(drift_data["scoped_components"], ["web-app"])
        self.assertTrue(any("frontend_spec.md" in r["spec_file"] for r in drift_data["results"]))
        self.assertFalse(any("orders-api" in r["spec_file"] for r in drift_data["results"]))

        # detect_all_spec_drift honors timeout budget
        with mock.patch("ngpowers.specs.detect_spec_drift.time.monotonic", side_effect=[0.0, 5.0, 10.0]):
            to_res = detect_spec_drift.detect_all_spec_drift(project_root=str(self.ws), timeout_seconds=1.0)
        self.assertEqual(to_res["status"], "timeout")

        # triage_security resolves task worktree and respects exhausted total timeout
        with mock.patch.dict(os.environ, {"PROJECT_ROOT": str(self.ws)}):
            targets, db_out = triage_security._resolve_security_targets(None, "TASK-DS1", self.db_path)
        self.assertEqual(db_out, os.path.abspath(self.db_path))
        self.assertEqual(targets, [str(wt_dir)])

        with mock.patch("ngpowers.quality.triage_security.time.monotonic", side_effect=[0.0, 5.0, 10.0]), \
             mock.patch.object(triage_security, "check_installed_tools", return_value={
                 "installed_scanners": ["owasp-scan"],
                 "missing_scanners": [],
                 "scanner_warnings": [],
             }):
            sec_res = triage_security.run_auto_security_triage(project_root=str(wt_dir), total_timeout=1)
        self.assertEqual(sec_res["overall_status"], "INCOMPLETE_COVERAGE")
        self.assertEqual(sec_res["timed_out_scanners"], ["owasp-scan"])
        self.assertEqual(sec_res["exit_code"], 2)


if __name__ == "__main__":
    unittest.main()

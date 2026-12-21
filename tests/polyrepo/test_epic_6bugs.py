#!/usr/bin/env python3
"""
Regression unit tests for the 6 NGPowers multi-repo epic bugs:
1. OWASP scanner scoping (target_dir/service/diff_only/files), PAN float/JSON FP fix,
   IGNORED_DIRS + security.exclude_paths, and state.db deduplication.
2. learn_context.py ignoring false_positive vulnerabilities for recommend_learn.
3. validate_plan.py polyglot path patterns (Rust, C#, YAML/K8s, Docker, PowerShell, .env).
4. Polyrepo archive_task.py & manage_worktree.py Pre-Archival Safety Gate + real commit_sha/changed_files.
5. detect_spec_drift.py O(1) batch git log per component + task-scoped drift check in validate_verify.py.
6. state_db.py CLI `update-phase --status` support and validation.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[2]
for rel_p in (
    ""
):
    abs_p = str(ROOT / rel_p)
    if abs_p not in sys.path:
        sys.path.insert(0, abs_p)

from ngpowers.sdlc import archive_task
from ngpowers.specs import detect_spec_drift
from ngpowers.sdlc import learn_context
import ngpowers.sdlc.worktree as manage_worktree
import ngpowers.mcp.server as mcp_server
import ngpowers.security.owasp_scan as security_owasp_scan
from ngpowers.core import state_db
from ngpowers.specs import validate_plan
from ngpowers.specs import validate_verify


def _git(repo_dir: Path, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo_dir),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _init_git_repo(
    repo_dir: Path,
    branch: str = "master",
    files: dict[str, str] | None = None,
    commit_date: str | None = None,
) -> str:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", branch], cwd=str(repo_dir), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo_dir), check=True)
    for rel, content in (files or {"README.md": "# init\n"}).items():
        fp = repo_dir / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")
    env = os.environ.copy()
    if commit_date:
        env["GIT_AUTHOR_DATE"] = commit_date
        env["GIT_COMMITTER_DATE"] = commit_date
    subprocess.run(["git", "add", "."], cwd=str(repo_dir), env=env, check=True, capture_output=True)
    subprocess.run(["git", "commit", "--no-verify", "-m", "init"], cwd=str(repo_dir), env=env, check=True, capture_output=True)
    return _git(repo_dir, "rev-parse", "--short", "HEAD").stdout.strip()


class TestPolyrepoEpic6Bugs(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_epic6_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ------------------------------------------------------------------
    # Bug 1: OWASP Scanner scoping, PAN FP, IGNORED_DIRS, exclude_paths, dedup
    # ------------------------------------------------------------------
    def test_bug1_pan_no_false_positives_on_floats_and_json_seeds(self) -> None:
        ws = self.tmp / "pan_fp"
        ws.mkdir(parents=True)

        # Fractional floats and unquoted/non-payment JSON numbers with valid Luhn digits (4532015112830366)
        (ws / "data" / "metrics.json").parent.mkdir(parents=True, exist_ok=True)
        (ws / "data" / "metrics.json").write_text(
            json.dumps(
                {
                    "ratio": 0.4532015112830366,
                    "price": 12.4532015112830366,
                    "timestamp_ns": 4532015112830366,
                    "seed_id": "4532015112830366",
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        (ws / "calc.py").write_text(
            "x = 0.4532015112830366\ny = 4532015112830366.75\n",
            encoding="utf-8",
        )

        res_clean = security_owasp_scan.scan_owasp_security(project_root=str(ws))
        pan_hits = [f for f in res_clean["findings"] if f["id"] == "CISO-A04-005"]
        self.assertEqual(pan_hits, [], f"Unexpected PAN false positives: {pan_hits}")
        self.assertEqual(res_clean["verdict"], "PASSED")

        # Real payment JSON string AND code PAN string MUST still be detected
        (ws / "data" / "leak.json").write_text(
            '{\n  "credit_card": "4532015112830366"\n}\n',
            encoding="utf-8",
        )
        (ws / "billing.py").write_text('PAN = "4532015112830366"\n', encoding="utf-8")

        res_leak = security_owasp_scan.scan_owasp_security(project_root=str(ws))
        pan_files = {f["file"] for f in res_leak["findings"] if f["id"] == "CISO-A04-005"}
        self.assertEqual(pan_files, {"data/leak.json", "billing.py"})

    def test_bug1_ignored_dirs_and_config_exclude_paths(self) -> None:
        ws = self.tmp / "excludes_ws"
        (ws / ".ngpowers").mkdir(parents=True)
        (ws / ".ngpowers" / "config.yml").write_text(
            yaml.safe_dump(
                {
                    "version": "2.0",
                    "security": {"exclude_paths": ["data/seeds/**", "generated/ignore_me.py"]},
                }
            ),
            encoding="utf-8",
        )
        fake_key = "AKIA" + "1234567890ABCDEF"
        for rel in (
            "target/debug/gen.rs",
            "target-linux/release/gen.rs",
            "artifacts/dump.py",
            "data/seeds/seed_cards.json",
            "generated/ignore_me.py",
        ):
            p = ws / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(f'token = "{fake_key}"\n', encoding="utf-8")

        res = security_owasp_scan.scan_owasp_security(project_root=str(ws))
        self.assertEqual(res["verdict"], "PASSED", res["findings"])
        self.assertEqual(res["vulnerabilities_count"], 0)

    def test_bug1_polyrepo_scoping_diff_only_and_db_deduplication(self) -> None:
        poly = self.tmp / "poly_sec"
        (poly / ".ngpowers").mkdir(parents=True)

        aws_secret = "AKIA" + "1234567890ABCDEF"
        legacy = poly / "legacy-svc"
        ui = poly / "ui-app"
        _init_git_repo(legacy, branch="master", files={"secret.py": f'AWS = "{aws_secret}"\n'})
        _init_git_repo(ui, branch="master", files={"src/app.ts": "export const ok = 1;\n"})

        (poly / ".ngpowers" / "config.yml").write_text(
            yaml.safe_dump(
                {
                    "version": "2.0",
                    "git": {"target_branch": "master"},
                    "components": {
                        "legacy-svc": {"path": "legacy-svc"},
                        "ui-app": {"path": "ui-app"},
                    },
                }
            ),
            encoding="utf-8",
        )

        # Create feature branch for TASK-43 ONLY in ui-app with a clean change
        self.assertEqual(_git(ui, "checkout", "-b", "feat/TASK-43").returncode, 0)
        (ui / "src" / "chart.ts").write_text("export const chart = true;\n", encoding="utf-8")
        self.assertEqual(_git(ui, "add", "src/chart.ts").returncode, 0)
        self.assertEqual(_git(ui, "commit", "--no-verify", "-m", "feat: chart").returncode, 0)

        db_path = str(poly / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_path)
        db.init_task("TASK-43", "feat/TASK-43")

        # diff_only=True scoped to TASK-43 must scan ONLY ui-app changed files and ignore legacy-svc
        res_diff = security_owasp_scan.scan_owasp_security(
            project_root=str(poly),
            task_id="TASK-43",
            db_path=db_path,
            diff_only=True,
        )
        self.assertEqual(res_diff["verdict"], "PASSED", res_diff)
        self.assertEqual(res_diff["scope"]["mode"], "diff_only")
        self.assertEqual(res_diff["scope"]["files_scanned"], 1)
        self.assertEqual(db.get_vulnerabilities("TASK-43"), [])

        # service="ui-app" and target_dir="ui-app" also ignore legacy-svc
        res_svc = security_owasp_scan.scan_owasp_security(project_root=str(poly), service="ui-app")
        self.assertEqual(res_svc["verdict"], "PASSED")
        res_dir = security_owasp_scan.scan_owasp_security(project_root=str(poly), target_dir="ui-app")
        self.assertEqual(res_dir["verdict"], "PASSED")

        # Introduce a real leak in ui-app, scan twice -> deduplicated in state.db
        (ui / "src" / "chart.ts").write_text(
            f'export const leak = "{aws_secret}";\n',
            encoding="utf-8",
        )
        res1 = security_owasp_scan.scan_owasp_security(
            project_root=str(poly),
            task_id="TASK-43",
            db_path=db_path,
            diff_only=True,
        )
        res2 = security_owasp_scan.scan_owasp_security(
            project_root=str(poly),
            task_id="TASK-43",
            db_path=db_path,
            diff_only=True,
        )
        self.assertEqual(res1["verdict"], "BLOCKED")
        self.assertEqual(res2["verdict"], "BLOCKED")
        vulns = db.get_vulnerabilities("TASK-43")
        self.assertEqual(len(vulns), 1, f"Expected deduplicated single row, got: {vulns}")

        # Explicit files scoping
        res_files = security_owasp_scan.scan_owasp_security(
            project_root=str(poly),
            files=["ui-app/src/app.ts"],
        )
        self.assertEqual(res_files["verdict"], "PASSED")
        self.assertEqual(res_files["scope"]["mode"], "explicit_files")

    def test_bug1_mcp_tool_forwards_scoping_args(self) -> None:
        import subprocess
        fake_res = subprocess.CompletedProcess(args=[], returncode=0, stdout="{}", stderr="")
        with mock.patch.object(mcp_server.subprocess, "run", return_value=fake_res) as mocked:
            mcp_server.ngpowers_cli(
                command="owasp-scan",
                args=["--task", "TASK-43", "--target-dir", "ui-app", "--service", "ui-app", "--diff-only"],
            )
            mocked.assert_called_once()
            cmd_list = mocked.call_args[0][0]
            self.assertIn("ngpowers.security.owasp_scan", cmd_list)
            self.assertIn("--task", cmd_list)
            self.assertIn("TASK-43", cmd_list)
            self.assertIn("--target-dir", cmd_list)
            self.assertIn("--service", cmd_list)
            self.assertIn("--diff-only", cmd_list)

        with mock.patch.object(mcp_server.subprocess, "run", return_value=fake_res) as mocked:
            mcp_server.ngpowers_cli(
                command="owasp-scan",
                args=["--task", "TASK-43", "--files", "ui-app/src/app.ts"],
            )
            cmd_list = mocked.call_args[0][0]
            self.assertIn("--files", cmd_list)
            self.assertIn("ui-app/src/app.ts", cmd_list)
            self.assertNotIn("--diff-only", cmd_list)

    # ------------------------------------------------------------------
    # Bug 2: learn_context.py ignores false_positive vulnerabilities
    # ------------------------------------------------------------------
    def test_bug2_learn_context_ignores_false_positive_vulnerabilities(self) -> None:
        proj = self.tmp / "learn_fp"
        (proj / ".ngpowers").mkdir(parents=True)
        db_path = str(proj / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_path)
        db.init_task("TASK-FP", "feat/TASK-FP")
        db.add_vulnerability("TASK-FP", "critical", "data/seeds/a.json", 10, "[CISO-A04-005] PAN float FP")
        db.add_vulnerability("TASK-FP", "critical", "data/seeds/b.json", 20, "[CISO-A04-005] PAN float FP 2")

        vulns = db.get_vulnerabilities("TASK-FP")
        db.mark_vulnerability_false_positive(vulns[0]["id"])
        db.mitigate_vulnerability(vulns[1]["id"], status="false_positive")

        # False positives must NOT trigger recommend_learn or block feature report
        ctx = learn_context.collect_learn_context(task_id="TASK-FP", project_root=str(proj), db_path=db_path)
        self.assertFalse(ctx["recommend_learn"], ctx)
        self.assertEqual(ctx["signals"], [])
        self.assertEqual(ctx["vulnerabilities"], [])
        self.assertEqual(ctx["false_positive_vulnerabilities_count"], 2)

        rep = db.get_feature_report("TASK-FP")["feature_report"]
        self.assertEqual(rep["gate_verdict"], "PASSED")
        self.assertEqual(rep["ciso_vulnerabilities"]["false_positive_count"], 2)

        # Adding a genuine mitigated vulnerability DOES trigger recommend_learn
        db.add_vulnerability("TASK-FP", "high", "api/auth.py", 5, "Real auth bypass fixed")
        real_id = db.get_vulnerabilities("TASK-FP", status="open")[0]["id"]
        db.mitigate_vulnerability(real_id, status="mitigated")

        ctx2 = learn_context.collect_learn_context(task_id="TASK-FP", project_root=str(proj), db_path=db_path)
        self.assertTrue(ctx2["recommend_learn"])
        self.assertEqual([s["kind"] for s in ctx2["signals"]], ["vulnerabilities_recorded"])
        self.assertEqual(len(ctx2["vulnerabilities"]), 1)

    # ------------------------------------------------------------------
    # Bug 3: validate_plan.py polyglot path patterns
    # ------------------------------------------------------------------
    def test_bug3_validate_plan_supports_polyglot_paths(self) -> None:
        base_template = """# Implementation Plan TASK-100

## Implementation Preparation
- Affected services: core

## Rollback Strategy
Revert commit via git revert.

## Checklist
- [x] Phase 0: Purpose
- [x] Phase 1: PRD
- [x] Phase 2: Plan
- [ ] Phase 3: Update {target_path}
- [ ] Phase 4: Verification
"""
        valid_targets = [
            "`crates/engine/lib.rs` and `Cargo.toml`",
            "`OrderService.csproj` and `Program.cs`",
            "`deploy/k8s/deployment.yaml`",
            "`docker-compose.yml` and `Dockerfile.prod`",
            "`.env.example`",
            "`scripts/bootstrap.ps1`",
            "`styles/theme.css` and `index.html`",
        ]
        for idx, target in enumerate(valid_targets):
            tdir = self.tmp / f"plan_{idx}"
            tdir.mkdir(parents=True)
            (tdir / "purpose.md").write_text("# Purpose\n", encoding="utf-8")
            (tdir / "prd.md").write_text("# PRD\n", encoding="utf-8")
            plan_file = tdir / "task.md"
            plan_file.write_text(base_template.format(target_path=target), encoding="utf-8")

            res = validate_plan.validate_plan(str(plan_file))
            self.assertTrue(res["passed"], f"Expected valid plan for {target}, got: {res}")

        # Negative test: plan with zero file paths must still fail
        bad_dir = self.tmp / "plan_bad"
        bad_dir.mkdir(parents=True)
        (bad_dir / "purpose.md").write_text("# Purpose\n", encoding="utf-8")
        (bad_dir / "prd.md").write_text("# PRD\n", encoding="utf-8")
        bad_plan = bad_dir / "task.md"
        bad_plan.write_text(base_template.format(target_path="some abstract module"), encoding="utf-8")
        res_bad = validate_plan.validate_plan(str(bad_plan))
        self.assertFalse(res_bad["passed"])
        self.assertTrue(any("target file paths" in i for i in res_bad["issues"]))

    # ------------------------------------------------------------------
    # Bug 4: Polyrepo Pre-Archival Safety Gate & OpsReadinessPackage SHA/files
    # ------------------------------------------------------------------
    def test_bug4_polyrepo_archive_gate_and_ops_readiness_repo_resolution(self) -> None:
        poly = self.tmp / "poly_archive"
        (poly / ".ngpowers").mkdir(parents=True)

        cicd = poly / "cicd"
        ui = poly / "ui-app"
        cicd_sha = _init_git_repo(cicd, branch="master", files={"pipeline.yml": "steps: []\n"})
        _init_git_repo(ui, branch="master", files={"src/index.ts": "export const v = 1;\n"})

        (poly / ".ngpowers" / "config.yml").write_text(
            yaml.safe_dump(
                {
                    "version": "2.0",
                    "git": {"target_branch": "master"},
                    "components": {
                        "cicd": {"path": "cicd", "target_branch": "master"},
                        "ui-app": {"path": "ui-app", "target_branch": "master"},
                    },
                }
            ),
            encoding="utf-8",
        )

        # Create polyrepo worktree for TASK-43 in ui-app
        wt_ui = poly / ".ngpowers" / "workspaces" / "TASK-43" / "ui-app"
        self.assertEqual(_git(ui, "worktree", "add", "-b", "feat/TASK-43", str(wt_ui)).returncode, 0)
        (wt_ui / "src" / "chart.ts").write_text("export const chart = 'dirty';\n", encoding="utf-8")

        # Register task & active artifact dir
        db_path = str(poly / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_path)
        db.init_task("TASK-43", "feat/TASK-43", artifact_dir="docs/active/TASK-43")
        art_dir = poly / "docs" / "active" / "TASK-43"
        art_dir.mkdir(parents=True)
        (art_dir / "task.md").write_text("# TASK-43\nTarget: ui-app/src/chart.ts\n", encoding="utf-8")

        # 1. Dirty worktree in child repo MUST block both direct verify_pre_archival_gate and archive_task
        gate_ok, gate_msg = manage_worktree.verify_pre_archival_gate("feat/TASK-43", repo_dir=str(poly))
        self.assertFalse(gate_ok, f"Expected dirty polyrepo gate failure, got: {gate_msg}")

        arch_fail = archive_task.archive_task("TASK-43", str(poly), db_path, force=False)
        self.assertEqual(arch_fail["status"], "error", arch_fail)
        self.assertIn("Pre-Archival Safety Gate failed", arch_fail["message"])
        self.assertTrue(art_dir.exists(), "Artifact dir must not be moved when safety gate fails")

        # 2. Commit changes in worktree -> archive_task merges branch into ui-app master & records ui-app SHA + files
        self.assertEqual(_git(wt_ui, "add", "src/chart.ts").returncode, 0)
        self.assertEqual(_git(wt_ui, "commit", "--no-verify", "-m", "feat: add chart").returncode, 0)

        arch_ok = archive_task.archive_task("TASK-43", str(poly), db_path, force=False)
        self.assertEqual(arch_ok["status"], "success", arch_ok)

        # Verify ui-app master actually merged feat/TASK-43
        is_merged = _git(ui, "merge-base", "--is-ancestor", "refs/heads/feat/TASK-43", "refs/heads/master")
        self.assertEqual(is_merged.returncode, 0, "Expected feat/TASK-43 to be merged into ui-app master")

        ui_head_sha = _git(ui, "rev-parse", "--short", "HEAD").stdout.strip()
        readiness = arch_ok.get("ops_readiness") or {}
        self.assertEqual(readiness.get("service_id"), "ui-app")
        self.assertEqual(readiness.get("commit_sha"), ui_head_sha)
        self.assertNotEqual(readiness.get("commit_sha"), cicd_sha)
        self.assertIn("ui-app/src/chart.ts", readiness.get("changed_files", []))

    # ------------------------------------------------------------------
    # Bug 5: detect_spec_drift O(1) git calls & validate_verify task scoping
    # ------------------------------------------------------------------
    def test_bug5_spec_drift_batch_git_and_validate_verify_scoping(self) -> None:
        poly = self.tmp / "poly_drift_perf"
        (poly / ".ngpowers").mkdir(parents=True)

        ui = poly / "ui-app"
        backend = poly / "backend-svc"

        # ui-app is clean (spec committed at same timestamp as code)
        _init_git_repo(
            ui,
            branch="master",
            files={
                "service_spec.md": "---\nservice: ui-app\n---\n# UI\n- [app.ts](file:///ui-app/src/app.ts)\n",
                "src/app.ts": "export const ok = 1;\n",
            },
            commit_date="2026-11-01T10:00:00Z",
        )

        # backend-svc has 12 source files, with 1 modified in a newer commit
        be_files = {
            "service_spec.md": "---\nservice: backend-svc\n---\n# Backend\n"
            + "\n".join(f"- [mod_{i}.py](file:///backend-svc/src/mod_{i}.py)" for i in range(12))
            + "\n",
        }
        for i in range(12):
            be_files[f"src/mod_{i}.py"] = f"VAL = {i}\n"
        _init_git_repo(backend, branch="master", files=be_files, commit_date="2026-11-01T10:00:00Z")

        (backend / "src" / "mod_7.py").write_text("VAL = 777\n", encoding="utf-8")
        env_later = os.environ.copy()
        env_later["GIT_AUTHOR_DATE"] = "2026-11-01T12:00:00Z"
        env_later["GIT_COMMITTER_DATE"] = "2026-11-01T12:00:00Z"
        self.assertEqual(_git(backend, "add", "src/mod_7.py", env=env_later).returncode, 0)
        self.assertEqual(_git(backend, "commit", "--no-verify", "-m", "update mod_7", env=env_later).returncode, 0)

        (poly / ".ngpowers" / "config.yml").write_text(
            yaml.safe_dump(
                {
                    "version": "2.0",
                    "git": {"target_branch": "master"},
                    "components": {
                        "ui-app": {"path": "ui-app", "spec": "service_spec.md"},
                        "backend-svc": {"path": "backend-svc", "spec": "service_spec.md"},
                    },
                }
            ),
            encoding="utf-8",
        )

        # Verify batch git optimization: <= 3 git subprocess calls for 12 source files (O(1), NOT O(N))
        real_run = detect_spec_drift.subprocess.run
        git_call_count = 0

        def _counting_run(*args, **kwargs):
            nonlocal git_call_count
            cmd = args[0] if args else kwargs.get("args", [])
            if isinstance(cmd, (list, tuple)) and cmd and cmd[0] == "git":
                git_call_count += 1
            return real_run(*args, **kwargs)

        with mock.patch.object(detect_spec_drift.subprocess, "run", side_effect=_counting_run):
            comp_res = detect_spec_drift.check_spec_drift_for_component(
                str(backend / "service_spec.md"), str(poly)
            )
        self.assertLessEqual(git_call_count, 3, f"Expected O(1) git calls, got {git_call_count}")
        self.assertTrue(comp_res["has_drift"])
        self.assertEqual(comp_res["newer_code_files"], ["backend-svc/src/mod_7.py"])

        # Prepare TASK-43 scoped to clean ui-app -> validate_verify must NOT emit unrelated backend-svc drift warning
        self.assertEqual(_git(ui, "checkout", "-b", "feat/TASK-43").returncode, 0)
        db_path = str(poly / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_path)
        db.init_task("TASK-43", "feat/TASK-43", artifact_dir="docs/active/TASK-43")
        art43 = poly / "docs" / "active" / "TASK-43"
        art43.mkdir(parents=True)
        for fn in ("purpose.md", "prd.md", "walkthrough.md"):
            (art43 / fn).write_text(f"# {fn}\n", encoding="utf-8")
        (art43 / "task.md").write_text("# TASK-43\n- [x] Update ui-app/src/app.ts\n", encoding="utf-8")

        v43 = validate_verify.validate_verify("TASK-43", str(poly), db_path)
        self.assertTrue(v43["passed"], v43)
        self.assertNotIn("drift_warning", v43, f"Unexpected unrelated drift warning: {v43}")

        # Prepare TASK-44 scoped to drifted backend-svc -> validate_verify MUST emit drift warning
        self.assertEqual(_git(backend, "checkout", "-b", "feat/TASK-44").returncode, 0)
        db.init_task("TASK-44", "feat/TASK-44", artifact_dir="docs/active/TASK-44")
        art44 = poly / "docs" / "active" / "TASK-44"
        art44.mkdir(parents=True)
        for fn in ("purpose.md", "prd.md", "walkthrough.md"):
            (art44 / fn).write_text(f"# {fn}\n", encoding="utf-8")
        (art44 / "task.md").write_text("# TASK-44\n- [x] Update backend-svc/src/mod_7.py\n", encoding="utf-8")

        v44 = validate_verify.validate_verify("TASK-44", str(poly), db_path)
        self.assertTrue(v44["passed"], v44)
        self.assertIn("drift_warning", v44)
        self.assertIn("1 component(s)", v44["drift_warning"])

    # ------------------------------------------------------------------
    # Bug 6: CLI `state_db.py update-phase --status`
    # ------------------------------------------------------------------
    def test_bug6_state_db_cli_update_phase_status(self) -> None:
        proj = self.tmp / "state_cli"
        (proj / ".ngpowers").mkdir(parents=True)
        db_path = str(proj / ".ngpowers" / "state.db")
        db = state_db.StateDB(db_path)
        db.init_task("TASK-43", "feat/TASK-43")

        script_path = str(ROOT / "ngpowers" / "core" / "state_db.py")
        cp_ok = subprocess.run(
            [
                sys.executable,
                script_path,
                "--db",
                db_path,
                "update-phase",
                "--task",
                "TASK-43",
                "--phase",
                "4",
                "--status",
                "verify_done",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(cp_ok.returncode, 0, cp_ok.stderr)
        payload = json.loads(cp_ok.stdout)
        self.assertEqual(payload["status"], "success")
        self.assertEqual(payload["task_status"], "verify_done")

        st = db.get_task_status("TASK-43")
        self.assertEqual(st["current_phase"], 4)
        self.assertEqual(st["status"], "verify_done")

        # Invalid status must be rejected by CLI validation
        cp_bad = subprocess.run(
            [
                sys.executable,
                script_path,
                "--db",
                db_path,
                "update-phase",
                "--task",
                "TASK-43",
                "--phase",
                "4",
                "--status",
                "invalid_status_xyz",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertNotEqual(cp_bad.returncode, 0)
        self.assertIn("invalid choice", cp_bad.stderr.lower())


if __name__ == "__main__":
    unittest.main()

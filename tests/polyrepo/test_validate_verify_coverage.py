"""Unit tests for polyrepo coverage and diff-coverage resolution in validate_verify."""

from __future__ import annotations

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

from ngpowers.core.state_db import StateDB
from ngpowers.quality import enforce_test_coverage, qa_verdict
from ngpowers.specs import validate_verify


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
    _git(repo_dir, "commit", "--no-verify", "-m", "init")


def _write_task_artifacts(poly_root: Path, task_id: str, body: str = "done") -> str:
    art_rel = f"docs/active/{task_id}"
    art_dir = poly_root / art_rel
    art_dir.mkdir(parents=True, exist_ok=True)
    for fn in ("purpose.md", "prd.md", "walkthrough.md"):
        (art_dir / fn).write_text(f"# {fn}\n\n{body}\n", encoding="utf-8")
    (art_dir / "task.md").write_text(f"# {task_id}\n- [x] Complete implementation\n", encoding="utf-8")
    return art_rel


def _write_poly_config(poly_root: Path, min_diff_coverage: float = 80.0, target_branch: str = "master") -> None:
    cfg_dir = poly_root / ".ngpowers"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cfg = {
        "version": "2.0",
        "git": {"target_branch": target_branch},
        "verify": {
            "require_coverage_report": True,
            "enforce_diff_coverage": True,
            "min_diff_coverage": min_diff_coverage,
            "min_test_coverage": 50.0,
            "require_verify_handoffs": False,
        },
        "components": {
            "web-ui": {"path": "web-ui", "spec": "service_spec.md"},
            "orders-api": {"path": "orders-api", "spec": "service_spec.md"},
        },
    }
    (cfg_dir / "config.yml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")


def _write_lcov(target_dir: Path, rel_file: str, line_hits: dict[int, int]) -> None:
    cov_path = target_dir / ".ngpowers" / "cache" / "coverage" / "lcov.info"
    cov_path.parent.mkdir(parents=True, exist_ok=True)
    lf = len(line_hits)
    lh = sum(1 for v in line_hits.values() if v > 0)
    lines = [f"SF:{rel_file}"]
    for ln, hits in sorted(line_hits.items()):
        lines.append(f"DA:{ln},{hits}")
    lines.extend([f"LF:{lf}", f"LH:{lh}", "end_of_record", ""])
    cov_path.write_text("\n".join(lines), encoding="utf-8")


def _write_coverage_xml(target_dir: Path, rel_file: str, line_hits: dict[int, int], line_rate: float = 0.85) -> None:
    cov_path = target_dir / ".ngpowers" / "cache" / "coverage" / "coverage.xml"
    cov_path.parent.mkdir(parents=True, exist_ok=True)
    line_nodes = "\n".join(
        f'        <line number="{ln}" hits="{hits}"/>' for ln, hits in sorted(line_hits.items())
    )
    xml = (
        '<?xml version="1.0" ?>\n'
        f'<coverage line-rate="{line_rate:.2f}">\n'
        '  <packages><package name="orders"><classes>\n'
        f'    <class filename="{rel_file}">\n'
        '      <lines>\n'
        f"{line_nodes}\n"
        '      </lines>\n'
        '    </class>\n'
        '  </classes></package></packages>\n'
        '</coverage>\n'
    )
    cov_path.write_text(xml, encoding="utf-8")


class TestValidateVerifyPolyrepoCoverage(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ngp_vv_poly_cov_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _create_worktree(self, poly_root: Path, repo_dir: Path, task_id: str, comp: str, branch: str) -> Path:
        wt_dir = poly_root / ".ngpowers" / "workspaces" / task_id / comp
        wt_dir.parent.mkdir(parents=True, exist_ok=True)
        _git(repo_dir, "worktree", "add", "-b", branch, str(wt_dir), "master")
        return wt_dir

    def test_single_worktree_resolves_coverage_report_and_git_diff(self) -> None:
        poly = self.tmp / "demo-poly"
        _write_poly_config(poly, min_diff_coverage=80.0, target_branch="master")
        web_repo = poly / "web-ui"
        _init_repo(
            web_repo,
            {
                "src/calc.ts": "export function total(a: number, b: number) {\n  return a + b;\n}\n",
                "service_spec.md": "# web-ui\n- [calc.ts](file:///web-ui/src/calc.ts)\n",
            },
            branch="master",
        )
        # Ensure polyrepo root has no .git directory
        self.assertFalse((poly / ".git").exists())

        wt_web = self._create_worktree(poly, web_repo, "TASK-301", "web-ui", "feat/TASK-301")
        (wt_web / "src" / "calc.ts").write_text(
            "export function total(a: number, b: number) {\n  const sum = a + b;\n  return sum;\n}\n",
            encoding="utf-8",
        )
        _git(wt_web, "add", "src/calc.ts")
        _git(wt_web, "commit", "--no-verify", "-m", "update calc")

        # Put stale reports in root cache and main repo dir; neither should satisfy the active worktree
        _write_lcov(poly, "src/calc.ts", {2: 1, 3: 1})
        _write_lcov(web_repo, "src/calc.ts", {2: 1, 3: 1})

        db_path = str(poly / ".ngpowers" / "state.db")
        db = StateDB(db_path)
        art_rel = _write_task_artifacts(poly, "TASK-301", "Updated web-ui calc helper.")
        db.init_task("TASK-301", "feat/TASK-301", artifact_dir=art_rel)
        db.register_task_worktree(
            task_id="TASK-301",
            repo_dir="web-ui",
            component="web-ui",
            branch_name="feat/TASK-301",
            worktree_path=os.path.relpath(str(wt_web), str(poly)),
        )

        # 1. No report inside worktree -> blocked naming web-ui
        missing_res = validate_verify.validate_verify("TASK-301", str(poly), db_path)
        self.assertFalse(missing_res["passed"], missing_res)
        self.assertTrue(
            any("web-ui" in issue and "require_coverage_report" in issue for issue in missing_res["issues"]),
            missing_res,
        )

        # 2. Low diff coverage (1/2 = 50% < 80%) inside worktree -> blocked by Diff Coverage Gate
        _write_lcov(wt_web, "src/calc.ts", {2: 1, 3: 0})
        low_res = validate_verify.validate_verify("TASK-301", str(poly), db_path)
        self.assertFalse(low_res["passed"], low_res)
        self.assertEqual(low_res["diff_coverage"]["percentage"], 50.0)
        self.assertEqual(low_res["diff_coverage"]["covered_lines"], 1)
        self.assertEqual(low_res["diff_coverage"]["total_lines"], 2)
        self.assertTrue(
            any("Diff Coverage Gate blocked: 50.0% < 80.0%" in issue for issue in low_res["issues"]),
            low_res,
        )

        # 3. Full diff coverage (2/2 = 100%) inside worktree -> passes
        _write_lcov(wt_web, "src/calc.ts", {2: 2, 3: 2})
        ok_res = validate_verify.validate_verify("TASK-301", str(poly), db_path)
        self.assertTrue(ok_res["passed"], ok_res)
        self.assertEqual(ok_res["diff_coverage"]["percentage"], 100.0)
        self.assertEqual(ok_res["coverage_targets"][0]["label"], "web-ui")
        self.assertEqual(ok_res["coverage_targets"][0]["measurement_type"], "measured_report")

    def test_multi_component_worktrees_aggregate_diff_coverage_and_flag_missing_report(self) -> None:
        poly = self.tmp / "demo-poly-multi"
        _write_poly_config(poly, min_diff_coverage=80.0, target_branch="master")
        web_repo = poly / "web-ui"
        api_repo = poly / "orders-api"
        _init_repo(
            web_repo,
            {
                "src/view.ts": "export function label() {\n  return 'a';\n}\n",
                "service_spec.md": "# web-ui\n",
            },
            branch="master",
        )
        _init_repo(
            api_repo,
            {
                "app/orders.py": "def price(x):\n    return x\n",
                "service_spec.md": "# orders-api\n",
            },
            branch="master",
        )

        wt_web = self._create_worktree(poly, web_repo, "TASK-302", "web-ui", "feat/TASK-302")
        wt_api = self._create_worktree(poly, api_repo, "TASK-302", "orders-api", "feat/TASK-302")

        # 2 changed lines in web-ui
        (wt_web / "src" / "view.ts").write_text(
            "export function label() {\n  const prefix = 'ord';\n  return prefix;\n}\n",
            encoding="utf-8",
        )
        _git(wt_web, "add", "src/view.ts")
        _git(wt_web, "commit", "--no-verify", "-m", "update view")

        # 4 changed lines in orders-api
        (wt_api / "app" / "orders.py").write_text(
            "def price(x):\n    if x < 0:\n        return 0\n    tax = x * 0.1\n    return x + tax\n",
            encoding="utf-8",
        )
        _git(wt_api, "add", "app/orders.py")
        _git(wt_api, "commit", "--no-verify", "-m", "update price")

        db_path = str(poly / ".ngpowers" / "state.db")
        db = StateDB(db_path)
        art_rel = _write_task_artifacts(poly, "TASK-302", "Updated web-ui and orders-api.")
        db.init_task("TASK-302", "feat/TASK-302", artifact_dir=art_rel)
        db.register_task_worktree(
            task_id="TASK-302",
            repo_dir=str(web_repo),
            component="web-ui",
            branch_name="feat/TASK-302",
            worktree_path=str(wt_web),
        )
        db.register_task_worktree(
            task_id="TASK-302",
            repo_dir=str(api_repo),
            component="orders-api",
            branch_name="feat/TASK-302",
            worktree_path=str(wt_api),
        )

        # 1. Only web-ui has a report -> orders-api missing report must NOT be masked
        _write_lcov(wt_web, "src/view.ts", {2: 1, 3: 1})
        partial_res = validate_verify.validate_verify("TASK-302", str(poly), db_path)
        self.assertFalse(partial_res["passed"], partial_res)
        self.assertEqual(partial_res["diff_coverage"]["percentage"], 100.0)
        self.assertTrue(
            any("orders-api" in issue and "require_coverage_report" in issue for issue in partial_res["issues"]),
            partial_res,
        )

        # 2. Both have reports, weighted diff coverage = (2 + 1) / (2 + 4) = 50.0% < 80.0% -> blocked
        _write_coverage_xml(wt_api, "app/orders.py", {2: 1, 3: 0, 4: 0, 5: 0}, line_rate=0.50)
        weighted_fail = validate_verify.validate_verify("TASK-302", str(poly), db_path)
        self.assertFalse(weighted_fail["passed"], weighted_fail)
        self.assertEqual(weighted_fail["diff_coverage"]["covered_lines"], 3)
        self.assertEqual(weighted_fail["diff_coverage"]["total_lines"], 6)
        self.assertEqual(weighted_fail["diff_coverage"]["percentage"], 50.0)
        self.assertEqual(weighted_fail["diff_coverage"]["uncovered_lines"]["orders-api/app/orders.py"], [3, 4, 5])

        # 3. Both have reports, weighted diff coverage = (2 + 4) / (2 + 4) = 100.0% -> passes
        _write_coverage_xml(wt_api, "app/orders.py", {2: 2, 3: 1, 4: 2, 5: 2}, line_rate=0.95)
        weighted_ok = validate_verify.validate_verify("TASK-302", str(poly), db_path)
        self.assertTrue(weighted_ok["passed"], weighted_ok)
        self.assertEqual(weighted_ok["diff_coverage"]["covered_lines"], 6)
        self.assertEqual(weighted_ok["diff_coverage"]["total_lines"], 6)
        self.assertEqual(weighted_ok["diff_coverage"]["percentage"], 100.0)
        self.assertEqual(len(weighted_ok["coverage_targets"]), 2)

    def test_polyrepo_branch_fallback_without_active_worktrees(self) -> None:
        poly = self.tmp / "demo-poly-fallback"
        _write_poly_config(poly, min_diff_coverage=75.0, target_branch="master")
        api_repo = poly / "orders-api"
        _init_repo(
            api_repo,
            {
                "app/billing.py": "def fee(x):\n    return x\n",
                "service_spec.md": "# orders-api\n",
            },
            branch="master",
        )
        _git(api_repo, "checkout", "-b", "feat/TASK-303")
        (api_repo / "app" / "billing.py").write_text(
            "def fee(x):\n    rate = 0.05\n    return x * rate\n",
            encoding="utf-8",
        )
        _git(api_repo, "add", "app/billing.py")
        _git(api_repo, "commit", "--no-verify", "-m", "add rate")
        _write_coverage_xml(api_repo, "app/billing.py", {2: 1, 3: 1}, line_rate=0.90)

        db_path = str(poly / ".ngpowers" / "state.db")
        db = StateDB(db_path)
        art_rel = _write_task_artifacts(poly, "TASK-303", "Updated orders-api billing.")
        db.init_task("TASK-303", "feat/TASK-303", artifact_dir=art_rel)

        res = validate_verify.validate_verify("TASK-303", str(poly), db_path)
        self.assertTrue(res["passed"], res)
        self.assertEqual(res["diff_coverage"]["percentage"], 100.0)
        self.assertEqual(res["diff_coverage"]["threshold"], 75.0)
        self.assertEqual(res["coverage_targets"][0]["label"], "orders-api")

    def test_measure_coverage_for_targets_uses_root_config_thresholds_and_empty_fallback(self) -> None:
        poly = self.tmp / "demo-poly-helper"
        _write_poly_config(poly, min_diff_coverage=65.0, target_branch="master")
        api_repo = poly / "orders-api"
        _init_repo(
            api_repo,
            {
                "app/core.py": "def run():\n    return 1\n",
            },
            branch="master",
        )
        _git(api_repo, "checkout", "-b", "feat/TASK-304")
        (api_repo / "app" / "core.py").write_text(
            "def run():\n    val = 2\n    return val\n",
            encoding="utf-8",
        )
        _git(api_repo, "add", "app/core.py")
        _git(api_repo, "commit", "--no-verify", "-m", "change run")
        _write_coverage_xml(api_repo, "app/core.py", {2: 1, 3: 1}, line_rate=0.80)

        # Single target without explicit base_ref should still resolve threshold and branch via config_root
        target_res = enforce_test_coverage.measure_coverage_for_targets(
            str(poly),
            [{"path": str(api_repo), "component": "orders-api"}],
            run_python_tests=False,
        )
        self.assertEqual(target_res["threshold"], 50.0)
        self.assertEqual(target_res["diff_coverage"]["threshold"], 65.0)
        self.assertTrue(target_res["diff_coverage"]["available"])
        self.assertEqual(target_res["diff_coverage"]["percentage"], 100.0)

        # Empty targets falls back to measuring project_root directly
        empty_res = enforce_test_coverage.measure_coverage_for_targets(
            str(poly),
            [],
            run_python_tests=False,
        )
        self.assertEqual(empty_res["measurement_type"], "heuristic_file_ratio")
        self.assertFalse(empty_res["diff_coverage"]["available"])

    def test_contract_diff_and_qa_verdict_parity_in_polyrepo_worktree(self) -> None:
        poly = self.tmp / "demo-poly-contract"
        _write_poly_config(poly, min_diff_coverage=80.0, target_branch="master")
        # Enable strict contract diff so untested endpoints block validate_verify too
        cfg_p = poly / ".ngpowers" / "config.yml"
        cfg_data = yaml.safe_load(cfg_p.read_text(encoding="utf-8"))
        cfg_data["verify"]["enforce_contract_diff"] = "strict"
        cfg_p.write_text(yaml.safe_dump(cfg_data, sort_keys=False), encoding="utf-8")

        api_repo = poly / "orders-api"
        _init_repo(
            api_repo,
            {
                "openapi.yaml": (
                    "openapi: 3.0.3\n"
                    "info:\n  title: Orders API\n  version: 1.0.0\n"
                    "paths:\n"
                    "  /api/v1/orders:\n"
                    "    get:\n"
                    "      responses:\n        '200': { description: ok }\n"
                ),
                "app/orders.py": "def list_orders():\n    return []\n",
                "service_spec.md": "# orders-api\n",
            },
            branch="master",
        )
        wt_api = self._create_worktree(poly, api_repo, "TASK-305", "orders-api", "feat/TASK-305")
        (wt_api / "openapi.yaml").write_text(
            "openapi: 3.0.3\n"
            "info:\n  title: Orders API\n  version: 1.0.0\n"
            "paths:\n"
            "  /api/v1/orders:\n"
            "    get:\n"
            "      responses:\n        '200': { description: ok }\n"
            "  /api/v1/refunds:\n"
            "    post:\n"
            "      responses:\n        '201': { description: created }\n",
            encoding="utf-8",
        )
        (wt_api / "app" / "orders.py").write_text(
            "def list_orders():\n    return ['ok']\n",
            encoding="utf-8",
        )
        _git(wt_api, "add", "openapi.yaml", "app/orders.py")
        _git(wt_api, "commit", "--no-verify", "-m", "add refunds endpoint")
        _write_coverage_xml(wt_api, "app/orders.py", {2: 1}, line_rate=0.95)

        db_path = str(poly / ".ngpowers" / "state.db")
        db = StateDB(db_path)
        art_rel = _write_task_artifacts(poly, "TASK-305", "Added refunds endpoint.")
        db.init_task("TASK-305", "feat/TASK-305", artifact_dir=art_rel)
        db.register_task_worktree(
            task_id="TASK-305",
            repo_dir="orders-api",
            component="orders-api",
            branch_name="feat/TASK-305",
            worktree_path=os.path.relpath(str(wt_api), str(poly)),
        )
        db.close()

        # 1. Both validate_verify and qa_verdict detect untested contract endpoint in worktree
        vv_fail = validate_verify.validate_verify("TASK-305", str(poly), db_path)
        self.assertFalse(vv_fail["passed"], vv_fail)
        self.assertEqual(vv_fail["contract_diff"]["untested_count"], 1)

        qv_fail = qa_verdict.build_qa_verdict(project_root=str(poly), task_id="TASK-305", db_path=db_path)
        self.assertEqual(qv_fail["verdict"], "BLOCKED", qv_fail)
        self.assertEqual(qv_fail["handoff_payload"]["metrics"]["coverageSource"], "measured")
        self.assertEqual(qv_fail["handoff_payload"]["metrics"]["diffCoveragePct"], 100.0)
        self.assertIn("ContractDiff:1untested", qv_fail["handoff_payload"]["blockers"])

        # 2. Add a real test covering the contract path -> both pass
        test_file = wt_api / "tests" / "test_refunds.py"
        test_file.parent.mkdir(parents=True, exist_ok=True)
        test_file.write_text(
            "import unittest\n"
            "class TestRefunds(unittest.TestCase):\n"
            "    def test_post_refunds(self):\n"
            "        path = '/api/v1/refunds'\n"
            "        self.assertEqual(path, '/api/v1/refunds')\n",
            encoding="utf-8",
        )
        _git(wt_api, "add", "tests/test_refunds.py")
        _git(wt_api, "commit", "--no-verify", "-m", "add refunds test")

        vv_ok = validate_verify.validate_verify("TASK-305", str(poly), db_path)
        self.assertTrue(vv_ok["passed"], vv_ok)
        self.assertEqual(vv_ok["contract_diff"]["untested_count"], 0)

        qv_ok = qa_verdict.build_qa_verdict(project_root=str(poly), task_id="TASK-305", db_path=db_path)
        self.assertEqual(qv_ok["verdict"], "PASSED", qv_ok)

        # 3. Missing report inside worktree -> qa_verdict blocks with CoverageReportMissing:orders-api
        (wt_api / ".ngpowers" / "cache" / "coverage" / "coverage.xml").unlink()
        qv_missing = qa_verdict.build_qa_verdict(project_root=str(poly), task_id="TASK-305", db_path=db_path)
        self.assertEqual(qv_missing["verdict"], "BLOCKED", qv_missing)
        self.assertIn("CoverageReportMissing:orders-api", qv_missing["handoff_payload"]["blockers"])

    def test_qa_verdict_detects_dishonest_test_inside_polyrepo_worktree(self) -> None:
        poly = self.tmp / "demo-poly-honesty-qv"
        _write_poly_config(poly, min_diff_coverage=80.0, target_branch="master")
        api_repo = poly / "orders-api"
        _init_repo(
            api_repo,
            {"app/service.py": "def run():\n    return 1\n", "service_spec.md": "# orders-api\n"},
            branch="master",
        )
        wt_api = self._create_worktree(poly, api_repo, "TASK-306", "orders-api", "feat/TASK-306")
        (wt_api / "app" / "service.py").write_text("def run():\n    return 2\n", encoding="utf-8")
        (wt_api / "tests").mkdir(parents=True, exist_ok=True)
        (wt_api / "tests" / "test_service.py").write_text(
            "import unittest\nclass T(unittest.TestCase):\n    def test_empty(self):\n        _ = 1\n",
            encoding="utf-8",
        )
        _git(wt_api, "add", "-A")
        _git(wt_api, "commit", "--no-verify", "-m", "add dishonest test")
        _write_coverage_xml(wt_api, "app/service.py", {2: 1}, line_rate=0.90)

        db_path = str(poly / ".ngpowers" / "state.db")
        db = StateDB(db_path)
        art_rel = _write_task_artifacts(poly, "TASK-306", "Updated service.")
        db.init_task("TASK-306", "feat/TASK-306", artifact_dir=art_rel)
        db.register_task_worktree(
            task_id="TASK-306",
            repo_dir="orders-api",
            component="orders-api",
            branch_name="feat/TASK-306",
            worktree_path=os.path.relpath(str(wt_api), str(poly)),
        )
        db.close()

        qv = qa_verdict.build_qa_verdict(project_root=str(poly), task_id="TASK-306", db_path=db_path)
        self.assertEqual(qv["verdict"], "BLOCKED", qv)
        self.assertTrue(
            any(b.startswith("TestHonesty:") for b in qv["handoff_payload"]["blockers"]),
            qv["handoff_payload"]["blockers"],
        )

    def test_spec_drift_uses_worktree_overrides_and_resolves_worktree_links(self) -> None:
        poly = self.tmp / "demo-poly-drift-wt"
        _write_poly_config(poly, min_diff_coverage=80.0, target_branch="master")
        cfg_p = poly / ".ngpowers" / "config.yml"
        cfg_data = yaml.safe_load(cfg_p.read_text(encoding="utf-8"))
        cfg_data["verify"]["strict_spec_drift"] = True
        cfg_p.write_text(yaml.safe_dump(cfg_data, sort_keys=False), encoding="utf-8")

        web_repo = poly / "web-ui"
        _init_repo(
            web_repo,
            {
                "src/app.ts": "export const app = 1;\n",
                "service_spec.md": "# web-ui\n- [app.ts](file:///web-ui/src/app.ts)\n",
            },
            branch="master",
        )
        wt_web = self._create_worktree(poly, web_repo, "TASK-307", "web-ui", "feat/TASK-307")
        (wt_web / "src" / "new_mod.ts").write_text("export const mod = 42;\n", encoding="utf-8")
        _git(wt_web, "add", "src/new_mod.ts")
        _git(wt_web, "commit", "--no-verify", "-m", "add new_mod without spec")
        _write_lcov(wt_web, "src/new_mod.ts", {1: 1})

        db_path = str(poly / ".ngpowers" / "state.db")
        db = StateDB(db_path)
        art_rel = _write_task_artifacts(poly, "TASK-307", "Added web-ui new_mod.")
        db.init_task("TASK-307", "feat/TASK-307", artifact_dir=art_rel)
        db.register_task_worktree(
            task_id="TASK-307",
            repo_dir="web-ui",
            component="web-ui",
            branch_name="feat/TASK-307",
            worktree_path=os.path.relpath(str(wt_web), str(poly)),
        )
        db.close()

        # 1. Main repo is clean, worktree added src/new_mod.ts without updating spec -> strict drift blocks
        drift_blocked = validate_verify.validate_verify("TASK-307", str(poly), db_path)
        self.assertFalse(drift_blocked["passed"], drift_blocked)
        self.assertTrue(
            any("Spec Drift Warning" in issue for issue in drift_blocked["issues"]),
            drift_blocked,
        )

        # 2. Update service_spec.md inside worktree linking new_mod.ts -> resolves cleanly & passes
        (wt_web / "service_spec.md").write_text(
            "# web-ui\n"
            "- [app.ts](file:///web-ui/src/app.ts)\n"
            "- [new_mod.ts](file:///web-ui/src/new_mod.ts)\n",
            encoding="utf-8",
        )
        _git(wt_web, "add", "service_spec.md")
        _git(wt_web, "commit", "--no-verify", "-m", "update spec for new_mod")

        drift_ok = validate_verify.validate_verify("TASK-307", str(poly), db_path)
        self.assertTrue(drift_ok["passed"], drift_ok)
        self.assertNotIn("drift_warning", drift_ok)

    def test_relative_worktree_paths_from_other_cwd_and_custom_target_branch(self) -> None:
        poly = self.tmp / "demo-poly-relcwd"
        other_cwd = self.tmp / "other-cwd"
        other_cwd.mkdir(parents=True, exist_ok=True)
        _write_poly_config(poly, min_diff_coverage=80.0, target_branch="develop")

        api_repo = poly / "orders-api"
        _init_repo(
            api_repo,
            {"app/calc.py": "def val():\n    return 1\n", "service_spec.md": "# orders-api\n"},
            branch="develop",
        )
        wt_dir = poly / ".ngpowers" / "workspaces" / "TASK-308" / "orders-api"
        wt_dir.parent.mkdir(parents=True, exist_ok=True)
        _git(api_repo, "worktree", "add", "-b", "feat/TASK-308", str(wt_dir), "develop")
        (wt_dir / "app" / "calc.py").write_text("def val():\n    return 2\n", encoding="utf-8")
        _git(wt_dir, "add", "app/calc.py")
        _git(wt_dir, "commit", "--no-verify", "-m", "update val")
        _write_coverage_xml(wt_dir, "app/calc.py", {2: 1}, line_rate=0.90)

        db_path = str(poly / ".ngpowers" / "state.db")
        db = StateDB(db_path)
        art_rel = _write_task_artifacts(poly, "TASK-308", "Updated calc.")
        db.init_task("TASK-308", "feat/TASK-308", artifact_dir=art_rel)
        db.register_task_worktree(
            task_id="TASK-308",
            repo_dir="orders-api",
            component="orders-api",
            branch_name="feat/TASK-308",
            worktree_path=".ngpowers/workspaces/TASK-308/orders-api",
        )
        db.close()

        honesty_calls: list[tuple[str, str]] = []
        trace_calls: list[dict] = []

        def _fake_honesty(root, exclude, diff_only=False, base_ref=""):
            honesty_calls.append((os.path.abspath(root), base_ref))
            return {"passed": True, "scan_mode": "diff", "total_violations": 0, "by_rule": {}}

        class _FakeReport:
            summary = {"total_scenarios": 0}
            items: list = []

        def _fake_build_matrix(self_eng, **kwargs):
            trace_calls.append(kwargs)
            return _FakeReport()

        prev_cwd = os.getcwd()
        try:
            os.chdir(str(other_cwd))
            with (
                mock.patch("ngpowers.quality.validate_test_honesty.run_audit", side_effect=_fake_honesty),
                mock.patch("ngpowers.specs.traceability_engine.TraceabilityEngine.build_matrix", new=_fake_build_matrix),
            ):
                res = validate_verify.validate_verify("TASK-308", str(poly), db_path)
        finally:
            os.chdir(prev_cwd)

        self.assertTrue(res["passed"], res)
        self.assertEqual(honesty_calls, [(os.path.abspath(str(wt_dir)), "develop")])
        self.assertEqual(len(trace_calls), 1)
        ov = trace_calls[0]["worktree_overrides"]
        self.assertEqual(ov[0]["worktree_path"], os.path.abspath(str(wt_dir)))
        self.assertEqual(ov[0]["repo_dir"], os.path.abspath(str(api_repo)))

    def test_multiple_cobertura_xml_files_are_merged(self) -> None:
        proj = self.tmp / "multi-cobertura"
        cov_a = proj / ".ngpowers" / "cache" / "coverage" / "guid-a" / "coverage.cobertura.xml"
        cov_b = proj / ".ngpowers" / "cache" / "coverage" / "guid-b" / "coverage.cobertura.xml"
        cov_a.parent.mkdir(parents=True, exist_ok=True)
        cov_b.parent.mkdir(parents=True, exist_ok=True)

        cov_a.write_text(
            '<?xml version="1.0" ?>\n'
            '<coverage line-rate="0.50" lines-covered="1" lines-valid="2">\n'
            '  <packages><package name="a"><classes>\n'
            '    <class filename="src/a.cs"><lines>\n'
            '      <line number="1" hits="1"/><line number="2" hits="0"/>\n'
            '    </lines></class>\n'
            '  </classes></package></packages>\n'
            '</coverage>\n',
            encoding="utf-8",
        )
        cov_b.write_text(
            '<?xml version="1.0" ?>\n'
            '<coverage line-rate="1.00" lines-covered="8" lines-valid="8">\n'
            '  <packages><package name="b"><classes>\n'
            '    <class filename="src/b.cs"><lines>\n'
            '      <line number="10" hits="3"/><line number="11" hits="2"/>\n'
            '    </lines></class>\n'
            '  </classes></package></packages>\n'
            '</coverage>\n',
            encoding="utf-8",
        )

        # Weighted across both XMLs: (1 + 8) / (2 + 8) = 90.0%
        reports = enforce_test_coverage._parse_coverage_reports(str(proj))
        self.assertEqual(reports["xml"], 90.0)

        # Line coverage merges hits from both XMLs
        line_cov = enforce_test_coverage._parse_line_coverage(str(proj))
        self.assertEqual(line_cov["src/a.cs"], {1: 1, 2: 0})
        self.assertEqual(line_cov["src/b.cs"], {10: 3, 11: 2})

    def test_coverage_cli_supports_task_flag_in_polyrepo(self) -> None:
        poly = self.tmp / "demo-poly-cli"
        _write_poly_config(poly, min_diff_coverage=70.0, target_branch="master")
        api_repo = poly / "orders-api"
        _init_repo(
            api_repo,
            {"app/cli_mod.py": "def calc():\n    return 1\n"},
            branch="master",
        )
        wt_api = self._create_worktree(poly, api_repo, "TASK-309", "orders-api", "feat/TASK-309")
        (wt_api / "app" / "cli_mod.py").write_text("def calc():\n    return 42\n", encoding="utf-8")
        _git(wt_api, "add", "app/cli_mod.py")
        _git(wt_api, "commit", "--no-verify", "-m", "update cli_mod")
        _write_coverage_xml(wt_api, "app/cli_mod.py", {2: 1}, line_rate=0.88)

        db_path = str(poly / ".ngpowers" / "state.db")
        db = StateDB(db_path)
        db.init_task("TASK-309", "feat/TASK-309")
        db.register_task_worktree(
            task_id="TASK-309",
            repo_dir="orders-api",
            component="orders-api",
            branch_name="feat/TASK-309",
            worktree_path=os.path.relpath(str(wt_api), str(poly)),
        )
        db.close()

        repo_root = str(Path(__file__).resolve().parents[2])
        cp = subprocess.run(
            [
                sys.executable,
                "-m",
                "ngpowers.quality.enforce_test_coverage",
                "--root",
                str(poly),
                "--task",
                "TASK-309",
                "--no-run",
                "--json",
            ],
            cwd=repo_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
        )
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
        payload = json.loads(cp.stdout)
        self.assertEqual(payload["measurement_type"], "measured_report")
        self.assertTrue(payload["diff_coverage"]["available"])
        self.assertEqual(payload["diff_coverage"]["percentage"], 100.0)
        self.assertEqual(payload["diff_coverage"]["threshold"], 70.0)
        self.assertEqual(payload["targets"][0]["label"], "orders-api")

    def test_nested_app_subpackage_lcov_is_detected_and_rebased_for_diff_coverage(self) -> None:
        poly = self.tmp / "demo-poly-nested-lcov"
        _write_poly_config(poly, min_diff_coverage=80.0, target_branch="master")
        web_repo = poly / "web-ui"
        _init_repo(
            web_repo,
            {
                "app/src/shared/store/useSoundStore.ts": (
                    "export function toggleSound(on: boolean) {\n"
                    "  return on;\n"
                    "}\n"
                ),
                "service_spec.md": "# web-ui\n- [useSoundStore.ts](file:///web-ui/app/src/shared/store/useSoundStore.ts)\n",
            },
            branch="master",
        )
        wt_web = self._create_worktree(poly, web_repo, "TASK-310", "web-ui", "feat/TASK-310")
        (wt_web / "app" / "src" / "shared" / "store" / "useSoundStore.ts").write_text(
            "export function toggleSound(on: boolean) {\n"
            "  const next = !on;\n"
            "  return next;\n"
            "}\n",
            encoding="utf-8",
        )
        _git(wt_web, "add", "app/src/shared/store/useSoundStore.ts")
        _git(wt_web, "commit", "--no-verify", "-m", "update sound store")

        def _write_nested_lcov(hits: dict[int, int]) -> None:
            lcov_path = wt_web / "app" / "coverage" / "lcov.info"
            lcov_path.parent.mkdir(parents=True, exist_ok=True)
            lf = len(hits)
            lh = sum(1 for v in hits.values() if v > 0)
            lines = [r"SF:src\shared\store\useSoundStore.ts"]
            for ln, h in sorted(hits.items()):
                lines.append(f"DA:{ln},{h}")
            lines.extend([f"LF:{lf}", f"LH:{lh}", "end_of_record", ""])
            lcov_path.write_text("\n".join(lines), encoding="utf-8")

        db_path = str(poly / ".ngpowers" / "state.db")
        db = StateDB(db_path)
        art_rel = _write_task_artifacts(poly, "TASK-310", "Updated nested app sound store.")
        db.init_task("TASK-310", "feat/TASK-310", artifact_dir=art_rel)
        db.register_task_worktree(
            task_id="TASK-310",
            repo_dir="web-ui",
            component="web-ui",
            branch_name="feat/TASK-310",
            worktree_path=os.path.relpath(str(wt_web), str(poly)),
        )
        db.close()

        # 1. Partial coverage (1/2 = 50% < 80%) -> detected as measured_report, blocked by diff coverage
        _write_nested_lcov({2: 1, 3: 0})
        line_cov = enforce_test_coverage._parse_line_coverage(str(wt_web))
        self.assertIn("app/src/shared/store/useSoundStore.ts", line_cov)
        cov_fail = enforce_test_coverage.measure_coverage_for_targets(
            str(poly),
            [{"path": str(wt_web), "component": "web-ui"}],
            run_python_tests=False,
        )
        self.assertEqual(cov_fail["measurement_type"], "measured_report")
        self.assertEqual(cov_fail["missing_report_targets"], [])
        self.assertEqual(cov_fail["diff_coverage"]["percentage"], 50.0)
        self.assertFalse(cov_fail["passed"])
        self.assertEqual(
            cov_fail["diff_coverage"]["uncovered_lines"],
            {"app/src/shared/store/useSoundStore.ts": [3]},
        )

        vv_fail = validate_verify.validate_verify("TASK-310", str(poly), db_path)
        self.assertFalse(vv_fail["passed"], vv_fail)
        self.assertTrue(
            any("Diff Coverage Gate blocked: 50.0% < 80.0%" in issue for issue in vv_fail["issues"]),
            vv_fail,
        )

        # 2. Full coverage (2/2 = 100%) -> passes both coverage helper and validate_verify
        _write_nested_lcov({2: 3, 3: 2})
        cov_ok = enforce_test_coverage.measure_coverage_for_targets(
            str(poly),
            [{"path": str(wt_web), "component": "web-ui"}],
            run_python_tests=False,
        )
        self.assertEqual(cov_ok["measurement_type"], "measured_report")
        self.assertEqual(cov_ok["missing_report_targets"], [])
        self.assertEqual(cov_ok["diff_coverage"]["percentage"], 100.0)
        self.assertTrue(cov_ok["passed"])

        vv_ok = validate_verify.validate_verify("TASK-310", str(poly), db_path)
        self.assertTrue(vv_ok["passed"], vv_ok)
        self.assertEqual(vv_ok["diff_coverage"]["percentage"], 100.0)

    def test_nested_subpackage_summary_and_lcov_rebase_edge_cases(self) -> None:
        # coverage-summary.json under web/coverage/
        web_proj = self.tmp / "nested-web-summary"
        sum_path = web_proj / "web" / "coverage" / "coverage-summary.json"
        sum_path.parent.mkdir(parents=True, exist_ok=True)
        sum_path.write_text(json.dumps({"total": {"lines": {"pct": 87.64}}}), encoding="utf-8")
        reports = enforce_test_coverage._parse_coverage_reports(str(web_proj))
        self.assertEqual(reports["lcov"], 87.6)

        # frontend/coverage/lcov.info rebasing: non-src existing file, already prefixed, and absolute path
        fe_proj = self.tmp / "nested-fe-lcov"
        existing_lib = fe_proj / "frontend" / "lib" / "util.ts"
        existing_lib.parent.mkdir(parents=True, exist_ok=True)
        existing_lib.write_text("export const u = 1;\n", encoding="utf-8")
        abs_file = fe_proj / "frontend" / "src" / "main.ts"
        abs_file.parent.mkdir(parents=True, exist_ok=True)
        abs_file.write_text("export const m = 1;\n", encoding="utf-8")

        lcov_path = fe_proj / "frontend" / "coverage" / "lcov.info"
        lcov_path.parent.mkdir(parents=True, exist_ok=True)
        lcov_path.write_text(
            "\n".join([
                r"SF:lib\util.ts",
                "DA:1,2",
                "LF:1",
                "LH:1",
                "end_of_record",
                r"SF:frontend\src\already.ts",
                "DA:1,1",
                "LF:1",
                "LH:1",
                "end_of_record",
                f"SF:{abs_file}",
                "DA:1,4",
                "LF:1",
                "LH:1",
                "end_of_record",
                "",
            ]),
            encoding="utf-8",
        )
        fe_reports = enforce_test_coverage._parse_coverage_reports(str(fe_proj))
        self.assertEqual(fe_reports["lcov"], 100.0)
        line_cov = enforce_test_coverage._parse_line_coverage(str(fe_proj))
        self.assertEqual(line_cov["frontend/lib/util.ts"], {1: 2})
        self.assertEqual(line_cov["frontend/src/already.ts"], {1: 1})
        self.assertEqual(line_cov["frontend/src/main.ts"], {1: 4})


if __name__ == "__main__":
    unittest.main()

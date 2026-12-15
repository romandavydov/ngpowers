#!/usr/bin/env python3
"""
Regression tests for:
1. Relative vs absolute file:/// URI hygiene across generators, context_audit, and skill_audit.
2. Split-workspace (.code-workspace) topology discovery, Git hook propagation, legacy v1.0 drift
   detection, and automatic repair of templates/security & dependent skills.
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
for _p in (
    str(ROOT / "scripts"),
    str(ROOT / "skills" / "ngpowers-decompose" / "scripts"),
    str(ROOT / "skills" / "ngpowers-artifact-reverse-generator" / "scripts"),
    str(ROOT / "skills" / "ngpowers-bootstrap" / "scripts"),
    str(ROOT / "skills" / "ngpowers-verify" / "scripts"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import activate_subtask
import backlog_engine
import context_audit
import install_agent_env
import load_config
import profile_manager
import reverse_spec_gen
import setup_hooks
import skill_audit
import validate_spec


def _init_git_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init"], cwd=str(repo_dir), capture_output=True, text=True, check=True)
    subprocess.run(["git", "config", "user.email", "ci@example.com"], cwd=str(repo_dir), capture_output=True, text=True, check=True)
    subprocess.run(["git", "config", "user.name", "CI"], cwd=str(repo_dir), capture_output=True, text=True, check=True)


class TestSplitWorkspaceAndUriHygiene(unittest.TestCase):
    def setUp(self):
        self._tmp_dir = tempfile.mkdtemp(prefix="ngp_split_uri_")
        self.tmp = Path(self._tmp_dir)
        self.home_dir = self.tmp / "ngpowers_home"
        self._old_home = os.environ.get("NGPOWERS_HOME")
        self._old_fw = os.environ.get("FRAMEWORK_ROOT")
        os.environ["NGPOWERS_HOME"] = str(self.home_dir)
        os.environ["FRAMEWORK_ROOT"] = str(ROOT)

    def tearDown(self):
        if self._old_home is None:
            os.environ.pop("NGPOWERS_HOME", None)
        else:
            os.environ["NGPOWERS_HOME"] = self._old_home
        if self._old_fw is None:
            os.environ.pop("FRAMEWORK_ROOT", None)
        else:
            os.environ["FRAMEWORK_ROOT"] = self._old_fw
        shutil.rmtree(self._tmp_dir, ignore_errors=True)

    # ------------------------------------------------------------------
    # Group 1: Relative Markdown links & RFC 8089 file:/// URI hygiene
    # ------------------------------------------------------------------

    def test_backlog_engine_product_context_uses_relative_links(self):
        proj = self.tmp / "prod_ctx_proj"
        proj.mkdir(parents=True)
        (proj / "SYSTEM_MAP.md").write_text("# System Map\n", encoding="utf-8")
        (proj / "service_spec.md").write_text("# Master Spec\n", encoding="utf-8")

        res = backlog_engine.setup_product_and_observability(
            owner="dev",
            product_name="Cardmate",
            skip_observability=True,
            project_root=str(proj),
        )
        self.assertTrue(res["product_context_created"])

        ctx_file = proj / "docs" / "product" / "product_context.md"
        ctx_text = ctx_file.read_text(encoding="utf-8")
        self.assertNotIn("file:///", ctx_text)
        self.assertIn("[SYSTEM_MAP.md](../../SYSTEM_MAP.md)", ctx_text)
        self.assertIn("[service_spec.md](../../service_spec.md)", ctx_text)
        self.assertIn("../signals/", ctx_text)
        self.assertTrue((ctx_file.parent / "../../SYSTEM_MAP.md").resolve().is_file())
        self.assertTrue((ctx_file.parent / "../../service_spec.md").resolve().is_file())
        self.assertTrue((ctx_file.parent / "../signals").resolve().is_dir())

        audit = context_audit.audit_context(str(proj))
        warning_rules = [w.get("rule") for w in audit.get("warnings", [])]
        self.assertNotIn("BROKEN_FILE_LINK", warning_rules)
        self.assertNotIn("NON_PORTABLE_FILE_URI", warning_rules)

    def test_activate_subtask_uses_relative_spec_link(self):
        proj = self.tmp / "subtask_rel_proj"
        tasks_dir = proj / "docs" / "epics" / "EPIC-10_core" / "tasks"
        tasks_dir.mkdir(parents=True)
        spec_file = tasks_dir / "TASK-101_auth.md"
        spec_file.write_text(
            "---\n"
            "id: TASK-101\n"
            "epic: EPIC-10\n"
            "title: Add Auth Token\n"
            "wave: 0\n"
            "---\n"
            "# TASK-101: Add Auth Token\n\n"
            "## Scope\nImplement JWT issuance.\n",
            encoding="utf-8",
        )

        res = activate_subtask.activate_subtask_spec(
            spec_path="docs/epics/EPIC-10_core/tasks/TASK-101_auth.md",
            project_root=str(proj),
            overwrite=True,
        )
        self.assertEqual(res["status"], "success")

        task_md = proj / "docs" / "active" / "TASK-101_auth" / "task.md"
        content = task_md.read_text(encoding="utf-8")
        self.assertIn("source_spec: docs/epics/EPIC-10_core/tasks/TASK-101_auth.md", content)
        self.assertNotIn("file:///", content)
        expected_rel = "../../epics/EPIC-10_core/tasks/TASK-101_auth.md"
        self.assertIn(f"]({expected_rel})", content)
        self.assertTrue((task_md.parent / expected_rel).resolve().is_file())

    def test_reverse_spec_gen_uses_portable_relative_links(self):
        proj = self.tmp / "rev_spec_proj"
        svc = proj / "services" / "billing"
        svc.mkdir(parents=True)
        (proj / ".ngpowers").mkdir()
        (svc / "handler.go").write_text(
            "package billing\n\n"
            "type Invoice struct { ID string }\n\n"
            "func CreateInvoice() error { return nil }\n",
            encoding="utf-8",
        )

        old_cwd = os.getcwd()
        try:
            os.chdir(str(proj))
            res = reverse_spec_gen.generate_baseline_spec(str(svc), spec_type="service")
        finally:
            os.chdir(old_cwd)

        spec_path = Path(res["output_path"])
        spec_txt = spec_path.read_text(encoding="utf-8")
        self.assertNotIn("file:///services/", spec_txt)
        self.assertIn("[`services/billing/handler.go`](handler.go)", spec_txt)
        val = validate_spec.validate_spec_file(str(spec_path), project_root=str(proj), strict=True)
        self.assertTrue(val["passed"], f"Strict validate_spec failed: {val['issues']}")

    def test_context_audit_flags_non_portable_uri_and_ignores_inline_code(self):
        proj = self.tmp / "ctx_uri_audit"
        (proj / ".ngpowers" / "rules" / "ngpowers").mkdir(parents=True)
        rules_file = proj / ".ngpowers" / "rules" / "ngpowers" / "RULES.md"
        rules_file.write_text("# Rules\n", encoding="utf-8")
        (proj / "docs").mkdir(parents=True)
        ok_doc = proj / "docs" / "guide.md"
        ok_doc.write_text("# Guide\n", encoding="utf-8")

        (proj / "GEMINI.md").write_text(
            "# Workspace Rules\n"
            "- Relative URI: [Rules](file:///.ngpowers/rules/ngpowers/RULES.md)\n"
            f"- Absolute URI: [Guide]({ok_doc.resolve().as_uri()})\n"
            "- Inline Go generic: `Map[T]([]T, func(T) Node)` and `[ignored](missing_inline.md)`\n"
            "- Real broken relative: [Missing](docs/does_not_exist.md)\n",
            encoding="utf-8",
        )

        res = context_audit.audit_context(str(proj))
        rules_seen = [w.get("rule") for w in res.get("warnings", [])]
        self.assertIn("NON_PORTABLE_FILE_URI", rules_seen)
        self.assertIn("BROKEN_FILE_LINK", rules_seen)
        self.assertEqual(len(res["metrics"]["non_portable_file_uris"]), 1)
        broken_targets = [b["target"] for b in res["metrics"]["broken_file_links"]]
        self.assertEqual(broken_targets, ["docs/does_not_exist.md"])

    def test_skill_audit_handles_framework_env_mounts_inline_code_and_spec011(self):
        proj = self.tmp / "skill_uri_audit"
        (proj / ".ngpowers" / "templates").mkdir(parents=True)
        (proj / ".ngpowers" / "templates" / "prd.md").write_text("# PRD\n", encoding="utf-8")
        (proj / ".ngpowers" / "config.yml").write_text("version: '2.0'\n", encoding="utf-8")
        (proj / ".agents" / "templates" / "security").mkdir(parents=True)
        (proj / ".agents" / "templates" / "security" / "go.md").write_text("# Go Sec\n", encoding="utf-8")

        sdir = proj / ".agents" / "skills" / "ngpowers-sample"
        (sdir / "scripts").mkdir(parents=True)
        (sdir / "scripts" / "helper.py").write_text("def run():\n    return True\n", encoding="utf-8")
        (sdir / "SKILL.md").write_text(
            "---\n"
            "name: ngpowers-sample\n"
            "description: Sample skill validating links. Use when testing link auditing.\n"
            "---\n"
            "# Sample Skill\n\n"
            "Read [`templates/security/go.md`](../../templates/security/go.md), `.ngpowers/config.yml`, "
            "and run `scripts/helper.py`.\n\n"
            "Go helper example: `Map[T]([]T, func(T) Node)` and `[inline](missing.md)`.\n"
            "Legacy pointer: [PRD](file:///.ngpowers/templates/prd.md).\n\n"
            "## Guardrails\nMUST NOT ignore missing targets; on error stop.\n",
            encoding="utf-8",
        )

        rep = skill_audit.audit_skills([sdir], str(proj), scanners_spec="native", run_catalog_checks=False)
        sr = rep.skills[0]
        rids = [f.rule_id for f in sr.findings]
        self.assertNotIn("ERR-001", rids, f"Unexpected ERR-001 findings: {sr.findings}")
        self.assertIn("SPEC-011", rids)
        spec011 = [f for f in sr.findings if f.rule_id == "SPEC-011"]
        self.assertEqual(spec011[0].severity, "INFO")
        self.assertEqual(sr.verdict, "PASS")

    # ------------------------------------------------------------------
    # Group 2: Split-workspace (.code-workspace), junction repair & v1.0 drift
    # ------------------------------------------------------------------

    def test_split_workspace_discovery_profile_and_hooks(self):
        gov_root = self.tmp / "cardmate-ngpowers"
        sib_root = self.tmp / "cardmate"
        _init_git_repo(gov_root)
        _init_git_repo(sib_root)

        svc_dir = sib_root / "services" / "auth"
        svc_dir.mkdir(parents=True)
        (svc_dir / "go.mod").write_text("module example.com/auth\ngo 1.22\n", encoding="utf-8")

        (gov_root / ".ngpowers").mkdir(parents=True)
        (gov_root / ".ngpowers" / "config.yml").write_text(
            "version: '2.0'\n"
            "components:\n"
            "  auth:\n"
            "    path: ../cardmate/services/auth\n"
            "    spec: service_spec.md\n",
            encoding="utf-8",
        )
        (gov_root / "cardmate.code-workspace").write_text(
            "{\n"
            "  // Split workspace config (JSONC)\n"
            "  \"folders\": [\n"
            "    {\"name\": \"governance\", \"path\": \".\"},\n"
            "    {\"name\": \"auth\", \"path\": \"../cardmate/services/auth\"},\n"
            "  ],\n"
            "}\n",
            encoding="utf-8",
        )

        ws_folders = load_config.discover_code_workspace_folders(str(gov_root))
        raw_paths = [f["raw_path"] for f in ws_folders]
        self.assertIn("../cardmate/services/auth", raw_paths)

        split_roots = load_config.discover_split_workspace_roots(str(gov_root))
        self.assertEqual(len(split_roots), 1)
        self.assertEqual(Path(split_roots[0]["root"]).resolve(), sib_root.resolve())
        self.assertTrue(split_roots[0]["has_git"])

        prof = profile_manager.detect_repo_profile(str(gov_root))
        self.assertIn("go", prof["detected_stacks"])

        ok_hooks = setup_hooks.install_git_hook(str(gov_root))
        self.assertTrue(ok_hooks)
        self.assertTrue((gov_root / ".git" / "hooks" / "pre-commit").is_file())
        self.assertTrue((sib_root / ".git" / "hooks" / "pre-commit").is_file())

    def test_installer_repairs_legacy_v1_templates_deps_and_split_sibling(self):
        gov_root = self.tmp / "gov-ngpowers"
        sib_root = self.tmp / "code-repo"
        _init_git_repo(gov_root)
        _init_git_repo(sib_root)
        (sib_root / "cmd" / "app").mkdir(parents=True)
        (sib_root / "go.mod").write_text("module example.com/cardmate\ngo 1.22\n", encoding="utf-8")

        (gov_root / "proj.code-workspace").write_text(
            json.dumps({
                "folders": [
                    {"name": "gov", "path": "."},
                    {"name": "code", "path": "../code-repo"},
                ]
            }),
            encoding="utf-8",
        )

        # Simulate legacy v1.0 templates dir without security/ cards in governance repo
        (gov_root / ".agents" / "templates").mkdir(parents=True)
        (gov_root / ".agents" / "templates" / "prd.md").write_text("# Old v1.0 PRD\n", encoding="utf-8")

        # Simulate split sibling repo having mounted v2.0 ngpowers-coder + ngpowers-code-review
        # (referencing ../../templates/security/INDEX.md, ../ngpowers-security-ciso/SKILL.md, and
        # ../ngpowers-agent-team/SKILL.md), legacy v1.0 unlinked templates with a custom user file,
        # missing dependent skills, and legacy v1.0 workflows/*.md.
        sib_agents = sib_root / ".agents"
        (sib_agents / "templates").mkdir(parents=True)
        (sib_agents / "templates" / "prd.md").write_text("# Legacy Sibling PRD\n", encoding="utf-8")
        (sib_agents / "templates" / "custom_company_template.md").write_text("# Custom\n", encoding="utf-8")
        (sib_agents / "workflows").mkdir(parents=True)
        (sib_agents / "workflows" / "old-flow.md").write_text("# Old Flow\n", encoding="utf-8")
        (sib_agents / "skills").mkdir(parents=True)
        shutil.copytree(
            ROOT / "skills" / "ngpowers-coder",
            sib_agents / "skills" / "ngpowers-coder",
        )
        shutil.copytree(
            ROOT / "skills" / "ngpowers-code-review",
            sib_agents / "skills" / "ngpowers-code-review",
        )

        res = install_agent_env.install_ngpowers(
            str(gov_root),
            selected_envs=["antigravity"],
            install_cli=False,
            preset="pdlc-lite",
            profile={"stacks": ["go"]},
            quiet=True,
        )
        self.assertEqual(res["status"], "success")

        # 1. Governance repo: templates/security repaired + dependent skill mounted
        self.assertTrue((gov_root / ".agents" / "templates" / "security" / "INDEX.md").is_file())
        self.assertTrue((gov_root / ".agents" / "templates" / "security" / "go.md").is_file())
        self.assertTrue((gov_root / ".agents" / "skills" / "ngpowers-agent-team" / "SKILL.md").is_file())

        # 2. Split sibling repo: custom file preserved, templates/security & missing v2.0 templates repaired,
        #    ngpowers-agent-team & ngpowers-security-ciso repaired, pre-commit hook installed, legacy workflow flagged
        self.assertTrue((sib_agents / "templates" / "custom_company_template.md").is_file())
        self.assertTrue((sib_agents / "templates" / "security" / "INDEX.md").is_file())
        self.assertTrue((sib_agents / "templates" / "security" / "go.md").is_file())
        self.assertTrue((sib_agents / "templates" / "specs_topology.md").is_file())
        self.assertTrue((sib_agents / "templates" / "subtask_spec.md").is_file())
        self.assertTrue((sib_agents / "templates" / "walkthrough.md").is_file())
        self.assertTrue((sib_agents / "skills" / "ngpowers-agent-team" / "SKILL.md").is_file())
        self.assertTrue((sib_agents / "skills" / "ngpowers-security-ciso" / "SKILL.md").is_file())
        self.assertTrue((sib_root / ".git" / "hooks" / "pre-commit").is_file())

        split_checks = res["split_workspace_integrity"]["checked_roots"]
        self.assertEqual(len(split_checks), 1)
        self.assertTrue(any("old-flow.md" in w for w in split_checks[0]["warnings"]))
        self.assertTrue(split_checks[0]["repaired"])

    def test_context_audit_detects_split_drift_and_legacy_artifacts(self):
        gov_root = self.tmp / "audit-gov"
        sib_root = self.tmp / "audit-sib"
        (gov_root / ".ngpowers").mkdir(parents=True)
        sib_agents = sib_root / ".agents"
        (sib_agents / "templates").mkdir(parents=True)
        (sib_agents / "templates" / "prd.md").write_text("# Old PRD\n", encoding="utf-8")
        (sib_agents / "workflows").mkdir(parents=True)
        (sib_agents / "workflows" / "legacy.md").write_text("# Legacy Workflow\n", encoding="utf-8")
        (sib_agents / "skills").mkdir(parents=True)
        shutil.copytree(
            ROOT / "skills" / "ngpowers-coder",
            sib_agents / "skills" / "ngpowers-coder",
        )
        shutil.copytree(
            ROOT / "skills" / "ngpowers-code-review",
            sib_agents / "skills" / "ngpowers-code-review",
        )

        (gov_root / "split.code-workspace").write_text(
            json.dumps({
                "folders": [
                    {"name": "gov", "path": "."},
                    {"name": "code", "path": "../audit-sib"},
                    {"name": "missing", "path": "../does-not-exist"},
                ]
            }),
            encoding="utf-8",
        )

        audit = context_audit.audit_context(str(gov_root))
        rules = {w.get("rule") for w in audit.get("warnings", [])}
        self.assertIn("BROKEN_CODE_WORKSPACE_PATH", rules)
        self.assertIn("LEGACY_WORKFLOWS_FOUND", rules)
        self.assertIn("LEGACY_TEMPLATES_DRIFT", rules)
        self.assertIn("MISSING_DEPENDENT_SKILL", rules)
        self.assertIn(
            sib_root.resolve(),
            [Path(p).resolve() for p in audit["metrics"]["split_workspace_roots"]],
        )


if __name__ == "__main__":
    unittest.main()

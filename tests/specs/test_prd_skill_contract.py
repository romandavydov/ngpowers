from __future__ import annotations

import re
import unittest
from pathlib import Path

import yaml

from ngpowers.cli import profile_manager
from ngpowers.specs import validate_prd

ROOT = Path(__file__).resolve().parents[2]
FRONTMATTER_RE = re.compile(r"^---\r?\n(.*?)\r?\n---(?:\r?\n|$)", re.DOTALL)
MERMAID_REQUIRED_RE = re.compile(r"```mermaid[\s\S]*?(graph|flowchart|C4Context)[\s\S]*?```", re.IGNORECASE)


def _split_frontmatter(text: str) -> tuple[dict, str]:
    match = FRONTMATTER_RE.match(text)
    if not match:
        raise AssertionError("SKILL.md is missing valid YAML frontmatter")
    meta = yaml.safe_load(match.group(1))
    if not isinstance(meta, dict):
        raise AssertionError("YAML frontmatter must be a mapping")
    return meta, text[match.end():]


class TestPrdSkillContract(unittest.TestCase):
    def test_prd_templates_satisfy_validate_prd_sections_and_mermaid(self) -> None:
        templates = (
            ROOT / "templates" / "prd.md",
            ROOT / "templates" / "packs" / "ru" / "prd.md",
        )
        for tpl in templates:
            with self.subTest(template=tpl.relative_to(ROOT).as_posix()):
                content = tpl.read_text(encoding="utf-8")
                low = content.lower()
                missing = [
                    name
                    for name, patterns in validate_prd.REQUIRED_KEYWORDS.items()
                    if not any(re.search(pat, low) for pat in patterns)
                ]
                self.assertEqual(missing, [], f"Missing required validate_prd sections in {tpl.name}: {missing}")
                self.assertRegex(content, MERMAID_REQUIRED_RE)

    def test_prd_skills_align_with_validate_prd_contract(self) -> None:
        skills = (
            ROOT / "skills" / "ngpowers-prd-generator" / "SKILL.md",
            ROOT / "skills" / "ngpowers-design" / "SKILL.md",
        )
        required_tokens = (
            "purpose.md",
            "templates/prd.md",
            "validate-prd",
            "check-doc-slop",
            "file:///",
            "Delta Specs",
            "Threat Model",
            "[SCN-SEC-*]",
        )
        for skill_md in skills:
            with self.subTest(skill=skill_md.parent.name):
                raw = skill_md.read_text(encoding="utf-8")
                meta, body = _split_frontmatter(raw)
                lines = raw.splitlines()
                desc = str(meta.get("description") or "").strip()

                self.assertLessEqual(len(lines), 180, f"{skill_md.name} exceeds 180 lines")
                self.assertLessEqual(len(desc.encode("utf-8")), 250, f"description exceeds 250 UTF-8 bytes")
                self.assertNotIn("<", desc)
                self.assertNotIn(">", desc)

                for token in required_tokens:
                    self.assertIn(token, body, f"{skill_md.parent.name} missing contract token: {token}")

                self.assertTrue(
                    any(kind in body for kind in ("graph", "flowchart", "C4Context")),
                    f"{skill_md.parent.name} must mention a Mermaid type accepted by validate-prd",
                )
                self.assertNotIn(
                    "sequenceDiagram or flowchart",
                    body,
                    f"{skill_md.parent.name} must not treat sequenceDiagram as interchangeable with flowchart",
                )

    def test_prd_generator_stack_routing_covers_catalog_stacks(self) -> None:
        skill_md = ROOT / "skills" / "ngpowers-prd-generator" / "SKILL.md"
        ref_md = ROOT / "skills" / "ngpowers-prd-generator" / "references" / "stack-routing.md"
        catalog_yml = ROOT / "skills" / "catalog.yml"

        self.assertTrue(ref_md.is_file(), "Missing references/stack-routing.md")
        skill_text = skill_md.read_text(encoding="utf-8")
        self.assertIn("references/stack-routing.md", skill_text)

        catalog_data = yaml.safe_load(catalog_yml.read_text(encoding="utf-8")) or {}
        skills_map = catalog_data.get("skills") or {}
        stack_groups: dict[str, list[tuple[str, str]]] = {}
        for skill_name, meta in skills_map.items():
            if not isinstance(meta, dict):
                continue
            if meta.get("pack") == "stacks" and meta.get("stack"):
                stack_key = str(meta["stack"])
                min_depth = str(meta.get("min_depth") or "")
                stack_groups.setdefault(stack_key, []).append((str(skill_name), min_depth))

        self.assertTrue(stack_groups, "Expected stack-scoped skills in skills/catalog.yml")
        ref_text = ref_md.read_text(encoding="utf-8")
        for stack_key, entries in sorted(stack_groups.items()):
            with self.subTest(stack=stack_key):
                names = [name for name, _ in entries]
                self.assertTrue(
                    any(name in ref_text for name in names),
                    f"stack-routing.md must reference at least one skill for stack '{stack_key}': {names}",
                )
                lite_missing = [name for name, depth in entries if depth == "lite" and name not in ref_text]
                self.assertEqual(
                    lite_missing,
                    [],
                    f"stack-routing.md missing lite-depth skills for stack '{stack_key}': {lite_missing}",
                )

    def test_dependency_graph_has_zero_hard_collisions(self) -> None:
        report = profile_manager.audit_dependency_graph(str(ROOT))
        self.assertEqual(report.get("status"), "PASS")
        self.assertEqual(report.get("hard_collisions"), [])


if __name__ == "__main__":
    unittest.main()

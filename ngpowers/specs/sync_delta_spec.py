#!/usr/bin/env python3
"""
sync_delta_spec.py - Automated Delta SDD to Living Baseline Spec Consolidator.
Applies incremental scenario mutations ([ADDED], [MODIFIED], [REMOVED], [DEPRECATED])
from a delta spec into the baseline specification (service_spec.md / *.spec.md),
maintaining a strict Current State Only single source of truth (no in-spec changelog).
"""

import os
import sys
import re
import json
import argparse
from typing import Dict, List, Optional, Any, Tuple

# Setup local imports
_script_dir = os.path.dirname(os.path.abspath(__file__))

try:
    from ngpowers.specs.traceability_engine import SpecParser, Scenario
    from ngpowers.core.config import get_project_root
except ImportError:
    print("[Error] Required NGPowers core modules not found in path.", file=sys.stderr)
    sys.exit(1)


class DeltaSpecSyncer:
    """Merges Delta SDD scenarios into baseline Living Specification."""

    def __init__(self, project_root: Optional[str] = None):
        self.project_root = project_root or get_project_root()

    def find_baseline_spec(
        self,
        target_spec_hint: Optional[str] = None,
        delta_dir: Optional[str] = None,
        service: Optional[str] = None,
        capability: Optional[str] = None,
    ) -> Optional[str]:
        """Resolves path to the baseline specification file (service or capability spec)."""
        # 1. Direct hint check
        if target_spec_hint:
            if os.path.isabs(target_spec_hint) and os.path.isfile(target_spec_hint):
                return target_spec_hint
            if delta_dir:
                p_rel_delta = os.path.normpath(os.path.join(delta_dir, target_spec_hint))
                if os.path.isfile(p_rel_delta):
                    return p_rel_delta
            p_rel_root = os.path.normpath(os.path.join(self.project_root, target_spec_hint))
            if os.path.isfile(p_rel_root):
                return p_rel_root

        # 2. Capability & Service resolution
        if service and capability:
            candidates = [
                os.path.join(self.project_root, "services", service, "specs", f"{capability}.spec.md"),
                os.path.join(self.project_root, "apps", service, "specs", f"{capability}.spec.md"),
                os.path.join(self.project_root, "specs", service, f"{capability}.spec.md"),
                os.path.join(self.project_root, service, "specs", f"{capability}.spec.md"),
                os.path.join(self.project_root, "services", service, "service_spec.md"),
                os.path.join(self.project_root, "apps", service, "service_spec.md"),
            ]
            for c in candidates:
                if os.path.isfile(c):
                    return c
        elif service:
            candidates = [
                os.path.join(self.project_root, "services", service, "service_spec.md"),
                os.path.join(self.project_root, "apps", service, "service_spec.md"),
                os.path.join(self.project_root, "specs", service, "service_spec.md"),
                os.path.join(self.project_root, service, "service_spec.md"),
            ]
            for c in candidates:
                if os.path.isfile(c):
                    return c
        elif capability:
            cand = os.path.join(self.project_root, "specs", f"{capability}.spec.md")
            if os.path.isfile(cand):
                return cand

        # 3. Standard baseline spec names in project root
        for name in ("service_spec.md", "spec.md", "templates/service_spec.md"):
            p = os.path.join(self.project_root, name)
            if os.path.isfile(p):
                return p

        return None

    def render_scenario_markdown(self, scenario: Scenario, status: str = "ACTIVE") -> str:
        """Renders a scenario object into markdownlint-clean Markdown (blank line after heading & lists)."""
        lines = [
            f"### [{scenario.scenario_id}] {scenario.title} [{status}]",
            "",
            f"- **Type:** {scenario.test_type}",
            f"- **Revision:** {scenario.revision}",
        ]
        for step in scenario.steps:
            parts = step.split(" ", 1)
            kw = parts[0]
            rest = parts[1] if len(parts) > 1 else ""
            lines.append(f"- **{kw}** {rest}".rstrip())

        lines.append("")
        return "\n".join(lines)

    def apply_scenarios_to_content(
        self,
        baseline_content: str,
        delta_scenarios: List[Scenario],
        lang: str = "en",
    ) -> Tuple[str, Dict[str, List[str]]]:
        """Applies delta scenario directives to baseline Markdown text in memory (Current State Only)."""
        added_ids: List[str] = []
        modified_ids: List[str] = []
        removed_ids: List[str] = []
        deprecated_ids: List[str] = []

        section_pattern = re.compile(
            r"(##\s*[^\n]*(?:Сценарии поведения системы|System Behavior Scenarios|Living BDD Baseline)[\s\S]*?)(##|\Z)",
            re.MULTILINE,
        )
        updated_baseline = baseline_content

        needs_baseline_section = any(
            scn.status in ("ADDED", "ADD", "MODIFIED", "MOD") for scn in delta_scenarios
        )
        if needs_baseline_section and not section_pattern.search(updated_baseline):
            if lang == "ru":
                updated_baseline = (
                    updated_baseline.rstrip()
                    + "\n\n---\n\n## 6. Сценарии поведения системы (Living BDD Baseline)\n"
                    + "> [!NOTE]\n"
                    + "> Автоматически консолидированные поведенческие сценарии.\n\n"
                )
            else:
                updated_baseline = (
                    updated_baseline.rstrip()
                    + "\n\n---\n\n## 6. System Behavior Scenarios (Living BDD Baseline)\n"
                    + "> [!NOTE]\n"
                    + "> Automatically consolidated behavioral scenarios.\n\n"
                )

        for scn in delta_scenarios:
            scn_block_re = re.compile(
                rf"(###\s*\[{re.escape(scn.scenario_id)}\][^\n]*\n[\s\S]*?)(?=###|##|\Z)",
                re.MULTILINE,
            )
            existing_match = scn_block_re.search(updated_baseline)

            if scn.status in ("ADDED", "ADD", "MODIFIED", "MOD"):
                is_add = scn.status in ("ADDED", "ADD")
                rendered = self.render_scenario_markdown(scn, status="ACTIVE")
                if existing_match:
                    updated_baseline = (
                        updated_baseline[:existing_match.start()]
                        + rendered
                        + updated_baseline[existing_match.end():]
                    )
                    modified_ids.append(scn.scenario_id)
                else:
                    s_match = section_pattern.search(updated_baseline)
                    if s_match:
                        sec_body = s_match.group(1).rstrip()
                        insert_pos = s_match.start() + len(sec_body)
                        updated_baseline = (
                            updated_baseline[:insert_pos]
                            + "\n\n"
                            + rendered
                            + updated_baseline[insert_pos:]
                        )
                    else:
                        updated_baseline = updated_baseline.rstrip() + "\n\n" + rendered
                    if is_add:
                        added_ids.append(scn.scenario_id)
                    else:
                        modified_ids.append(scn.scenario_id)

            elif scn.status in ("REMOVED", "REM", "DELETED", "DEL"):
                if existing_match:
                    updated_baseline = (
                        updated_baseline[:existing_match.start()]
                        + updated_baseline[existing_match.end():]
                    )
                    removed_ids.append(scn.scenario_id)

            elif scn.status in ("DEPRECATED", "DEP"):
                if existing_match:
                    existing_text = existing_match.group(1)

                    def repl_dep(m):
                        title = m.group(1).strip()
                        return f"### [{scn.scenario_id}] {title} [DEPRECATED]"

                    updated_header = re.sub(
                        r"###\s*\[" + re.escape(scn.scenario_id) + r"\]\s*([^\n\[]*)(?:\[[^\]]+\])?",
                        repl_dep,
                        existing_text,
                    )
                    updated_baseline = (
                        updated_baseline[:existing_match.start()]
                        + updated_header
                        + updated_baseline[existing_match.end():]
                    )
                    deprecated_ids.append(scn.scenario_id)

        cleaned_md = re.sub(r"\n{3,}", "\n\n", updated_baseline).rstrip() + "\n"
        return cleaned_md, {
            "added": added_ids,
            "modified": modified_ids,
            "removed": removed_ids,
            "deprecated": deprecated_ids,
        }

    def sync_scenarios(
        self,
        delta_path: str,
        baseline_path: Optional[str] = None,
        dry_run: bool = False
    ) -> Dict[str, Any]:
        """Consolidates delta spec into baseline specification."""
        if not os.path.exists(delta_path):
            raise FileNotFoundError(f"Delta spec not found: {delta_path}")

        with open(delta_path, "r", encoding="utf-8", errors="ignore") as f:
            delta_content = f.read()

        delta_dir = os.path.dirname(os.path.abspath(delta_path))
        delta_meta, _ = SpecParser.parse_frontmatter(delta_content)
        target_hint = delta_meta.get("target_spec")
        service = delta_meta.get("service")
        capability = delta_meta.get("capability")

        resolved_baseline = self.find_baseline_spec(
            target_spec_hint=baseline_path or target_hint,
            delta_dir=delta_dir,
            service=service,
            capability=capability,
        )
        if not resolved_baseline:
            hint_desc = f"hint: '{baseline_path or target_hint}', service: '{service}', capability: '{capability}'"
            raise FileNotFoundError(
                f"Baseline spec not found. Checked {hint_desc} and default paths."
            )

        delta_scenarios = SpecParser.parse_spec_file(delta_path, self.project_root)
        if not delta_scenarios:
            return {
                "status": "warning",
                "message": f"No scenarios found in delta spec: {delta_path}",
                "baseline_file": resolved_baseline,
                "added": [],
                "modified": [],
                "removed": [],
                "deprecated": []
            }

        with open(resolved_baseline, "r", encoding="utf-8", errors="ignore") as f:
            baseline_content = f.read()

        from ngpowers.core.config import resolve_project_language
        proj_root = getattr(self, "project_root", None)
        cleaned_md, changes = self.apply_scenarios_to_content(
            baseline_content,
            delta_scenarios,
            lang=resolve_project_language(proj_root),
        )
        added_ids = changes["added"]
        modified_ids = changes["modified"]
        removed_ids = changes["removed"]
        deprecated_ids = changes["deprecated"]

        if not dry_run:
            with open(resolved_baseline, "w", encoding="utf-8") as f:
                f.write(cleaned_md)

        rel_baseline = os.path.relpath(resolved_baseline, self.project_root).replace("\\", "/")
        return {
            "status": "success",
            "delta_file": delta_path,
            "baseline_file": rel_baseline,
            "dry_run": dry_run,
            "added_count": len(added_ids),
            "added_scenarios": added_ids,
            "modified_count": len(modified_ids),
            "modified_scenarios": modified_ids,
            "removed_count": len(removed_ids),
            "removed_scenarios": removed_ids,
            "deprecated_count": len(deprecated_ids),
            "deprecated_scenarios": deprecated_ids
        }


# ----------------------------------------------------------------------
# CLI Entrypoint
# ----------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="NGPowers Delta SDD to Baseline Spec Consolidator"
    )
    parser.add_argument("--delta", "-d", required=True, help="Path to Delta SDD specification file.")
    parser.add_argument("--baseline", "-b", help="Path to baseline specification file (default: service_spec.md).")
    parser.add_argument("--dry-run", action="store_true", help="Perform merge in memory without writing to disk.")
    parser.add_argument("--json", action="store_true", help="Output JSON result.")

    args = parser.parse_args()

    syncer = DeltaSpecSyncer()
    try:
        res = syncer.sync_scenarios(
            delta_path=args.delta,
            baseline_path=args.baseline,
            dry_run=args.dry_run
        )
    except Exception as e:
        if args.json:
            print(json.dumps({"status": "error", "message": str(e)}))
        else:
            print(f"[Error] Spec synchronization failed: {e}", file=sys.stderr)
        sys.exit(1)

    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        mode_str = " (DRY-RUN)" if args.dry_run else ""
        print("\n" + "=" * 70)
        print(f" [NGPowers] Delta SDD Consolidator{mode_str}")
        print("=" * 70)
        print(f" Delta Spec    : {args.delta}")
        print(f" Baseline Spec : {res['baseline_file']}")
        print(f" Added         : {res['added_count']} ({', '.join(res['added_scenarios']) or 'None'})")
        print(f" Modified      : {res['modified_count']} ({', '.join(res['modified_scenarios']) or 'None'})")
        print(f" Removed       : {res.get('removed_count', 0)} ({', '.join(res.get('removed_scenarios', [])) or 'None'})")
        print(f" Deprecated    : {res['deprecated_count']} ({', '.join(res['deprecated_scenarios']) or 'None'})")
        print("=" * 70 + "\n")


if __name__ == "__main__":
    main()

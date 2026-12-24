#!/usr/bin/env python3
"""
e2e_generator.py - Automated Playwright E2E & Integration Test Stub Generator.
Reads Given/When/Then scenarios from Delta SDD specifications and generates robust,
type-safe Playwright test suites adhering to ngpowers-playwright-e2e standards.
"""

import os
import sys
import re
import json
import argparse
from typing import List, Dict, Any, Optional

# Setup import path for traceability_engine
try:
    from ngpowers.specs.traceability_engine import SpecParser, Scenario
    from ngpowers.core.config import get_project_root, resolve_testing_tiers
except ImportError:
    try:
        from ngpowers.specs.traceability_engine import SpecParser, Scenario
        from ngpowers.core.config import get_project_root
        def resolve_testing_tiers(project_root=None):
            return {}
    except ImportError:
        print("[Error] Required NGPowers core scripts not found in path.", file=sys.stderr)
        sys.exit(1)


# ----------------------------------------------------------------------
# Code Templates
# ----------------------------------------------------------------------

FILE_HEADER_TEMPLATE = """import {{ test, expect }} from '{import_source}';

/**
 * Test Suite for Spec: {spec_id} ({spec_title})
 * Generated automatically by NGPowers e2e_generator
 */
test.describe('{spec_id}: {spec_title}', () => {{
"""

FILE_FOOTER_TEMPLATE = """});
"""

E2E_TEST_TEMPLATE = """  test('{scenario_id}: {title}', {{
    tag: ['@spec:{spec_id}', '@scenario:{scenario_id}', '@rev:{revision}']
  }}, async ({{ page }}) => {{
    // --- BDD Scenario (Given / When / Then) ---
{gwt_comments}

    // TODO: Follow ngpowers-playwright-e2e standards:
    // 1. Fast Auth / Test API data seeding if required
    // 2. Use accessibility-first locators: page.getByRole(), page.getByLabel(), page.getByTestId()
    // 3. Execute actions and verify expectations
  }});
"""

API_TEST_TEMPLATE = """  test('{scenario_id}: {title}', {{
    tag: ['@spec:{spec_id}', '@scenario:{scenario_id}', '@rev:{revision}']
  }}, async ({{ request }}) => {{
    // --- BDD Scenario (Given / When / Then) ---
{gwt_comments}

    // TODO: Follow ngpowers API testing standards:
    // const response = await request.post('/api/endpoint', {{ data: {{ ... }} }});
    // expect(response.status()).toBe(200);
  }});
"""


# ----------------------------------------------------------------------
# Generator Implementation
# ----------------------------------------------------------------------

class E2EGenerator:
    """Generates Playwright test scaffolding from Delta SDD scenarios."""

    def __init__(self, project_root: Optional[str] = None):
        self.project_root = project_root or get_project_root()

    def generate_test_stub(self, scenario: Scenario) -> str:
        """Renders a single test block for a scenario."""
        gwt_lines = []
        for step in scenario.steps:
            gwt_lines.append(f"    // * {step}")
        gwt_comments = "\n".join(gwt_lines) if gwt_lines else "    // (No GWT steps provided)"

        template = API_TEST_TEMPLATE if scenario.test_type.lower() in ("integration", "unit", "api") else E2E_TEST_TEMPLATE

        # Escape single quotes in title if present
        safe_title = scenario.title.replace("'", "\\'")

        return template.format(
            scenario_id=scenario.scenario_id,
            spec_id=scenario.spec_id,
            title=safe_title,
            revision=scenario.revision,
            gwt_comments=gwt_comments
        )

    def resolve_fixtures_import(self, target_file_path: str) -> str:
        """Return relative import path to an existing fixtures.ts exporting `test`, or '@playwright/test'."""
        target_dir = os.path.dirname(os.path.abspath(target_file_path))
        search_dirs = [
            target_dir,
            os.path.dirname(target_dir),
            os.path.abspath(self.project_root),
        ]
        rel_candidates = (os.path.join("utils", "fixtures.ts"), "fixtures.ts")
        seen = set()
        for base_dir in search_dirs:
            norm_base = os.path.normcase(base_dir)
            if norm_base in seen or not os.path.isdir(base_dir):
                continue
            seen.add(norm_base)
            for rel_cand in rel_candidates:
                cand_path = os.path.join(base_dir, rel_cand)
                if not os.path.isfile(cand_path):
                    continue
                try:
                    with open(cand_path, "r", encoding="utf-8", errors="ignore") as f:
                        src = f.read()
                except OSError:
                    continue
                if re.search(r"\bexport\s+const\s+test\b|\bexport\s*\{[^}]*\btest\b[^}]*\}", src):
                    try:
                        rel_mod = os.path.relpath(cand_path, target_dir).replace("\\", "/")
                    except ValueError:
                        continue
                    if rel_mod.endswith(".ts"):
                        rel_mod = rel_mod[:-3]
                    if not rel_mod.startswith("."):
                        rel_mod = f"./{rel_mod}"
                    return rel_mod
        return "@playwright/test"

    def resolve_target_file(self, spec_id: str, custom_output: Optional[str] = None, test_type: str = "E2E") -> str:
        """Determines destination test file path, honoring verify.testing_tiers paths."""
        if custom_output:
            if os.path.isabs(custom_output):
                return custom_output
            return os.path.join(self.project_root, custom_output)

        clean_id = re.sub(r"[^a-zA-Z0-9_\-]", "_", spec_id.lower()).strip("_")
        tiers = resolve_testing_tiers(self.project_root) if resolve_testing_tiers else {}
        t_low = (test_type or "E2E").strip().lower()
        if t_low in ("api", "api-e2e", "api_e2e", "integration"):
            api_tier = tiers.get("api_e2e") if isinstance(tiers, dict) else None
            if isinstance(api_tier, dict) and api_tier.get("enabled") and api_tier.get("abs_path"):
                return os.path.join(api_tier["abs_path"], f"{clean_id}.spec.ts")
        else:
            ui_tier = tiers.get("ui_e2e") if isinstance(tiers, dict) else None
            if isinstance(ui_tier, dict) and ui_tier.get("enabled") and ui_tier.get("abs_path"):
                return os.path.join(ui_tier["abs_path"], f"{clean_id}.spec.ts")

        return os.path.join(self.project_root, "tests", "e2e", f"{clean_id}.spec.ts")

    def generate_for_spec(
        self,
        spec_path: str,
        output_file: Optional[str] = None,
        target_scenario_id: Optional[str] = None,
        force: bool = False
    ) -> Dict[str, Any]:
        """Generates or updates a Playwright test file from a spec file."""
        if not os.path.exists(spec_path):
            raise FileNotFoundError(f"Spec file not found: {spec_path}")

        scenarios = SpecParser.parse_spec_file(spec_path, self.project_root)
        if not scenarios:
            return {
                "status": "warning",
                "message": f"No scenarios found in {spec_path}",
                "generated": 0,
                "skipped": 0,
                "file": None
            }

        # Filter by scenario ID if requested
        if target_scenario_id:
            scenarios = [s for s in scenarios if s.scenario_id == target_scenario_id]
            if not scenarios:
                return {
                    "status": "warning",
                    "message": f"Scenario {target_scenario_id} not found in {spec_path}",
                    "generated": 0,
                    "skipped": 0,
                    "file": None
                }

        spec_id = scenarios[0].spec_id

        generated_scenarios: List[str] = []
        skipped_scenarios: List[str] = []
        extend_scenarios: List[Dict[str, str]] = []
        regression_scenarios: List[str] = []
        pushed_down_scenarios: List[str] = []
        eligible_new: List[Scenario] = []

        for scn in scenarios:
            if scn.status in ("DEPRECATED", "REMOVED"):
                skipped_scenarios.append(scn.scenario_id)
                continue
            scn_type_low = (scn.test_type or "").strip().lower()
            scn_action = (getattr(scn, "action", "new") or "new").strip().lower()
            if scn_type_low in ("unit", "component") or scn_action == "push_down":
                pushed_down_scenarios.append(scn.scenario_id)
                continue
            if scn_action == "regression":
                regression_scenarios.append(scn.scenario_id)
                continue
            if scn_action == "extend":
                extend_scenarios.append({
                    "scenario_id": scn.scenario_id,
                    "target": getattr(scn, "target_test", None) or "",
                })
                continue
            eligible_new.append(scn)

        primary_type = eligible_new[0].test_type if eligible_new else scenarios[0].test_type
        target_file_path = self.resolve_target_file(spec_id, output_file, test_type=primary_type)
        try:
            rel_out = os.path.relpath(target_file_path, self.project_root).replace("\\", "/")
        except ValueError:
            rel_out = os.path.abspath(target_file_path).replace("\\", "/")

        for item in extend_scenarios:
            if not item["target"]:
                item["target"] = rel_out

        existing_content = ""
        if os.path.exists(target_file_path):
            with open(target_file_path, "r", encoding="utf-8") as f:
                existing_content = f.read()

        if eligible_new:
            if not existing_content or force:
                import_source = self.resolve_fixtures_import(target_file_path)
                content_parts = [
                    FILE_HEADER_TEMPLATE.format(
                        import_source=import_source,
                        spec_id=spec_id,
                        spec_title=scenarios[0].title or spec_id,
                    )
                ]
                for scn in eligible_new:
                    content_parts.append(self.generate_test_stub(scn))
                    generated_scenarios.append(scn.scenario_id)

                content_parts.append(FILE_FOOTER_TEMPLATE)
                final_content = "\n".join(content_parts)

                os.makedirs(os.path.dirname(target_file_path), exist_ok=True)
                with open(target_file_path, "w", encoding="utf-8") as f:
                    f.write(final_content)
            else:
                new_stubs = []
                for scn in eligible_new:
                    if f"@scenario:{scn.scenario_id}" in existing_content or f"'{scn.scenario_id}:" in existing_content:
                        skipped_scenarios.append(scn.scenario_id)
                        continue
                    new_stubs.append(self.generate_test_stub(scn))
                    generated_scenarios.append(scn.scenario_id)

                if new_stubs:
                    last_brace_idx = existing_content.rfind("});")
                    if last_brace_idx != -1:
                        updated_content = (
                            existing_content[:last_brace_idx] +
                            "\n" + "\n".join(new_stubs) + "\n" +
                            existing_content[last_brace_idx:]
                        )
                    else:
                        updated_content = existing_content + "\n" + "\n".join(new_stubs)

                    os.makedirs(os.path.dirname(target_file_path), exist_ok=True)
                    with open(target_file_path, "w", encoding="utf-8") as f:
                        f.write(updated_content)

        return {
            "status": "success",
            "spec_id": spec_id,
            "target_file": rel_out if (generated_scenarios or os.path.exists(target_file_path)) else None,
            "generated_count": len(generated_scenarios),
            "generated_scenarios": generated_scenarios,
            "skipped_count": len(skipped_scenarios),
            "skipped_scenarios": skipped_scenarios,
            "extend_scenarios": extend_scenarios,
            "regression_scenarios": regression_scenarios,
            "pushed_down_scenarios": pushed_down_scenarios,
        }


# ----------------------------------------------------------------------
# CLI Entrypoint
# ----------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="NGPowers Playwright E2E & Integration Test Stub Generator"
    )
    parser.add_argument("--spec", "-s", required=True, help="Path to Delta SDD specification (.md).")
    parser.add_argument("--output", "-o", help="Target output file path for tests (*.spec.ts).")
    parser.add_argument("--scenario", help="Specific scenario ID to generate (e.g. SCN-AUTH-001).")
    parser.add_argument("--force", "-f", action="store_true", help="Overwrite existing test file instead of appending.")
    parser.add_argument("--json", action="store_true", help="Output JSON result.")

    args = parser.parse_args()

    generator = E2EGenerator()
    try:
        res = generator.generate_for_spec(
            spec_path=args.spec,
            output_file=args.output,
            target_scenario_id=args.scenario,
            force=args.force
        )
    except Exception as e:
        if args.json:
            print(json.dumps({"status": "error", "message": str(e)}))
        else:
            print(f"[Error] Failed to generate tests: {e}", file=sys.stderr)
        sys.exit(1)

    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print("\n" + "=" * 70)
        print(" [NGPowers] E2E Test Stub Generator")
        print("=" * 70)
        print(f" Spec File    : {args.spec}")
        print(f" Target File  : {res['target_file']}")
        print(f" Generated    : {res['generated_count']} scenarios ({', '.join(res['generated_scenarios']) or 'None'})")
        print(f" Skipped      : {res['skipped_count']} scenarios ({', '.join(res['skipped_scenarios']) or 'None'})")
        ext_list = [f"{e['scenario_id']} -> {e['target']}" for e in res.get("extend_scenarios", [])]
        print(f" Extended     : {len(ext_list)} scenarios ({', '.join(ext_list) or 'None'})")
        print(f" Regression   : {len(res.get('regression_scenarios', []))} scenarios ({', '.join(res.get('regression_scenarios', [])) or 'None'})")
        print(f" Pushed Down  : {len(res.get('pushed_down_scenarios', []))} scenarios ({', '.join(res.get('pushed_down_scenarios', [])) or 'None'})")
        print("=" * 70 + "\n")


if __name__ == "__main__":
    main()

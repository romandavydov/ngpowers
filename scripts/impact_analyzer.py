#!/usr/bin/env python3
"""
impact_analyzer.py - Monorepo Blast Radius & Impact Analysis Engine.
Analyzes git diffs across multi-service monorepo architectures, builds a static
dependency propagation graph, identifies affected downstream services and capability
specs, and computes targeted regression test commands and risk levels.
"""

import os
import sys
import re
import json
import argparse
import subprocess
from typing import Dict, List, Set, Optional, Any

_script_dir = os.path.dirname(os.path.abspath(__file__))
if _script_dir not in sys.path:  # mutate: disable  # equivalent: sys.path bootstrap
    sys.path.insert(0, _script_dir)

if sys.platform == "win32":  # mutate: disable  # equivalent: platform stdio reconfigure
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

try:
    from load_config import AGENT_ENV_DIRS, get_project_root, get_components, resolve_testing_tiers
except ImportError:
    AGENT_ENV_DIRS = frozenset({
        ".ngpowers", ".agents", ".cursor", ".claude", ".windsurf",
        ".opencode", ".qwen", ".vscode", ".gigacode", ".worktrees",
    })
    def get_project_root():
        return os.getcwd()
    def get_components(project_root=None):
        return {}
    def resolve_testing_tiers(project_root=None):
        return {}


class ImpactAnalyzer:
    """Calculates blast radius and impacted services/specs for monorepo code changes."""

    SHARED_DIRS = ("util", "pkg", "shared", "proto", "common", "libs", "components", "api")
    CONTRACT_PATTERNS = (".proto", "openapi.yaml", "openapi.json", "swagger.json", "swagger.yaml", ".graphql", ".gql", ".avsc")

    def __init__(self, project_root: Optional[str] = None):
        self.project_root = project_root or get_project_root()

    def get_diff_files(self, diff_target: str = "HEAD", staged: bool = False) -> List[str]:
        """Retrieves list of modified file paths relative to project root."""
        cmd = ["git", "diff", "--name-only"]
        if staged:
            cmd.append("--cached")
        elif diff_target and diff_target != "HEAD":
            cmd.append(diff_target)

        try:
            res = subprocess.run(
                cmd,
                cwd=self.project_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=False
            )
            if res.returncode == 0 and res.stdout.strip():
                return [line.strip().replace("\\", "/") for line in res.stdout.splitlines() if line.strip()]
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"Warning: git diff {diff_target} failed: {exc}", file=sys.stderr)

        # Fallback to unstaged changes
        try:
            res = subprocess.run(
                ["git", "diff", "--name-only"],
                cwd=self.project_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=False
            )
            if res.returncode == 0 and res.stdout.strip():
                return [line.strip().replace("\\", "/") for line in res.stdout.splitlines() if line.strip()]
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"Warning: unstaged git diff fallback failed: {exc}", file=sys.stderr)

        return []

    def _get_service_name_from_path(self, file_path: str) -> Optional[str]:
        """Extracts service identifier from path like services/<svc>/... or apps/<app>/..."""
        parts = file_path.split("/")
        if len(parts) >= 2:
            if parts[0] in ("services", "apps", "microservices"):
                return parts[1]
        return None

    def _is_shared_component(self, file_path: str) -> bool:
        """Determines if a path belongs to shared/common libraries."""
        first_part = file_path.split("/")[0].lower()
        return first_part in self.SHARED_DIRS or file_path.startswith("proto/")

    def _scan_all_services(self) -> List[str]:
        """Discovers all service directories in services/ or apps/."""
        services = []
        for parent in ("services", "apps", "microservices"):
            full_parent = os.path.join(self.project_root, parent)
            if os.path.isdir(full_parent):
                for entry in os.listdir(full_parent):
                    if os.path.isdir(os.path.join(full_parent, entry)):
                        services.append(f"{parent}/{entry}")
        return services

    def _find_service_specs(self, service_rel_path: str) -> List[str]:
        """Finds all capability specs and living specs for a given service."""
        specs = []
        full_svc_dir = os.path.join(self.project_root, service_rel_path)
        if not os.path.isdir(full_svc_dir):
            return specs

        ignored_imp_dirs = {".git", "node_modules", "dist", "build", "__pycache__"} | set(AGENT_ENV_DIRS)
        for root, dirs, files in os.walk(full_svc_dir):
            dirs[:] = [d for d in dirs if d not in ignored_imp_dirs]
            for f in files:
                if f in ("service_spec.md", "frontend_spec.md") or f.endswith(".spec.md"):
                    rel = os.path.relpath(os.path.join(root, f), self.project_root).replace("\\", "/")
                    specs.append(rel)
        return specs

    def _find_downstream_importers(self, shared_file: str) -> Set[str]:
        """Scans services for imports referring to the modified shared module."""
        importers: Set[str] = set()
        shared_stem = os.path.splitext(os.path.basename(shared_file))[0]
        shared_dir_name = os.path.dirname(shared_file).split("/")[-1] if "/" in shared_file else ""

        all_services = self._scan_all_services()
        search_terms = [t for t in (shared_stem, shared_dir_name) if len(t) > 2]
        if not search_terms:
            return importers

        pattern = re.compile(r"\b(" + "|".join(re.escape(t) for t in search_terms) + r")\b")

        ignored_imp_dirs = {".git", "node_modules", "dist", "build", "__pycache__"} | set(AGENT_ENV_DIRS)
        for svc in all_services:
            svc_abs = os.path.join(self.project_root, svc)
            matched = False
            for root, dirs, files in os.walk(svc_abs):
                dirs[:] = [d for d in dirs if d not in ignored_imp_dirs]
                for f in files:
                    if f.endswith((".go", ".ts", ".tsx", ".js", ".py")):
                        f_path = os.path.join(root, f)
                        try:
                            with open(f_path, "r", encoding="utf-8", errors="ignore") as src:
                                for line in src:
                                    if ("import" in line or "from " in line or "require(" in line) and pattern.search(line):
                                        svc_name = svc.split("/")[-1]
                                        importers.add(svc_name)
                                        matched = True
                                        break
                        except OSError as exc:
                            print(f"Warning: Could not read {f_path}: {exc}", file=sys.stderr)
                    if matched:
                        break
                if matched:
                    break

        return importers

    def _is_contract_file(self, file_path: str) -> bool:
        """Determines if a file represents an API or data schema contract."""
        f_lower = file_path.lower()
        if any(f_lower.endswith(ext) for ext in self.CONTRACT_PATTERNS):
            return True
        if any(f_lower.startswith(p) for p in ("proto/", "api/contracts/", "schemas/")):
            return True
        return False

    def analyze_impact(self, modified_files: Optional[List[str]] = None, diff_target: str = "HEAD", staged: bool = False) -> Dict[str, Any]:
        """Computes blast radius, downstream dependencies, affected specs, and test plan."""
        files = modified_files if modified_files is not None else self.get_diff_files(diff_target=diff_target, staged=staged)
        
        direct_services: Set[str] = set()
        indirect_services: Set[str] = set()
        shared_modified: List[str] = []
        contracts_modified: List[str] = []
        is_schema_or_migration = False

        for f in files:
            svc = self._get_service_name_from_path(f)
            if svc:
                direct_services.add(svc)
            elif self._is_shared_component(f):
                shared_modified.append(f)
                importers = self._find_downstream_importers(f)
                indirect_services.update(importers)

            if self._is_contract_file(f):
                contracts_modified.append(f)

            # Check if migrations or DB schemas were touched
            if ".sql" in f or "migration" in f.lower() or "schema" in f.lower():
                is_schema_or_migration = True

        # Cross-reference with declared components and depends_on graph in config.yml
        declared_comps = get_components(self.project_root)
        comp_paths = {}
        for c_name, c_data in declared_comps.items():
            if isinstance(c_data, dict):
                comp_paths[c_name] = c_data.get("path", c_name).replace("\\", "/").rstrip("/")

        for comp_name, comp_data in declared_comps.items():
            if not isinstance(comp_data, dict):
                continue
            c_path = comp_paths.get(comp_name, comp_name)
            if any(f.startswith(c_path + "/") or f == c_path for f in files):
                direct_services.add(comp_name)

            deps = comp_data.get("depends_on", [])
            for dep in deps:
                dep_path = comp_paths.get(dep, dep).rstrip("/")
                dep_touched = (
                    dep in direct_services
                    or any(dep in sm for sm in shared_modified)
                    or any(dep in cm for cm in contracts_modified)
                    or any(f.startswith(dep_path + "/") or f == dep_path for f in files)
                    or any(f.startswith(dep + "/") or f == dep for f in files)
                )
                if dep_touched and comp_name not in direct_services:
                    indirect_services.add(comp_name)

        all_affected_services = sorted(list(direct_services | indirect_services))

        # Discover affected specs
        affected_specs: Set[str] = set()
        for svc in all_affected_services:
            # Check in services/<svc> or apps/<svc>
            for p in (f"services/{svc}", f"apps/{svc}", f"microservices/{svc}"):
                for s in self._find_service_specs(p):
                    affected_specs.add(s)

        # If baseline service_spec.md exists, always include if multiple services affected
        root_spec = os.path.join(self.project_root, "service_spec.md")
        if os.path.isfile(root_spec) and (len(all_affected_services) > 1 or shared_modified or contracts_modified):
            affected_specs.add("service_spec.md")

        # Determine Risk Level
        if contracts_modified or is_schema_or_migration or len(shared_modified) > 0 or len(all_affected_services) > 2:
            risk_level = "HIGH"
        elif len(all_affected_services) > 1 or any("api" in f.lower() or "route" in f.lower() for f in files):
            risk_level = "MEDIUM"
        else:
            risk_level = "LOW"

        # Formulate recommended targeted test commands
        recommended_tests: List[str] = []
        for svc in all_affected_services:
            svc_dir = f"services/{svc}"
            if os.path.isdir(os.path.join(self.project_root, svc_dir)):
                recommended_tests.append(f"go test -v ./{svc_dir}/...")
            app_dir = f"apps/{svc}"
            if os.path.isdir(os.path.join(self.project_root, app_dir)):
                recommended_tests.append(f"npm test --prefix {app_dir}")

        if not recommended_tests and files:
            recommended_tests.append("python -m unittest discover tests/")

        affected_specs_list = sorted(list(affected_specs))
        tiered_plan = self._build_tiered_test_plan(all_affected_services, affected_specs_list, recommended_tests)

        return {
            "status": "success",
            "diff_target": diff_target,
            "modified_files_count": len(files),
            "modified_files": files,
            "risk_level": risk_level,
            "direct_services": sorted(list(direct_services)),
            "indirect_services": sorted(list(indirect_services)),
            "all_affected_services": all_affected_services,
            "shared_modified": shared_modified,
            "contracts_modified": contracts_modified,
            "affected_specs": affected_specs_list,
            "recommended_tests": recommended_tests,
            **tiered_plan,
        }

    def _extract_spec_ids(self, spec_files: List[str]) -> List[str]:
        """Extract frontmatter id or spec stem IDs from affected specification paths."""
        spec_ids: Set[str] = set()
        id_re = re.compile(r"^id:\s*['\"]?([A-Z0-9_\-]+)['\"]?\s*$", re.IGNORECASE)
        for rel_spec in spec_files:
            abs_spec = rel_spec if os.path.isabs(rel_spec) else os.path.join(self.project_root, rel_spec)
            found_id = None
            if os.path.isfile(abs_spec):
                try:
                    with open(abs_spec, "r", encoding="utf-8", errors="ignore") as f:
                        for _ in range(25):
                            line = f.readline()
                            if not line:
                                break
                            m = id_re.match(line.strip())
                            if m:
                                found_id = m.group(1).strip()
                                break
                except OSError:
                    pass
            if not found_id:
                base = os.path.basename(rel_spec)
                if base.endswith(".spec.md") or base.endswith(".delta.md"):
                    stem = base.rsplit(".", 2)[0]
                    found_id = re.sub(r"[^A-Z0-9_\-]", "_", stem.upper()).strip("_")
            if found_id:
                spec_ids.add(found_id)
        return sorted(spec_ids)

    def _build_tiered_test_plan(
        self,
        all_affected_services: List[str],
        affected_specs: List[str],
        unit_cmds: List[str],
    ) -> Dict[str, Any]:
        """Build L1 (PR Gate) and L3 (Release Gate) commands with selective E2E tags."""
        tiers = resolve_testing_tiers(self.project_root) if resolve_testing_tiers else {}
        default_exec = str((tiers or {}).get("default_execution_tier") or "pr_gate")
        spec_ids = self._extract_spec_ids(affected_specs)
        targeted_e2e_tags = (["@smoke"] + [f"@spec:{sid}" for sid in spec_ids]) if (all_affected_services or spec_ids) else []

        pr_cmds = list(unit_cmds)
        release_cmds = list(unit_cmds)
        configured_e2e_paths: Dict[str, Dict[str, Any]] = {}

        for tier_key, qa_cmd in (("api_e2e", "api-e2e"), ("ui_e2e", "playwright")):
            t_cfg = tiers.get(tier_key) if isinstance(tiers, dict) else None
            if not isinstance(t_cfg, dict) or not t_cfg.get("enabled"):
                continue
            configured_e2e_paths[tier_key] = {
                "path": t_cfg.get("abs_path") or t_cfg.get("raw_path") or "",
                "is_external": bool(t_cfg.get("is_external", False)),
                "repo_mode": str(t_cfg.get("repo_mode") or "same_repo"),
            }
            if targeted_e2e_tags:
                grep_expr = "|".join(targeted_e2e_tags)
                pr_cmds.append(f'ngpowers triage-qa {qa_cmd} --tier pr --grep "{grep_expr}"')
            else:
                pr_cmds.append(f"ngpowers triage-qa {qa_cmd} --tier pr")
            release_cmds.append(f"ngpowers triage-qa {qa_cmd} --tier release")

        return {
            "execution_tier_default": default_exec,
            "targeted_e2e_tags": targeted_e2e_tags,
            "pr_recommended_tests": pr_cmds,
            "release_recommended_tests": release_cmds,
            "configured_e2e_paths": configured_e2e_paths,
        }


def analyze_monorepo_impact(
    modified_files: Optional[List[str]] = None,
    diff_target: str = "HEAD",
    staged: bool = False,
    project_root: Optional[str] = None
) -> Dict[str, Any]:
    """Public helper function for monorepo impact analysis."""
    analyzer = ImpactAnalyzer(project_root=project_root)
    return analyzer.analyze_impact(modified_files=modified_files, diff_target=diff_target, staged=staged)


def main():
    parser = argparse.ArgumentParser(description="NGPowers Monorepo Blast Radius & Impact Analysis Engine")
    parser.add_argument("--diff-target", default="HEAD", help="Git diff target (e.g. HEAD, <target_branch>...HEAD)")
    parser.add_argument("--staged", action="store_true", help="Analyze staged changes (--cached)")
    parser.add_argument("--files", nargs="*", help="Optional explicit list of modified files")
    parser.add_argument("--json", action="store_true", help="Output JSON result")

    args = parser.parse_args()

    analyzer = ImpactAnalyzer()
    res = analyzer.analyze_impact(modified_files=args.files, diff_target=args.diff_target, staged=args.staged)

    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        risk_color = "🔴" if res["risk_level"] == "HIGH" else ("🟡" if res["risk_level"] == "MEDIUM" else "🟢")
        print("\n" + "=" * 70)
        print(f" [NGPowers Monorepo Impact Analysis] Risk Level: {risk_color} {res['risk_level']}")
        print(f" Modified Files: {res['modified_files_count']} | Affected Services: {len(res['all_affected_services'])}")
        print("=" * 70)
        if res["direct_services"]:
            print(" 🎯 Direct Services    : " + ", ".join(res["direct_services"]))
        if res["indirect_services"]:
            print(" 🔄 Indirect Services  : " + ", ".join(res["indirect_services"]))
        if res["shared_modified"]:
            print(" 📦 Shared Modules     : " + ", ".join(res["shared_modified"]))
        if res["affected_specs"]:
            print("\n 🧭 Affected Specifications:")
            for spec in res["affected_specs"]:
                print(f"    - {spec}")
        if res["recommended_tests"]:
            print("\n 🧪 Recommended Targeted Tests:")
            for cmd in res["recommended_tests"]:
                print(f"    $ {cmd}")
        if res.get("pr_recommended_tests") and res["pr_recommended_tests"] != res["recommended_tests"]:
            print("\n ⚡ PR Gate Tests (L1):")
            for cmd in res["pr_recommended_tests"]:
                print(f"    $ {cmd}")
        if res.get("release_recommended_tests") and res["release_recommended_tests"] != res["recommended_tests"]:
            print("\n 🚀 Release Gate Tests (L3):")
            for cmd in res["release_recommended_tests"]:
                print(f"    $ {cmd}")
        print("=" * 70 + "\n")


if __name__ == "__main__":
    main()

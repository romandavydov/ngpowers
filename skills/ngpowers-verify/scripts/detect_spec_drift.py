#!/usr/bin/env python3
"""
detect_spec_drift.py - Architectural Spec Drift & Sync Detector (GRACE / MoAI-ADK standard).
Detects code modifications that outpace service_spec.md updates, preventing documentation rot.
"""

import os
import sys
import re
import json
import subprocess
import argparse

def _bootstrap_ngpowers():
    for start in (os.environ.get("FRAMEWORK_ROOT", ""), os.path.realpath(__file__), os.path.abspath(__file__), os.getcwd()):
        if not start:
            continue
        curr = start if os.path.isdir(start) else os.path.dirname(start)
        while curr != os.path.dirname(curr):
            for sub in ("scripts", os.path.join(".ngpowers", "scripts"), os.path.join(".agents", "scripts")):
                cand = os.path.join(curr, sub)
                if os.path.isfile(os.path.join(cand, "load_config.py")):
                    if cand not in sys.path:
                        sys.path.insert(0, cand)
                    from load_config import bootstrap_framework_paths
                    return bootstrap_framework_paths()
            curr = os.path.dirname(curr)

_bootstrap_ngpowers()
from load_config import get_project_root

def run_cmd(cmd, cwd=None):
    res = subprocess.run(cmd, shell=True, capture_output=True, text=True, cwd=cwd)
    if res.returncode != 0:
        return False, res.stdout, res.stderr
    return True, res.stdout, res.stderr

def find_component_specs(project_root):
    spec_files = []
    for root, dirs, files in os.walk(project_root):
        dirs[:] = [d for d in dirs if d not in (".git", "node_modules", ".next", "dist", "build", ".turbo", ".out", ".ngpowers", ".agents", "vendor", "__pycache__")]
        for file in files:
            if file in ("service_spec.md", "frontend_spec.md") or file.endswith(".spec.md"):
                spec_files.append(os.path.join(root, file))
    return spec_files

def get_git_commit_time(file_path, cwd):
    full_path = os.path.join(cwd, file_path) if not os.path.isabs(file_path) else file_path
    if os.path.exists(full_path):
        return int(os.path.getmtime(full_path))
    return 0

def check_spec_drift_for_component(spec_path, project_root):
    comp_dir = os.path.dirname(spec_path)
    rel_spec_path = os.path.relpath(spec_path, project_root).replace("\\", "/")
    rel_comp_dir = os.path.relpath(comp_dir, project_root).replace("\\", "/")

    if not os.path.exists(spec_path):
        return {"has_drift": False}

    spec_commit_time = get_git_commit_time(rel_spec_path, project_root)

    # Read spec content for Ground Truth link pointers
    with open(spec_path, "r", encoding="utf-8", errors="ignore") as f:
        spec_content = f.read()

    newer_code_files = []
    unpointed_code_files = []

    for root, dirs, files in os.walk(comp_dir):
        dirs[:] = [d for d in dirs if d not in (".git", "node_modules", ".next", "dist", "build", ".turbo", ".out", ".ngpowers", ".agents", "vendor", "__pycache__")]
        for file in files:
            ext = os.path.splitext(file)[1].lower()
            if ext in (".go", ".py", ".ts", ".js", ".sql", ".proto") and file not in ("service_spec.md", "frontend_spec.md"):
                code_abs = os.path.join(root, file)
                rel_code = os.path.relpath(code_abs, project_root).replace("\\", "/")

                # 1. Git commit timestamp check
                code_commit_time = get_git_commit_time(rel_code, project_root)
                if spec_commit_time > 0 and code_commit_time > spec_commit_time + 60:
                    newer_code_files.append(rel_code)

                # 2. Ground Truth pointer verification
                file_base = os.path.basename(rel_code)
                if file_base not in spec_content and rel_code not in spec_content:
                    # Ignore test files and mocks from unpointed list
                    if not ("test" in file_base.lower() or "mock" in file_base.lower() or "pb.go" in file_base):
                        unpointed_code_files.append(rel_code)

    # 3. Ground Truth clickable link verification: detect broken file pointers in spec
    broken_pointers = []
    # Match markdown links: [text](file:///path) or [text](path)
    link_matches = re.findall(r'\[([^\]]+)\]\((?:file:///)?([^\)#]+)(?:#[^\)]*)?\)', spec_content)
    for link_text, raw_target in link_matches:
        target = raw_target.strip()
        if target.startswith("http://") or target.startswith("https://") or target.startswith("mailto:") or not target:
            continue
        # Check absolute or relative paths
        norm_target = target.replace("\\", "/")
        if norm_target.startswith("/"):
            norm_target = norm_target.lstrip("/")

        candidates = [
            os.path.join(project_root, norm_target),
            os.path.join(comp_dir, norm_target),
            norm_target
        ]
        if not any(os.path.exists(c) for c in candidates):
            broken_pointers.append(target)

    has_drift = len(newer_code_files) > 0 or len(unpointed_code_files) > 0 or len(broken_pointers) > 0
    return {
        "component_dir": rel_comp_dir,
        "spec_file": rel_spec_path,
        "has_drift": has_drift,
        "newer_code_files_count": len(newer_code_files),
        "newer_code_files": newer_code_files,
        "unpointed_code_files_count": len(unpointed_code_files),
        "unpointed_code_files": unpointed_code_files,
        "broken_pointers_count": len(broken_pointers),
        "broken_pointers": broken_pointers
    }

def detect_all_spec_drift(project_root=None):
    if not project_root:
        project_root = get_project_root()

    specs = find_component_specs(project_root)
    drift_results = []
    total_drifting_components = 0

    for spec_path in specs:
        res = check_spec_drift_for_component(spec_path, project_root)
        if res.get("has_drift"):
            total_drifting_components += 1
        drift_results.append(res)

    has_any_drift = total_drifting_components > 0

    return {
        "status": "warning" if has_any_drift else "success",
        "has_drift": has_any_drift,
        "drifting_components_count": total_drifting_components,
        "total_specs_scanned": len(specs),
        "results": drift_results
    }

def render_drift_report(res):
    lines = []
    lines.append("[NGPowers] Architectural Spec Drift & Sync Detector")
    lines.append("=" * 80)
    lines.append(f"Scanned {res['total_specs_scanned']} component spec(s) | Drifting Components: {res['drifting_components_count']}\n")

    if not res["has_drift"]:
        lines.append("[OK] Zero Spec Drift detected. All living specifications are up-to-date with code modifications.")
        return "\n".join(lines)

    lines.append("[!] Spec Drift Warnings Detected (Code modified after service_spec.md):")
    lines.append("-" * 80)

    for item in res["results"]:
        if item.get("has_drift"):
            lines.append(f"  * Component: [{item['component_dir']}](file:///{item['component_dir']})")
            lines.append(f"    Spec File:  [{item['spec_file']}](file:///{item['spec_file']})")

            if item.get("newer_code_files_count"):
                lines.append(f"    Git Commits Lag ({item['newer_code_files_count']} code files committed after spec update):")
                for cf in item["newer_code_files"][:5]:
                    lines.append(f"      - [{cf}](file:///{cf})")

            if item.get("unpointed_code_files_count"):
                lines.append(f"    Unpointed Code Files ({item['unpointed_code_files_count']} files missing Ground Truth link pointers in spec):")
                for uf in item["unpointed_code_files"][:5]:
                    lines.append(f"      - [{uf}](file:///{uf})")

            lines.append("    Recommendation: Run 'ngpowers sync-delta-spec --delta <path>' to reconcile living specs.")
            lines.append("")

    return "\n".join(lines)

def main():
    parser = argparse.ArgumentParser(description="Architectural Spec Drift & Sync Detector (GRACE / MoAI-ADK standard).")
    parser.add_argument("--json", action="store_true", help="Output result as JSON.")
    args = parser.parse_args()

    res = detect_all_spec_drift()
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(render_drift_report(res))

if __name__ == "__main__":
    main()

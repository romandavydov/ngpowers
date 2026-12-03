#!/usr/bin/env python3
"""
check_refactor_impact.py - Refactor Impact & Blast Radius Analyzer.
Scans codebase for usages of specified symbols/functions/structs before refactoring to prevent butterfly-effect bugs.
"""

import os
import sys
import re
import json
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
from load_config import AGENT_ENV_DIRS, get_project_root

def analyze_refactor_impact(symbol_name, search_dir=None):
    project_root = get_project_root()
    if not search_dir:
        search_dir = project_root

    pattern = re.compile(r'\b' + re.escape(symbol_name) + r'\b')
    impacted_files = {}
    total_occurrences = 0
    ignored_dirs = {".git", "node_modules", "__pycache__", "vendor"} | set(AGENT_ENV_DIRS)

    for root, dirs, files in os.walk(search_dir):
        dirs[:] = [d for d in dirs if d not in ignored_dirs]
        for file in files:
            ext = os.path.splitext(file)[1].lower()
            if ext not in (".go", ".py", ".ts", ".js", ".sql", ".json", ".yaml", ".yml", ".md"):
                continue

            full_path = os.path.join(root, file)
            try:
                rel_path = os.path.relpath(full_path, project_root).replace("\\", "/")
            except ValueError:
                rel_path = os.path.relpath(full_path, search_dir).replace("\\", "/")

            try:
                with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
                    for line_num, line in enumerate(f, 1):
                        if pattern.search(line):
                            if rel_path not in impacted_files:
                                impacted_files[rel_path] = []
                            impacted_files[rel_path].append({
                                "line": line_num,
                                "snippet": line.strip()[:120]
                            })
                            total_occurrences += 1
            except Exception as e:
                print(f"Warning scanning {full_path}: {e}", file=sys.stderr)

    return {
        "symbol": symbol_name,
        "total_occurrences": total_occurrences,
        "impacted_files_count": len(impacted_files),
        "impacted_files": impacted_files
    }

def render_impact_report(res):
    lines = []
    lines.append(f"[NGPowers] Refactor Impact Analysis for Symbol: '{res['symbol']}'")
    lines.append("=" * 80)
    lines.append(f"Total Occurrences: {res['total_occurrences']} across {res['impacted_files_count']} file(s).\n")

    if not res["impacted_files"]:
        lines.append("No occurrences found across codebase.")
        return "\n".join(lines)

    lines.append("Impacted Files & Call Sites (Include these in prd.md Delta Specs):")
    lines.append("-" * 80)

    for file, calls in res["impacted_files"].items():
        lines.append(f"* [{file}](file:///{file}) ({len(calls)} references):")
        for c in calls[:5]: # show top 5 lines per file
            lines.append(f"    L{c['line']}: {c['snippet']}")
        if len(calls) > 5:
            lines.append(f"    ... and {len(calls) - 5} more references in this file.")
        lines.append("")

    return "\n".join(lines)

def main():
    parser = argparse.ArgumentParser(description="Refactor Impact & Blast Radius Analyzer.")
    parser.add_argument("--symbol", required=True, help="Symbol, function, or struct name to search.")
    parser.add_argument("--dir", default=None, help="Directory to search (default: project root).")
    parser.add_argument("--json", action="store_true", help="Output result as JSON.")
    args = parser.parse_args()

    res = analyze_refactor_impact(args.symbol, args.dir)
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(render_impact_report(res))

if __name__ == "__main__":
    main()

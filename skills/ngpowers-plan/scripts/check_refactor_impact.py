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

def get_project_root():
    curr = os.path.abspath(os.path.dirname(__file__))
    while curr != os.path.dirname(curr):
        if os.path.exists(os.path.join(curr, ".git")):
            return curr
        curr = os.path.dirname(curr)
    return os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

def analyze_refactor_impact(symbol_name, search_dir=None):
    project_root = get_project_root()
    if not search_dir:
        search_dir = project_root

    pattern = re.compile(r'\b' + re.escape(symbol_name) + r'\b')
    impacted_files = {}
    total_occurrences = 0

    for root, dirs, files in os.walk(search_dir):
        dirs[:] = [d for d in dirs if d not in (".git", "node_modules", ".ngpowers", ".agents", "__pycache__", "vendor")]
        for file in files:
            ext = os.path.splitext(file)[1].lower()
            if ext not in (".go", ".py", ".ts", ".js", ".sql", ".json", ".yaml", ".yml", ".md"):
                continue

            full_path = os.path.join(root, file)
            rel_path = os.path.relpath(full_path, project_root).replace("\\", "/")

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

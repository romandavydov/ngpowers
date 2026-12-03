#!/usr/bin/env python3
import os
import sys
import re
import json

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

DANGEROUS_PATTERNS = [
    (r"DROP\s+COLUMN", "CRITICAL", "Dropping a column breaks zero-downtime deployment. Use the Expand-and-Contract pattern."),
    (r"DROP\s+TABLE", "CRITICAL", "Dropping a table will break queries in running application instances."),
    (r"RENAME\s+COLUMN", "HIGH", "Renaming a column breaks the live application version. Add a new column and backfill instead."),
    (r"RENAME\s+TO", "HIGH", "Renaming a table breaks queries in the live application version."),
    (r"ALTER\s+COLUMN\s+.*\s+SET\s+NOT\s+NULL", "MEDIUM", "Adding NOT NULL without a DEFAULT can fail inserts from older application instances.")
]

def analyze_migration_file(filepath):
    issues = []
    if not os.path.exists(filepath):
        return issues

    with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
        content = f.read()

    lines = content.splitlines()
    for line_idx, line in enumerate(lines, 1):
        # Ignore comments
        clean_line = re.sub(r"--.*$", "", line).strip()
        if not clean_line:
            continue

        for pattern, severity, recommendation in DANGEROUS_PATTERNS:
            if re.search(pattern, clean_line, re.IGNORECASE):
                issues.append({
                    "file": filepath,
                    "line": line_idx,
                    "severity": severity,
                    "statement": clean_line,
                    "recommendation": recommendation
                })
    return issues

def triage_db(target_dir="."):
    migration_files = []
    for root, _, files in os.walk(target_dir):
        for file in files:
            if file.endswith(".sql") and ("migration" in root.lower() or "migrations" in root.lower() or file.startswith("V") or file.endswith(".up.sql")):
                migration_files.append(os.path.join(root, file))

    if not migration_files:
        print(json.dumps({"status": "success", "message": "No SQL migration files found or all checked."}))
        sys.exit(0)

    all_issues = []
    for mig_file in migration_files:
        all_issues.extend(analyze_migration_file(mig_file))

    if not all_issues:
        print(json.dumps({"status": "success", "message": f"Checked {len(migration_files)} migration file(s). No dangerous DDL operations detected."}))
        sys.exit(0)

    print(json.dumps({
        "status": "unsafe_migrations",
        "total_files_checked": len(migration_files),
        "total_issues": len(all_issues),
        "issues": all_issues
    }, indent=2, ensure_ascii=False))
    sys.exit(1)

if __name__ == "__main__":
    if any(arg in ("-h", "--help") for arg in sys.argv[1:]):
        print("Usage: ngpowers triage-db [target_dir]")
        sys.exit(0)
    target = sys.argv[1] if len(sys.argv) > 1 else "."
    triage_db(target)

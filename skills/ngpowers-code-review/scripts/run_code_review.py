#!/usr/bin/env python3
import os
import sys
import json
import argparse
import subprocess
import re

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
from state_db import StateDB, resolve_db_path

SECURITY_RULES = [
    {
        "name": "Hardcoded Secrets / Tokens",
        "pattern": r"(?i)(api[_-]?key|secret|password|bearer|private[_-]?key)\s*[:=]\s*['\"](?!.*(?:env|process|os\.getenv|env::))[a-zA-Z0-9_\-\.\:\/]{8,}['\"]",
        "severity": "high",
        "desc": "Possible hardcoded secret or API token detected."
    },
    {
        "name": "TLS Validation Disabled (InsecureSkipVerify)",
        "pattern": r"(?i)(InsecureSkipVerify\s*:\s*true|rejectUnauthorized\s*:\s*false|verify\s*=\s*False)",
        "severity": "high",
        "desc": "TLS Certificate validation is disabled! Risk of MITM attack."
    },
    {
        "name": "Possible SQL / LDAP Injection",
        "pattern": r"(?i)(fmt\.Sprintf\(.*(?:SELECT|INSERT|UPDATE|DELETE|objectClass).*|\.Query\(.*?\+.*?|\.Execute\(.*?\+.*?)",
        "severity": "high",
        "desc": "Possible raw string concatenation in SQL or LDAP query."
    },
    {
        "name": "Skipped Test Detection",
        "pattern": r"(?i)(t\.Skip|describe\.skip|it\.skip|@unittest\.skip)",
        "severity": "medium",
        "desc": "Skipped unit test marker detected in test files."
    }
]

def get_git_diff(target_branch="HEAD"):
    cmd = f"git diff {target_branch}"
    res = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    if res.returncode == 0:
        return res.stdout
    return ""

def run_code_review(diff_text, task_id=None, resolved_db=None):
    findings = []
    lines = diff_text.splitlines()
    current_file = "Unknown"
    line_num = 0

    for line in lines:
        if line.startswith("+++ b/"):
            current_file = line[6:].strip()
            line_num = 0
            continue

        if line.startswith("@@"):
            match = re.search(r"\+(\d+)", line)
            if match:
                line_num = int(match.group(1)) - 1
            continue

        if line.startswith("+") and not line.startswith("+++"):
            line_num += 1
            code_line = line[1:]

            for rule in SECURITY_RULES:
                if re.search(rule["pattern"], code_line):
                    findings.append({
                        "file": current_file,
                        "line": line_num,
                        "rule": rule["name"],
                        "severity": rule["severity"],
                        "description": rule["desc"],
                        "code_snippet": code_line.strip()
                    })

    verdict = "APPROVED"
    high_sev_count = sum(1 for f in findings if f["severity"] == "high")

    if high_sev_count > 0:
        verdict = "CHANGES_REQUESTED"

    # Log vulnerabilities into state.db if task_id provided
    if task_id and resolved_db and os.path.exists(resolved_db):
        try:
            db = StateDB(resolved_db)
            for f in findings:
                if f["severity"] == "high":
                    db.add_vulnerability(task_id, "high", f["file"], f["line"], f"{f['rule']}: {f['description']}")
                else:
                    db.add_defect(task_id, f["file"], f["line"], f"{f['rule']}: {f['description']}")
        except Exception as e:
            print(f"Warning logging review findings to DB: {e}", file=sys.stderr)

    return {
        "status": "success",
        "verdict": verdict,
        "high_severity_count": high_sev_count,
        "total_findings": len(findings),
        "findings": findings
    }

def main():
    parser = argparse.ArgumentParser(description="Automated Code Review Engine for NGPowers")
    parser.add_argument("--diff-target", default="HEAD", help="Git diff target (e.g. HEAD, main...HEAD)")
    parser.add_argument("--task", default=None, help="Task ID to log findings in state.db")
    parser.add_argument("--db", default=None, help="Path to SQLite database file")

    args = parser.parse_args()

    diff_text = get_git_diff(args.diff_target)
    if not diff_text.strip():
        # Fallback to checking unstaged changes if HEAD diff is empty
        diff_text = get_git_diff("")

    resolved_db = resolve_db_path(args.db)
    res = run_code_review(diff_text, args.task, resolved_db)
    print(json.dumps(res, indent=2, ensure_ascii=False))

    if res["verdict"] == "CHANGES_REQUESTED":
        sys.exit(1)

if __name__ == "__main__":
    main()

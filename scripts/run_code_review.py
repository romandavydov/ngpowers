#!/usr/bin/env python3
"""
run_code_review.py - Canonical Adversarial 'Devil's Advocate' Code Review & SAST Gate.
Performs independent static analysis on git diffs, identifying security vulnerabilities,
concurrency leaks, suppressed errors, missing timeouts, and skipped tests.
Integrates with SQLite state.db and pre-commit quality gates.
"""

import os
import sys
import re
import json
import argparse
import subprocess
from typing import Dict, List, Optional, Any

_script_dir = os.path.dirname(os.path.abspath(__file__))
if _script_dir not in sys.path:
    sys.path.insert(0, _script_dir)

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

try:
    from load_config import get_project_root
except ImportError:
    def get_project_root():
        return os.getcwd()

try:
    from state_db import StateDB, resolve_db_path
except ImportError:
    StateDB = None
    resolve_db_path = None


DEVILS_ADVOCATE_RULES = [
    {
        "name": "Hardcoded Secrets / Tokens",
        "pattern": r"(?i)(api[_-]?key|secret|password|bearer|private[_-]?key)\s*[:=]\s*['\"](?!.*(?:env|process|os\.getenv|env::))[a-zA-Z0-9_\-\.\:\/]{8,}['\"]",
        "severity": "high",
        "desc": "Hardcoded secret or API token detected in code."
    },
    {
        "name": "TLS Validation Disabled (InsecureSkipVerify)",
        "pattern": r"(?i)(InsecureSkipVerify\s*:\s*true|rejectUnauthorized\s*:\s*false|verify\s*=\s*False)",
        "severity": "high",
        "desc": "TLS Certificate validation is disabled (Risk of MITM attack)."
    },
    {
        "name": "Possible SQL / LDAP Injection",
        "pattern": r"(?i)(fmt\.Sprintf\(.*(?:SELECT|INSERT|UPDATE|DELETE|objectClass).*|\.Query\(.*?\+.*?|\.Execute\(.*?\+.*?)",
        "severity": "high",
        "desc": "Possible raw string concatenation in SQL or LDAP query."
    },
    {
        "name": "Command / Shell Injection",
        "pattern": r"(?i)(exec\.Command\(.*?\+.*?|subprocess\.(?:run|Popen)\(.*shell\s*=\s*True.*?\+.*?|os\.system\(.*?\+.*?)",
        "severity": "high",
        "desc": "Dynamic string concatenation in shell command execution."
    },
    {
        "name": "Suppressed Error Handling",
        "pattern": r"(?:\b_\s*=\s*err\b|\b_\s*=\s*[a-zA-Z0-9_.]*(?:Save|Delete|Update|Close|Exec|Query)\b|catch\s*\([^\)]*\)\s*\{\s*\}|except(?:\s+\w+)?\s*:\s*pass\b)",
        "severity": "high",
        "desc": "Explicit error suppression detected (swallowed error without logging/handling)."
    },
    {
        "name": "Skipped Test Marker",
        "pattern": r"(?i)(t\.Skip|describe\.skip|it\.skip|@unittest\.skip)",
        "severity": "medium",
        "desc": "Skipped test marker detected in test files."
    },
    {
        "name": "Unbounded Context in Network/DB Call",
        "pattern": r"(?i)(?:http\.(?:Get|Post|NewRequest)|db\.Query|db\.Exec)\(.*context\.Background\(\)",
        "severity": "medium",
        "desc": "Direct use of context.Background() in network or database call without explicit timeout."
    },
    {
        "name": "Nil Result and Nil Error (Ambiguous Return)",
        "pattern": r"return\s+nil\s*,\s*nil\b",
        "severity": "medium",
        "desc": "Returning (nil, nil) creates ambiguous state where neither value nor error is returned."
    }
]


class CodeReviewer:
    """Independent hostile reviewer for git diffs."""

    def __init__(self, project_root: Optional[str] = None):
        self.project_root = project_root or get_project_root()

    def get_git_diff(self, target_branch: str = "HEAD", staged: bool = False) -> str:
        """Retrieves unified git diff text."""
        cmd = ["git", "diff"]
        if staged:
            cmd.append("--cached")
        elif target_branch and target_branch != "HEAD":
            cmd.append(target_branch)

        try:
            res = subprocess.run(
                cmd,
                cwd=self.project_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=True if sys.platform == "win32" else False
            )
            if res.returncode == 0:
                return res.stdout or ""
        except Exception:
            pass

        # Fallback to unstaged diff
        try:
            res = subprocess.run(
                ["git", "diff"],
                cwd=self.project_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=True if sys.platform == "win32" else False
            )
            return res.stdout or ""
        except Exception:
            return ""

    @staticmethod
    def _is_test_or_scanner_file(file_path: str) -> bool:
        norm = file_path.replace("\\", "/").lower()
        base = os.path.basename(norm)
        if base == "run_code_review.py" or base == "security_owasp_scan.py" or norm.endswith(".md"):
            return True
        if "/tests/" in f"/{norm}" or "/__tests__/" in f"/{norm}":
            return True
        if (
            base.startswith("test_")
            or base.endswith("_test.go")
            or base.endswith("_test.py")
            or ".spec." in base
            or ".test." in base
        ):
            return True
        return False

    @staticmethod
    def _is_comment_or_suppressed(code_line: str) -> bool:
        stripped = code_line.strip()
        if not stripped:
            return True
        # Skip pure comment lines
        if (
            stripped.startswith("//")
            or stripped.startswith("#")
            or stripped.startswith("/*")
            or stripped.startswith("*")
        ):
            return True
        # Check inline suppression directives
        if re.search(r"(?i)(?://|#)\s*(?:nolint|nosec|ngpowers-ignore)\b", code_line):
            return True
        return False

    def review_diff(
        self,
        diff_text: str,
        task_id: Optional[str] = None,
        db_path: Optional[str] = None,
        include_tests: bool = False
    ) -> Dict[str, Any]:
        """Scans added diff lines against Devil's Advocate SAST rules."""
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

                if self._is_comment_or_suppressed(code_line):
                    continue

                is_test_file = not include_tests and self._is_test_or_scanner_file(current_file)

                for rule in DEVILS_ADVOCATE_RULES:
                    if is_test_file and rule["name"] != "Skipped Test Marker":
                        continue
                    if is_test_file and os.path.basename(current_file) == "test_code_review.py":
                        continue
                    if re.search(rule["pattern"], code_line):
                        findings.append({
                            "file": current_file,
                            "line": line_num,
                            "rule": rule["name"],
                            "severity": rule["severity"],
                            "description": rule["desc"],
                            "code_snippet": code_line.strip()
                        })

        high_count = sum(1 for f in findings if f["severity"] == "high")
        medium_count = sum(1 for f in findings if f["severity"] == "medium")
        verdict = "CHANGES_REQUESTED" if high_count > 0 else "APPROVED"

        # Log findings to state.db if available
        if task_id and StateDB and resolve_db_path:
            try:
                resolved = db_path or resolve_db_path(project_root=self.project_root)
                if resolved and os.path.exists(resolved):
                    db = StateDB(resolved)
                    for f in findings:
                        if f["severity"] == "high":
                            db.add_vulnerability(
                                task_id=task_id,
                                severity="high",
                                file_path=f["file"],
                                line_number=f["line"],
                                description=f"[{f['rule']}] {f['description']}"
                            )
                        else:
                            db.add_defect(
                                task_id=task_id,
                                file_path=f["file"],
                                line_number=f["line"],
                                description=f"[{f['rule']}] {f['description']}"
                            )
            except Exception as e:
                print(f"Warning: Failed to log code review findings to state.db: {e}", file=sys.stderr)

        return {
            "status": "success",
            "verdict": verdict,
            "high_severity_count": high_count,
            "medium_severity_count": medium_count,
            "total_findings": len(findings),
            "findings": findings
        }


def run_code_review(
    diff_target: str = "HEAD",
    task_id: Optional[str] = None,
    staged: bool = False,
    project_root: Optional[str] = None
) -> Dict[str, Any]:
    """Public helper function for code review execution."""
    reviewer = CodeReviewer(project_root=project_root)
    diff_text = reviewer.get_git_diff(target_branch=diff_target, staged=staged)
    return reviewer.review_diff(diff_text, task_id=task_id)


def main():
    parser = argparse.ArgumentParser(description="NGPowers Canonical Adversarial Code Review & SAST Gate")
    parser.add_argument("--diff-target", default="HEAD", help="Git diff target (e.g. HEAD, main...HEAD)")
    parser.add_argument("--staged", action="store_true", help="Check staged changes (--cached)")
    parser.add_argument("--task", default=None, help="Task ID to log findings in state.db")
    parser.add_argument("--strict", action="store_true", help="Fail also on medium severity warnings")
    parser.add_argument("--json", action="store_true", help="Output JSON result")

    args = parser.parse_args()

    reviewer = CodeReviewer()
    diff_text = reviewer.get_git_diff(target_branch=args.diff_target, staged=args.staged)
    res = reviewer.review_diff(diff_text, task_id=args.task)

    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        status_badge = "🟢 " + res["verdict"] if res["verdict"] == "APPROVED" else "🔴 " + res["verdict"]
        print("\n" + "=" * 70)
        print(f" [NGPowers Adversarial Code Review] {status_badge}")
        print(f" High Severity: {res['high_severity_count']} | Medium Severity: {res['medium_severity_count']}")
        print("=" * 70)
        if res["findings"]:
            for f in res["findings"]:
                sev_icon = "🚨" if f["severity"] == "high" else "⚠️"
                print(f" {sev_icon} [{f['severity'].upper()}] {f['file']}:{f['line']}")
                print(f"    Rule: {f['rule']}")
                print(f"    Desc: {f['description']}")
                print(f"    Code: {f['code_snippet']}\n")
        else:
            print(" 🎉 Zero security vulnerabilities or anti-patterns detected in diff.")
        print("=" * 70 + "\n")

    if res["verdict"] == "CHANGES_REQUESTED":
        sys.exit(1)
    if args.strict and res["medium_severity_count"] > 0:
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()

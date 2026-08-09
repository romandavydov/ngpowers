#!/usr/bin/env python3
"""
security_owasp_scan.py - Comprehensive OWASP Top 10 + PCI-DSS & STRIDE Security Scanner.
Scans codebase for secrets, financial leaks (PAN/CVV), SQLi, XSS, SSRF, RCE, insecure crypto, and authentication bypasses.
"""

import os
import sys
import re
import json
import argparse

# Dynamic project root & root scripts path resolution
_script_dir = os.path.dirname(os.path.abspath(__file__))
_curr = _script_dir
_project_root = None
while _curr != os.path.dirname(_curr):
    if os.path.exists(os.path.join(_curr, '.git')):
        _project_root = _curr
        break
    _curr = os.path.dirname(_curr)
if not _project_root:
    _project_root = os.path.abspath(os.path.join(_script_dir, '..', '..', '..'))

_root_scripts = os.path.join(_project_root, 'scripts')
if os.path.exists(_root_scripts) and _root_scripts not in sys.path:
    sys.path.insert(0, _root_scripts)

from load_config import get_project_root

OWASP_RULES = [
    # A01: Broken Access Control & Auth Bypass
    {
        "category": "A01: Broken Access Control",
        "title": "Hardcoded Auth Bypass / Admin Check Override",
        "pattern": r'(?i)(?:skip_auth|disable_security|insecure_skip_verify|bypass_auth)\s*[:=]\s*true',
        "severity": "HIGH"
    },
    {
        "category": "A01: Broken Access Control",
        "title": "Permissive CORS Wildcard with Credentials",
        "pattern": r'(?i)access-control-allow-origin\s*[:=]\s*["\']\*["\']',
        "severity": "MEDIUM"
    },

    # A02: Cryptographic Failures & Sensitive Data Exposure (PCI-DSS)
    {
        "category": "A02: Cryptographic Failures",
        "title": "AWS Secret Access Key Leak",
        "pattern": r'(?i)(?:aws_access_key_id|aws_secret_access_key)\s*[:=]\s*["\'][A-Za-z0-9/+=]{16,}["\']',
        "severity": "CRITICAL"
    },
    {
        "category": "A02: Cryptographic Failures",
        "title": "Unencrypted RSA/EC/SSH Private Key",
        "pattern": r'-----BEGIN\s+(?:RSA|OPENSSH|EC|PRIVATE)\s+KEY-----',
        "severity": "CRITICAL"
    },
    {
        "category": "A02: Cryptographic Failures",
        "title": "Hardcoded API Key / JWT Secret / Auth Token",
        "pattern": r'(?i)(?:api_key|secret_key|jwt_secret|auth_token|token_secret)\s*[:=]\s*["\'][A-Za-z0-9_\-]{16,}["\']',
        "severity": "HIGH"
    },
    {
        "category": "A02: Cryptographic Failures (PCI-DSS)",
        "title": "Credit Card PAN / Financial Data Leak (Visa/Mastercard)",
        "pattern": r'\b(?:4[0-9]{12}(?:[0-9]{3})?|5[1-5][0-9]{14})\b',
        "severity": "CRITICAL"
    },
    {
        "category": "A02: Cryptographic Failures",
        "title": "Weak Hashing Algorithm (MD5 / SHA1)",
        "pattern": r'(?i)\b(?:md5\.new|sha1\.new|crypto/md5|crypto/sha1)\b',
        "severity": "MEDIUM"
    },

    # A03: Injection (SQL, Command, XSS, Template)
    {
        "category": "A03: Injection",
        "title": "SQL Injection (Unescaped Sprintf/String Format in Query)",
        "pattern": r'(?i)(?:fmt\.Sprintf|execute|query)\s*\(\s*["\'](?:SELECT|INSERT|UPDATE|DELETE).*%s.*["\']',
        "severity": "CRITICAL"
    },
    {
        "category": "A03: Injection",
        "title": "Command Injection Risk (Shell Execution with Vars)",
        "pattern": r'(?i)(?:exec\.Command|child_process\.exec|subprocess\.Popen)\s*\([^)]*shell\s*=\s*True',
        "severity": "HIGH"
    },
    {
        "category": "A03: Injection",
        "title": "XSS Vulnerability (dangerouslySetInnerHTML / innerHTML)",
        "pattern": r'(?:dangerouslySetInnerHTML|\.innerHTML\s*=)',
        "severity": "HIGH",
        "exts": [".js", ".jsx", ".ts", ".tsx", ".html", ".vue"]
    },
    {
        "category": "A03: Injection",
        "title": "Dangerous Dynamic Code Execution (eval / exec)",
        "pattern": r'\b(?:eval|exec)\s*\([^)]*\)',
        "severity": "CRITICAL"
    },

    # A05: Security Misconfiguration
    {
        "category": "A05: Security Misconfiguration",
        "title": "Debug Mode Enabled in Source Code",
        "pattern": r'(?i)(?:debug\s*=\s*true|gin_mode\s*=\s*["\']debug["\'])',
        "severity": "MEDIUM"
    },
    {
        "category": "A05: Security Misconfiguration",
        "title": "Default Admin Credentials Hardcoded",
        "pattern": r'(?i)(?:password|passwd)\s*[:=]\s*["\'](?:admin|root|password|123456)["\']',
        "severity": "HIGH"
    },

    # A07: Identification and Authentication Failures
    {
        "category": "A07: Identification & Auth",
        "title": "Plaintext Password Comparison",
        "pattern": r'(?i)user\.password\s*==\s*',
        "severity": "HIGH"
    },

    # A08: Software and Data Integrity Failures
    {
        "category": "A08: Integrity Failures",
        "title": "Insecure Deserialization (pickle / unsafe_load)",
        "pattern": r'(?:pickle\.loads|yaml\.unsafe_load)\s*\(',
        "severity": "CRITICAL"
    },

    # A09: Security Logging Failures
    {
        "category": "A09: Logging Failures",
        "title": "Sensitive Auth Token / Password Logged to Console/Log",
        "pattern": r'(?i)(?:log|console)\.(?:info|debug|print|error)\s*\([^)]*(?:password|secret|credit_card|cvv|token)',
        "severity": "MEDIUM"
    },

    # A10: Server-Side Request Forgery (SSRF)
    {
        "category": "A10: SSRF",
        "title": "Potential SSRF (User Input in Outbound HTTP Request)",
        "pattern": r'(?i)(?:http\.Get|fetch|axios\.get)\s*\(\s*req\.(?:query|body|params)',
        "severity": "HIGH"
    }
]

def scan_owasp_security(project_root=None):
    if not project_root:
        project_root = get_project_root()

    findings = []

    for root, dirs, files in os.walk(project_root):
        dirs[:] = [d for d in dirs if d not in (".git", "node_modules", ".ngpowers", ".agents", "vendor", "__pycache__")]
        for file in files:
            ext = os.path.splitext(file)[1].lower()
            if ext not in (".go", ".py", ".ts", ".js", ".json", ".yaml", ".env"):
                continue

            full_path = os.path.join(root, file)
            rel_path = os.path.relpath(full_path, project_root).replace("\\", "/")

            if file in ("security_owasp_scan.py", ".env.example"):
                continue

            try:
                with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
                    lines = f.readlines()

                for line_idx, line in enumerate(lines, 1):
                    for rule in OWASP_RULES:
                        allowed_exts = rule.get("exts")
                        if allowed_exts and ext not in allowed_exts:
                            continue

                        if re.search(rule["pattern"], line):
                            findings.append({
                                "file": rel_path,
                                "line": line_idx,
                                "category": rule["category"],
                                "title": rule["title"],
                                "severity": rule["severity"],
                                "snippet": line.strip()[:80]
                            })
            except Exception:
                pass

    has_critical = any(f["severity"] == "CRITICAL" for f in findings)
    return {
        "status": "error" if has_critical else ("warning" if findings else "success"),
        "has_vulnerabilities": len(findings) > 0,
        "vulnerabilities_count": len(findings),
        "findings": findings
    }

def main():
    parser = argparse.ArgumentParser(description="Comprehensive OWASP Top 10 + PCI-DSS Security Scanner.")
    parser.add_argument("--json", action="store_true", help="Output as JSON.")
    args = parser.parse_args()

    res = scan_owasp_security()
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print("[NGPowers] OWASP Top 10 + PCI-DSS & STRIDE Security Scanner")
        print("=" * 80)
        if not res["has_vulnerabilities"]:
            print("[OK] Zero security vulnerabilities or secret leaks detected.")
        else:
            print(f"[!] Security Vulnerabilities Found ({res['vulnerabilities_count']} items):")
            for f in res["findings"]:
                sev_label = f"[{f['severity']}]"
                print(f"  * {sev_label} {f['category']} - {f['title']}")
                print(f"    Location: [{f['file']}:L{f['line']}](file:///{f['file']}#L{f['line']})")
                print(f"    Snippet:  {f['snippet']}\n")

if __name__ == "__main__":
    main()

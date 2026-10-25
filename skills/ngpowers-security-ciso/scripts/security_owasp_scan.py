#!/usr/bin/env python3
"""
security_owasp_scan.py - CISO 2026 Security Scanner (OWASP Top 10:2026, Agentic AI/MCP, NHI, Supply Chain & PCI-DSS).
Scans codebase for AI/Cloud secrets, Non-Human Identity leaks, financial leaks (PAN/CVV with Luhn check),
SQLi/LDAPi (single-line & multi-line), XSS, SSRF, RCE, JWT/OAuth flaws, supply chain risks,
fail-open exception handling, insecure TLS/crypto, and Agentic/MCP security violations.
"""

import os
import sys
import re
import json
import argparse
from typing import Any, Dict, List, Optional, Set, Tuple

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

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

try:
    from load_config import get_project_root
except ImportError:
    def get_project_root() -> str:
        return os.getcwd()

try:
    from state_db import StateDB, resolve_db_path
except ImportError:
    StateDB = None
    resolve_db_path = None


IGNORED_DIRS: Set[str] = {
    ".git",
    "node_modules",
    ".ngpowers",
    ".agents",
    "vendor",
    "__pycache__",
    "dist",
    "build",
    ".next",
    ".turbo",
    ".venv",
    "venv",
    "coverage",
    "scratch",
    "examples",
}

SUPPORTED_EXTENSIONS: Set[str] = {
    ".go",
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".vue",
    ".html",
    ".sql",
    ".sh",
    ".bash",
    ".json",
    ".yaml",
    ".yml",
    ".toml",
    ".env",
    ".tf",
    ".dockerfile",
}

IGNORED_FILES: Set[str] = {
    "security_owasp_scan.py",
    "run_code_review.py",
    "security_handoff.json",
    ".env.example",
    ".env.sample",
    ".env.template",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "go.sum",
}


OWASP_RULES: List[Dict[str, Any]] = [
    # A01:2026 Broken Access Control & SSRF
    {
        "id": "CISO-A01-001",
        "category": "A01:2026 Broken Access Control",
        "title": "Hardcoded Auth Bypass / Security Override",
        "pattern": r'(?i)\b(?:skip_auth|disable_security|bypass_auth|allow_anonymous_admin)\s*[:=]\s*true\b',
        "severity": "HIGH",
    },
    {
        "id": "CISO-A01-002",
        "category": "A01:2026 Broken Access Control",
        "title": "Permissive CORS Wildcard",
        "pattern": r'(?i)access-control-allow-origin\s*[:=]\s*["\']\*["\']',
        "severity": "MEDIUM",
    },
    {
        "id": "CISO-A01-003",
        "category": "A01:2026 Broken Access Control (SSRF)",
        "title": "Potential SSRF (Unvalidated Request Input in Outbound HTTP Call)",
        "pattern": r'(?i)(?:http\.(?:Get|Post)|fetch|axios\.(?:get|post|request)|requests\.(?:get|post))\s*\(\s*(?:req\.(?:query|body|params)|r\.URL\.Query\(\)|request\.(?:args|form|json))',
        "severity": "HIGH",
    },

    # A02:2026 Security Misconfiguration
    {
        "id": "CISO-A02-001",
        "category": "A02:2026 Security Misconfiguration",
        "title": "TLS Certificate Validation Disabled (MITM Risk)",
        "pattern": r'(?:(?i:InsecureSkipVerify|insecure_skip_verify)\s*[:=]\s*true|(?i:rejectUnauthorized)\s*:\s*false|\bverify\s*=\s*False\b|NODE_TLS_REJECT_UNAUTHORIZED\s*[:=]\s*["\']?0["\']?)',
        "severity": "HIGH",
    },
    {
        "id": "CISO-A02-002",
        "category": "A02:2026 Security Misconfiguration",
        "title": "Debug Mode Enabled in Source Code",
        "pattern": r'(?i)\b(?:debug\s*=\s*true|gin_mode\s*[:=]\s*["\']debug["\'])',
        "severity": "MEDIUM",
    },
    {
        "id": "CISO-A02-003",
        "category": "A02:2026 Security Misconfiguration",
        "title": "Default or Weak Admin Credentials Hardcoded",
        "pattern": r'(?i)\b(?:password|passwd|admin_password)\s*[:=]\s*["\'](?:admin|root|password|123456|admin123|qwerty)["\']',
        "severity": "HIGH",
    },

    # A03:2026 Software Supply Chain Failures
    {
        "id": "CISO-A03-001",
        "category": "A03:2026 Supply Chain Failures",
        "title": "Unpinned Container Base Image (:latest tag)",
        "pattern": r'(?i)^\s*FROM\s+[a-z0-9._/\-]+:latest\b',
        "severity": "MEDIUM",
        "exts": [".dockerfile"],
    },
    {
        "id": "CISO-A03-002",
        "category": "A03:2026 Supply Chain Failures",
        "title": "Unverified Remote Script Execution (curl/wget piped to shell)",
        "pattern": r'(?i)\b(?:curl|wget)\b[^\n|]*\|\s*(?:sudo\s+)?(?:sh|bash|zsh)\b',
        "severity": "CRITICAL",
    },

    # A04:2026 Cryptographic Failures, NHI Secrets & PCI-DSS
    {
        "id": "CISO-A04-001",
        "category": "A04:2026 Cryptographic & NHI Secrets",
        "title": "AI / Cloud Provider Secret Key Leak (OpenAI / Anthropic / AWS / GitHub / Slack / Stripe)",
        "pattern": r'(?:\bsk-(?:proj|ant)-[A-Za-z0-9_\-]{16,}\b|\bAKIA[0-9A-Z]{16}\b|\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}\b|\bglpat-[A-Za-z0-9_\-]{16,}\b|\bxox[baprs]-[A-Za-z0-9\-]{16,}\b|\bsk_live_[A-Za-z0-9]{16,}\b)',
        "severity": "CRITICAL",
    },
    {
        "id": "CISO-A04-002",
        "category": "A04:2026 Cryptographic & NHI Secrets",
        "title": "AWS Secret Access Key Leak",
        "pattern": r'(?i)(?:aws_access_key_id|aws_secret_access_key)\s*[:=]\s*["\'][A-Za-z0-9/+=]{16,}["\']',
        "severity": "CRITICAL",
    },
    {
        "id": "CISO-A04-003",
        "category": "A04:2026 Cryptographic & NHI Secrets",
        "title": "Unencrypted RSA/EC/SSH/PGP Private Key",
        "pattern": r'-----BEGIN\s+(?:RSA|OPENSSH|EC|DSA|PGP|PRIVATE)\s+KEY-----',
        "severity": "CRITICAL",
    },
    {
        "id": "CISO-A04-004",
        "category": "A04:2026 Cryptographic & NHI Secrets",
        "title": "Hardcoded API Key / JWT Secret / Non-Human Identity Token",
        "pattern": r'(?i)\b(?:api_key|apikey|secret_key|jwt_secret|auth_token|token_secret|client_secret|private_key)\s*[:=]\s*["\'](?!.*(?:env|process|os\.getenv|os\.Getenv|env::|\$\{))[A-Za-z0-9_\-\.:/]{16,}["\']',
        "severity": "HIGH",
    },
    {
        "id": "CISO-A04-005",
        "category": "A04:2026 Cryptographic Failures (PCI-DSS)",
        "title": "Credit Card PAN Financial Data Leak (Visa/Mastercard)",
        "pattern": r'\b(?:4[0-9]{12}(?:[0-9]{3})?|5[1-5][0-9]{14})\b',
        "severity": "CRITICAL",
        "validator": "luhn",
    },
    {
        "id": "CISO-A04-006",
        "category": "A04:2026 Cryptographic Failures",
        "title": "Weak Hashing or Deprecated Cipher (MD5 / SHA1 / RC4 / DES)",
        "pattern": r'(?i)\b(?:md5\.new|sha1\.new|crypto/md5|crypto/sha1|crypto/rc4|crypto/des|hashlib\.md5|hashlib\.sha1|createHash\(\s*["\'](?:md5|sha1)["\']\s*\))',
        "severity": "MEDIUM",
    },
    {
        "id": "CISO-A04-007",
        "category": "A04:2026 Cryptographic Failures",
        "title": "Insecure Non-Cryptographic PRNG Used for Security Material",
        "pattern": r'(?i)(?:token|secret|nonce|otp|password|key|salt)[^\n=;]*[:=][^\n;]*(?:\bmath/rand\b|\brand\.(?:Int|Intn|Read|Uint64)\b|\bMath\.random\s*\()',
        "severity": "HIGH",
    },

    # A05:2026 Injection (SQL, LDAP, Command, XSS)
    {
        "id": "CISO-A05-001",
        "category": "A05:2026 Injection",
        "title": "SQL / LDAP Injection (Unescaped String Formatting or Concatenation)",
        "pattern": r'(?i)(?:(?:fmt\.Sprintf|execute|query)\s*\(\s*["\'](?:SELECT|INSERT|UPDATE|DELETE|\(&\(objectClass)[^"\']*(?:%s|%v)[^"\']*["\']|\.(?:Query|QueryRow|Exec|Raw|execute)\s*\(\s*(?:fmt\.Sprintf\(|["\'](?:SELECT|INSERT|UPDATE|DELETE)[^"\']*["\']\s*\+)|(?<!\w)f["\'](?:SELECT|INSERT|UPDATE|DELETE)\b(?![^"\']*=\s*\?)[^"\']*\{[^"\']+\})',
        "severity": "CRITICAL",
    },
    {
        "id": "CISO-A05-002",
        "category": "A05:2026 Injection",
        "title": "Command Injection Risk (Shell Execution with Dynamic Input)",
        "pattern": r'(?i)(?:(?:exec\.Command|child_process\.exec|subprocess\.Popen)\s*\([^)]*shell\s*=\s*True|subprocess\.(?:run|call)\s*\(\s*(?:f["\']|[^"\'\)\s]+\s*\+)[^)]*shell\s*=\s*True|\bos\.system\s*\(\s*(?:f["\']|[^"\'\)\s]+\s*\+))',
        "severity": "HIGH",
    },
    {
        "id": "CISO-A05-003",
        "category": "A05:2026 Injection (XSS)",
        "title": "Cross-Site Scripting (XSS) Sink (dangerouslySetInnerHTML / innerHTML / v-html)",
        "pattern": r'(?:dangerouslySetInnerHTML|\.innerHTML\s*=(?!\s*(?:""|\'\'|``))|v-html\s*=)',
        "severity": "HIGH",
        "exts": [".js", ".jsx", ".ts", ".tsx", ".html", ".vue"],
    },
    {
        "id": "CISO-A05-004",
        "category": "A05:2026 Injection (RCE)",
        "title": "Dangerous Dynamic Code Execution (eval / exec)",
        "pattern": r'(?:(?<![.\w])eval\s*\([^)]+\)|(?<![.\w])exec\s*\(\s*(?:req\.|request\.|user_|input|f["\']))',
        "severity": "CRITICAL",
        "exts": [".py", ".js", ".jsx", ".ts", ".tsx"],
    },

    # A07:2026 Authentication & Identity Failures (JWT / OAuth 2.1)
    {
        "id": "CISO-A07-001",
        "category": "A07:2026 Identification & Auth",
        "title": "Plaintext Password Comparison",
        "pattern": r'(?i)\buser\.password\s*==\s*',
        "severity": "HIGH",
    },
    {
        "id": "CISO-A07-002",
        "category": "A07:2026 Identification & Auth (JWT)",
        "title": "JWT Unverified Parsing or 'alg: none' Acceptance",
        "pattern": r'(?:jwt\.ParseUnverified\s*\(|verify_signature["\']?\s*[:=]\s*False|["\']?\balg\b["\']?\s*:\s*["\']none["\']|jwt\.UnsafeAllowNoneSignatureType)',
        "severity": "CRITICAL",
    },

    # A08:2026 Software & Data Integrity Failures
    {
        "id": "CISO-A08-001",
        "category": "A08:2026 Integrity Failures",
        "title": "Insecure Deserialization (pickle / yaml.unsafe_load)",
        "pattern": r'(?:pickle\.loads|yaml\.unsafe_load)\s*\(',
        "severity": "CRITICAL",
    },

    # A09:2026 Security Logging & Monitoring Failures
    {
        "id": "CISO-A09-001",
        "category": "A09:2026 Logging Failures",
        "title": "Sensitive Auth Token / Password / PAN Logged to Output",
        "pattern": r'(?i)(?:log|logger|console)\.(?:info|debug|print|println|printf|warn|error)\s*\([^)]*\b(?:password|passwd|secret_key|api_key|credit_card|cvv|private_key|bearer_token)\b',
        "severity": "MEDIUM",
    },

    # A10:2026 Mishandling of Exceptional Conditions (Fail-Open)
    {
        "id": "CISO-A10-001",
        "category": "A10:2026 Exceptional Conditions",
        "title": "Unbounded Context in Network or Database Call (Missing Timeout)",
        "pattern": r'(?i)(?:http\.(?:Get|Post|NewRequestWithContext)|db\.(?:QueryContext|ExecContext))\s*\(\s*context\.Background\(\)',
        "severity": "MEDIUM",
        "exts": [".go"],
    },

    # ASI:2026 OWASP Agentic AI & MCP Security
    {
        "id": "CISO-ASI-001",
        "category": "ASI02:2026 Agentic AI & MCP Security",
        "title": "Agentic Sandbox or Permission Bypass Enabled",
        "pattern": r'(?i)\b(?:dangerously_disable_sandbox|dangerouslyDisableSandbox|bypass_mcp_auth|allow_unrestricted_shell)\s*[:=]\s*true\b',
        "severity": "CRITICAL",
    },
]


MULTILINE_OWASP_RULES: List[Dict[str, Any]] = [
    {
        "id": "CISO-A05-005",
        "category": "A05:2026 Injection",
        "title": "Multi-line SQL / LDAP Injection (Unescaped Sprintf in Query)",
        "pattern": r'(?is)\bfmt\.Sprintf\s*\(\s*["`]\s*(?:SELECT|INSERT|UPDATE|DELETE|\(&\(objectClass)\b[^"`]*(?:%s|%v)[^"`]*["`]\s*,',
        "severity": "CRITICAL",
        "exts": [".go"],
    },
]


def _is_valid_luhn(number_str: str) -> bool:
    """Validates a numeric PAN candidate using the Luhn checksum algorithm."""
    digits = [int(ch) for ch in number_str if ch.isdigit()]
    if len(digits) < 13 or len(digits) > 19:
        return False
    if len(set(digits)) == 1:
        return False
    checksum = 0
    parity = len(digits) % 2
    for idx, digit in enumerate(digits):
        if idx % 2 == parity:
            digit *= 2
            if digit > 9:
                digit -= 9
        checksum += digit
    return checksum % 10 == 0


class CisoSecurityScanner:
    """Strategic CISO SAST, Secret, Supply Chain, and Agentic Security Scanner."""

    def __init__(self, project_root: Optional[str] = None, include_tests: bool = False):
        self.project_root = os.path.abspath(project_root or get_project_root())
        self.include_tests = include_tests

    @staticmethod
    def _resolve_effective_ext(file_name: str) -> str:
        lower_name = file_name.lower()
        if lower_name == "dockerfile" or lower_name.startswith("dockerfile."):
            return ".dockerfile"
        if lower_name == ".env" or lower_name.startswith(".env."):
            return ".env"
        return os.path.splitext(lower_name)[1]

    @staticmethod
    def _is_test_file(rel_path: str) -> bool:
        norm = rel_path.replace("\\", "/").lower()
        base = os.path.basename(norm)
        if "/tests/" in f"/{norm}" or "/__tests__/" in f"/{norm}" or "/testdata/" in f"/{norm}":
            return True
        return (
            base.startswith("test_")
            or base.endswith("_test.go")
            or base.endswith("_test.py")
            or ".spec." in base
            or ".test." in base
        )

    @staticmethod
    def _is_comment_or_suppressed(line: str) -> bool:
        stripped = line.strip()
        if not stripped:
            return True
        # Handle unified diff lines sitting in fixtures or patches
        if stripped.startswith("+") and not stripped.startswith("+++"):
            inner = stripped[1:].strip()
        else:
            inner = stripped

        if (
            inner.startswith("//")
            or inner.startswith("#")
            or inner.startswith("/*")
            or inner.startswith("*")
            or inner.startswith("--")
        ):
            return True

        if re.search(r"(?i)(?://|#|--)\s*(?:nolint|nosec|ngpowers-ignore)\b", line):
            return True
        return False

    @staticmethod
    def _validate_match(rule: Dict[str, Any], match: re.Match) -> bool:
        validator = rule.get("validator")
        if validator == "luhn":
            return _is_valid_luhn(match.group(0))
        return True

    def scan_file(self, full_path: str, rel_path: str, ext: str) -> List[Dict[str, Any]]:
        """Scans a single file using both line-by-line and multi-line OWASP 2026 rules."""
        file_findings: List[Dict[str, Any]] = []
        seen_keys: Set[Tuple[int, str]] = set()

        try:
            with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
                raw_content = f.read()
        except Exception:
            return file_findings

        lines = raw_content.splitlines()
        sanitized_lines: List[str] = []

        for line_idx, line in enumerate(lines, 1):
            if self._is_comment_or_suppressed(line):
                sanitized_lines.append("")
                continue

            sanitized_lines.append(line)

            for rule in OWASP_RULES:
                allowed_exts = rule.get("exts")
                if allowed_exts and ext not in allowed_exts:
                    continue

                match = re.search(rule["pattern"], line)
                if match and self._validate_match(rule, match):
                    key = (line_idx, rule["title"])
                    if key not in seen_keys:
                        seen_keys.add(key)
                        file_findings.append({
                            "id": rule["id"],
                            "file": rel_path,
                            "line": line_idx,
                            "category": rule["category"],
                            "title": rule["title"],
                            "severity": rule["severity"],
                            "snippet": line.strip()[:100],
                        })

        # Multi-line analysis on comment-stripped content preserving line numbers
        sanitized_text = "\n".join(sanitized_lines)
        for rule in MULTILINE_OWASP_RULES:
            allowed_exts = rule.get("exts")
            if allowed_exts and ext not in allowed_exts:
                continue

            for match in re.finditer(rule["pattern"], sanitized_text):
                if not self._validate_match(rule, match):
                    continue
                line_idx = sanitized_text[:match.start()].count("\n") + 1
                # Avoid duplicate if single-line SQLi rule already flagged this line
                if any(existing["line"] == line_idx and "SQL / LDAP Injection" in existing["title"] for existing in file_findings):
                    continue
                key = (line_idx, rule["title"])
                if key not in seen_keys:
                    seen_keys.add(key)
                    snippet_line = lines[line_idx - 1].strip()[:100] if 0 < line_idx <= len(lines) else match.group(0).strip()[:100]
                    file_findings.append({
                        "id": rule["id"],
                        "file": rel_path,
                        "line": line_idx,
                        "category": rule["category"],
                        "title": rule["title"],
                        "severity": rule["severity"],
                        "snippet": snippet_line,
                    })

        return file_findings

    def scan(
        self,
        task_id: Optional[str] = None,
        db_path: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Executes full project scan and optionally records CRITICAL/HIGH findings into state.db."""
        findings: List[Dict[str, Any]] = []

        for root, dirs, files in os.walk(self.project_root):
            dirs[:] = [d for d in dirs if d not in IGNORED_DIRS]
            for file_name in files:
                if file_name in IGNORED_FILES:
                    continue

                ext = self._resolve_effective_ext(file_name)
                if ext not in SUPPORTED_EXTENSIONS:
                    continue

                full_path = os.path.join(root, file_name)
                rel_path = os.path.relpath(full_path, self.project_root).replace("\\", "/")

                if not self.include_tests and self._is_test_file(rel_path):
                    continue

                findings.extend(self.scan_file(full_path, rel_path, ext))

        severity_counts = {
            "CRITICAL": sum(1 for f in findings if f["severity"] == "CRITICAL"),
            "HIGH": sum(1 for f in findings if f["severity"] == "HIGH"),
            "MEDIUM": sum(1 for f in findings if f["severity"] == "MEDIUM"),
            "LOW": sum(1 for f in findings if f["severity"] == "LOW"),
        }

        has_blocking = (severity_counts["CRITICAL"] + severity_counts["HIGH"]) > 0
        status = "error" if has_blocking else ("warning" if findings else "success")
        verdict = "BLOCKED" if has_blocking else "PASSED"

        if task_id and StateDB and resolve_db_path:
            try:
                resolved = db_path or resolve_db_path(project_root=self.project_root)
                if resolved and os.path.exists(resolved):
                    db = StateDB(resolved)
                    for f in findings:
                        if f["severity"] in ("CRITICAL", "HIGH"):
                            db.add_vulnerability(
                                task_id=task_id,
                                severity=f["severity"].lower(),
                                file_path=f["file"],
                                line_number=f["line"],
                                description=f"[{f['id']}] {f['category']} - {f['title']}",
                            )
            except Exception as exc:
                print(f"Warning: Failed to log CISO security findings to state.db: {exc}", file=sys.stderr)

        return {
            "status": status,
            "verdict": verdict,
            "has_vulnerabilities": len(findings) > 0,
            "vulnerabilities_count": len(findings),
            "severity_counts": severity_counts,
            "findings": findings,
        }


def scan_owasp_security(
    project_root: Optional[str] = None,
    include_tests: bool = False,
    task_id: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Public helper function for CISO OWASP 2026 security scan."""
    scanner = CisoSecurityScanner(project_root=project_root, include_tests=include_tests)
    return scanner.scan(task_id=task_id, db_path=db_path)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="NGPowers CISO 2026 Security Scanner (OWASP Top 10:2026, Agentic/MCP, NHI, Supply Chain & PCI-DSS)."
    )
    parser.add_argument("--dir", default=None, help="Target project directory to scan.")
    parser.add_argument("--task", default=None, help="Task ID to record CRITICAL/HIGH vulnerabilities in state.db.")
    parser.add_argument("--db", default=None, help="Optional custom path to SQLite state.db.")
    parser.add_argument("--include-tests", action="store_true", help="Include test files in security scan.")
    parser.add_argument("--strict", action="store_true", help="Exit with code 1 when blocking vulnerabilities are found.")
    parser.add_argument("--json", action="store_true", help="Output scan report as JSON.")
    args = parser.parse_args()

    res = scan_owasp_security(
        project_root=args.dir,
        include_tests=args.include_tests,
        task_id=args.task,
        db_path=args.db,
    )

    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        counts = res["severity_counts"]
        print("[NGPowers] CISO 2026 Security Scanner (OWASP 2026 + Agentic/MCP + NHI + PCI-DSS)")
        print("=" * 84)
        print(
            f"Verdict: {res['verdict']} | "
            f"CRITICAL: {counts['CRITICAL']} | HIGH: {counts['HIGH']} | "
            f"MEDIUM: {counts['MEDIUM']} | LOW: {counts['LOW']}"
        )
        print("-" * 84)
        if not res["has_vulnerabilities"]:
            print("[OK] Zero security vulnerabilities or secret leaks detected.")
        else:
            print(f"[!] Security Vulnerabilities Found ({res['vulnerabilities_count']} items):")
            for f in res["findings"]:
                sev_label = f"[{f['severity']}]"
                print(f"  * {sev_label} ({f['id']}) {f['category']} - {f['title']}")
                print(f"    Location: [{f['file']}:L{f['line']}](file:///{f['file']}#L{f['line']})")
                print(f"    Snippet:  {f['snippet']}\n")

    if args.strict and res["verdict"] == "BLOCKED":
        sys.exit(1)
    if not args.json and res["verdict"] == "BLOCKED":
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()

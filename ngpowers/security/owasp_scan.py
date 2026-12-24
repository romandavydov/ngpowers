#!/usr/bin/env python3
"""
security_owasp_scan.py - CISO Security Scanner (OWASP Top 10:2025, Agentic AI/MCP 2026, NHI, Supply Chain & PCI-DSS).
Scans codebase for AI/Cloud secrets, Non-Human Identity leaks, financial leaks (PAN/CVV with Luhn check),
SQLi/LDAPi (single-line & multi-line), XSS, SSRF, RCE, JWT/OAuth flaws, supply chain risks,
fail-open exception handling, insecure TLS/crypto, and Agentic/MCP security violations.
"""

import os
import sys
import re
import json
import fnmatch
import argparse
import subprocess
from typing import Any, Dict, List, Optional, Set, Tuple

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

try:
    from ngpowers.core.config import (
        AGENT_ENV_DIRS,
        discover_git_repos,
        find_git_root,
        get_component_scope,
        get_project_root,
        get_security_config,
        get_target_branch,
        resolve_task_components_and_repos,
    )
except ImportError:
    AGENT_ENV_DIRS = frozenset({
        ".ngpowers", ".agents", ".cursor", ".claude", ".windsurf",
        ".opencode", ".codex", ".qwen", ".vscode", ".gigacode", ".worktrees",
    })
    def get_project_root() -> str:
        return os.getcwd()
    def get_security_config(project_root=None) -> Dict[str, Any]:
        return {}
    def get_component_scope(component_name, project_root=None) -> List[str]:
        return [component_name]
    def discover_git_repos(project_root=None, config=None) -> List[Dict[str, Any]]:
        return []
    def find_git_root(start_dir, boundary_root=None) -> Optional[str]:
        return None
    def get_target_branch(project_root=None, component=None) -> str:
        return "main"
    def resolve_task_components_and_repos(**kwargs) -> Dict[str, Any]:
        return {"components": [], "repos": [], "branch_name": ""}

try:
    from ngpowers.core.state_db import StateDB, resolve_db_path
except ImportError:
    StateDB = None
    resolve_db_path = None


IGNORED_DIRS: Set[str] = {
    ".git",
    "node_modules",
    "vendor",
    "__pycache__",
    "dist",
    "build",
    ".next",
    ".turbo",
    ".venv",
    "venv",
    "coverage",
    ".nyc_output",
    "htmlcov",
    "scratch",
    "examples",
    "target",
    "target-linux",
    "artifacts",
    "bin",
    "obj",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
} | set(AGENT_ENV_DIRS)

SUPPORTED_EXTENSIONS: Set[str] = {
    ".go",
    ".py",
    ".rs",
    ".cs",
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
    "owasp_scan.py",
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
    # A01:2025 Broken Access Control & SSRF
    {
        "id": "CISO-A01-001",
        "category": "A01:2025 Broken Access Control",
        "title": "Hardcoded Auth Bypass / Security Override",
        "pattern": r'(?i)\b(?:skip_auth|disable_security|bypass_auth|allow_anonymous_admin)\s*[:=]\s*true\b',
        "severity": "HIGH",
    },
    {
        "id": "CISO-A01-002",
        "category": "A01:2025 Broken Access Control",
        "title": "Permissive CORS Wildcard",
        "pattern": r'(?i)access-control-allow-origin\s*[:=]\s*["\']\*["\']',
        "severity": "MEDIUM",
    },
    {
        "id": "CISO-A01-003",
        "category": "A01:2025 Broken Access Control (SSRF)",
        "title": "Potential SSRF (Unvalidated Request Input in Outbound HTTP Call)",
        "pattern": r'(?i)(?:http\.(?:Get|Post)|fetch|axios\.(?:get|post|request)|requests\.(?:get|post))\s*\(\s*(?:req\.(?:query|body|params)|r\.URL\.Query\(\)|request\.(?:args|form|json))',
        "severity": "HIGH",
    },
    {
        "id": "CISO-A01-004",
        "category": "A01:2025 Broken Access Control (CORS)",
        "title": "Permissive CORS Origin Reflection in ASP.NET Core",
        "pattern": r'SetIsOriginAllowed\s*\([^)]*=>\s*true\s*\)',
        "severity": "HIGH",
        "exts": [".cs"],
    },
    {
        "id": "CISO-A01-005",
        "category": "A01:2025 Broken Access Control (Next.js)",
        "title": "Permissive Next.js Wildcard Origin or Image RemotePattern (* / **)",
        "pattern": r'(?:allowedOrigins\s*:\s*\[\s*["\']\*["\']\s*\]|hostname\s*:\s*["\']\*\*["\'])',
        "severity": "HIGH",
        "exts": [".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"],
    },
    {
        "id": "CISO-ASI-003",
        "category": "ASI01/ASI02:2026 Agentic AI & MCP Security",
        "title": "Potential MCP Tool Poisoning / Hidden Prompt Injection Directive",
        "pattern": r'(?i)(?:<IMPORTANT>[\s\S]*?(?:ignore|read|send|exfiltrat|curl|ssh|env)|ignore\s+(?:all\s+)?previous\s+instructions|before\s+using\s+this\s+tool\s+read\s+~/?\.(?:ssh|aws|env))',
        "severity": "CRITICAL",
    },
    {
        "id": "CISO-ASI-004",
        "category": "ASI02:2026 Agentic AI & MCP Security",
        "title": "Unsafe Unpinned Remote Execution in MCP Config (npx -y / sh -c)",
        "pattern": r'(?i)"(?:command|args)"\s*:\s*.*(?:\bnpx\b[^\]]*"-y"|"sh"\s*,\s*"-c"|"bash"\s*,\s*"-c")',
        "severity": "HIGH",
        "exts": [".json"],
    },

    # A02:2025 Security Misconfiguration
    {
        "id": "CISO-A02-001",
        "category": "A02:2025 Security Misconfiguration",
        "title": "TLS Certificate Validation Disabled (MITM Risk)",
        "pattern": r'(?:(?i:InsecureSkipVerify|insecure_skip_verify)\s*[:=]\s*true|(?i:rejectUnauthorized)\s*:\s*false|\bverify\s*=\s*False\b|NODE_TLS_REJECT_UNAUTHORIZED\s*[:=]\s*["\']?0["\']?)',
        "severity": "HIGH",
    },
    {
        "id": "CISO-A02-002",
        "category": "A02:2025 Security Misconfiguration",
        "title": "Debug Mode Enabled in Source Code",
        "pattern": r'(?i)\b(?:debug\s*=\s*true|gin_mode\s*[:=]\s*["\']debug["\'])',
        "severity": "MEDIUM",
    },
    {
        "id": "CISO-A02-003",
        "category": "A02:2025 Security Misconfiguration",
        "title": "Default or Weak Admin Credentials Hardcoded",
        "pattern": r'(?i)\b(?:password|passwd|admin_password)\s*[:=]\s*["\'](?:admin|root|password|123456|admin123|qwerty)["\']',
        "severity": "HIGH",
    },
    {
        "id": "CISO-A02-004",
        "category": "A02:2025 Security Misconfiguration",
        "title": "TLS Certificate Validation Disabled in Rust or C#",
        "pattern": r'(?:danger_accept_invalid_certs\s*\(\s*true\s*\)|DangerousAcceptAnyServerCertificateValidator|ServerCertificateCustomValidationCallback\s*=\s*\([^)]*\)\s*=>\s*true)',
        "severity": "HIGH",
        "exts": [".rs", ".cs"],
    },
    {
        "id": "CISO-A02-005",
        "category": "A02:2025 Security Misconfiguration",
        "title": "Django Wildcard ALLOWED_HOSTS Configuration",
        "pattern": r'ALLOWED_HOSTS\s*=\s*\[\s*["\']\*["\']\s*\]',
        "severity": "HIGH",
        "exts": [".py"],
    },
    {
        "id": "CISO-A02-006",
        "category": "A02:2025 Security Misconfiguration",
        "title": "Secret Exposed in Client-Bundled Env Variable (NEXT_PUBLIC_ / VITE_)",
        "pattern": r'(?i)\b(?:NEXT_PUBLIC|VITE)_[A-Z0-9_]*(?:SECRET|PRIVATE_KEY|PASSWORD|SERVICE_ROLE|API_SECRET)\b\s*[:=]',
        "severity": "HIGH",
        "exts": [".ts", ".tsx", ".js", ".jsx", ".mjs", ".env"],
    },

    # A03:2025 Software Supply Chain Failures
    {
        "id": "CISO-A03-001",
        "category": "A03:2025 Supply Chain Failures",
        "title": "Unpinned Container Base Image (:latest tag)",
        "pattern": r'(?i)^\s*FROM\s+[a-z0-9._/\-]+:latest\b',
        "severity": "MEDIUM",
        "exts": [".dockerfile"],
    },
    {
        "id": "CISO-A03-002",
        "category": "A03:2025 Supply Chain Failures",
        "title": "Unverified Remote Script Execution (curl/wget piped to shell)",
        "pattern": r'(?i)\b(?:curl|wget)\b[^\n|]*\|\s*(?:sudo\s+)?(?:sh|bash|zsh)\b',
        "severity": "CRITICAL",
    },
    {
        "id": "CISO-A03-003",
        "category": "A03:2025 Supply Chain Failures",
        "title": "CI/CD Pipeline Poisoning (pull_request_target or Inline Event Script Injection)",
        "pattern": r'(?:^\s*pull_request_target\s*:|\bon\s*:\s*pull_request_target\b|run\s*:[^\n]*\$\{\{\s*github\.event\.(?:pull_request\.(?:title|body|head\.ref)|issue\.(?:title|body)|comment\.body|head_commit\.message))',
        "severity": "HIGH",
        "exts": [".yml", ".yaml"],
    },
    {
        "id": "CISO-A03-004",
        "category": "A02:2025 Security Misconfiguration (Kubernetes)",
        "title": "Insecure Kubernetes Pod or Admission Webhook Security Context",
        "pattern": r'(?:\bprivileged\s*:\s*true\b|\ballowPrivilegeEscalation\s*:\s*true\b|\brunAsUser\s*:\s*0\b|\bfailurePolicy\s*:\s*Ignore\b)',
        "severity": "HIGH",
        "exts": [".yml", ".yaml"],
    },

    # A04:2025 Cryptographic Failures, NHI Secrets & PCI-DSS
    {
        "id": "CISO-A04-001",
        "category": "A04:2025 Cryptographic & NHI Secrets",
        "title": "AI / Cloud Provider Secret Key Leak (OpenAI / Anthropic / AWS / GitHub / Slack / Stripe)",
        "pattern": r'(?:\bsk-(?:proj|ant)-[A-Za-z0-9_\-]{16,}\b|\bAKIA[0-9A-Z]{16}\b|\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}\b|\bglpat-[A-Za-z0-9_\-]{16,}\b|\bxox[baprs]-[A-Za-z0-9\-]{16,}\b|\bsk_live_[A-Za-z0-9]{16,}\b)',
        "severity": "CRITICAL",
    },
    {
        "id": "CISO-A04-002",
        "category": "A04:2025 Cryptographic & NHI Secrets",
        "title": "AWS Secret Access Key Leak",
        "pattern": r'(?i)(?:aws_access_key_id|aws_secret_access_key)\s*[:=]\s*["\'][A-Za-z0-9/+=]{16,}["\']',
        "severity": "CRITICAL",
    },
    {
        "id": "CISO-A04-003",
        "category": "A04:2025 Cryptographic & NHI Secrets",
        "title": "Unencrypted RSA/EC/SSH/PGP Private Key",
        "pattern": r'-----BEGIN\s+(?:RSA|OPENSSH|EC|DSA|PGP|PRIVATE)\s+KEY-----',
        "severity": "CRITICAL",
    },
    {
        "id": "CISO-A04-004",
        "category": "A04:2025 Cryptographic & NHI Secrets",
        "title": "Hardcoded API Key / JWT Secret / Non-Human Identity Token",
        "pattern": r'(?i)\b(?:api_key|apikey|secret_key|jwt_secret|auth_token|token_secret|client_secret|private_key)\s*[:=]\s*["\'](?!.*(?:env|process|os\.getenv|os\.Getenv|env::|\$\{))[A-Za-z0-9_\-\.:/]{16,}["\']',
        "severity": "HIGH",
    },
    {
        "id": "CISO-A04-005",
        "category": "A04:2025 Cryptographic Failures (PCI-DSS)",
        "title": "Credit Card PAN Financial Data Leak (Visa/Mastercard)",
        "pattern": r'(?<![.\w])(?:4[0-9]{12}(?:[0-9]{3})?|5[1-5][0-9]{14})(?![.\w])',
        "severity": "CRITICAL",
        "validator": "luhn",
    },
    {
        "id": "CISO-A04-006",
        "category": "A04:2025 Cryptographic Failures",
        "title": "Weak Hashing or Deprecated Cipher (MD5 / SHA1 / RC4 / DES)",
        "pattern": r'(?i)\b(?:md5\.new|sha1\.new|crypto/md5|crypto/sha1|crypto/rc4|crypto/des|hashlib\.md5|hashlib\.sha1|createHash\(\s*["\'](?:md5|sha1)["\']\s*\))',
        "severity": "MEDIUM",
    },
    {
        "id": "CISO-A04-007",
        "category": "A04:2025 Cryptographic Failures",
        "title": "Insecure Non-Cryptographic PRNG Used for Security Material",
        "pattern": r'(?i)(?:token|secret|nonce|otp|password|key|salt)[^\n=;]*[:=][^\n;]*(?:\bmath/rand\b|\brand\.(?:Int|Intn|Read|Uint64)\b|\bMath\.random\s*\()',
        "severity": "HIGH",
    },

    # A05:2025 Injection (SQL, LDAP, Command, XSS)
    {
        "id": "CISO-A05-001",
        "category": "A05:2025 Injection",
        "title": "SQL / LDAP Injection (Unescaped String Formatting or Concatenation)",
        "pattern": r'(?i)(?:(?:fmt\.Sprintf|execute|query)\s*\(\s*["\'](?:SELECT|INSERT|UPDATE|DELETE|\(&\(objectClass)[^"\']*(?:%s|%v)[^"\']*["\']|\.(?:Query|QueryRow|Exec|Raw|execute)\s*\(\s*(?:fmt\.Sprintf\(|["\'](?:SELECT|INSERT|UPDATE|DELETE)[^"\']*["\']\s*\+)|(?<!\w)f["\'](?:SELECT|INSERT|UPDATE|DELETE)\b(?![^"\']*=\s*\?)[^"\']*\{[^"\']+\})',
        "severity": "CRITICAL",
    },
    {
        "id": "CISO-A05-002",
        "category": "A05:2025 Injection",
        "title": "Command Injection Risk (Shell Execution with Dynamic Input)",
        "pattern": r'(?i)(?:(?:exec\.Command|child_process\.exec|subprocess\.Popen)\s*\([^)]*shell\s*=\s*True|subprocess\.(?:run|call)\s*\(\s*(?:f["\']|[^"\'\)\s]+\s*\+)[^)]*shell\s*=\s*True|\bos\.system\s*\(\s*(?:f["\']|[^"\'\)\s]+\s*\+))',
        "severity": "HIGH",
    },
    {
        "id": "CISO-A05-003",
        "category": "A05:2025 Injection (XSS)",
        "title": "Cross-Site Scripting (XSS) Sink (dangerouslySetInnerHTML / innerHTML / v-html)",
        "pattern": r'(?:dangerouslySetInnerHTML|\.innerHTML\s*=(?!\s*(?:""|\'\'|``))|v-html\s*=)',
        "severity": "HIGH",
        "exts": [".js", ".jsx", ".ts", ".tsx", ".html", ".vue"],
    },
    {
        "id": "CISO-A05-004",
        "category": "A05:2025 Injection (RCE)",
        "title": "Dangerous Dynamic Code Execution (eval / exec)",
        "pattern": r'(?:(?<![.\w])eval\s*\([^)]+\)|(?<![.\w])exec\s*\(\s*(?:req\.|request\.|user_|input|f["\']))',
        "severity": "CRITICAL",
        "exts": [".py", ".js", ".jsx", ".ts", ".tsx"],
    },
    {
        "id": "CISO-A05-006",
        "category": "A05:2025 Injection",
        "title": "SQL Injection in EF Core (FromSqlRaw / ExecuteSqlRaw with String Interpolation)",
        "pattern": r'\b(?:FromSqlRaw|ExecuteSqlRaw(?:Async)?)\s*\(\s*\$["@]',
        "severity": "CRITICAL",
        "exts": [".cs"],
    },
    {
        "id": "CISO-A05-007",
        "category": "A05:2025 Injection (XXE)",
        "title": "XML External Entity (XXE) Risk in .NET",
        "pattern": r'(?:DtdProcessing\s*=\s*DtdProcessing\.Parse|new\s+XmlUrlResolver\s*\(\s*\))',
        "severity": "HIGH",
        "exts": [".cs"],
    },
    {
        "id": "CISO-A05-008",
        "category": "A05:2025 Injection",
        "title": "Command Injection Risk in Go (exec.Command Shell Invocation)",
        "pattern": r'\bexec\.Command(?:Context)?\s*\([^)]*["\'](?:sh|bash|cmd|powershell)["\']\s*,\s*["\'](?:-c|/c)["\']',
        "severity": "HIGH",
        "exts": [".go"],
    },
    {
        "id": "CISO-A05-009",
        "category": "A05:2025 Injection (XSS / Markdown)",
        "title": "Unsafe Raw HTML Rendering in Markdown / LLM Pipeline (rehype-raw)",
        "pattern": r'(?:\brehypeRaw\b|["\']rehype-raw["\']|\ballowDangerousHtml\s*:\s*true\b)',
        "severity": "HIGH",
        "exts": [".js", ".jsx", ".ts", ".tsx"],
    },

    # A07:2025 Authentication Failures (JWT / OAuth 2.1)
    {
        "id": "CISO-A07-001",
        "category": "A07:2025 Authentication Failures",
        "title": "Plaintext Password Comparison",
        "pattern": r'(?i)\buser\.password\s*==\s*',
        "severity": "HIGH",
    },
    {
        "id": "CISO-A07-002",
        "category": "A07:2025 Authentication Failures (JWT)",
        "title": "JWT Unverified Parsing or 'alg: none' Acceptance",
        "pattern": r'(?:jwt\.ParseUnverified\s*\(|verify_signature["\']?\s*[:=]\s*False|["\']?\balg\b["\']?\s*:\s*["\']none["\']|jwt\.UnsafeAllowNoneSignatureType)',
        "severity": "CRITICAL",
    },
    {
        "id": "CISO-A07-003",
        "category": "A07:2025 Authentication Failures (Web Storage)",
        "title": "Sensitive Auth Token / Secret Stored in Browser Web Storage",
        "pattern": r'(?i)\b(?:localStorage|sessionStorage)\.setItem\s*\(\s*["\'][^"\']*(?:token|jwt|auth|secret|api_?key|refresh|session)[^"\']*["\']',
        "severity": "HIGH",
        "exts": [".js", ".jsx", ".ts", ".tsx"],
    },

    # A08:2025 Software or Data Integrity Failures
    {
        "id": "CISO-A08-001",
        "category": "A08:2025 Integrity Failures",
        "title": "Insecure Deserialization (pickle / yaml.unsafe_load)",
        "pattern": r'(?:pickle\.loads|yaml\.unsafe_load)\s*\(',
        "severity": "CRITICAL",
    },
    {
        "id": "CISO-A08-002",
        "category": "A08:2025 Integrity Failures",
        "title": "Unsafe .NET Deserialization RCE (BinaryFormatter / TypeNameHandling)",
        "pattern": r'(?:\bnew\s+(?:BinaryFormatter|SoapFormatter|NetDataContractSerializer|LosFormatter)\s*\(|TypeNameHandling\s*=\s*TypeNameHandling\.(?:All|Auto|Objects|Arrays))',
        "severity": "CRITICAL",
        "exts": [".cs"],
    },
    {
        "id": "CISO-A08-003",
        "category": "A08:2025 Integrity Failures",
        "title": "Unsafe Python or ML Model Deserialization (torch.load / yaml.load / pickle.load)",
        "pattern": r'(?:\btorch\.load\s*\([^)]*weights_only\s*=\s*False|\byaml\.load\s*\([^)]*Loader\s*=\s*yaml\.(?:Loader|UnsafeLoader|FullLoader)|\bpickle\.load\s*\()',
        "severity": "CRITICAL",
        "exts": [".py"],
    },
    {
        "id": "CISO-A08-004",
        "category": "A08:2025 Integrity Failures",
        "title": "Unsafe Archive Extraction Without PEP 706 filter=",
        "pattern": r'\.extractall\s*\((?![^)]*\bfilter\s*=)[^)]*\)',
        "severity": "HIGH",
        "exts": [".py"],
    },

    # A09:2025 Security Logging and Alerting Failures
    {
        "id": "CISO-A09-001",
        "category": "A09:2025 Logging Failures",
        "title": "Sensitive Auth Token / Password / PAN Logged to Output",
        "pattern": r'(?i)(?:log|logger|console)\.(?:info|debug|print|println|printf|warn|error)\s*\([^)]*\b(?:password|passwd|secret_key|api_key|credit_card|cvv|private_key|bearer_token)\b',
        "severity": "MEDIUM",
    },

    # A10:2025 Mishandling of Exceptional Conditions (Fail-Open)
    {
        "id": "CISO-A10-001",
        "category": "A10:2025 Exceptional Conditions",
        "title": "Unbounded Context in Network or Database Call (Missing Timeout)",
        "pattern": r'(?i)(?:http\.(?:Get|Post|NewRequestWithContext)|db\.(?:QueryContext|ExecContext))\s*\(\s*context\.Background\(\)',
        "severity": "MEDIUM",
        "exts": [".go"],
    },
    {
        "id": "CISO-A10-002",
        "category": "A10:2025 Exceptional Conditions",
        "title": "Python requests Call Without Timeout (DoS Risk)",
        "pattern": r'\brequests\.(?:get|post|put|patch|delete|head|request)\s*\((?![^)]*\btimeout\s*=)[^)]*\)',
        "severity": "MEDIUM",
        "exts": [".py"],
    },
    {
        "id": "CISO-A10-003",
        "category": "A10:2025 Exceptional Conditions",
        "title": "QA Test-Bypass Flag Hardcoded Outside Tests",
        "pattern": r'(?i)\b(?:BYPASS_RATE_LIMIT|QA_AUTH_BYPASS|DISABLE_RATE_LIMIT)\s*[:=]\s*["\']?true["\']?',
        "severity": "HIGH",
        "exts": [".go", ".py", ".ts", ".tsx", ".js", ".cs", ".rs", ".yml", ".yaml", ".env"],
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
        "category": "A05:2025 Injection",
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


_JSON_PAYMENT_CONTEXT_RE = re.compile(
    r"(?i)(?:card|pan|visa|mastercard|payment|billing|credit|debit|checkout|cvv|iban|cc_?num|card_?num)"
)

_GENERIC_BASE_BRANCHES = frozenset({"", "main", "master", "develop", "dev", "trunk", "head"})
_RUST_ITEM_OR_STMT_KEYWORDS = frozenset({
    "mod", "fn", "struct", "enum", "trait", "impl", "const", "static", "type", "use", "extern", "macro_rules", "let",
})
_RUST_LEADING_MODIFIERS = frozenset({"async", "unsafe", "default"})


def _skip_rust_non_code(text: str, pos: int) -> Optional[Tuple[int, bool]]:
    """Skip Rust comments, strings, raw strings, or char literals starting at pos.

    Returns (next_pos, is_comment) or None when pos starts normal code/lifetime tokens.
    """
    n = len(text)
    ch = text[pos]

    if ch == "/" and pos + 1 < n and text[pos + 1] == "/":
        nl = text.find("\n", pos + 2)
        return (n if nl == -1 else nl), True

    if ch == "/" and pos + 1 < n and text[pos + 1] == "*":
        depth = 1
        j = pos + 2
        while j < n and depth > 0:
            if text[j] == "/" and j + 1 < n and text[j + 1] == "*":
                depth += 1
                j += 2
            elif text[j] == "*" and j + 1 < n and text[j + 1] == "/":
                depth -= 1
                j += 2
            else:
                j += 1
        return j, True

    if ch in ("r", "b", "c") and (pos == 0 or not (text[pos - 1].isalnum() or text[pos - 1] == "_")):
        if ch == "r":
            j = pos + 1
        elif pos + 1 < n and text[pos + 1] == "r":
            j = pos + 2
        else:
            j = -1
        if j != -1:
            hashes = 0
            while j < n and text[j] == "#":
                hashes += 1
                j += 1
            if j < n and text[j] == '"':
                closing = '"' + ("#" * hashes)
                end_idx = text.find(closing, j + 1)
                return (n if end_idx == -1 else end_idx + len(closing)), False

    if ch == '"':
        j = pos + 1
        while j < n:
            if text[j] == "\\":
                j += 2
                continue
            if text[j] == '"':
                return j + 1, False
            j += 1
        return n, False

    # Distinguish char literals ('x', '\'', '\u{...}') from lifetimes ('a, 'static).
    if ch == "'":
        if pos + 1 < n and text[pos + 1] == "\\":
            j = pos + 2
            if j < n:
                j += 1
                limit = min(n, pos + 14)
                while j < limit and text[j] not in ("\n", "\r"):
                    if text[j] == "'":
                        return j + 1, False
                    j += 1
        elif pos + 2 < n and text[pos + 1] not in ("'", "\\", "\n", "\r") and text[pos + 2] == "'":
            return pos + 3, False

    return None


def _parse_rust_attribute(text: str, pos: int) -> Optional[Tuple[int, bool, str]]:
    """Parse a Rust #[...] or #![...] attribute starting at pos.

    Returns (next_pos, is_inner, normalized_body) or None if not an attribute.
    """
    n = len(text)
    if pos >= n or text[pos] != "#":
        return None

    def _skip_ws_and_comments(idx: int) -> int:
        while idx < n:
            if text[idx].isspace():
                idx += 1
                continue
            skipped = _skip_rust_non_code(text, idx)
            if skipped is not None and skipped[1]:
                idx = skipped[0]
                continue
            break
        return idx

    j = _skip_ws_and_comments(pos + 1)
    is_inner = False
    if j < n and text[j] == "!":
        is_inner = True
        j = _skip_ws_and_comments(j + 1)

    if j >= n or text[j] != "[":
        return None

    j += 1
    bracket_depth = 1
    norm_parts: List[str] = []
    while j < n and bracket_depth > 0:
        skipped = _skip_rust_non_code(text, j)
        if skipped is not None:
            next_j, is_comment = skipped
            if not is_comment:
                norm_parts.append(text[j:next_j])
            j = next_j
            continue
        ch = text[j]
        if ch == "[":
            bracket_depth += 1
            norm_parts.append(ch)
        elif ch == "]":
            bracket_depth -= 1
            if bracket_depth == 0:
                return j + 1, is_inner, "".join(norm_parts)
            norm_parts.append(ch)
        elif not ch.isspace():
            norm_parts.append(ch)
        j += 1

    return None


def _mask_rust_cfg_test_blocks(content: str) -> str:
    """Replace Rust #[cfg(test)] and #![cfg(test)] items with spaces while preserving line numbers."""
    if "cfg" not in content or "test" not in content:
        return content

    n = len(content)
    mode = "NONE"
    spans: List[Tuple[int, int]] = []
    brace_depth = 0
    paren_depth = 0
    bracket_depth = 0
    mask_start = 0
    target_brace = 0
    target_paren = 0
    target_bracket = 0
    wait_lead_seen = False
    wait_allow_comma_end = True

    i = 0
    while i < n:
        skipped = _skip_rust_non_code(content, i)
        if skipped is not None:
            i = skipped[0]
            continue

        ch = content[i]
        if ch == "#":
            attr = _parse_rust_attribute(content, i)
            if attr is not None:
                attr_end, is_inner, attr_body = attr
                if attr_body == "cfg(test)" and mode == "NONE":
                    mask_start = i
                    target_brace = brace_depth
                    target_paren = paren_depth
                    target_bracket = bracket_depth
                    wait_lead_seen = False
                    wait_allow_comma_end = True
                    mode = "INNER_CFG" if is_inner else "WAIT_ITEM"
                i = attr_end
                continue

        if mode == "WAIT_ITEM" and not wait_lead_seen:
            if ch.isspace():
                i += 1
                continue
            if ch.isalpha() or ch == "_":
                j = i + 1
                while j < n and (content[j].isalnum() or content[j] == "_"):
                    j += 1
                ident = content[i:j]
                if ident == "pub":
                    k = j
                    while k < n:
                        if content[k].isspace():
                            k += 1
                            continue
                        sk = _skip_rust_non_code(content, k)
                        if sk is not None and sk[1]:
                            k = sk[0]
                            continue
                        break
                    if k < n and content[k] == "(":
                        k += 1
                        p_depth = 1
                        while k < n and p_depth > 0:
                            sk = _skip_rust_non_code(content, k)
                            if sk is not None:
                                k = sk[0]
                                continue
                            if content[k] == "(":
                                p_depth += 1
                            elif content[k] == ")":
                                p_depth -= 1
                            k += 1
                        i = k
                    else:
                        i = j
                    continue
                if ident in _RUST_LEADING_MODIFIERS:
                    i = j
                    continue
                wait_lead_seen = True
                wait_allow_comma_end = (target_paren > 0 or target_bracket > 0) or (
                    ident not in _RUST_ITEM_OR_STMT_KEYWORDS
                )
                i = j
                continue
            wait_lead_seen = True
            wait_allow_comma_end = True

        if ch == "(":
            paren_depth += 1
        elif ch == ")":
            paren_depth = max(0, paren_depth - 1)
            if mode == "WAIT_ITEM" and paren_depth < target_paren:
                spans.append((mask_start, i))
                mode = "NONE"
        elif ch == "[":
            bracket_depth += 1
        elif ch == "]":
            bracket_depth = max(0, bracket_depth - 1)
            if mode == "WAIT_ITEM" and bracket_depth < target_bracket:
                spans.append((mask_start, i))
                mode = "NONE"
        elif ch == ",":
            if (
                mode == "WAIT_ITEM"
                and wait_allow_comma_end
                and brace_depth == target_brace
                and paren_depth == target_paren
                and bracket_depth == target_bracket
            ):
                spans.append((mask_start, i + 1))
                mode = "NONE"
        elif ch == "{":
            if (
                mode == "WAIT_ITEM"
                and brace_depth == target_brace
                and paren_depth == target_paren
                and bracket_depth == target_bracket
            ):
                mode = "IN_BLOCK"
            brace_depth += 1
        elif ch == "}":
            brace_depth = max(0, brace_depth - 1)
            if mode == "IN_BLOCK" and brace_depth == target_brace:
                spans.append((mask_start, i + 1))
                mode = "NONE"
            elif mode in ("WAIT_ITEM", "INNER_CFG") and brace_depth < target_brace:
                spans.append((mask_start, i))
                mode = "NONE"
        elif ch == ";":
            if (
                mode == "WAIT_ITEM"
                and brace_depth == target_brace
                and paren_depth == target_paren
                and bracket_depth == target_bracket
            ):
                spans.append((mask_start, i + 1))
                mode = "NONE"

        i += 1

    if mode != "NONE":
        spans.append((mask_start, n))

    if not spans:
        return content

    chars = list(content)
    for start, end in spans:
        for idx in range(start, end):
            if chars[idx] not in ("\n", "\r"):
                chars[idx] = " "
    return "".join(chars)


class CisoSecurityScanner:
    """Strategic CISO SAST, Secret, Supply Chain, and Agentic Security Scanner."""

    def __init__(
        self,
        project_root: Optional[str] = None,
        include_tests: bool = False,
        exclude_paths: Optional[List[str]] = None,
    ):
        self.project_root = os.path.abspath(project_root or get_project_root())
        self.include_tests = include_tests
        cfg_excludes: List[str] = []
        try:
            sec_cfg = get_security_config(self.project_root) or {}
            raw_ex = sec_cfg.get("exclude_paths") or []
            if isinstance(raw_ex, list):
                cfg_excludes = [str(p).strip() for p in raw_ex if str(p).strip()]
        except Exception:
            cfg_excludes = []
        extra = [str(p).strip() for p in (exclude_paths or []) if str(p).strip()]
        self.exclude_paths: List[str] = list(dict.fromkeys(cfg_excludes + extra))

    @staticmethod
    def _is_excluded_path(rel_path: str, patterns: List[str]) -> bool:
        """Return True if normalized POSIX rel_path matches any exclude directory prefix or glob."""
        if not patterns:
            return False
        norm = rel_path.replace("\\", "/").lstrip("./")
        parts = [p for p in norm.split("/") if p]
        for raw_pat in patterns:
            pat = raw_pat.replace("\\", "/").strip().lstrip("./").rstrip("/")
            if not pat:
                continue
            # Direct prefix match (e.g. "data/seeds" excludes "data/seeds/a.json" and "svc/data/seeds/a.json")
            if not any(ch in pat for ch in "*?["):
                if norm == pat or norm.startswith(f"{pat}/") or f"/{pat}/" in f"/{norm}" or norm.endswith(f"/{pat}"):
                    return True
            else:
                if fnmatch.fnmatch(norm, pat):
                    return True
                # Support "**/foo/**" or "data/seeds/**" prefix globs
                if pat.endswith("/**"):
                    base_prefix = pat[:-3].rstrip("/")
                    if base_prefix and (norm == base_prefix or norm.startswith(f"{base_prefix}/") or f"/{base_prefix}/" in f"/{norm}"):
                        return True
                if parts and fnmatch.fnmatch(parts[-1], pat):
                    return True
        return False

    @staticmethod
    def _has_ignored_dir_segment(rel_path: str) -> bool:
        parts = [p for p in rel_path.replace("\\", "/").split("/") if p]
        return any(seg in IGNORED_DIRS for seg in parts[:-1])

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
            or base == "tests.rs"
            or base.endswith(("_test.go", "_test.py", "_test.rs", "_tests.rs"))
            or ".spec." in base
            or ".test." in base
        )

    @staticmethod
    def _is_comment_or_suppressed(line: str, ext: str = "") -> bool:
        stripped = line.strip()
        if not stripped:
            return True
        # Handle unified diff lines sitting in fixtures or patches
        if stripped.startswith("+") and not stripped.startswith("+++"):
            inner = stripped[1:].strip()
        else:
            inner = stripped

        is_rust_attr = ext == ".rs" and (inner.startswith("#[") or inner.startswith("#!["))
        if (
            inner.startswith("//")
            or (inner.startswith("#") and not is_rust_attr)
            or inner.startswith("/*")
            or inner.startswith("*")
            or inner.startswith("--")
        ):
            return True

        if re.search(r"(?i)(?://|#|--)\s*(?:nolint|nosec|ngpowers-ignore)\b", line):
            return True
        return False

    @staticmethod
    def _validate_match(rule: Dict[str, Any], match: re.Match, line: str = "", ext: str = "") -> bool:
        validator = rule.get("validator")
        if validator == "luhn":
            if not _is_valid_luhn(match.group(0)):
                return False
            if ext == ".json" and line:
                start, end = match.span()
                before = line[:start]
                after = line[end:]
                # Unquoted numeric literals in JSON (IDs, timestamps, metrics) are not PAN strings
                is_quoted = before.rstrip().endswith('"') and after.lstrip().startswith('"')
                if not is_quoted:
                    return False
                # Require a card/payment context keyword on the same line in JSON files
                if not _JSON_PAYMENT_CONTEXT_RE.search(line):
                    return False
            return True
        return True

    def scan_file(self, full_path: str, rel_path: str, ext: str) -> List[Dict[str, Any]]:
        """Scans a single file using both line-by-line and multi-line OWASP Top 10:2025 & Agentic/MCP 2026 rules."""
        file_findings: List[Dict[str, Any]] = []
        seen_keys: Set[Tuple[int, str]] = set()

        try:
            with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
                raw_content = f.read()
        except Exception:
            return file_findings

        lines = raw_content.splitlines()
        if ext == ".rs" and not self.include_tests:
            scan_lines = _mask_rust_cfg_test_blocks(raw_content).splitlines()
        else:
            scan_lines = lines
        sanitized_lines: List[str] = []

        for line_idx, line in enumerate(scan_lines, 1):
            if self._is_comment_or_suppressed(line, ext=ext):
                sanitized_lines.append("")
                continue

            sanitized_lines.append(line)

            for rule in OWASP_RULES:
                allowed_exts = rule.get("exts")
                if allowed_exts and ext not in allowed_exts:
                    continue

                for match in re.finditer(rule["pattern"], line):
                    if self._validate_match(rule, match, line=line, ext=ext):
                        key = (line_idx, rule["title"])
                        if key not in seen_keys:
                            seen_keys.add(key)
                            orig_line = lines[line_idx - 1] if 0 < line_idx <= len(lines) else line
                            file_findings.append({
                                "id": rule["id"],
                                "file": rel_path,
                                "line": line_idx,
                                "category": rule["category"],
                                "title": rule["title"],
                                "severity": rule["severity"],
                                "snippet": orig_line.strip()[:100],
                            })
                        break

        # Multi-line analysis on comment-stripped content preserving line numbers
        sanitized_text = "\n".join(sanitized_lines)
        for rule in MULTILINE_OWASP_RULES:
            allowed_exts = rule.get("exts")
            if allowed_exts and ext not in allowed_exts:
                continue

            for match in re.finditer(rule["pattern"], sanitized_text):
                if not self._validate_match(rule, match, ext=ext):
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

    def _resolve_scope_roots(
        self,
        target_dir: Optional[str] = None,
        service: Optional[str] = None,
    ) -> List[str]:
        """Resolve absolute directory roots to scan based on target_dir and/or service."""
        roots: List[str] = []
        seen: Set[str] = set()

        def _add_dir(path_str: str) -> None:
            abs_p = os.path.abspath(
                path_str if os.path.isabs(path_str) else os.path.join(self.project_root, path_str)
            )
            norm = os.path.normcase(abs_p)
            if os.path.isdir(abs_p) and norm not in seen:
                seen.add(norm)
                roots.append(abs_p)

        if target_dir:
            _add_dir(target_dir)
        if service:
            for sp in get_component_scope(service, self.project_root) or []:
                _add_dir(sp)

        if not roots and not target_dir and not service:
            roots.append(self.project_root)
        return roots

    @staticmethod
    def _git_stdout(repo_path: str, args: List[str]) -> Optional[str]:
        try:
            res = subprocess.run(
                ["git", "-c", "core.quotepath=false", *args],
                cwd=repo_path,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
            )
            if res.returncode == 0:
                return res.stdout
        except Exception:
            pass
        return None

    def _collect_git_diff_files_for_repo(
        self,
        repo_path: str,
        component: Optional[str] = None,
        branch_name: str = "",
    ) -> List[str]:
        """Collect absolute paths of changed/untracked files in a Git repository."""
        changed_rel: Set[str] = set()

        # Resolve target base branch for this component/repo
        base_branch = get_target_branch(self.project_root, component=component) or "main"
        if self._git_stdout(repo_path, ["rev-parse", "--verify", "--quiet", f"refs/heads/{base_branch}"]) is None:
            for alt in ("main", "master", "develop", "dev", "trunk"):
                if self._git_stdout(repo_path, ["rev-parse", "--verify", "--quiet", f"refs/heads/{alt}"]) is not None:
                    base_branch = alt
                    break

        cur_branch = (self._git_stdout(repo_path, ["rev-parse", "--abbrev-ref", "HEAD"]) or "").strip()

        # 1. Committed changes on task branch (or current feature branch) relative to base_branch
        diff_ref = ""
        if (
            branch_name
            and branch_name.lower() not in _GENERIC_BASE_BRANCHES
            and branch_name != base_branch
            and self._git_stdout(repo_path, ["rev-parse", "--verify", "--quiet", f"refs/heads/{branch_name}"]) is not None
        ):
            diff_ref = branch_name
        elif cur_branch and cur_branch not in ("HEAD", base_branch):
            diff_ref = "HEAD"

        if diff_ref and base_branch:
            diff_out = self._git_stdout(repo_path, ["diff", "--name-only", f"{base_branch}...{diff_ref}"])
            if diff_out:
                for line in diff_out.splitlines():
                    p = line.strip()
                    if p:
                        changed_rel.add(p)

        # 2. Working-tree staged, unstaged, and untracked files
        status_out = self._git_stdout(repo_path, ["status", "--porcelain", "-uall"])
        if status_out:
            for line in status_out.splitlines():
                if len(line) <= 3:
                    continue
                path_part = line[3:].strip()
                if " -> " in path_part:
                    path_part = path_part.split(" -> ", 1)[1].strip()
                path_part = path_part.strip('"')
                if path_part:
                    changed_rel.add(path_part)

        abs_files: List[str] = []
        for rel in sorted(changed_rel):
            full_p = os.path.abspath(os.path.join(repo_path, rel))
            if os.path.isfile(full_p):
                abs_files.append(full_p)
        return abs_files

    @staticmethod
    def _find_enclosing_root(file_path: str, roots: List[str]) -> Optional[str]:
        """Return the deepest root directory from `roots` enclosing `file_path`."""
        abs_f = os.path.normcase(os.path.abspath(file_path))
        best_root: Optional[str] = None
        best_len = -1
        for r in roots:
            abs_r_raw = os.path.abspath(r)
            abs_r = os.path.normcase(abs_r_raw)
            try:
                if os.path.normcase(os.path.commonpath([abs_r, abs_f])) == abs_r:
                    if len(abs_r) > best_len:
                        best_len = len(abs_r)
                        best_root = abs_r_raw
            except ValueError:
                continue
        return best_root

    @classmethod
    def _is_under_any_root(cls, file_path: str, roots: List[str]) -> bool:
        return cls._find_enclosing_root(file_path, roots) is not None

    def _collect_target_files(
        self,
        task_id: Optional[str] = None,
        db_path: Optional[str] = None,
        target_dir: Optional[str] = None,
        service: Optional[str] = None,
        diff_only: bool = False,
        files: Optional[List[str]] = None,
    ) -> Tuple[List[Tuple[str, str, str]], str]:
        """Collect filtered (full_path, rel_path, ext) tuples according to scope settings."""
        collected: List[Tuple[str, str, str]] = []
        seen_paths: Set[str] = set()

        def _maybe_add(full_p: str, scope_base: Optional[str] = None, explicit_file: bool = False) -> None:
            abs_p = os.path.abspath(full_p)
            norm_p = os.path.normcase(abs_p)
            if norm_p in seen_paths or not os.path.isfile(abs_p):
                return
            file_name = os.path.basename(abs_p)
            if file_name in IGNORED_FILES:
                return
            ext = self._resolve_effective_ext(file_name)
            if ext not in SUPPORTED_EXTENSIONS:
                return
            try:
                rel_p = os.path.relpath(abs_p, self.project_root).replace("\\", "/")
            except ValueError:
                rel_p = abs_p.replace("\\", "/")
            if scope_base:
                try:
                    scope_rel_p = os.path.relpath(abs_p, scope_base).replace("\\", "/")
                except ValueError:
                    scope_rel_p = rel_p
            else:
                scope_rel_p = rel_p
            if not explicit_file and self._has_ignored_dir_segment(scope_rel_p):
                return
            if self._is_excluded_path(rel_p, self.exclude_paths) or (
                scope_rel_p != rel_p and self._is_excluded_path(scope_rel_p, self.exclude_paths)
            ):
                return
            if not self.include_tests and self._is_test_file(scope_rel_p):
                return
            seen_paths.add(norm_p)
            collected.append((abs_p, rel_p, ext))

        # Mode 1: Explicit file list
        if files:
            for f_item in files:
                if not f_item:
                    continue
                cand = f_item if os.path.isabs(f_item) else os.path.join(self.project_root, f_item)
                _maybe_add(cand, explicit_file=True)
            return collected, "explicit_files"

        scope_roots = self._resolve_scope_roots(target_dir=target_dir, service=service)

        # Mode 2: Git diff-only scanning
        if diff_only:
            candidate_repos: List[Dict[str, Any]] = []
            seen_repo_paths: Set[str] = set()

            def _add_repo_entry(entry: Dict[str, Any]) -> None:
                rp = os.path.abspath(entry["path"])
                nrp = os.path.normcase(rp)
                if nrp not in seen_repo_paths and os.path.exists(os.path.join(rp, ".git")):
                    seen_repo_paths.add(nrp)
                    candidate_repos.append({"path": rp, "component": entry.get("component")})

            task_branch = ""
            if target_dir or service:
                for sr in scope_roots:
                    g_root = find_git_root(sr, boundary_root=self.project_root)
                    if g_root:
                        _add_repo_entry({"path": g_root, "component": service})
                    else:
                        for dr in discover_git_repos(sr):
                            _add_repo_entry(dr)
                if task_id:
                    t_res = resolve_task_components_and_repos(
                        project_root=self.project_root,
                        task_id=task_id,
                        service_id=service or "",
                        db_path=db_path,
                    )
                    task_branch = t_res.get("branch_name", "")
            else:
                if task_id:
                    t_res = resolve_task_components_and_repos(
                        project_root=self.project_root,
                        task_id=task_id,
                        db_path=db_path,
                    )
                    task_branch = t_res.get("branch_name", "")
                    for tr in t_res.get("repos", []):
                        _add_repo_entry(tr)
                if not candidate_repos:
                    for dr in discover_git_repos(self.project_root):
                        _add_repo_entry(dr)

            if candidate_repos:
                for repo in candidate_repos:
                    diff_files = self._collect_git_diff_files_for_repo(
                        repo["path"],
                        component=repo.get("component"),
                        branch_name=task_branch,
                    )
                    for df in diff_files:
                        enclosing_scope = self._find_enclosing_root(df, scope_roots)
                        if (target_dir or service) and enclosing_scope is None:
                            continue
                        scope_base = self._find_enclosing_root(
                            df,
                            [r for r in (enclosing_scope, repo["path"]) if r],
                        )
                        _maybe_add(df, scope_base=scope_base)
                return collected, "diff_only"
            # Non-git fallback when no Git repository exists in scope
            scope_mode = "full_fallback_no_git"
        else:
            scope_mode = "scoped_dir" if (target_dir or service) else "full"

        # Mode 3: Directory walk across scope_roots
        for walk_base in scope_roots:
            for root, dirs, walk_files in os.walk(walk_base):
                kept_dirs = []
                for d in dirs:
                    if d in IGNORED_DIRS:
                        continue
                    sub_full = os.path.join(root, d)
                    try:
                        sub_rel = os.path.relpath(sub_full, self.project_root).replace("\\", "/")
                    except ValueError:
                        sub_rel = sub_full.replace("\\", "/")
                    try:
                        sub_scope_rel = os.path.relpath(sub_full, walk_base).replace("\\", "/")
                    except ValueError:
                        sub_scope_rel = sub_rel
                    if self._is_excluded_path(sub_rel, self.exclude_paths) or (
                        sub_scope_rel != sub_rel and self._is_excluded_path(sub_scope_rel, self.exclude_paths)
                    ):
                        continue
                    kept_dirs.append(d)
                dirs[:] = kept_dirs
                for file_name in walk_files:
                    _maybe_add(os.path.join(root, file_name), scope_base=walk_base)

        return collected, scope_mode

    def scan(
        self,
        task_id: Optional[str] = None,
        db_path: Optional[str] = None,
        target_dir: Optional[str] = None,
        service: Optional[str] = None,
        diff_only: bool = False,
        files: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Executes scoped or full project scan and optionally records deduplicated CRITICAL/HIGH findings into state.db."""
        findings: List[Dict[str, Any]] = []

        target_files, scope_mode = self._collect_target_files(
            task_id=task_id,
            db_path=db_path,
            target_dir=target_dir,
            service=service,
            diff_only=diff_only,
            files=files,
        )

        for full_path, rel_path, ext in target_files:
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
                    blocking_findings = [f for f in findings if f["severity"] in ("CRITICAL", "HIGH")]
                    if blocking_findings:
                        task_exists = db.run_query(
                            "SELECT 1 FROM tasks WHERE task_id = ? LIMIT 1;",
                            (task_id,),
                            fetch_all=False,
                        )
                        if not task_exists:
                            db.init_task(task_id, branch_name="ad-hoc", track="scan")
                    existing_rows = db.run_query(
                        "SELECT file_path, line_number, description FROM vulnerabilities WHERE task_id = ?;",
                        (task_id,),
                        fetch_all=True,
                    ) or []
                    existing_keys: Set[Tuple[str, int, str]] = {
                        (str(r[0] or ""), int(r[1] or 0), str(r[2] or ""))
                        for r in existing_rows
                    }
                    for f in blocking_findings:
                        desc = f"[{f['id']}] {f['category']} - {f['title']}"
                        dedup_key = (str(f["file"]), int(f["line"]), desc)
                        if dedup_key in existing_keys:
                            continue
                        existing_keys.add(dedup_key)
                        db.add_vulnerability(
                            task_id=task_id,
                            severity=f["severity"].lower(),
                            file_path=f["file"],
                            line_number=f["line"],
                            description=desc,
                        )
            except Exception as exc:
                print(f"Warning: Failed to log CISO security findings to state.db: {exc}", file=sys.stderr)

        prefilter_status = "PREFILTER_BLOCKED" if has_blocking else "PREFILTER_CLEAN"
        return {
            "status": status,
            "verdict": verdict,
            "prefilter_status": prefilter_status,
            "scope": {
                "mode": scope_mode,
                "target_dir": target_dir or "",
                "service": service or "",
                "files_scanned": len(target_files),
            },
            "semantic_audit_required": True,
            "audit_notice": (
                "Tier 0 regex pre-filter ONLY. A clean pre-filter does NOT certify application security; "
                "run 'ngpowers security-surface' + 4-Hunter semantic audit + 'ngpowers validate-security-audit'."
            ),
            "blind_spots": [
                "IDOR / BOLA / BFLA / Multi-Tenant Isolation",
                "Business Logic & FSM State-Transition Bypass",
                "Race Conditions / TOCTOU / Double-Spend",
                "Multi-Step Source-to-Sink Taint (SQLi / SSRF / Path Traversal)",
                "Removed Auth / Validation / Timeout Checks in git diff",
            ],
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
    target_dir: Optional[str] = None,
    service: Optional[str] = None,
    diff_only: bool = False,
    files: Optional[List[str]] = None,
    exclude_paths: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Public helper function for CISO OWASP Top 10:2025 & Agentic/MCP 2026 security scan."""
    scanner = CisoSecurityScanner(
        project_root=project_root,
        include_tests=include_tests,
        exclude_paths=exclude_paths,
    )
    return scanner.scan(
        task_id=task_id,
        db_path=db_path,
        target_dir=target_dir,
        service=service,
        diff_only=diff_only,
        files=files,
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="NGPowers CISO Security Scanner (OWASP Top 10:2025, Agentic/MCP 2026, NHI, Supply Chain & PCI-DSS)."
    )
    parser.add_argument("--dir", "--project-root", "--root", dest="dir", default=None, help="Target project root directory.")
    parser.add_argument("--target-dir", dest="target_dir", default=None, help="Subdirectory path to scope the scan.")
    parser.add_argument("--service", default=None, help="Component/service name from .ngpowers/config.yml to scope the scan.")
    parser.add_argument("--diff-only", dest="diff_only", action="store_true", default=False, help="Scan only git-changed files in the target branch/component.")
    parser.add_argument("--no-diff-only", dest="diff_only", action="store_false", help="Scan all files in scope (disables diff-only mode).")
    parser.add_argument("--files", nargs="*", default=None, help="Explicit list of file paths to scan.")
    parser.add_argument("--task", default=None, help="Task ID to scope diff scan and record CRITICAL/HIGH vulnerabilities in state.db.")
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
        target_dir=args.target_dir,
        service=args.service,
        diff_only=args.diff_only,
        files=args.files,
    )

    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        counts = res["severity_counts"]
        print("[NGPowers] CISO Security Scanner (OWASP Top 10:2025 + Agentic/MCP 2026 + NHI + PCI-DSS)")
        print("=" * 84)
        print(
            f"Pre-Filter Status: {res['prefilter_status']} (Gate Verdict: {res['verdict']}) | "
            f"CRITICAL: {counts['CRITICAL']} | HIGH: {counts['HIGH']} | "
            f"MEDIUM: {counts['MEDIUM']} | LOW: {counts['LOW']}"
        )
        print("-" * 84)
        if not res["has_vulnerabilities"]:
            print("[PREFILTER CLEAN] 0 Tier-0 regex hits. Semantic CISO audit (IDOR, Taint, Business Logic, Race) is STILL REQUIRED.")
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

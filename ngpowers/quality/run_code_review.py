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
import fnmatch
import argparse
import subprocess
from typing import Dict, List, Optional, Any, Sequence, Tuple

_script_dir = os.path.dirname(os.path.abspath(__file__))
_SCANNER_SKIP_DIRECTIVE = "ngpowers: skip-scanner-rules"

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

try:
    from ngpowers.core.config import get_project_root, get_security_config, normalize_rel_path
except ImportError:
    def get_project_root():
        return os.getcwd()
    def get_security_config(project_root=None):
        return {}
    def normalize_rel_path(raw_path: str) -> str:
        norm = str(raw_path or "").strip().strip('"').replace("\\", "/")
        while norm.startswith("/") or norm.startswith("./"):
            norm = norm[1:] if norm.startswith("/") else norm[2:]
        return norm

try:
    from ngpowers.core.state_db import StateDB, resolve_db_path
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
        "pattern": r"(?i)(InsecureSkipVerify\s*:\s*true|rejectUnauthorized\s*:\s*false|verify\s*=\s*False|danger_accept_invalid_certs\s*\(\s*true\s*\)|DangerousAcceptAnyServerCertificateValidator|ServerCertificateCustomValidationCallback\s*=\s*\([^)]*\)\s*=>\s*true)",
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
        "pattern": r"(?i)(t\.Skip|describe\.skip|it\.skip|test\.skip|test\.fixme|@unittest\.skip|#\[\s*ignore\b|\[\s*(?:Fact|Theory)\s*\([^\]]*\bSkip\s*=|\[\s*Ignore\s*\()",
        "severity": "medium",
        "desc": "Skipped test marker detected in test files."
    },
    {
        "name": "C# Sync-over-Async Deadlock Risk",
        "pattern": r"(?:Async\s*\([^)]*\)\s*\.(?:Result\b|Wait\s*\()|\.GetAwaiter\s*\(\s*\)\.GetResult\s*\(|\bTask\.(?:WaitAll|WaitAny)\s*\()",
        "severity": "high",
        "desc": "Blocking sync-over-async call detected in C# (.Result / .Wait() / .GetResult() risks UI & ThreadPool deadlocks).",
        "ext": ".cs",
    },
    {
        "name": "C# Unobserved Crash (async void)",
        "pattern": r"\basync\s+void\s+(?!On[A-Z]\w*\s*\([^)]*EventArgs)",
        "severity": "high",
        "desc": "Non-event `async void` method detected in C#; unhandled exceptions crash the entire host process.",
        "ext": ".cs",
    },
    {
        "name": "Rust Production Panic / Debug Macro",
        "pattern": r"\b(?:todo!|unimplemented!|dbg!)\s*\(",
        "severity": "high",
        "desc": "Unfinished todo!/unimplemented! or dbg! macro left in production Rust code.",
        "ext": ".rs",
    },
    {
        "name": "Rust Raw Memory Transmute",
        "pattern": r"\b(?:std::|core::)?mem::transmute\b",
        "severity": "high",
        "desc": "Unsafe mem::transmute detected; prefer safe casts, TryFrom, or bytemuck/zerocopy.",
        "ext": ".rs",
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


GENERATED_DIR_SEGMENTS = frozenset({
    "dist",
    "build",
    ".next",
    ".turbo",
    "node_modules",
    "vendor",
    "coverage",
    ".nyc_output",
    "htmlcov",
    "target",
    "target-linux",
    "artifacts",
    "bin",
    "obj",
})

GENERATED_BUNDLE_PATHS = (
    "web/js/dashboard.js",
    "web/css/dashboard.css",
    "web/css/app.css",
)

GENERATED_FILE_SUFFIXES = (
    ".min.js",
    ".min.css",
    ".bundle.js",
    ".bundle.css",
    ".chunk.js",
    ".chunk.css",
    ".js.map",
    ".css.map",
    ".pb.go",
    ".g.cs",
    ".designer.cs",
    ".generated.ts",
    ".generated.js",
    ".generated.cs",
    ".gen.go",
    ".gen.ts",
    ".gen.js",
)

_AUTO_GENERATED_HEADER_RE = re.compile(
    r"^\s*(?://|/\*+|#|<!--)\s*(?:AUTO-GENERATED\s+FILE|DO NOT EDIT\s+DIRECTLY|Code generated by\b.*DO NOT EDIT)",
    re.IGNORECASE,
)


class CodeReviewer:
    """Independent hostile reviewer for git diffs."""

    def __init__(
        self,
        project_root: Optional[str] = None,
        exclude_paths: Optional[List[str]] = None,
        generated_bundle_paths: Optional[Sequence[str]] = None,
    ):
        self.project_root = project_root or get_project_root()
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
        src_bundles = GENERATED_BUNDLE_PATHS if generated_bundle_paths is None else generated_bundle_paths
        self.generated_bundle_paths: Tuple[str, ...] = tuple(
            normalize_rel_path(p).lower() for p in src_bundles if str(p).strip()
        )

    def get_git_diff_result(self, target_branch: str = "HEAD", staged: bool = False) -> Tuple[str, Optional[str]]:
        """Retrieve unified git diff text and optional error message (fail-closed, no fallback)."""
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
                shell=False
            )
            if res.returncode == 0:
                return res.stdout or "", None
            err_text = (res.stderr or res.stdout or f"git diff exited with code {res.returncode}").strip()
            return "", err_text
        except Exception as exc:
            return "", str(exc)

    def get_git_diff(self, target_branch: str = "HEAD", staged: bool = False) -> str:
        """Retrieves unified git diff text; raises RuntimeError if git fails."""
        diff_text, err = self.get_git_diff_result(target_branch=target_branch, staged=staged)
        if err:
            raise RuntimeError(f"git diff failed for '{'--cached' if staged else target_branch}': {err}")
        return diff_text

    @staticmethod
    def _is_test_or_scanner_file(file_path: str) -> bool:
        norm = file_path.replace("\\", "/").lower()
        base = os.path.basename(norm)
        if base in ("run_code_review.py", "owasp_scan.py", "security_owasp_scan.py") or norm.endswith(".md"):
            return True
        if "/tests/" in f"/{norm}" or "/__tests__/" in f"/{norm}" or "/benches/" in f"/{norm}":
            return True
        if (
            base.startswith("test_")
            or base.endswith(("_test.go", "_test.py", "_test.rs", "_tests.rs", "tests.cs", "test.cs"))
            or base in ("tests.rs", "verifyharness.cs")
            or ".spec." in base
            or ".test." in base
        ):
            return True
        return False

    @staticmethod
    def _extract_inline_suppression(code_line: str) -> Optional[Dict[str, Any]]:
        """Extract inline suppression directive metadata from code lines (ignores pure comments)."""
        stripped = code_line.strip()
        if not stripped or stripped.startswith(("//", "#", "/*", "*")):
            return None
        match = re.search(r"(?i)(?://|#)\s*(nolint|nosec|ngpowers-ignore)\b(?P<tail>.*)$", code_line)
        if not match:
            return None
        directive = match.group(1).lower()
        tail = (match.group("tail") or "").lstrip(":- \t")
        has_reason = bool(re.search(r"[A-Za-z0-9]{2,}", tail))
        return {"directive": directive, "has_reason": has_reason}

    @staticmethod
    def _is_comment_or_suppressed(code_line: str) -> bool:
        stripped = code_line.strip()
        if not stripped:
            return True
        # Skip pure comment lines (preserve Rust #[...] / #![...] attributes)
        if (
            stripped.startswith("//")
            or (stripped.startswith("#") and not stripped.startswith("#[") and not stripped.startswith("#!["))
            or stripped.startswith("/*")
            or stripped.startswith("*")
        ):
            return True
        # Check inline suppression directives
        if re.search(r"(?i)(?://|#)\s*(?:nolint|nosec|ngpowers-ignore)\b", code_line):
            return True
        return False

    @staticmethod
    def _is_excluded_path(rel_path: str, patterns: List[str]) -> bool:
        """Return True if normalized POSIX rel_path matches any exclude directory prefix or glob."""
        if not patterns:
            return False
        norm = normalize_rel_path(rel_path)
        parts = [p for p in norm.split("/") if p]
        for raw_pat in patterns:
            pat = normalize_rel_path(raw_pat).rstrip("/")
            if not pat:
                continue
            if not any(ch in pat for ch in "*?["):
                if norm == pat or norm.startswith(f"{pat}/") or f"/{pat}/" in f"/{norm}" or norm.endswith(f"/{pat}"):
                    return True
            else:
                if fnmatch.fnmatch(norm, pat):
                    return True
                if pat.endswith("/**"):
                    base_prefix = pat[:-3].rstrip("/")
                    if base_prefix and (
                        norm == base_prefix
                        or norm.startswith(f"{base_prefix}/")
                        or f"/{base_prefix}/" in f"/{norm}"
                    ):
                        return True
                if parts and fnmatch.fnmatch(parts[-1], pat):
                    return True
        return False

    def _has_auto_generated_header(self, file_path: str, max_lines: int = 5) -> bool:
        """Check the top lines of an on-disk file for an auto-generated header banner."""
        if not self.project_root or not file_path or file_path in ("Unknown", "/dev/null"):
            return False
        abs_path = file_path if os.path.isabs(file_path) else os.path.join(self.project_root, file_path)
        if not os.path.isfile(abs_path):
            return False
        try:
            with open(abs_path, "r", encoding="utf-8", errors="ignore") as f:
                for _ in range(max_lines):
                    header_line = f.readline()
                    if not header_line:
                        break
                    if _AUTO_GENERATED_HEADER_RE.match(header_line.lstrip("\ufeff")):
                        return True
        except OSError:
            return False
        return False

    def _has_scanner_skip_directive(self, file_path: str, max_lines: int = 10) -> bool:
        """Check the top lines of an on-disk file for the declarative scanner skip directive."""
        if not self.project_root or not file_path or file_path in ("Unknown", "/dev/null"):
            return False
        abs_path = file_path if os.path.isabs(file_path) else os.path.join(self.project_root, file_path)
        if not os.path.isfile(abs_path):
            return False
        try:
            with open(abs_path, "r", encoding="utf-8", errors="ignore") as f:
                for _ in range(max_lines):
                    header_line = f.readline()
                    if not header_line:
                        break
                    if _SCANNER_SKIP_DIRECTIVE in header_line:
                        return True
        except OSError:
            return False
        return False

    def _is_generated_or_excluded_file(self, file_path: str) -> bool:
        """Return True for compiled bundles, build artifacts, excluded paths, and auto-generated files."""
        if not file_path or file_path in ("Unknown", "/dev/null"):
            return True
        norm = normalize_rel_path(file_path).lower()
        parts = [p for p in norm.split("/") if p]
        if any(seg in GENERATED_DIR_SEGMENTS for seg in parts[:-1]):
            return True
        if norm in self.generated_bundle_paths or any(norm.endswith(f"/{bundle}") for bundle in self.generated_bundle_paths):
            return True
        if norm.endswith(GENERATED_FILE_SUFFIXES):
            return True
        if self._is_excluded_path(file_path, self.exclude_paths):
            return True
        if self._has_auto_generated_header(file_path):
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
        suppressions: List[Dict[str, Any]] = []
        files_scanned = 0
        lines = diff_text.splitlines()
        current_file = "Unknown"
        line_num = 0
        in_rust_cfg_test = False
        skip_current_file = False
        skip_scanner_rules = False
        skip_cache: Dict[str, bool] = {}
        recent_context_lines: List[str] = []

        for line in lines:
            if line.startswith("+++ b/"):
                current_file = line[6:].strip()
                line_num = 0
                in_rust_cfg_test = False
                recent_context_lines.clear()
                skip_current_file = self._is_generated_or_excluded_file(current_file)
                if not skip_current_file:
                    files_scanned += 1
                if current_file not in skip_cache:
                    skip_cache[current_file] = self._has_scanner_skip_directive(current_file)
                skip_scanner_rules = skip_cache[current_file]
                continue

            if line.startswith("+++ "):
                current_file = "/dev/null"
                line_num = 0
                in_rust_cfg_test = False
                skip_scanner_rules = False
                recent_context_lines.clear()
                skip_current_file = True
                continue

            if line.startswith("@@"):
                match = re.search(r"\+(\d+)", line)
                if match:
                    line_num = int(match.group(1)) - 1
                recent_context_lines.clear()
                continue

            if skip_current_file:
                continue

            if line.startswith(" "):
                line_num += 1
                ctx_line = line[1:]
                if line_num <= 5 and _AUTO_GENERATED_HEADER_RE.match(ctx_line.lstrip("\ufeff")):
                    skip_current_file = True
                    continue
                if line_num <= 10 and _SCANNER_SKIP_DIRECTIVE in ctx_line:
                    skip_scanner_rules = True
                    skip_cache[current_file] = True
                if current_file.endswith(".rs"):
                    recent_context_lines.append(ctx_line)
                    if len(recent_context_lines) > 4:
                        recent_context_lines.pop(0)
                    if re.search(r"#\[\s*cfg\s*\(\s*test\s*\)\s*\]|\bmod\s+tests\s*\{", ctx_line):
                        in_rust_cfg_test = True
                continue

            if line.startswith("+") and not line.startswith("+++"):
                line_num += 1
                code_line = line[1:]

                if line_num <= 5 and _AUTO_GENERATED_HEADER_RE.match(code_line.lstrip("\ufeff")):
                    skip_current_file = True
                    continue
                if line_num <= 10 and _SCANNER_SKIP_DIRECTIVE in code_line:
                    skip_scanner_rules = True
                    skip_cache[current_file] = True
                    tail = code_line.split(_SCANNER_SKIP_DIRECTIVE, 1)[1].lstrip(":- \t")
                    suppressions.append({
                        "file": current_file,
                        "line": line_num,
                        "directive": "skip-scanner-rules",
                        "has_reason": bool(re.search(r"[A-Za-z0-9]{2,}", tail)),
                        "code_snippet": code_line.strip(),
                    })

                if current_file.endswith(".rs") and re.search(
                    r"#\[\s*cfg\s*\(\s*test\s*\)\s*\]|\bmod\s+tests\s*\{", code_line
                ):
                    in_rust_cfg_test = True

                recent_context_lines.append(code_line)
                if len(recent_context_lines) > 4:
                    recent_context_lines.pop(0)

                supp_meta = self._extract_inline_suppression(code_line)
                if supp_meta is not None:
                    suppressions.append({
                        "file": current_file,
                        "line": line_num,
                        "directive": supp_meta["directive"],
                        "has_reason": supp_meta["has_reason"],
                        "code_snippet": code_line.strip(),
                    })

                if self._is_comment_or_suppressed(code_line):
                    continue

                is_test_file = not include_tests and (
                    self._is_test_or_scanner_file(current_file) or in_rust_cfg_test
                )

                # Rust-specific check: unsafe block without preceding // SAFETY: justification
                if (
                    current_file.endswith(".rs")
                    and not is_test_file
                    and re.search(r"\bunsafe\s*\{", code_line)
                ):
                    has_safety_doc = any("SAFETY:" in prev for prev in recent_context_lines)
                    if not has_safety_doc:
                        findings.append({
                            "file": current_file,
                            "line": line_num,
                            "rule": "Undocumented Unsafe Block",
                            "severity": "high",
                            "description": "Rust `unsafe` block is missing a mandatory `// SAFETY:` invariant comment.",
                            "code_snippet": code_line.strip(),
                        })

                for rule in DEVILS_ADVOCATE_RULES:
                    req_ext = rule.get("ext")
                    if req_ext and not current_file.lower().endswith(req_ext):
                        continue
                    if is_test_file and rule["name"] != "Skipped Test Marker":
                        continue
                    if is_test_file and skip_scanner_rules:
                        continue
                    if is_test_file and rule["name"] == "Skipped Test Marker":
                        ctx_window = "\n".join(recent_context_lines + [code_line])
                        if re.search(r"@allow-skip\b", ctx_window, re.IGNORECASE) and re.search(r"[A-Z][A-Z0-9]+-\d+", ctx_window):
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
            "diff_empty": not bool(diff_text.strip()),
            "files_scanned": files_scanned,
            "high_severity_count": high_count,
            "medium_severity_count": medium_count,
            "total_findings": len(findings),
            "suppression_count": len(suppressions),
            "suppressions": suppressions,
            "findings": findings
        }


def _record_cli_error_code(error_code: str) -> None:
    """Safely record an explicit canonical error code for telemetry."""
    try:
        from ngpowers.core.telemetry_remote import set_last_cli_error_code
        set_last_cli_error_code(error_code)
    except Exception:
        pass


def run_code_review(
    diff_target: str = "HEAD",
    task_id: Optional[str] = None,
    staged: bool = False,
    project_root: Optional[str] = None
) -> Dict[str, Any]:
    """Public helper function for fail-closed code review execution."""
    reviewer = CodeReviewer(project_root=project_root)
    diff_label = "--cached" if staged else diff_target
    diff_text, git_err = reviewer.get_git_diff_result(target_branch=diff_target, staged=staged)
    if git_err:
        return {
            "status": "error",
            "verdict": "ERROR",
            "error": git_err,
            "diff_target": diff_label,
            "diff_empty": True,
            "files_scanned": 0,
            "high_severity_count": 0,
            "medium_severity_count": 0,
            "total_findings": 0,
            "suppression_count": 0,
            "suppressions": [],
            "findings": [],
        }
    res = reviewer.review_diff(diff_text, task_id=task_id)
    res["diff_target"] = diff_label
    return res


def main():
    parser = argparse.ArgumentParser(description="NGPowers Canonical Adversarial Code Review & SAST Gate")
    parser.add_argument("--diff-target", default="HEAD", help="Git diff target (e.g. HEAD, <target_branch>...HEAD)")
    parser.add_argument("--staged", action="store_true", help="Check staged changes (--cached)")
    parser.add_argument("--task", default=None, help="Task ID to log findings in state.db")
    parser.add_argument("--strict", action="store_true", help="Fail also on medium severity warnings")
    parser.add_argument("--fail-on-empty", action="store_true", help="Fail if the target git diff is empty")
    parser.add_argument("--json", action="store_true", help="Output JSON result")

    args = parser.parse_args()

    res = run_code_review(diff_target=args.diff_target, task_id=args.task, staged=args.staged)

    if res.get("status") == "error":
        _record_cli_error_code("git_command_failed")
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"\n[NGPowers Adversarial Code Review] ERROR: {res.get('error', 'git diff failed')}\n", file=sys.stderr)
        sys.exit(1)

    if args.fail_on_empty and res.get("diff_empty"):
        res["status"] = "error"
        res["verdict"] = "ERROR"
        res["error"] = f"Empty git diff for target '{res.get('diff_target', args.diff_target)}'."
        _record_cli_error_code("validation_failed")
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"\n[NGPowers Adversarial Code Review] ERROR: {res['error']}\n", file=sys.stderr)
        sys.exit(1)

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
        if res.get("suppressions"):
            print(" ⚠️  Added suppression directives to audit:")
            for s in res["suppressions"]:
                reason_tag = "reason=ok" if s.get("has_reason") else "reason=MISSING"
                print(f"    - {s['file']}:{s['line']} [{s['directive']}] ({reason_tag})")
        print("=" * 70 + "\n")

    if res["verdict"] == "CHANGES_REQUESTED":
        _record_cli_error_code("gate_blocked")
        sys.exit(1)
    if args.strict and res["medium_severity_count"] > 0:
        _record_cli_error_code("gate_blocked")
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()

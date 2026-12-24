#!/usr/bin/env python3
"""
triage_security.py - Honest Security Triage & Multi-Scanner Orchestrator (Zero Theater).
Supports: semgrep, gitleaks, osv-scanner, trivy, gosec, govulncheck, cargo-audit, cargo-deny,
dotnet-vuln, npm-audit, bandit, pip-audit, checkov, hadolint, owasp-scan, auto, check-tools.
NEVER masks missing scanner binaries with exit code 0: missing binaries return status='scanner_missing'
with exit code 2 (INCOMPLETE_COVERAGE under security.strictness=maximum).
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple

from ngpowers.core.config import get_project_root, get_security_config

COMMAND_MAP: Dict[str, List[str]] = {
    "semgrep": ["semgrep", "scan", "--config", "auto", "--json", "--quiet"],
    "gitleaks": ["gitleaks", "detect", "--no-git", "--report-format", "json", "--report-path", "-"],
    "osv-scanner": ["osv-scanner", "--format", "json", "-r", "."],
    "trivy": ["trivy", "fs", "--format", "json", "--scanners", "vuln,secret,misconfig", "."],
    "gosec": ["gosec", "-fmt=json", "./..."],
    "govulncheck": ["govulncheck", "-json", "./..."],
    "cargo-audit": ["cargo", "audit", "--json"],
    "cargo-deny": ["cargo", "deny", "check"],
    "dotnet-vuln": ["dotnet", "list", "package", "--vulnerable", "--include-transitive", "--format", "json"],
    "npm-audit": ["npm", "audit", "--json"],
    "bandit": ["bandit", "-r", ".", "-f", "json", "-q"],
    "pip-audit": ["pip-audit", "--format", "json"],
    "checkov": ["checkov", "-d", ".", "-o", "json", "--quiet"],
    "hadolint": ["hadolint", "--format", "json", "Dockerfile"],
}

INSTALL_HINTS: Dict[str, str] = {
    "semgrep": "pip install semgrep  (or: brew install semgrep)",
    "gitleaks": "brew install gitleaks  (or: winget install Gitleaks.Gitleaks / go install github.com/gitleaks/gitleaks/v8@latest)",
    "osv-scanner": "go install github.com/google/osv-scanner/cmd/osv-scanner@latest  (or: brew install osv-scanner)",
    "trivy": "brew install trivy  (or: winget install AquaSecurity.Trivy)",
    "gosec": "go install github.com/securego/gosec/v2/cmd/gosec@latest",
    "govulncheck": "go install golang.org/x/vuln/cmd/govulncheck@latest",
    "cargo-audit": "cargo install cargo-audit",
    "cargo-deny": "cargo install cargo-deny",
    "dotnet-vuln": "Install .NET SDK (`dotnet` CLI)",
    "npm-audit": "Install Node.js / npm",
    "bandit": "pip install bandit",
    "pip-audit": "pip install pip-audit",
    "checkov": "pip install checkov",
    "hadolint": "brew install hadolint  (or download binary from hadolint releases)",
}

SCANNER_BLIND_SPOTS: Dict[str, str] = {
    "semgrep": "AST/dataflow SAST across polyglot source files and custom security rules",
    "gitleaks": "Entropy-based secret & credential detection across files and git history",
    "osv-scanner": "Cross-ecosystem SCA dependency CVE lookup (OSV/CISA KEV)",
    "trivy": "Filesystem/container CVE, secret, and IaC misconfiguration scan",
    "gosec": "Go-specific AST security rules (G101-G602)",
    "govulncheck": "Go call-graph CVE reachability analysis",
    "cargo-audit": "RustSec crate vulnerability audit",
    "cargo-deny": "Rust dependency license, ban, and advisory enforcement",
    "dotnet-vuln": ".NET NuGet transitive vulnerability check",
    "npm-audit": "JavaScript/TypeScript npm dependency CVE audit",
    "bandit": "Python AST security checks",
    "pip-audit": "Python PyPI dependency CVE audit",
    "checkov": "Terraform / Kubernetes / Helm / GitHub Actions IaC security scan",
    "hadolint": "Dockerfile security & best-practice linting",
}


def _resolve_executable(cmd_list: List[str]) -> Optional[List[str]]:
    """Resolves executable path cross-platform without shell=True; returns None if missing."""
    exe = shutil.which(cmd_list[0])
    if not exe:
        return None
    if cmd_list[0] == "cargo" and len(cmd_list) > 1 and cmd_list[1] in ("audit", "deny"):
        sub_bin = f"cargo-{cmd_list[1]}"
        if not shutil.which(sub_bin):
            return None
    return [exe] + cmd_list[1:]


def detect_applicable_scanners(project_root: Optional[str] = None) -> List[str]:
    """Determines all security scanners applicable to the target repository's real tech stack."""
    root = os.path.abspath(project_root or get_project_root())
    scanners: List[str] = ["semgrep", "gitleaks", "osv-scanner"]
    has_go = False
    has_js = False
    has_py = False
    has_rust = False
    has_cs = False
    has_docker = False
    has_iac = False

    skip_dirs = {".git", "node_modules", "vendor", "target", "dist", "build", ".venv", "__pycache__", ".ngpowers"}
    for dirpath, dirnames, filenames in os.walk(root):
        rel = os.path.relpath(dirpath, root).replace("\\", "/") if dirpath != root else "."
        depth = 0 if rel == "." else rel.count("/") + 1
        dirnames[:] = [d for d in dirnames if d not in skip_dirs and not d.startswith(".")]
        if depth > 3:
            dirnames[:] = []
            continue
        for fn in filenames:
            low = fn.lower()
            if low in ("go.mod", "go.work"):
                has_go = True
            elif low == "package.json":
                has_js = True
            elif (
                low in ("pyproject.toml", "requirements.txt", "uv.lock", "pylock.toml", "poetry.lock", "setup.py", "setup.cfg", "pipfile")
                or (low.startswith("requirements") and low.endswith(".txt"))
            ):
                has_py = True
            elif low == "cargo.toml":
                has_rust = True
            elif low.endswith((".csproj", ".sln", ".slnx")):
                has_cs = True
            elif low == "dockerfile" or low.startswith("dockerfile."):
                has_docker = True
            elif low.endswith(".tf") or (".github/workflows" in rel.lower() and low.endswith((".yml", ".yaml"))):
                has_iac = True

    if has_go:
        scanners.extend(["gosec", "govulncheck"])
    if has_js:
        scanners.append("npm-audit")
    if has_py:
        scanners.extend(["bandit", "pip-audit"])
    if has_rust:
        scanners.extend(["cargo-audit", "cargo-deny"])
    if has_cs:
        scanners.append("dotnet-vuln")
    if has_docker:
        scanners.extend(["hadolint", "trivy"])
    if has_iac:
        scanners.extend(["checkov", "trivy"])

    return list(dict.fromkeys(scanners))


def check_installed_tools(project_root: Optional[str] = None) -> Dict[str, Any]:
    """Reports installed vs missing applicable scanners with exact install hints and blind spots."""
    root = os.path.abspath(project_root or get_project_root())
    applicable = detect_applicable_scanners(root)
    installed: List[str] = ["owasp-scan"]
    missing: List[Dict[str, str]] = []

    for tool in applicable:
        cmd = COMMAND_MAP.get(tool)
        if not cmd:
            continue
        if _resolve_executable(cmd):
            installed.append(tool)
        else:
            missing.append({
                "tool": tool,
                "install_hint": INSTALL_HINTS.get(tool, f"Install '{cmd[0]}' and add it to PATH"),
                "blind_spot": SCANNER_BLIND_SPOTS.get(tool, "Static/SCA security check"),
            })

    return {
        "project_root": root,
        "applicable_scanners": ["owasp-scan"] + applicable,
        "installed_scanners": installed,
        "missing_scanners": missing,
        "all_installed": len(missing) == 0,
    }


def _parse_dotnet_vuln_json(
    stdout: str,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Optional[str]]:
    """Parse `dotnet list package --vulnerable --include-transitive --format json` output."""
    try:
        data = json.loads(stdout)
    except Exception as exc:
        return [], [], f"Invalid JSON from dotnet list package: {exc}"
    if not isinstance(data, dict):
        return [], [], "Unexpected JSON root from dotnet list package (expected object)."

    vulnerabilities: List[Dict[str, Any]] = []
    error_problems: List[Dict[str, Any]] = []
    for proj in data.get("projects") or []:
        if not isinstance(proj, dict):
            continue
        proj_path = str(proj.get("path") or "")
        for problem in proj.get("problems") or []:
            if isinstance(problem, dict) and str(problem.get("level") or "").strip().lower() == "error":
                error_problems.append({
                    "project": proj_path,
                    "level": str(problem.get("level") or ""),
                    "text": str(problem.get("text") or ""),
                })
        for fw in proj.get("frameworks") or []:
            if not isinstance(fw, dict):
                continue
            fw_name = str(fw.get("framework") or "")
            for key, kind in (("topLevelPackages", "direct"), ("transitivePackages", "transitive")):
                for pkg in fw.get(key) or []:
                    if not isinstance(pkg, dict):
                        continue
                    for vuln in pkg.get("vulnerabilities") or []:
                        if not isinstance(vuln, dict):
                            continue
                        vulnerabilities.append({
                            "project": proj_path,
                            "framework": fw_name,
                            "dependency_kind": kind,
                            "package": str(pkg.get("id") or ""),
                            "resolved_version": str(pkg.get("resolvedVersion") or ""),
                            "severity": str(vuln.get("severity") or ""),
                            "advisory_url": str(vuln.get("advisoryurl") or vuln.get("advisoryUrl") or ""),
                        })
    return vulnerabilities, error_problems, None


def run_single_scanner(command: str, project_root: Optional[str] = None) -> Dict[str, Any]:
    """Executes one security scanner honestly; missing binaries return status='scanner_missing' & exit_code=2."""
    root = os.path.abspath(project_root or get_project_root())
    if command in ("owasp-scan", "ciso"):
        from ngpowers.security.owasp_scan import scan_owasp_security
        res = scan_owasp_security(project_root=root)
        res["command"] = "owasp-scan"
        res["exit_code"] = 1 if res.get("verdict") == "BLOCKED" else 0
        return res

    base_cmd = COMMAND_MAP.get(command)
    if not base_cmd:
        return {
            "status": "error",
            "command": command,
            "exit_code": 1,
            "message": f"Unknown security scanner '{command}'.",
        }

    resolved_cmd = _resolve_executable(base_cmd)
    if not resolved_cmd:
        return {
            "status": "scanner_missing",
            "command": command,
            "exit_code": 2,
            "message": f"Scanner binary '{base_cmd[0]}' is NOT installed or not in PATH (coverage incomplete).",
            "install_hint": INSTALL_HINTS.get(command, f"Install '{base_cmd[0]}'"),
            "blind_spot": SCANNER_BLIND_SPOTS.get(command, "Static/SCA security check"),
        }

    try:
        res = subprocess.run(
            resolved_cmd,
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            timeout=120,
        )
    except subprocess.TimeoutExpired:
        return {
            "status": "timeout",
            "command": command,
            "exit_code": 2,
            "message": f"Scanner '{command}' timed out after 120s.",
        }

    if res.returncode == 0:
        if command == "dotnet-vuln":
            vulns, error_problems, parse_error = _parse_dotnet_vuln_json(res.stdout or "")
            if vulns:
                return {
                    "status": "vulnerabilities_found",
                    "command": "dotnet-vuln",
                    "exit_code": 1,
                    "vulnerabilities_count": len(vulns),
                    "details": {"vulnerabilities": vulns},
                }
            if error_problems or parse_error:
                return {
                    "status": "error",
                    "command": "dotnet-vuln",
                    "exit_code": 1,
                    "message": parse_error or "dotnet-vuln reported project restore/audit errors; run 'dotnet restore' before auditing.",
                    "problems": error_problems,
                }
        return {
            "status": "clean",
            "command": command,
            "exit_code": 0,
            "semantic_audit_required": True,
            "message": f"Scanner ({command}) completed with 0 reported issues. Semantic audit still required.",
        }

    try:
        data = json.loads(res.stdout)
        return {
            "status": "vulnerabilities_found",
            "command": command,
            "exit_code": 1,
            "details": data,
        }
    except Exception:
        raw_output = (res.stdout or "") + "\n" + (res.stderr or "")
        lines = [line.strip() for line in raw_output.splitlines() if line.strip()]
        return {
            "status": "vulnerabilities_found",
            "command": command,
            "exit_code": 1,
            "top_findings": lines[:15],
        }


def run_auto_security_triage(
    project_root: Optional[str] = None,
    strictness: Optional[str] = None,
) -> Dict[str, Any]:
    """Runs owasp-scan + ALL applicable installed scanners and honestly flags any missing_scanners."""
    root = os.path.abspath(project_root or get_project_root())
    sec_cfg = get_security_config(root) or {}
    eff_strictness = (strictness or sec_cfg.get("strictness") or "maximum").strip().lower()
    req_all = bool(sec_cfg.get("require_all_applicable_scanners", True)) if eff_strictness == "maximum" else False

    tools_info = check_installed_tools(root)
    results: List[Dict[str, Any]] = []
    executed: List[str] = []
    vuln_scanners: List[str] = []

    for tool in tools_info["installed_scanners"]:
        r = run_single_scanner(tool, project_root=root)
        executed.append(tool)
        results.append(r)
        if r.get("exit_code") == 1 or r.get("status") in ("vulnerabilities_found", "error") or r.get("verdict") == "BLOCKED":
            vuln_scanners.append(tool)

    missing = tools_info["missing_scanners"]
    if vuln_scanners:
        overall = "VULNERABILITIES_FOUND"
        exit_code = 1
    elif missing and req_all:
        overall = "INCOMPLETE_COVERAGE"
        exit_code = 2
    elif missing:
        overall = "INCOMPLETE_COVERAGE_WARNING"
        exit_code = 0
    else:
        overall = "VERIFIED_PREFILTER_CLEAN"
        exit_code = 0

    return {
        "overall_status": overall,
        "exit_code": exit_code,
        "strictness": eff_strictness,
        "semantic_audit_required": True,
        "executed_scanners": executed,
        "scanners_with_findings": vuln_scanners,
        "missing_scanners": missing,
        "results": results,
    }


def triage_security(command: str = "gosec", strictness: Optional[str] = None) -> None:
    if command == "check-tools":
        res = check_installed_tools()
        print(json.dumps(res, indent=2, ensure_ascii=False))
        sys.exit(0 if res["all_installed"] else 2)
    if command == "auto":
        res = run_auto_security_triage(strictness=strictness)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        sys.exit(int(res["exit_code"]))

    res = run_single_scanner(command)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    sys.exit(int(res.get("exit_code", 1)))


def main() -> None:
    supported = list(COMMAND_MAP.keys()) + ["owasp-scan", "ciso", "auto", "check-tools"]
    parser = argparse.ArgumentParser(
        prog="ngpowers triage-security",
        usage="ngpowers triage-security [auto|check-tools|owasp-scan|semgrep|gitleaks|osv-scanner|trivy|gosec|govulncheck|...] [--strictness maximum|balanced|minimal] [--json]",
        description="NGPowers Zero-Theater Security Triage Orchestrator",
    )
    parser.add_argument("command", nargs="?", default="auto", choices=supported, help="Scanner or mode (auto | check-tools | ...)")
    parser.add_argument("--strictness", default=None, choices=["maximum", "balanced", "minimal"])
    parser.add_argument("--json", action="store_true", help="Output JSON (default)")
    args = parser.parse_args()
    triage_security(args.command, strictness=args.strictness)


if __name__ == "__main__":
    main()

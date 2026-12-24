#!/usr/bin/env python3
"""
triage_security.py - Honest Security Triage & Multi-Scanner Orchestrator (Zero Theater).
Supports: semgrep, gitleaks, osv-scanner, trivy, gosec, govulncheck, cargo-audit, cargo-deny,
dotnet-vuln, npm-audit, pnpm-audit, yarn-audit, bandit, pip-audit, checkov, hadolint,
owasp-scan, auto, check-tools.
NEVER masks missing scanner binaries with exit code 0: missing binaries return status='scanner_missing'
with exit code 2 (INCOMPLETE_COVERAGE under security.strictness=maximum).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

from ngpowers.core.config import get_project_root, get_security_config
from ngpowers.quality.triage_security_parsers import (
    JS_AUDIT_COMMANDS,
    JS_AUDIT_MAX_ITEMS,
    _JS_SEVERITY_RANK,
    _parse_dotnet_vuln_json,
    _parse_js_audit_output,
    compact_scanner_output,
)

__all__ = [
    "COMMAND_MAP",
    "INSTALL_HINTS",
    "SCANNER_BLIND_SPOTS",
    "JS_AUDIT_COMMANDS",
    "JS_AUDIT_MAX_ITEMS",
    "_parse_dotnet_vuln_json",
    "_parse_js_audit_output",
    "compact_scanner_output",
    "detect_applicable_scanners",
    "check_installed_tools",
    "run_single_scanner",
    "run_auto_security_triage",
    "triage_security",
    "main",
]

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
    "pnpm-audit": ["pnpm", "audit", "--json"],
    "yarn-audit": ["yarn", "npm", "audit", "--json"],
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
    "pnpm-audit": "Install pnpm (`corepack enable` or `npm i -g pnpm`)",
    "yarn-audit": "Install Yarn (`corepack enable` or `npm i -g yarn`)",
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
    "gosec": "Go-specific AST & taint security rules (G101-G7xx)",
    "govulncheck": "Go call-graph CVE reachability analysis",
    "cargo-audit": "RustSec crate vulnerability audit",
    "cargo-deny": "Rust dependency license, ban, and advisory enforcement",
    "dotnet-vuln": ".NET NuGet transitive vulnerability check",
    "npm-audit": "JavaScript/TypeScript npm dependency CVE audit",
    "pnpm-audit": "JavaScript/TypeScript pnpm dependency CVE audit",
    "yarn-audit": "JavaScript/TypeScript Yarn dependency CVE audit",
    "bandit": "Python AST security checks",
    "pip-audit": "Python PyPI dependency CVE audit",
    "checkov": "Terraform / Kubernetes / Helm / GitHub Actions IaC security scan",
    "hadolint": "Dockerfile security & best-practice linting",
}

_SKIP_DIRS = {".git", "node_modules", "vendor", "target", "dist", "build", ".venv", "__pycache__", ".ngpowers"}
_JS_LOCKFILES: Dict[str, Tuple[str, ...]] = {
    "pnpm-audit": ("pnpm-lock.yaml",),
    "yarn-audit": ("yarn.lock",),
    "npm-audit": ("package-lock.json", "npm-shrinkwrap.json"),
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
    has_go = has_js = has_npm_lock = has_pnpm_lock = has_yarn_lock = has_bun_lock = False
    has_py = has_rust = has_cs = has_docker = has_iac = False

    for dirpath, dirnames, filenames in os.walk(root):
        rel = os.path.relpath(dirpath, root).replace("\\", "/") if dirpath != root else "."
        depth = 0 if rel == "." else rel.count("/") + 1
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS and not d.startswith(".")]
        if depth > 3:
            dirnames[:] = []
            continue
        for fn in filenames:
            low = fn.lower()
            if low in ("go.mod", "go.work"):
                has_go = True
            elif low == "package.json":
                has_js = True
            elif low in ("package-lock.json", "npm-shrinkwrap.json"):
                has_npm_lock = True
            elif low == "pnpm-lock.yaml":
                has_pnpm_lock = True
            elif low == "yarn.lock":
                has_yarn_lock = True
            elif low in ("bun.lock", "bun.lockb"):
                has_bun_lock = True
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
        if has_pnpm_lock:
            scanners.append("pnpm-audit")
        if has_yarn_lock:
            scanners.append("yarn-audit")
        if has_npm_lock or not (has_pnpm_lock or has_yarn_lock or has_bun_lock):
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


def _find_js_audit_dirs(command: str, root: str, max_dirs: int = 5) -> List[str]:
    """Find root or monorepo JS subdirectories containing matching lockfiles (depth <= 3)."""
    lockfiles = _JS_LOCKFILES.get(command, ())
    if any(os.path.isfile(os.path.join(root, lf)) for lf in lockfiles):
        return [root]

    lock_dirs: List[str] = []
    pkg_dirs: List[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel = os.path.relpath(dirpath, root).replace("\\", "/") if dirpath != root else "."
        depth = 0 if rel == "." else rel.count("/") + 1
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS and not d.startswith("."))
        if depth > 3:
            dirnames[:] = []
            continue
        low_files = {fn.lower() for fn in filenames}
        if any(lf in low_files for lf in lockfiles):
            lock_dirs.append(dirpath)
        elif command == "npm-audit" and "package.json" in low_files:
            pkg_dirs.append(dirpath)

    if lock_dirs:
        return sorted(lock_dirs)[:max_dirs]
    if command == "npm-audit" and os.path.isfile(os.path.join(root, "package.json")):
        return [root]
    if pkg_dirs:
        return sorted(pkg_dirs)[:max_dirs]
    return [root]


def _resolve_js_audit_cmd(command: str, resolved_cmd: List[str], target_dir: str) -> List[str]:
    """Select Yarn Classic v1 (`yarn audit --json`) vs Yarn Berry (`yarn npm audit --json`)."""
    if command != "yarn-audit":
        return resolved_cmd
    pkg_manager = ""
    pkg_path = os.path.join(target_dir, "package.json")
    if os.path.isfile(pkg_path):
        try:
            with open(pkg_path, "r", encoding="utf-8", errors="replace") as f:
                pkg_data = json.load(f)
            if isinstance(pkg_data, dict):
                pkg_manager = str(pkg_data.get("packageManager") or "").strip().lower()
        except (OSError, ValueError):
            pkg_manager = ""

    is_classic = False
    if pkg_manager.startswith("yarn@1."):
        is_classic = True
    elif not os.path.isfile(os.path.join(target_dir, ".yarnrc.yml")):
        lock_path = os.path.join(target_dir, "yarn.lock")
        if os.path.isfile(lock_path):
            try:
                with open(lock_path, "r", encoding="utf-8", errors="replace") as f:
                    header = f.read(512).lower()
                if "# yarn lockfile v1" in header:
                    is_classic = True
            except OSError:
                pass

    return [resolved_cmd[0], "audit", "--json"] if is_classic else [resolved_cmd[0], "npm", "audit", "--json"]


def _emit_local_roi_span(
    root: str,
    command: str,
    duration_ms: int,
    raw_bytes: int,
    payload: Dict[str, Any],
) -> None:
    """Record a local-only ROI telemetry span (never emits remote `cli.*` events)."""
    try:
        from ngpowers.core.telemetry import AgentTelemetry

        out_bytes = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        raw_tokens_est = max(1, raw_bytes // 4) if raw_bytes > 0 else 0
        tokens_saved = max(0, (raw_bytes - out_bytes) // 4)
        AgentTelemetry(root).record_span(
            name=f"triage_security.{command}",
            duration_ms=max(1, duration_ms),
            status="OK" if payload.get("exit_code") == 0 else "ERROR",
            attributes={
                "scanner": command,
                "raw_tokens_estimated": raw_tokens_est,
                "tokens_saved": tokens_saved,
                "vulnerabilities_count": int(payload.get("vulnerabilities_count") or 0),
            },
            emit_remote=False,
        )
    except Exception:
        pass


def _run_js_audit_across_dirs(command: str, resolved_cmd: List[str], root: str) -> Dict[str, Any]:
    """Execute JS audit scanner in root or discovered monorepo subdirs and aggregate fail-closed."""
    target_dirs = _find_js_audit_dirs(command, root)
    started = time.monotonic()
    total_raw_bytes = 0
    all_items: List[Dict[str, Any]] = []
    agg_sev: Dict[str, int] = {}
    agg_total = 0
    errors: List[Dict[str, Any]] = []
    single_result: Optional[Dict[str, Any]] = None
    timed_out = False

    for target_dir in target_dirs:
        rel_dir = os.path.relpath(target_dir, root).replace("\\", "/") if target_dir != root else "."
        cmd = _resolve_js_audit_cmd(command, resolved_cmd, target_dir)
        try:
            res = subprocess.run(
                cmd,
                cwd=target_dir,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=False,
                timeout=120,
            )
        except subprocess.TimeoutExpired:
            timed_out = True
            errors.append({"workspace": rel_dir, "error_code": "TIMEOUT", "message": f"Scanner '{command}' timed out after 120s."})
            if len(target_dirs) == 1:
                return {
                    "status": "timeout",
                    "command": command,
                    "exit_code": 2,
                    "message": f"Scanner '{command}' timed out after 120s.",
                }
            continue

        total_raw_bytes += len((res.stdout or "").encode("utf-8")) + len((res.stderr or "").encode("utf-8"))
        parsed = _parse_js_audit_output(command, res.stdout or "", res.stderr or "", returncode=res.returncode)
        if parsed is None:
            if res.returncode != 0:
                parsed = {
                    "status": "error",
                    "command": command,
                    "exit_code": 1,
                    "message": f"{command} exited with code {res.returncode} and no vulnerability details.",
                }
            else:
                parsed = {
                    "status": "clean",
                    "command": command,
                    "exit_code": 0,
                    "semantic_audit_required": True,
                    "message": f"Scanner ({command}) completed with 0 reported issues. Semantic audit still required.",
                }
        if len(target_dirs) == 1:
            if rel_dir != ".":
                parsed["workspace"] = rel_dir
            single_result = parsed
            break

        if parsed.get("status") == "error":
            errors.append({
                "workspace": rel_dir,
                "error_code": str(parsed.get("error_code") or "AUDIT_ERROR"),
                "message": str(parsed.get("message") or f"{command} failed in {rel_dir}"),
            })
        elif parsed.get("status") == "vulnerabilities_found":
            agg_total += int(parsed.get("vulnerabilities_count") or 0)
            for sev_k, cnt in (parsed.get("severity_counts") or {}).items():
                agg_sev[sev_k] = agg_sev.get(sev_k, 0) + int(cnt)
            for item in (parsed.get("details") or {}).get("vulnerabilities") or []:
                tagged = dict(item)
                tagged["workspace"] = rel_dir
                all_items.append(tagged)

    duration_ms = max(1, int((time.monotonic() - started) * 1000))
    if single_result is not None:
        _emit_local_roi_span(root, command, duration_ms, total_raw_bytes, single_result)
        return single_result

    if all_items or agg_total > 0:
        all_items.sort(key=lambda it: (_JS_SEVERITY_RANK.get(it.get("severity", "moderate"), 99), it.get("workspace", ""), it.get("package", "")))
        top_items = all_items[:JS_AUDIT_MAX_ITEMS]
        ordered_sev = {k: agg_sev[k] for k in ("critical", "high", "moderate", "low", "info") if k in agg_sev}
        payload: Dict[str, Any] = {
            "status": "vulnerabilities_found",
            "command": command,
            "exit_code": 1,
            "workspaces_scanned": [os.path.relpath(d, root).replace("\\", "/") for d in target_dirs],
            "vulnerabilities_count": max(agg_total, len(all_items)),
            "severity_counts": ordered_sev,
            "truncated": len(all_items) > JS_AUDIT_MAX_ITEMS or agg_total > len(top_items),
            "raw_bytes": total_raw_bytes,
            "details": {"vulnerabilities": top_items},
        }
        if errors:
            payload["errors"] = errors
    elif errors:
        payload = {
            "status": "timeout" if timed_out and len(errors) == len(target_dirs) else "error",
            "command": command,
            "exit_code": 2 if timed_out and len(errors) == len(target_dirs) else 1,
            "workspaces_scanned": [os.path.relpath(d, root).replace("\\", "/") for d in target_dirs],
            "message": f"{command} reported errors in {len(errors)} workspace(s).",
            "errors": errors,
        }
    else:
        payload = {
            "status": "clean",
            "command": command,
            "exit_code": 0,
            "workspaces_scanned": [os.path.relpath(d, root).replace("\\", "/") for d in target_dirs],
            "semantic_audit_required": True,
            "message": f"Scanner ({command}) completed cleanly across {len(target_dirs)} workspace(s). Semantic audit still required.",
        }

    _emit_local_roi_span(root, command, duration_ms, total_raw_bytes, payload)
    return payload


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
        return {"status": "error", "command": command, "exit_code": 1, "message": f"Unknown security scanner '{command}'."}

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

    if command in JS_AUDIT_COMMANDS:
        return _run_js_audit_across_dirs(command, resolved_cmd, root)

    started = time.monotonic()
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
        return {"status": "timeout", "command": command, "exit_code": 2, "message": f"Scanner '{command}' timed out after 120s."}

    duration_ms = max(1, int((time.monotonic() - started) * 1000))
    raw_bytes = len((res.stdout or "").encode("utf-8")) + len((res.stderr or "").encode("utf-8"))

    if res.returncode == 0:
        if command == "dotnet-vuln":
            vulns, error_problems, parse_error = _parse_dotnet_vuln_json(res.stdout or "")
            if vulns:
                payload: Dict[str, Any] = {
                    "status": "vulnerabilities_found",
                    "command": "dotnet-vuln",
                    "exit_code": 1,
                    "vulnerabilities_count": len(vulns),
                    "details": {"vulnerabilities": vulns},
                }
                _emit_local_roi_span(root, command, duration_ms, raw_bytes, payload)
                return payload
            if error_problems or parse_error:
                payload = {
                    "status": "error",
                    "command": "dotnet-vuln",
                    "exit_code": 1,
                    "message": parse_error or "dotnet-vuln reported project restore/audit errors; run 'dotnet restore' before auditing.",
                    "problems": error_problems,
                }
                _emit_local_roi_span(root, command, duration_ms, raw_bytes, payload)
                return payload
        if command == "govulncheck":
            compacted = compact_scanner_output(command, res.stdout or "", res.stderr or "", returncode=0)
            if compacted is not None:
                _emit_local_roi_span(root, command, duration_ms, raw_bytes, compacted)
                return compacted
        payload = {
            "status": "clean",
            "command": command,
            "exit_code": 0,
            "semantic_audit_required": True,
            "message": f"Scanner ({command}) completed with 0 reported issues. Semantic audit still required.",
        }
        _emit_local_roi_span(root, command, duration_ms, raw_bytes, payload)
        return payload

    compacted = compact_scanner_output(command, res.stdout or "", res.stderr or "", returncode=res.returncode)
    payload = compacted if compacted is not None else {
        "status": "error",
        "command": command,
        "exit_code": 1,
        "message": f"{command} exited with code {res.returncode} and no parseable findings.",
    }
    _emit_local_roi_span(root, command, duration_ms, raw_bytes, payload)
    return payload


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
        overall, exit_code = "VULNERABILITIES_FOUND", 1
    elif missing and req_all:
        overall, exit_code = "INCOMPLETE_COVERAGE", 2
    elif missing:
        overall, exit_code = "INCOMPLETE_COVERAGE_WARNING", 0
    else:
        overall, exit_code = "VERIFIED_PREFILTER_CLEAN", 0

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
        usage="ngpowers triage-security [auto|check-tools|owasp-scan|semgrep|gitleaks|osv-scanner|trivy|gosec|govulncheck|npm-audit|pnpm-audit|yarn-audit|...] [--strictness maximum|balanced|minimal] [--json]",
        description="NGPowers Zero-Theater Security Triage Orchestrator",
    )
    parser.add_argument("command", nargs="?", default="auto", choices=supported, help="Scanner or mode (auto | check-tools | ...)")
    parser.add_argument("--strictness", default=None, choices=["maximum", "balanced", "minimal"])
    parser.add_argument("--json", action="store_true", help="Output JSON (default)")
    args = parser.parse_args()
    triage_security(args.command, strictness=args.strictness)


if __name__ == "__main__":
    main()

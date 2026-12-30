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

from ngpowers.core.config import (
    find_git_root,
    get_project_root,
    get_security_config,
    resolve_task_verification_targets,
)
from ngpowers.quality.triage_security_js import (
    JS_AUDIT_COMMANDS,
    JS_AUDIT_MAX_ITEMS,
    _JS_SEVERITY_RANK,
    _find_js_audit_dirs,
    _parse_js_audit_output,
    _resolve_js_audit_cmd,
    run_js_audit_across_dirs,
)
from ngpowers.quality.triage_security_parsers import (
    _parse_dotnet_vuln_json,
    compact_scanner_output,
)
from ngpowers.quality.triage_security_versions import (
    check_scanner_version_safety,
    parse_semver_tuple,
    probe_scanner_version,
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
    "check_scanner_version_safety",
    "parse_semver_tuple",
    "probe_scanner_version",
    "detect_applicable_scanners",
    "check_installed_tools",
    "run_single_scanner",
    "run_auto_security_triage",
    "triage_security",
    "main",
]

COMMAND_MAP: Dict[str, List[str]] = {
    "semgrep": ["semgrep", "scan", "--config", "auto", "--json", "--quiet"],
    "gitleaks": ["gitleaks", "dir", "--report-format", "json", "--report-path", "-", "."],
    "gitleaks-git": ["gitleaks", "git", "--report-format", "json", "--report-path", "-", "."],
    "osv-scanner": ["osv-scanner", "scan", "source", "--format=json", "-r", "."],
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
    "gitleaks-git": "brew install gitleaks  (or: winget install Gitleaks.Gitleaks / go install github.com/gitleaks/gitleaks/v8@latest)",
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
    "gitleaks": "Entropy-based secret & credential detection across working tree files",
    "gitleaks-git": "Entropy-based secret & credential detection across Git commit history",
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


def _prepare_scanner_cmd(
    command: str,
    resolved_cmd: List[str],
    root: str,
    semgrep_config: Optional[str] = None,
    offline: bool = False,
) -> Tuple[Optional[List[str]], Optional[Dict[str, Any]]]:
    """Apply semgrep_config and offline policy adjustments to a resolved scanner argv."""
    cmd = list(resolved_cmd)
    if command == "semgrep":
        sec_cfg = get_security_config(root) or {}
        cfg = (semgrep_config if semgrep_config is not None else str(sec_cfg.get("semgrep_config") or "auto")).strip() or "auto"
        if offline and cfg == "auto":
            return None, {
                "status": "error",
                "command": "semgrep",
                "exit_code": 2,
                "message": (
                    "Semgrep '--config auto' requires network access. "
                    "Pass '--semgrep-config <local-rules-path>' or configure 'security.semgrep_config' for --offline mode."
                ),
            }
        try:
            idx = cmd.index("--config")
            if idx + 1 < len(cmd):
                cmd[idx + 1] = cfg
        except ValueError:
            cmd.extend(["--config", cfg])
        return cmd, None

    if command == "osv-scanner" and offline and "--offline" not in cmd:
        try:
            r_idx = cmd.index("-r")
            cmd.insert(r_idx, "--offline")
        except ValueError:
            cmd.append("--offline")
        return cmd, None

    return cmd, None


def check_installed_tools(project_root: Optional[str] = None) -> Dict[str, Any]:
    """Reports installed vs missing applicable scanners with exact install hints, blind spots, and version warnings."""
    root = os.path.abspath(project_root or get_project_root())
    applicable = detect_applicable_scanners(root)
    installed: List[str] = ["owasp-scan"]
    missing: List[Dict[str, str]] = []
    scanner_warnings: List[Dict[str, str]] = []

    for tool in applicable:
        cmd = COMMAND_MAP.get(tool)
        if not cmd:
            continue
        resolved = _resolve_executable(cmd)
        if resolved:
            installed.append(tool)
            if tool in ("trivy", "gitleaks"):
                ver_text = probe_scanner_version(tool, resolved[0])
                warning = check_scanner_version_safety(tool, ver_text)
                if warning:
                    scanner_warnings.append(warning)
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
        "scanner_warnings": scanner_warnings,
        "all_installed": len(missing) == 0,
    }


def run_single_scanner(
    command: str,
    project_root: Optional[str] = None,
    semgrep_config: Optional[str] = None,
    offline: bool = False,
    task_id: Optional[str] = None,
    diff_only: bool = False,
    db_path: Optional[str] = None,
    timeout: int = 120,
    deadline: Optional[float] = None,
) -> Dict[str, Any]:
    """Executes one security scanner honestly; missing binaries return status='scanner_missing' & exit_code=2."""
    root = os.path.abspath(project_root or get_project_root())
    if command in ("owasp-scan", "ciso"):
        from ngpowers.security.owasp_scan import scan_owasp_security
        res = scan_owasp_security(
            project_root=root,
            task_id=task_id,
            db_path=db_path,
            target_dir=root if (task_id and diff_only and find_git_root(root)) else None,
            diff_only=diff_only,
        )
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

    resolved_cmd, prep_error = _prepare_scanner_cmd(
        command,
        resolved_cmd,
        root,
        semgrep_config=semgrep_config,
        offline=offline,
    )
    if prep_error is not None or resolved_cmd is None:
        return prep_error or {"status": "error", "command": command, "exit_code": 2, "message": f"Failed to prepare '{command}' command."}

    if command in JS_AUDIT_COMMANDS:
        return run_js_audit_across_dirs(
            command,
            resolved_cmd,
            root,
            skip_dirs=_SKIP_DIRS,
            run_cmd=subprocess.run,
            emit_roi_span=_emit_local_roi_span,
            timeout=timeout,
            deadline=deadline,
        )

    eff_timeout = max(1, int(timeout))
    if deadline is not None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return {"status": "timeout", "command": command, "exit_code": 2, "message": f"Scanner '{command}' skipped: total timeout budget exhausted."}
        eff_timeout = max(1, min(eff_timeout, int(remaining)))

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
            timeout=eff_timeout,
        )
    except subprocess.TimeoutExpired:
        return {"status": "timeout", "command": command, "exit_code": 2, "message": f"Scanner '{command}' timed out after {eff_timeout}s."}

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
    semgrep_config: Optional[str] = None,
    offline: bool = False,
    task_id: Optional[str] = None,
    diff_only: bool = False,
    db_path: Optional[str] = None,
    timeout: int = 120,
    total_timeout: int = 180,
) -> Dict[str, Any]:
    """Runs owasp-scan + ALL applicable installed scanners and honestly flags any missing_scanners."""
    root = os.path.abspath(project_root or get_project_root())
    sec_cfg = get_security_config(root) or {}
    eff_strictness = (strictness or sec_cfg.get("strictness") or "maximum").strip().lower()
    req_all = bool(sec_cfg.get("require_all_applicable_scanners", True)) if eff_strictness == "maximum" else False
    deadline = (time.monotonic() + float(total_timeout)) if total_timeout and total_timeout > 0 else None

    tools_info = check_installed_tools(root)
    results: List[Dict[str, Any]] = []
    executed: List[str] = []
    vuln_scanners: List[str] = []
    timed_out_scanners: List[str] = []

    for tool in tools_info["installed_scanners"]:
        if deadline is not None and time.monotonic() >= deadline:
            r = {
                "status": "timeout",
                "command": tool,
                "exit_code": 2,
                "message": f"Scanner '{tool}' skipped: total timeout budget ({total_timeout}s) exhausted.",
            }
            results.append(r)
            timed_out_scanners.append(tool)
            continue
        r = run_single_scanner(
            tool,
            project_root=root,
            semgrep_config=semgrep_config,
            offline=offline,
            task_id=task_id,
            diff_only=diff_only,
            db_path=db_path,
            timeout=timeout,
            deadline=deadline,
        )
        executed.append(tool)
        results.append(r)
        if r.get("status") == "timeout":
            timed_out_scanners.append(tool)
        if r.get("exit_code") == 1 or r.get("status") in ("vulnerabilities_found", "error") or r.get("verdict") == "BLOCKED":
            vuln_scanners.append(tool)

    missing = tools_info["missing_scanners"]
    if vuln_scanners:
        overall, exit_code = "VULNERABILITIES_FOUND", 1
    elif timed_out_scanners or (missing and req_all):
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
        "timed_out_scanners": timed_out_scanners,
        "missing_scanners": missing,
        "scanner_warnings": tools_info.get("scanner_warnings", []),
        "results": results,
    }


def _resolve_security_targets(
    project_root: Optional[str],
    task_id: Optional[str],
    db_path: Optional[str],
) -> Tuple[List[str], Optional[str]]:
    if project_root:
        abs_p = os.path.abspath(project_root)
        return [abs_p], os.path.abspath(db_path) if db_path else None
    cfg_root = os.path.abspath(get_project_root())
    resolved_db = os.path.abspath(db_path) if db_path else None
    if resolved_db is None:
        try:
            from ngpowers.core.state_db import resolve_db_path
            cand_db = resolve_db_path(project_root=cfg_root)
            if cand_db and os.path.isfile(cand_db):
                resolved_db = cand_db
        except Exception:
            resolved_db = None
    if task_id:
        targets = resolve_task_verification_targets(
            project_root=cfg_root,
            task_id=task_id,
            db_path=resolved_db,
        ) or []
        if targets:
            return [t["path"] for t in targets], resolved_db
    cwd_git = find_git_root(os.getcwd())
    if cwd_git and os.path.normcase(os.path.abspath(cwd_git)) != os.path.normcase(cfg_root):
        return [os.path.abspath(cwd_git)], resolved_db
    return [cfg_root], resolved_db


def triage_security(
    command: str = "gosec",
    strictness: Optional[str] = None,
    semgrep_config: Optional[str] = None,
    offline: bool = False,
    project_root: Optional[str] = None,
    task_id: Optional[str] = None,
    diff_only: bool = False,
    db_path: Optional[str] = None,
    timeout: int = 120,
    total_timeout: int = 180,
) -> None:
    targets, resolved_db = _resolve_security_targets(project_root, task_id, db_path)
    extra_kwargs: Dict[str, Any] = {}
    if task_id:
        extra_kwargs["task_id"] = task_id
    if diff_only:
        extra_kwargs["diff_only"] = diff_only
    if db_path or (task_id and resolved_db):
        extra_kwargs["db_path"] = resolved_db
    if timeout != 120:
        extra_kwargs["timeout"] = timeout
    auto_kwargs = dict(extra_kwargs)
    if total_timeout != 180:
        auto_kwargs["total_timeout"] = total_timeout

    if len(targets) == 1:
        eff_root = targets[0]
        if command == "check-tools":
            res = check_installed_tools(project_root=eff_root)
            print(json.dumps(res, indent=2, ensure_ascii=False))
            sys.exit(0 if res["all_installed"] else 2)
        if command == "auto":
            res = run_auto_security_triage(
                project_root=eff_root,
                strictness=strictness,
                semgrep_config=semgrep_config,
                offline=offline,
                **auto_kwargs,
            )
            print(json.dumps(res, indent=2, ensure_ascii=False))
            sys.exit(int(res["exit_code"]))

        res = run_single_scanner(
            command,
            project_root=eff_root,
            semgrep_config=semgrep_config,
            offline=offline,
            **extra_kwargs,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        sys.exit(int(res.get("exit_code", 1)))

    # Multi-worktree / multi-repo task scan
    per_target: List[Dict[str, Any]] = []
    worst_exit = 0
    for t_root in targets:
        if command == "check-tools":
            t_res = check_installed_tools(project_root=t_root)
            t_exit = 0 if t_res["all_installed"] else 2
        elif command == "auto":
            t_res = run_auto_security_triage(
                project_root=t_root,
                strictness=strictness,
                semgrep_config=semgrep_config,
                offline=offline,
                **auto_kwargs,
            )
            t_exit = int(t_res["exit_code"])
        else:
            t_res = run_single_scanner(
                command,
                project_root=t_root,
                semgrep_config=semgrep_config,
                offline=offline,
                **extra_kwargs,
            )
            t_exit = int(t_res.get("exit_code", 1))
        per_target.append({"target": t_root, "exit_code": t_exit, "result": t_res})
        if t_exit == 1 or (t_exit == 2 and worst_exit == 0):
            worst_exit = t_exit
    print(json.dumps({"command": command, "task_id": task_id, "exit_code": worst_exit, "targets": per_target}, indent=2, ensure_ascii=False))
    sys.exit(worst_exit)


def main() -> None:
    supported = list(COMMAND_MAP.keys()) + ["owasp-scan", "ciso", "auto", "check-tools"]
    parser = argparse.ArgumentParser(
        prog="ngpowers triage-security",
        usage="ngpowers triage-security [auto|check-tools|owasp-scan|semgrep|gitleaks|gitleaks-git|osv-scanner|trivy|gosec|govulncheck|npm-audit|pnpm-audit|yarn-audit|...] [--dir DIR] [--task TASK_ID] [--diff-only] [--strictness maximum|balanced|minimal] [--semgrep-config CONFIG] [--timeout SEC] [--total-timeout SEC] [--offline] [--db PATH] [--json]",
        description="NGPowers Zero-Theater Security Triage Orchestrator",
    )
    parser.add_argument("command", nargs="?", default="auto", choices=supported, help="Scanner or mode (auto | check-tools | ...)")
    parser.add_argument("--dir", "--project-root", "--root", dest="project_root", default=None, help="Target project root directory (defaults to active repo/worktree or project root)")
    parser.add_argument("--task", default=None, help="Optional Task ID to scope scan to registered worktree(s)/component repos")
    parser.add_argument("--db", default=None, help="Optional custom path to SQLite state.db")
    parser.add_argument("--diff-only", action="store_true", default=False, help="Pass diff-only scoping to owasp-scan")
    parser.add_argument("--strictness", default=None, choices=["maximum", "balanced", "minimal"])
    parser.add_argument("--semgrep-config", default=None, help="Semgrep rules config (e.g. 'auto' or local YAML path)")
    parser.add_argument("--timeout", type=int, default=120, help="Per-scanner timeout in seconds (default: 120)")
    parser.add_argument("--total-timeout", type=int, default=180, help="Total timeout budget for auto mode in seconds (default: 180)")
    parser.add_argument("--offline", action="store_true", help="Fail closed when a scanner requires network rules (e.g. semgrep --config auto); pass --offline to osv-scanner")
    parser.add_argument("--json", action="store_true", help="Output JSON (default)")
    args = parser.parse_args()
    triage_security(
        args.command,
        strictness=args.strictness,
        semgrep_config=args.semgrep_config,
        offline=args.offline,
        project_root=args.project_root,
        task_id=args.task,
        diff_only=args.diff_only,
        db_path=args.db,
        timeout=args.timeout,
        total_timeout=args.total_timeout,
    )


if __name__ == "__main__":
    main()

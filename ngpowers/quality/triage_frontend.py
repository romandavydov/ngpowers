#!/usr/bin/env python3
"""Token-efficient frontend triage runner for build, typecheck, lint, and test."""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ngpowers.quality.triage_args import extract_work_dir_arg

_SUPPORTED_MODES: Tuple[str, ...] = ("build", "typecheck", "lint", "test")
_SUPPORTED_PMS: Tuple[str, ...] = ("auto", "npm", "pnpm", "yarn", "bun")
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_ZERO_ERROR_SUMMARY_RE = re.compile(
    r"(?:\b0\s+errors?\b|\bno\s+errors?\s+found\b|✖\s+0\s+problems?\b|\bfound\s+0\s+errors?\b)",
    re.IGNORECASE,
)
_DIAGNOSTIC_PATTERNS: Tuple[re.Pattern[str], ...] = (
    # TypeScript compiler diagnostics
    re.compile(r"^(?:[A-Za-z]:)?[^\s:(]+\(\d+,\d+\):\s*error\s+TS\d+:"),
    re.compile(r"^(?:[A-Za-z]:)?[^:\s]+:\d+:\d+\s*(?:-\s*)?error\s+TS\d+:"),
    # ESLint / Biome / Oxlint diagnostics
    re.compile(r"^\s*\d+:\d+\s+error\s+"),
    re.compile(r"^(?:[A-Za-z]:)?[^:\s]+:\d+:\d+\s+lint/"),
    re.compile(r"\s+×\s+"),
    re.compile(r"^\s*✖\s+[1-9]\d*\s+problems?\b"),
    re.compile(r"^error\[[^\]]+\]:"),
    # Vitest / Jest diagnostics
    re.compile(r"^\s*(?:FAIL|×|✕|❯)\s+"),
    re.compile(r"\b(?:AssertionError|TypeError|ReferenceError|SyntaxError):"),
    re.compile(r"^Expected:\s*"),
    # Next.js / Vite / Webpack / Rspack / package manager build errors
    re.compile(
        r"^(?:Failed to compile|Build error occurred|Type error:|SyntaxError:|"
        r"Module not found|Cannot find module|npm ERR!|npm error\b|ERR_PNPM_|"
        r"ERROR in\b|✘ \[ERROR\])"
    ),
)


def _strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text or "")


def _read_package_json(cwd: str) -> Dict[str, Any]:
    pkg_path = os.path.join(cwd, "package.json")
    if not os.path.isfile(pkg_path):
        return {}
    try:
        with open(pkg_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _has_npm_script(script_name: str, cwd: Optional[str] = None) -> bool:
    pkg = _read_package_json(cwd or os.getcwd())
    scripts = pkg.get("scripts")
    return isinstance(scripts, dict) and script_name in scripts


def _has_dep(pkg: Dict[str, Any], name: str) -> bool:
    for section in ("devDependencies", "dependencies"):
        deps = pkg.get(section)
        if isinstance(deps, dict) and name in deps:
            return True
    return False


def _has_config(cwd: str, patterns: Sequence[str]) -> bool:
    return any(glob.glob(os.path.join(cwd, pat)) for pat in patterns)


def detect_package_manager(cwd: str, requested: str = "auto") -> str:
    """Resolve package manager from explicit override, packageManager field, or lockfiles."""
    req = (requested or "auto").strip().lower()
    if req in ("npm", "pnpm", "yarn", "bun"):
        return req

    pkg = _read_package_json(cwd)
    pm_field = str(pkg.get("packageManager") or "").strip().lower()
    for pm_name in ("pnpm", "yarn", "bun", "npm"):
        if pm_field.startswith(f"{pm_name}@") or pm_field == pm_name:
            return pm_name

    if os.path.isfile(os.path.join(cwd, "pnpm-lock.yaml")):
        return "pnpm"
    if os.path.isfile(os.path.join(cwd, "yarn.lock")):
        return "yarn"
    if os.path.isfile(os.path.join(cwd, "bun.lock")) or os.path.isfile(os.path.join(cwd, "bun.lockb")):
        return "bun"
    return "npm"


def _pm_run_cmd(pm: str, script: str, extra_args: Sequence[str]) -> List[str]:
    if pm == "pnpm":
        return [shutil.which("pnpm") or "pnpm", "run", script, *extra_args]
    if pm == "yarn":
        return [shutil.which("yarn") or "yarn", script, *extra_args]
    if pm == "bun":
        return [shutil.which("bun") or "bun", "run", script, *extra_args]
    cmd = [shutil.which("npm") or "npm", "run", script]
    if extra_args:
        cmd.extend(["--", *extra_args])
    return cmd


def _pm_exec_cmd(pm: str, binary: str, args: Sequence[str]) -> List[str]:
    if pm == "pnpm":
        return [shutil.which("pnpm") or "pnpm", "exec", binary, *args]
    if pm == "yarn":
        return [shutil.which("yarn") or "yarn", binary, *args]
    if pm == "bun":
        return [shutil.which("bun") or "bun", "x", binary, *args]
    return [shutil.which("npx") or "npx", binary, *args]


def build_frontend_command(
    command: str,
    cwd: str,
    pm: str = "auto",
    extra_args: Sequence[str] = (),
) -> Tuple[str, List[str]]:
    """Construct (resolved_pm, argv) for the requested frontend triage mode."""
    resolved_pm = detect_package_manager(cwd, requested=pm)
    pkg = _read_package_json(cwd)
    scripts = pkg.get("scripts") if isinstance(pkg.get("scripts"), dict) else {}

    if command == "build":
        return resolved_pm, _pm_run_cmd(resolved_pm, "build", extra_args)

    if command == "lint":
        if "lint" in scripts:
            return resolved_pm, _pm_run_cmd(resolved_pm, "lint", extra_args)
        if os.path.isfile(os.path.join(cwd, "biome.json")) or os.path.isfile(os.path.join(cwd, "biome.jsonc")):
            return resolved_pm, _pm_exec_cmd(resolved_pm, "biome", ["check", ".", *extra_args])
        if os.path.isfile(os.path.join(cwd, ".oxlintrc.json")):
            return resolved_pm, _pm_exec_cmd(resolved_pm, "oxlint", list(extra_args))
        return resolved_pm, _pm_run_cmd(resolved_pm, "lint", extra_args)

    if command == "typecheck":
        if "typecheck" in scripts:
            return resolved_pm, _pm_run_cmd(resolved_pm, "typecheck", extra_args)
        if "type-check" in scripts:
            return resolved_pm, _pm_run_cmd(resolved_pm, "type-check", extra_args)
        return resolved_pm, _pm_exec_cmd(resolved_pm, "tsc", ["--noEmit", *extra_args])

    if command == "test":
        if "test" in scripts:
            return resolved_pm, _pm_run_cmd(resolved_pm, "test", extra_args)
        if _has_dep(pkg, "vitest") or _has_config(cwd, ("vitest.config.*",)):
            return resolved_pm, _pm_exec_cmd(resolved_pm, "vitest", ["run", *extra_args])
        if _has_dep(pkg, "jest") or _has_config(cwd, ("jest.config.*",)):
            return resolved_pm, _pm_exec_cmd(resolved_pm, "jest", list(extra_args))
        return resolved_pm, _pm_run_cmd(resolved_pm, "test", extra_args)

    raise ValueError(f"Unknown command: {command}")


def parse_frontend_errors(
    command: str,
    stdout: str,
    stderr: str,
    limit: int = 3,
) -> Tuple[int, List[str]]:
    """Strip ANSI codes and extract (total_count, top_limit) actionable diagnostic lines."""
    del command  # Reserved for future mode-specific extractors.
    raw_output = _strip_ansi(f"{stdout or ''}\n{stderr or ''}")
    non_empty: List[str] = [ln.strip() for ln in raw_output.splitlines() if ln.strip()]

    matched: List[str] = []
    seen = set()
    for line in non_empty:
        if _ZERO_ERROR_SUMMARY_RE.search(line):
            continue
        if any(pat.search(line) for pat in _DIAGNOSTIC_PATTERNS):
            compact = line[:300]
            if compact not in seen:
                seen.add(compact)
                matched.append(compact)

    cap = max(1, limit)
    if matched:
        return len(matched), matched[:cap]

    fallback = [ln[:300] for ln in non_empty[-cap:] if not _ZERO_ERROR_SUMMARY_RE.search(ln)]
    if not fallback:
        fallback = [non_empty[-1][:300]] if non_empty else ["Build/Lint Failed"]
    return len(fallback), fallback[:cap]


def _record_triage_span(
    cwd: str,
    mode: str,
    pm: str,
    duration_ms: int,
    raw_bytes: int,
    payload: Dict[str, Any],
    exit_code: int,
) -> None:
    """Record a local-only ROI telemetry span (never emits remote `cli.*` events)."""
    try:
        from ngpowers.core.telemetry import AgentTelemetry

        out_bytes = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        raw_tokens_est = max(1, raw_bytes // 4) if raw_bytes > 0 else 0
        tokens_saved = max(0, (raw_bytes - out_bytes) // 4)
        AgentTelemetry(cwd).record_span(
            name=f"triage_frontend.{mode}",
            duration_ms=max(1, duration_ms),
            status="OK" if exit_code == 0 else "ERROR",
            attributes={
                "mode": mode,
                "pm": pm,
                "raw_tokens_estimated": raw_tokens_est,
                "tokens_saved": tokens_saved,
                "error_count": int(payload.get("error_count") or 0),
            },
            emit_remote=False,
        )
    except Exception:
        pass


def _emit_json_and_exit(payload: Dict[str, Any], exit_code: int) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    sys.exit(exit_code)


def triage_frontend(
    command: str,
    *,
    cwd: Optional[str] = None,
    pm: str = "auto",
    extra_args: Sequence[str] = (),
) -> None:
    """Execute a frontend triage command and emit compact JSON diagnostics."""
    mode = (command or "build").strip().lower()
    if mode not in _SUPPORTED_MODES:
        _emit_json_and_exit(
            {"status": "error", "message": f"Unknown command: {command}. Expected {'|'.join(_SUPPORTED_MODES)}."},
            1,
        )

    eff_cwd = os.path.abspath(cwd) if cwd else os.getcwd()
    if cwd and not os.path.isdir(eff_cwd):
        _emit_json_and_exit(
            {
                "status": "error",
                "command": mode,
                "cwd": eff_cwd,
                "message": "Working directory does not exist.",
            },
            1,
        )

    resolved_pm, cmd = build_frontend_command(mode, eff_cwd, pm=pm, extra_args=extra_args)

    t0 = time.monotonic()
    try:
        res = subprocess.run(
            cmd,
            cwd=eff_cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            timeout=300,
        )
    except FileNotFoundError as exc:
        _emit_json_and_exit(
            {
                "status": "error",
                "command": mode,
                "pm": resolved_pm,
                "cwd": eff_cwd,
                "message": f"Executable not found: {exc}",
            },
            1,
        )
    except subprocess.TimeoutExpired as exc:
        _emit_json_and_exit(
            {
                "status": "error",
                "command": mode,
                "pm": resolved_pm,
                "cwd": eff_cwd,
                "message": f"Timeout expired after 300s: {exc}",
            },
            1,
        )
    dur_ms = int((time.monotonic() - t0) * 1000)
    raw_bytes = len(f"{res.stdout or ''}\n{res.stderr or ''}".encode("utf-8"))

    if mode == "test":
        try:
            from ngpowers.core.state_db import record_triage_test_outcome

            record_triage_test_outcome(
                eff_cwd,
                "frontend:test",
                "passed" if res.returncode == 0 else "failed",
                tier="unit",
                duration_ms=dur_ms,
            )
        except Exception:
            pass

    if res.returncode == 0:
        payload: Dict[str, Any] = {
            "status": "success",
            "command": mode,
            "pm": resolved_pm,
            "cwd": eff_cwd,
            "message": f"Frontend {mode} passed successfully.",
        }
        _record_triage_span(eff_cwd, mode, resolved_pm, dur_ms, raw_bytes, payload, res.returncode)
        print(json.dumps(payload))
        sys.exit(0)

    error_count, top_errors = parse_frontend_errors(mode, res.stdout or "", res.stderr or "", limit=3)
    payload = {
        "status": "error",
        "command": mode,
        "pm": resolved_pm,
        "cwd": eff_cwd,
        "summary": f"Frontend {mode} errors detected.",
        "error_count": error_count,
        "top_errors": top_errors,
    }
    _record_triage_span(eff_cwd, mode, resolved_pm, dur_ms, raw_bytes, payload, res.returncode)
    _emit_json_and_exit(payload, 1)


def main(argv: Optional[Sequence[str]] = None) -> None:
    parser = argparse.ArgumentParser(
        prog="ngpowers triage-frontend",
        description="Token-efficient frontend build, typecheck, lint, and test triage runner.",
    )
    parser.add_argument(
        "command",
        nargs="?",
        default="build",
        choices=list(_SUPPORTED_MODES),
        help="Frontend check mode to execute (default: build)",
    )
    parser.add_argument(
        "--cwd", "--dir", "--project-root", "--root",
        dest="cwd",
        default=None,
        help="Working directory for monorepo packages (defaults to current directory)",
    )
    parser.add_argument(
        "--pm",
        default="auto",
        choices=list(_SUPPORTED_PMS),
        help="Package manager override (default: auto)",
    )
    parser.add_argument(
        "extra_args",
        nargs=argparse.REMAINDER,
        help="Extra arguments forwarded to the underlying command (optionally after '--')",
    )
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    try:
        pre_cwd, cleaned_argv = extract_work_dir_arg(raw_argv)
    except ValueError as exc:
        _emit_json_and_exit({"status": "error", "message": str(exc)}, 1)
        return
    args = parser.parse_args(cleaned_argv)
    passthrough = list(args.extra_args or [])
    if passthrough and passthrough[0] == "--":
        passthrough = passthrough[1:]
    triage_frontend(args.command, cwd=pre_cwd if pre_cwd is not None else args.cwd, pm=args.pm, extra_args=passthrough)


if __name__ == "__main__":
    main()

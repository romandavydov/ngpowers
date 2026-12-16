#!/usr/bin/env python3
"""
triage_csharp.py - Token-Efficient C# / .NET / Roslyn Triage Wrapper for NGPowers.
Supports both standard .NET SDK (`dotnet build` / `dotnet test`) and SDK-less Windows hosts
with Visual Studio BuildTools (`csc.exe` / `MSBuild.exe` / project `build-and-deploy.ps1`).
Strips verbose MSBuild progress and returns compact JSON with the top-3 actionable errors.
"""

import os
import re
import sys
import time
import json
import shutil
import subprocess
from typing import Any, Dict, List, Optional, Tuple

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def _bootstrap_ngpowers():
    for start in (
        os.environ.get("FRAMEWORK_ROOT", ""),
        os.path.realpath(__file__),
        os.path.abspath(__file__),
        os.getcwd(),
    ):
        if not start:
            continue
        curr = start if os.path.isdir(start) else os.path.dirname(start)
        while curr != os.path.dirname(curr):
            for sub in (
                "scripts",
                os.path.join(".ngpowers", "scripts"),
                os.path.join(".agents", "scripts"),
            ):
                cand = os.path.join(curr, sub)
                if os.path.isfile(os.path.join(cand, "load_config.py")):
                    if cand not in sys.path:
                        sys.path.insert(0, cand)
                    from load_config import bootstrap_framework_paths

                    return bootstrap_framework_paths()
            curr = os.path.dirname(curr)
    return None


_bootstrap_ngpowers()


ROSLYN_DIAG_RE = re.compile(
    r"^(?P<file>.+?)\((?P<line>\d+)(?:,(?P<col>\d+))?\)\s*:\s*"
    r"(?P<sev>error|warning)\s+(?P<code>[A-Z]{2,6}\d+)\s*:\s*(?P<msg>.+?)(?:\s*\[[^\]]+\])?$"
)
TOOL_DIAG_RE = re.compile(
    r"^(?P<tool>CSC|MSBUILD|NETSDK\w*|NU\d+)\s*:\s*"
    r"(?P<sev>error|warning)\s+(?P<code>[A-Z]{2,6}\d+)?\s*:\s*(?P<msg>.+?)(?:\s*\[[^\]]+\])?$",
    re.IGNORECASE,
)
XUNIT_FAIL_RE = re.compile(r"^\s*Failed\s+(?P<test>[A-Za-z0-9_.<>]+)(?:\s+\[.*?\])?$")
STACK_LOC_RE = re.compile(r"\bin\s+(?P<file>(?:[A-Za-z]:)?[^\r\n:]+\.cs):line\s+(?P<line>\d+)")


def run_command(cmd: List[str], cwd: Optional[str] = None, timeout: int = 300) -> Tuple[int, str, str]:
    try:
        env = os.environ.copy()
        env["DOTNET_CLI_UI_LANGUAGE"] = "en"
        env["DOTNET_NOLOGO"] = "1"
        res = subprocess.run(
            cmd,
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            shell=False,
        )
        return res.returncode, res.stdout or "", res.stderr or ""
    except FileNotFoundError:
        return -2, "", f"Binary not found: {cmd[0]}"
    except subprocess.TimeoutExpired as exc:
        return -1, "", f"Timeout expired after {timeout}s: {exc}"
    except Exception as exc:
        return -1, "", f"Execution error: {exc}"


def has_dotnet_sdk() -> bool:
    dotnet_bin = shutil.which("dotnet")
    if not dotnet_bin:
        return False
    code, out, _ = run_command([dotnet_bin, "--list-sdks"], timeout=10)
    return code == 0 and bool(out.strip())


def find_msbuild_exe() -> Optional[str]:
    on_path = shutil.which("MSBuild") or shutil.which("msbuild")
    if on_path:
        return on_path
    if sys.platform != "win32":
        return None

    prog_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    prog = os.environ.get("ProgramFiles", r"C:\Program Files")
    candidates = [
        os.path.join(prog, "Microsoft Visual Studio", "2022", ed, "MSBuild", "Current", "Bin", "MSBuild.exe")
        for ed in ("BuildTools", "Community", "Professional", "Enterprise")
    ] + [
        os.path.join(prog_x86, "Microsoft Visual Studio", "2022", ed, "MSBuild", "Current", "Bin", "MSBuild.exe")
        for ed in ("BuildTools", "Community", "Professional", "Enterprise")
    ]
    for cand in candidates:
        if os.path.isfile(cand):
            return cand
    return None


def find_project_build_script(search_root: str, extra_args: List[str]) -> Optional[str]:
    """Finds a custom PowerShell build script (build.ps1 or build-*.ps1) when .NET SDK is absent."""
    script_names = ("build.ps1", "build-and-test.ps1", "build-and-deploy.ps1")
    candidate_dirs = [search_root]
    for arg in extra_args:
        if not arg.startswith("-"):
            cand_p = arg if os.path.isabs(arg) else os.path.join(search_root, arg)
            if os.path.isfile(cand_p):
                if cand_p.lower().endswith(".ps1"):
                    return cand_p
                candidate_dirs.insert(0, os.path.dirname(cand_p))
            elif os.path.isdir(cand_p):
                candidate_dirs.insert(0, cand_p)

    for sub in sorted(os.listdir(search_root)) if os.path.isdir(search_root) else []:
        sub_dir = os.path.join(search_root, sub)
        if os.path.isdir(sub_dir) and sub_dir not in candidate_dirs and not sub.startswith("."):
            if any(os.path.isfile(os.path.join(sub_dir, sn)) for sn in script_names) or sub in ("csharp", "dotnet"):
                candidate_dirs.append(sub_dir)

    for d in candidate_dirs:
        for sn in script_names:
            script_path = os.path.join(d, sn)
            if os.path.isfile(script_path):
                return script_path
    return None


def resolve_execution_plan(
    mode: str,
    extra_args: List[str],
    cwd: Optional[str] = None,
) -> Optional[Tuple[List[str], str]]:
    """Determines the optimal C# build/lint/test command for the current host."""
    work_dir = os.path.abspath(cwd or os.getcwd())
    with_cov = os.environ.get("NGPOWERS_WITH_COVERAGE") == "1"
    cleaned: List[str] = []
    for a in extra_args:
        if a == "--":
            continue
        if a == "--with-coverage":
            with_cov = True
            continue
        cleaned.append(a)

    if has_dotnet_sdk():
        dotnet = shutil.which("dotnet") or "dotnet"
        if mode in ("check", "build"):
            return ([dotnet, "build", "-nologo", "-consoleloggerparameters:ErrorsOnly"] + cleaned, "dotnet-sdk")
        if mode == "lint":
            return (
                [dotnet, "build", "-nologo", "-warnaserror", "-consoleloggerparameters:ErrorsOnly"] + cleaned,
                "dotnet-sdk",
            )
        if mode == "test":
            cov_flags: List[str] = []
            if with_cov:
                cov_dir = os.path.join(work_dir, ".ngpowers", "cache", "coverage")
                os.makedirs(cov_dir, exist_ok=True)
                cov_flags = ["--collect:XPlat Code Coverage", "--results-directory", cov_dir]
            return ([dotnet, "test", "-nologo", "--verbosity", "quiet"] + cov_flags + cleaned, "dotnet-sdk")

    # Fallback 1: Project-native standalone Roslyn script (e.g. build-and-deploy.ps1)
    ps_script = find_project_build_script(work_dir, cleaned)
    pwsh = shutil.which("powershell") or shutil.which("pwsh")
    if ps_script and pwsh:
        base_ps = [pwsh, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps_script, "-SkipDeploy"]
        if mode in ("check", "build", "lint"):
            return (base_ps + ["-SkipVerify"], "roslyn-script")
        if mode == "test":
            return (base_ps, "roslyn-script")

    # Fallback 2: Visual Studio MSBuild.exe
    msbuild = find_msbuild_exe()
    if msbuild and mode in ("check", "build", "lint"):
        msb_args = [msbuild, "/nologo", "/clp:ErrorsOnly"]
        if mode == "lint":
            msb_args.append("/p:TreatWarningsAsErrors=true")
        target_files = [a for a in cleaned if a.endswith((".csproj", ".sln", ".slnx"))]
        return (msb_args + target_files, "msbuild")

    return None


def parse_csharp_diagnostics(stdout: str, stderr: str, include_warnings: bool = False) -> List[Dict[str, Any]]:
    """Parses Roslyn / csc.exe / MSBuild compiler and analyzer diagnostics."""
    errors: List[Dict[str, Any]] = []
    seen = set()
    combined = (stdout or "") + "\n" + (stderr or "")

    for raw_line in combined.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        m_diag = ROSLYN_DIAG_RE.match(line)
        if m_diag:
            sev = m_diag.group("sev").lower()
            if sev != "error" and not include_warnings:
                continue
            file_path = m_diag.group("file").strip().replace("\\", "/")
            line_num = int(m_diag.group("line") or 0)
            code = m_diag.group("code").strip()
            msg = m_diag.group("msg").strip()
            full_msg = f"[{code}] {msg}"
            dedup = (file_path, line_num, code, msg)
            if dedup not in seen:
                seen.add(dedup)
                errors.append({"file": file_path, "line": line_num, "code": code, "message": full_msg})
            continue

        m_tool = TOOL_DIAG_RE.match(line)
        if m_tool:
            sev = m_tool.group("sev").lower()
            if sev != "error" and not include_warnings:
                continue
            code = (m_tool.group("code") or m_tool.group("tool") or "CSBUILD").strip()
            msg = m_tool.group("msg").strip()
            dedup = ("project", 0, code, msg)
            if dedup not in seen:
                seen.add(dedup)
                errors.append({"file": "project", "line": 0, "code": code, "message": f"[{code}] {msg}"})

    return errors


def parse_csharp_test_output(stdout: str, stderr: str) -> List[Dict[str, Any]]:
    """Extracts C# compile errors, xUnit/NUnit/MSTest test failures, or VerifyHarness exceptions."""
    compile_errors = parse_csharp_diagnostics(stdout, stderr, include_warnings=False)
    if compile_errors:
        return compile_errors

    errors: List[Dict[str, Any]] = []
    combined = (stdout or "") + "\n" + (stderr or "")
    lines = combined.splitlines()

    i = 0
    while i < len(lines):
        stripped = lines[i].strip()

        # 1. Standard dotnet test (xUnit / NUnit / MSTest) failure block
        m_fail = XUNIT_FAIL_RE.match(lines[i])
        if m_fail:
            test_name = m_fail.group("test")
            err_msg = "Test assertion failed"
            file_path = "unknown"
            line_num = 0
            j = i + 1
            while j < min(i + 25, len(lines)):
                cur = lines[j].strip()
                if XUNIT_FAIL_RE.match(lines[j]) or cur.startswith("Failed!"):
                    break
                if cur.startswith("Error Message:") and j + 1 < len(lines):
                    err_msg = lines[j + 1].strip()
                m_loc = STACK_LOC_RE.search(lines[j])
                if m_loc and file_path == "unknown":
                    file_path = m_loc.group("file").strip().replace("\\", "/")
                    line_num = int(m_loc.group("line"))
                j += 1

            errors.append(
                {
                    "file": file_path,
                    "line": line_num,
                    "code": "test_failure",
                    "message": f"Test `{test_name}` failed: {err_msg}",
                }
            )
            i = j
            continue

        # 2. Standalone VerifyHarness / Unhandled Exception failure
        if (
            stripped.startswith("[FAIL]")
            or stripped.startswith("Unhandled exception.")
            or re.match(r"^(?:System|Xunit)\.[A-Za-z0-9_.]+Exception\s*:", stripped)
        ):
            err_msg = stripped
            file_path = "unknown"
            line_num = 0
            for j in range(i, min(i + 15, len(lines))):
                m_loc = STACK_LOC_RE.search(lines[j])
                if m_loc:
                    file_path = m_loc.group("file").strip().replace("\\", "/")
                    line_num = int(m_loc.group("line"))
                    break
            errors.append(
                {
                    "file": file_path,
                    "line": line_num,
                    "code": "harness_failure",
                    "message": err_msg,
                }
            )
            break

        i += 1

    return errors


def main() -> None:
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print("Usage: python triage_csharp.py [check|build|lint|test] [extra_args...]")
        sys.exit(0 if len(sys.argv) >= 2 else 1)

    mode = sys.argv[1].lower()
    extra_args = sys.argv[2:]

    if mode not in ("check", "build", "lint", "test"):
        print(json.dumps({"status": "error", "message": f"Unknown mode '{mode}'. Expected check|build|lint|test."}))
        sys.exit(1)

    plan = resolve_execution_plan(mode, extra_args)
    if not plan:
        print(
            json.dumps(
                {
                    "status": "tool_not_installed",
                    "command": mode,
                    "message": "Neither .NET SDK ('dotnet build'), project Roslyn build script, nor MSBuild.exe was found.",
                },
                indent=2,
            )
        )
        sys.exit(1)

    cmd, backend = plan
    t0 = time.monotonic()
    code, out, err = run_command(cmd)
    dur_ms = int((time.monotonic() - t0) * 1000)

    if code == -2:
        print(json.dumps({"status": "tool_not_installed", "command": mode, "message": err}, indent=2))
        sys.exit(1)

    if mode == "test":
        errors = parse_csharp_test_output(out, err)
        try:
            _scripts_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))), "scripts")
            if _scripts_dir not in sys.path and os.path.isdir(_scripts_dir):
                sys.path.insert(0, _scripts_dir)
            from state_db import record_triage_test_outcome
            record_triage_test_outcome(
                os.getcwd(),
                "csharp:test",
                "passed" if (code == 0 and not errors) else "failed",
                tier="unit",
                duration_ms=dur_ms,
            )
        except Exception:
            pass
    else:
        errors = parse_csharp_diagnostics(out, err, include_warnings=(mode == "lint" and code != 0))

    if code == 0 and not errors:
        print(json.dumps({"status": "success", "mode": mode, "backend": backend}, indent=2))
        sys.exit(0)

    if not errors and code != 0:
        tail = [s.strip() for s in ((err or "") + "\n" + (out or "")).splitlines() if s.strip()][-4:]
        errors = [
            {
                "file": "csproj",
                "line": 0,
                "code": "csharp_build_error",
                "message": " | ".join(tail) or f"C# {mode} ({backend}) exited with code {code}",
            }
        ]

    top_errors = errors[:3]
    result = {
        "status": "failed",
        "mode": mode,
        "backend": backend,
        "error_count": len(errors),
        "errors": top_errors,
    }
    print(json.dumps(result, indent=2, ensure_ascii=False))
    print("\n--- CSHARP TRIAGE SUMMARY ---")
    for idx, item in enumerate(top_errors, start=1):
        print(f"{idx}. {item['file']}:{item['line']} - {item['message']}")
    if len(errors) > 3:
        print(f"... and {len(errors) - 3} more errors.")
    sys.exit(1)


if __name__ == "__main__":
    main()

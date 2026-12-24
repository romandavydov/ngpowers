#!/usr/bin/env python3
"""
triage_python.py - Token-Efficient Python Triage Wrapper for NGPowers.
Runs lint (ruff/flake8), format (ruff format --check), typecheck (ty/pyrefly/mypy/pyright),
or tests (pytest/unittest with optional coverage XML capture) and emits compact JSON with
the top-3 actionable errors (file -> line -> code -> message).
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from ngpowers.quality.triage_args import extract_work_dir_arg, resolve_work_dir

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

USAGE_TEXT = (
    "usage: ngpowers triage-python <check|lint|format|test> "
    "[--dir DIR] [--with-coverage] [--runner auto|pytest|unittest] [extra_args...]"
)

_SUPPORTED_MODES = ("check", "lint", "format", "test")
_TYPECHECKER_ORDER = ("ty", "pyrefly", "mypy", "pyright")
_COLON_DIAG_RE = re.compile(
    r"^(?:(?P<sev>error|warning|info)\s*:\s*)?(?P<file>(?:[A-Za-z]:)?[^:\s]+):(?P<line>\d+)(?::\d+)?:\s*(?P<msg>.+)$"
)
_TY_DIAG_RE = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^:\s]+):(?P<line>\d+)(?::\d+)?:\s*(?P<sev>error|warning|info)\[(?P<code>[^\]]+)\]\s*(?P<msg>.+)$"
)
_MYPY_DIAG_RE = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^:\s]+):(?P<line>\d+)(?::\d+)?:\s*error:\s*(?P<msg>.+?)(?:\s+\[(?P<code>[^\]]+)\])?$"
)
_PYREFLY_DIAG_RE = re.compile(
    r"^(?:ERROR|WARN)\s+(?P<msg>.+?)\s+\[(?P<code>[^\]]+)\]\s+-->\s*(?P<file>(?:[A-Za-z]:)?[^:\s]+):(?P<line>\d+)",
    re.MULTILINE,
)
_FLAKE8_RE = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^:\s]+):(?P<line>\d+):(?:\d+):\s*(?P<code>[A-Z]+\d+)\s+(?P<msg>.+)$"
)
_RUFF_FORMAT_RE = re.compile(r"^Would reformat:\s+(?P<file>.+)$")
_PYTEST_FAILED_RE = re.compile(r"^(?:FAILED|ERROR)\s+(?P<node>\S+)(?:\s+-\s+(?P<msg>.+))?$")
_PYTEST_LOC_RE = re.compile(r"^(?P<file>(?:[A-Za-z]:)?[^:\s]+):(?P<line>\d+):\s*(?P<msg>.+)$")
_UNITTEST_HEADER_RE = re.compile(r"^(?:FAIL|ERROR):\s+(?P<test>.+)$")
_UNITTEST_FILE_RE = re.compile(r'^\s*File "(?P<file>[^"]+)", line (?P<line>\d+), in (?P<func>\S+)')


def _normalize_path(path: str) -> str:
    return (path or "unknown").replace("\\", "/")


def _dedup_append(
    errors: List[Dict[str, Any]],
    seen: Set[Tuple[str, int, str, str]],
    file_path: str,
    line_num: int,
    code: str,
    message: str,
) -> None:
    norm = _normalize_path(file_path)
    msg = (message or "").strip()
    err_code = (code or "python").strip()
    key = (norm, int(line_num or 0), err_code, msg)
    if key not in seen:
        seen.add(key)
        errors.append({
            "file": norm,
            "line": int(line_num or 0),
            "code": err_code,
            "message": msg,
        })


def _strip_wrapper_args(extra_args: Sequence[str]) -> Tuple[bool, str, List[str]]:
    """Extract wrapper flags (--with-coverage, --runner) before optional '--' separator."""
    with_cov = os.environ.get("NGPOWERS_WITH_COVERAGE") == "1"
    runner = "auto"
    passthrough: List[str] = []
    args = list(extra_args)
    i = 0
    while i < len(args):
        tok = args[i]
        if tok == "--":
            passthrough.extend(args[i + 1 :])
            break
        if tok == "--with-coverage":
            with_cov = True
            i += 1
            continue
        if tok == "--runner" and i + 1 < len(args):
            runner = args[i + 1].strip().lower()
            i += 2
            continue
        if tok.startswith("--runner="):
            runner = tok.split("=", 1)[1].strip().lower()
            i += 1
            continue
        passthrough.append(tok)
        i += 1
    return with_cov, runner, passthrough


def _read_pyproject_tools(cwd: str) -> Set[str]:
    """Return configured [tool.<name>] keys from pyproject.toml."""
    pp = os.path.join(cwd, "pyproject.toml")
    if not os.path.isfile(pp):
        return set()
    try:
        if sys.version_info >= (3, 11):
            import tomllib

            with open(pp, "rb") as f:
                data = tomllib.load(f)
            tools = data.get("tool")
            return {str(k).lower() for k in tools.keys()} if isinstance(tools, dict) else set()
    except Exception:
        pass
    try:
        with open(pp, "r", encoding="utf-8", errors="ignore") as f:
            text = f.read()
        return {m.group(1).lower() for m in re.finditer(r"^\s*\[tool\.([A-Za-z0-9_\-]+)", text, re.MULTILINE)}
    except OSError:
        return set()


def _has_module(mod_name: str) -> bool:
    try:
        return importlib.util.find_spec(mod_name) is not None
    except (ImportError, ValueError):
        return False


def resolve_lint_tool(cwd: str) -> Optional[str]:
    """Prefer ruff; fall back to flake8 if ruff is unavailable."""
    if shutil.which("ruff"):
        return "ruff"
    if shutil.which("flake8"):
        return "flake8"
    return None


def resolve_typechecker(cwd: str) -> Optional[str]:
    """Prefer the type checker configured in pyproject.toml, else first available on PATH."""
    tools = _read_pyproject_tools(cwd)
    for name in _TYPECHECKER_ORDER:
        if name in tools and shutil.which(name):
            return name
    for name in _TYPECHECKER_ORDER:
        if shutil.which(name):
            return name
    return None


def resolve_test_runner(cwd: str, requested: str = "auto") -> str:
    """Resolve test runner ('pytest' or 'unittest')."""
    req = (requested or "auto").lower()
    if req in ("pytest", "unittest"):
        return req
    tools = _read_pyproject_tools(cwd)
    pp_has_pytest = False
    pp_path = os.path.join(cwd, "pyproject.toml")
    if os.path.isfile(pp_path):
        try:
            with open(pp_path, "r", encoding="utf-8", errors="ignore") as f:
                pp_has_pytest = bool(re.search(r"\bpytest\b", f.read()))
        except OSError:
            pp_has_pytest = False
    has_pytest_marker = (
        "pytest" in tools
        or pp_has_pytest
        or os.path.isfile(os.path.join(cwd, "pytest.ini"))
        or os.path.isfile(os.path.join(cwd, "conftest.py"))
        or os.path.isfile(os.path.join(cwd, "tests", "conftest.py"))
    )
    if has_pytest_marker and _has_module("pytest"):
        return "pytest"
    return "unittest"


def run_command(
    cmd: List[str],
    cwd: Optional[str] = None,
    timeout: int = 300,
    env_overrides: Optional[Dict[str, str]] = None,
) -> Tuple[int, str, str]:
    try:
        env = os.environ.copy()
        env["NO_COLOR"] = "1"
        env["PY_COLORS"] = "0"
        if env_overrides:
            env.update(env_overrides)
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
        return -2, "", f"Tool binary not found in PATH: {cmd[0] if cmd else 'unknown'}"
    except subprocess.TimeoutExpired as exc:
        return -1, "", f"Timeout expired after {timeout}s: {exc}"
    except Exception as exc:
        return -1, "", f"Execution error: {exc}"


def build_python_command(
    mode: str,
    tool: str,
    extra_args: Sequence[str],
    *,
    with_cov: bool = False,
    has_coverage_mod: bool = False,
) -> List[str]:
    """Construct argv list for the selected triage mode and tool."""
    args = list(extra_args)
    if mode == "lint":
        if tool == "ruff":
            return ["ruff", "check", "--output-format=json", *(args or ["."])]
        return ["flake8", *(args or ["."])]

    if mode == "format":
        return ["ruff", "format", "--check", *(args or ["."])]

    if mode == "check":
        if tool == "ty":
            return ["ty", "check", "--output-format=concise", *args]
        if tool == "pyrefly":
            return ["pyrefly", "check", *args]
        if tool == "mypy":
            return ["mypy", "--no-color-output", "--no-error-summary", *(args or ["."])]
        if tool == "pyright":
            return ["pyright", "--outputjson", *args]
        raise ValueError(f"Unsupported type checker: {tool}")

    if mode == "test":
        runner_args: List[str]
        if tool == "pytest":
            runner_args = ["-m", "pytest", "-q", "--tb=short", *args]
        else:
            runner_args = ["-m", "unittest", *(args or ["discover", "-s", "tests"])]
        if with_cov and has_coverage_mod:
            return [sys.executable, "-m", "coverage", "run", *runner_args]
        return [sys.executable, *runner_args]

    raise ValueError(f"Unsupported mode: {mode}")


def parse_ruff_json(stdout: str, stderr: str = "") -> List[Dict[str, Any]]:
    errors: List[Dict[str, Any]] = []
    seen: Set[Tuple[str, int, str, str]] = set()
    raw = (stdout or "").strip()
    if raw:
        try:
            payload = json.loads(raw)
            if isinstance(payload, list):
                for item in payload:
                    if not isinstance(item, dict):
                        continue
                    loc = item.get("location") or {}
                    code = str(item.get("code") or "ruff")
                    msg = str(item.get("message") or "").strip()
                    _dedup_append(
                        errors,
                        seen,
                        str(item.get("filename") or "unknown"),
                        int(loc.get("row") or 0),
                        code,
                        msg,
                    )
                return errors
        except json.JSONDecodeError:
            pass
    for ln in ((stdout or "") + "\n" + (stderr or "")).splitlines():
        m = _FLAKE8_RE.match(ln.strip())
        if m:
            _dedup_append(errors, seen, m.group("file"), int(m.group("line")), m.group("code"), m.group("msg"))
    return errors


def parse_flake8_output(stdout: str, stderr: str = "") -> List[Dict[str, Any]]:
    errors: List[Dict[str, Any]] = []
    seen: Set[Tuple[str, int, str, str]] = set()
    for ln in ((stdout or "") + "\n" + (stderr or "")).splitlines():
        m = _FLAKE8_RE.match(ln.strip())
        if m:
            _dedup_append(errors, seen, m.group("file"), int(m.group("line")), m.group("code"), m.group("msg"))
    return errors


def parse_ruff_format_output(stdout: str, stderr: str = "") -> List[Dict[str, Any]]:
    errors: List[Dict[str, Any]] = []
    seen: Set[Tuple[str, int, str, str]] = set()
    for ln in ((stdout or "") + "\n" + (stderr or "")).splitlines():
        m = _RUFF_FORMAT_RE.match(ln.strip())
        if m:
            fpath = m.group("file").strip()
            _dedup_append(errors, seen, fpath, 0, "format", "File would be reformatted by ruff format")
    return errors


def parse_ty_output(stdout: str, stderr: str = "") -> List[Dict[str, Any]]:
    errors: List[Dict[str, Any]] = []
    seen: Set[Tuple[str, int, str, str]] = set()
    for ln in ((stdout or "") + "\n" + (stderr or "")).splitlines():
        stripped = ln.strip()
        m = _TY_DIAG_RE.match(stripped)
        if m:
            if m.group("sev") == "error":
                _dedup_append(errors, seen, m.group("file"), int(m.group("line")), m.group("code"), m.group("msg"))
            continue
        m_fb = _COLON_DIAG_RE.match(stripped)
        if m_fb and m_fb.group("sev") == "error":
            _dedup_append(errors, seen, m_fb.group("file"), int(m_fb.group("line")), "ty", m_fb.group("msg"))
    return errors


def parse_pyrefly_output(stdout: str, stderr: str = "") -> List[Dict[str, Any]]:
    errors: List[Dict[str, Any]] = []
    seen: Set[Tuple[str, int, str, str]] = set()
    combined = (stdout or "") + "\n" + (stderr or "")
    for m in _PYREFLY_DIAG_RE.finditer(combined):
        _dedup_append(errors, seen, m.group("file"), int(m.group("line")), m.group("code"), m.group("msg"))
    if not errors:
        for ln in combined.splitlines():
            m_col = _COLON_DIAG_RE.match(ln.strip())
            if m_col and ("error" in ln.lower() or "-->" not in ln):
                _dedup_append(errors, seen, m_col.group("file"), int(m_col.group("line")), "pyrefly", m_col.group("msg"))
    return errors


def parse_mypy_output(stdout: str, stderr: str = "") -> List[Dict[str, Any]]:
    errors: List[Dict[str, Any]] = []
    seen: Set[Tuple[str, int, str, str]] = set()
    for ln in ((stdout or "") + "\n" + (stderr or "")).splitlines():
        m = _MYPY_DIAG_RE.match(ln.strip())
        if m:
            _dedup_append(
                errors,
                seen,
                m.group("file"),
                int(m.group("line")),
                m.group("code") or "mypy",
                m.group("msg"),
            )
    return errors


def parse_pyright_json(stdout: str, stderr: str = "") -> List[Dict[str, Any]]:
    errors: List[Dict[str, Any]] = []
    seen: Set[Tuple[str, int, str, str]] = set()
    raw = (stdout or "").strip()
    if raw:
        try:
            payload = json.loads(raw)
            diags = payload.get("generalDiagnostics") if isinstance(payload, dict) else None
            if isinstance(diags, list):
                for item in diags:
                    if not isinstance(item, dict) or item.get("severity") != "error":
                        continue
                    start = ((item.get("range") or {}).get("start")) or {}
                    line_num = int(start.get("line", -1)) + 1
                    _dedup_append(
                        errors,
                        seen,
                        str(item.get("file") or "unknown"),
                        max(line_num, 0),
                        str(item.get("rule") or "pyright"),
                        str(item.get("message") or "").strip(),
                    )
                return errors
        except json.JSONDecodeError:
            pass
    for ln in ((stdout or "") + "\n" + (stderr or "")).splitlines():
        m = _COLON_DIAG_RE.match(ln.strip())
        if m and "error" in ln.lower():
            _dedup_append(errors, seen, m.group("file"), int(m.group("line")), "pyright", m.group("msg"))
    return errors


def parse_pytest_output(stdout: str, stderr: str = "") -> List[Dict[str, Any]]:
    errors: List[Dict[str, Any]] = []
    seen: Set[Tuple[str, int, str, str]] = set()
    lines = ((stdout or "") + "\n" + (stderr or "")).splitlines()
    for ln in lines:
        m = _PYTEST_FAILED_RE.match(ln.strip())
        if m:
            node = m.group("node")
            file_part = node.split("::", 1)[0]
            msg = (m.group("msg") or f"Test failed: {node}").strip()
            if node not in msg:
                msg = f"{node}: {msg}"
            _dedup_append(errors, seen, file_part, 0, "pytest", msg)
    if not errors:
        for ln in lines:
            m_loc = _PYTEST_LOC_RE.match(ln.strip())
            if m_loc and ("AssertionError" in m_loc.group("msg") or "Error:" in m_loc.group("msg")):
                _dedup_append(errors, seen, m_loc.group("file"), int(m_loc.group("line")), "pytest", m_loc.group("msg"))
    return errors


def parse_unittest_output(stdout: str, stderr: str = "") -> List[Dict[str, Any]]:
    errors: List[Dict[str, Any]] = []
    seen: Set[Tuple[str, int, str, str]] = set()
    lines = ((stderr or "") + "\n" + (stdout or "")).splitlines()
    i = 0
    while i < len(lines):
        m_hdr = _UNITTEST_HEADER_RE.match(lines[i].strip())
        if not m_hdr:
            i += 1
            continue
        test_name = m_hdr.group("test").strip()
        file_path = "unknown"
        line_num = 0
        last_msg = ""
        j = i + 1
        while j < len(lines):
            cur = lines[j]
            if cur.startswith("======") or cur.startswith("------") and j > i + 1:
                if cur.startswith("======") or (j + 1 < len(lines) and lines[j + 1].startswith("Ran ")):
                    break
            m_file = _UNITTEST_FILE_RE.match(cur)
            if m_file:
                file_path = m_file.group("file")
                line_num = int(m_file.group("line"))
            elif cur.strip() and not cur.startswith("----") and not cur.startswith("    "):
                last_msg = cur.strip()
            j += 1
        msg = f"{test_name}: {last_msg}" if last_msg else f"Test failed: {test_name}"
        _dedup_append(errors, seen, file_path, line_num, "unittest", msg)
        i = j
    return errors


def parse_diagnostics(mode: str, tool: str, stdout: str, stderr: str) -> List[Dict[str, Any]]:
    if mode == "lint":
        return parse_ruff_json(stdout, stderr) if tool == "ruff" else parse_flake8_output(stdout, stderr)
    if mode == "format":
        return parse_ruff_format_output(stdout, stderr)
    if mode == "check":
        if tool == "ty":
            return parse_ty_output(stdout, stderr)
        if tool == "pyrefly":
            return parse_pyrefly_output(stdout, stderr)
        if tool == "mypy":
            return parse_mypy_output(stdout, stderr)
        return parse_pyright_json(stdout, stderr)
    if mode == "test":
        return parse_pytest_output(stdout, stderr) if tool == "pytest" else parse_unittest_output(stdout, stderr)
    return []


def _emit_failure(mode: str, tool: str, errors: List[Dict[str, Any]]) -> None:
    top_errors = errors[:3]
    result = {
        "status": "failed",
        "mode": mode,
        "tool": tool,
        "error_count": len(errors),
        "errors": top_errors,
    }
    print(json.dumps(result, indent=2, ensure_ascii=False))
    print("\n--- PYTHON TRIAGE SUMMARY ---")
    for idx, item in enumerate(top_errors, start=1):
        print(f"{idx}. {item['file']}:{item['line']} - [{item['code']}] {item['message']}")
    if len(errors) > 3:
        print(f"... and {len(errors) - 3} more errors.")


def main() -> None:
    raw_argv = sys.argv[1:]
    if not raw_argv:
        print(USAGE_TEXT)
        sys.exit(1)
    before_sep = raw_argv[: raw_argv.index("--")] if "--" in raw_argv else raw_argv
    if "-h" in before_sep or "--help" in before_sep:
        print(USAGE_TEXT)
        sys.exit(0)

    try:
        raw_dir, remaining = extract_work_dir_arg(raw_argv)
        cwd = resolve_work_dir(raw_dir)
    except ValueError as exc:
        print(json.dumps({"status": "error", "message": str(exc)}, indent=2))
        sys.exit(1)

    if not remaining:
        print(USAGE_TEXT)
        sys.exit(1)

    mode = remaining[0].lower()
    if mode not in _SUPPORTED_MODES:
        print(json.dumps({"status": "error", "message": f"Unknown mode '{mode}'. Expected check|lint|format|test."}))
        sys.exit(1)

    with_cov, requested_runner, extra_args = _strip_wrapper_args(remaining[1:])
    if requested_runner not in ("auto", "pytest", "unittest"):
        print(json.dumps({"status": "error", "message": f"Unknown runner '{requested_runner}'. Expected auto|pytest|unittest."}))
        sys.exit(1)
    if mode == "lint":
        tool = resolve_lint_tool(cwd)
        if not tool:
            print(json.dumps({"status": "tool_not_installed", "mode": mode, "message": "Neither ruff nor flake8 found in PATH."}, indent=2))
            sys.exit(1)
    elif mode == "format":
        if not shutil.which("ruff"):
            print(json.dumps({"status": "tool_not_installed", "mode": mode, "message": "ruff not found in PATH."}, indent=2))
            sys.exit(1)
        tool = "ruff"
    elif mode == "check":
        tool = resolve_typechecker(cwd)
        if not tool:
            print(json.dumps({"status": "tool_not_installed", "mode": mode, "message": "No Python type checker (ty/pyrefly/mypy/pyright) found in PATH."}, indent=2))
            sys.exit(1)
    else:
        tool = resolve_test_runner(cwd, requested=requested_runner)

    has_cov = with_cov and _has_module("coverage")
    env_overrides: Optional[Dict[str, str]] = None
    cov_xml_rel = ".ngpowers/cache/coverage/coverage.xml"
    if mode == "test" and has_cov:
        cov_dir = os.path.join(cwd, ".ngpowers", "cache", "coverage")
        os.makedirs(cov_dir, exist_ok=True)
        env_overrides = {"COVERAGE_FILE": os.path.join(cov_dir, ".coverage")}

    cmd = build_python_command(mode, tool, extra_args, with_cov=with_cov, has_coverage_mod=has_cov)
    t0 = time.monotonic()
    code, out, err = run_command(cmd, cwd=cwd, env_overrides=env_overrides)
    dur_ms = int((time.monotonic() - t0) * 1000)

    if mode == "test" and has_cov:
        xml_abs = os.path.join(cwd, ".ngpowers", "cache", "coverage", "coverage.xml")
        run_command([sys.executable, "-m", "coverage", "xml", "-o", xml_abs], cwd=cwd, env_overrides=env_overrides)

    if code == -2:
        print(json.dumps({"status": "tool_not_installed", "mode": mode, "tool": tool, "message": err}, indent=2))
        sys.exit(1)

    errors = parse_diagnostics(mode, tool, out, err)
    if mode == "test":
        try:
            from ngpowers.core.state_db import record_triage_test_outcome

            record_triage_test_outcome(
                cwd,
                "python:test",
                "passed" if (code == 0 and not errors) else "failed",
                tier="unit",
                duration_ms=dur_ms,
            )
        except Exception:
            pass

    if code == 0 and not errors:
        payload: Dict[str, Any] = {"status": "success", "mode": mode, "tool": tool}
        if mode == "test" and with_cov:
            if has_cov:
                payload["coverage_xml"] = cov_xml_rel
            else:
                payload["coverage_hint"] = "Install 'coverage' (or pytest-cov) for Python XML coverage capture."
        print(json.dumps(payload, indent=2))
        sys.exit(0)

    if not errors and code != 0:
        snippet = ((err or "") + "\n" + (out or "")).strip().splitlines()[-5:]
        errors = [
            {
                "file": "pyproject.toml",
                "line": 0,
                "code": f"{tool}_error",
                "message": " | ".join(s.strip() for s in snippet if s.strip()) or f"{tool} {mode} exited with {code}",
            }
        ]

    _emit_failure(mode, tool, errors)
    sys.exit(1)


if __name__ == "__main__":
    main()

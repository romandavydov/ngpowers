#!/usr/bin/env python3
"""
triage_rust.py - Token-Efficient Rust / Cargo Triage Wrapper for NGPowers.
Runs cargo check, build, clippy, or test, strips verbose compilation progress,
and returns compact JSON with the top-3 actionable errors (file -> line -> code -> message).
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


def _resolve_cargo() -> str:
    exe = shutil.which("cargo")
    return exe if exe else "cargo"


def run_command(
    cmd: List[str],
    cwd: str = None,
    timeout: int = 300,
    env_overrides: Optional[Dict[str, str]] = None,
) -> Tuple[int, str, str]:
    try:
        env = os.environ.copy()
        env["CARGO_TERM_COLOR"] = "never"
        env["RUST_BACKTRACE"] = env.get("RUST_BACKTRACE", "short")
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
        return -2, "", "Cargo binary not found in PATH."
    except subprocess.TimeoutExpired as exc:
        return -1, "", f"Timeout expired after {timeout}s: {exc}"
    except Exception as exc:
        return -1, "", f"Execution error: {exc}"


def parse_cargo_json_diagnostics(stdout: str, stderr: str) -> List[Dict[str, Any]]:
    """Parses rustc / clippy JSON diagnostic stream (--message-format=json) with plain-text fallback."""
    errors: List[Dict[str, Any]] = []
    seen = set()

    for raw_line in (stdout or "").splitlines():
        stripped = raw_line.strip()
        if not stripped.startswith("{"):
            continue
        try:
            payload = json.loads(stripped)
        except json.JSONDecodeError:
            continue

        if payload.get("reason") != "compiler-message":
            continue

        msg_obj = payload.get("message") or {}
        if msg_obj.get("level") != "error":
            continue

        text = (msg_obj.get("message") or "").strip()
        if text.startswith("aborting due to") or text.startswith("could not compile"):
            continue

        code_obj = msg_obj.get("code") or {}
        err_code = code_obj.get("code") or "rustc"

        spans = msg_obj.get("spans") or []
        primary_span = next((s for s in spans if s.get("is_primary")), spans[0] if spans else {})
        file_path = (primary_span.get("file_name") or "unknown").replace("\\", "/")
        line_num = int(primary_span.get("line_start") or 0)
        label = (primary_span.get("label") or "").strip()

        full_msg = f"[{err_code}] {text}"
        if label and label.lower() not in text.lower():
            full_msg = f"{full_msg} ({label})"

        dedup_key = (file_path, line_num, full_msg)
        if dedup_key not in seen:
            seen.add(dedup_key)
            errors.append({"file": file_path, "line": line_num, "code": err_code, "message": full_msg})

    # Fallback for non-JSON manifest / Cargo errors on stderr
    if not errors and stderr:
        header_re = re.compile(r"^error(?:\[(?P<code>[^\]]+)\])?:\s*(?P<msg>.+)$")
        span_re = re.compile(r"^\s*-->\s*(?P<file>.+?):(?P<line>\d+):(?:\d+)")
        err_lines = stderr.splitlines()
        i = 0
        while i < len(err_lines):
            m_hdr = header_re.match(err_lines[i].strip())
            if m_hdr:
                err_code = m_hdr.group("code") or "cargo"
                msg = m_hdr.group("msg").strip()
                if msg.startswith("could not compile") or msg.startswith("aborting due to"):
                    i += 1
                    continue
                file_path = "Cargo.toml"
                line_num = 0
                for j in range(i + 1, min(i + 6, len(err_lines))):
                    m_span = span_re.match(err_lines[j])
                    if m_span:
                        file_path = m_span.group("file").replace("\\", "/")
                        line_num = int(m_span.group("line"))
                        break
                errors.append(
                    {
                        "file": file_path,
                        "line": line_num,
                        "code": err_code,
                        "message": f"[{err_code}] {msg}",
                    }
                )
            i += 1

    return errors


_PANIC_LOC_RE = re.compile(
    r"panicked at\s+(?P<file>[^:\n]+\.rs):(?P<line>\d+):(?:\d+):\s*(?P<msg>.*)"
)
_LEGACY_PANIC_RE = re.compile(
    r"panicked at\s+'(?P<msg>[^']+)',\s*(?P<file>[^:\n]+\.rs):(?P<line>\d+)"
)
_THREAD_PANIC_RE = re.compile(r"thread\s+'(?P<thread>[^']+)'\s+panicked at")


def _extract_panic_info(block_lines: List[str]) -> Optional[Tuple[str, int, str]]:
    """Extract (file_path, line_num, panic_msg) from a slice of test output lines."""
    for idx, cur in enumerate(block_lines):
        m_pan = _PANIC_LOC_RE.search(cur)
        if m_pan:
            file_path = m_pan.group("file").strip().replace("\\", "/")
            line_num = int(m_pan.group("line"))
            tail = m_pan.group("msg").strip()
            if not tail and idx + 1 < len(block_lines):
                tail = block_lines[idx + 1].strip()
            return file_path, line_num, (tail or "panicked")
        m_leg = _LEGACY_PANIC_RE.search(cur)
        if m_leg:
            file_path = m_leg.group("file").strip().replace("\\", "/")
            line_num = int(m_leg.group("line"))
            return file_path, line_num, m_leg.group("msg").strip()
    return None


def _nextest_target_matches_thread(target: str, thread_name: str) -> bool:
    if not thread_name:
        return False
    if target == thread_name:
        return True
    if target.endswith(f"::{thread_name}") or target.endswith(f" {thread_name}"):
        return True
    parts = target.split()
    return bool(parts and parts[-1] == thread_name)


def parse_cargo_test_output(stdout: str, stderr: str) -> List[Dict[str, Any]]:
    """Extracts failed Rust unit/integration test names, panic locations, or compile errors."""
    errors = parse_cargo_json_diagnostics(stdout, stderr)
    if errors:
        return errors

    combined = (stdout or "") + "\n" + (stderr or "")
    lines = combined.splitlines()

    stdout_block_re = re.compile(r"^----\s+(?P<test>[^\s]+)\s+stdout\s+----$")
    failed_line_re = re.compile(r"^test\s+(?P<test>[^\s]+)\s+\.\.\.\s+FAILED$")
    nextest_stream_re = re.compile(r"^---\s+(?:STDOUT|STDERR):\s+(?P<target>.+?)\s+---$")
    nextest_fail_re = re.compile(
        r"^(?:FAIL|TIMEOUT|LEAK)\s+\[\s*[\d.]+(?:m?s)?\s*\]\s+(?P<target>.+?)\s*$"
    )
    nextest_boundary_re = re.compile(
        r"^(?:(?:PASS|FAIL|SKIP|TIMEOUT|LEAK)\s+\[|---\s+(?:STDOUT|STDERR):|Summary\s+\[|Cancelling\b)"
    )

    captured_tests = set()
    i = 0
    while i < len(lines):
        m_blk = stdout_block_re.match(lines[i].strip())
        if m_blk:
            test_name = m_blk.group("test")
            j = i + 1
            block_lines: List[str] = []
            while j < len(lines):
                cur = lines[j]
                if cur.startswith("---- ") or cur.strip().startswith("failures:"):
                    break
                block_lines.append(cur)
                j += 1

            panic_info = _extract_panic_info(block_lines)
            if panic_info:
                file_path, line_num, panic_msg = panic_info
            else:
                file_path, line_num, panic_msg = "unknown", 0, "Test assertion failed"

            captured_tests.add(test_name)
            errors.append(
                {
                    "file": file_path,
                    "line": line_num,
                    "code": "test_failure",
                    "message": f"Test `{test_name}` failed: {panic_msg}",
                }
            )
            i = j
            continue
        i += 1

    # Collect panic info from cargo-nextest STDOUT/STDERR blocks
    nextest_panics: Dict[str, Tuple[str, int, str]] = {}
    i = 0
    while i < len(lines):
        m_stream = nextest_stream_re.match(lines[i].strip())
        if m_stream:
            target = " ".join(m_stream.group("target").split())
            j = i + 1
            block_lines = []
            while j < len(lines):
                stripped_cur = lines[j].strip()
                if nextest_stream_re.match(stripped_cur) or nextest_boundary_re.match(stripped_cur):
                    break
                block_lines.append(lines[j])
                j += 1
            panic_info = _extract_panic_info(block_lines)
            if panic_info and target not in nextest_panics:
                nextest_panics[target] = panic_info
            i = j
            continue
        i += 1

    # Gather panic locations by worker id from combined output as fallback
    thread_panics: List[Tuple[str, Tuple[str, int, str]]] = []
    for idx, line in enumerate(lines):
        m_thread = _THREAD_PANIC_RE.search(line)
        if m_thread:
            panic_info = _extract_panic_info(lines[idx : min(idx + 3, len(lines))])
            if panic_info:
                thread_panics.append((m_thread.group("thread"), panic_info))

    for idx, line in enumerate(lines):
        m_nx = nextest_fail_re.match(line.strip())
        if m_nx:
            target = " ".join(m_nx.group("target").split())
            if target in captured_tests:
                continue
            panic_info = nextest_panics.get(target)
            if not panic_info:
                j = idx + 1
                tail_lines: List[str] = []
                while j < len(lines):
                    stripped_cur = lines[j].strip()
                    if nextest_boundary_re.match(stripped_cur):
                        break
                    tail_lines.append(lines[j])
                    j += 1
                panic_info = _extract_panic_info(tail_lines)
            if not panic_info:
                for thread_name, p_info in thread_panics:
                    if _nextest_target_matches_thread(target, thread_name):
                        panic_info = p_info
                        break

            captured_tests.add(target)
            if panic_info:
                file_path, line_num, panic_msg = panic_info
                errors.append(
                    {
                        "file": file_path,
                        "line": line_num,
                        "code": "test_failure",
                        "message": f"Test `{target}` failed: {panic_msg}",
                    }
                )
            else:
                errors.append(
                    {
                        "file": "unknown",
                        "line": 0,
                        "code": "test_failure",
                        "message": f"Test `{target}` failed",
                    }
                )

    for line in lines:
        m_fail = failed_line_re.match(line.strip())
        if m_fail and m_fail.group("test") not in captured_tests:
            t_name = m_fail.group("test")
            captured_tests.add(t_name)
            errors.append(
                {
                    "file": "unknown",
                    "line": 0,
                    "code": "test_failure",
                    "message": f"Test `{t_name}` failed",
                }
            )

    return errors


def _has_package_or_manifest(args: List[str]) -> bool:
    return any(
        a in ("-p", "--package", "--manifest-path")
        or a.startswith("--package=")
        or a.startswith("--manifest-path=")
        for a in args
    )


def build_env_overrides(mode: str) -> Optional[Dict[str, str]]:
    if (
        mode == "lint"
        and os.environ.get("NGPOWERS_ISOLATED_TARGET") == "1"
        and "CARGO_TARGET_DIR" not in os.environ
    ):
        return {"CARGO_TARGET_DIR": "target-clippy"}
    return None


def build_cargo_command(mode: str, extra_args: List[str], cwd: Optional[str] = None) -> List[str]:
    cargo = _resolve_cargo()
    with_cov = os.environ.get("NGPOWERS_WITH_COVERAGE") == "1"
    cleaned: List[str] = []
    for a in extra_args:
        if a == "--with-coverage":
            with_cov = True
            continue
        cleaned.append(a)
    if cleaned and cleaned[0] == "--":
        cleaned = cleaned[1:]

    scoped = _has_package_or_manifest(cleaned)

    if mode == "check":
        base = [cargo, "check", "--all-targets", "--message-format=json"] if scoped else [
            cargo, "check", "--workspace", "--all-targets", "--message-format=json"
        ]
        return base + cleaned

    if mode == "build":
        base = [cargo, "build", "--message-format=json"] if scoped else [
            cargo, "build", "--workspace", "--message-format=json"
        ]
        return base + cleaned

    if mode == "lint":
        base = [cargo, "clippy", "--all-targets", "--message-format=json"] if scoped else [
            cargo, "clippy", "--workspace", "--all-targets", "--message-format=json"
        ]
        if "--" in cleaned:
            return base + cleaned
        return base + cleaned + ["--", "-D", "warnings"]

    if mode == "test":
        if with_cov and shutil.which("cargo-llvm-cov"):
            work_dir = os.path.abspath(cwd or os.getcwd())
            cov_dir = os.path.join(work_dir, ".ngpowers", "cache", "coverage")
            os.makedirs(cov_dir, exist_ok=True)
            lcov_out = os.path.join(cov_dir, "lcov.info")
            base = [cargo, "llvm-cov", "--lcov", "--output-path", lcov_out]
            if not scoped:
                base.append("--workspace")
            return base + cleaned
        use_nextest = (
            os.environ.get("NGPOWERS_RUST_NO_NEXTEST") != "1"
            and "--doc" not in cleaned
            and bool(shutil.which("cargo-nextest"))
        )
        if use_nextest:
            base = (
                [cargo, "nextest", "run", "--status-level", "fail"]
                if scoped
                else [cargo, "nextest", "run", "--workspace", "--status-level", "fail"]
            )
            return base + cleaned
        base = [cargo, "test"] if scoped else [cargo, "test", "--workspace"]
        return base + cleaned

    raise ValueError(f"Unsupported mode: {mode}")


def main() -> None:
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print("Usage: python triage_rust.py [check|build|lint|test] [--with-coverage] [extra_args...]")
        sys.exit(0 if len(sys.argv) >= 2 else 1)

    mode = sys.argv[1].lower()
    extra_args = sys.argv[2:]

    if mode not in ("check", "build", "lint", "test"):
        print(json.dumps({"status": "error", "message": f"Unknown mode '{mode}'. Expected check|build|lint|test."}))
        sys.exit(1)

    with_cov = ("--with-coverage" in extra_args) or (os.environ.get("NGPOWERS_WITH_COVERAGE") == "1")
    cmd = build_cargo_command(mode, extra_args)
    env_overrides = build_env_overrides(mode)
    t0 = time.monotonic()
    code, out, err = run_command(cmd, env_overrides=env_overrides)
    dur_ms = int((time.monotonic() - t0) * 1000)

    if code == -2:
        print(json.dumps({"status": "tool_not_installed", "command": mode, "message": err}, indent=2))
        sys.exit(1)

    if mode == "test":
        errors = parse_cargo_test_output(out, err)
        try:
            _scripts_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))), "scripts")
            if _scripts_dir not in sys.path and os.path.isdir(_scripts_dir):
                sys.path.insert(0, _scripts_dir)
            from state_db import record_triage_test_outcome
            record_triage_test_outcome(
                os.getcwd(),
                "rust:test",
                "passed" if (code == 0 and not errors) else "failed",
                tier="unit",
                duration_ms=dur_ms,
            )
        except Exception:
            pass
    else:
        errors = parse_cargo_json_diagnostics(out, err)

    if code == 0 and not errors:
        payload = {"status": "success", "mode": mode}
        if mode == "test" and with_cov and not shutil.which("cargo-llvm-cov"):
            payload["coverage_hint"] = "Install cargo-llvm-cov for Rust LCOV capture into .ngpowers/cache/coverage/lcov.info."
        print(json.dumps(payload, indent=2))
        sys.exit(0)

    if not errors and code != 0:
        snippet = ((err or "") + "\n" + (out or "")).strip().splitlines()[-5:]
        errors = [
            {
                "file": "Cargo.toml",
                "line": 0,
                "code": "cargo_error",
                "message": " | ".join(s.strip() for s in snippet if s.strip()) or f"Cargo {mode} exited with {code}",
            }
        ]

    top_errors = errors[:3]
    result = {
        "status": "failed",
        "mode": mode,
        "error_count": len(errors),
        "errors": top_errors,
    }
    print(json.dumps(result, indent=2, ensure_ascii=False))
    print("\n--- RUST TRIAGE SUMMARY ---")
    for idx, item in enumerate(top_errors, start=1):
        print(f"{idx}. {item['file']}:{item['line']} - {item['message']}")
    if len(errors) > 3:
        print(f"... and {len(errors) - 3} more errors.")
    sys.exit(1)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
triage_rust.py - Token-Efficient Rust / Cargo Triage Wrapper for NGPowers.
Runs cargo check, build, clippy, or test, strips verbose compilation progress,
and returns compact JSON with the top-3 actionable errors (file -> line -> code -> message).
"""

import os
import re
import sys
import json
import shutil
import subprocess
from typing import Any, Dict, List, Tuple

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


def run_command(cmd: List[str], cwd: str = None, timeout: int = 300) -> Tuple[int, str, str]:
    try:
        env = os.environ.copy()
        env["CARGO_TERM_COLOR"] = "never"
        env["RUST_BACKTRACE"] = env.get("RUST_BACKTRACE", "short")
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


def parse_cargo_test_output(stdout: str, stderr: str) -> List[Dict[str, Any]]:
    """Extracts failed Rust unit/integration test names, panic locations, or compile errors."""
    errors = parse_cargo_json_diagnostics(stdout, stderr)
    if errors:
        return errors

    combined = (stdout or "") + "\n" + (stderr or "")
    lines = combined.splitlines()

    stdout_block_re = re.compile(r"^----\s+(?P<test>[^\s]+)\s+stdout\s+----$")
    panic_loc_re = re.compile(
        r"panicked at\s+(?P<file>[^:\n]+\.rs):(?P<line>\d+):(?:\d+):\s*(?P<msg>.*)"
    )
    legacy_panic_re = re.compile(
        r"panicked at\s+'(?P<msg>[^']+)',\s*(?P<file>[^:\n]+\.rs):(?P<line>\d+)"
    )
    failed_line_re = re.compile(r"^test\s+(?P<test>[^\s]+)\s+\.\.\.\s+FAILED$")

    captured_tests = set()
    i = 0
    while i < len(lines):
        m_blk = stdout_block_re.match(lines[i].strip())
        if m_blk:
            test_name = m_blk.group("test")
            file_path = "unknown"
            line_num = 0
            panic_msg = "Test assertion failed"
            j = i + 1
            while j < len(lines):
                cur = lines[j]
                if cur.startswith("---- ") or cur.strip().startswith("failures:"):
                    break
                m_pan = panic_loc_re.search(cur)
                if m_pan:
                    file_path = m_pan.group("file").strip().replace("\\", "/")
                    line_num = int(m_pan.group("line"))
                    tail = m_pan.group("msg").strip()
                    if not tail and j + 1 < len(lines):
                        tail = lines[j + 1].strip()
                    panic_msg = tail or "panicked"
                    break
                m_leg = legacy_panic_re.search(cur)
                if m_leg:
                    file_path = m_leg.group("file").strip().replace("\\", "/")
                    line_num = int(m_leg.group("line"))
                    panic_msg = m_leg.group("msg").strip()
                    break
                j += 1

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


def build_cargo_command(mode: str, extra_args: List[str]) -> List[str]:
    cargo = _resolve_cargo()
    cleaned = list(extra_args)
    if cleaned and cleaned[0] == "--":
        cleaned = cleaned[1:]

    if mode == "check":
        base = [cargo, "check", "--workspace", "--all-targets", "--message-format=json"]
        if any(a in ("-p", "--package", "--manifest-path") for a in cleaned):
            base = [cargo, "check", "--all-targets", "--message-format=json"]
        return base + cleaned

    if mode == "build":
        base = [cargo, "build", "--workspace", "--message-format=json"]
        if any(a in ("-p", "--package", "--manifest-path") for a in cleaned):
            base = [cargo, "build", "--message-format=json"]
        return base + cleaned

    if mode == "lint":
        base = [cargo, "clippy", "--workspace", "--all-targets", "--message-format=json"]
        if any(a in ("-p", "--package", "--manifest-path") for a in cleaned):
            base = [cargo, "clippy", "--all-targets", "--message-format=json"]
        if "--" in cleaned:
            return base + cleaned
        return base + cleaned + ["--", "-D", "warnings"]

    if mode == "test":
        base = [cargo, "test", "--workspace"]
        if any(a in ("-p", "--package", "--manifest-path") for a in cleaned):
            base = [cargo, "test"]
        return base + cleaned

    raise ValueError(f"Unsupported mode: {mode}")


def main() -> None:
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print("Usage: python triage_rust.py [check|build|lint|test] [extra_args...]")
        sys.exit(0 if len(sys.argv) >= 2 else 1)

    mode = sys.argv[1].lower()
    extra_args = sys.argv[2:]

    if mode not in ("check", "build", "lint", "test"):
        print(json.dumps({"status": "error", "message": f"Unknown mode '{mode}'. Expected check|build|lint|test."}))
        sys.exit(1)

    cmd = build_cargo_command(mode, extra_args)
    code, out, err = run_command(cmd)

    if code == -2:
        print(json.dumps({"status": "tool_not_installed", "command": mode, "message": err}, indent=2))
        sys.exit(1)

    if mode == "test":
        errors = parse_cargo_test_output(out, err)
    else:
        errors = parse_cargo_json_diagnostics(out, err)

    if code == 0 and not errors:
        print(json.dumps({"status": "success", "mode": mode}, indent=2))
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

#!/usr/bin/env python3
import os
import sys
import time
import subprocess
import json
import re

from ngpowers.quality.triage_args import extract_work_dir_arg, resolve_work_dir

def run_command(cmd, cwd=None):
    try:
        env = os.environ.copy()
        env["PAGER"] = "cat"
        res = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        return res.returncode, res.stdout, res.stderr
    except subprocess.TimeoutExpired as e:
        return -1, "", f"Timeout expired: {e}"
    except Exception as e:
        return -1, "", f"Execution error: {e}"

def parse_go_build(stdout, stderr):
    errors = []
    combined = stderr + "\n" + stdout
    lines = combined.splitlines()
    pattern = re.compile(r"^((?:[a-zA-Z]:)?[^:\s]+):(\d+):(?:\d+:)?\s*(.+)$")
    for line in lines:
        m = pattern.match(line.strip())
        if m:
            file_path, line_num, msg = m.groups()
            if file_path.startswith("#") or "go: downloading" in line:
                continue
            errors.append({
                "file": file_path,
                "line": int(line_num),
                "message": msg.strip()
            })
    return errors

def parse_go_lint(stdout, stderr):
    errors = []
    combined = stdout + "\n" + stderr
    lines = combined.splitlines()
    pattern = re.compile(r"^((?:[a-zA-Z]:)?[^:\s]+):(\d+):(?:\d+:)?\s*(.+)$")
    for line in lines:
        m = pattern.match(line.strip())
        if m:
            file_path, line_num, msg = m.groups()
            errors.append({
                "file": file_path,
                "line": int(line_num),
                "message": msg.strip()
            })
    return errors

def _strip_leading_passthrough_sep(args):
    items = list(args)
    if items and items[0] == "--":
        return items[1:]
    return items


def parse_go_test(stdout, stderr):
    errors = []
    combined = stdout + "\n" + stderr
    lines = combined.splitlines()
    
    test_fail_pattern = re.compile(r"^--- FAIL:\s+(\S+)")
    file_err_pattern = re.compile(r"^\s+((?:[a-zA-Z]:)?[^:\s]+_test\.go):(\d+):\s*(.+)$")
    
    i = 0
    while i < len(lines):
        line = lines[i]
        m_fail = test_fail_pattern.match(line.strip())
        if m_fail:
            current_test = m_fail.group(1)
            j = i + 1
            test_msgs = []
            file_path = "unknown"
            line_num = 0
            while j < len(lines):
                next_line = lines[j]
                if next_line.startswith("---") or next_line.startswith("FAIL") or next_line.startswith("=== RUN"):
                    break
                m_err = file_err_pattern.match(next_line)
                if m_err:
                    file_path, line_num_str, msg = m_err.groups()
                    line_num = int(line_num_str)
                    test_msgs.append(msg.strip())
                elif next_line.strip() and not next_line.startswith("    "):
                    test_msgs.append(next_line.strip())
                j += 1
            
            msg = " | ".join(test_msgs) if test_msgs else "Test failed"
            errors.append({
                "file": file_path,
                "line": line_num,
                "message": f"Test {current_test} failed: {msg}"
            })
            i = j - 1
        i += 1
        
    if "WARNING: DATA RACE" in combined:
        race_detail = "Data race detected"
        race_file = "unknown"
        race_line = 0
        race_frame_pattern = re.compile(r"^\s+((?:[a-zA-Z]:)?[^\s:]+\.go):(\d+)")
        race_idx = next((idx for idx, ln in enumerate(lines) if "WARNING: DATA RACE" in ln), -1)
        if race_idx >= 0:
            for ln in lines[race_idx + 1 :]:
                stripped = ln.strip()
                if not stripped:
                    continue
                if stripped.startswith(("Write at ", "Read at ", "Previous write at ", "Previous read at ")):
                    race_detail = stripped
                    break
            for ln in lines[race_idx + 1 :]:
                m_rf = race_frame_pattern.match(ln)
                if m_rf:
                    cand_file, cand_line = m_rf.groups()
                    norm_cand = cand_file.replace("\\", "/")
                    if not norm_cand.startswith("/usr") and "go/src" not in norm_cand:
                        race_file = cand_file
                        race_line = int(cand_line)
                        break
        errors = [
            e for e in errors
            if not (e.get("file") == "unknown" and e.get("line") == 0 and str(e.get("message", "")).endswith(": Test failed"))
        ]
        errors.insert(0, {
            "file": race_file,
            "line": race_line,
            "message": f"WARNING: DATA RACE ({race_detail})",
        })

    if "panic:" in combined:
        panic_pattern = re.compile(r"panic:\s+(.+)")
        m_panic = panic_pattern.search(combined)
        if m_panic:
            msg = m_panic.group(1)
            file_path = "unknown"
            line_num = 0
            trace_pattern = re.compile(r"^\s+((?:[a-zA-Z]:)?[^\s:]+):(\d+)")
            for line in lines:
                m_trace = trace_pattern.match(line)
                if m_trace:
                    file_path, line_num_str = m_trace.groups()
                    line_num = int(line_num_str)
                    if not file_path.startswith("/usr") and "go/src" not in file_path:
                        break
            errors.append({
                "file": file_path,
                "line": line_num,
                "message": f"Panic: {msg}"
            })
            
    if not errors and ("FAIL" in combined or "exit status" in combined):
        errors.append({
            "file": "unknown",
            "line": 0,
            "message": "Go test execution failed. See logs."
        })
        
    return errors

def build_go_build_command(extra_args):
    build_args = _strip_leading_passthrough_sep(extra_args)
    return ["go", "build"] + build_args if build_args else ["go", "build", "./..."]


def build_go_lint_command(extra_args):
    lint_args = _strip_leading_passthrough_sep(extra_args)
    return ["golangci-lint", "run"] + lint_args


def build_go_test_command(extra_args, with_coverage=False, project_root=None):
    cleaned = []
    use_cov = bool(with_coverage) or os.environ.get("NGPOWERS_WITH_COVERAGE") == "1"
    for arg in _strip_leading_passthrough_sep(extra_args):
        if arg == "--with-coverage":
            use_cov = True
        else:
            cleaned.append(arg)
    cleaned = _strip_leading_passthrough_sep(cleaned)

    has_coverprofile = any(a.startswith("-coverprofile") for a in cleaned)
    cov_args = []
    if use_cov and not has_coverprofile:
        root_dir = os.path.abspath(project_root or os.getcwd())
        cov_dir = os.path.join(root_dir, ".ngpowers", "cache", "coverage")
        os.makedirs(cov_dir, exist_ok=True)
        cov_file = os.path.join(cov_dir, "coverage.out").replace("\\", "/")
        cov_args = [f"-coverprofile={cov_file}"]

    target_args = cleaned if cleaned else ["./..."]
    return ["go", "test", "-cover"] + cov_args + target_args if use_cov or not cleaned else ["go", "test"] + cov_args + target_args


def main():
    usage = "usage: ngpowers triage-go [build|lint|test] [--dir DIR] [--with-coverage] [-- extra_args...]"
    raw_argv = sys.argv[1:]
    if not raw_argv:
        print(usage)
        sys.exit(1)
    before_sep = raw_argv[: raw_argv.index("--")] if "--" in raw_argv else raw_argv
    if "-h" in before_sep or "--help" in before_sep:
        print(usage)
        sys.exit(0)

    try:
        raw_dir, remaining = extract_work_dir_arg(raw_argv)
        work_dir = resolve_work_dir(raw_dir)
    except ValueError as exc:
        print(json.dumps({"status": "error", "message": str(exc)}, indent=2))
        sys.exit(1)

    if not remaining:
        print(usage)
        sys.exit(1)

    mode = remaining[0].lower()
    extra_args = remaining[1:]

    if mode == "build":
        cmd = build_go_build_command(extra_args)
        code, out, err = run_command(cmd, cwd=work_dir)
        errors = parse_go_build(out, err)
    elif mode == "lint":
        cmd = build_go_lint_command(extra_args)
        code, out, err = run_command(cmd, cwd=work_dir)
        errors = parse_go_lint(out, err)
    elif mode == "test":
        cmd = build_go_test_command(extra_args, project_root=work_dir)
        t0 = time.monotonic()
        code, out, err = run_command(cmd, cwd=work_dir)
        dur_ms = int((time.monotonic() - t0) * 1000)
        errors = parse_go_test(out, err)
        try:
            from ngpowers.core.state_db import record_triage_test_outcome
            ok = (code == 0 and not errors)
            record_triage_test_outcome(work_dir, "go:test", "passed" if ok else "failed", tier="unit", duration_ms=dur_ms)
            if not ok:
                for e_item in errors[:10]:
                    m_tn = re.match(r"Test\s+(\S+)\s+failed:", str(e_item.get("message") or ""))
                    if m_tn:
                        record_triage_test_outcome(work_dir, f"go:{m_tn.group(1)}", "failed", tier="unit", duration_ms=dur_ms)
        except Exception:
            pass
    else:
        print(f"Unknown mode: {mode}")
        sys.exit(1)
        
    if code == 0 and not errors:
        print(json.dumps({"status": "success"}, indent=2))
        sys.exit(0)
    else:
        top_errors = errors[:3]
        result = {
            "status": "failed",
            "error_count": len(errors),
            "errors": top_errors
        }
        print(json.dumps(result, indent=2))
        print("\n--- ERROR SUMMARY ---")
        for idx, err_item in enumerate(top_errors):
            print(f"{idx+1}. {err_item['file']}:{err_item['line']} - {err_item['message']}")
        if len(errors) > 3:
            print(f"... and {len(errors) - 3} more errors.")
        sys.exit(1)

if __name__ == "__main__":
    main()

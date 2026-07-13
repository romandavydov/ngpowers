#!/usr/bin/env python3
import subprocess
import sys
import json
import re
import os

def run_command(cmd, cwd=None):
    try:
        env = os.environ.copy()
        env["PAGER"] = "cat"
        res = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, encoding='utf-8', errors='ignore', timeout=300)
        return res.returncode, res.stdout, res.stderr
    except subprocess.TimeoutExpired as e:
        return -1, "", f"Timeout expired: {e}"
    except Exception as e:
        return -1, "", f"Execution error: {e}"

def parse_playwright_errors(stdout, stderr, code=1):
    errors = []
    combined = stdout + "\n" + stderr
    lines = combined.splitlines()
    
    playwright_pattern = re.compile(r"^\s*\d+\)\s+\[([^\]]+)\]\s+›\s+([^:]+):(\d+):(\d+)\s+›\s+(.+)$")
    
    i = 0
    while i < len(lines):
        line = lines[i]
        m = playwright_pattern.match(line)
        if m:
            browser, file_path, line_num, col, test_name = m.groups()
            j = i + 1
            err_msgs = []
            while j < len(lines):
                next_line = lines[j]
                if playwright_pattern.match(next_line) or next_line.startswith("  Slow test") or next_line.strip().startswith("===="):
                    break
                if next_line.strip():
                    err_msgs.append(next_line.strip())
                j += 1
            
            msg = " | ".join(err_msgs[:4])
            errors.append({
                "file": file_path,
                "line": int(line_num),
                "message": f"[{browser}] {test_name}: {msg}"
            })
            i = j - 1
        i += 1
        
    if not errors and code != 0 and ("failed" in combined.lower() or "error" in combined.lower()):
        errors.append({
            "file": "unknown",
            "line": 0,
            "message": "Playwright test run failed. Verify browser installation or config."
        })
        
    return errors

def parse_go_test_errors(stdout, stderr):
    # Re-use logic from go test parser
    errors = []
    combined = stdout + "\n" + stderr
    lines = combined.splitlines()
    
    test_fail_pattern = re.compile(r"^--- FAIL:\s+(\w+)")
    file_err_pattern = re.compile(r"^\s+([^:\s]+_test\.go):(\d+):\s*(.+)$")
    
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
    return errors

def main():
    if len(sys.argv) < 2:
        print("Usage: python triage_qa.py [playwright|go-test] [extra_args...]")
        sys.exit(1)
        
    mode = sys.argv[1].lower()
    extra_args = sys.argv[2:]
    
    if mode == "playwright":
        npx_cmd = "npx.cmd" if sys.platform == "win32" else "npx"
        cmd = [npx_cmd, "playwright", "test"] + extra_args
        code, out, err = run_command(cmd)
        errors = parse_playwright_errors(out, err, code)
    elif mode == "go-test":
        cmd = ["go", "test"] + extra_args if extra_args else ["go", "test", "./..."]
        code, out, err = run_command(cmd)
        errors = parse_go_test_errors(out, err)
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

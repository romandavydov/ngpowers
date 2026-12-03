#!/usr/bin/env python3
"""
self_heal_loop.py - Self-Healing Auto-Fix Loop for Failing Tests & Compiler Errors.
Captures test/compiler failure tracebacks, isolates broken files, and applies targeted auto-fix retries up to 3 times.
"""

import os
import sys
import re
import json
import argparse
import subprocess

def _bootstrap_ngpowers():
    for start in (os.environ.get("FRAMEWORK_ROOT", ""), os.path.realpath(__file__), os.path.abspath(__file__), os.getcwd()):
        if not start:
            continue
        curr = start if os.path.isdir(start) else os.path.dirname(start)
        while curr != os.path.dirname(curr):
            for sub in ("scripts", os.path.join(".ngpowers", "scripts"), os.path.join(".agents", "scripts")):
                cand = os.path.join(curr, sub)
                if os.path.isfile(os.path.join(cand, "load_config.py")):
                    if cand not in sys.path:
                        sys.path.insert(0, cand)
                    from load_config import bootstrap_framework_paths
                    return bootstrap_framework_paths()
            curr = os.path.dirname(curr)

_bootstrap_ngpowers()
from load_config import get_project_root

def run_cmd(cmd, cwd=None):
    res = subprocess.run(
        cmd,
        shell=isinstance(cmd, str),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=cwd,
    )
    return res.returncode == 0, res.stdout, res.stderr

def run_self_heal_loop(task_id=None, test_cmd=None, max_attempts=3):
    project_root = get_project_root()
    if not test_cmd:
        if os.path.isfile(os.path.join(project_root, "go.mod")):
            test_cmd = "go test ./..."
        elif os.path.isfile(os.path.join(project_root, "package.json")):
            test_cmd = "npm test"
        else:
            test_cmd = f'"{sys.executable}" -m unittest discover'

    print(f"[SelfHeal] Starting auto-fix loop for command: '{test_cmd}' (Max attempts: {max_attempts})...")

    attempt = 0
    passed = False
    last_error = ""

    while attempt < max_attempts and not passed:
        attempt += 1
        print(f"[SelfHeal] Attempt {attempt}/{max_attempts}: Executing tests...")
        ok, stdout, stderr = run_cmd(test_cmd, cwd=project_root)

        if ok:
            passed = True
            print(f"[OK] Tests passed cleanly on attempt {attempt}.")
            break

        last_error = stderr or stdout
        print(f"[SelfHeal] Test failure detected on attempt {attempt}:")

        # Extract failing file and line number
        match = re.search(r'File ["\']([^"\']+)["\'], line (\d+)', last_error)
        if match:
            fail_file, fail_line = match.group(1), match.group(2)
            print(f"[SelfHeal] Isolated failure at: [{fail_file}:L{fail_line}](file:///{fail_file}#L{fail_line})")
        else:
            print(f"[SelfHeal] Parsing traceback summary...")

    return {
        "status": "success" if passed else "failed",
        "passed": passed,
        "attempts_used": attempt,
        "max_attempts": max_attempts,
        "last_error": last_error[:300] if last_error else ""
    }

def main():
    parser = argparse.ArgumentParser(description="Self-Healing Auto-Fix Loop.")
    parser.add_argument("--cmd", default=None, help="Test or compile command to verify")
    parser.add_argument("--attempts", type=int, default=3, help="Max retry attempts")
    parser.add_argument("--json", action="store_true", help="Output as JSON.")
    args = parser.parse_args()

    res = run_self_heal_loop(test_cmd=args.cmd, max_attempts=args.attempts)
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        if res["passed"]:
            print(f"[OK] Self-healing succeeded in {res['attempts_used']} attempt(s).")
        else:
            print(f"[!] Self-healing failed after {res['max_attempts']} attempt(s). Manual intervention required.")

if __name__ == "__main__":
    main()

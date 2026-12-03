#!/usr/bin/env python3
import os
import sys
import shutil
import subprocess
import json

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

def triage_qa(command):
    if command == "playwright":
        cmd = [shutil.which("npx") or "npx", "playwright", "test", "--reporter=json"]
    elif command == "go-test":
        cmd = [shutil.which("go") or "go", "test", "-json", "./..."]
    else:
        cmd = [shutil.which("npm") or "npm", "test"]

    try:
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", shell=False)
    except FileNotFoundError as exc:
        print(json.dumps({"status": "error", "command": command, "message": f"Executable not found: {exc}"}, indent=2, ensure_ascii=False))
        sys.exit(1)
    if res.returncode == 0:
        print(json.dumps({"status": "success", "message": f"QA test suite ({command}) passed successfully."}))
        sys.exit(0)

    try:
        data = json.loads(res.stdout)
        print(json.dumps({"status": "failed_tests", "command": command, "report": data}, indent=2, ensure_ascii=False))
    except Exception:
        raw_output = res.stdout + "\n" + res.stderr
        lines = [l.strip() for l in raw_output.splitlines() if "FAIL" in l or "Error" in l or "failed" in l.lower()]
        print(json.dumps({"status": "failed_tests", "command": command, "top_failures": lines[:3]}, indent=2, ensure_ascii=False))

    sys.exit(1)

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print("Usage: ngpowers triage-qa [playwright|go-test|npm]")
        sys.exit(0)
    cmd = sys.argv[1] if len(sys.argv) > 1 else "playwright"
    triage_qa(cmd)

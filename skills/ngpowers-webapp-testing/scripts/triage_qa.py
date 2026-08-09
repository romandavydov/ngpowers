#!/usr/bin/env python3
import os
import sys

# Dynamic project root & root scripts path resolution
_script_dir = os.path.dirname(os.path.abspath(__file__))
_curr = _script_dir
_project_root = None
while _curr != os.path.dirname(_curr):
    if os.path.exists(os.path.join(_curr, '.git')):
        _project_root = _curr
        break
    _curr = os.path.dirname(_curr)
if not _project_root:
    _project_root = os.path.abspath(os.path.join(_script_dir, '..', '..', '..'))

_root_scripts = os.path.join(_project_root, 'scripts')
if os.path.exists(_root_scripts) and _root_scripts not in sys.path:
    sys.path.insert(0, _root_scripts)
import sys
import subprocess
import json

def triage_qa(command):
    if command == "playwright":
        cmd = ["npx", "playwright", "test", "--reporter=json"]
    elif command == "go-test":
        cmd = ["go", "test", "-json", "./..."]
    else:
        cmd = ["npm", "test"]

    res = subprocess.run(cmd, capture_output=True, text=True, shell=True)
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
    cmd = sys.argv[1] if len(sys.argv) > 1 else "playwright"
    triage_qa(cmd)

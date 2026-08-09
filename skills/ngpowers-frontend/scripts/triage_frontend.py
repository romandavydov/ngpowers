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
import re

def triage_frontend(command):
    if command == "build":
        cmd = ["npm", "run", "build"]
    elif command == "lint":
        cmd = ["npm", "run", "lint"]
    else:
        print(json.dumps({"status": "error", "message": f"Unknown command: {command}"}))
        sys.exit(1)

    res = subprocess.run(cmd, capture_output=True, text=True, shell=True)
    if res.returncode == 0:
        print(json.dumps({"status": "success", "message": f"Frontend {command} passed successfully."}))
        sys.exit(0)

    # Filter top errors from output
    raw_output = res.stdout + "\n" + res.stderr
    lines = raw_output.splitlines()
    error_lines = [l.strip() for l in lines if "error" in l.lower() or "failed" in l.lower() or "err!" in l.lower()]
    
    top_errors = error_lines[:3] if error_lines else [lines[-1] if lines else "Build/Lint Failed"]

    print(json.dumps({
        "status": "error",
        "command": command,
        "summary": "Frontend build/lint errors detected.",
        "top_errors": top_errors
    }, indent=2, ensure_ascii=False))
    sys.exit(1)

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "build"
    triage_frontend(cmd)

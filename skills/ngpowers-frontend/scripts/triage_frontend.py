#!/usr/bin/env python3
import os
import sys
import subprocess
import json
import re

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

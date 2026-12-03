#!/usr/bin/env python3
import os
import sys
import shutil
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

def _has_npm_script(script_name):
    pkg_path = os.path.join(os.getcwd(), "package.json")
    if not os.path.isfile(pkg_path):
        return False
    try:
        with open(pkg_path, "r", encoding="utf-8") as f:
            pkg = json.load(f)
        return isinstance(pkg.get("scripts"), dict) and script_name in pkg["scripts"]
    except (OSError, json.JSONDecodeError):
        return False


def triage_frontend(command):
    npm_bin = shutil.which("npm") or "npm"
    npx_bin = shutil.which("npx") or "npx"
    if command == "build":
        cmd = [npm_bin, "run", "build"]
    elif command == "lint":
        cmd = [npm_bin, "run", "lint"]
    elif command == "typecheck":
        if _has_npm_script("typecheck"):
            cmd = [npm_bin, "run", "typecheck"]
        else:
            cmd = [npx_bin, "tsc", "--noEmit"]
    else:
        print(json.dumps({"status": "error", "message": f"Unknown command: {command}"}))
        sys.exit(1)

    try:
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", shell=False)
    except FileNotFoundError as exc:
        print(json.dumps({"status": "error", "command": command, "message": f"Executable not found: {exc}"}, indent=2, ensure_ascii=False))
        sys.exit(1)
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
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print("Usage: ngpowers triage-frontend [build|typecheck|lint]")
        sys.exit(0)
    cmd = sys.argv[1] if len(sys.argv) > 1 else "build"
    triage_frontend(cmd)

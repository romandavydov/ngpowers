#!/usr/bin/env python3
"""
triage_security.py - Security Triage Wrapper (gosec, govulncheck, npm-audit, trivy, owasp-scan).
Executes security scanners without unsafe shell interpolation and returns compact JSON output.
"""

import os
import sys
import json
import shutil
import subprocess
from typing import Dict, List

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


COMMAND_MAP: Dict[str, List[str]] = {
    "gosec": ["gosec", "-fmt=json", "./..."],
    "govulncheck": ["govulncheck", "-json", "./..."],
    "npm-audit": ["npm", "audit", "--json"],
    "trivy": ["trivy", "fs", "--format", "json", "--scanners", "vuln,secret,misconfig", "."],
}


def _resolve_executable(cmd_list: List[str]) -> List[str]:
    """Resolves executable path cross-platform (including .cmd/.exe on Windows) without shell=True."""
    exe = shutil.which(cmd_list[0])
    if exe:
        return [exe] + cmd_list[1:]
    return cmd_list


def triage_security(command: str = "gosec") -> None:
    if command in ("owasp-scan", "ciso"):
        try:
            from security_owasp_scan import scan_owasp_security
            res = scan_owasp_security()
            print(json.dumps(res, indent=2, ensure_ascii=False))
            sys.exit(1 if res.get("verdict") == "BLOCKED" else 0)
        except Exception as exc:
            print(json.dumps({"status": "error", "command": command, "message": str(exc)}, ensure_ascii=False))
            sys.exit(1)

    base_cmd = COMMAND_MAP.get(command, ["gosec", "-fmt=json", "./..."])
    resolved_cmd = _resolve_executable(base_cmd)

    try:
        res = subprocess.run(
            resolved_cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
        )
    except FileNotFoundError:
        print(
            json.dumps(
                {
                    "status": "tool_not_installed",
                    "command": command,
                    "message": f"Scanner binary '{base_cmd[0]}' is not installed or not in PATH.",
                },
                indent=2,
                ensure_ascii=False,
            )
        )
        sys.exit(0)

    if res.returncode == 0:
        print(
            json.dumps(
                {
                    "status": "success",
                    "command": command,
                    "message": f"Security audit ({command}) passed with 0 vulnerabilities.",
                },
                ensure_ascii=False,
            )
        )
        sys.exit(0)

    try:
        data = json.loads(res.stdout)
        print(
            json.dumps(
                {"status": "vulnerabilities_found", "command": command, "details": data},
                indent=2,
                ensure_ascii=False,
            )
        )
    except Exception:
        raw_output = (res.stdout or "") + "\n" + (res.stderr or "")
        lines = [line.strip() for line in raw_output.splitlines() if line.strip()]
        top_vulns = lines[:10]
        print(
            json.dumps(
                {"status": "vulnerabilities_found", "command": command, "top_findings": top_vulns},
                indent=2,
                ensure_ascii=False,
            )
        )

    sys.exit(1)


if __name__ == "__main__":
    target_cmd = sys.argv[1] if len(sys.argv) > 1 else "gosec"
    triage_security(target_cmd)

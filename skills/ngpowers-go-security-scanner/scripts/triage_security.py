#!/usr/bin/env python3
import sys
import subprocess
import json

def triage_security(command):
    if command == "gosec":
        cmd = ["gosec", "-fmt=json", "./..."]
    elif command == "npm-audit":
        cmd = ["npm", "audit", "--json"]
    elif command == "trivy":
        cmd = ["trivy", "fs", "--format", "json", "."]
    else:
        cmd = ["gosec", "./..."]

    res = subprocess.run(cmd, capture_output=True, text=True, shell=True)
    
    if res.returncode == 0:
        print(json.dumps({"status": "success", "message": f"Security audit ({command}) passed with 0 vulnerabilities."}))
        sys.exit(0)

    try:
        data = json.loads(res.stdout)
        print(json.dumps({"status": "vulnerabilities_found", "command": command, "details": data}, indent=2, ensure_ascii=False))
    except Exception:
        raw_output = res.stdout + "\n" + res.stderr
        lines = [l.strip() for l in raw_output.splitlines() if l.strip()]
        top_vulns = lines[:5]
        print(json.dumps({"status": "vulnerabilities_found", "command": command, "top_findings": top_vulns}, indent=2, ensure_ascii=False))

    sys.exit(1)

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "gosec"
    triage_security(cmd)

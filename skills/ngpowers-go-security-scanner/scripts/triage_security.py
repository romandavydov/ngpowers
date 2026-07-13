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
        res = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=200)
        return res.returncode, res.stdout, res.stderr
    except subprocess.TimeoutExpired as e:
        return -1, "", f"Timeout expired: {e}"
    except Exception as e:
        return -1, "", f"Execution error: {e}"

def parse_gosec(stdout, stderr):
    errors = []
    try:
        data = json.loads(stdout)
        issues = data.get("Issues", [])
        for issue in issues:
            sev = issue.get("severity", "LOW").upper()
            if sev in ["HIGH", "CRITICAL"]:
                errors.append({
                    "file": issue.get("file", "unknown"),
                    "line": int(issue.get("line", 0)),
                    "message": f"[{sev}] Rule {issue.get('rule_id')}: {issue.get('details')}"
                })
    except Exception:
        combined = stdout + "\n" + stderr
        for line in combined.splitlines():
            if "[HIGH]" in line or "[CRITICAL]" in line:
                errors.append({
                    "file": "unknown",
                    "line": 0,
                    "message": line.strip()
                })
    return errors

def parse_npm_audit(stdout, stderr):
    errors = []
    try:
        data = json.loads(stdout)
        vulns = data.get("vulnerabilities", {})
        for name, info in vulns.items():
            sev = info.get("severity", "low").upper()
            if sev in ["HIGH", "CRITICAL"]:
                via = info.get("via", [])
                via_desc = via[0] if isinstance(via, list) and via else {}
                title = via_desc.get("title") if isinstance(via_desc, dict) else str(via_desc)
                errors.append({
                    "file": "package.json",
                    "line": 0,
                    "message": f"[{sev}] Dependency {name}: {title or 'vulnerability found'}"
                })
    except Exception:
        combined = stdout + "\n" + stderr
        for line in combined.splitlines():
            if "high" in line.lower() or "critical" in line.lower():
                errors.append({
                    "file": "package.json",
                    "line": 0,
                    "message": line.strip()
                })
    return errors

def parse_trivy(stdout, stderr):
    errors = []
    combined = stdout + "\n" + stderr
    lines = combined.splitlines()
    for line in lines:
        if "HIGH" in line or "CRITICAL" in line:
            parts = [p.strip() for p in line.split("|") if p.strip()]
            if len(parts) >= 4:
                errors.append({
                    "file": parts[0], # Library/Package name
                    "line": 0,
                    "message": f"[{parts[2]}] {parts[1]} - Installed: {parts[3]}" # Severity CVE - Version
                })
            else:
                errors.append({
                    "file": "Dockerfile",
                    "line": 0,
                    "message": line.strip()
                })
    return errors

def main():
    if len(sys.argv) < 2:
        print("Usage: python triage_security.py [gosec|npm-audit|trivy] [extra_args...]")
        sys.exit(1)
        
    mode = sys.argv[1].lower()
    extra_args = sys.argv[2:]
    
    if mode == "gosec":
        cmd = ["gosec", "-fmt=json", "./..."] + extra_args
        code, out, err = run_command(cmd)
        errors = parse_gosec(out, err)
    elif mode == "npm-audit":
        cmd = ["npm", "audit", "--json"] + extra_args
        cwd = None
        for root, dirs, files in os.walk("."):
            if "package.json" in files and "node_modules" not in root and ".git" not in root and ".NGPowers" not in root and ".agents" not in root:
                cwd = root
                break
        code, out, err = run_command(cmd, cwd=cwd)
        errors = parse_npm_audit(out, err)
    elif mode == "trivy":
        cmd = ["trivy", "image", "--severity", "HIGH,CRITICAL"] + extra_args
        code, out, err = run_command(cmd)
        errors = parse_trivy(out, err)
    else:
        print(f"Unknown mode: {mode}")
        sys.exit(1)
        
    if not errors:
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
            print(f"{idx+1}. {err_item['file']} - {err_item['message']}")
        if len(errors) > 3:
            print(f"... and {len(errors) - 3} more vulnerabilities.")
        sys.exit(1)

if __name__ == "__main__":
    main()


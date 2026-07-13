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
        use_shell = os.name == "nt"
        res = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=180, shell=use_shell)
        return res.returncode, res.stdout, res.stderr
    except subprocess.TimeoutExpired as e:
        return -1, "", f"Timeout expired: {e}"
    except Exception as e:
        return -1, "", f"Execution error: {e}"

def parse_frontend_errors(stdout, stderr):
    errors = []
    combined = stdout + "\n" + stderr
    lines = combined.splitlines()
    
    current_file = None
    file_path_pattern = re.compile(r"^([a-zA-Z]:\\[^\s]+|\/[^\s]+)$")
    eslint_line_pattern = re.compile(r"^\s*(\d+):(\d+)\s+(error|warning)\s+(.+)$")
    nextjs_pattern = re.compile(r"^(\.?\/[^\s]+):(\d+):(\d+)\s*(.*)$")
    
    for i, line in enumerate(lines):
        clean_line = line.strip()
        
        m_next = nextjs_pattern.match(clean_line)
        if m_next:
            file_path, line_num, col, msg = m_next.groups()
            if not msg and i + 1 < len(lines):
                msg = lines[i+1].strip()
            errors.append({
                "file": file_path,
                "line": int(line_num),
                "message": msg
            })
            continue
            
        m_file = file_path_pattern.match(clean_line)
        if m_file and not clean_line.endswith(".js") and not clean_line.endswith(":") and "npm" not in clean_line.lower() and "node" not in clean_line.lower():
            current_file = clean_line
            continue
            
        if current_file:
            m_es = eslint_line_pattern.match(line)
            if m_es:
                line_num, col, severity, msg = m_es.groups()
                errors.append({
                    "file": current_file,
                    "line": int(line_num),
                    "message": f"{severity.upper()}: {msg.strip()}"
                })
                
    if not errors:
        for line in lines:
            if "error" in line.lower() and "npm err" not in line.lower() and "elided" not in line.lower() and "node_modules" not in line.lower():
                errors.append({
                    "file": "unknown",
                    "line": 0,
                    "message": line.strip()
                })
                if len(errors) >= 3:
                    break
                    
    return errors

def main():
    if len(sys.argv) < 2:
        print("Usage: python triage_frontend.py [build|lint] [extra_args...]")
        sys.exit(1)
        
    mode = sys.argv[1].lower()
    extra_args = sys.argv[2:]
    
    cwd = None
    if os.path.exists("package.json"):
        cwd = os.getcwd()
    else:
        for root, dirs, files in os.walk("."):
            if "package.json" in files and "node_modules" not in root and ".git" not in root and ".NGPowers" not in root and ".agents" not in root:
                cwd = root
                break
        
    if mode == "build":
        cmd = ["npm", "run", "build"] + extra_args
        code, out, err = run_command(cmd, cwd=cwd)
        errors = parse_frontend_errors(out, err)
    elif mode == "lint":
        cmd = ["npm", "run", "lint"] + extra_args
        code, out, err = run_command(cmd, cwd=cwd)
        errors = parse_frontend_errors(out, err)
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


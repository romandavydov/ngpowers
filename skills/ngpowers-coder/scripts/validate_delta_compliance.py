#!/usr/bin/env python3
"""
validate_delta_compliance.py - Scope Creep & Delta Compliance Guard.
Verifies that files modified during coding strictly match the [ADDED] and [MODIFIED] lists declared in prd.md.
"""

import os
import sys
import re
import json
import subprocess
import argparse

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
from load_config import get_project_root, bootstrap_framework_paths
from state_db import StateDB, resolve_db_path

def run_cmd(cmd, cwd=None):
    res = subprocess.run(cmd, shell=True, capture_output=True, text=True, cwd=cwd)
    if res.returncode != 0:
        return False, res.stdout, res.stderr
    return True, res.stdout, res.stderr

def parse_declared_files_from_prd(prd_path):
    declared = set()
    if not os.path.exists(prd_path):
        return declared

    with open(prd_path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            if "[ADDED]" in line or "[MODIFIED]" in line:
                # Extract filepath inside Markdown link [file.ext](file:///path) or raw path
                match = re.search(r'\[([^\]]+)\]\((?:file:///)?([^\)]+)\)', line)
                if match:
                    declared.add(os.path.normpath(match.group(2)).replace("\\", "/"))
                else:
                    # Fallback raw line extraction
                    clean = re.sub(r'-\s*\*?\*?\[(ADDED|MODIFIED)\]\*?\*?', '', line).strip()
                    if clean:
                        declared.add(os.path.normpath(clean).replace("\\", "/"))
    return declared

def get_actual_git_modified_files(project_root):
    success, stdout, _ = run_cmd("git status --porcelain", cwd=project_root)
    if not success or not stdout:
        return set()

    modified = set()
    ignored_patterns = (
        ".ngpowers/", ".agents/", "state.db", "task.md", "walkthrough.md",
        "prd.md", "purpose.md", "sdlc_report_", "sdlc_dashboard.html"
    )

    for line in stdout.strip().splitlines():
        if len(line) > 3:
            file_path = line[3:].strip().replace("\\", "/")
            if not any(pattern in file_path for pattern in ignored_patterns):
                modified.add(file_path)

    return modified

def validate_delta_compliance(task_id, project_root=None, db_path=None):
    if not project_root:
        project_root = get_project_root()
    if not db_path:
        db_path = resolve_db_path()

    db = StateDB(db_path)
    res = db.get_artifact_dir(task_id)

    if res.get("status") != "success":
        return {
            "status": "error",
            "passed": False,
            "message": f"Artifact directory not registered in state.db for task {task_id}"
        }

    artifact_rel = res["artifact_dir"]
    prd_path = os.path.join(project_root, artifact_rel, "prd.md")

    declared_files = parse_declared_files_from_prd(prd_path)
    actual_modified = get_actual_git_modified_files(project_root)

    # Allow test files, generated code, and component subpackages automatically
    declared_dirs = {os.path.dirname(d) for d in declared_files if os.path.dirname(d)}

    undeclared_changes = []
    for file in actual_modified:
        # 1. Exempt test files & generated mocks/protos
        filename = os.path.basename(file).lower()
        if "test" in filename or filename.endswith("_test.go") or filename.endswith(".test.ts") or filename.endswith(".pb.go") or filename.endswith("_mock.go"):
            continue

        # 2. Check direct declaration or component directory decomposition allowance
        is_declared = False
        file_dir = os.path.dirname(file)

        for decl in declared_files:
            if file in decl or decl in file:
                is_declared = True
                break

        if not is_declared:
            for ddir in declared_dirs:
                if ddir and (file_dir.startswith(ddir) or ddir.startswith(file_dir)):
                    is_declared = True
                    break

        if not is_declared:
            undeclared_changes.append(file)

    if undeclared_changes:
        return {
            "status": "blocked",
            "passed": False,
            "message": f"Scope Creep Warning: Modified files not declared in prd.md ({len(undeclared_changes)} files)",
            "undeclared_files": undeclared_changes,
            "declared_files": list(declared_files)
        }

    return {
        "status": "success",
        "passed": True,
        "message": "Delta compliance check passed: All modified files match prd.md declarations.",
        "declared_count": len(declared_files),
        "actual_count": len(actual_modified)
    }

def main():
    parser = argparse.ArgumentParser(description="Scope Creep & Delta Compliance Guard.")
    parser.add_argument("--task", required=True, help="Task ID to validate delta compliance.")
    parser.add_argument("--json", action="store_true", help="Output result as JSON.")
    args = parser.parse_args()

    res = validate_delta_compliance(args.task)
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        if res.get("passed"):
            print(f"[OK] {res['message']}")
        else:
            print(f"[!] {res['message']}")
            if "undeclared_files" in res:
                print("Undeclared modified files:")
                for f in res["undeclared_files"]:
                    print(f"  * {f}")

if __name__ == "__main__":
    main()

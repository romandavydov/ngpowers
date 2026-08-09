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
import os
import sys
import json
import argparse
import re

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from state_db import StateDB, resolve_db_path

IGNORED_PATTERNS = [
    r"_test\.go$",
    r"\.test\.[jt]sx?$",
    r"\.spec\.[jt]sx?$",
    r"\.pb\.go$",
    r"\.gen\.[jt]s$",
    r"mock_",
    r"_mock\.",
    r"node_modules",
    r"vendor/",
    r"\.git/",
    r"\.ngpowers/"
]

def is_ignored_file(file_path):
    path_norm = file_path.replace("\\", "/")
    for pattern in IGNORED_PATTERNS:
        if re.search(pattern, path_norm, re.IGNORECASE):
            return True
    return False

def parse_delta_specs_from_prd(prd_path):
    if not os.path.exists(prd_path):
        return []

    with open(prd_path, "r", encoding="utf-8") as f:
        content = f.read()

    deltas = []
    # Match patterns like: - **[ADDED]** `[rel/path](file:///...)` — description
    pattern = r"-\s*\*\*\[(ADDED|MODIFIED|REMOVED)\]\*\*\s*`?\[?(.*?)\]?\(?(file:///[^\)\s]+)?\)?`?\s*[—\-:]\s*(.*)"
    for line in content.splitlines():
        match = re.search(pattern, line)
        if match:
            action, file_ref, link, desc = match.groups()
            file_clean = file_ref.strip("`[]")
            if is_ignored_file(file_clean):
                continue
            deltas.append({
                "action": action,
                "file": file_clean,
                "link": link or f"file:///{file_clean}",
                "description": desc.strip()
            })
    return deltas

def find_service_spec(service_dir):
    spec_path = os.path.join(service_dir, "service_spec.md")
    if os.path.exists(spec_path):
        return spec_path
    return None

def sync_service_spec(service_dir, deltas):
    spec_path = find_service_spec(service_dir)
    if not spec_path:
        return {
            "status": "warning",
            "passed": True,
            "message": f"service_spec.md not found in {service_dir}. Skipped sync."
        }

    with open(spec_path, "r", encoding="utf-8") as f:
        content = f.read()

    topology_section = re.search(r"(##\s*🧭?\s*2\.\s*Топология[\s\S]*?)(##|\Z)", content)
    if not topology_section:
        return {
            "status": "warning",
            "passed": True,
            "message": f"Topology section 2 not found in {spec_path}."
        }

    topology_text = topology_section.group(1)
    added_count = 0
    new_entries = []

    for item in deltas:
        file_ref = item["file"]
        file_basename = os.path.basename(file_ref)
        if file_basename and file_basename in topology_text:
            continue

        # Format line to insert into topology
        entry = f"* **[{file_ref}]({item['link']})** — {item['description']}"
        new_entries.append(entry)

    if new_entries:
        # Append new entries at the end of Section 2
        sec_end = topology_section.end(1)
        insertion_point = sec_end
        if content[sec_end-2:sec_end] == "\n\n":
            insertion_text = "\n".join(new_entries) + "\n\n"
        else:
            insertion_text = "\n" + "\n".join(new_entries) + "\n\n"

        updated_content = content[:sec_end].rstrip() + "\n" + "\n".join(new_entries) + "\n\n" + content[sec_end:].lstrip()
        with open(spec_path, "w", encoding="utf-8") as f:
            f.write(updated_content)

        return {
            "status": "success",
            "passed": True,
            "updated": True,
            "message": f"Updated {spec_path} with {len(new_entries)} new topology entries.",
            "entries_added": new_entries
        }

    return {
        "status": "success",
        "passed": True,
        "updated": False,
        "message": f"{spec_path} is already up to date."
    }

def main():
    parser = argparse.ArgumentParser(description="NGPowers Living Service Spec Synchronizer")
    parser.add_argument("--task", help="Task ID")
    parser.add_argument("--prd", help="Path to prd.md file")
    parser.add_argument("--service", help="Target service directory")
    parser.add_argument("--db", default=None, help="Path to SQLite database file")

    args = parser.parse_args()
    resolved_db = resolve_db_path(args.db)
    project_root = os.path.abspath(os.path.join(os.path.dirname(resolved_db), ".."))

    prd_file = args.prd
    service_dir = args.service

    if args.task:
        db = StateDB(resolved_db)
        res = db.get_artifact_dir(args.task)
        if res.get("status") == "success":
            task_artifact_dir = os.path.join(project_root, res["artifact_dir"])
            if not prd_file:
                prd_file = os.path.join(task_artifact_dir, "prd.md")
            if not service_dir:
                service_dir = project_root

    if not service_dir:
        service_dir = project_root

    deltas = parse_delta_specs_from_prd(prd_file) if prd_file else []
    result = sync_service_spec(service_dir, deltas)
    print(json.dumps(result, indent=2, ensure_ascii=False))

if __name__ == "__main__":
    main()

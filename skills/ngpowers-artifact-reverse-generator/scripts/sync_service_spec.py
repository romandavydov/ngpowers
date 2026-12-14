#!/usr/bin/env python3
import os
import sys
import json
import argparse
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
from load_config import resolve_project_root_from_db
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

def _match_topology_line(line: str, file_ref: str) -> bool:
    """Matches a topology bullet line targeting `file_ref` without substring collisions on sibling filenames."""
    norm_ref = file_ref.replace("\\", "/").lstrip("/")
    file_basename = os.path.basename(norm_ref)
    if norm_ref and (f"[{norm_ref}]" in line or f"file:///{norm_ref}" in line or f"/{norm_ref})" in line):
        return True
    if file_basename and (f"/{file_basename}" in line or f"[{file_basename}]" in line):
        return True
    return False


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
    topo_lines = topology_text.splitlines()
    entries_added = []
    entries_updated = []
    entries_removed = []

    for item in deltas:
        action = str(item.get("action") or "ADDED").upper()
        file_ref = item["file"]
        formatted_entry = f"* **[{file_ref}]({item['link']})** — {item['description']}"
        match_indices = [idx for idx, ln in enumerate(topo_lines) if _match_topology_line(ln, file_ref)]

        if action == "REMOVED":
            if match_indices:
                removed_set = set(match_indices)
                topo_lines = [ln for idx, ln in enumerate(topo_lines) if idx not in removed_set]
                entries_removed.append(file_ref)
            continue

        if action == "MODIFIED":
            if match_indices:
                first_idx = match_indices[0]
                topo_lines[first_idx] = formatted_entry
                entries_updated.append(formatted_entry)
            else:
                topo_lines.append(formatted_entry)
                entries_added.append(formatted_entry)
            continue

        # ADDED (or default)
        if not match_indices:
            topo_lines.append(formatted_entry)
            entries_added.append(formatted_entry)

    if entries_added or entries_updated or entries_removed:
        sec_start, sec_end = topology_section.start(1), topology_section.end(1)
        new_sec_body = "\n".join(topo_lines).rstrip()
        tail = content[sec_end:].lstrip()
        updated_content = content[:sec_start] + new_sec_body + ("\n\n" + tail if tail else "\n")
        updated_content = re.sub(r"\n{3,}", "\n\n", updated_content).rstrip() + "\n"
        with open(spec_path, "w", encoding="utf-8") as f:
            f.write(updated_content)

        return {
            "status": "success",
            "passed": True,
            "updated": True,
            "message": (
                f"Updated {spec_path}: added={len(entries_added)}, "
                f"updated={len(entries_updated)}, removed={len(entries_removed)}."
            ),
            "entries_added": entries_added,
            "entries_updated": entries_updated,
            "entries_removed": entries_removed,
        }

    return {
        "status": "success",
        "passed": True,
        "updated": False,
        "message": f"{spec_path} is already up to date.",
        "entries_added": [],
        "entries_updated": [],
        "entries_removed": [],
    }

def main():
    parser = argparse.ArgumentParser(description="NGPowers Living Service Spec Synchronizer")
    parser.add_argument("--task", help="Task ID")
    parser.add_argument("--prd", help="Path to prd.md file")
    parser.add_argument("--service", help="Target service directory")
    parser.add_argument("--db", default=None, help="Path to SQLite database file")

    args = parser.parse_args()
    resolved_db = resolve_db_path(args.db)
    project_root = resolve_project_root_from_db(resolved_db)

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

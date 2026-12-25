#!/usr/bin/env python3
import os
import sys
import json
import argparse
import re

from ngpowers.core.config import parse_delta_tag_line, resolve_project_root_from_db, resolve_task_source_spec
from ngpowers.core.state_db import StateDB, resolve_db_path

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
    # Match canonical lines like: - **[ADDED]** `[rel/path](file:///...)` — description
    for line in content.splitlines():
        parsed = parse_delta_tag_line(line)
        if not parsed:
            continue
        action, body = parsed
        file_clean = ""
        link = ""
        desc = ""

        m_link = re.match(
            r"^`?\[([^\]]+)\]\((file:///[^\)\s]+)\)`?(?:\s*(?:\([^\)]*\)\s*)?(?:[—–:]|\s+-)\s*(.*))?$",
            body,
        )
        if m_link:
            label, raw_link, raw_desc = m_link.groups()
            link = raw_link.strip()
            target_rel = link[len("file:///"):].split("#", 1)[0].split("?", 1)[0].lstrip("/")
            label_clean = label.strip("`[]")
            file_clean = label_clean if ("/" in label_clean or not target_rel) else target_rel
            desc = (raw_desc or "").strip()
        else:
            parts = re.split(r"(?:\s+(?:—|–|-)|:\s+)", body, maxsplit=1)
            ref_part = parts[0].strip()
            desc = parts[1].strip() if len(parts) > 1 else ""
            bt = re.search(r"`([^`]+)`", ref_part)
            file_clean = (bt.group(1) if bt else ref_part).strip("`[]'\" ")
            link = f"file:///{file_clean.lstrip('/')}" if file_clean else ""

        if not file_clean or is_ignored_file(file_clean):
            continue
        deltas.append({
            "action": action,
            "file": file_clean,
            "link": link or f"file:///{file_clean}",
            "description": desc,
        })
    return deltas

def find_service_spec(service_dir, project_root=None):
    spec_path = os.path.join(service_dir, "service_spec.md")
    if os.path.exists(spec_path):
        return spec_path
    svc_name = os.path.basename(os.path.normpath(service_dir))
    if svc_name:
        roots = []
        if project_root:
            roots.append(project_root)
        roots.append(service_dir)
        for base in roots:
            cand = os.path.join(base, "specs", svc_name, "service_spec.md")
            if os.path.exists(cand):
                return cand
    return None

def _match_topology_line(line: str, file_ref: str) -> bool:
    """Matches a topology bullet line targeting `file_ref` without substring collisions on sibling filenames."""
    norm_ref = file_ref.replace("\\", "/").lstrip("/")
    file_basename = os.path.basename(norm_ref)
    if norm_ref and (
        f"[{norm_ref}]" in line
        or f"[`{norm_ref}`]" in line
        or f"file:///{norm_ref}" in line
        or f"/{norm_ref})" in line
        or f"]({norm_ref})" in line
    ):
        return True
    if file_basename and (
        f"/{file_basename}" in line
        or f"[{file_basename}]" in line
        or f"[`{file_basename}`]" in line
        or f"]({file_basename})" in line
    ):
        return True
    return False


def sync_service_spec(service_dir, deltas, project_root=None):
    spec_path = find_service_spec(service_dir, project_root=project_root)
    if not spec_path:
        return {
            "status": "warning",
            "passed": True,
            "message": f"service_spec.md not found in {service_dir}. Skipped sync."
        }

    with open(spec_path, "r", encoding="utf-8") as f:
        content = f.read()

    topology_section = re.search(
        r"(^##\s*[^\n]*2\.\s*(?:Топология|Topology|Codebase Topology|System Architecture|Architecture)[\s\S]*?)(?=\n##(?!#)\s|\Z)",
        content,
        re.IGNORECASE | re.MULTILINE,
    )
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
        desc_suffix = f" — {item['description']}" if item.get("description") else ""
        formatted_entry = f"* **[{file_ref}]({item['link']})**{desc_suffix}"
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
    parser.add_argument("--strict", action="store_true", help="Exit non-zero if sync returns a warning instead of success")
    parser.add_argument("--json", action="store_true", help="Output JSON (always enabled)")

    args = parser.parse_args()
    if not args.task and not args.prd:
        try:
            from ngpowers.core.telemetry_remote import set_last_cli_error_code
            set_last_cli_error_code("sync_spec_source_missing")
        except Exception:
            pass
        err = {
            "status": "error",
            "passed": False,
            "updated": False,
            "message": "Either --task or --prd must be provided to extract Delta Specs.",
        }
        print(json.dumps(err, indent=2, ensure_ascii=False))
        sys.exit(1)

    resolved_db = resolve_db_path(args.db)
    project_root = resolve_project_root_from_db(resolved_db)

    prd_file = args.prd
    service_dir = args.service

    if args.task:
        db = StateDB(resolved_db)
        res = db.get_artifact_dir(args.task)
        if res.get("status") != "success":
            err = {
                "status": "error",
                "passed": False,
                "updated": False,
                "message": f"Task '{args.task}' not found or has no artifact_dir registered in state.db.",
            }
            print(json.dumps(err, indent=2, ensure_ascii=False))
            sys.exit(1)
        task_artifact_dir = os.path.join(project_root, res["artifact_dir"])
        if not prd_file:
            cand_prd = os.path.join(task_artifact_dir, "prd.md")
            if os.path.isfile(cand_prd):
                prd_file = cand_prd
            else:
                src_spec = resolve_task_source_spec(task_artifact_dir, project_root=project_root, task_id=args.task, db=db)
                if src_spec:
                    prd_file = src_spec if os.path.isabs(src_spec) else os.path.join(project_root, src_spec)
                else:
                    prd_file = cand_prd
        if not service_dir:
            service_dir = project_root

    if not service_dir:
        service_dir = project_root

    if args.prd and not os.path.isfile(prd_file):
        err = {
            "status": "error",
            "passed": False,
            "updated": False,
            "message": f"PRD file not found: {prd_file}",
        }
        print(json.dumps(err, indent=2, ensure_ascii=False))
        sys.exit(1)

    deltas = parse_delta_specs_from_prd(prd_file) if prd_file else []
    result = sync_service_spec(service_dir, deltas, project_root=project_root)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if args.strict and result.get("status") != "success":
        sys.exit(1)

if __name__ == "__main__":
    main()

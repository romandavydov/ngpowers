#!/usr/bin/env python3
import os
import sys
import json
import argparse
import re
from urllib.parse import unquote, urlparse

from ngpowers.core.config import resolve_project_root_from_db
from ngpowers.core.state_db import StateDB, resolve_db_path

REQUIRED_KEYWORDS = {
    "Delta Specs": [r"1\.1\.\s*.*delta", r"дельта-спецификация", r"delta specs", r"\[added\]", r"\[modified\]"],
    "Architecture Topology & Mermaid": [
        r"2\.\s*архитектура", r"топология", r"взаимодействие компонентов",
        r"2\.\s*(?:system\s+)?architecture", r"topology", r"component\s+interaction",
    ],
    "API Contracts": [
        r"3\.\s*api", r"api-контракты", r"rest api", r"protobuf",
        r"3\.\s*api", r"api\s+contracts",
    ],
    "Database Schema": [
        r"4\.\s*схема базы данных", r"схема бд", r"индексы",
        r"4\.\s*(?:database|db)\s+schema", r"indexes",
    ],
    "FSM / State Machine": [
        r"5\.\s*конечный автомат", r"fsm", r"состояния",
        r"5\.\s*(?:finite\s+state\s+machine|state\s+machine|fsm)", r"states",
    ],
    "Security & Threat Model": [
        r"6\.\s*безопасность", r"модель угроз", r"аутентификация",
        r"6\.\s*security", r"threat\s+model", r"authentication",
    ],
    "QA Invariants": [
        r"7\.\s*инварианты тестирования", r"qa", r"инварианты",
        r"7\.\s*(?:testing|qa)\s+invariants",
    ],
}

FORBIDDEN_PLACEHOLDERS = [
    r"\[Feature ID / Название фичи\]",
    r"\[Миграция DDL\]\(file:///db/migrations/002_add_user_status\.sql\)",
    r"\[Укажите роль\]",
    r"\[Feature ID / Feature Name\]",
    r"\[DDL Migration\]\(file:///db/migrations/002_add_user_status\.sql\)",
    r"\[Specify role\]",
]

def check_file_link(link_str, project_root):
    # Standardize markdown file link parsing
    path_part = link_str.replace("file:///", "").replace("file://", "")
    # Remove line anchors like #L10-L20
    if "#" in path_part:
        path_part = path_part.split("#")[0]
        
    path_part = unquote(path_part)
    
    # If absolute path
    if os.path.isabs(path_part) and os.path.exists(path_part):
        return True
        
    # Relative to project root
    rel_path = os.path.join(project_root, path_part.lstrip("/\\"))
    if os.path.exists(rel_path):
        return True
        
    return False

def validate_prd(file_path, project_root):
    if not os.path.exists(file_path):
        return {"status": "error", "message": f"File not found: {file_path}", "passed": False}

    artifact_dir = os.path.dirname(file_path)
    purpose_file = os.path.join(artifact_dir, "purpose.md")

    if not os.path.exists(purpose_file):
        return {
            "status": "blocked",
            "passed": False,
            "message": f"Phase 0 prerequisite missing: purpose.md not found in {artifact_dir}"
        }

    with open(file_path, "r", encoding="utf-8") as f:
        content = f.read()

    if len(content.strip()) < 150:
        return {"status": "error", "message": "prd.md content is too short (< 150 bytes)", "passed": False}

    from ngpowers.core.template_packs import apply_pack_validation_rules
    eff_keywords, eff_placeholders = apply_pack_validation_rules(
        REQUIRED_KEYWORDS, FORBIDDEN_PLACEHOLDERS, "prd", project_root=project_root
    )

    missing_sections = []
    content_lower = content.lower()

    for sec_name, patterns in eff_keywords.items():
        found = any(re.search(pat, content_lower) for pat in patterns)
        if not found:
            missing_sections.append(sec_name)

    # Check Mermaid diagram
    mermaid_found = bool(re.search(r"```mermaid[\s\S]*?(graph|flowchart|C4Context)[\s\S]*?```", content, re.IGNORECASE))
    if not mermaid_found:
        missing_sections.append("Mermaid C4 Diagram (```mermaid ... ```)")

    found_placeholders = []
    for ph in eff_placeholders:
        if re.search(ph, content, re.IGNORECASE):
            found_placeholders.append(ph)

    # Check Ground Truth links (file:///)
    file_links = re.findall(r"\[.*?\]\((file:///[^\)]+)\)", content)
    broken_links = []
    for link in file_links:
        if not check_file_link(link, project_root):
            broken_links.append(link)

    slop_meta, slop_warnings, slop_issues = {}, [], []
    try:
        from ngpowers.specs.check_doc_slop import evaluate_doc_size_budget, evaluate_doc_slop
        s_meta, s_warn, s_iss = evaluate_doc_slop(file_path, profile="prd", project_root=project_root)
        b_meta, b_warn, b_iss = evaluate_doc_size_budget(file_path, profile="prd", project_root=project_root)
        slop_meta.update(s_meta)
        slop_meta.update(b_meta)
        slop_warnings.extend(s_warn)
        slop_warnings.extend(b_warn)
        slop_issues.extend(s_iss)
        slop_issues.extend(b_iss)
    except Exception:
        pass

    issues = []
    if missing_sections:
        issues.append(f"Missing required sections or diagrams: {', '.join(missing_sections)}")
    if found_placeholders:
        issues.append(f"Unreplaced template placeholders found: {', '.join(found_placeholders)}")
    if broken_links:
        issues.append(f"Broken Ground Truth file links found: {', '.join(broken_links[:3])}")
    issues.extend(slop_issues)

    if issues:
        payload = {
            "status": "blocked",
            "passed": False,
            "message": "Validation failed for prd.md",
            "issues": issues,
            **slop_meta,
        }
        if slop_warnings:
            payload["warnings"] = slop_warnings
        return payload

    payload = {
        "status": "success",
        "passed": True,
        "message": f"prd.md validated successfully: {file_path}",
        **slop_meta,
    }
    if slop_warnings:
        payload["warnings"] = slop_warnings
    return payload

def main():
    parser = argparse.ArgumentParser(description="Phase 1 prd.md Quality Gate Validator")
    parser.add_argument("--file", help="Path to prd.md file")
    parser.add_argument("--task", help="Task ID to resolve artifact dir")
    parser.add_argument("--db", default=None, help="Path to SQLite database file")
    parser.add_argument("--project-root", "--root", "--dir", dest="project_root", default=None, help="Target project root directory")
    parser.add_argument("--json", action="store_true", help="Output JSON (always enabled)")

    args = parser.parse_args()

    resolved_db = resolve_db_path(args.db, project_root=args.project_root)
    project_root = os.path.abspath(args.project_root) if args.project_root else resolve_project_root_from_db(resolved_db)
    prd_file = args.file

    if not prd_file and args.task:
        db = StateDB(resolved_db)
        res = db.get_artifact_dir(args.task)
        if res.get("status") == "success":
            prd_file = os.path.join(project_root, res["artifact_dir"], "prd.md")
        else:
            print(json.dumps(res, indent=2, ensure_ascii=False))
            sys.exit(1)

    if not prd_file:
        print(json.dumps({"status": "error", "message": "Either --file or --task must be provided"}, indent=2, ensure_ascii=False))
        sys.exit(1)

    res = validate_prd(prd_file, project_root)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    if not res.get("passed"):
        sys.exit(1)

if __name__ == "__main__":
    main()

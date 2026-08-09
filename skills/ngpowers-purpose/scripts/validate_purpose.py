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
from state_db import StateDB, resolve_db_path

REQUIRED_KEYWORDS = {
    "Goals": [r"1\.\s*цели", r"цели\s*\(зачем", r"проблематика", r"бизнес-ценность"],
    "Out-of-Scope": [r"1\.1\.\s*.*out-of-scope", r"явные ограничения", r"out-of-scope", r"запрещено изменять"],
    "User Stories": [r"2\.\s*пользовательские сценарии", r"user stories", r"как\s+.*,\s*я хочу"],
    "UX & Non-Functional": [r"3\.\s*пользовательский опыт", r"ux", r"производительность"],
    "Metrics & KPI": [r"4\.\s*метрики успеха", r"kpi", r"события аналитики"],
    "Acceptance Criteria": [r"5\.\s*критерии приёмки", r"acceptance criteria", r"definition of done", r"дод", r"критерии успеха"]
}

FORBIDDEN_PLACEHOLDERS = [
    r"\[Feature ID / Название фичи\]",
    r"\[роль пользователя\]",
    r"\[действие\]",
    r"\[результат\]",
    r"\[Краткое описание проблематики\]",
    r"\[Укажите роль\]"
]

def validate_purpose(file_path):
    if not os.path.exists(file_path):
        return {"status": "error", "message": f"File not found: {file_path}", "passed": False}
        
    with open(file_path, "r", encoding="utf-8") as f:
        content = f.read()

    if len(content.strip()) < 100:
        return {"status": "error", "message": "purpose.md content is too short (< 100 bytes)", "passed": False}

    missing_sections = []
    content_lower = content.lower()

    for sec_name, patterns in REQUIRED_KEYWORDS.items():
        found = any(re.search(pat, content_lower) for pat in patterns)
        if not found:
            missing_sections.append(sec_name)

    found_placeholders = []
    for ph in FORBIDDEN_PLACEHOLDERS:
        if re.search(ph, content, re.IGNORECASE):
            found_placeholders.append(ph)

    if missing_sections or found_placeholders:
        issues = []
        if missing_sections:
            issues.append(f"Missing required sections: {', '.join(missing_sections)}")
        if found_placeholders:
            issues.append(f"Unreplaced template placeholders found: {', '.join(found_placeholders)}")
        return {
            "status": "blocked",
            "passed": False,
            "message": "Validation failed for purpose.md",
            "issues": issues
        }

    return {
        "status": "success",
        "passed": True,
        "message": f"purpose.md validated successfully: {file_path}"
    }

def main():
    parser = argparse.ArgumentParser(description="Phase 0 purpose.md Quality Gate Validator")
    parser.add_argument("--file", help="Path to purpose.md file")
    parser.add_argument("--task", help="Task ID to resolve artifact dir")
    parser.add_argument("--db", default=None, help="Path to SQLite database file")

    args = parser.parse_args()

    purpose_file = args.file

    if not purpose_file and args.task:
        resolved_db = resolve_db_path(args.db)
        db = StateDB(resolved_db)
        res = db.get_artifact_dir(args.task)
        if res.get("status") == "success":
            project_root = os.path.abspath(os.path.join(os.path.dirname(resolved_db), ".."))
            purpose_file = os.path.join(project_root, res["artifact_dir"], "purpose.md")
        else:
            print(json.dumps(res, indent=2, ensure_ascii=False))
            sys.exit(1)

    if not purpose_file:
        print(json.dumps({"status": "error", "message": "Either --file or --task must be provided"}, indent=2, ensure_ascii=False))
        sys.exit(1)

    res = validate_purpose(purpose_file)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    if not res.get("passed"):
        sys.exit(1)

if __name__ == "__main__":
    main()

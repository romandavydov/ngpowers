#!/usr/bin/env python3
import os
import sys
import json
import argparse
import re

from ngpowers.core.config import resolve_project_root_from_db
from ngpowers.core.state_db import StateDB, resolve_db_path

REQUIRED_KEYWORDS = {
    "Goals": [
        r"1\.\s*цели", r"цели\s*\(зачем", r"проблематика", r"бизнес-ценность",
        r"1\.\s*goals", r"problem\s+statement", r"business\s+value", r"target\s+audience",
    ],
    "Out-of-Scope": [
        r"1\.1\.\s*.*out-of-scope", r"явные ограничения", r"out-of-scope", r"запрещено изменять",
        r"explicit\s+exclusions", r"forbidden\s+to\s+modify", r"excluded\s+functionality",
    ],
    "User Stories": [
        r"2\.\s*пользовательские сценарии", r"user stories", r"как\s+.*,\s*я хочу",
        r"as\s+a\s+.*,\s*i\s+want",
    ],
    "UX & Non-Functional": [
        r"3\.\s*пользовательский опыт", r"ux", r"производительность",
        r"3\.\s*(?:user\s+experience|ux)", r"non-functional", r"performance",
    ],
    "Metrics & KPI": [
        r"4\.\s*метрики успеха", r"kpi", r"события аналитики",
        r"4\.\s*(?:success\s+metrics|metrics)", r"analytics\s+events",
    ],
    "Acceptance Criteria": [
        r"5\.\s*критерии приёмки", r"acceptance criteria", r"definition of done", r"дод", r"критерии успеха",
        r"5\.\s*(?:business\s+)?acceptance\s+criteria",
    ],
}

FORBIDDEN_PLACEHOLDERS = [
    r"\[Feature ID / Название фичи\]",
    r"\[роль пользователя\]",
    r"\[действие\]",
    r"\[результат\]",
    r"\[Краткое описание проблематики\]",
    r"\[Укажите роль\]",
    r"\[Feature ID / Feature Name\]",
    r"\[user role\]",
    r"\[action\]",
    r"\[outcome\]",
    r"\[Name / Role\]",
    r"\[Specify role\]",
]

def _run_doc_gates(file_path, project_root=None):
    meta, warnings, issues = {}, [], []
    try:
        from ngpowers.specs.check_doc_slop import evaluate_doc_size_budget, evaluate_doc_slop
        slop_meta, slop_warn, slop_iss = evaluate_doc_slop(file_path, profile="purpose", project_root=project_root)
        size_meta, size_warn, size_iss = evaluate_doc_size_budget(file_path, profile="purpose", project_root=project_root)
        meta.update(slop_meta)
        meta.update(size_meta)
        warnings.extend(slop_warn)
        warnings.extend(size_warn)
        issues.extend(slop_iss)
        issues.extend(size_iss)
    except Exception:
        pass
    return meta, warnings, issues


def validate_purpose(file_path, project_root=None):
    if not os.path.exists(file_path):
        return {"status": "error", "message": f"File not found: {file_path}", "passed": False}
        
    with open(file_path, "r", encoding="utf-8") as f:
        content = f.read()

    if len(content.strip()) < 100:
        return {"status": "error", "message": "purpose.md content is too short (< 100 bytes)", "passed": False}

    from ngpowers.core.template_packs import apply_pack_validation_rules
    eff_keywords, eff_placeholders = apply_pack_validation_rules(
        REQUIRED_KEYWORDS, FORBIDDEN_PLACEHOLDERS, "purpose", project_root=project_root
    )

    missing_sections = []
    content_lower = content.lower()

    for sec_name, patterns in eff_keywords.items():
        found = any(re.search(pat, content_lower) for pat in patterns)
        if not found:
            missing_sections.append(sec_name)

    found_placeholders = []
    for ph in eff_placeholders:
        if re.search(ph, content, re.IGNORECASE):
            found_placeholders.append(ph)

    slop_meta, slop_warnings, slop_issues = _run_doc_gates(file_path, project_root=project_root)

    if missing_sections or found_placeholders or slop_issues:
        issues = []
        if missing_sections:
            issues.append(f"Missing required sections: {', '.join(missing_sections)}")
        if found_placeholders:
            issues.append(f"Unreplaced template placeholders found: {', '.join(found_placeholders)}")
        issues.extend(slop_issues)
        payload = {
            "status": "blocked",
            "passed": False,
            "message": "Validation failed for purpose.md",
            "issues": issues,
            **slop_meta,
        }
        if slop_warnings:
            payload["warnings"] = slop_warnings
        return payload

    payload = {
        "status": "success",
        "passed": True,
        "message": f"purpose.md validated successfully: {file_path}",
        **slop_meta,
    }
    if slop_warnings:
        payload["warnings"] = slop_warnings
    return payload

def validate_product_intent(file_path, project_root=None):
    """Lightweight product/discovery validation supporting both purpose.md and intent_lite.md."""
    if not os.path.exists(file_path):
        return {"status": "error", "message": f"File not found: {file_path}", "passed": False}

    with open(file_path, "r", encoding="utf-8") as f:
        content = f.read()

    issues = []
    lower = content.lower()
    has_owner = (
        ("accountable human" in lower or "ответственный владелец" in lower)
        and "[имя / роль]" not in lower
        and "[name / role]" not in lower
    )
    if not has_owner:
        issues.append("Missing non-placeholder Accountable Human owner.")
    if not any(k in lower for k in ("гипотез", "проблем", "hypothesis", "problem")):
        issues.append("Missing problem or hypothesis section.")
    if not any(k in lower for k in ("метрик", "kpi", "metric", "сигнал")):
        issues.append("Missing measurable success metric / KPI.")
    if not any(k in lower for k in ("acceptance", "критери", "outcome")):
        issues.append("Missing acceptance criteria or expected outcome.")

    slop_meta, slop_warnings, slop_issues = _run_doc_gates(file_path, project_root=project_root)
    issues.extend(slop_issues)

    if issues:
        payload = {"status": "blocked", "passed": False, "mode": "product", "message": "Product intent validation failed", "issues": issues, **slop_meta}
        if slop_warnings:
            payload["warnings"] = slop_warnings
        return payload
    payload = {"status": "success", "passed": True, "mode": "product", "message": f"Product intent validated: {file_path}", **slop_meta}
    if slop_warnings:
        payload["warnings"] = slop_warnings
    return payload


def _is_intent_lite_file(file_path):
    """Detects whether the target file is an Intent-Lite document by filename or YAML frontmatter."""
    if not file_path:
        return False
    if os.path.basename(file_path).lower() == "intent_lite.md":
        return True
    if os.path.isfile(file_path):
        try:
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                head = f.read(512)
            m = re.match(r"^---\r?\n(.*?)\r?\n---", head, re.DOTALL)
            if m and re.search(r"^\s*type\s*:\s*['\"]?intent_lite['\"]?\s*$", m.group(1), re.MULTILINE | re.IGNORECASE):
                return True
        except OSError:
            pass
    return False


def main():
    parser = argparse.ArgumentParser(description="Phase 0 purpose.md / intent_lite.md Quality Gate Validator")
    parser.add_argument("--file", help="Path to purpose.md or intent_lite.md file")
    parser.add_argument("--task", help="Task ID to resolve artifact dir")
    parser.add_argument("--mode", choices=["standard", "product"], default="standard", help="Validation mode")
    parser.add_argument("--db", default=None, help="Path to SQLite database file")
    parser.add_argument("--project-root", "--root", "--dir", dest="project_root", default=None, help="Target project root directory")
    parser.add_argument("--json", action="store_true", help="Output JSON (always enabled)")

    args = parser.parse_args()

    purpose_file = args.file
    project_root = os.path.abspath(args.project_root) if args.project_root else None

    if not purpose_file and args.task:
        resolved_db = resolve_db_path(args.db, project_root=project_root)
        db = StateDB(resolved_db)
        res = db.get_artifact_dir(args.task)
        if res.get("status") == "success":
            project_root = project_root or resolve_project_root_from_db(resolved_db)
            cand_purpose = os.path.join(project_root, res["artifact_dir"], "purpose.md")
            cand_lite = os.path.join(project_root, res["artifact_dir"], "intent_lite.md")
            use_lite = os.path.isfile(cand_lite) and (args.mode == "product" or not os.path.isfile(cand_purpose))
            purpose_file = cand_lite if use_lite else cand_purpose
        else:
            print(json.dumps(res, indent=2, ensure_ascii=False))
            sys.exit(1)

    if not purpose_file:
        print(json.dumps({"status": "error", "message": "Either --file or --task must be provided"}, indent=2, ensure_ascii=False))
        sys.exit(1)

    use_product_mode = (args.mode == "product") or _is_intent_lite_file(purpose_file)
    res = validate_product_intent(purpose_file, project_root=project_root) if use_product_mode else validate_purpose(purpose_file, project_root=project_root)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    if not res.get("passed"):
        sys.exit(1)

if __name__ == "__main__":
    main()

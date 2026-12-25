#!/usr/bin/env python3
import os
import sys
import json
import argparse
import re

from ngpowers.core.config import (
    extract_task_frontmatter,
    resolve_project_root_from_db,
    resolve_task_source_spec,
)
from ngpowers.core.state_db import StateDB, resolve_db_path

REQUIRED_KEYWORDS = {
    "Preparation": [
        r"подготовка к реализации", r"затронутые сервисы",
        r"implementation\s+prep(?:aration)?", r"affected\s+services",
    ],
    "Rollback Strategy": [r"стратегия отката", r"rollback\s+strategy"],
    "SDLC Phase 0": [r"фаза\s*0", r"phase\s*0"],
    "SDLC Phase 1": [r"фаза\s*1", r"phase\s*1"],
    "SDLC Phase 2": [r"фаза\s*2", r"phase\s*2"],
    "SDLC Phase 3": [r"фаза\s*3", r"phase\s*3"],
    "SDLC Phase 4": [r"фаза\s*4", r"phase\s*4"],
}

FORBIDDEN_PLACEHOLDERS = [
    r"\[Feature ID / Название фичи\]",
    r"\[Укажите каталоги.*\]",
    r"\[Краткое описание проблематики\]",
    r"\[Кратко опишите, как вернуть.*\]",
    r"\[Feature ID / Feature Name\]",
    r"\[Specify directories.*\]",
    r"\[Brief rollback.*\]",
]

PATH_PATTERNS = [
    # Common source, crate, infrastructure, and automation directories
    r"internal/", r"src/", r"services/", r"apps/", r"db/", r"pkg/", r"cmd/", r"web/",
    r"crates/", r"deploy/", r"scripts/", r"infra/", r"k8s/", r"helm/", r"charts/", r"migrations/",
    # Polyglot source, config, IaC, container, and shell file extensions/names
    r"\.go\b", r"\.ts\b", r"\.tsx\b", r"\.js\b", r"\.jsx\b", r"\.py\b", r"\.sql\b", r"\.json\b",
    r"\.rs\b", r"\.cs\b", r"\.csproj\b", r"\.sln\b", r"\.toml\b", r"\.ya?ml\b",
    r"\.ps1\b", r"\.sh\b", r"\.css\b", r"\.scss\b", r"\.html\b", r"\.proto\b", r"\.tf\b",
    r"\bDockerfile(?:\.[A-Za-z0-9._-]+)?\b",
    r"(?<![A-Za-z0-9_])\.env(?:\.[A-Za-z0-9._-]+)?\b",
]

def _infer_project_root(file_path, source_spec=None):
    curr = os.path.dirname(os.path.abspath(file_path))
    while True:
        if source_spec and os.path.isfile(os.path.join(curr, source_spec)):
            return curr
        if os.path.isdir(os.path.join(curr, ".ngpowers")):
            return curr
        parent = os.path.dirname(curr)
        if parent == curr:
            break
        curr = parent
    return os.path.dirname(os.path.abspath(file_path))


def validate_plan(file_path, project_root=None, task_id=None, resolved_db=None):
    if not os.path.exists(file_path):
        return {"status": "error", "message": f"File not found: {file_path}", "passed": False}

    artifact_dir = os.path.dirname(os.path.abspath(file_path))
    fm = extract_task_frontmatter(file_path)
    fm_track = str(fm.get("track") or "").strip().lower()
    fm_task_id = task_id or str(fm.get("task_id") or "").strip() or None
    fm_source_hint = str(fm.get("source_spec") or "").strip() or None

    eff_root = os.path.abspath(project_root) if project_root else _infer_project_root(file_path, fm_source_hint)

    db_obj = None
    db_track = ""
    if resolved_db and os.path.isfile(resolved_db):
        try:
            db_obj = StateDB(resolved_db)
            if fm_task_id:
                db_track = str(db_obj.get_task_track(fm_task_id) or "").strip().lower()
        except Exception:
            db_obj = None

    eff_track = fm_track or db_track
    source_spec = resolve_task_source_spec(artifact_dir, project_root=eff_root, task_id=fm_task_id, db=db_obj)

    purpose_file = os.path.join(artifact_dir, "purpose.md")
    prd_file = os.path.join(artifact_dir, "prd.md")

    prereq_issues = []
    abs_spec = None
    if eff_track == "epic_slice" or source_spec:
        if not source_spec:
            prereq_issues.append("epic_slice task.md missing 'source_spec' reference")
        else:
            abs_spec = source_spec if os.path.isabs(source_spec) else os.path.join(eff_root, source_spec)
            if not os.path.isfile(abs_spec):
                prereq_issues.append(f"source_spec not found on disk: {source_spec}")
    elif eff_track not in ("lite", "fast_track", "hotfix"):
        if not os.path.exists(purpose_file):
            prereq_issues.append("purpose.md (Phase 0) missing in artifact directory")
        if not os.path.exists(prd_file):
            prereq_issues.append("prd.md (Phase 1) missing in artifact directory")

    if prereq_issues:
        return {
            "status": "blocked",
            "passed": False,
            "message": f"Phase 0/1 prerequisites missing in {artifact_dir}",
            "issues": prereq_issues
        }

    with open(file_path, "r", encoding="utf-8") as f:
        content = f.read()

    if len(content.strip()) < 150:
        return {"status": "error", "message": "task.md content is too short (< 150 bytes)", "passed": False}

    from ngpowers.core.template_packs import apply_pack_validation_rules
    eff_keywords, eff_placeholders = apply_pack_validation_rules(
        REQUIRED_KEYWORDS, FORBIDDEN_PLACEHOLDERS, "plan", project_root=eff_root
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

    # Verify Phase 3 file paths presence (fallback to source_spec for slim epic_slice task.md)
    has_file_paths = any(re.search(pat, content, re.IGNORECASE) for pat in PATH_PATTERNS)
    if not has_file_paths and eff_track == "epic_slice" and abs_spec and os.path.isfile(abs_spec):
        try:
            with open(abs_spec, "r", encoding="utf-8", errors="ignore") as sf:
                spec_content = sf.read()
            has_file_paths = any(re.search(pat, spec_content, re.IGNORECASE) for pat in PATH_PATTERNS)
        except OSError:
            pass

    from ngpowers.specs.check_doc_slop import run_doc_gates

    slop_meta, slop_warnings, slop_issues = run_doc_gates(
        file_path, profile="task", project_root=eff_root
    )

    issues = []
    if missing_sections:
        issues.append(f"Missing required sections: {', '.join(missing_sections)}")
    if found_placeholders:
        issues.append(f"Unreplaced template placeholders found: {', '.join(found_placeholders)}")
    if not has_file_paths:
        issues.append(
            "Phase 3 checklist lacks explicit target file paths "
            "(e.g. internal/..., src/..., crates/..., deploy/..., scripts/... or file extensions like .go, .rs, .cs, .ts, .py, .yaml, .ps1, Dockerfile)"
        )
    issues.extend(slop_issues)

    if issues:
        payload = {
            "status": "blocked",
            "passed": False,
            "message": "Validation failed for task.md",
            "issues": issues,
            **slop_meta,
        }
        if slop_warnings:
            payload["warnings"] = slop_warnings
        return payload

    payload = {
        "status": "success",
        "passed": True,
        "message": f"task.md validated successfully: {file_path}",
        **slop_meta,
    }
    if slop_warnings:
        payload["warnings"] = slop_warnings
    return payload

def main():
    parser = argparse.ArgumentParser(description="Phase 2 task.md Quality Gate Validator")
    parser.add_argument("--file", help="Path to task.md file")
    parser.add_argument("--task", help="Task ID to resolve artifact dir")
    parser.add_argument("--db", default=None, help="Path to SQLite database file")
    parser.add_argument("--project-root", "--root", "--dir", dest="project_root", default=None, help="Target project root directory")
    parser.add_argument("--json", action="store_true", help="Output JSON (always enabled)")

    args = parser.parse_args()

    resolved_db = resolve_db_path(args.db, project_root=args.project_root)
    project_root = os.path.abspath(args.project_root) if args.project_root else resolve_project_root_from_db(resolved_db)
    plan_file = args.file

    if not plan_file and args.task:
        db = StateDB(resolved_db)
        res = db.get_artifact_dir(args.task)
        if res.get("status") == "success":
            plan_file = os.path.join(project_root, res["artifact_dir"], "task.md")
        else:
            print(json.dumps(res, indent=2, ensure_ascii=False))
            sys.exit(1)

    if not plan_file:
        print(json.dumps({"status": "error", "message": "Either --file or --task must be provided"}, indent=2, ensure_ascii=False))
        sys.exit(1)

    res = validate_plan(plan_file, project_root=project_root, task_id=args.task, resolved_db=resolved_db)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    if not res.get("passed"):
        sys.exit(1)

if __name__ == "__main__":
    main()

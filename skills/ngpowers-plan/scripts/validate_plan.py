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
from load_config import (
    extract_task_frontmatter,
    resolve_project_root_from_db,
    resolve_task_source_spec,
)
from state_db import StateDB, resolve_db_path

REQUIRED_KEYWORDS = {
    "Preparation": [r"подготовка к реализации", r"затронутые сервисы"],
    "Rollback Strategy": [r"стратегия отката"],
    "SDLC Phase 0": [r"фаза 0"],
    "SDLC Phase 1": [r"фаза 1"],
    "SDLC Phase 2": [r"фаза 2"],
    "SDLC Phase 3": [r"фаза 3"],
    "SDLC Phase 4": [r"фаза 4"]
}

FORBIDDEN_PLACEHOLDERS = [
    r"\[Feature ID / Название фичи\]",
    r"\[Укажите каталоги.*\]",
    r"\[Краткое описание проблематики\]",
    r"\[Кратко опишите, как вернуть.*\]"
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

    # Verify Phase 3 file paths presence
    has_file_paths = any(re.search(pat, content, re.IGNORECASE) for pat in PATH_PATTERNS)

    slop_meta, slop_warnings, slop_issues = {}, [], []
    try:
        from check_doc_slop import evaluate_doc_size_budget, evaluate_doc_slop
        s_meta, s_warn, s_iss = evaluate_doc_slop(file_path, profile="task", project_root=eff_root)
        b_meta, b_warn, b_iss = evaluate_doc_size_budget(file_path, profile="task", project_root=eff_root)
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

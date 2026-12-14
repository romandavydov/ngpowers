#!/usr/bin/env python3
import os
import sys
import json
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
from load_config import bootstrap_framework_paths, resolve_project_root_from_db, resolve_task_source_spec
from state_db import StateDB, resolve_db_path

def check_task_all_phases_completed(task_file):
    if not os.path.exists(task_file):
        return False, ["task.md file not found"]

    uncompleted = []
    with open(task_file, "r", encoding="utf-8") as f:
        for line_num, line in enumerate(f, 1):
            line_strip = line.strip()

            # Skip header indicator lines like "- [/] Фаза 0"
            if line_strip.startswith("- [/] Фаза") or line_strip.startswith("- `[/]` Фаза") or line_strip.startswith("- [/] Phase") or line_strip.startswith("- `[/]` Phase"):
                continue

            if "- [ ]" in line_strip or "- [/]" in line_strip or "- `[ ]`" in line_strip or "- `[/]`" in line_strip:
                task_desc = line_strip.replace("-", "").replace("`", "").replace("[ ]", "").replace("[/]", "").strip()
                uncompleted.append(f"Line {line_num}: {task_desc}")

    return len(uncompleted) == 0, uncompleted

def validate_verify(task_id, project_root, resolved_db):
    db = StateDB(resolved_db)
    res = db.get_artifact_dir(task_id)

    if res.get("status") != "success":
        return {
            "status": "error",
            "passed": False,
            "message": f"Artifact directory not registered in state.db for task {task_id}"
        }

    artifact_rel = res["artifact_dir"]
    artifact_dir = os.path.join(project_root, artifact_rel)

    purpose_file = os.path.join(artifact_dir, "purpose.md")
    prd_file = os.path.join(artifact_dir, "prd.md")
    task_file = os.path.join(artifact_dir, "task.md")
    walkthrough_file = os.path.join(artifact_dir, "walkthrough.md")

    prereq_issues = []
    task_track = "feature"
    try:
        task_track = db.get_task_track(task_id) or "feature"
    except Exception:
        task_track = "feature"

    is_light_track = task_track.lower() in ("lite", "epic_slice", "fast_track", "hotfix")
    if task_track.lower() == "epic_slice":
        source_spec = resolve_task_source_spec(artifact_dir, project_root=project_root, task_id=task_id, db=db)
        if not source_spec:
            prereq_issues.append("epic_slice task missing 'source_spec' reference")
        else:
            source_spec_abs = source_spec if os.path.isabs(source_spec) else os.path.join(project_root, source_spec)
            if not os.path.isfile(source_spec_abs):
                prereq_issues.append(f"source_spec not found on disk: {source_spec}")
    elif not is_light_track:
        if not os.path.exists(purpose_file):
            prereq_issues.append("purpose.md (Phase 0) missing")
        if not os.path.exists(prd_file):
            prereq_issues.append("prd.md (Phase 1) missing")
    if not os.path.exists(task_file):
        prereq_issues.append("task.md (Phase 2) missing")
    if not os.path.exists(walkthrough_file):
        prereq_issues.append("walkthrough.md (Phase 4 verification report) missing")

    if prereq_issues:
        return {
            "status": "blocked",
            "passed": False,
            "message": f"Prerequisites missing in {artifact_dir}",
            "issues": prereq_issues
        }

    # Verify task.md all phases checklist completion
    completed, uncompleted_items = check_task_all_phases_completed(task_file)

    # Check open defects & vulnerabilities in state.db
    open_defects = db.get_defects(task_id, status="open")
    open_vulns = db.get_vulnerabilities(task_id, status="open")

    issues = []
    if not completed:
        issues.append(f"Uncompleted tasks in task.md ({len(uncompleted_items)} items): {', '.join(uncompleted_items[:3])}")
    if open_defects:
        issues.append(f"QA Defects Gate blocked: {len(open_defects)} open defects remain in state.db for task {task_id}")
    if open_vulns:
        issues.append(f"CISO Security Gate blocked: {len(open_vulns)} open vulnerabilities remain in state.db for task {task_id}")

    # Check Architectural Spec Drift (scoped to current task components when resolvable)
    drift_info = None
    try:
        from detect_spec_drift import detect_all_spec_drift
        from load_config import resolve_task_components_and_repos
        task_scope = resolve_task_components_and_repos(
            project_root=project_root,
            task_id=task_id,
            artifact_dir=artifact_rel,
            db_path=resolved_db,
        )
        scoped_components = task_scope.get("components") or None
        drift_res = detect_all_spec_drift(project_root, components=scoped_components, diff_only="auto")
        if drift_res.get("has_drift"):
            drift_info = f"Spec Drift Warning: {drift_res.get('drifting_components_count')} component(s) have code modified after service_spec.md."
    except Exception as e:
        print(f"Warning: Spec drift check error: {e}", file=sys.stderr)

    # Load verification and git configuration once
    target_branch = "main"
    strict_spec_drift = False
    try:
        from load_config import get_target_branch, load_config
        config = load_config(project_root)
        target_branch = get_target_branch(project_root) or "main"
        strict_spec_drift = bool(config.get("verify", {}).get("strict_spec_drift", False))
    except Exception:
        pass

    if drift_info and strict_spec_drift:
        issues.append(drift_info)

    slop_meta, slop_warnings, slop_issues = {}, [], []
    try:
        from check_doc_slop import evaluate_doc_size_budget, evaluate_doc_slop
        s_meta, s_warn, s_iss = evaluate_doc_slop(
            walkthrough_file, profile="walkthrough", project_root=project_root
        )
        b_meta, b_warn, b_iss = evaluate_doc_size_budget(
            walkthrough_file, profile="walkthrough", project_root=project_root
        )
        slop_meta.update(s_meta)
        slop_meta.update(b_meta)
        slop_warnings.extend(s_warn)
        slop_warnings.extend(b_warn)
        slop_issues.extend(s_iss)
        slop_issues.extend(b_iss)
    except Exception:
        pass
    issues.extend(slop_issues)

    all_warnings: list = []
    if drift_info and not strict_spec_drift:
        all_warnings.append(drift_info)
    all_warnings.extend(slop_warnings)

    if issues:
        payload = {
            "status": "blocked",
            "passed": False,
            "message": f"Verification Gate failed for task {task_id}",
            "issues": issues,
            **slop_meta,
        }
        if all_warnings:
            payload["warnings"] = all_warnings
        return payload

    res_payload = {
        "status": "success",
        "passed": True,
        "task_id": task_id,
        "track": task_track,
        "message": f"Phase 4 Verification Gate PASSED for task {task_id}",
        "target_branch": target_branch,
        "next_steps": f"Task verified. Merge branch into '{target_branch}' and run 'ngpowers worktree prune'.",
        **slop_meta,
    }
    if drift_info:
        res_payload["drift_warning"] = drift_info
    if all_warnings:
        res_payload["warnings"] = all_warnings
    return res_payload

def main():
    parser = argparse.ArgumentParser(description="Phase 4 Verification & Quality Gate Validator")
    parser.add_argument("pos_task", nargs="?", default=None, help="Task ID to validate Phase 4 (positional)")
    parser.add_argument("--task", default=None, help="Task ID to validate Phase 4")
    parser.add_argument("--db", default=None, help="Path to SQLite database file")
    parser.add_argument("--project-root", "--root", "--dir", dest="project_root", default=None, help="Target project root directory")
    parser.add_argument("--json", action="store_true", help="Output JSON (always enabled)")

    args = parser.parse_args()
    task_id = args.task or args.pos_task
    if not task_id:
        print(json.dumps({"status": "error", "passed": False, "message": "Task ID is required (pass positional or --task)."}, indent=2, ensure_ascii=False))
        sys.exit(1)

    resolved_db = resolve_db_path(args.db, project_root=args.project_root)
    project_root = os.path.abspath(args.project_root) if args.project_root else resolve_project_root_from_db(resolved_db)

    res = validate_verify(task_id, project_root, resolved_db)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    if not res.get("passed"):
        sys.exit(1)

if __name__ == "__main__":
    main()


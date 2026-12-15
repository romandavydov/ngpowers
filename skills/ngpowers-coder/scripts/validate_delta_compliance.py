#!/usr/bin/env python3
"""
validate_delta_compliance.py - Scope Creep & Delta Compliance Guard.
Verifies that files modified during coding match the Delta Specs ([ADDED], [MODIFIED], [REMOVED]) declared in prd.md or source_spec.
"""

import os
import sys
import re
import json
import subprocess
import argparse
from urllib.parse import unquote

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
from load_config import bootstrap_framework_paths, get_project_root, parse_delta_tag_line, resolve_task_source_spec
from state_db import StateDB, resolve_db_path

def run_cmd(cmd, cwd=None):
    res = subprocess.run(
        cmd,
        shell=isinstance(cmd, str),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=cwd,
    )
    if res.returncode != 0:
        return False, res.stdout, res.stderr
    return True, res.stdout, res.stderr

def parse_declared_files_from_prd(prd_path, project_root=None):
    declared = set()
    if not os.path.exists(prd_path):
        return declared

    root_abs = os.path.abspath(project_root) if project_root else None
    root_norm = os.path.normcase(root_abs) if root_abs else None

    with open(prd_path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            parsed = parse_delta_tag_line(line)
            if not parsed:
                continue
            _, clean = parsed
            # 1. Markdown link(s): [file.ext](file:///path/to/file.ext)
            matches = list(re.finditer(r'\[([^\]]+)\]\((?:file:///)?([^\)]+)\)', clean))
            if matches:
                for match in matches:
                    raw_target = unquote(match.group(2).split("#", 1)[0].split("?", 1)[0].strip())
                    if not raw_target:
                        continue
                    if root_abs and root_norm:
                        cand_abs = os.path.abspath(raw_target)
                        cand_norm = os.path.normcase(cand_abs)
                        if cand_norm.startswith(root_norm + os.sep):
                            raw_target = os.path.relpath(cand_abs, root_abs)
                    declared.add(os.path.normpath(raw_target).replace("\\", "/"))
                continue
            # 2. Inline code path(s): - **[ADDED]** `path/a.ext`, `path/b.ext` — optional description
            path_part = re.split(r'(?:\s+(?:—|–|-|\()|:\s+)', clean, maxsplit=1)[0].strip()
            bt_matches = re.findall(r'`([^`]+)`', path_part)
            if bt_matches:
                for raw_path in bt_matches:
                    cleaned_p = raw_path.strip()
                    if cleaned_p:
                        declared.add(os.path.normpath(cleaned_p).replace("\\", "/"))
            else:
                # 3. Raw comma-separated path(s) before descriptive separator (" — ", " - ", " (", ": ")
                for raw_part in path_part.split(","):
                    raw_path = raw_part.strip().strip('`"\'*').rstrip(':')
                    if raw_path:
                        declared.add(os.path.normpath(raw_path).replace("\\", "/"))
    return declared

def get_actual_git_modified_files(exec_dir, target_branch="main"):
    ignored_patterns = (
        ".ngpowers/", ".agents/", ".ngpowers_task.json", "state.db",
        "task.md", "walkthrough.md", "prd.md", "purpose.md",
        "scratchpad.md", ".lifecycle.json", "decisions.md", ".delta.md",
        "service_spec.md", "sdlc_report_", "sdlc_dashboard.html", "node_modules/"
    )
    modified = set()

    # 1. Committed changes on branch vs target_branch
    ok_diff, out_diff, _ = run_cmd(["git", "diff", "--name-only", f"{target_branch}...HEAD"], cwd=exec_dir)
    if ok_diff and out_diff:
        for line in out_diff.splitlines():
            p = line.strip().replace("\\", "/").strip('"')
            if p and not any(pat in p for pat in ignored_patterns):
                modified.add(p)

    # 2. Uncommitted staged/unstaged/untracked changes in execution dir
    success, stdout, _ = run_cmd(["git", "status", "--porcelain", "-uall"], cwd=exec_dir)
    if success and stdout:
        for line in stdout.splitlines():
            if len(line) > 3:
                raw_path = line[3:].strip()
                if " -> " in raw_path:
                    raw_path = raw_path.split(" -> ", 1)[1].strip()
                file_path = raw_path.replace("\\", "/").strip('"')
                if file_path and not any(pattern in file_path for pattern in ignored_patterns):
                    modified.add(file_path)

    return modified

def _normalize_rel_path(path_str):
    norm = os.path.normpath(path_str).replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.lstrip("/")


def _resolve_git_repo_root_from_dir(worktree_path, fallback_root=None):
    """Resolve the main Git repository root for a linked worktree via git-common-dir."""
    ok, out, _ = run_cmd(["git", "rev-parse", "--git-common-dir"], cwd=worktree_path)
    if ok and out:
        common = out.strip()
        common_abs = os.path.abspath(common if os.path.isabs(common) else os.path.join(worktree_path, common))
        if os.path.basename(common_abs) == ".git":
            return os.path.dirname(common_abs)
    return os.path.abspath(fallback_root or worktree_path)


def validate_delta_compliance(
    task_id,
    project_root=None,
    db_path=None,
    worktree_dir=None,
    worktree_dirs=None,
    target_branch=None,
    component=None,
    repo_dir=None,
):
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

    from load_config import (
        find_task_worktrees,
        get_target_branch,
        resolve_component_paths,
        resolve_repo_target_branch,
    )
    branch = db.get_task_branch(task_id) if hasattr(db, "get_task_branch") else ""
    default_target = get_target_branch(project_root) or "main"

    discovered_wts = find_task_worktrees(
        project_root,
        task_id=task_id,
        branch_name=branch or "",
        resolved_db=db_path,
    )
    wt_by_norm = {os.path.normcase(os.path.abspath(w["path"])): w for w in discovered_wts}

    registered_wts = []
    if hasattr(db, "get_task_worktrees"):
        for rwt in db.get_task_worktrees(task_id, active_only=True):
            wt_p = rwt.get("worktree_path") or ""
            wt_abs = os.path.abspath(wt_p if os.path.isabs(wt_p) else os.path.join(project_root, wt_p))
            r_dir = rwt.get("repo_dir") or ""
            r_abs = os.path.abspath(r_dir if os.path.isabs(r_dir) else os.path.join(project_root, r_dir)) if r_dir else wt_abs
            r_comp = rwt.get("component") or None
            entry = {
                "path": wt_abs,
                "repo_root": r_abs,
                "component": r_comp,
                "branch": rwt.get("branch_name") or "",
                "target_branch": resolve_repo_target_branch(
                    r_abs if os.path.isdir(r_abs) else wt_abs,
                    project_root,
                    component=r_comp,
                ),
            }
            registered_wts.append(entry)
            wt_by_norm.setdefault(os.path.normcase(wt_abs), entry)

    comp_entries = resolve_component_paths(project_root)
    comp_by_repo_norm = {
        os.path.normcase(os.path.abspath(c["abs_path"])): c["name"]
        for c in comp_entries
        if c.get("abs_path") and c.get("name")
    }

    def _build_target(wd_path, explicit_repo=None, explicit_comp=None, explicit_target_branch=None):
        wd_abs = os.path.abspath(wd_path)
        meta = wt_by_norm.get(os.path.normcase(wd_abs), {})
        if explicit_repo:
            r_abs = os.path.abspath(explicit_repo if os.path.isabs(explicit_repo) else os.path.join(project_root, explicit_repo))
        elif meta.get("repo_root"):
            r_abs = os.path.abspath(meta["repo_root"])
        else:
            r_abs = _resolve_git_repo_root_from_dir(wd_abs, wd_abs)
        comp_val = explicit_comp or meta.get("component") or comp_by_repo_norm.get(os.path.normcase(r_abs))
        t_br = (
            explicit_target_branch
            or meta.get("target_branch")
            or resolve_repo_target_branch(r_abs if os.path.isdir(r_abs) else wd_abs, project_root, component=comp_val)
        )
        return {
            "path": wd_abs,
            "repo_root": r_abs,
            "component": comp_val,
            "target_branch": t_br,
        }

    exec_targets = []
    if worktree_dirs:
        for wd in worktree_dirs:
            if wd and os.path.isdir(wd):
                exec_targets.append(_build_target(wd))
    elif worktree_dir and os.path.isdir(worktree_dir):
        exec_targets.append(
            _build_target(
                worktree_dir,
                explicit_repo=repo_dir,
                explicit_comp=component,
                explicit_target_branch=target_branch,
            )
        )
    elif registered_wts or discovered_wts:
        seen_paths = set()
        for w in registered_wts + discovered_wts:
            w_path = w.get("path")
            if not w_path or not os.path.isdir(w_path):
                continue
            w_norm = os.path.normcase(os.path.abspath(w_path))
            if w_norm not in seen_paths:
                seen_paths.add(w_norm)
                exec_targets.append(w)
    elif os.path.exists(os.path.join(project_root, ".git")):
        exec_targets.append({
            "path": os.path.abspath(project_root),
            "repo_root": os.path.abspath(project_root),
            "component": None,
            "target_branch": target_branch or resolve_repo_target_branch(project_root, project_root) or default_target,
        })

    artifact_rel = res["artifact_dir"]
    artifact_abs = artifact_rel if os.path.isabs(artifact_rel) else os.path.join(project_root, artifact_rel)
    prd_path = os.path.join(artifact_abs, "prd.md")
    spec_path = prd_path
    spec_label = "prd.md"
    if not os.path.exists(prd_path):
        source_spec = resolve_task_source_spec(
            artifact_abs,
            project_root=project_root,
            task_id=task_id,
            db=db,
        )
        if source_spec:
            cand_spec = source_spec if os.path.isabs(source_spec) else os.path.join(project_root, source_spec)
            if os.path.isfile(cand_spec):
                spec_path = cand_spec
                spec_label = source_spec.replace("\\", "/")

    declared_files = {_normalize_rel_path(d) for d in parse_declared_files_from_prd(spec_path, project_root=project_root)}
    modified_records = []
    seen_mod_keys = set()
    root_abs = os.path.abspath(project_root)
    root_norm = os.path.normcase(root_abs)
    for target in exec_targets:
        t_path = target["path"]
        t_branch = target.get("target_branch") or default_target
        t_repo_root = os.path.abspath(target.get("repo_root") or t_path)
        prefix = ""
        comp_prefix = ""
        if os.path.normcase(t_repo_root) != root_norm:
            try:
                rel_repo = os.path.relpath(t_repo_root, root_abs).replace("\\", "/")
                if rel_repo and rel_repo != "." and not rel_repo.startswith(".."):
                    prefix = f"{rel_repo}/"
            except ValueError:
                prefix = ""
            if not prefix and target.get("component"):
                prefix = f"{target['component']}/"
            if target.get("component"):
                comp_prefix = f"{target['component'].strip('/')}/"
        for mod_f in get_actual_git_modified_files(t_path, target_branch=t_branch):
            norm_rel = _normalize_rel_path(mod_f)
            norm_full = _normalize_rel_path(
                f"{prefix}{norm_rel}" if prefix and not norm_rel.startswith(prefix) else norm_rel
            )
            key = (norm_full, norm_rel, prefix, comp_prefix)
            if key not in seen_mod_keys:
                seen_mod_keys.add(key)
                modified_records.append(key)

    # Allow test files, generated code, and component subpackages automatically
    component_roots = {
        c["raw_path"].strip("/")
        for c in comp_entries
        if c.get("raw_path") and c["raw_path"].strip("/") != "."
    }
    declared_dirs = {os.path.dirname(d) for d in declared_files if os.path.dirname(d)}

    def _belongs_to_other_component(path_str: str, current_prefix: str) -> bool:
        for comp_r in component_roots:
            comp_pfx = f"{comp_r}/"
            if comp_pfx != current_prefix and (path_str == comp_r or path_str.startswith(comp_pfx)):
                return True
        return False

    undeclared_changes = []
    for norm_full, norm_rel, prefix, comp_prefix in modified_records:
        # 1. Exempt test files & generated mocks/protos
        filename = os.path.basename(norm_full).lower()
        dir_parts = [p.lower() for p in norm_full.split("/")[:-1]]
        is_test_dir = any(
            p in ("test", "tests", "__tests__") or p.endswith("_tests") or p.endswith("_test")
            for p in dir_parts
        )
        if (
            "test" in filename
            or is_test_dir
            or filename.endswith("_test.go")
            or filename.endswith(".test.ts")
            or filename.endswith(".pb.go")
            or filename.endswith("_mock.go")
        ):
            continue

        # 2. Check normalized exact match (workspace-relative, child-repo-relative, or component-prefixed)
        is_declared = norm_full in declared_files
        if not is_declared and prefix and not _belongs_to_other_component(norm_rel, prefix):
            is_declared = norm_rel in declared_files
        if not is_declared and comp_prefix and comp_prefix != prefix:
            is_declared = f"{comp_prefix}{norm_rel}" in declared_files

        if not is_declared:
            full_dir = os.path.dirname(norm_full)
            rel_dir = os.path.dirname(norm_rel)
            effective_comp_roots = set(component_roots)
            if prefix:
                effective_comp_roots.add(prefix.rstrip("/"))
            for ddir in declared_dirs:
                if not ddir or _belongs_to_other_component(ddir, prefix):
                    continue
                if full_dir == ddir or (ddir not in effective_comp_roots and full_dir.startswith(f"{ddir}/")):
                    is_declared = True
                    break
                if prefix and rel_dir and (
                    rel_dir == ddir or (ddir not in effective_comp_roots and rel_dir.startswith(f"{ddir}/"))
                ):
                    is_declared = True
                    break

        if not is_declared:
            undeclared_changes.append(norm_full)

    if undeclared_changes:
        return {
            "status": "blocked",
            "passed": False,
            "message": f"Scope Creep Warning: Modified files not declared in {spec_label} ({len(undeclared_changes)} files)",
            "undeclared_files": undeclared_changes,
            "declared_files": list(declared_files)
        }

    return {
        "status": "success",
        "passed": True,
        "message": f"Delta compliance check passed: All modified files match {spec_label} declarations.",
        "declared_count": len(declared_files),
        "actual_count": len(modified_records)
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

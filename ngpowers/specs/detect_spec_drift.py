#!/usr/bin/env python3
"""
detect_spec_drift.py - Architectural Spec Drift & Sync Detector (GRACE / MoAI-ADK standard).
Detects code modifications that outpace service_spec.md updates, preventing documentation rot.
"""

import os
import sys
import re
import json
import subprocess
import argparse
import time

from ngpowers.core.config import (
    AGENT_ENV_DIRS,
    find_git_root,
    get_project_root,
    is_workspace_master_index,
    resolve_component_paths,
    resolve_repo_target_branch,
    resolve_task_verification_targets,
)

_IGNORED_DRIFT_DIRS = {
    ".git",
    "node_modules",
    ".next",
    "dist",
    "build",
    ".turbo",
    ".out",
    "vendor",
    "__pycache__",
    "scratch",
    ".worktrees",
    "tmp",
    "target",
    "target-linux",
    ".venv",
    "venv",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
    "bin",
    "obj",
    "coverage",
    ".nyc_output",
    "htmlcov",
} | set(AGENT_ENV_DIRS)

_SUBCOMPONENT_SPEC_FILES = ("service_spec.md", "frontend_spec.md")


def _has_own_spec_or_git(sub_dir):
    """Return True when sub_dir is an independent child component with its own spec or Git repo."""
    if os.path.exists(os.path.join(sub_dir, ".git")):
        return True
    try:
        for fn in os.listdir(sub_dir):
            if (fn in _SUBCOMPONENT_SPEC_FILES or fn.endswith(".spec.md")) and os.path.isfile(os.path.join(sub_dir, fn)):
                return True
    except OSError:
        pass
    return False


from ngpowers.core.utils import run_subprocess as run_cmd

def _safe_relpath(path, start):
    try:
        return os.path.relpath(path, start).replace("\\", "/")
    except ValueError:
        return os.path.abspath(path).replace("\\", "/")

def _collect_specs_from_dir(base_dir, spec_files, seen_paths):
    for root, dirs, files in os.walk(base_dir):
        dirs[:] = [d for d in dirs if d not in _IGNORED_DRIFT_DIRS]
        for file in files:
            if file in ("service_spec.md", "frontend_spec.md") or file.endswith(".spec.md"):
                full_p = os.path.join(root, file)
                norm_p = os.path.normcase(os.path.abspath(full_p))
                if norm_p not in seen_paths:
                    seen_paths.add(norm_p)
                    spec_files.append(full_p)


def _resolve_target_component_dirs(project_root, components):
    """Resolve a list of component names or paths into normalized absolute directories."""
    if not components:
        return []
    comp_entries = resolve_component_paths(project_root)
    by_name = {c["name"].lower(): c["abs_path"] for c in comp_entries}
    by_raw = {c["raw_path"].lower().strip("/"): c["abs_path"] for c in comp_entries}

    resolved = []
    seen = set()
    for item in components:
        raw = str(item or "").strip()
        if not raw:
            continue
        key = raw.replace("\\", "/").strip("/").lower()
        cand = by_name.get(key) or by_raw.get(key)
        if not cand:
            cand = os.path.abspath(raw if os.path.isabs(raw) else os.path.join(project_root, raw))
        if os.path.isdir(cand):
            norm = os.path.normcase(os.path.abspath(cand))
            if norm not in seen:
                seen.add(norm)
                resolved.append(os.path.abspath(cand))
    return resolved


def find_component_specs(project_root, components=None):
    spec_files = []
    seen_paths = set()

    if components:
        target_dirs = _resolve_target_component_dirs(project_root, components)
        comp_entries = resolve_component_paths(project_root)
        target_norms = {os.path.normcase(d) for d in target_dirs}
        for comp in comp_entries:
            comp_abs = comp["abs_path"]
            if os.path.normcase(os.path.abspath(comp_abs)) not in target_norms:
                continue
            comp_spec = comp.get("spec")
            if comp_spec:
                cand = comp_spec if os.path.isabs(comp_spec) else os.path.join(comp_abs, comp_spec)
                if os.path.isfile(cand):
                    base_cand = os.path.basename(cand)
                    if base_cand in ("service_spec.md", "frontend_spec.md") or base_cand.endswith(".spec.md"):
                        norm_c = os.path.normcase(os.path.abspath(cand))
                        if norm_c not in seen_paths:
                            seen_paths.add(norm_c)
                            spec_files.append(cand)
        for td in target_dirs:
            _collect_specs_from_dir(td, spec_files, seen_paths)
        return spec_files

    _collect_specs_from_dir(project_root, spec_files, seen_paths)

    for comp in resolve_component_paths(project_root):
        comp_abs = comp["abs_path"]
        if not os.path.isdir(comp_abs):
            continue
        comp_spec = comp.get("spec")
        if comp_spec:
            cand = comp_spec if os.path.isabs(comp_spec) else os.path.join(comp_abs, comp_spec)
            if os.path.isfile(cand):
                base_cand = os.path.basename(cand)
                if base_cand in ("service_spec.md", "frontend_spec.md") or base_cand.endswith(".spec.md"):
                    norm_c = os.path.normcase(os.path.abspath(cand))
                    if norm_c not in seen_paths:
                        seen_paths.add(norm_c)
                        spec_files.append(cand)
        _collect_specs_from_dir(comp_abs, spec_files, seen_paths)

    return spec_files

def get_git_commit_time(file_path, cwd=None, boundary_root=None):
    base_dir = cwd or os.getcwd()
    abs_path = os.path.abspath(os.path.join(base_dir, file_path) if not os.path.isabs(file_path) else file_path)
    git_root = find_git_root(abs_path, boundary_root=boundary_root)
    if git_root:
        rel_path = os.path.relpath(abs_path, git_root)
        try:
            res = subprocess.run(
                ["git", "log", "-1", "--format=%ct", "--", rel_path],
                cwd=git_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
            )
            out = res.stdout.strip()
            if res.returncode == 0 and out.isdigit():
                return int(out)
        except Exception:
            pass
    if os.path.exists(abs_path):
        return int(os.path.getmtime(abs_path))
    return 0


def _remaining_timeout(deadline, default_timeout: float) -> float:
    if deadline is None:
        return default_timeout
    rem = deadline - time.monotonic()
    if rem <= 0:
        raise TimeoutError("Spec drift scan exceeded timeout budget.")
    return max(0.5, min(default_timeout, rem))


def _get_spec_git_info(spec_path, git_root, deadline=None):
    """Return (commit_sha, commit_timestamp) for spec_path in a single git call."""
    abs_spec = os.path.abspath(spec_path)
    if git_root:
        rel_spec = os.path.relpath(abs_spec, git_root)
        try:
            res = subprocess.run(
                ["git", "log", "-1", "--format=%H %ct", "--", rel_spec],
                cwd=git_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=_remaining_timeout(deadline, 5.0),
            )
            parts = res.stdout.strip().split()
            if res.returncode == 0 and len(parts) == 2 and parts[1].isdigit():
                return parts[0], int(parts[1])
        except TimeoutError:
            raise
        except Exception:
            pass
    if os.path.exists(abs_spec):
        return "", int(os.path.getmtime(abs_spec))
    return "", 0


def _collect_git_newer_file_norms(git_root, comp_dir, spec_sha, spec_commit_time, deadline=None):
    """
    Batch-collect normalized absolute paths of files inside comp_dir whose latest
    commit (or untracked mtime) is strictly newer than spec_commit_time + 60.
    Uses at most 2 git subprocesses per component instead of O(N) per-file calls.
    """
    newer_norms = set()
    if not git_root or spec_commit_time <= 0:
        return newer_norms

    rel_comp = os.path.relpath(os.path.abspath(comp_dir), git_root).replace("\\", "/")
    pathspec = "." if rel_comp in ("", ".") else rel_comp

    # 1. Single git log call for all committed files modified since spec commit
    if spec_sha:
        log_cmd = [
            "git", "-c", "core.quotepath=false",
            "log", f"{spec_sha}..HEAD", "--format=__TS__:%ct", "--name-only", "--", pathspec,
        ]
    else:
        log_cmd = [
            "git", "-c", "core.quotepath=false",
            "log", f"--since={spec_commit_time + 61}", "--format=__TS__:%ct", "--name-only", "--", pathspec,
        ]

    try:
        res = subprocess.run(
            log_cmd,
            cwd=git_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_remaining_timeout(deadline, 15.0),
        )
        if res.returncode == 0 and res.stdout:
            current_ts = 0
            seen_files = set()
            for raw_line in res.stdout.splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                if line.startswith("__TS__:"):
                    ts_str = line[7:].strip()
                    current_ts = int(ts_str) if ts_str.isdigit() else 0
                    continue
                if line in seen_files:
                    continue
                seen_files.add(line)
                if current_ts > spec_commit_time + 60:
                    abs_f = os.path.abspath(os.path.join(git_root, line))
                    newer_norms.add(os.path.normcase(abs_f))
    except TimeoutError:
        raise
    except Exception:
        pass

    # 2. Single git ls-files call to check untracked files via mtime
    try:
        res_u = subprocess.run(
            ["git", "-c", "core.quotepath=false", "ls-files", "--others", "--exclude-standard", "--", pathspec],
            cwd=git_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_remaining_timeout(deadline, 10.0),
        )
        if res_u.returncode == 0 and res_u.stdout:
            for raw_line in res_u.stdout.splitlines():
                rel_u = raw_line.strip()
                if not rel_u:
                    continue
                abs_u = os.path.abspath(os.path.join(git_root, rel_u))
                if os.path.isfile(abs_u) and int(os.path.getmtime(abs_u)) > spec_commit_time + 60:
                    newer_norms.add(os.path.normcase(abs_u))
    except TimeoutError:
        raise
    except Exception:
        pass

    return newer_norms


def _collect_git_changed_file_norms(git_root, base_ref="", project_root=None, deadline=None):
    """Collect normcase absolute paths changed in current branch/working tree inside `git_root`."""
    changed = set()
    if not git_root or not os.path.isdir(git_root):
        return changed
    eff_base = base_ref or resolve_repo_target_branch(git_root, project_root or git_root) or "main"
    cmds = [
        ["git", "-c", "core.quotepath=false", "diff", "--name-only", f"{eff_base}...HEAD"],
        ["git", "-c", "core.quotepath=false", "diff", "--name-only", "HEAD"],
        ["git", "-c", "core.quotepath=false", "diff", "--cached", "--name-only"],
        ["git", "-c", "core.quotepath=false", "ls-files", "--others", "--exclude-standard"],
    ]
    for cmd in cmds:
        try:
            cp = subprocess.run(
                cmd,
                cwd=git_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=_remaining_timeout(deadline, 10.0),
            )
            if cp.returncode == 0 and cp.stdout:
                for raw_ln in cp.stdout.splitlines():
                    rel = raw_ln.strip().replace("\\", "/")
                    if not rel:
                        continue
                    parts = [p for p in rel.split("/") if p]
                    if any(p in _IGNORED_DRIFT_DIRS for p in parts):
                        continue
                    changed.add(os.path.normcase(os.path.abspath(os.path.join(git_root, rel))))
        except TimeoutError:
            raise
        except Exception:
            continue
    return changed


def check_spec_drift_for_component(
    spec_path,
    project_root,
    diff_only=False,
    base_ref="",
    display_root="",
    display_prefix="",
    deadline=None,
):
    comp_dir = os.path.dirname(os.path.abspath(spec_path))

    def _format_rel(path_abs):
        if display_root:
            rel = _safe_relpath(path_abs, display_root)
            if display_prefix and rel != ".":
                return f"{display_prefix}/{rel}"
            return display_prefix or rel
        return _safe_relpath(path_abs, project_root)

    rel_spec_path = _format_rel(spec_path)
    rel_comp_dir = _format_rel(comp_dir)

    if not os.path.exists(spec_path):
        return {"has_drift": False}

    # Read spec content for Ground Truth link pointers and Master Index detection
    with open(spec_path, "r", encoding="utf-8", errors="ignore") as f:
        spec_content = f.read()

    is_workspace_index = is_workspace_master_index(spec_path, spec_content, project_root=project_root)
    comp_git_root = find_git_root(comp_dir, boundary_root=project_root)

    changed_norms = None
    effective_diff = False
    if diff_only and comp_git_root:
        changed_norms = _collect_git_changed_file_norms(comp_git_root, base_ref=base_ref, project_root=project_root, deadline=deadline)
        if diff_only is True or (diff_only == "auto" and changed_norms):
            effective_diff = True

    spec_sha, spec_commit_time = _get_spec_git_info(spec_path, comp_git_root, deadline=deadline)

    # Batch-resolve all files newer than spec_commit_time + 60 in O(1) git calls
    git_newer_cache = {}
    if comp_git_root and spec_commit_time > 0:
        git_newer_cache[comp_git_root] = _collect_git_newer_file_norms(
            comp_git_root, comp_dir, spec_sha, spec_commit_time, deadline=deadline
        )

    newer_code_files = []
    unpointed_code_files = []
    dir_git_roots = {}

    for root, dirs, files in os.walk(comp_dir):
        ignored = set(_IGNORED_DRIFT_DIRS)
        if is_workspace_index:
            ignored.add("docs")
        kept_dirs = []
        for d in dirs:
            if d in ignored:
                continue
            sub_dir = os.path.join(root, d)
            if _has_own_spec_or_git(sub_dir):
                continue
            kept_dirs.append(d)
        dirs[:] = kept_dirs

        if is_workspace_index:
            rel_to_comp = os.path.relpath(root, comp_dir).replace("\\", "/")
            top_seg = rel_to_comp.split("/")[0] if rel_to_comp != "." else ""
            if top_seg in ("docs", "scratch"):
                continue

        if root not in dir_git_roots:
            dir_git_roots[root] = comp_git_root if comp_git_root else find_git_root(root, boundary_root=project_root)
        nearest_git = dir_git_roots[root]
        if nearest_git and nearest_git not in git_newer_cache and spec_commit_time > 0:
            git_newer_cache[nearest_git] = _collect_git_newer_file_norms(
                nearest_git, root, "", spec_commit_time, deadline=deadline
            )

        for file in files:
            ext = os.path.splitext(file)[1].lower()
            if ext in (".go", ".py", ".ts", ".tsx", ".js", ".jsx", ".rs", ".cs", ".sql", ".proto") and file not in ("service_spec.md", "frontend_spec.md"):
                code_abs = os.path.join(root, file)
                code_norm = os.path.normcase(os.path.abspath(code_abs))
                if effective_diff and code_norm not in changed_norms:
                    continue
                rel_code = _format_rel(code_abs)

                # 1. Batch Git commit timestamp check (or direct mtime outside git)
                if spec_commit_time > 0:
                    if nearest_git:
                        if code_norm in git_newer_cache.get(nearest_git, ()):
                            newer_code_files.append(rel_code)
                    else:
                        code_commit_time = int(os.path.getmtime(code_abs)) if os.path.exists(code_abs) else 0
                        if code_commit_time > spec_commit_time + 60:
                            newer_code_files.append(rel_code)

                # 2. Ground Truth pointer verification
                file_base = os.path.basename(rel_code)
                if file_base not in spec_content and rel_code not in spec_content:
                    # Ignore test files and mocks from unpointed list
                    if not ("test" in file_base.lower() or "mock" in file_base.lower() or "pb.go" in file_base):
                        unpointed_code_files.append(rel_code)

    # 3. Ground Truth clickable link verification: detect broken file pointers in spec
    from urllib.parse import unquote

    broken_pointers = []
    # Match markdown links: [text](file:///path) or [text](path)
    link_matches = re.findall(r'\[([^\]]+)\]\(([^\)#]+)(?:#[^\)]*)?\)', spec_content)
    for link_text, raw_target in link_matches:
        raw_target = raw_target.strip()
        # Specs also use file:/// for repository- and component-relative paths.
        if raw_target.startswith("file:///"):
            from urllib.request import url2pathname

            if os.path.exists(url2pathname(raw_target[7:])):
                continue
            raw_target = raw_target[8:]
        target = unquote(raw_target)
        if target.startswith("http://") or target.startswith("https://") or target.startswith("mailto:") or not target:
            continue
        if "<" in target or ">" in target or "path/to" in target:
            continue
        # Check absolute or relative paths
        norm_target = target.replace("\\", "/")
        if norm_target.startswith("/"):
            norm_target = norm_target.lstrip("/")

        candidates = [
            os.path.join(project_root, norm_target),
            os.path.join(comp_dir, norm_target),
            norm_target
        ]
        if comp_git_root:
            candidates.append(os.path.join(comp_git_root, norm_target))
        if display_root:
            if display_prefix and norm_target.startswith(f"{display_prefix}/"):
                candidates.append(os.path.join(display_root, norm_target[len(display_prefix) + 1 :]))
            else:
                candidates.append(os.path.join(display_root, norm_target))
        if not any(os.path.exists(c) for c in candidates):
            broken_pointers.append(target)

    has_drift = len(newer_code_files) > 0 or len(unpointed_code_files) > 0 or len(broken_pointers) > 0
    return {
        "component_dir": rel_comp_dir,
        "spec_file": rel_spec_path,
        "scan_mode": "diff" if effective_diff else "full",
        "has_drift": has_drift,
        "newer_code_files_count": len(newer_code_files),
        "newer_code_files": newer_code_files,
        "unpointed_code_files_count": len(unpointed_code_files),
        "unpointed_code_files": unpointed_code_files,
        "broken_pointers_count": len(broken_pointers),
        "broken_pointers": broken_pointers
    }

def detect_all_spec_drift(
    project_root=None,
    components=None,
    diff_only=False,
    base_ref="",
    worktree_overrides=None,
    timeout_seconds=None,
):
    if not project_root:
        project_root = get_project_root()
    deadline = (
        time.monotonic() + float(timeout_seconds)
        if timeout_seconds is not None and float(timeout_seconds) > 0
        else None
    )
    timed_out = False

    norm_overrides = []
    for ov in worktree_overrides or []:
        wt_raw = str(ov.get("worktree_path") or "").strip()
        if not wt_raw:
            continue
        wt_abs = os.path.abspath(wt_raw if os.path.isabs(wt_raw) else os.path.join(project_root, wt_raw))
        if not os.path.isdir(wt_abs):
            continue
        r_raw = str(ov.get("repo_dir") or "").strip()
        r_abs = (
            os.path.abspath(r_raw if os.path.isabs(r_raw) else os.path.join(project_root, r_raw))
            if r_raw
            else ""
        )
        prefix = _safe_relpath(r_abs, project_root) if r_abs else str(ov.get("component") or "").strip()
        if prefix == ".":
            prefix = ""
        norm_overrides.append({
            "worktree_path": wt_abs,
            "repo_dir": r_abs,
            "repo_norm": os.path.normcase(r_abs) if r_abs else "",
            "display_prefix": prefix.replace("\\", "/").strip("/"),
            "base_ref": str(ov.get("base_ref") or "").strip(),
            "matched": False,
        })

    specs = find_component_specs(project_root, components=components)
    drift_results = []
    total_drifting_components = 0
    seen_wt_specs = set()

    for spec_path in specs:
        if deadline is not None and time.monotonic() >= deadline:
            timed_out = True
            break
        matched_ov = None
        spec_norm = os.path.normcase(os.path.abspath(spec_path))
        for ov in norm_overrides:
            if not ov["repo_norm"]:
                continue
            try:
                if os.path.commonpath([ov["repo_norm"], spec_norm]) == ov["repo_norm"]:
                    matched_ov = ov
                    break
            except ValueError:
                continue

        try:
            if matched_ov is not None:
                rel_in_repo = os.path.relpath(os.path.abspath(spec_path), matched_ov["repo_dir"])
                wt_spec_path = os.path.join(matched_ov["worktree_path"], rel_in_repo)
                if os.path.isfile(wt_spec_path):
                    matched_ov["matched"] = True
                    seen_wt_specs.add(os.path.normcase(os.path.abspath(wt_spec_path)))
                    res = check_spec_drift_for_component(
                        wt_spec_path,
                        project_root,
                        diff_only=diff_only,
                        base_ref=matched_ov["base_ref"] or base_ref,
                        display_root=matched_ov["worktree_path"],
                        display_prefix=matched_ov["display_prefix"],
                        deadline=deadline,
                    )
                else:
                    res = check_spec_drift_for_component(spec_path, project_root, diff_only=diff_only, base_ref=base_ref, deadline=deadline)
            else:
                res = check_spec_drift_for_component(spec_path, project_root, diff_only=diff_only, base_ref=base_ref, deadline=deadline)
        except TimeoutError:
            timed_out = True
            break

        if res.get("has_drift"):
            total_drifting_components += 1
        drift_results.append(res)

    # Also check specs newly created inside unmatched active worktrees
    if not timed_out:
        for ov in norm_overrides:
            if deadline is not None and time.monotonic() >= deadline:
                timed_out = True
                break
            if ov["matched"]:
                continue
            extra_specs = []
            _collect_specs_from_dir(ov["worktree_path"], extra_specs, seen_wt_specs)
            for wt_spec_path in extra_specs:
                try:
                    res = check_spec_drift_for_component(
                        wt_spec_path,
                        project_root,
                        diff_only=diff_only,
                        base_ref=ov["base_ref"] or base_ref,
                        display_root=ov["worktree_path"],
                        display_prefix=ov["display_prefix"],
                        deadline=deadline,
                    )
                except TimeoutError:
                    timed_out = True
                    break
                if res.get("has_drift"):
                    total_drifting_components += 1
                drift_results.append(res)
            if timed_out:
                break

    has_any_drift = total_drifting_components > 0
    overall_mode = "diff" if (any(r.get("scan_mode") == "diff" for r in drift_results) or diff_only is True) else "full"

    out = {
        "status": "timeout" if timed_out else ("warning" if has_any_drift else "success"),
        "scan_mode": overall_mode,
        "has_drift": has_any_drift,
        "drifting_components_count": total_drifting_components,
        "total_specs_scanned": len(drift_results),
        "scoped_components": list(components) if components else [],
        "results": drift_results
    }
    if timed_out:
        out["message"] = f"Spec drift scan timed out after {timeout_seconds}s (scanned {len(drift_results)} spec(s))."
    return out

def render_drift_report(res):
    lines = []
    lines.append("[NGPowers] Architectural Spec Drift & Sync Detector")
    lines.append("=" * 80)
    lines.append(f"Scanned {res['total_specs_scanned']} component spec(s) | Drifting Components: {res['drifting_components_count']}\n")

    if not res["has_drift"]:
        lines.append("[OK] Zero Spec Drift detected. All living specifications are up-to-date with code modifications.")
        return "\n".join(lines)

    lines.append("[!] Spec Drift Warnings Detected (Code modified after service_spec.md):")
    lines.append("-" * 80)

    for item in res["results"]:
        if item.get("has_drift"):
            lines.append(f"  * Component: [{item['component_dir']}](file:///{item['component_dir']})")
            lines.append(f"    Spec File:  [{item['spec_file']}](file:///{item['spec_file']})")

            if item.get("newer_code_files_count"):
                lines.append(f"    Git Commits Lag ({item['newer_code_files_count']} code files committed after spec update):")
                for cf in item["newer_code_files"][:5]:
                    lines.append(f"      - [{cf}](file:///{cf})")

            if item.get("unpointed_code_files_count"):
                lines.append(f"    Unpointed Code Files ({item['unpointed_code_files_count']} files missing Ground Truth link pointers in spec):")
                for uf in item["unpointed_code_files"][:5]:
                    lines.append(f"      - [{uf}](file:///{uf})")

            lines.append("    Recommendation: Run 'ngpowers sync-delta-spec --delta <path>' to reconcile living specs.")
            lines.append("")

    return "\n".join(lines)

def main():
    parser = argparse.ArgumentParser(description="Architectural Spec Drift & Sync Detector (GRACE / MoAI-ADK standard).")
    parser.add_argument("--component", "--service", dest="components", action="append", default=None, help="Optional component/service name or path to scope drift detection (repeatable).")
    parser.add_argument("--dir", "--project-root", "--root", dest="dir", default=None, help="Optional project root directory.")
    parser.add_argument("--task", default=None, help="Optional Task ID to scope drift detection to active task worktree(s)/component repos.")
    parser.add_argument("--db", default=None, help="Optional custom path to SQLite state.db.")
    parser.add_argument("--diff", "--changed-only", dest="diff_only", action="store_true", default=None, help="Check drift only for git-changed code files (default when git changes exist).")
    parser.add_argument("--full", "--all", dest="diff_only", action="store_false", help="Scan all code files in component(s).")
    parser.add_argument("--base", default="", help="Optional Git base ref for diff scope.")
    parser.add_argument("--timeout", type=float, default=60.0, help="Overall timeout budget in seconds (default: 60).")
    parser.add_argument("--json", action="store_true", help="Output result as JSON.")
    args = parser.parse_args()

    diff_mode = "auto" if args.diff_only is None else args.diff_only
    eff_root = os.path.abspath(args.dir) if args.dir else get_project_root()
    eff_components = list(args.components) if args.components else None
    wt_overrides = None

    if args.task:
        targets = resolve_task_verification_targets(
            project_root=eff_root,
            task_id=args.task,
            db_path=args.db,
        ) or []
        if targets:
            wt_overrides = [t for t in targets if t.get("is_worktree")]
            if not eff_components:
                scoped = [
                    t.get("component") or t.get("repo_dir") or t.get("path")
                    for t in targets
                    if (t.get("component") or t.get("repo_dir") or t.get("path"))
                ]
                if scoped:
                    eff_components = scoped
        elif not eff_components and not os.path.exists(os.path.join(eff_root, ".git")):
            cwd_git = find_git_root(os.getcwd())
            if cwd_git:
                eff_root = os.path.abspath(cwd_git)
    elif not args.dir and not eff_components:
        cwd_git = find_git_root(os.getcwd())
        if cwd_git and os.path.normcase(os.path.abspath(cwd_git)) != os.path.normcase(os.path.abspath(eff_root)):
            eff_root = os.path.abspath(cwd_git)

    res = detect_all_spec_drift(
        project_root=eff_root,
        components=eff_components,
        diff_only=diff_mode,
        base_ref=args.base,
        worktree_overrides=wt_overrides,
        timeout_seconds=args.timeout,
    )
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(render_drift_report(res))
    if res.get("status") == "timeout":
        sys.exit(2)

if __name__ == "__main__":
    main()

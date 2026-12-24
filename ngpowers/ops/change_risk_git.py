"""Git diff/status discovery and hotspot matching helpers for Day 1 change risk scoring."""

from __future__ import annotations

import os
import re
import subprocess
from typing import List, Set, Tuple

from ngpowers.core.config import (
    AGENT_ENV_DIRS,
    discover_git_repos,
    get_component_scope,
    get_target_branch,
    load_config,
    normalize_rel_path,
)

HIGH_RISK_FILE_PATTERNS = (
    re.compile(r"\.sql$", re.IGNORECASE),
    re.compile(r"(^|/)migrations?/", re.IGNORECASE),
    re.compile(
        r"(dockerfile|docker-compose|compose\.ya?ml|docker-stack|helm|charts/|k8s/|terraform|\.tf$|\.tfvars$|\.service$)",
        re.IGNORECASE,
    ),
    re.compile(r"(auth|security|rbac|acl|payment|billing|ledger)", re.IGNORECASE),
)

TIER_WEIGHTS = {
    "tier0_critical": 25,
    "tier1_high": 15,
    "tier2_standard": 5,
    "tier3_internal": 0,
}

_IGNORED_STATUS_DIRS = frozenset({".ngpowers", *AGENT_ENV_DIRS})


def _parse_porcelain_line(raw_ln: str) -> str:
    """Parse a single `git status --porcelain -uall` line without stripping leading XY columns."""
    ln = raw_ln.rstrip("\r\n")
    if not ln.strip():
        return ""
    if len(ln) >= 4 and ln[2] == " ":
        path_part = ln[3:].strip()
    else:
        path_part = ln.strip()
    if " -> " in path_part:
        path_part = path_part.split(" -> ")[-1].strip()
    norm = path_part.strip('"').replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    if not norm:
        return ""
    top_seg = norm.split("/", 1)[0]
    if top_seg in _IGNORED_STATUS_DIRS:
        return ""
    return norm


def _git_changed_files_in_repo(repo_dir: str, base_ref: str = "", fallback_branch: str = "") -> Tuple[List[str], str]:
    """Run git diff or git status inside a single git repository. Returns (files, warning_msg)."""
    if not os.path.exists(os.path.join(repo_dir, ".git")):
        return [], ""
    try:
        used_base = base_ref
        if used_base:
            cmd = ["git", "diff", "--name-only", f"{used_base}...HEAD"]
            res = subprocess.run(
                cmd, cwd=repo_dir, shell=False, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5
            )
            if res.returncode != 0 and fallback_branch and fallback_branch != used_base:
                used_base = fallback_branch
                res = subprocess.run(
                    ["git", "diff", "--name-only", f"{used_base}...HEAD"],
                    cwd=repo_dir,
                    shell=False,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=5,
                )
            if res.returncode != 0:
                return [], f"git diff against '{base_ref}' failed in {repo_dir}: {res.stderr.strip()[:120]}"
        else:
            res = subprocess.run(
                ["git", "status", "--porcelain", "-uall"],
                cwd=repo_dir,
                shell=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
            )
            if res.returncode != 0:
                return [], ""

        files: List[str] = []
        for raw_ln in res.stdout.splitlines():
            if not used_base:
                parsed = _parse_porcelain_line(raw_ln)
                if parsed:
                    files.append(parsed)
            else:
                clean = raw_ln.strip().strip('"').replace("\\", "/")
                if clean:
                    files.append(clean)
        return sorted(set(files)), ""
    except Exception as exc:
        return [], f"git inspection error in {repo_dir}: {exc}"


def _detect_git_changed_files_detailed(
    project_root: str,
    base_ref: str = "",
    service_id: str = "",
) -> Tuple[List[str], List[str]]:
    """
    Collect changed files across single-repo OR polyrepo workspaces (discover_git_repos + config components).
    Returns (workspace_relative_files, warnings).
    """
    root_abs = os.path.abspath(project_root)
    cfg = load_config(root_abs)
    repos = discover_git_repos(root_abs, cfg)

    if not repos:
        return [], [f"No Git repositories discovered under '{root_abs}'; pass --files explicitly for hotspot/pattern scoring."]

    root_is_git = os.path.exists(os.path.join(root_abs, ".git"))
    selected_repos = repos

    if not root_is_git and service_id:
        scope_rel_paths = [p.replace("\\", "/").strip("/") for p in get_component_scope(service_id, root_abs)]
        scope_abs_paths = [os.path.normcase(os.path.abspath(os.path.join(root_abs, p))) for p in scope_rel_paths]
        matched_repos = []
        for r in repos:
            r_norm = os.path.normcase(os.path.abspath(r["path"]))
            if r.get("component") == service_id:
                matched_repos.append(r)
                continue
            for sa in scope_abs_paths:
                try:
                    common = os.path.commonpath([r_norm, sa])
                    if common in (r_norm, sa):
                        matched_repos.append(r)
                        break
                except ValueError:
                    continue
        if matched_repos:
            selected_repos = matched_repos

    collected: List[str] = []
    warnings: List[str] = []
    root_norm = os.path.normcase(root_abs)

    for r in selected_repos:
        r_path = os.path.abspath(r["path"])
        comp = r.get("component")
        fallback_br = r.get("target_branch") or (get_target_branch(root_abs, component=comp) if comp else "")
        r_files, warn = _git_changed_files_in_repo(r_path, base_ref=base_ref, fallback_branch=fallback_br)
        if warn:
            warnings.append(warn)
        is_same_as_root = os.path.normcase(r_path) == root_norm
        rel_prefix = "" if is_same_as_root else os.path.relpath(r_path, root_abs).replace("\\", "/").strip("/")
        for fp in r_files:
            full_rel = f"{rel_prefix}/{fp}" if rel_prefix else fp
            collected.append(full_rel.replace("\\", "/"))

    return sorted(set(collected)), warnings


def _detect_git_changed_files(project_root: str, base_ref: str = "", service_id: str = "") -> List[str]:
    files, _ = _detect_git_changed_files_detailed(project_root, base_ref=base_ref, service_id=service_id)
    return files


def _match_hotspots(files: List[str], hotspot_set: Set[str]) -> List[str]:
    """Match changed files against historical hotspot paths (both workspace-relative and repo-relative)."""
    if not files or not hotspot_set:
        return []
    matched = []
    for f in files:
        norm = normalize_rel_path(f)
        if norm in hotspot_set:
            matched.append(norm)
            continue
        if "/" in norm and norm.split("/", 1)[1] in hotspot_set:
            matched.append(norm)
            continue
        if any(h.endswith("/" + norm) for h in hotspot_set):
            matched.append(norm)
    return sorted(set(matched))

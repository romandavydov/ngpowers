#!/usr/bin/env python3
"""
tracker_detector.py - Git & Workspace Issue Tracker Auto-Detector for NGPowers Onboarding.

Scans root and polyrepo Git repositories (commit subjects, branch names, and changed paths)
plus existing NGPowers docs to classify tracker topology into one of 5 modes:
  - local_ephemeral
  - external_single
  - polyrepo_per_component
  - monorepo_multi_tracker
  - hybrid
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from ngpowers.core.config import (
    bootstrap_framework_paths,
    discover_git_repos,
    get_docs_path,
    get_project_root,
    load_config,
    resolve_component_paths,
)

bootstrap_framework_paths()

ISSUE_KEY_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9]{1,9})-(\d+)(?![A-Za-z0-9])")
GITHUB_ISSUE_RE = re.compile(r"(?:^|\s|\(|\[)#(\d+)\b")
CONVENTIONAL_COMMIT_RE = re.compile(
    r"^(?:feat|fix|chore|docs|refactor|test|ci|build|perf|style|revert)(?:\([^)]+\))?!?:\s",
    re.IGNORECASE,
)

NOISE_PREFIXES: Set[str] = {
    "UTF", "SHA", "MD", "HTTP", "HTTPS", "TLS", "SSL", "ISO", "RFC",
    "ADR", "CVSS", "CVE", "CWE", "OWASP", "AES", "RSA", "HMAC", "JWT",
    "ECDSA", "ED", "SQL", "PG", "NATS", "K8S", "CI", "CD", "E2E",
    "UI", "UX", "API", "SDK", "CLI", "GRPC", "REST", "JSON", "YAML",
    "XML", "CSV", "PNG", "SVG", "FZ", "WIP", "TODO", "FIXME", "PR",
    "MR", "ERR", "OK", "RC", "DEV", "PROD", "STAGE", "OS", "CPU",
    "RAM", "GB", "MB", "KB", "MS", "NS", "US", "X86", "AMD", "ARM",
    "WIN", "LNX", "MAC", "TCP", "UDP", "DNS", "IP", "V1", "V2", "V3",
}


def _run_git(repo_root: str, args: Sequence[str], timeout: int = 8) -> Tuple[int, str]:
    try:
        proc = subprocess.run(
            ["git", "-C", repo_root, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return proc.returncode, (proc.stdout or "").strip()
    except Exception:
        return 1, ""


def _suggest_abbreviation(project_name: str) -> str:
    """Derive a clean 2-4 char uppercase abbreviation from a project/directory name."""
    raw = str(project_name or "").strip()
    if not raw or raw.lower() == "unknown":
        return "NGP"
    # Split camelCase + separators
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", raw)
    words = [w for w in re.split(r"[^A-Za-z0-9]+", spaced) if w]
    if len(words) >= 2:
        abbr = "".join(w[0].upper() for w in words[:4])
        if 2 <= len(abbr) <= 5 and abbr not in NOISE_PREFIXES:
            return abbr
    clean = re.sub(r"[^A-Za-z0-9]", "", raw).upper()
    if len(clean) >= 3:
        cand = clean[:3]
        if cand not in NOISE_PREFIXES:
            return cand
    return "NGP"


def _scan_docs_prefixes(project_root: str, comp_entries: Sequence[Dict[str, str]]) -> Dict[str, Dict[str, Any]]:
    """Scan existing docs/{epics,active,archive} across root and components for tracker prefixes."""
    roots: List[str] = []
    for dtype in ("epics", "active", "archive"):
        p = get_docs_path(dtype, project_root)
        if os.path.isdir(p):
            roots.append(p)
    for comp in comp_entries:
        c_abs = comp.get("abs_path")
        if not c_abs or not os.path.isdir(c_abs):
            continue
        for dtype in ("epics", "active", "archive"):
            p = os.path.join(c_abs, "docs", dtype)
            if os.path.isdir(p) and p not in roots:
                roots.append(p)

    stats: Dict[str, Dict[str, Any]] = {}
    for base in roots:
        for _r, dirs, files in os.walk(base):
            for name in list(dirs) + list(files):
                stem = name[:-3] if name.lower().endswith(".md") else name
                m = re.match(r"^([A-Z][A-Z0-9]{1,9})[-_](\d+)(?:$|[^0-9])", stem)
                if not m:
                    continue
                pref, num_s = m.group(1).upper(), m.group(2)
                if pref in NOISE_PREFIXES or pref == "EPIC":
                    continue
                rec = stats.setdefault(pref, {"count": 0, "max_number": 0})
                rec["count"] += 1
                rec["max_number"] = max(rec["max_number"], int(num_s))
    return stats


def _sample_prefix_paths(repo_path: str, prefix: str, max_commits: int = 15) -> List[str]:
    """Find top-level directories frequently modified by commits mentioning <prefix>-<N>."""
    rc, out = _run_git(
        repo_path,
        [
            "log",
            "-n",
            str(max_commits),
            f"--grep={prefix}-",
            "--extended-regexp",
            "--name-only",
            "--format=",
        ],
    )
    if rc != 0 or not out:
        return []
    dir_counts: Dict[str, int] = {}
    for line in out.splitlines():
        rel = line.strip().replace("\\", "/")
        if not rel or "/" not in rel:
            continue
        parts = rel.split("/")
        top = "/".join(parts[:2]) if parts[0] in ("services", "apps", "packages", "libs", "modules") and len(parts) > 1 else parts[0]
        dir_counts[top] = dir_counts.get(top, 0) + 1
    ranked = sorted(dir_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return [d for d, _ in ranked[:3]]


def _inspect_single_repo(repo: Dict[str, Any], limit: int = 200) -> Dict[str, Any]:
    """Inspect commit history and branches of a single Git repository."""
    rpath = repo["path"]
    rc, log_out = _run_git(rpath, ["log", f"-n{int(limit)}", "--format=%ct|%s"])
    commits: List[Tuple[int, str]] = []
    if rc == 0 and log_out:
        for line in log_out.splitlines():
            if "|" not in line:
                continue
            ts_raw, subj = line.split("|", 1)
            try:
                ts = int(ts_raw.strip())
            except ValueError:
                ts = 0
            commits.append((ts, subj.strip()))

    rc_br, br_out = _run_git(rpath, ["branch", "-a", "--format=%(refname:short)"])
    branches = [b.strip() for b in br_out.splitlines() if b.strip()] if rc_br == 0 and br_out else []

    prefix_stats: Dict[str, Dict[str, Any]] = {}
    commits_with_key = 0
    conventional_count = 0
    gh_issue_count = 0
    newest_commit_ts = max((ts for ts, _ in commits), default=0)

    def _record(pref: str, num: int, ts: int, source: str, idx: int) -> None:
        rec = prefix_stats.setdefault(
            pref,
            {
                "prefix": pref,
                "commit_count": 0,
                "branch_count": 0,
                "max_number": 0,
                "last_seen_ts": 0,
                "recent_hits": 0,
                "is_legacy": False,
                "top_dirs": [],
            },
        )
        if source == "commit":
            rec["commit_count"] += 1
            if commits and idx < max(1, len(commits) // 3):
                rec["recent_hits"] += 1
        else:
            rec["branch_count"] += 1
        rec["max_number"] = max(rec["max_number"], num)
        if ts > rec["last_seen_ts"]:
            rec["last_seen_ts"] = ts

    for idx, (ts, subj) in enumerate(commits):
        if CONVENTIONAL_COMMIT_RE.match(subj):
            conventional_count += 1
        if GITHUB_ISSUE_RE.search(subj):
            gh_issue_count += 1
        seen_in_commit: Set[str] = set()
        for m in ISSUE_KEY_RE.finditer(subj):
            pref, num_s = m.group(1).upper(), m.group(2)
            if pref in NOISE_PREFIXES or pref == "EPIC":
                continue
            seen_in_commit.add(pref)
            _record(pref, int(num_s), ts, "commit", idx)
        if seen_in_commit:
            commits_with_key += 1

    for br in branches:
        for m in ISSUE_KEY_RE.finditer(br):
            pref, num_s = m.group(1).upper(), m.group(2)
            if pref in NOISE_PREFIXES or pref == "EPIC":
                continue
            _record(pref, int(num_s), 0, "branch", 0)

    # Mark legacy prefixes when multiple prefixes exist and one disappeared from recent commits
    if len(prefix_stats) >= 2 and commits:
        thirty_days = 30 * 86400
        has_fresh = any(r["recent_hits"] > 0 for r in prefix_stats.values())
        if has_fresh:
            for rec in prefix_stats.values():
                if rec["recent_hits"] == 0 and rec["commit_count"] > 0 and (newest_commit_ts - rec["last_seen_ts"]) > thirty_days:
                    rec["is_legacy"] = True

    sorted_prefixes = sorted(
        prefix_stats.values(),
        key=lambda r: (r["is_legacy"], -(r["commit_count"] + r["branch_count"]), -r["last_seen_ts"], r["prefix"]),
    )
    active_prefixes = [r for r in sorted_prefixes if not r["is_legacy"] and (r["commit_count"] >= 2 or r["branch_count"] >= 1 or len(commits) < 5)]
    if not active_prefixes and sorted_prefixes:
        active_prefixes = [r for r in sorted_prefixes if not r["is_legacy"]]

    # Enrich active prefixes with directory affinity (for monorepo multi-tracker detection)
    if len(active_prefixes) >= 2:
        for rec in active_prefixes[:5]:
            rec["top_dirs"] = _sample_prefix_paths(rpath, rec["prefix"])

    total_commits = len(commits)
    dominant = active_prefixes[0]["prefix"] if active_prefixes else ""

    return {
        "name": repo.get("name") or os.path.basename(rpath),
        "component": repo.get("component") or "",
        "path": rpath,
        "commits_scanned": total_commits,
        "branches_scanned": len(branches),
        "commits_with_key": commits_with_key,
        "prefix_commit_ratio": round(commits_with_key / total_commits, 2) if total_commits else 0.0,
        "conventional_commits": conventional_count,
        "conventional_ratio": round(conventional_count / total_commits, 2) if total_commits else 0.0,
        "github_hash_refs": gh_issue_count,
        "dominant_prefix": dominant,
        "active_prefixes": active_prefixes,
        "legacy_prefixes": [r for r in sorted_prefixes if r["is_legacy"]],
        "all_prefixes": sorted_prefixes,
    }


def detect_tracker_topology(
    project_root: Optional[str] = None,
    limit: int = 200,
    lang: Optional[str] = None,
) -> Dict[str, Any]:
    """Scan workspace Git repos and docs to detect tracker mode, prefixes, and onboarding questions."""
    root_abs = os.path.abspath(project_root or get_project_root())
    cfg = load_config(root_abs)
    project_name = str((cfg.get("project") or {}).get("name") or "").strip()
    if not project_name or project_name.lower() == "unknown":
        project_name = os.path.basename(root_abs)
    suggested_abbr = _suggest_abbreviation(project_name)

    comp_entries = resolve_component_paths(root_abs)
    git_repos = discover_git_repos(root_abs)
    docs_prefixes = _scan_docs_prefixes(root_abs, comp_entries)

    repo_reports = [_inspect_single_repo(r, limit=limit) for r in git_repos]
    has_git = len(repo_reports) > 0

    repos_with_active = [r for r in repo_reports if r["active_prefixes"]]
    repos_without_active = [r for r in repo_reports if not r["active_prefixes"] and r["commits_scanned"] > 0]
    distinct_dominant = []
    for r in repos_with_active:
        dom = r["dominant_prefix"]
        if dom and dom not in distinct_dominant:
            distinct_dominant.append(dom)

    all_legacy = sorted({lp["prefix"] for r in repo_reports for lp in r["legacy_prefixes"]})

    # Classify topology
    if not repos_with_active:
        detected_mode = "local_ephemeral"
    elif len(repo_reports) == 1:
        r0 = repo_reports[0]
        if len(r0["active_prefixes"]) >= 2:
            # Check if prefixes map to distinct subdirs or teams
            detected_mode = "monorepo_multi_tracker"
        elif r0["prefix_commit_ratio"] < 0.35 and r0["conventional_ratio"] >= 0.5:
            detected_mode = "hybrid"
        else:
            detected_mode = "external_single"
    else:
        if repos_without_active:
            detected_mode = "hybrid"
        elif len(distinct_dominant) >= 2:
            detected_mode = "polyrepo_per_component"
        else:
            detected_mode = "external_single"

    # Build recommended config
    comp_overrides: Dict[str, str] = {}
    if detected_mode == "local_ephemeral":
        default_prefix = "NGP"
        commit_policy = "optional"
        ext_system = ""
    elif detected_mode == "external_single":
        default_prefix = distinct_dominant[0]
        commit_policy = "required"
        ext_system = "jira"
    elif detected_mode == "polyrepo_per_component":
        default_prefix = "NGP"
        commit_policy = "required"
        ext_system = "jira"
        for r in repos_with_active:
            comp_key = r.get("component") or r.get("name")
            if comp_key and r["dominant_prefix"]:
                comp_overrides[comp_key] = r["dominant_prefix"]
    elif detected_mode == "monorepo_multi_tracker":
        default_prefix = distinct_dominant[0] if distinct_dominant else "NGP"
        commit_policy = "required"
        ext_system = "jira"
        r0 = repo_reports[0]
        for rec in r0["active_prefixes"]:
            for d in rec.get("top_dirs", []):
                # Match configured component path if available
                matched_comp = next(
                    (c["name"] for c in comp_entries if c["raw_path"].strip("./") == d),
                    d,
                )
                comp_overrides.setdefault(matched_comp, rec["prefix"])
    else:  # hybrid
        default_prefix = "NGP"
        commit_policy = "external_only" if len(repo_reports) == 1 else "optional"
        ext_system = "jira" if repos_with_active else ""
        for r in repos_with_active:
            comp_key = r.get("component") or r.get("name")
            if comp_key and r["dominant_prefix"]:
                comp_overrides[comp_key] = r["dominant_prefix"]

    recommended_config: Dict[str, Any] = {
        "tracker": {
            "mode": detected_mode,
            "default_prefix": default_prefix,
            "commit_id_policy": commit_policy,
            "legacy_prefixes": all_legacy,
            "external_system": ext_system,
        }
    }
    if comp_overrides:
        recommended_config["components"] = {
            cname: {"tracker_prefix": pref} for cname, pref in sorted(comp_overrides.items())
        }

    def _build_onboarding_questions(
        detected_mode: str,
        suggested_abbr: str,
        docs_prefixes: Dict[str, Any],
        repos_with_active: List[Dict[str, Any]],
        distinct_dominant: List[str],
        comp_overrides: Dict[str, str],
        lang: str,
    ) -> List[Dict[str, Any]]:
        qs: List[Dict[str, Any]] = []
        if detected_mode == "local_ephemeral":
            if lang == "ru":
                opts = [f"(Recommended) NGP — префикс NGPowers по умолчанию (NGP-1, NGP-2, ...)"]
                if suggested_abbr != "NGP":
                    opts.append(f"{suggested_abbr} — аббревиатура проекта ({suggested_abbr}-1, {suggested_abbr}-2, ...)")
                if docs_prefixes:
                    top_doc_pref = sorted(docs_prefixes.items(), key=lambda kv: -kv[1]["count"])[0][0]
                    if top_doc_pref not in ("NGP", suggested_abbr):
                        opts.append(f"{top_doc_pref} — найден в существующих docs/ ({top_doc_pref}-1, ...)")
                opts.append("Указать внешний трекер / свой префикс вручную")
                qs.append({
                    "id": "tracker_prefix",
                    "question": "Внешний трекер в Git не обнаружен. Какой префикс задач использовать в NGPowers?",
                    "options": opts,
                })
                qs.append({
                    "id": "commit_id_policy",
                    "question": "Как использовать локальный префикс (NGP-N) в Git-коммитах и ветках?",
                    "options": [
                        "(Recommended) optional — включать по желанию, но хранить external_key если появится внешний трекер",
                        "required — всегда добавлять ID (NGP-N: ...) в ветки и коммиты",
                        "none — только Conventional Commits в Git, ID NGP-N живёт только внутри docs/ и state.db",
                    ],
                })
            else:
                opts = ["(Recommended) NGP — default NGPowers prefix (NGP-1, NGP-2, ...)"]
                if suggested_abbr != "NGP":
                    opts.append(f"{suggested_abbr} — project abbreviation ({suggested_abbr}-1, {suggested_abbr}-2, ...)")
                if docs_prefixes:
                    top_doc_pref = sorted(docs_prefixes.items(), key=lambda kv: -kv[1]["count"])[0][0]
                    if top_doc_pref not in ("NGP", suggested_abbr):
                        opts.append(f"{top_doc_pref} — found in existing docs/ ({top_doc_pref}-1, ...)")
                opts.append("Specify external tracker / custom prefix manually")
                qs.append({
                    "id": "tracker_prefix",
                    "question": "No external tracker detected in Git. Which task ID prefix should NGPowers use?",
                    "options": opts,
                })
                qs.append({
                    "id": "commit_id_policy",
                    "question": "How should local task IDs (NGP-N) be used in Git branches and commits?",
                    "options": [
                        "(Recommended) optional — include when useful; keep external_key for future trackers",
                        "required — always prefix branches and commits with NGP-N",
                        "none — Conventional Commits only in Git; NGP-N lives in docs/ and state.db",
                    ],
                })
        elif detected_mode == "external_single":
            dom = distinct_dominant[0]
            max_num = repos_with_active[0]["active_prefixes"][0]["max_number"]
            if lang == "ru":
                qs.append({
                    "id": "confirm_detected_tracker",
                    "question": f"В Git обнаружен единый трекер '{dom}' (макс. номер {max_num}). Подтвердить этот формат для NGPowers?",
                    "options": [
                        f"(Recommended) Да, использовать '{dom}' (режим external_single)",
                        f"Гибридный режим: в NGPowers нумеровать как NGP-N, а '{dom}-...' писать в external_key",
                        "Использовать только локальный префикс NGP",
                    ],
                })
            else:
                qs.append({
                    "id": "confirm_detected_tracker",
                    "question": f"Single tracker '{dom}' detected in Git (max number {max_num}). Use it in NGPowers?",
                    "options": [
                        f"(Recommended) Yes, use '{dom}' (external_single mode)",
                        f"Hybrid: allocate NGP-N in NGPowers and store '{dom}-...' in external_key",
                        "Use local prefix NGP only",
                    ],
                })
        elif detected_mode in ("polyrepo_per_component", "monorepo_multi_tracker", "hybrid"):
            mapping_desc = ", ".join(f"{k}->{v}" for k, v in sorted(comp_overrides.items())) or ", ".join(distinct_dominant)
            if lang == "ru":
                qs.append({
                    "id": "confirm_multi_tracker",
                    "question": f"Обнаружена смешанная/мульти-трекерная структура ({detected_mode}): {mapping_desc}. Как настроить нумерацию?",
                    "options": [
                        f"(Recommended) Сохранить per-component префиксы ({mapping_desc}), а общие кросс-репо эпики вести под 'NGP'",
                        "Унифицировать всё под единый проектный префикс NGP (внешние ключи хранить в external_key)",
                        "Настроить соответствие вручную по каждому компоненту",
                    ],
                })
            else:
                qs.append({
                    "id": "confirm_multi_tracker",
                    "question": f"Mixed/multi-tracker layout detected ({detected_mode}): {mapping_desc}. How should numbering be configured?",
                    "options": [
                        f"(Recommended) Keep per-component prefixes ({mapping_desc}) and track cross-repo epics under 'NGP'",
                        "Unify everything under NGP (store external keys in external_key)",
                        "Configure per-component mapping manually",
                    ],
                })
        return qs

    from ngpowers.core.config import resolve_project_language
    eff_lang = (
        ("ru" if str(lang).lower().startswith("ru") else "en")
        if lang
        else resolve_project_language(root_abs)
    )
    onboarding_questions = _build_onboarding_questions(
        detected_mode, suggested_abbr, docs_prefixes, repos_with_active, distinct_dominant, comp_overrides, eff_lang
    )

    return {
        "status": "success",
        "project_root": root_abs,
        "project_name": project_name,
        "suggested_project_prefix": suggested_abbr,
        "has_git": has_git,
        "detected_mode": detected_mode,
        "repos_scanned": len(repo_reports),
        "repos": repo_reports,
        "docs_prefixes": docs_prefixes,
        "recommended_config": recommended_config,
        "onboarding_questions": onboarding_questions,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Git & Workspace Tracker Auto-Detector")
    parser.add_argument("--project-root", "--root", "--dir", dest="project_root", default=None)
    parser.add_argument("--limit", type=int, default=200, help="Max commits to inspect per Git repo")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    report = detect_tracker_topology(project_root=args.project_root, limit=args.limit)
    if args.json or True:
        print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

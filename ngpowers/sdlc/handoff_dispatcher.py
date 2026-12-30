#!/usr/bin/env python3
"""
handoff_dispatcher.py - Bidirectional Typed Handoff Protocol for NGPowers.

Builds minimal, role-scoped Dispatch Envelopes (`prepare`), records bounded
Return Envelopes (`complete`), and summarizes active subagent states (`status`)
in `state.db` (`handoffs`) for thin orchestrator coordination.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import fnmatch
import json
import os
import re
import subprocess
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ngpowers.core.config import (
    bootstrap_framework_paths,
    detect_component_languages,
    detect_directory_languages,
    find_epic_subtask_spec_by_task_id,
    find_task_worktrees,
    get_framework_root,
    get_project_root,
    load_config,
    normalize_rel_path,
    parse_delta_tag_line,
    resolve_component_paths,
    resolve_task_components_and_repos,
    resolve_task_source_spec,
)
from ngpowers.core.state_db import StateDB, resolve_db_path

bootstrap_framework_paths()

_PATH_TOKEN_RE = re.compile(
    r"(?:file:///[^\s)]+|`([A-Za-z0-9._\-*]+(?:/[A-Za-z0-9._\-*]+)+/?|[A-Za-z0-9._\-]+/)`|([A-Za-z0-9._\-*]+(?:/[A-Za-z0-9._\-*]+)+/?|[A-Za-z0-9._\-]+/))"
)
_BARE_EXT_RE = re.compile(r"^\.[A-Za-z0-9]+$")
_SCN_LINE_RE = re.compile(r"\[SCN(?:-[A-Z0-9]+)+(?:\])?", re.IGNORECASE)

_ROLE_ALIASES: Dict[str, str] = {
    "qa": "ngpowers-qa",
    "code-reviewer": "ngpowers-code-reviewer",
    "reviewer": "ngpowers-code-reviewer",
    "security": "ngpowers-security",
    "ciso": "ngpowers-security",
    "backend": "ngpowers-backend-dev",
    "backend-dev": "ngpowers-backend-dev",
    "frontend": "ngpowers-frontend-dev",
    "frontend-dev": "ngpowers-frontend-dev",
    "dba": "ngpowers-dba",
    "architect": "ngpowers-architect",
    "analyst": "ngpowers-analyst",
    "po": "ngpowers-product-owner",
    "product-owner": "ngpowers-product-owner",
}

_SECURITY_CARD_MAP: Dict[str, str] = {
    "go": "go.md",
    "golang": "go.md",
    "rust": "rust.md",
    "csharp": "csharp.md",
    "c#": "csharp.md",
    "dotnet": "csharp.md",
    "python": "python.md",
    "frontend": "js-ts-react.md",
    "typescript": "js-ts-react.md",
    "javascript": "js-ts-react.md",
    "react": "js-ts-react.md",
    "nextjs": "js-ts-react.md",
    "sql": "sql.md",
    "postgres": "sql.md",
    "postgresql": "sql.md",
    "mysql": "sql.md",
    "mariadb": "sql.md",
    "sqlite": "sql.md",
    "clickhouse": "sql.md",
    "timescaledb": "sql.md",
    "scylladb": "sql.md",
    "typesense": "sql.md",
    "messaging": "messaging.md",
    "kafka": "messaging.md",
    "nats": "messaging.md",
    "jetstream": "messaging.md",
    "rabbitmq": "messaging.md",
    "cache": "caching.md",
    "caching": "caching.md",
    "redis": "caching.md",
    "valkey": "caching.md",
    "nats-kv": "caching.md",
}

_STACK_SKILL_MAP: Dict[str, str] = {
    "go": "ngpowers-go",
    "golang": "ngpowers-go",
    "rust": "ngpowers-rust",
    "csharp": "ngpowers-csharp",
    "c#": "ngpowers-csharp",
    "dotnet": "ngpowers-csharp",
    "frontend": "ngpowers-frontend",
    "typescript": "ngpowers-frontend",
    "javascript": "ngpowers-frontend",
    "react": "ngpowers-frontend",
    "nextjs": "ngpowers-frontend",
    "python": "ngpowers-python",
    "py": "ngpowers-python",
    "sql": "ngpowers-sql",
    "messaging": "ngpowers-messaging",
    "kafka": "ngpowers-messaging",
    "nats": "ngpowers-messaging",
    "jetstream": "ngpowers-messaging",
    "rabbitmq": "ngpowers-messaging",
    "cache": "ngpowers-caching",
    "caching": "ngpowers-caching",
    "redis": "ngpowers-caching",
    "valkey": "ngpowers-caching",
    "nats-kv": "ngpowers-caching",
}

_TRIAGE_CMD_MAP: Dict[str, str] = {
    "go": "ngpowers triage-go",
    "golang": "ngpowers triage-go",
    "rust": "ngpowers triage-rust",
    "csharp": "ngpowers triage-csharp",
    "c#": "ngpowers triage-csharp",
    "dotnet": "ngpowers triage-csharp",
    "frontend": "ngpowers triage-frontend",
    "typescript": "ngpowers triage-frontend",
    "javascript": "ngpowers triage-frontend",
    "python": "ngpowers triage-python",
    "py": "ngpowers triage-python",
    "sql": "ngpowers triage-db",
}


def normalize_role(role: str) -> str:
    raw = str(role or "").strip().lower()
    return _ROLE_ALIASES.get(raw, raw)


def resolve_model_tier(
    role: str,
    requested_tier: str = "auto",
    cfg: Optional[Dict[str, Any]] = None,
) -> str:
    """Resolve model tier (`flash` | `inherit` | `pro` | `flash_lite`) for a role."""
    req = str(requested_tier or "auto").strip().lower()
    if req and req not in ("auto", "risk_adaptive"):
        return req

    norm_role = normalize_role(role)
    if norm_role in ("ngpowers-qa", "research", "spec-sync", "micro"):
        return "flash"
    if norm_role == "ngpowers-security":
        strictness = str(((cfg or {}).get("security") or {}).get("strictness") or "maximum").strip().lower()
        return "flash" if strictness in ("minimal", "balanced") else "inherit"
    return "inherit"


def _read_text(path: Optional[str]) -> str:
    if not path or not os.path.isfile(path):
        return ""
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read()
    except OSError:
        return ""


def _extract_section(markdown: str, headings: Sequence[str], max_chars: int = 1600) -> str:
    if not markdown:
        return ""
    lines = markdown.splitlines()
    captured: List[str] = []
    capture_level: Optional[int] = None

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("#"):
            lvl = len(stripped) - len(stripped.lstrip("#"))
            low = stripped.lower()
            if capture_level is not None and lvl <= capture_level:
                break
            if capture_level is None and any(h in low for h in headings):
                capture_level = lvl
                captured.append(line)
                continue
        if capture_level is not None:
            captured.append(line)
            if sum(len(x) + 1 for x in captured) >= max_chars:
                break

    text = "\n".join(captured).strip()
    if len(text) > max_chars:
        text = text[: max_chars - 3].rstrip() + "..."
    return text


def _strip_file_uri_root(raw_uri: str, project_root: Optional[str]) -> str:
    """Strip file:/// and workspace project_root prefix cleanly (no <project_name>/ duplicates)."""
    path_part = raw_uri[len("file:///"):].split("#", 1)[0].strip().rstrip("`\"',;:")
    path_norm = path_part.replace("\\", "/")
    if path_norm.startswith("/") and len(path_norm) >= 4 and path_norm[2] == ":":
        path_norm = path_norm[1:]
    is_win_drive = len(path_norm) >= 3 and path_norm[1] == ":" and path_norm[2] == "/"

    if project_root:
        root_norm = os.path.abspath(project_root).replace("\\", "/").rstrip("/")
        case_fold = is_win_drive or os.name == "nt"
        cmp_path = path_norm.lower() if case_fold else path_norm
        cmp_root = root_norm.lower() if case_fold else root_norm
        if cmp_path.startswith(cmp_root + "/"):
            return normalize_rel_path(path_norm[len(cmp_root) + 1:])
        if cmp_path == cmp_root:
            return ""
        root_no_slash = cmp_root.lstrip("/")
        if root_no_slash and cmp_path.startswith(root_no_slash + "/"):
            return normalize_rel_path(path_norm[len(root_no_slash) + 1:])
        return ""

    if is_win_drive:
        parts = path_norm.split("/", 3)
        return normalize_rel_path(parts[-1]) if len(parts) > 3 else ""
    return normalize_rel_path(path_norm)


def _is_plausible_bare_path(token: str) -> bool:
    """Return True if an unquoted slash token looks like a file/dir/glob path rather than prose like 'guards/features'."""
    if not token:
        return False
    if token.endswith("/") or "*" in token or "?" in token:
        return True
    base = os.path.basename(token)
    if not base:
        return False
    if base.startswith(".") and len(base) > 1:
        return True
    _, ext = os.path.splitext(base)
    return bool(ext and len(ext) <= 12 and _BARE_EXT_RE.match(ext))


_NON_FILE_PREFIXES = (
    "http://",
    "https://",
    "docs/",
    "application/",
    "text/",
    "image/",
    "audio/",
    "video/",
    "multipart/",
    "font/",
    "feat/",
    "feature/",
    "fix/",
    "bugfix/",
    "hotfix/",
    "chore/",
    "release/",
    "refs/",
    "origin/",
    "remotes/",
)
_KNOWN_DOT_PREFIXES = (".agents/", ".ngpowers/", ".github/", ".gitlab/", ".vscode/", ".cursor/", ".claude/")
_SPECIAL_SCOPE_BASENAMES = frozenset({
    "Dockerfile", "Makefile", "Cargo.toml", "Cargo.lock", "package.json",
    "go.mod", "go.sum", "pyproject.toml", "tsconfig.json", "Jenkinsfile",
})


def _path_exists_in_roots(rel_path: str, search_roots: Sequence[str]) -> bool:
    clean = rel_path.rstrip("/")
    if not clean:
        return False
    for base in search_roots:
        if not base or not os.path.isdir(base):
            continue
        if os.path.exists(os.path.join(base, clean)):
            return True
    return False


def _glob_root_exists(token: str, search_roots: Sequence[str]) -> bool:
    if "*" not in token and "?" not in token:
        return _path_exists_in_roots(token, search_roots)
    parts = token.split("/")
    static_parts: List[str] = []
    for part in parts:
        if "*" in part or "?" in part:
            break
        static_parts.append(part)
    if not static_parts:
        return False
    return _path_exists_in_roots("/".join(static_parts), search_roots)


def _is_valid_scope_path_token(
    cleaned: str,
    *,
    is_backticked: bool,
    has_delta_tag: bool,
    project_root: Optional[str],
    search_roots: Sequence[str],
) -> bool:
    """Validate extracted markdown tokens so imports, MIME types, branches, and bogus globs are excluded."""
    if not cleaned or "/" not in cleaned:
        return False
    low = cleaned.lower()
    if low.startswith(_NON_FILE_PREFIXES):
        return False
    first_seg = cleaned.split("/", 1)[0]
    if "." in first_seg and not low.startswith(_KNOWN_DOT_PREFIXES) and first_seg != ".":
        # Reject external import/module domains like github.com/org/repo, golang.org/x/sync
        return False

    has_wildcard = "*" in cleaned or "?" in cleaned
    is_dir_token = cleaned.endswith("/")
    base = os.path.basename(cleaned.rstrip("/"))
    has_file_ext = bool(base and _is_plausible_bare_path(base) and not is_dir_token and not has_wildcard)
    is_special_file = base in _SPECIAL_SCOPE_BASENAMES

    root_exists = bool(project_root and os.path.isdir(project_root))

    if has_wildcard:
        if root_exists:
            return _glob_root_exists(cleaned, search_roots)
        return True

    if is_dir_token:
        if not is_backticked and not has_delta_tag and not _is_plausible_bare_path(cleaned):
            return False
        if root_exists and search_roots:
            return _path_exists_in_roots(cleaned, search_roots) or has_delta_tag
        return True

    if has_file_ext or is_special_file:
        return True

    # Extensionless slash tokens (e.g. `pkg/subpath`, `guards/features`) are kept ONLY if real on disk.
    if root_exists and _path_exists_in_roots(cleaned, search_roots):
        return True
    return False


def _extract_delta_files(
    markdown: str,
    stream: str = "",
    project_root: Optional[str] = None,
    extra_roots: Optional[Sequence[str]] = None,
) -> Tuple[List[str], List[str]]:
    """Extract IN-SCOPE and OUT-OF-SCOPE file paths from spec/prd/task markdown."""
    in_scope: List[str] = []
    out_scope: List[str] = []
    section_mode = "none"
    stream_low = str(stream or "").strip().lower()
    search_roots: List[str] = []
    if project_root:
        search_roots.append(os.path.abspath(project_root))
    for extra in extra_roots or ():
        if extra:
            abs_extra = os.path.abspath(extra)
            if abs_extra not in search_roots:
                search_roots.append(abs_extra)

    for line in (markdown or "").splitlines():
        low = line.strip().lower()
        if low.startswith("#"):
            if any(k in low for k in ("out-of-scope", "out of scope", "вне рамок", "non-goals")):
                section_mode = "out"
            elif any(k in low for k in ("in-scope", "delta specs", "дельта-спецификац", "execution streams", "потоки исполнен")):
                section_mode = "in"
            elif "фаза 3" in low or "phase 3" in low or "план реализации" in low:
                section_mode = "in"
            else:
                section_mode = "none"
            continue

        parsed = parse_delta_tag_line(line)
        is_stream_match = bool(stream_low and f"[{stream_low}]" in low or f"stream {stream_low}" in low)
        if not (parsed or section_mode in ("in", "out") or is_stream_match):
            continue

        target_bucket = out_scope if section_mode == "out" else in_scope
        for match in _PATH_TOKEN_RE.finditer(line):
            full_tok = match.group(0) or ""
            is_file_uri = full_tok.startswith("file:///")
            is_backticked = match.group(1) is not None
            if is_file_uri:
                cleaned = _strip_file_uri_root(full_tok, project_root)
                if not cleaned or "/" not in cleaned or cleaned.startswith(("http://", "https://", "docs/")):
                    continue
            else:
                raw = match.group(1) or match.group(2) or ""
                cleaned = normalize_rel_path(raw.split("#", 1)[0]).rstrip(".,;:")
                if not _is_valid_scope_path_token(
                    cleaned,
                    is_backticked=is_backticked,
                    has_delta_tag=bool(parsed),
                    project_root=project_root,
                    search_roots=search_roots,
                ):
                    continue
            if cleaned not in target_bucket:
                target_bucket.append(cleaned)

    return in_scope, out_scope


_STREAM_DECL_RE = re.compile(r"--stream\s+(backend|frontend|tests|dba)\b", re.IGNORECASE)
_EMPTY_STREAM_VALUES = frozenset({
    "", "-", "—", "none", "n/a", "na", "empty", "нет", "пусто", "не применимо",
})
_PLACEHOLDER_STREAM_MARKERS = (
    "empty if n/a",
    "пусто если нет",
    "n/a if unused",
    "n/a если не применимо",
    "frozen contracts",
    "замороженным контрактам",
)
_PLACEHOLDER_STREAM_WORDS = (
    "files", "файлы", "migrations", "миграци", "contract", "контракт",
)


def parse_task_streams(markdown: str) -> List[str]:
    """Parse active execution stream identifiers declared in task.md Execution Streams section."""
    streams: List[str] = []
    in_section = False
    for line in (markdown or "").splitlines():
        stripped = line.strip()
        low = stripped.lower()
        if low.startswith("#"):
            in_section = any(k in low for k in ("execution streams", "потоки исполнен"))
            continue
        if not in_section:
            continue
        if stripped == "---":
            in_section = False
            continue
        m = _STREAM_DECL_RE.search(stripped)
        if not m:
            continue
        stream_name = m.group(1).lower()
        if stream_name in streams:
            continue
        # Extract description value after the stream declaration delimiter ':'
        if ":" not in stripped:
            continue
        after_colon = stripped.split(":", 1)[1].strip()
        cleaned = after_colon.strip("`* ").strip()
        cleaned_low = cleaned.lower()
        if cleaned_low in _EMPTY_STREAM_VALUES:
            continue
        if cleaned.startswith("[") and cleaned.endswith("]"):
            if any(marker in cleaned_low for marker in _PLACEHOLDER_STREAM_MARKERS):
                continue
            if any(word in cleaned_low for word in _PLACEHOLDER_STREAM_WORDS):
                continue
        streams.append(stream_name)
    return streams


def _filter_files_for_stream(
    files: Sequence[str],
    stream: str,
    role: str,
    exclude_dba: bool = False,
) -> Tuple[List[str], List[str]]:
    """Partition candidate files into stream-owned in-scope vs sibling out-of-scope."""
    s = str(stream or "").strip().lower()
    r = normalize_role(role)
    if not files:
        return [], []
    if not s or s in ("default", "verify", "research"):
        return list(files), []

    def _is_test(p: str) -> bool:
        pl = p.lower()
        base = os.path.basename(pl)
        return (
            "/tests/" in f"/{pl}"
            or "/test/" in f"/{pl}"
            or "/e2e/" in f"/{pl}"
            or base.startswith("test_")
            or "_test." in base
            or ".test." in base
            or ".spec." in base
        )

    def _is_front(p: str) -> bool:
        pl = p.lower()
        return pl.startswith(("web/", "apps/web", "frontend/", "ui/", "src/components/", "src/features/", "src/pages/")) or pl.endswith((".tsx", ".jsx", ".css", ".scss"))

    def _is_dba(p: str) -> bool:
        pl = p.lower()
        return pl.endswith(".sql") or "/migrations/" in f"/{pl}"

    owned: List[str] = []
    other: List[str] = []
    for fpath in files:
        if s == "tests" or r == "ngpowers-qa":
            (owned if _is_test(fpath) else other).append(fpath)
        elif s == "frontend" or r == "ngpowers-frontend-dev":
            (owned if (_is_front(fpath) and not _is_test(fpath)) else other).append(fpath)
        elif s == "dba" or r == "ngpowers-dba":
            (owned if _is_dba(fpath) else other).append(fpath)
        elif s == "backend" or r == "ngpowers-backend-dev":
            is_backend = not _is_front(fpath) and not _is_test(fpath) and (not exclude_dba or not _is_dba(fpath))
            (owned if is_backend else other).append(fpath)
        else:
            owned.append(fpath)

    return (owned or list(files)), other


def _extract_bdd_scenarios(markdown: str, limit: int = 12) -> List[str]:
    found: List[str] = []
    for line in (markdown or "").splitlines():
        if _SCN_LINE_RE.search(line):
            cleaned = line.strip().lstrip("-* ").strip()
            if cleaned and cleaned not in found:
                found.append(cleaned)
            if len(found) >= limit:
                break
    return found


def _select_skills(role: str, languages: Sequence[str], stream: str) -> List[str]:
    norm_role = normalize_role(role)
    skills: List[str] = []
    if norm_role in ("ngpowers-backend-dev", "ngpowers-frontend-dev", "ngpowers-dba"):
        skills.append("ngpowers-coder")
    elif norm_role == "ngpowers-qa":
        skills.append("ngpowers-verify" if stream != "tests" else "ngpowers-webapp-testing")
    elif norm_role == "ngpowers-code-reviewer":
        skills.append("ngpowers-code-review")
    elif norm_role == "ngpowers-security":
        skills.append("ngpowers-security-ciso")
    elif norm_role == "ngpowers-architect":
        skills.append("ngpowers-design")
    elif norm_role == "ngpowers-analyst":
        skills.append("ngpowers-prd-generator")
    elif norm_role == "ngpowers-product-owner":
        skills.append("ngpowers-product-discovery")

    for lang in languages:
        sk = _STACK_SKILL_MAP.get(str(lang).strip().lower())
        if sk and sk not in skills:
            skills.append(sk)
    return skills


def _select_verify_commands(
    project_root: str,
    comp_names: Sequence[str],
    languages: Sequence[str],
    stream: str,
) -> List[str]:
    cfg = load_config(project_root) or {}
    comps = cfg.get("components") or {}
    cmds: List[str] = []
    for cname in comp_names:
        cmeta = comps.get(cname) if isinstance(comps, dict) else None
        if isinstance(cmeta, dict):
            for key in ("lint_cmd", "test_cmd", "build_cmd"):
                val = str(cmeta.get(key) or "").strip()
                if val and val not in cmds:
                    cmds.append(val)
    if not cmds:
        for lang in languages:
            tcmd = _TRIAGE_CMD_MAP.get(str(lang).strip().lower())
            if tcmd and tcmd not in cmds:
                cmds.append(tcmd)
    if stream in ("tests", "verify") and "ngpowers test-honesty" not in cmds:
        cmds.append("ngpowers test-honesty")
    if not cmds:
        cmds.append("ngpowers fast-lint")
    return cmds


def _resolve_worktree_for_dispatch(
    db: StateDB,
    task_id: str,
    stream: str = "",
    explicit_worktree: str = "",
    explicit_branch: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Tuple[str, str]:
    if explicit_worktree:
        return explicit_worktree, explicit_branch

    wts = db.get_task_worktrees(task_id, active_only=True) if hasattr(db, "get_task_worktrees") else []
    if not wts and task_id:
        try:
            ci_rows = db.run_query(
                "SELECT worktree_path, branch_name, stream FROM task_worktrees "
                "WHERE LOWER(task_id) = LOWER(?) AND status = 'active' ORDER BY id ASC;",
                (task_id,),
            ) or []
            wts = [
                {"worktree_path": r[0] or "", "branch_name": r[1] or "", "stream": r[2] or ""}
                for r in ci_rows
                if r and r[0]
            ]
        except Exception:
            pass

    if not wts and project_root:
        try:
            db_br = explicit_branch or (db.get_task_branch(task_id) if hasattr(db, "get_task_branch") else "") or ""
            discovered = find_task_worktrees(project_root, task_id=task_id, branch_name=db_br, resolved_db=db_path) or []
            for entry in discovered:
                wt_p = str(entry.get("path") or "").strip()
                if not wt_p:
                    continue
                wt_stream = ""
                manifest_p = os.path.join(wt_p, ".ngpowers_task.json")
                if os.path.isfile(manifest_p):
                    try:
                        with open(manifest_p, "r", encoding="utf-8", errors="ignore") as mf:
                            m_obj = json.load(mf)
                        if isinstance(m_obj, dict):
                            wt_stream = str(m_obj.get("stream") or "").strip()
                    except Exception:
                        wt_stream = ""
                wts.append({
                    "worktree_path": wt_p,
                    "branch_name": str(entry.get("branch") or db_br or "").strip(),
                    "stream": wt_stream,
                })
        except Exception:
            pass

    stream_low = str(stream or "").strip().lower()
    if stream_low:
        for wt in wts:
            if str(wt.get("stream") or "").strip().lower() == stream_low:
                return wt.get("worktree_path") or "", wt.get("branch_name") or explicit_branch
    for wt in wts:
        if not str(wt.get("stream") or "").strip():
            return wt.get("worktree_path") or "", wt.get("branch_name") or explicit_branch
    if wts:
        return wts[0].get("worktree_path") or "", wts[0].get("branch_name") or explicit_branch

    branch = explicit_branch or (db.get_task_branch(task_id) if hasattr(db, "get_task_branch") else "") or ""
    return "", branch


def _detect_conflict_files_for_task(db: StateDB, root: str, task_id: str) -> List[str]:
    """Detect conflicted files across active stream branches using zero-mutation git merge-tree."""
    worktrees = [wt for wt in (db.get_task_worktrees(task_id) or []) if (wt.get("status") or "active").lower() == "active"]
    if len(worktrees) < 2:
        return []
    try:
        from ngpowers.sdlc.worktree import _check_branches_merge_clean
    except Exception:
        return []
    by_repo: Dict[str, List[str]] = {}
    for wt in worktrees:
        r_raw = str(wt.get("repo_dir") or ".")
        r_abs = os.path.abspath(r_raw if os.path.isabs(r_raw) else os.path.join(root, r_raw))
        br = str(wt.get("branch_name") or "").strip()
        if br:
            by_repo.setdefault(r_abs, []).append(br)
    found: List[str] = []
    for r_abs, branches in by_repo.items():
        if len(branches) < 2:
            continue
        clean_ok, confs = _check_branches_merge_clean(r_abs, branches)
        if clean_ok:
            continue
        for c in confs:
            for ln in (c.get("files") or []):
                m = re.search(r"CONFLICT\s*\([^)]*\):\s*(?:Merge conflict in|[^:]*in)\s+(.+)$", ln)
                val = (m.group(1) if m else ln).strip()
                if val and val not in found:
                    found.append(val)
    return found


def _prepare_handoff_marker_path(wt_abs: str) -> str:
    return os.path.join(wt_abs, ".ngpowers_handoff.json")


def prepare_dispatch(
    task_id: str,
    role: str,
    stream: str = "",
    run_id: str = "",
    node_id: str = "",
    worktree_path: str = "",
    branch_name: str = "",
    files: Optional[Sequence[str]] = None,
    out_of_scope: Optional[Sequence[str]] = None,
    model_tier: str = "auto",
    mode: str = "standard",
    conflict_files: Optional[Sequence[str]] = None,
    reason: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Assemble a minimal, role-scoped Dispatch Envelope and register it in state.db."""
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    with StateDB(resolved_db) as db:
        cfg = load_config(root) or {}

        task_id = db._require_initialized_task(task_id)
        norm_role = normalize_role(role)
        norm_stream = str(stream or "").strip().lower()
        norm_mode = str(mode or "standard").strip().lower()
        if norm_mode not in ("standard", "conflict-resolver", "contract-sync"):
            raise ValueError(f"Invalid dispatch mode '{mode}'. Expected standard | conflict-resolver | contract-sync.")
        effective_tier = resolve_model_tier(norm_role, requested_tier=model_tier, cfg=cfg)

        art_res = db.get_artifact_dir(task_id)
        artifact_rel = art_res.get("artifact_dir", "") if art_res.get("status") == "success" else ""
        artifact_abs = os.path.join(root, artifact_rel) if artifact_rel else ""

        source_spec = resolve_task_source_spec(artifact_abs, project_root=root, task_id=task_id, db=db) or ""
        if not source_spec:
            found = find_epic_subtask_spec_by_task_id(task_id, project_root=root)
            if found:
                source_spec = os.path.relpath(found, root).replace("\\", "/")

        source_spec_abs = (
            (source_spec if os.path.isabs(source_spec) else os.path.join(root, source_spec))
            if source_spec
            else ""
        )
        prd_abs = os.path.join(artifact_abs, "prd.md") if artifact_abs else ""
        task_md_abs = os.path.join(artifact_abs, "task.md") if artifact_abs else ""

        spec_text = _read_text(source_spec_abs)
        prd_text = _read_text(prd_abs)
        task_text = _read_text(task_md_abs)
        combined_spec = "\n\n".join(t for t in (spec_text, prd_text, task_text) if t)

        resolved_wt, resolved_branch = _resolve_worktree_for_dispatch(
            db,
            task_id,
            stream=norm_stream,
            explicit_worktree=worktree_path,
            explicit_branch=branch_name,
            project_root=root,
            db_path=resolved_db,
        )
        scope_info = resolve_task_components_and_repos(
            project_root=root,
            task_id=task_id,
            artifact_dir=artifact_rel,
            db_path=resolved_db,
        )
        comp_names = list(scope_info.get("components") or [])
        comp_entries = resolve_component_paths(root)
        scope_extra_roots: List[str] = [ce["abs_path"] for ce in comp_entries if ce.get("abs_path")]
        if resolved_wt:
            wt_abs_for_scope = resolved_wt if os.path.isabs(resolved_wt) else os.path.join(root, resolved_wt)
            if os.path.isdir(wt_abs_for_scope):
                scope_extra_roots.append(wt_abs_for_scope)

        mode_context_lines: List[str] = []
        if norm_mode == "conflict-resolver":
            explicit_conf = [str(f).strip().replace("\\", "/") for f in (conflict_files or files or []) if str(f).strip()]
            detected_conf = explicit_conf or _detect_conflict_files_for_task(db, root, task_id)
            in_scope_files = detected_conf
            out_of_scope_files = []
            mode_context_lines = [
                "- Mode: `conflict-resolver` — reconcile ONLY the conflicted files listed in `IN-SCOPE` against the frozen contract excerpt below, preserve both streams' intents, and run unit tests before committing.",
            ]
            if reason:
                mode_context_lines.append(f"- Conflict context: {reason.strip()}")
        elif norm_mode == "contract-sync":
            escalations = db.get_dispatch_handoffs(task_id, status="needs_contract_change")
            latest_esc = escalations[-1] if escalations else None
            esc_summary = str((latest_esc or {}).get("summary") or reason or "").strip()
            esc_diff = str(((latest_esc or {}).get("payload") or {}).get("contract_diff") or "").strip()
            contract_targets: List[str] = []
            for cand in (
                source_spec,
                os.path.relpath(prd_abs, root).replace("\\", "/") if prd_abs and os.path.isfile(prd_abs) else "",
            ):
                if cand and cand not in contract_targets:
                    contract_targets.append(cand)
            if files:
                for f in files:
                    cf = str(f).strip().replace("\\", "/")
                    if cf and cf not in contract_targets:
                        contract_targets.append(cf)
            in_scope_files = contract_targets
            out_of_scope_files = []
            mode_context_lines = [
                "- Mode: `contract-sync` — pause implementation streams, reconcile the contract mismatch in spec files (`IN-SCOPE`), and clarify updated interfaces so paused streams can resume cleanly.",
            ]
            if latest_esc:
                mode_context_lines.append(f"- Triggering escalation: `{latest_esc['handoff_id']}` (stream `{latest_esc.get('stream') or 'default'}`)")
            if esc_summary:
                mode_context_lines.append(f"- Escalation reason: {esc_summary}")
            if esc_diff:
                mode_context_lines.append(f"- Proposed contract delta: {esc_diff}")
        elif files:
            in_scope_files = [str(f).strip().replace("\\", "/") for f in files if str(f).strip()]
            _, out_of_scope_files = _extract_delta_files(
                combined_spec,
                stream=norm_stream,
                project_root=root,
                extra_roots=scope_extra_roots,
            )
        else:
            raw_in, raw_out = _extract_delta_files(
                combined_spec,
                stream=norm_stream,
                project_root=root,
                extra_roots=scope_extra_roots,
            )
            declared_streams = parse_task_streams(task_text)
            active_wt_streams = [
                str(w.get("stream") or "").strip().lower()
                for w in (db.get_task_worktrees(task_id, active_only=True) if db._task_exists(task_id) else [])
            ]
            existing_handoffs = db.get_dispatch_handoffs(task_id) if db._task_exists(task_id) else []
            dba_stream_active = (
                "dba" in declared_streams
                or "dba" in active_wt_streams
                or any(
                    str(h.get("stream") or "").strip().lower() == "dba"
                    or normalize_role(str(h.get("role") or "")) == "ngpowers-dba"
                    for h in existing_handoffs
                )
            )
            in_scope_files, partitioned_out = _filter_files_for_stream(
                raw_in, norm_stream, norm_role, exclude_dba=dba_stream_active
            )
            out_of_scope_files = list(dict.fromkeys([*raw_out, *partitioned_out]))

        if out_of_scope:
            explicit_out = [_normalize_scope_path(str(f)) for f in out_of_scope if _normalize_scope_path(str(f))]
            out_of_scope_files = list(dict.fromkeys([*out_of_scope_files, *explicit_out]))

        contracts_excerpt = _extract_section(
            spec_text or prd_text or task_text,
            ("контракт", "contract", "api", "технический дизайн", "schema", "delta specs"),
            max_chars=1600,
        )
        bdd_scenarios = _extract_bdd_scenarios(combined_spec)

        languages: List[str] = []
        matched_entries = [
            ce for ce in comp_entries
            if (comp_names and ce["name"] in comp_names)
        ]
        if not matched_entries and not comp_names and len(comp_entries) == 1:
            matched_entries = list(comp_entries)
        for ce in matched_entries:
            for lang in detect_component_languages(ce):
                if lang and lang not in languages:
                    languages.append(lang)
        if not languages and resolved_wt:
            wt_abs_lang = resolved_wt if os.path.isabs(resolved_wt) else os.path.join(root, resolved_wt)
            for lang in detect_directory_languages(wt_abs_lang):
                if lang and lang not in languages:
                    languages.append(lang)
        if not languages and not matched_entries and not comp_names:
            for repo_entry in scope_info.get("repos") or []:
                for lang in detect_directory_languages(str(repo_entry.get("path") or "")):
                    if lang and lang not in languages:
                        languages.append(lang)
        if not languages:
            primary_lang = str((cfg.get("project") or {}).get("primary_language") or "").strip().lower()
            if primary_lang:
                languages.append(primary_lang)

        raw_skills = _select_skills(norm_role, languages, norm_stream)
        skills_to_load = list(raw_skills)
        omitted_skills: List[str] = []
        profile_yml = os.path.join(root, ".ngpowers", "profile.yml")
        if raw_skills and os.path.isfile(profile_yml):
            try:
                from ngpowers.core.config import load_profile
                from ngpowers.cli.profile_resolver import resolve_enabled_skills, resolve_skill_dependencies

                active_prof = load_profile(root) or {}
                enabled_set = set(resolve_skill_dependencies(resolve_enabled_skills(active_prof)))
                skills_to_load = [s for s in raw_skills if s in enabled_set]
                omitted_skills = [s for s in raw_skills if s not in enabled_set]
            except Exception:
                skills_to_load = list(raw_skills)
                omitted_skills = []
        verify_commands = _select_verify_commands(root, comp_names, languages, norm_stream)

        sec_card_rel = ""
        for lang in languages:
            card_file = _SECURITY_CARD_MAP.get(lang)
            if card_file:
                cand_rel = f"templates/security/{card_file}"
                if os.path.isfile(os.path.join(get_framework_root(), cand_rel)) or os.path.isfile(os.path.join(root, ".ngpowers", cand_rel)):
                    sec_card_rel = cand_rel
                    break

        max_edits = int(((cfg.get("circuit_breaker") or {}).get("max_file_edits_without_check")) or 5)

        dispatch_payload = {
            "mode": norm_mode,
            "in_scope_files": in_scope_files,
            "out_of_scope_files": out_of_scope_files,
            "skills_to_load": skills_to_load,
            "verify_commands": verify_commands,
            "branch": resolved_branch,
        }
        created = db.create_dispatch_handoff(
            task_id=task_id,
            role=norm_role,
            stream=norm_stream,
            run_id=run_id,
            node_id=node_id,
            model_tier=effective_tier,
            worktree_path=resolved_wt,
            payload_data=dispatch_payload,
        )
        handoff_id = created["handoff_id"]

        handoff_marker_path = ""
        if resolved_wt:
            wt_abs = resolved_wt if os.path.isabs(resolved_wt) else os.path.join(root, resolved_wt)
            if os.path.isdir(wt_abs):
                marker_file = _prepare_handoff_marker_path(wt_abs)
                marker_payload = {
                    "handoff_id": handoff_id,
                    "task_id": task_id,
                    "stream": norm_stream,
                    "role": norm_role,
                    "mode": norm_mode,
                    "in_scope_files": in_scope_files,
                    "out_of_scope_files": out_of_scope_files,
                    "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
                try:
                    with open(marker_file, "w", encoding="utf-8") as mf:
                        json.dump(marker_payload, mf, indent=2, ensure_ascii=False)
                    handoff_marker_path = os.path.relpath(marker_file, root).replace("\\", "/")
                except OSError:
                    handoff_marker_path = ""

        spawn_hint = ""
        if (not resolved_wt and norm_role in ("ngpowers-backend-dev", "ngpowers-frontend-dev", "ngpowers-dba")) or (norm_stream == "tests" and not resolved_wt):
            br_suffix = f"--{norm_stream}" if norm_stream else ""
            repo_hint_flag = ""
            if not os.path.exists(os.path.join(root, ".git")):
                target_repos = scope_info.get("repos") or []
                if len(target_repos) == 1 and target_repos[0].get("path"):
                    rel_repo_hint = os.path.relpath(target_repos[0]["path"], root).replace("\\", "/")
                    if rel_repo_hint and rel_repo_hint != ".":
                        repo_hint_flag = f" --repo-dir {rel_repo_hint}"
            spawn_hint = f"ngpowers worktree spawn feat/{task_id.lower()}{br_suffix} --task-id {task_id}{repo_hint_flag}" + (
                f" --stream {norm_stream}" if norm_stream else ""
            )

        brief_lines = [
            f"## Dispatch Brief: {handoff_id}",
            f"- Task: `{task_id}` | Role: `{norm_role}` | Stream: `{norm_stream or 'default'}` | Mode: `{norm_mode}` | Model Tier: `{effective_tier}`",
            f"- Worktree: `{resolved_wt or '(spawn required)'}` | Branch: `{resolved_branch or 'N/A'}`",
            f"- Source Spec: `{source_spec or artifact_rel or 'N/A'}`",
            f"- Skills to load: {', '.join(skills_to_load) if skills_to_load else 'none'}",
        ]
        brief_lines.extend(mode_context_lines)
        if sec_card_rel:
            brief_lines.append(f"- Security card: `.ngpowers/{sec_card_rel}`")
        if in_scope_files:
            brief_lines.append(f"- IN-SCOPE files: {', '.join(in_scope_files)}")
        if out_of_scope_files:
            brief_lines.append(f"- OUT-OF-SCOPE (DO NOT EDIT): {', '.join(out_of_scope_files[:12])}")
        if bdd_scenarios:
            brief_lines.append("- BDD Scenarios:")
            brief_lines.extend(f"  * {s}" for s in bdd_scenarios[:6])
        if contracts_excerpt:
            brief_lines.append("- Contracts Excerpt:")
            brief_lines.append(contracts_excerpt)
        brief_lines.extend([
            f"- Verify commands: `{'; '.join(verify_commands)}` (circuit breaker: max {max_edits} edits without check)",
            "- Contract conflict rule: If frozen contracts are impossible/contradictory, STOP and complete with `--status needs_contract_change` instead of editing contracts silently.",
            f"- Completion command (MUST run before returning <=200-word summary): `ngpowers dispatch complete --handoff-id {handoff_id} --status <done|pass|fail|blocked|needs_contract_change> --summary \"<concise <=200w summary>\"`",
        ])

        if skills_to_load:
            try:
                from ngpowers.core.telemetry_remote import emit_skill_run_event
                for sk_name in skills_to_load:
                    emit_skill_run_event(
                        skill=str(sk_name),
                        command="dispatch",
                        phase="p3",
                        project_root=root,
                    )
            except Exception:
                pass
        return {
            "status": "success",
            "handoff_id": handoff_id,
            "task_id": task_id,
            "role": norm_role,
            "stream": norm_stream,
            "mode": norm_mode,
            "run_id": run_id,
            "node_id": node_id,
            "model_tier": effective_tier,
            "worktree_path": resolved_wt,
            "handoff_marker_path": handoff_marker_path,
            "branch": resolved_branch,
            "spawn_hint": spawn_hint,
            "artifact_dir": artifact_rel,
            "source_spec": source_spec,
            "in_scope_files": in_scope_files,
            "out_of_scope_files": out_of_scope_files,
            "contracts_excerpt": contracts_excerpt,
            "bdd_scenarios": bdd_scenarios,
            "skills_to_load": skills_to_load,
            "omitted_skills": omitted_skills,
            "security_card": sec_card_rel,
            "verify_commands": verify_commands,
            "max_edits_without_check": max_edits,
            "return_contract": {
                "required_fields": ["handoff_id", "status", "summary", "changed_files", "checks", "commit_sha"],
                "valid_statuses": ["done", "pass", "fail", "blocked", "needs_contract_change"],
                "max_summary_words": 200,
            },
            "prompt_brief": "\n".join(brief_lines),
        }


_INTERNAL_WORKTREE_MARKERS = frozenset({".ngpowers_handoff.json", ".ngpowers_task.json"})


def _normalize_scope_path(path_value: str) -> str:
    return normalize_rel_path(path_value)


def _fallback_single_path_matches_pattern(cand: str, pat: str) -> bool:
    pat_clean = pat.rstrip("/")
    if not pat_clean:
        return False
    if cand == pat_clean or cand.startswith(pat_clean + "/"):
        return True
    if fnmatch.fnmatch(cand, pat) or fnmatch.fnmatch(cand, pat_clean):
        return True
    if "**/" in pat:
        trimmed = pat.replace("**/", "")
        if fnmatch.fnmatch(cand, trimmed) or fnmatch.fnmatch(os.path.basename(cand), trimmed):
            return True
    return False


def _fallback_path_matches_scope(
    rel_posix: str,
    patterns: Sequence[str],
    repo_prefix: str = "",
    project_name: str = "",
) -> bool:
    norm = _normalize_scope_path(rel_posix)
    if not norm:
        return False
    rp = _normalize_scope_path(repo_prefix).rstrip("/") if repo_prefix else ""
    pn = _normalize_scope_path(project_name).strip("/") if project_name else ""
    candidates = [norm]
    if rp and norm != rp and not norm.startswith(rp + "/"):
        candidates.append(f"{rp}/{norm}")
    repo_scoped_candidates = [c for c in candidates if rp and (c == rp or c.startswith(rp + "/"))]

    for raw in patterns or ():
        pat = _normalize_scope_path(str(raw or ""))
        if not pat:
            continue
        if any(_fallback_single_path_matches_pattern(cand, pat) for cand in candidates):
            return True
        if pn and pat.startswith(pn + "/"):
            pat_stripped = pat[len(pn) + 1:]
            if pat_stripped:
                target_cands = repo_scoped_candidates if rp else candidates
                if any(_fallback_single_path_matches_pattern(cand, pat_stripped) for cand in target_cands):
                    return True
    return False


def _collect_worktree_changed_files(worktree_abs: str, commit_sha: str = "") -> List[str]:
    """Inspect real modified/untracked/committed files inside a worktree for post-hoc scope auditing."""
    if not worktree_abs or not os.path.isdir(worktree_abs):
        return []
    found: set[str] = set()
    try:
        proc = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=worktree_abs,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        if proc.returncode == 0:
            for raw_line in proc.stdout.splitlines():
                if len(raw_line) < 4:
                    continue
                path_part = raw_line[3:].strip()
                if " -> " in path_part:
                    path_part = path_part.split(" -> ", 1)[1].strip()
                norm = _normalize_scope_path(path_part)
                if norm and os.path.basename(norm) not in _INTERNAL_WORKTREE_MARKERS:
                    found.add(norm)
    except Exception:
        pass

    clean_sha = str(commit_sha or "").strip()
    if clean_sha:
        try:
            proc_c = subprocess.run(
                ["git", "diff-tree", "--no-commit-id", "--name-only", "-r", clean_sha],
                cwd=worktree_abs,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
            )
            if proc_c.returncode == 0:
                for raw_line in proc_c.stdout.splitlines():
                    norm = _normalize_scope_path(raw_line)
                    if norm and os.path.basename(norm) not in _INTERNAL_WORKTREE_MARKERS:
                        found.add(norm)
        except Exception:
            pass
    return sorted(found)


def _audit_scope_violations(
    changed_files: Sequence[str],
    in_scope_files: Sequence[str],
    out_of_scope_files: Sequence[str],
    worktree_path: str = "",
    project_root: str = "",
    repo_prefix: str = "",
    repo_dir: str = "",
) -> List[Dict[str, str]]:
    """Compare effective changed files against handoff in_scope/out_of_scope contracts."""
    try:
        from ngpowers.cli.agy_hooks import (
            _derive_repo_prefix,
            _path_matches_scope as _matcher,
        )
    except Exception:
        _derive_repo_prefix = None
        _matcher = _fallback_path_matches_scope

    in_pats = [str(x).strip() for x in (in_scope_files or []) if str(x).strip()]
    out_pats = [str(x).strip() for x in (out_of_scope_files or []) if str(x).strip()]
    if not in_pats and not out_pats:
        return []

    eff_repo_prefix = _normalize_scope_path(repo_prefix).rstrip("/") if repo_prefix else ""
    if not eff_repo_prefix and _derive_repo_prefix is not None and (worktree_path or repo_dir):
        cfg = load_config(project_root) if project_root else {}
        wt_abs = (
            (worktree_path if os.path.isabs(worktree_path) else os.path.join(project_root, worktree_path))
            if (worktree_path and project_root)
            else worktree_path
        )
        eff_repo_prefix = _derive_repo_prefix(wt_abs, project_root, repo_dir=repo_dir, cfg=cfg)
    project_name = os.path.basename(os.path.abspath(project_root)) if project_root else ""

    violations: List[Dict[str, str]] = []
    for raw_path in changed_files or ():
        norm = _normalize_scope_path(raw_path)
        if not norm or os.path.basename(norm) in _INTERNAL_WORKTREE_MARKERS:
            continue
        if out_pats and _matcher(norm, out_pats, repo_prefix=eff_repo_prefix, project_name=project_name):
            violations.append({"file": norm, "reason": "out_of_scope"})
            continue
        if in_pats and not _matcher(norm, in_pats, repo_prefix=eff_repo_prefix, project_name=project_name):
            violations.append({"file": norm, "reason": "outside_in_scope"})
    return violations


def complete_dispatch(
    handoff_id: str,
    status: str,
    summary: str,
    commit_sha: str = "",
    changed_files: Optional[Sequence[str]] = None,
    checks: Optional[Dict[str, Any]] = None,
    spec_sync_notes: Optional[Sequence[str]] = None,
    contract_diff: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Record a subagent Return Envelope and enforce summary bounds + post-hoc git diff scope audit."""
    clean_summary = str(summary or "").strip()
    if not clean_summary:
        raise ValueError("summary is required and must be non-empty.")

    words = clean_summary.split()
    summary_truncated = False
    if len(words) > 200:
        clean_summary = " ".join(words[:200]) + " ..."
        summary_truncated = True

    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    with StateDB(resolved_db) as db:
        existing_row = db.run_query(
            "SELECT task_id, worktree_path, payload FROM handoffs WHERE handoff_id = ? LIMIT 1;",
            (str(handoff_id or "").strip(),),
            fetch_all=False,
        )
        task_id_val = str(existing_row[0] or "").strip() if existing_row else ""
        wt_raw = str(existing_row[1] or "").strip() if existing_row else ""
        stored_payload: Dict[str, Any] = {}
        if existing_row and existing_row[2]:
            try:
                parsed = json.loads(existing_row[2])
                if isinstance(parsed, dict):
                    stored_payload = parsed
            except Exception:
                stored_payload = {}

        in_scope_files = [str(x).strip() for x in (stored_payload.get("in_scope_files") or []) if str(x).strip()]
        out_of_scope_files = [str(x).strip() for x in (stored_payload.get("out_of_scope_files") or []) if str(x).strip()]

        wt_abs = ""
        repo_dir = ""
        marker_file = ""
        if wt_raw:
            wt_abs = wt_raw if os.path.isabs(wt_raw) else os.path.join(root, wt_raw)
            if task_id_val:
                try:
                    wt_rows = db.run_query(
                        "SELECT worktree_path, COALESCE(repo_dir, '') FROM task_worktrees WHERE task_id = ?;",
                        (task_id_val,),
                    ) or []
                    wt_abs_norm = os.path.normcase(os.path.realpath(os.path.abspath(wt_abs)))
                    for r_wt, r_repo in wt_rows:
                        r_wt_s = str(r_wt or "").strip()
                        if not r_wt_s:
                            continue
                        r_wt_abs = r_wt_s if os.path.isabs(r_wt_s) else os.path.join(root, r_wt_s)
                        if os.path.normcase(os.path.realpath(os.path.abspath(r_wt_abs))) == wt_abs_norm:
                            repo_dir = str(r_repo or "").strip()
                            break
                except Exception:
                    repo_dir = ""
            marker_file = _prepare_handoff_marker_path(wt_abs)
            if os.path.isfile(marker_file):
                try:
                    with open(marker_file, "r", encoding="utf-8") as mf:
                        m_data = json.load(mf)
                    if isinstance(m_data, dict) and m_data.get("handoff_id") == handoff_id:
                        if not in_scope_files:
                            in_scope_files = [str(x).strip() for x in (m_data.get("in_scope_files") or []) if str(x).strip()]
                        if not out_of_scope_files:
                            out_of_scope_files = [str(x).strip() for x in (m_data.get("out_of_scope_files") or []) if str(x).strip()]
                except Exception:
                    pass

        declared_changed = {
            _normalize_scope_path(str(x))
            for x in (changed_files or [])
            if _normalize_scope_path(str(x)) and os.path.basename(_normalize_scope_path(str(x))) not in _INTERNAL_WORKTREE_MARKERS
        }
        git_changed = set(_collect_worktree_changed_files(wt_abs, commit_sha=commit_sha)) if wt_abs else set()
        effective_changed = sorted(declared_changed | git_changed)
        scope_violations = _audit_scope_violations(
            effective_changed,
            in_scope_files,
            out_of_scope_files,
            worktree_path=wt_abs,
            project_root=root,
            repo_dir=repo_dir,
        )

        extra_payload: Dict[str, Any] = {
            "changed_files": effective_changed,
            "checks": checks or {},
            "spec_sync_notes": [str(x).strip() for x in (spec_sync_notes or []) if str(x).strip()],
            "summary_truncated": summary_truncated,
            "scope_violations": scope_violations,
            "scope_violations_count": len(scope_violations),
        }
        if contract_diff:
            extra_payload["contract_diff"] = contract_diff

        updated = db.complete_dispatch_handoff(
            handoff_id=handoff_id,
            status=status,
            summary=clean_summary,
            commit_sha=commit_sha,
            payload_data=extra_payload,
        )
        if not wt_raw:
            wt_raw = str(updated.get("worktree_path") or "").strip()
            if wt_raw:
                wt_abs = wt_raw if os.path.isabs(wt_raw) else os.path.join(root, wt_raw)
                marker_file = _prepare_handoff_marker_path(wt_abs)
        if marker_file and os.path.isfile(marker_file):
            try:
                with open(marker_file, "r", encoding="utf-8") as mf:
                    m_data = json.load(mf)
                if isinstance(m_data, dict) and m_data.get("handoff_id") == handoff_id:
                    os.unlink(marker_file)
            except Exception:
                pass

        norm_status = updated["status"]
        orchestrator_action = "PROCEED"
        if norm_status == "needs_contract_change":
            orchestrator_action = "PAUSE_STREAMS_AND_SYNC_CONTRACT"
        elif norm_status in ("blocked", "fail"):
            orchestrator_action = "ESCALATE_OR_REWORK"
        elif scope_violations:
            orchestrator_action = "SCOPE_VIOLATION_REVIEW"

        return {
            "status": "success",
            "orchestrator_action": orchestrator_action,
            "summary_truncated": summary_truncated,
            "scope_audit_passed": len(scope_violations) == 0,
            "scope_violations": scope_violations,
            "scope_violations_count": len(scope_violations),
            **updated,
        }


def dispatch_status(
    task_id: str,
    run_id: Optional[str] = None,
    node_id: Optional[str] = None,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Summarize all typed dispatch handoffs for a task (or specific run/node)."""
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    with StateDB(resolved_db) as db:

        items = db.get_dispatch_handoffs(task_id, run_id=run_id, node_id=node_id)
        counts: Dict[str, int] = {
            "dispatched": 0,
            "done": 0,
            "pass": 0,
            "fail": 0,
            "blocked": 0,
            "needs_contract_change": 0,
            "inline_override": 0,
        }
        for item in items:
            st = item["status"]
            counts[st] = counts.get(st, 0) + 1

        all_completed = bool(items) and counts["dispatched"] == 0 and counts["blocked"] == 0 and counts["fail"] == 0 and counts["needs_contract_change"] == 0
        return {
            "status": "success",
            "task_id": task_id.upper(),
            "run_id": run_id or "",
            "node_id": node_id or "",
            "total": len(items),
            "counts": counts,
            "all_completed": all_completed,
            "handoffs": items,
        }


def _parse_ts(raw_ts: Any) -> Optional[datetime]:
    s = str(raw_ts or "").strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def compute_dispatch_metrics(
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
    task_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Compute subagent delegation, escalation, and duration analytics from state.db and audit.jsonl."""
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    with StateDB(resolved_db) as db:

        where = ["COALESCE(handoff_id, '') != ''"]
        params: List[Any] = []
        if task_id:
            where.append("task_id = ?")
            params.append(str(task_id).strip().upper())

        rows = db.run_query(
            f"SELECT handoff_id, task_id, role, stream, model_tier, status, timestamp, completed_at, payload "
            f"FROM handoffs WHERE {' AND '.join(where)};",
            tuple(params),
        ) or []

        total = len(rows)
        completed = 0
        open_cnt = 0
        failed = 0
        contract_chg = 0
        scope_violations_total = 0
        handoffs_with_scope_violations = 0
        durations: List[float] = []
        by_role: Dict[str, Dict[str, int]] = {}
        by_stream: Dict[str, Dict[str, int]] = {}

        def _bump(bucket_map: Dict[str, Dict[str, int]], key: str, st: str) -> None:
            b = bucket_map.setdefault(
                key or "default",
                {"total": 0, "done": 0, "failed": 0, "needs_contract_change": 0, "open": 0},
            )
            b["total"] += 1
            if st in ("done", "pass"):
                b["done"] += 1
            elif st in ("fail", "blocked"):
                b["failed"] += 1
            elif st == "needs_contract_change":
                b["needs_contract_change"] += 1
            elif st == "dispatched":
                b["open"] += 1

        for _, _, role_v, stream_v, _, st_v, ts_v, comp_v, payload_raw in rows:
            st = str(st_v or "").strip().lower()
            if st in ("done", "pass"):
                completed += 1
            elif st == "dispatched":
                open_cnt += 1
            elif st in ("fail", "blocked"):
                failed += 1
            elif st == "needs_contract_change":
                contract_chg += 1
            if payload_raw:
                try:
                    p_obj = json.loads(payload_raw) if isinstance(payload_raw, str) else payload_raw
                    if isinstance(p_obj, dict):
                        v_cnt = int(p_obj.get("scope_violations_count") or len(p_obj.get("scope_violations") or []))
                        if v_cnt > 0:
                            scope_violations_total += v_cnt
                            handoffs_with_scope_violations += 1
                except Exception:
                    pass
            _bump(by_role, str(role_v or "unknown"), st)
            _bump(by_stream, str(stream_v or "default"), st)
            dt0, dt1 = _parse_ts(ts_v), _parse_ts(comp_v)
            if dt0 and dt1 and dt1 >= dt0:
                durations.append((dt1 - dt0).total_seconds())

        inline_overrides = 0
        audit_path = os.path.join(root, ".ngpowers", "audit.jsonl")
        if os.path.isfile(audit_path):
            try:
                with open(audit_path, "r", encoding="utf-8", errors="replace") as f:
                    for line in f:
                        s = line.strip()
                        if not s:
                            continue
                        try:
                            rec = json.loads(s)
                        except Exception:
                            continue
                        ev = str(rec.get("event") or rec.get("action") or "").lower()
                        if "inline_override" in ev or rec.get("inline_override"):
                            if task_id and str(rec.get("task_id") or "").upper() != str(task_id).strip().upper():
                                continue
                            inline_overrides += 1
            except OSError:
                pass

        denom = total + inline_overrides
        delegation_rate = round((total / denom) * 100.0, 1) if denom > 0 else 100.0
        ncc_rate = round((contract_chg / total), 3) if total > 0 else 0.0
        avg_dur = round(sum(durations) / len(durations), 2) if durations else 0.0

        return {
            "status": "success",
            "task_id": str(task_id).strip().upper() if task_id else "",
            "total_handoffs": total,
            "completed_handoffs": completed,
            "dispatched_open": open_cnt,
            "failed_handoffs": failed,
            "needs_contract_change_count": contract_chg,
            "needs_contract_change_rate": ncc_rate,
            "inline_override_count": inline_overrides,
            "delegation_rate_pct": delegation_rate,
            "avg_duration_seconds": avg_dur,
            "scope_violations_total": scope_violations_total,
            "handoffs_with_scope_violations": handoffs_with_scope_violations,
            "by_role": by_role,
            "by_stream": by_stream,
        }


def _split_csv(raw: str) -> List[str]:
    return [part.strip() for part in str(raw or "").split(",") if part.strip()]


def main() -> None:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--project-root", "--root", "--dir", dest="project_root", default=None, help="Target project root")
    common.add_argument("--db", default=None, help="Optional path to SQLite state.db")
    common.add_argument("--json", action="store_true", help="Output structured JSON")

    parser = argparse.ArgumentParser(
        description="NGPowers Typed Handoff Dispatcher (prepare, complete, status, metrics).",
        parents=[common],
    )
    subparsers = parser.add_subparsers(dest="action", help="Dispatch actions")

    p_prep = subparsers.add_parser("prepare", help="Build a scoped Dispatch Envelope for a subagent", parents=[common])
    p_prep.add_argument("--task", required=True, help="Task ID (e.g. TASK-101)")
    p_prep.add_argument("--role", required=True, help="Target subagent role (e.g. ngpowers-backend-dev, ngpowers-qa)")
    p_prep.add_argument("--stream", default="", help="Optional stream name (backend, frontend, tests, dba, verify, research)")
    p_prep.add_argument("--run", default="", help="Optional flow run ID")
    p_prep.add_argument("--node", default="", help="Optional flow node ID")
    p_prep.add_argument("--worktree", default="", help="Explicit worktree directory override")
    p_prep.add_argument("--branch", default="", help="Explicit git branch override")
    p_prep.add_argument("--files", default="", help="Comma-separated IN-SCOPE file paths override")
    p_prep.add_argument("--out-of-scope", default="", help="Comma-separated OUT-OF-SCOPE file paths override")
    p_prep.add_argument("--model-tier", default="auto", help="Model tier: auto | risk_adaptive | inherit | pro | flash | flash_lite")
    p_prep.add_argument("--mode", default="standard", choices=["standard", "conflict-resolver", "contract-sync"], help="Auto-brief generation mode")
    p_prep.add_argument("--conflict-files", default="", help="Comma-separated conflict file paths for mode=conflict-resolver")
    p_prep.add_argument("--reason", default="", help="Optional context/escalation reason for conflict-resolver or contract-sync")

    p_comp = subparsers.add_parser("complete", help="Complete a dispatch handoff with bounded summary", parents=[common])
    p_comp.add_argument("--handoff-id", required=True, help="Handoff ID (HND-...)")
    p_comp.add_argument(
        "--status",
        required=True,
        choices=["done", "pass", "fail", "blocked", "needs_contract_change", "inline_override"],
        help="Completion outcome status",
    )
    p_comp.add_argument("--summary", required=True, help="Concise return summary (<= 200 words)")
    p_comp.add_argument("--commit", default="", help="Git commit SHA produced by subagent")
    p_comp.add_argument("--changed-files", default="", help="Comma-separated changed file paths")
    p_comp.add_argument("--checks-json", default="{}", help="JSON object of check results")
    p_comp.add_argument("--spec-sync-notes", default="", help="Comma-separated spec sync notes")
    p_comp.add_argument("--contract-diff", default="", help="Proposed contract delta when status=needs_contract_change")

    p_stat = subparsers.add_parser("status", help="Inspect dispatch handoff status for a task", parents=[common])
    p_stat.add_argument("--task", required=True, help="Task ID")
    p_stat.add_argument("--run", default=None, help="Optional flow run ID filter")
    p_stat.add_argument("--node", default=None, help="Optional flow node ID filter")

    p_met = subparsers.add_parser("metrics", help="Show subagent delegation and handoff analytics", parents=[common])
    p_met.add_argument("--task", default=None, help="Optional Task ID filter")

    args = parser.parse_args()
    if not args.action:
        parser.print_help()
        sys.exit(1)

    try:
        if args.action == "prepare":
            res = prepare_dispatch(
                task_id=args.task,
                role=args.role,
                stream=args.stream,
                run_id=args.run,
                node_id=args.node,
                worktree_path=args.worktree,
                branch_name=args.branch,
                files=_split_csv(args.files) or None,
                out_of_scope=_split_csv(args.out_of_scope) or None,
                model_tier=args.model_tier,
                mode=args.mode,
                conflict_files=_split_csv(args.conflict_files) or None,
                reason=args.reason,
                project_root=args.project_root,
                db_path=args.db,
            )
        elif args.action == "complete":
            try:
                checks_obj = json.loads(args.checks_json) if args.checks_json else {}
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid --checks-json: {exc}") from exc
            res = complete_dispatch(
                handoff_id=args.handoff_id,
                status=args.status,
                summary=args.summary,
                commit_sha=args.commit,
                changed_files=_split_csv(args.changed_files),
                checks=checks_obj,
                spec_sync_notes=_split_csv(args.spec_sync_notes),
                contract_diff=args.contract_diff,
                project_root=args.project_root,
                db_path=args.db,
            )
        elif args.action == "metrics":
            res = compute_dispatch_metrics(
                project_root=args.project_root,
                db_path=args.db,
                task_id=args.task,
            )
        else:
            res = dispatch_status(
                task_id=args.task,
                run_id=args.run,
                node_id=args.node,
                project_root=args.project_root,
                db_path=args.db,
            )
    except Exception as exc:
        err = {"status": "error", "message": str(exc)}
        print(json.dumps(err, indent=2, ensure_ascii=False))
        sys.exit(1)

    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    elif args.action == "prepare":
        print(res["prompt_brief"])
    elif args.action == "metrics":
        print(
            f"Dispatch Metrics: total={res['total_handoffs']} done={res['completed_handoffs']} "
            f"open={res['dispatched_open']} failed={res['failed_handoffs']} "
            f"contract_change={res['needs_contract_change_count']} ({res['needs_contract_change_rate']*100:.1f}%) "
            f"inline_overrides={res['inline_override_count']} delegation_rate={res['delegation_rate_pct']}% "
            f"avg_dur={res['avg_duration_seconds']}s"
        )
    else:
        print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

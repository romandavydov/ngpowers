#!/usr/bin/env python3
"""
preflight_run.py - Epic/Wave Parallel Batch Planner & Pre-Flight Reality Check for ngpowers-run.

Provides deterministic pre-coding verification before spawning worktrees:
1. Parses epic decomposition tables & subtask specs (`docs/epics/<epic>/tasks/<TASK>.md`).
2. Resolves task completion/active/worktree state from `state.db` and `docs/{active,archive}` (strictly read-only).
3. Selects the next actionable wave and groups tasks into conflict-free parallel batches capped by
   `circuit_breaker.max_parallel_dev_subagents` with `--link-task` lockstep detection.
4. Performs a Pre-Flight Reality Check (missing referenced files, post-spec commits touching target files,
   recent component churn, and stale code_map warnings) to catch spec drift before Phase 3 coding.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import subprocess
import sys
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
from urllib.parse import unquote


from ngpowers.core.config import (
    extract_task_frontmatter,
    find_epic_subtask_spec_by_task_id,
    find_git_root,
    get_default_config,
    get_docs_path,
    get_project_root,
    load_config,
    normalize_rel_path,
    parse_delta_tag_line,
    resolve_component_paths,
)
from ngpowers.core.state_db import INACTIVE_TASK_STATUSES, PLANNING_TASK_STATUSES, StateDB, resolve_db_path

TASK_ID_RE = re.compile(r"\b([A-Z][A-Z0-9]*-\d+)\b", re.IGNORECASE)
WAVE_RE = re.compile(r"(?:Wave|Волна)\s*(\d+)\b", re.IGNORECASE)
MD_LINK_RE = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
BACKTICK_PATH_RE = re.compile(r"`([A-Za-z0-9._\-]+(?:/[A-Za-z0-9._\-]+)+)`")

IGNORED_REL_PREFIXES = (
    "docs/epics/",
    "docs/active/",
    "docs/archive/",
    ".ngpowers/",
    ".agents/",
)

NO_DEP_MARKERS = frozenset({"нет", "none", "n/a", "na", "-", "—", "--", "null", ""})

NEW_FILE_MARKERS = (
    "[added]",
    "[add]",
    "[new]",  # legacy fallback; canonical NGPowers marker is [ADDED]
    "(new)",
    "(новый)",
    "новый файл",
    "новые файлы",
    "создать файл",
    "создание файла",
    "create new",
    "new file",
    "action: create",
    "status: new",
)
EXISTING_INLINE_MARKERS = ("[modified]", "[mod]", "[removed]", "[rem]", "[deleted]", "[del]")
NEW_SECTION_MARKERS = (
    "[added]",
    "[add]",
    "новые файлы",
    "new files",
    "создать файлы",
    "создаваемые файлы",
    "добавляемые файлы",
    "создания с нуля",
)
CHECKLIST_ITEM_RE = re.compile(r"^\s*[-*]\s+`?\[[ xX/]\]`?\s+")
TEST_CREATION_HINTS = ("добав", "напис", "покры", "созда", "add", "write", "cover", "create")

RELEVANT_EXTENSIONS = frozenset({
    ".py", ".rs", ".go", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
    ".cs", ".csproj", ".sln", ".java", ".kt", ".sql", ".proto",
    ".yaml", ".yml", ".toml", ".json", ".sh", ".ps1", ".md",
    ".dockerfile", ".tf", ".hcl",
})
SPECIAL_BASENAMES = frozenset({
    "Dockerfile", "Makefile", "Cargo.toml", "Cargo.lock",
    "package.json", "pyproject.toml", "uv.lock", "pylock.toml", "poetry.lock", "go.mod", "go.sum",
    ".env.example",
})
CODE_MAP_HASH_RE = re.compile(r"(?:commit|head|sha)\s*[:=]\s*`?([0-9a-f]{7,40})`?", re.IGNORECASE)
DEFAULT_SHARED_LOCK_PATTERNS: Tuple[str, ...] = (
    "go.mod",
    "go.sum",
    "Cargo.toml",
    "Cargo.lock",
    "package.json",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "pyproject.toml",
    "uv.lock",
    "pylock.toml",
    "poetry.lock",
    "routes.*",
    "main.*",
    "db/migrations/*",
)


def _get_shared_lock_patterns(cfg: Optional[Dict[str, Any]] = None) -> Tuple[str, ...]:
    raw = ((cfg or {}).get("parallelism") or {}).get("shared_lock_patterns")
    if isinstance(raw, list):
        cleaned = tuple(str(p).strip() for p in raw if str(p).strip())
        if cleaned:
            return cleaned
    return DEFAULT_SHARED_LOCK_PATTERNS


def _matches_shared_lock(rel_path: str, patterns: Sequence[str]) -> bool:
    norm = _norm_posix(rel_path)
    base = os.path.basename(norm)
    for pat in patterns:
        if fnmatch.fnmatch(base, pat) or fnmatch.fnmatch(norm, pat):
            return True
    return False


from ngpowers.core.workspace_discovery import detect_component_languages


_FRONTEND_LANGS = frozenset({"frontend", "typescript", "javascript", "react", "nextjs", "vue", "svelte", "angular"})
_BACKEND_TYPES = frozenset({"backend", "api", "service", "worker", "e2e", "tests", "qa", "db", "database"})
_FRONTEND_TYPES = frozenset({"frontend", "web", "ui", "webapp", "client", "spa", "ssr"})


def _infer_dispatch_role(
    task_item: Dict[str, Any],
    comp_entries: Optional[Sequence[Dict[str, Any]]] = None,
) -> str:
    comp_names = [str(c).strip() for c in (task_item.get("components") or []) if str(c).strip() and str(c).strip() != "."]
    if comp_names and comp_entries:
        comp_map = {str(ce.get("name") or "").lower(): ce for ce in comp_entries}
        matched = [comp_map[cn.lower()] for cn in comp_names if cn.lower() in comp_map]
        if matched:
            explicit_roles = [str(ce.get("role") or "").strip() for ce in matched if str(ce.get("role") or "").strip()]
            if len(explicit_roles) == 1:
                return explicit_roles[0]
            front_comps = 0
            for ce in matched:
                ctype = str(ce.get("type") or "").strip().lower()
                cname = str(ce.get("name") or "").strip().lower()
                langs = set(detect_component_languages(ce))
                if ctype in _BACKEND_TYPES:
                    continue
                if ctype in _FRONTEND_TYPES:
                    front_comps += 1
                    continue
                if langs & {"nextjs", "react", "vue", "svelte", "angular", "frontend"}:
                    front_comps += 1
                    continue
                if (langs & {"typescript", "javascript"}) and any(tok in cname for tok in ("web", "ui", "front", "app", "portal", "client")):
                    front_comps += 1
            if front_comps == len(matched):
                return "ngpowers-frontend-dev"

    files = list(task_item.get("referenced_files") or []) + list(task_item.get("new_files") or [])
    if files:
        front_hits = sum(
            1 for fp in files
            if fp.lower().startswith(("web/", "web-app/", "apps/web", "frontend/", "ui/", "src/components/", "src/pages/", "src/app/"))
            or fp.lower().endswith((".tsx", ".jsx", ".css", ".scss"))
        )
        if front_hits == len(files):
            return "ngpowers-frontend-dev"
    return "ngpowers-backend-dev"


def _norm_posix(path_str: str) -> str:
    return normalize_rel_path(path_str)


def _clean_md_cell(raw: str) -> str:
    return re.sub(r"[`*_]", "", raw or "").strip()


def _run_git(repo_root: str, args: Sequence[str], timeout: int = 10) -> Tuple[int, str]:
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


def _candidate_epics_roots(project_root: str) -> List[str]:
    roots: List[str] = []
    primary = get_docs_path("epics", project_root)
    if os.path.isdir(primary):
        roots.append(os.path.abspath(primary))
    for comp in resolve_component_paths(project_root):
        comp_epics = os.path.join(comp["abs_path"], "docs", "epics")
        if os.path.isdir(comp_epics) and os.path.abspath(comp_epics) not in roots:
            roots.append(os.path.abspath(comp_epics))
    return roots


def resolve_epic_dir(epic_ref: str, project_root: str) -> Optional[str]:
    """Resolve an epic directory by path, folder name, ID prefix, or substring."""
    if not epic_ref:
        return None
    raw = epic_ref.strip()
    direct = raw if os.path.isabs(raw) else os.path.join(project_root, raw)
    if os.path.isfile(direct) and os.path.basename(direct).lower() == "epic_decomposition.md":
        return os.path.dirname(os.path.abspath(direct))
    if os.path.isdir(direct) and (
        os.path.isdir(os.path.join(direct, "tasks"))
        or os.path.isfile(os.path.join(direct, "epic_decomposition.md"))
    ):
        return os.path.abspath(direct)

    low_ref = raw.lower()
    epics_roots = _candidate_epics_roots(project_root)

    # Exact match first
    for base in epics_roots:
        exact = os.path.join(base, raw)
        if os.path.isdir(exact):
            return os.path.abspath(exact)

    # Case-insensitive prefix or substring match
    for match_fn in (
        lambda entry: entry.lower() == low_ref or entry.lower().startswith(f"{low_ref}_") or entry.lower().startswith(f"{low_ref}-"),
        lambda entry: low_ref in entry.lower(),
    ):
        for base in epics_roots:
            for entry in sorted(os.listdir(base)):
                full = os.path.join(base, entry)
                if os.path.isdir(full) and match_fn(entry):
                    return os.path.abspath(full)
    return None


def resolve_subtask_spec(
    task_ref: str,
    project_root: str,
    epic_dir: Optional[str] = None,
) -> Optional[str]:
    """Resolve a subtask markdown spec by path, within an epic dir, or across project epics roots."""
    if not task_ref:
        return None
    raw = task_ref.strip()
    direct = raw if os.path.isabs(raw) else os.path.join(project_root, raw)
    if os.path.isfile(direct):
        return os.path.abspath(direct)

    low_id = raw.lower()
    if epic_dir:
        tdir = os.path.join(epic_dir, "tasks")
        if os.path.isdir(tdir):
            for fname in sorted(os.listdir(tdir)):
                if not fname.lower().endswith(".md"):
                    continue
                stem = os.path.splitext(fname)[0].lower()
                if stem == low_id or stem.startswith(f"{low_id}_") or stem.startswith(f"{low_id}-"):
                    return os.path.abspath(os.path.join(tdir, fname))

    found = find_epic_subtask_spec_by_task_id(raw, project_root=project_root)
    if found and os.path.isfile(found):
        return os.path.abspath(found)

    for base in _candidate_epics_roots(project_root):
        for entry in sorted(os.listdir(base)):
            tdir = os.path.join(base, entry, "tasks")
            if not os.path.isdir(tdir):
                continue
            for fname in sorted(os.listdir(tdir)):
                if not fname.lower().endswith(".md"):
                    continue
                stem = os.path.splitext(fname)[0].lower()
                if stem == low_id or stem.startswith(f"{low_id}_") or stem.startswith(f"{low_id}-"):
                    return os.path.abspath(os.path.join(tdir, fname))
    return None


def parse_epic_decomposition_table(epic_dir: Optional[str]) -> Dict[str, Dict[str, Any]]:
    """Parse task wave/dependency/mode/repo metadata from epic_decomposition.md tables."""
    if not epic_dir:
        return {}
    decomp_path = os.path.join(epic_dir, "epic_decomposition.md")
    if not os.path.isfile(decomp_path):
        return {}

    with open(decomp_path, "r", encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines()

    table_rows: Dict[str, Dict[str, Any]] = {}
    headers: Optional[List[str]] = None

    for line in lines:
        stripped = line.strip()
        if not stripped.startswith("|") or "|" not in stripped[1:]:
            headers = None
            continue
        cells = [c.strip() for c in stripped.strip("|").split("|")]
        if all(re.fullmatch(r":?-{2,}:?", c or "") for c in cells):
            continue

        lower_cells = [_clean_md_cell(c).lower() for c in cells]
        if headers is None and any(h in ("id", "task", "задача") for h in lower_cells):
            headers = lower_cells
            continue
        if headers is None:
            continue

        row_map = {headers[i]: cells[i] for i in range(min(len(headers), len(cells)))}
        id_cell = _clean_md_cell(row_map.get("id") or row_map.get("task") or row_map.get("задача") or "")
        m_id = TASK_ID_RE.search(id_cell)
        if not m_id:
            continue
        task_id = m_id.group(1).upper()

        wave_raw = _clean_md_cell(row_map.get("волна") or row_map.get("wave") or "")
        m_wave = WAVE_RE.search(wave_raw) or re.search(r"\b(\d+)\b", wave_raw)
        wave = int(m_wave.group(1)) if m_wave else None

        deps_raw = _clean_md_cell(
            row_map.get("зависимости") or row_map.get("depends on") or row_map.get("depends") or ""
        )
        deps = _extract_dep_ids(deps_raw, self_id=task_id)

        mode_raw = _clean_md_cell(
            row_map.get("режим / роль") or row_map.get("режим") or row_map.get("mode") or ""
        )
        repo_raw = _clean_md_cell(
            row_map.get("репозиторий / скоуп")
            or row_map.get("репозиторий")
            or row_map.get("сервис")
            or row_map.get("repo")
            or row_map.get("scope")
            or ""
        )

        table_rows[task_id] = {
            "wave": wave,
            "depends_on": deps,
            "mode_raw": mode_raw,
            "repo_raw": repo_raw,
        }
    return table_rows


def _extract_dep_ids(raw_text: str, self_id: str) -> List[str]:
    clean = (raw_text or "").strip()
    if clean.lower() in NO_DEP_MARKERS:
        return []
    found: List[str] = []
    for match in TASK_ID_RE.findall(clean):
        up = match.upper()
        if up != self_id.upper() and up not in found:
            found.append(up)
    return found


def _normalize_repo_rel(raw_ref: str, project_root: str, base_dir: Optional[str] = None) -> Optional[str]:
    """Normalize a file:/// URI or relative path to a POSIX path within project_root."""
    ref = unquote(raw_ref.strip())
    if not ref or ref.startswith(("http://", "https://", "#")):
        return None
    if "<" in ref or ">" in ref or "*" in ref:
        return None

    ref = ref.split("#", 1)[0].split("?", 1)[0].strip()
    if not ref:
        return None

    proj_abs = os.path.abspath(project_root)
    if ref.lower().startswith("file:///"):
        fs_path = ref[8:]
        # Handle Windows drive path `/d:/...` or `d:/...` vs relative `file:///docs/...`
        if len(fs_path) >= 2 and fs_path[1] == ":":
            cand = os.path.abspath(fs_path)
        else:
            cand = os.path.abspath(os.path.join(proj_abs, fs_path.lstrip("/")))
        try:
            common = os.path.commonpath([proj_abs, cand])
            if common != proj_abs:
                return None
            rel = _norm_posix(os.path.relpath(cand, proj_abs))
        except ValueError:
            return None
    else:
        rel = _norm_posix(ref)
        if os.path.isabs(ref):
            try:
                common = os.path.commonpath([proj_abs, os.path.abspath(ref)])
                if common != proj_abs:
                    return None
                rel = _norm_posix(os.path.relpath(ref, proj_abs))
            except ValueError:
                return None
        elif base_dir and (ref.startswith("../") or ref.startswith("./") or ref.startswith("..\\") or ref.startswith(".\\")):
            cand = os.path.abspath(os.path.join(base_dir, ref))
            try:
                common = os.path.commonpath([proj_abs, cand])
                if common != proj_abs:
                    return None
                rel = _norm_posix(os.path.relpath(cand, proj_abs))
            except ValueError:
                return None

    if not rel or rel.startswith("../") or rel == ".":
        return None
    if any(rel.startswith(p) for p in IGNORED_REL_PREFIXES):
        return None
    return rel


def _looks_like_repo_file(rel: str, comp_prefixes: Set[str], project_root: str, is_explicit_link: bool) -> bool:
    """Filter out prose tokens and directories so only realistic file paths are checked."""
    base = os.path.basename(rel)
    _, ext = os.path.splitext(base.lower())
    if ext not in RELEVANT_EXTENSIONS and base not in SPECIAL_BASENAMES:
        return False
    if os.path.isdir(os.path.join(project_root, rel)):
        return False
    if is_explicit_link:
        return True
    first_seg = rel.split("/", 1)[0]
    if first_seg in comp_prefixes:
        return True
    if os.path.exists(os.path.join(project_root, first_seg)):
        return True
    return False


def _is_test_file_path(rel: str) -> bool:
    norm = rel.lower()
    base = os.path.basename(norm)
    parts = norm.split("/")[:-1]
    if any(p in ("test", "tests", "__tests__") or p.endswith(("_tests", "_test")) for p in parts):
        return True
    return base.startswith("test_") or "_test." in base or ".test." in base or ".spec." in base


def _header_indicates_new_files(text: str) -> bool:
    """Return True when a section or group header strictly denotes newly added files."""
    low = text.lower()
    has_existing = any(t in low for t in (*EXISTING_INLINE_MARKERS, "модификац", "изменяем", "удаляем"))
    has_new = any(t in low for t in NEW_SECTION_MARKERS)
    return has_new and not has_existing


def _classify_spec_line(line: str, in_new_section: bool) -> str:
    """Classify a spec line as 'new', 'existing', or 'untagged'."""
    parsed = parse_delta_tag_line(line)
    if parsed:
        return "new" if parsed[0] == "ADDED" else "existing"
    low = line.lower()
    has_existing = any(m in low for m in EXISTING_INLINE_MARKERS)
    has_new_marker = any(m in low for m in NEW_FILE_MARKERS)
    if has_existing and not has_new_marker:
        return "existing"
    if has_new_marker:
        return "new"
    if in_new_section and ("create" in low or "создат" in low or "добавит" in low or line.strip().startswith(("-", "*"))):
        return "new"
    return "untagged"


def _line_indicates_new_file(line: str, in_new_section: bool) -> bool:
    """Return True when a spec line declares or describes a newly created file."""
    return _classify_spec_line(line, in_new_section) == "new"


def _resolve_task_components(
    metadata_blob: str,
    repo_scope: str,
    file_paths: Sequence[str],
    comp_entries: Sequence[Dict[str, str]],
) -> List[str]:
    matched: List[str] = []
    if not comp_entries:
        return ["."]

    search_text = f"{repo_scope}\n{metadata_blob}".lower()
    for comp in comp_entries:
        name = comp["name"]
        raw_path = _norm_posix(comp["raw_path"])
        prefix = f"{raw_path}/" if raw_path != "." else ""
        if any(
            (prefix and fp.startswith(prefix)) or raw_path == "."
            for fp in file_paths
        ) and raw_path != ".":
            if name not in matched:
                matched.append(name)
            continue
        if name.lower() in search_text or (raw_path != "." and raw_path.lower() in search_text):
            if name not in matched:
                matched.append(name)

    if matched:
        return matched
    if len(comp_entries) == 1:
        return [comp_entries[0]["name"]]
    return ["."]


def parse_subtask_spec(
    spec_path: str,
    project_root: str,
    comp_entries: Sequence[Dict[str, str]],
    epic_table_row: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Parse wave, dependencies, parallel mode, components, and file references from a subtask spec."""
    with open(spec_path, "r", encoding="utf-8", errors="replace") as f:
        content = f.read()

    filename = os.path.basename(spec_path)
    stem = os.path.splitext(filename)[0]
    m_id = TASK_ID_RE.search(stem) or TASK_ID_RE.search(content[:400])
    task_id = m_id.group(1).upper() if m_id else stem.upper()

    m_title = re.search(r"^#\s+.*?(?:—|-|:)\s*(.+)$", content, re.MULTILINE)
    title = m_title.group(1).strip() if m_title else stem

    lines = content.splitlines()
    header_block = "\n".join(lines[:35])
    table_row = epic_table_row or {}

    fm = extract_task_frontmatter(spec_path)

    # Wave resolution (YAML frontmatter takes precedence over header lines)
    wave: Optional[int] = None
    fm_wave_raw = fm.get("wave") if fm else None
    if fm_wave_raw is not None and not isinstance(fm_wave_raw, bool) and str(fm_wave_raw).strip() != "":
        fm_wave_str = str(fm_wave_raw).strip()
        if fm_wave_str.isdigit():
            wave = int(fm_wave_str)
        else:
            m_fm_w = WAVE_RE.search(fm_wave_str)
            if m_fm_w:
                wave = int(m_fm_w.group(1))
    if wave is None:
        for line in lines[:35]:
            if "волна" in line.lower() or "wave" in line.lower():
                segment = re.split(r"\||\bdepends\s*on\b|зависимости", line, maxsplit=1, flags=re.IGNORECASE)[0]
                m_w = WAVE_RE.search(segment)
                if m_w:
                    wave = int(m_w.group(1))
                    break
    if wave is None:
        wave = table_row.get("wave") if table_row.get("wave") is not None else 0

    # Dependencies resolution (prefer explicit `Depends On:` segment; avoid matching composite `Волна и Зависимости:`)
    depends_on: List[str] = []
    found_dep_line = False
    for line in lines[:35]:
        m_dep = re.search(r"\*{0,2}depends\s*on\*{0,2}\s*:\*{0,2}\s*([^|\n]+)", line, re.IGNORECASE)
        if not m_dep:
            m_dep = re.search(r"(?:^|\|\s*)\*{0,2}зависимости\*{0,2}\s*:\*{0,2}\s*([^|\n]+)", line, re.IGNORECASE)
        if m_dep:
            depends_on = _extract_dep_ids(m_dep.group(1), self_id=task_id)
            found_dep_line = True
            break
    if not found_dep_line and fm and fm.get("depends_on"):
        fm_deps = fm.get("depends_on")
        raw_dep_text = ", ".join(str(x) for x in fm_deps) if isinstance(fm_deps, list) else str(fm_deps)
        depends_on = _extract_dep_ids(raw_dep_text, self_id=task_id)
        if depends_on:
            found_dep_line = True
    if not found_dep_line and table_row.get("depends_on"):
        depends_on = list(table_row["depends_on"])

    # Mode resolution (parallel by default unless explicitly Sequential / Foundation / Wave 0)
    mode_source = f"{header_block}\n{table_row.get('mode_raw', '')}".lower()
    is_explicit_seq = any(tok in mode_source for tok in ("sequential", "последоват", "foundation"))
    if "parallel" in mode_source or "параллел" in mode_source:
        mode = "sequential" if is_explicit_seq else "parallel"
    elif is_explicit_seq or int(wave or 0) == 0:
        mode = "sequential"
    else:
        mode = "parallel"

    # Extract referenced existing files vs explicitly marked new files
    comp_prefixes: Set[str] = {
        _norm_posix(c["raw_path"]).split("/", 1)[0]
        for c in comp_entries
        if c.get("raw_path") and c["raw_path"] != "."
    }
    ordered_candidates: List[str] = []
    explicit_new_set: Set[str] = set()
    explicit_existing_set: Set[str] = set()
    in_new_section = False
    in_new_group = False
    out_of_scope_level: Optional[int] = None

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("#"):
            h_level = len(stripped) - len(stripped.lstrip("#"))
            low_h = stripped.lower()
            if out_of_scope_level is not None and h_level <= out_of_scope_level:
                out_of_scope_level = None
            if any(k in low_h for k in ("out-of-scope", "out of scope", "вне рамок", "non-goals")):
                out_of_scope_level = h_level
                in_new_section = False
                in_new_group = False
                continue

        if out_of_scope_level is not None:
            continue

        if stripped.startswith("#"):
            in_new_section = _header_indicates_new_files(stripped)
            in_new_group = False

        candidates: List[Tuple[str, bool]] = []
        for uri in MD_LINK_RE.findall(line):
            candidates.append((uri, True))
        for bpath in BACKTICK_PATH_RE.findall(line):
            candidates.append((bpath, False))

        is_top_level_bullet = bool(re.match(r"^[-*]\s+", line))
        if not candidates and is_top_level_bullet:
            if stripped.rstrip("*_ ").endswith(":"):
                in_new_group = _header_indicates_new_files(stripped)
            else:
                in_new_group = False
        elif is_top_level_bullet:
            in_new_group = False

        line_role = _classify_spec_line(line, in_new_section or in_new_group)
        low_line = line.lower()
        is_checklist_test_creation = (
            line_role == "untagged"
            and bool(CHECKLIST_ITEM_RE.match(line))
            and any(hint in low_line for hint in TEST_CREATION_HINTS)
        )

        spec_dir = os.path.dirname(os.path.abspath(spec_path))
        for raw_ref, is_link in candidates:
            rel = _normalize_repo_rel(raw_ref, project_root, base_dir=spec_dir)
            if not rel:
                continue
            if not _looks_like_repo_file(rel, comp_prefixes, project_root, is_explicit_link=is_link):
                continue
            if rel not in ordered_candidates:
                ordered_candidates.append(rel)
            if line_role == "existing":
                explicit_existing_set.add(rel)
            elif line_role == "new":
                explicit_new_set.add(rel)
            elif (
                is_checklist_test_creation
                and _is_test_file_path(rel)
                and not os.path.isfile(os.path.join(project_root, rel))
            ):
                explicit_new_set.add(rel)

    referenced_files = [
        rel for rel in ordered_candidates
        if rel in explicit_existing_set or rel not in explicit_new_set
    ]
    new_files = [
        rel for rel in ordered_candidates
        if rel in explicit_new_set and rel not in explicit_existing_set
    ]

    metadata_lines = "\n".join(
        ln for ln in lines[:35]
        if any(k in ln.lower() for k in ("стек", "репозитор", "сервис", "скоуп", "scope", "stack", "repo", "component"))
    )
    components = _resolve_task_components(
        metadata_blob=metadata_lines,
        repo_scope=str(table_row.get("repo_raw") or ""),
        file_paths=referenced_files + new_files,
        comp_entries=comp_entries,
    )

    return {
        "task_id": task_id,
        "folder_name": stem,
        "title": title,
        "spec_path": _norm_posix(os.path.relpath(spec_path, project_root)),
        "abs_spec_path": os.path.abspath(spec_path),
        "wave": wave,
        "depends_on": depends_on,
        "mode": mode,
        "components": components,
        "referenced_files": referenced_files,
        "new_files": new_files,
    }


def _scan_task_dirs_on_disk(base_dir: str) -> Set[str]:
    found: Set[str] = set()
    if not os.path.isdir(base_dir):
        return found
    for entry in os.listdir(base_dir):
        m = TASK_ID_RE.search(entry)
        if m:
            found.add(m.group(1).upper())
        sub_path = os.path.join(base_dir, entry)
        if os.path.isdir(sub_path):
            # Support YYYY-MM archive buckets or nested task directories
            if re.match(r"^\d{4}-\d{2}$", entry):
                for sub_entry in os.listdir(sub_path):
                    sub_m = TASK_ID_RE.search(sub_entry)
                    if sub_m:
                        found.add(sub_m.group(1).upper())
    return found


def resolve_task_statuses(
    task_ids: Sequence[str],
    project_root: str,
    db_path: Optional[str] = None,
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, List[Dict[str, Any]]]]:
    """Read task statuses and active worktrees from state.db (if present) and docs/{active,archive}."""
    active_ids = _scan_task_dirs_on_disk(get_docs_path("active", project_root))
    archived_ids = _scan_task_dirs_on_disk(get_docs_path("archive", project_root))

    resolved_db = resolve_db_path(db_path, project_root=project_root)
    db_rows: Dict[str, Dict[str, Any]] = {}
    worktrees_by_task: Dict[str, List[Dict[str, Any]]] = {tid: [] for tid in task_ids}

    if os.path.isfile(resolved_db):
        db = StateDB(resolved_db)
        try:
            for tid in task_ids:
                row = db.get_task_status(tid)
                if row and "task_id" in row:
                    db_rows[tid] = row
                wts = db.get_task_worktrees(tid, active_only=True)
                if wts:
                    worktrees_by_task[tid] = wts
        finally:
            db.close()

    status_map: Dict[str, Dict[str, Any]] = {}
    for tid in task_ids:
        row = db_rows.get(tid) or {}
        db_status = str(row.get("status") or "").strip().lower()
        phase = row.get("current_phase")
        wts = worktrees_by_task.get(tid, [])

        if db_status in INACTIVE_TASK_STATUSES or tid in archived_ids:
            resolved_state = "completed"
        elif db_status in PLANNING_TASK_STATUSES and tid not in active_ids and not wts:
            resolved_state = "pending"
        elif row or tid in active_ids or wts:
            resolved_state = "active"
        else:
            resolved_state = "pending"

        status_map[tid] = {
            "state": resolved_state,
            "db_status": db_status or None,
            "phase": phase,
            "active_worktrees": len(wts),
        }
    return status_map, worktrees_by_task


def _get_spec_git_baseline(spec_abs: str, project_root: str) -> Tuple[Optional[str], Optional[str], int]:
    """Return (spec_git_root, last_commit_hash_touching_spec, baseline_unix_ts)."""
    mtime = int(os.path.getmtime(spec_abs))
    spec_git_root = find_git_root(os.path.dirname(spec_abs), boundary_root=project_root)
    if not spec_git_root:
        return None, None, mtime

    rel_spec = _norm_posix(os.path.relpath(spec_abs, spec_git_root))
    rc, out = _run_git(spec_git_root, ["log", "-1", "--format=%H|%ct", "--", rel_spec])
    if rc == 0 and "|" in out:
        commit_hash, ts_str = out.split("|", 1)
        try:
            return spec_git_root, commit_hash.strip(), int(ts_str.strip())
        except ValueError:
            pass
    return spec_git_root, None, mtime


def _check_code_map_staleness(
    components: Sequence[str],
    comp_map: Dict[str, Dict[str, str]],
    project_root: str,
) -> List[Dict[str, str]]:
    """Compare `.ngpowers/code_map/*.md` commit/mtime against component repo HEAD."""
    code_map_dir = os.path.join(project_root, ".ngpowers", "code_map")
    if not os.path.isdir(code_map_dir):
        return []

    stale: List[Dict[str, str]] = []
    for comp_name in components:
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", comp_name).strip("_") or "root"
        candidates = [
            os.path.join(code_map_dir, f"{comp_name}.md"),
            os.path.join(code_map_dir, f"{safe_name}.md"),
        ]
        if comp_name == ".":
            candidates.append(os.path.join(code_map_dir, "root.md"))
        map_file = next((p for p in candidates if os.path.isfile(p)), None)
        if not map_file:
            continue

        comp_root = comp_map.get(comp_name, {}).get("abs_path", project_root)
        git_root = find_git_root(comp_root, boundary_root=project_root) or find_git_root(project_root)
        if not git_root:
            continue
        rc, head_out = _run_git(git_root, ["log", "-1", "--format=%h|%ct"])
        if rc != 0 or "|" not in head_out:
            continue
        head_hash, head_ts_raw = head_out.split("|", 1)
        try:
            with open(map_file, "r", encoding="utf-8", errors="replace") as f:
                snippet = f.read(1500)
            m_hash = CODE_MAP_HASH_RE.search(snippet)
            if m_hash and not head_hash.startswith(m_hash.group(1)[:7]) and not m_hash.group(1).startswith(head_hash[:7]):
                stale.append({
                    "component": comp_name,
                    "code_map": _norm_posix(os.path.relpath(map_file, project_root)),
                    "reason": f"code_map commit {m_hash.group(1)[:7]} behind HEAD {head_hash[:7]}",
                })
                continue
            head_ts = int(head_ts_raw.strip())
            if head_ts > int(os.path.getmtime(map_file)) + 2:
                stale.append({
                    "component": comp_name,
                    "code_map": _norm_posix(os.path.relpath(map_file, project_root)),
                    "reason": f"HEAD {head_hash[:7]} is newer than code_map mtime",
                })
        except Exception:
            continue
    return stale


def run_preflight_for_task(
    task_meta: Dict[str, Any],
    project_root: str,
    comp_entries: Sequence[Dict[str, str]],
    status_map: Dict[str, Dict[str, Any]],
    worktrees_by_task: Dict[str, List[Dict[str, Any]]],
) -> Dict[str, Any]:
    """Evaluate dependency readiness, missing files, post-spec file collisions, and code_map freshness."""
    comp_map = {c["name"]: c for c in comp_entries}
    existing_refs: List[str] = []
    missing_files: List[str] = []

    for rel in task_meta["referenced_files"]:
        abs_file = os.path.join(project_root, rel)
        if os.path.isfile(abs_file):
            existing_refs.append(rel)
        else:
            missing_files.append(rel)

    spec_git_root, spec_commit, spec_ts = _get_spec_git_baseline(task_meta["abs_spec_path"], project_root)

    # Group referenced files by their enclosing Git repository
    files_by_repo: Dict[str, List[str]] = {}
    for rel in existing_refs:
        abs_file = os.path.join(project_root, rel)
        g_root = find_git_root(os.path.dirname(abs_file), boundary_root=project_root)
        if g_root:
            repo_rel = _norm_posix(os.path.relpath(abs_file, g_root))
            files_by_repo.setdefault(g_root, []).append(repo_rel)

    # Also collect component repos for general recent commit visibility
    comp_git_roots: Set[str] = set(files_by_repo.keys())
    for cname in task_meta["components"]:
        cpath = comp_map.get(cname, {}).get("abs_path", project_root)
        g_root = find_git_root(cpath, boundary_root=project_root)
        if g_root:
            comp_git_roots.add(g_root)

    touched_spec_files_commits: List[Dict[str, str]] = []
    recent_component_commits: List[Dict[str, str]] = []

    for g_root in sorted(comp_git_roots):
        repo_label = _norm_posix(os.path.relpath(g_root, project_root)) if g_root != os.path.abspath(project_root) else "."
        same_repo_baseline = bool(spec_git_root and os.path.abspath(g_root) == os.path.abspath(spec_git_root) and spec_commit)
        target_paths = files_by_repo.get(g_root, [])

        if target_paths:
            if same_repo_baseline:
                rc, out = _run_git(
                    g_root,
                    ["log", f"{spec_commit}..HEAD", "--format=%H|%h|%ct|%s", "-n", "10", "--", *target_paths],
                )
            else:
                rc, out = _run_git(
                    g_root,
                    ["log", "--format=%H|%h|%ct|%s", "-n", "25", "--", *target_paths],
                )
            if rc == 0 and out:
                for line in out.splitlines():
                    parts = line.split("|", 3)
                    if len(parts) != 4:
                        continue
                    full_h, short_h, ct_raw, subj = parts
                    try:
                        ct = int(ct_raw)
                    except ValueError:
                        ct = 0
                    if same_repo_baseline or ct > spec_ts:
                        touched_spec_files_commits.append({
                            "repo": repo_label,
                            "commit": short_h,
                            "subject": subj.strip(),
                        })

        # Informational recent commits in the component repo after spec timestamp
        if same_repo_baseline:
            rc_all, out_all = _run_git(
                g_root,
                ["log", f"{spec_commit}..HEAD", "--format=%h|%ct|%s", "-n", "5"],
            )
        else:
            rc_all, out_all = _run_git(g_root, ["log", "--format=%h|%ct|%s", "-n", "10"])
        if rc_all == 0 and out_all:
            for line in out_all.splitlines():
                parts = line.split("|", 2)
                if len(parts) != 3:
                    continue
                short_h, ct_raw, subj = parts
                try:
                    ct = int(ct_raw)
                except ValueError:
                    ct = 0
                if same_repo_baseline or ct > spec_ts:
                    recent_component_commits.append({
                        "repo": repo_label,
                        "commit": short_h,
                        "subject": subj.strip(),
                    })
                    if len(recent_component_commits) >= 5:
                        break

    # Dependency status & lockstep link detection
    unmet_deps: List[str] = []
    lockstep_links: List[Dict[str, str]] = []
    for dep_id in task_meta["depends_on"]:
        dep_info = status_map.get(dep_id) or {"state": "pending", "active_worktrees": 0}
        dep_state = dep_info["state"]
        if dep_state == "completed":
            continue
        dep_wts = worktrees_by_task.get(dep_id, [])
        if dep_state == "active" and dep_wts:
            for wt in dep_wts:
                comp_hint = str(wt.get("component") or "").strip()
                if not comp_hint:
                    repo_dir_val = _norm_posix(str(wt.get("repo_dir") or ""))
                    comp_hint = os.path.basename(repo_dir_val.rstrip("/")) or task_meta["components"][0]
                if comp_hint == ".":
                    comp_hint = "root"
                lockstep_links.append({
                    "dep_task_id": dep_id,
                    "component": comp_hint,
                    "flag": f"--link-task {comp_hint}={dep_id}",
                })
        else:
            unmet_deps.append(dep_id)

    stale_code_maps = _check_code_map_staleness(task_meta["components"], comp_map, project_root)

    drift_reasons: List[str] = []
    if unmet_deps:
        drift_reasons.append(f"unmet dependencies: {', '.join(unmet_deps)}")
    if missing_files:
        drift_reasons.append(f"missing referenced files: {', '.join(missing_files)}")
    if touched_spec_files_commits:
        commits_summary = ", ".join(f"{c['commit']} ({c['subject']})" for c in touched_spec_files_commits[:3])
        drift_reasons.append(f"referenced files modified after spec: {commits_summary}")

    if unmet_deps:
        preflight_status = "blocked_dependencies"
    elif missing_files or touched_spec_files_commits:
        preflight_status = "needs_spec_sync"
    else:
        preflight_status = "ready"

    task_state = status_map.get(task_meta["task_id"], {"state": "pending", "phase": None, "active_worktrees": 0})
    return {
        "task_id": task_meta["task_id"],
        "title": task_meta["title"],
        "spec_path": task_meta["spec_path"],
        "wave": task_meta["wave"],
        "mode": task_meta["mode"],
        "task_state": task_state["state"],
        "phase": task_state.get("phase"),
        "components": task_meta["components"],
        "depends_on": task_meta["depends_on"],
        "unmet_deps": unmet_deps,
        "lockstep_links": lockstep_links,
        "referenced_files": task_meta["referenced_files"],
        "new_files": task_meta["new_files"],
        "missing_files": missing_files,
        "touched_spec_files_commits": touched_spec_files_commits,
        "recent_component_commits": recent_component_commits,
        "stale_code_maps": stale_code_maps,
        "preflight_status": preflight_status,
        "drift_reasons": drift_reasons,
    }


def _find_task_conflict(
    cand: Dict[str, Any],
    batch_items: Sequence[Dict[str, Any]],
    shared_lock_patterns: Sequence[str] = DEFAULT_SHARED_LOCK_PATTERNS,
) -> List[Dict[str, str]]:
    conflicts: List[Dict[str, str]] = []
    cand_comps = set(cand.get("components") or ["."])
    cand_files = set(cand.get("referenced_files") or []) | set(cand.get("new_files") or [])
    cand_locks = {f for f in cand_files if _matches_shared_lock(f, shared_lock_patterns)}

    for existing in batch_items:
        ex_comps = set(existing.get("components") or ["."])
        ex_files = set(existing.get("referenced_files") or []) | set(existing.get("new_files") or [])
        file_overlap = sorted(cand_files & ex_files)
        comp_overlap = sorted(cand_comps & ex_comps)
        if file_overlap:
            conflicts.append({
                "task_id": existing["task_id"],
                "reason": "file_overlap",
                "details": ", ".join(file_overlap[:3]),
            })
            continue
        if comp_overlap and cand_locks:
            ex_locks = {f for f in ex_files if _matches_shared_lock(f, shared_lock_patterns)}
            if ex_locks:
                conflicts.append({
                    "task_id": existing["task_id"],
                    "reason": "shared_lock_overlap",
                    "details": ", ".join(sorted(cand_locks | ex_locks)[:3]),
                })
    return conflicts


def _build_batch_commands(
    batch_tasks: Sequence[Dict[str, Any]],
    comp_map: Dict[str, Dict[str, str]],
    epic_dir_rel: str,
    wave: int,
) -> List[str]:
    cmds: List[str] = []
    if len(batch_tasks) > 1:
        cmds.append(f"ngpowers activate-subtask --epic {epic_dir_rel} --wave {wave} --json")
    elif batch_tasks:
        cmds.append(f"ngpowers activate-subtask --task {batch_tasks[0]['task_id']} --json")

    for t in batch_tasks:
        tid = t["task_id"]
        branch = f"feat/{tid.lower()}"
        primary_comp = (t.get("components") or ["."])[0]
        repo_dir = comp_map.get(primary_comp, {}).get("raw_path", ".")
        link_flags = " ".join(link["flag"] for link in t.get("lockstep_links") or [])
        repo_flag = f" --repo-dir {repo_dir}" if repo_dir and repo_dir != "." else ""
        extra = f" {link_flags}" if link_flags else ""
        cmds.append(f"ngpowers worktree spawn {branch} --task-id {tid}{repo_flag}{extra}")

    if len(batch_tasks) > 1 or any(t.get("lockstep_links") for t in batch_tasks):
        involved: List[str] = []
        for t in batch_tasks:
            for link in t.get("lockstep_links") or []:
                if link["dep_task_id"] not in involved:
                    involved.append(link["dep_task_id"])
            if t["task_id"] not in involved:
                involved.append(t["task_id"])
        cmds.append(f"ngpowers worktree merge-wave --tasks {','.join(involved)}")
    return cmds


def plan_epic_wave(
    epic_dir: str,
    project_root: str,
    wave_arg: Optional[int] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Analyze an entire epic, select target wave, check drift, and pack conflict-free parallel batches."""
    tasks_dir = os.path.join(epic_dir, "tasks")
    if not os.path.isdir(tasks_dir):
        return {"status": "error", "message": f"Tasks directory not found in epic: {epic_dir}"}

    cfg = load_config(project_root)
    default_max_parallel = int((get_default_config().get("circuit_breaker") or {}).get("max_parallel_dev_subagents", 5) or 5)
    max_parallel = max(1, int((cfg.get("circuit_breaker") or {}).get("max_parallel_dev_subagents", default_max_parallel) or default_max_parallel))
    shared_lock_patterns = _get_shared_lock_patterns(cfg)
    comp_entries = resolve_component_paths(project_root)
    comp_map = {c["name"]: c for c in comp_entries}
    table_rows = parse_epic_decomposition_table(epic_dir)

    # Enrich waves and dependencies from Unified Work Item Graph in state.db when present
    resolved_db = resolve_db_path(db_path, project_root=project_root)
    if os.path.isfile(resolved_db):
        epic_folder_name = os.path.basename(os.path.abspath(epic_dir))
        m_ep = TASK_ID_RE.match(epic_folder_name)
        if m_ep:
            try:
                tree_db = StateDB(resolved_db)
                tree_res = tree_db.get_item_tree(m_ep.group(1).upper())
                for ch in (tree_res.get("root") or {}).get("children", []):
                    cid = str(ch.get("task_id") or "").upper()
                    if not cid:
                        continue
                    cur_row = table_rows.setdefault(cid, {"wave": None, "depends_on": [], "mode_raw": "", "repo_raw": ""})
                    if ch.get("wave") is not None and cur_row.get("wave") is None:
                        cur_row["wave"] = ch["wave"]
                    if ch.get("depends_on"):
                        merged_deps = list(cur_row.get("depends_on") or [])
                        for d_id in ch["depends_on"]:
                            if d_id not in merged_deps:
                                merged_deps.append(d_id)
                        cur_row["depends_on"] = merged_deps
                    if ch.get("service_id") and not cur_row.get("repo_raw"):
                        cur_row["repo_raw"] = ch["service_id"]
            except Exception:
                pass

    parsed_tasks: List[Dict[str, Any]] = []
    for fname in sorted(os.listdir(tasks_dir)):
        if not fname.lower().endswith(".md"):
            continue
        spec_abs = os.path.join(tasks_dir, fname)
        m_id = TASK_ID_RE.search(fname)
        hint_row = table_rows.get(m_id.group(1).upper()) if m_id else None
        parsed_tasks.append(parse_subtask_spec(spec_abs, project_root, comp_entries, epic_table_row=hint_row))

    if not parsed_tasks:
        return {"status": "error", "message": f"No subtask markdown files found in {tasks_dir}"}

    all_ids = [t["task_id"] for t in parsed_tasks]
    # Also include external dependency IDs referenced by tasks
    extra_ids = [dep for t in parsed_tasks for dep in t["depends_on"] if dep not in all_ids]
    status_map, worktrees_by_task = resolve_task_statuses(all_ids + extra_ids, project_root, db_path=db_path)

    waves_summary: Dict[int, Dict[str, int]] = {}
    for t in parsed_tasks:
        w = int(t["wave"])
        st = status_map[t["task_id"]]["state"]
        bucket = waves_summary.setdefault(w, {"total": 0, "completed": 0, "active": 0, "pending": 0})
        bucket["total"] += 1
        bucket[st] += 1

    # Auto-select lowest wave with non-completed tasks unless explicitly pinned with --wave
    selected_wave: Optional[int] = wave_arg
    if selected_wave is None:
        for w in sorted(waves_summary):
            if waves_summary[w]["completed"] < waves_summary[w]["total"]:
                selected_wave = w
                break

    epic_rel = _norm_posix(os.path.relpath(epic_dir, project_root))
    if selected_wave is None:
        return {
            "status": "ok",
            "mode": "epic",
            "epic_dir": epic_rel,
            "epic_completed": True,
            "selected_wave": None,
            "overall_preflight_status": "completed",
            "max_parallel_dev_subagents": max_parallel,
            "active_dev_count": 0,
            "dispatch_slots_available": max_parallel,
            "waves_summary": {str(k): v for k, v in sorted(waves_summary.items())},
            "tasks": [],
            "parallel_batches": [],
            "ready_queue": [],
        }

    # Check all non-completed tasks across all waves for Continuous DAG ready_queue
    all_checked_by_id: Dict[str, Dict[str, Any]] = {}
    for t in parsed_tasks:
        if status_map[t["task_id"]]["state"] != "completed":
            all_checked_by_id[t["task_id"]] = run_preflight_for_task(
                t, project_root, comp_entries, status_map, worktrees_by_task
            )

    checked_tasks = [
        all_checked_by_id[t["task_id"]]
        for t in parsed_tasks
        if int(t["wave"]) == int(selected_wave) and t["task_id"] in all_checked_by_id
    ]

    # Annotate pairwise conflicts across all checked wave tasks
    for item in checked_tasks:
        item["conflicts_with"] = _find_task_conflict(
            item,
            [other for other in checked_tasks if other["task_id"] != item["task_id"]],
            shared_lock_patterns=shared_lock_patterns,
        )

    eligible = [item for item in checked_tasks if item["preflight_status"] != "blocked_dependencies"]
    blocked = [item for item in checked_tasks if item["preflight_status"] == "blocked_dependencies"]

    # Pack conflict-free parallel batches respecting mode & max_parallel_dev_subagents
    batches_raw: List[List[Dict[str, Any]]] = []
    remaining = list(eligible)
    while remaining:
        first = remaining.pop(0)
        batch = [first]
        if first["mode"] != "sequential":
            next_remaining: List[Dict[str, Any]] = []
            for cand in remaining:
                if (
                    len(batch) < max_parallel
                    and cand["mode"] != "sequential"
                    and not _find_task_conflict(cand, batch, shared_lock_patterns=shared_lock_patterns)
                ):
                    batch.append(cand)
                else:
                    next_remaining.append(cand)
            remaining = next_remaining
        batches_raw.append(batch)

    parallel_batches: List[Dict[str, Any]] = []
    for idx, batch in enumerate(batches_raw, start=1):
        parallel_batches.append({
            "batch_index": idx,
            "task_ids": [t["task_id"] for t in batch],
            "parallel_count": len(batch),
            "has_drift_warning": any(t["preflight_status"] == "needs_spec_sync" for t in batch),
            "lockstep_links": [lnk for t in batch for lnk in t.get("lockstep_links") or []],
            "recommended_commands": _build_batch_commands(batch, comp_map, epic_rel, int(selected_wave)),
        })

    # Continuous DAG Ready-Queue across ALL waves (excludes active tasks & conflicts with active worktrees)
    active_items = [
        item for item in all_checked_by_id.values()
        if item["task_state"] == "active"
    ]
    active_dev_count = sum(
        1 for tid in all_ids
        if status_map[tid]["state"] == "active" and status_map[tid]["active_worktrees"] > 0
    )
    dispatch_slots_available = max(0, max_parallel - active_dev_count)

    dag_candidates = sorted(
        (
            item for item in all_checked_by_id.values()
            if item["task_state"] != "active" and item["preflight_status"] != "blocked_dependencies"
        ),
        key=lambda x: (int(x["wave"]), x["task_id"]),
    )
    packed_dag: List[Dict[str, Any]] = []
    for cand in dag_candidates:
        if len(packed_dag) >= dispatch_slots_available:
            break
        if _find_task_conflict(cand, active_items + packed_dag, shared_lock_patterns=shared_lock_patterns):
            continue
        if cand["mode"] == "sequential" and (active_dev_count > 0 or packed_dag):
            continue
        packed_dag.append(cand)
        if cand["mode"] == "sequential":
            break

    ready_queue: List[Dict[str, Any]] = []
    for item in packed_dag:
        role_hint = _infer_dispatch_role(item, comp_entries=comp_entries)
        ready_queue.append({
            "task_id": item["task_id"],
            "wave": item["wave"],
            "mode": item["mode"],
            "preflight_status": item["preflight_status"],
            "components": item["components"],
            "lockstep_links": item.get("lockstep_links") or [],
            "recommended_dispatch_cmd": f"ngpowers dispatch prepare --task {item['task_id']} --role {role_hint} --json",
        })

    if any(t["preflight_status"] == "needs_spec_sync" for t in checked_tasks):
        overall = "needs_spec_sync"
    elif eligible:
        overall = "ready"
    elif blocked:
        overall = "blocked_dependencies"
    else:
        overall = "completed"

    return {
        "status": "ok",
        "mode": "epic",
        "epic_dir": epic_rel,
        "epic_completed": False,
        "selected_wave": int(selected_wave),
        "overall_preflight_status": overall,
        "max_parallel_dev_subagents": max_parallel,
        "active_dev_count": active_dev_count,
        "dispatch_slots_available": dispatch_slots_available,
        "waves_summary": {str(k): v for k, v in sorted(waves_summary.items())},
        "tasks": checked_tasks,
        "blocked_tasks": [t["task_id"] for t in blocked],
        "parallel_batches": parallel_batches,
        "ready_queue": ready_queue,
    }


def plan_single_task(
    task_ref: str,
    project_root: str,
    epic_ref: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Run Pre-Flight Reality Check for a single epic subtask spec."""
    epic_dir = resolve_epic_dir(epic_ref, project_root) if epic_ref else None
    spec_abs = resolve_subtask_spec(task_ref, project_root, epic_dir=epic_dir)
    if not spec_abs:
        return {"status": "error", "message": f"Subtask spec not found for '{task_ref}'"}

    if not epic_dir:
        parent_tasks = os.path.dirname(spec_abs)
        if os.path.basename(parent_tasks).lower() == "tasks":
            epic_dir = os.path.dirname(parent_tasks)

    comp_entries = resolve_component_paths(project_root)
    table_rows = parse_epic_decomposition_table(epic_dir)
    m_id = TASK_ID_RE.search(os.path.basename(spec_abs))
    hint_row = table_rows.get(m_id.group(1).upper()) if m_id else None
    task_meta = parse_subtask_spec(spec_abs, project_root, comp_entries, epic_table_row=hint_row)

    related_ids = [task_meta["task_id"]] + [d for d in task_meta["depends_on"] if d != task_meta["task_id"]]
    status_map, worktrees_by_task = resolve_task_statuses(related_ids, project_root, db_path=db_path)
    checked = run_preflight_for_task(task_meta, project_root, comp_entries, status_map, worktrees_by_task)

    return {
        "status": "ok",
        "mode": "task",
        "epic_dir": _norm_posix(os.path.relpath(epic_dir, project_root)) if epic_dir else None,
        "overall_preflight_status": checked["preflight_status"],
        "task": checked,
    }


def _print_human_summary(payload: Dict[str, Any]) -> None:
    if payload.get("status") != "ok":
        print(f"[ERROR] {payload.get('message', 'Unknown preflight failure')}", file=sys.stderr)
        return

    if payload.get("mode") == "task":
        t = payload["task"]
        print(f"[PREFLIGHT] {t['task_id']} (Wave {t['wave']}, {t['mode']}) -> {t['preflight_status']}")
        print(f"  Spec: {t['spec_path']} | Components: {', '.join(t['components'])}")
        for reason in t.get("drift_reasons") or []:
            print(f"  ! {reason}")
        return

    print(f"[PREFLIGHT] Epic: {payload['epic_dir']} | Selected Wave: {payload['selected_wave']} | Overall: {payload['overall_preflight_status']}")
    if payload.get("epic_completed"):
        print("  All tasks in epic are completed.")
        return
    for b in payload.get("parallel_batches") or []:
        warn = " [DRIFT WARNING]" if b.get("has_drift_warning") else ""
        print(f"  Batch {b['batch_index']} ({b['parallel_count']} parallel): {', '.join(b['task_ids'])}{warn}")
    if payload.get("ready_queue") is not None:
        rq_ids = [f"{r['task_id']}(W{r['wave']})" for r in payload["ready_queue"]]
        print(f"  DAG Ready-Queue ({payload.get('dispatch_slots_available', 0)} slot(s) free): {', '.join(rq_ids) or 'none'}")
    for t in payload.get("tasks") or []:
        if t["preflight_status"] != "ready":
            print(f"  ! {t['task_id']} [{t['preflight_status']}]: {'; '.join(t['drift_reasons'])}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Pre-Flight Reality Check & Wave Parallel Planner for ngpowers-run."
    )
    parser.add_argument("target", nargs="?", help="Optional positional Epic ID/dir or Task ID (auto-detected)")
    parser.add_argument("--epic", help="Epic ID, folder name, or path to epic directory / epic_decomposition.md")
    parser.add_argument("--task", help="Single subtask ID or path to tasks/<TASK-ID>.md")
    parser.add_argument("--wave", type=int, help="Target wave number when using --epic (defaults to earliest unfinished wave)")
    parser.add_argument("--project-root", "--root", "--dir", dest="project_root", help="Target project root directory")
    parser.add_argument("--db", help="Optional override path to SQLite state.db")
    parser.add_argument("--json", action="store_true", help="Output structured JSON")

    args = parser.parse_args()
    project_root = os.path.abspath(args.project_root) if args.project_root else get_project_root()

    epic_ref = args.epic
    task_ref = args.task
    if args.target and not epic_ref and not task_ref:
        if resolve_epic_dir(args.target, project_root):
            epic_ref = args.target
        elif TASK_ID_RE.fullmatch(args.target.strip()):
            task_ref = args.target
        else:
            epic_ref = args.target

    if task_ref:
        payload = plan_single_task(task_ref, project_root=project_root, epic_ref=epic_ref, db_path=args.db)
    elif epic_ref:
        epic_dir = resolve_epic_dir(epic_ref, project_root)
        if not epic_dir:
            payload = {"status": "error", "message": f"Epic not found for '{epic_ref}' under {project_root}"}
        else:
            payload = plan_epic_wave(epic_dir, project_root=project_root, wave_arg=args.wave, db_path=args.db)
    else:
        parser.print_help()
        sys.exit(1)

    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        _print_human_summary(payload)

    if payload.get("status") != "ok":
        sys.exit(1)


if __name__ == "__main__":
    main()

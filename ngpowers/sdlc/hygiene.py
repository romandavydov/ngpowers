#!/usr/bin/env python3
"""
hygiene.py - Log Rotation & Workspace Hygiene Utility for NGPowers (NGP-05).
Rotates oversized .jsonl logs (> 5 MB by default) to .jsonl.<ts>.gz and prunes
empty stale directories inside .ngpowers/workspaces/.
"""

import argparse
import gzip
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from ngpowers.core.config import bootstrap_framework_paths, get_project_root, is_junction_or_symlink, load_config
from ngpowers.sdlc.worktree_fs import remove_junction_or_link

bootstrap_framework_paths()

DEFAULT_MAX_JSONL_BYTES = 5 * 1024 * 1024  # 5 MB


def rotate_jsonl_if_needed(
    file_path: str,
    max_bytes: int = DEFAULT_MAX_JSONL_BYTES,
) -> Optional[str]:
    """
    Compresses `file_path` to `<file_path>.<timestamp>.gz` when its size exceeds `max_bytes`
    and clears the active log file. Returns the rotated .gz path, or None if not rotated.
    """
    if not file_path or not os.path.isfile(file_path):
        return None
    try:
        size = os.path.getsize(file_path)
    except OSError:
        return None
    if size <= max_bytes:
        return None

    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    gz_path = f"{file_path}.{ts}.gz"
    suffix = 1
    while os.path.exists(gz_path):
        gz_path = f"{file_path}.{ts}.{suffix}.gz"
        suffix += 1

    tmp_gz = f"{gz_path}.tmp"
    try:
        with open(file_path, "rb") as src, gzip.open(tmp_gz, "wb") as dst:
            shutil.copyfileobj(src, dst, length=65536)
        os.replace(tmp_gz, gz_path)
        with open(file_path, "wb"):
            pass
        return gz_path
    except OSError:
        if os.path.exists(tmp_gz):
            try:
                os.unlink(tmp_gz)
            except OSError:
                pass
        return None


_IGNORED_WORKTREE_SUBTREES = frozenset({
    ".git",
    "target",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "bin",
    "obj",
    "dist",
    "build",
})


def prune_empty_worktrees(project_root: Optional[str] = None) -> Dict[str, Any]:
    """Removes empty stale subdirectories under the configured NGPowers workspaces directory, skipping active git worktrees and build/cache trees."""
    root = os.path.abspath(project_root or get_project_root())
    cfg = load_config(root) or {}
    wt_cfg = cfg.get("worktrees") if isinstance(cfg.get("worktrees"), dict) else {}
    ws_rel = str(wt_cfg.get("workspace_dir") or ".ngpowers/workspaces").strip()
    ws_abs = os.path.abspath(ws_rel if os.path.isabs(ws_rel) else os.path.join(root, ws_rel))

    pruned: List[str] = []
    if not os.path.isdir(ws_abs):
        return {"workspaces_dir": ws_abs, "pruned_dirs": pruned, "count": 0}

    # Walk top-down so we never descend into active git worktrees or build/cache trees,
    # then remove eligible directories deepest-first so nested empty prefixes collapse cleanly.
    candidates: List[str] = []
    for dirpath, dirnames, _filenames in os.walk(ws_abs, topdown=True):
        is_root_ws = os.path.normcase(dirpath) == os.path.normcase(ws_abs)
        if not is_root_ws:
            if os.path.exists(os.path.join(dirpath, ".git")) or is_junction_or_symlink(dirpath):
                dirnames[:] = []
                continue
            candidates.append(dirpath)
        dirnames[:] = [
            d for d in dirnames
            if d not in _IGNORED_WORKTREE_SUBTREES and not is_junction_or_symlink(os.path.join(dirpath, d))
        ]

    candidates.sort(key=lambda p: (p.count(os.sep), len(p)), reverse=True)
    for dirpath in candidates:
        try:
            entries = os.listdir(dirpath)
            if entries:
                entry_paths = [os.path.join(dirpath, name) for name in entries]
                if not all(is_junction_or_symlink(p) for p in entry_paths):
                    continue
                if not all(remove_junction_or_link(p) for p in entry_paths):
                    continue
            if not os.listdir(dirpath):
                os.rmdir(dirpath)
                rel = os.path.relpath(dirpath, root).replace("\\", "/")
                pruned.append(rel)
        except OSError:
            continue

    return {
        "workspaces_dir": ws_abs,
        "pruned_dirs": sorted(pruned),
        "count": len(pruned),
    }


def rotate_project_logs(
    project_root: Optional[str] = None,
    max_bytes: int = DEFAULT_MAX_JSONL_BYTES,
) -> Dict[str, Any]:
    """Checks audit.jsonl, telemetry.jsonl, and .ngpowers/*.jsonl for size-based gzip rotation."""
    root = os.path.abspath(project_root or get_project_root())
    ng_dir = os.path.join(root, ".ngpowers")
    candidates: List[str] = [
        os.path.join(ng_dir, "audit.jsonl"),
        os.path.join(ng_dir, "telemetry.jsonl"),
    ]
    if os.path.isdir(ng_dir):
        for fn in sorted(os.listdir(ng_dir)):
            if fn.endswith(".jsonl"):
                cand = os.path.join(ng_dir, fn)
                if cand not in candidates:
                    candidates.append(cand)

    rotated: List[Dict[str, str]] = []
    for path in candidates:
        gz = rotate_jsonl_if_needed(path, max_bytes=max_bytes)
        if gz:
            rotated.append({
                "source": os.path.relpath(path, root).replace("\\", "/"),
                "archive": os.path.relpath(gz, root).replace("\\", "/"),
            })
    return {"rotated": rotated, "count": len(rotated)}


def inspect_worktree_usage(
    project_root: Optional[str] = None,
    stale_days: int = 3,
) -> Dict[str, Any]:
    """Measure real disk bytes under .ngpowers/workspaces/ (without traversing junctions/symlinks) and find stale worktrees."""
    root = os.path.abspath(project_root or get_project_root())
    cfg = load_config(root) or {}
    wt_cfg = cfg.get("worktrees") if isinstance(cfg.get("worktrees"), dict) else {}
    ws_rel = str(wt_cfg.get("workspace_dir") or ".ngpowers/workspaces").strip()
    ws_abs = os.path.abspath(ws_rel if os.path.isabs(ws_rel) else os.path.join(root, ws_rel))

    if not os.path.isdir(ws_abs):
        return {
            "workspaces_dir": ws_abs,
            "total_bytes": 0,
            "total_gb": 0.0,
            "active_worktrees_count": 0,
            "stale_worktrees": [],
        }

    now_ts = datetime.now(timezone.utc).timestamp()
    stale_cutoff_sec = max(1, int(stale_days)) * 86400.0
    total_bytes = 0
    worktree_roots: List[str] = []

    for dirpath, dirnames, filenames in os.walk(ws_abs, topdown=True):
        if is_junction_or_symlink(dirpath):
            dirnames[:] = []
            continue
        is_root_ws = os.path.normcase(dirpath) == os.path.normcase(ws_abs)
        if not is_root_ws and os.path.exists(os.path.join(dirpath, ".git")):
            worktree_roots.append(dirpath)
        for fn in filenames:
            fp = os.path.join(dirpath, fn)
            if is_junction_or_symlink(fp):
                continue
            try:
                total_bytes += os.lstat(fp).st_size
            except OSError:
                pass
        dirnames[:] = [
            d for d in dirnames
            if not is_junction_or_symlink(os.path.join(dirpath, d))
        ]

    stale_worktrees: List[Dict[str, Any]] = []
    for wt_dir in sorted(worktree_roots):
        newest_mtime = 0.0
        wt_bytes = 0
        try:
            st_root = os.lstat(wt_dir)
            newest_mtime = max(newest_mtime, st_root.st_mtime)
        except OSError:
            pass
        for dp, dns, fns in os.walk(wt_dir, topdown=True):
            if is_junction_or_symlink(dp):
                dns[:] = []
                continue
            for fn in fns:
                fp = os.path.join(dp, fn)
                if is_junction_or_symlink(fp):
                    continue
                try:
                    st_f = os.lstat(fp)
                    wt_bytes += st_f.st_size
                    if os.path.basename(dp) != ".git":
                        newest_mtime = max(newest_mtime, st_f.st_mtime)
                except OSError:
                    pass
            dns[:] = [d for d in dns if d != ".git" and not is_junction_or_symlink(os.path.join(dp, d))]
        age_sec = max(0.0, now_ts - newest_mtime) if newest_mtime > 0 else 0.0
        if age_sec > stale_cutoff_sec:
            stale_worktrees.append({
                "path": os.path.relpath(wt_dir, root).replace("\\", "/"),
                "age_days": round(age_sec / 86400.0, 1),
                "bytes": wt_bytes,
            })

    return {
        "workspaces_dir": ws_abs,
        "total_bytes": total_bytes,
        "total_gb": round(total_bytes / (1024 ** 3), 3),
        "active_worktrees_count": len(worktree_roots),
        "stale_worktrees": stale_worktrees,
    }


def run_hygiene(
    project_root: Optional[str] = None,
    rotate_logs: bool = True,
    prune_worktrees: bool = True,
    max_mb: float = 5.0,
    stale_days: Optional[int] = None,
) -> Dict[str, Any]:
    """Runs configured log rotation, workspace hygiene, and worktree usage audit."""
    root = os.path.abspath(project_root or get_project_root())
    max_bytes = max(1, int(float(max_mb) * 1024 * 1024))
    if stale_days is None:
        cb = (load_config(root) or {}).get("context_budget") or {}
        eff_stale_days = int(cb.get("worktree_stale_days") or 3)
    else:
        eff_stale_days = int(stale_days)
    result: Dict[str, Any] = {"status": "ok", "project_root": root}
    if rotate_logs:
        result["logs"] = rotate_project_logs(root, max_bytes=max_bytes)
    if prune_worktrees:
        result["worktrees"] = prune_empty_worktrees(root)
    result["worktrees_usage"] = inspect_worktree_usage(root, stale_days=eff_stale_days)

    try:
        from ngpowers.core.config import get_board_config
        from ngpowers.core.state_db import StateDB, resolve_db_path

        db_path = resolve_db_path(project_root=root)
        if os.path.isfile(db_path):
            ttl_hours = float(get_board_config(root).get("prompt_ttl_hours", 24))
            with StateDB(db_path) as db:
                cleaned_prompts = db.cleanup_human_prompts(older_than_hours=ttl_hours)
            result["human_prompts"] = {"cleaned": cleaned_prompts, "ttl_hours": ttl_hours}
    except Exception:
        pass
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="NGPowers Log Rotation & Workspace Hygiene")
    parser.add_argument("--prune-empty-worktrees", action="store_true", help="Prune empty stale worktree directories")
    parser.add_argument("--rotate-logs", action="store_true", help="Rotate oversized .jsonl logs (> max-mb) to .gz")
    parser.add_argument("--max-mb", type=float, default=5.0, help="Rotation threshold in MB (default: 5.0)")
    parser.add_argument("--stale-days", type=int, default=None, help="Stale worktree age threshold in days (default: config or 3)")
    parser.add_argument("--dir", "--project-root", "--root", dest="project_root", default=None, help="Target project root")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    do_rotate = args.rotate_logs or (not args.rotate_logs and not args.prune_empty_worktrees)
    do_prune = args.prune_empty_worktrees or (not args.rotate_logs and not args.prune_empty_worktrees)

    res = run_hygiene(
        project_root=args.project_root,
        rotate_logs=do_rotate,
        prune_worktrees=do_prune,
        max_mb=args.max_mb,
        stale_days=args.stale_days,
    )
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        log_cnt = (res.get("logs") or {}).get("count", 0)
        wt_cnt = (res.get("worktrees") or {}).get("count", 0)
        print(f"[NGPowers Hygiene] rotated_logs={log_cnt}, pruned_empty_worktrees={wt_cnt}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

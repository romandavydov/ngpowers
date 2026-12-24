#!/usr/bin/env python3
"""
agy_hooks.py - Deterministic Antigravity Lifecycle Hook Handler (NGP-04).
Implements Antigravity's camelCase JSON stdin/stdout contract for:
- SessionStart: concise <=12-line workspace/task/context-budget summary
- PreToolUse: worktree isolation enforcement + destructive shell command guard
- PostToolUse: fast no-op (<50ms)
- Stop: loop-safe stop allowance (respects continuationActive)
Fails open ({}) on unexpected errors so a hook issue never deadlocks the IDE.
"""

import argparse
import fnmatch
import json
import os
import re
import sqlite3
import sys
from typing import Any, Dict, List, Optional, Sequence

from ngpowers.core.config import (
    bootstrap_framework_paths,
    get_project_root,
    load_config,
    load_profile,
    normalize_rel_path,
    resolve_component_paths,
)

bootstrap_framework_paths()

_EDIT_TOOL_NAMES = frozenset({
    "edit_file",
    "write_file",
    "replace_file_content",
    "multi_replace_file_content",
    "write_to_file",
    "edit",
    "write",
    "multiedit",
    "multi_edit",
    "notebookedit",
    "str_replace_editor",
    "search_replace",
    "apply_patch",
})

_SHELL_TOOL_NAMES = frozenset({
    "run_command",
    "bash",
    "execute_command",
    "run_shell_command",
    "shell",
    "terminal",
    "run_terminal_cmd",
    "beforeshellexecution",
})

_DEFAULT_ALLOWED_NON_WORKTREE_EXTS = frozenset({
    ".md",
    ".mdx",
    ".txt",
})

_DEFAULT_ALLOWED_NON_WORKTREE_PREFIXES = (
    ".ngpowers/",
    ".agents/",
    ".cursor/",
    ".claude/",
    ".codex/",
    ".vscode/",
    ".gigacode/",
    "docs/",
)

_UNIVERSAL_DESTRUCTIVE_CMD_PATTERNS = (
    (
        re.compile(
            r"(?:^|[;&|\s])rm\s+-(?:[a-zA-Z]*r[a-zA-Z]*f|[a-zA-Z]*f[a-zA-Z]*r)[a-zA-Z]*\s+['\"]?(?:[./\\]*\.ngpowers)(?:[/\\]|\s|$)",
            re.IGNORECASE,
        ),
        "rm -rf .ngpowers is blocked by NGPowers safety policy",
    ),
    (
        re.compile(r"\bRemove-Item\b[^\n]*\.ngpowers\b[^\n]*-Recurse", re.IGNORECASE),
        "destructive removal of .ngpowers is blocked by NGPowers safety policy",
    ),
)

_K8S_DESTRUCTIVE_CMD_PATTERNS = (
    (
        re.compile(r"\bkubectl\b[^\n]*\bdelete\b[^\n]*\bpvc\b", re.IGNORECASE),
        "kubectl delete pvc is blocked by NGPowers safety policy",
    ),
    (
        re.compile(r"\bkubectl\b[^\n]*\bdelete\b[^\n]*\bsecret\b", re.IGNORECASE),
        "kubectl delete secret is blocked by NGPowers safety policy",
    ),
)


def _compile_blocked_patterns(cfg: Dict[str, Any]) -> List[tuple]:
    hooks_cfg = cfg.get("hooks") if isinstance(cfg.get("hooks"), dict) else {}
    pslc_cfg = cfg.get("pslc") if isinstance(cfg.get("pslc"), dict) else {}
    runtime_cfg = pslc_cfg.get("runtime") if isinstance(pslc_cfg.get("runtime"), dict) else {}

    envs_cfg = pslc_cfg.get("environments") if isinstance(pslc_cfg.get("environments"), dict) else {}
    runtime_modes = {str(runtime_cfg.get("mode") or "").strip().lower()}
    for env_cfg in envs_cfg.values():
        if isinstance(env_cfg, dict):
            runtime_modes.add(str(env_cfg.get("runtime_mode") or "").strip().lower())

    patterns: List[tuple] = list(_UNIVERSAL_DESTRUCTIVE_CMD_PATTERNS)
    k8s_enabled = bool(hooks_cfg.get("protect_kubernetes_resources", False)) or (
        "kubernetes" in runtime_modes
    )
    if k8s_enabled:
        patterns.extend(_K8S_DESTRUCTIVE_CMD_PATTERNS)

    custom_raw = hooks_cfg.get("blocked_command_patterns")
    if isinstance(custom_raw, list):
        for item in custom_raw:
            if isinstance(item, str) and item.strip():
                pat_str = item.strip()
                reason = f"Command matched blocked pattern '{pat_str}' in .ngpowers/config.yml"
            elif isinstance(item, dict) and str(item.get("pattern") or "").strip():
                pat_str = str(item["pattern"]).strip()
                reason = str(item.get("reason") or f"Command matched blocked pattern '{pat_str}'").strip()
            else:
                continue
            try:
                patterns.append((re.compile(pat_str, re.IGNORECASE), reason))
            except re.error:
                continue
    return patterns


def _is_within(child_abs: str, parent_abs: str) -> bool:
    try:
        c = os.path.normcase(os.path.realpath(os.path.abspath(child_abs)))
        p = os.path.normcase(os.path.realpath(os.path.abspath(parent_abs)))
        return os.path.commonpath([c, p]) == p
    except ValueError:
        return False


def _extract_target_path(tool_args: Dict[str, Any]) -> str:
    for key in ("Path", "TargetFile", "path", "file_path", "target_file", "FilePath"):
        val = tool_args.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _extract_command_line(tool_args: Dict[str, Any]) -> str:
    for key in ("CommandLine", "command", "cmd", "Command"):
        val = tool_args.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _handle_pre_tool_use(payload: Dict[str, Any], project_root: str) -> Dict[str, Any]:
    cfg = load_config(project_root) or {}
    hooks_cfg = cfg.get("hooks") if isinstance(cfg.get("hooks"), dict) else {}
    if hooks_cfg.get("enabled") is False:
        return {"decision": "allow"}

    tool_call = payload.get("toolCall") or payload.get("tool_call") or {}
    if not isinstance(tool_call, dict):
        tool_call = {}
    tool_name = str(
        tool_call.get("name")
        or payload.get("toolName")
        or payload.get("tool_name")
        or ""
    ).strip().lower()
    raw_args = (
        tool_call.get("args")
        if "args" in tool_call
        else (payload.get("toolInput") if "toolInput" in payload else payload.get("tool_input"))
    )
    if isinstance(raw_args, str):
        try:
            raw_args = json.loads(raw_args)
        except Exception:
            raw_args = {}
    tool_args = raw_args if isinstance(raw_args, dict) else {}

    ev_name_low = str(payload.get("hook_event_name") or payload.get("hookEventName") or "").strip().lower()
    if tool_name in _SHELL_TOOL_NAMES or ev_name_low == "beforeshellexecution":
        cmd_str = _extract_command_line(tool_args) or str(payload.get("command") or "").strip()
        for pat, reason in _compile_blocked_patterns(cfg):
            if pat.search(cmd_str):
                return {"decision": "deny", "reason": reason}
        return {"decision": "allow"}

    if tool_name in _EDIT_TOOL_NAMES:
        wt_cfg = cfg.get("worktrees") if isinstance(cfg.get("worktrees"), dict) else {}
        if not bool(wt_cfg.get("mandatory", False)):
            return {"decision": "allow"}

        target_raw = _extract_target_path(tool_args)
        if not target_raw:
            return {"decision": "allow"}

        base_cwd = str(payload.get("cwd") or project_root)
        abs_target = target_raw if os.path.isabs(target_raw) else os.path.join(base_cwd, target_raw)
        abs_target = os.path.abspath(abs_target)

        ws_rel = str(wt_cfg.get("workspace_dir") or ".ngpowers/workspaces").strip()
        ws_abs = ws_rel if os.path.isabs(ws_rel) else os.path.join(project_root, ws_rel)
        if _is_within(abs_target, ws_abs):
            return _check_worktree_delegation(cfg, project_root, abs_target)

        if _is_within(abs_target, os.path.join(project_root, ".ngpowers")):
            return {"decision": "allow"}

        try:
            rel_from_root = os.path.relpath(abs_target, project_root).replace("\\", "/")
        except ValueError:
            rel_from_root = ""

        allowed_prefixes_raw = hooks_cfg.get("allow_non_worktree_prefixes")
        allowed_prefixes = (
            tuple(normalize_rel_path(p) for p in allowed_prefixes_raw if str(p).strip())
            if isinstance(allowed_prefixes_raw, list)
            else _DEFAULT_ALLOWED_NON_WORKTREE_PREFIXES
        )
        if rel_from_root.startswith(allowed_prefixes):
            return {"decision": "allow"}

        allowed_exts_raw = hooks_cfg.get("allow_non_worktree_exts")
        allowed_exts = (
            {str(e).strip().lower() for e in allowed_exts_raw if str(e).strip()}
            if isinstance(allowed_exts_raw, list)
            else _DEFAULT_ALLOWED_NON_WORKTREE_EXTS
        )
        ext = os.path.splitext(abs_target)[1].lower()
        if ext in allowed_exts:
            return {"decision": "allow"}

        # Match against configured git-backed component paths (skip non-git dirs like local add-ons)
        # Fail-closed when neither the project root nor any component has .git (e.g. uninitialized workspaces).
        resolved_comps = resolve_component_paths(project_root)
        workspace_has_git = _has_git_root(project_root) or any(
            _has_git_root(c.get("abs_path") or "") for c in resolved_comps
        )
        matched_comp = None
        for comp in resolved_comps:
            comp_abs = comp.get("abs_path") or ""
            if comp_abs and _is_within(abs_target, comp_abs):
                if workspace_has_git and not _is_git_backed_component(comp_abs, project_root):
                    continue
                matched_comp = comp.get("name") or comp.get("raw_path") or "component"
                break

        if matched_comp:
            return {
                "decision": "deny",
                "reason": (
                    f"NGPowers worktrees.mandatory=true: direct edit to component '{matched_comp}' "
                    f"outside '{ws_rel}' is blocked. Spawn an isolated worktree first via "
                    f"'ngpowers worktree spawn <branch>'."
                ),
            }

    return {"decision": "allow"}


def _find_git_root(path: str) -> Optional[str]:
    if not path:
        return None
    cur = os.path.abspath(path)
    while True:
        if os.path.exists(os.path.join(cur, ".git")):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            return None
        cur = parent


def _has_git_root(path: str) -> bool:
    return _find_git_root(path) is not None


def _is_git_backed_component(comp_abs: str, project_root: str) -> bool:
    if _find_git_root(comp_abs) is not None:
        return True
    # Monorepo: component directory lives inside a git-tracked project root or ancestor.
    root_git = _find_git_root(project_root)
    if root_git is not None and _is_within(comp_abs, root_git):
        return True
    return False


def _derive_repo_prefix(
    wt_abs: str,
    project_root: str,
    repo_dir: str = "",
    cfg: Optional[Dict[str, Any]] = None,
) -> str:
    """Derive a polyrepo relative prefix (e.g. 'orders-sdk') for a worktree path, or '' for monorepo."""
    root_abs = os.path.abspath(project_root) if project_root else ""
    if repo_dir:
        rd_clean = str(repo_dir).strip()
        if rd_clean and rd_clean not in (".", "./", ".\\"):
            if os.path.isabs(rd_clean):
                if root_abs and _is_within(rd_clean, root_abs):
                    rel = normalize_rel_path(os.path.relpath(rd_clean, root_abs)).rstrip("/")
                    if rel and rel != "." and not rel.startswith(".."):
                        return rel
            else:
                rel = normalize_rel_path(rd_clean).rstrip("/")
                if rel and rel != "." and not rel.startswith(".."):
                    return rel

    if not wt_abs or not root_abs:
        return ""
    wt_norm_abs = os.path.abspath(wt_abs)
    wt_cfg = (cfg or {}).get("worktrees") if isinstance((cfg or {}).get("worktrees"), dict) else {}
    ws_rel = str(wt_cfg.get("workspace_dir") or ".ngpowers/workspaces").strip()
    ws_abs = ws_rel if os.path.isabs(ws_rel) else os.path.join(root_abs, ws_rel)
    if not _is_within(wt_norm_abs, ws_abs):
        return ""

    try:
        rel_in_ws = normalize_rel_path(os.path.relpath(wt_norm_abs, ws_abs)).rstrip("/")
    except ValueError:
        return ""
    ws_parts = [p for p in rel_in_ws.split("/") if p and p != "."]
    if len(ws_parts) < 2:
        return ""
    wt_base = ws_parts[-1]

    root_has_git = _has_git_root(root_abs)
    try:
        for comp in resolve_component_paths(root_abs):
            comp_abs = comp.get("abs_path") or ""
            comp_name = str(comp.get("name") or "").strip()
            comp_is_nested_repo = bool(comp_abs) and os.path.exists(os.path.join(comp_abs, ".git"))
            if root_has_git and not comp_is_nested_repo:
                continue
            comp_rel = ""
            if comp_abs and _is_within(comp_abs, root_abs):
                comp_rel = normalize_rel_path(os.path.relpath(comp_abs, root_abs)).rstrip("/")
            if comp_rel and comp_rel != ".":
                if rel_in_ws.endswith("/" + comp_rel) or (
                    comp_is_nested_repo and os.path.basename(comp_rel) == wt_base
                ):
                    return comp_rel
            if comp_name and comp_name == wt_base and os.path.isdir(os.path.join(root_abs, wt_base)):
                return wt_base
    except Exception:
        pass

    cand_dir = os.path.join(root_abs, wt_base)
    if os.path.isdir(cand_dir) and os.path.exists(os.path.join(cand_dir, ".git")):
        return wt_base
    return ""


def _single_path_matches_pattern(cand: str, pat: str) -> bool:
    """Match a single normalized POSIX path against one normalized scope pattern."""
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


def _path_matches_scope(
    rel_posix: str,
    patterns: Sequence[str],
    repo_prefix: str = "",
    project_name: str = "",
) -> bool:
    """Match a worktree-relative POSIX path against explicit file, prefix, or glob patterns."""
    norm = normalize_rel_path(rel_posix)
    if not norm:
        return False
    rp = normalize_rel_path(repo_prefix).rstrip("/") if repo_prefix else ""
    pn = normalize_rel_path(project_name).strip("/") if project_name else ""

    candidates = [norm]
    if rp and norm != rp and not norm.startswith(rp + "/"):
        candidates.append(f"{rp}/{norm}")
    repo_scoped_candidates = [c for c in candidates if rp and (c == rp or c.startswith(rp + "/"))]

    for raw in patterns or ():
        pat = normalize_rel_path(raw)
        if not pat:
            continue
        if any(_single_path_matches_pattern(cand, pat) for cand in candidates):
            return True
        if pn and pat.startswith(pn + "/"):
            pat_stripped = pat[len(pn) + 1:]
            if pat_stripped:
                target_cands = repo_scoped_candidates if rp else candidates
                if any(_single_path_matches_pattern(cand, pat_stripped) for cand in target_cands):
                    return True
    return False


def _check_worktree_delegation(cfg: Dict[str, Any], project_root: str, abs_target: str) -> Dict[str, Any]:
    """Enforce delegation handoff and hardware in_scope/out_of_scope bounds inside tracked worktrees."""
    gov_cfg = cfg.get("governance") if isinstance(cfg.get("governance"), dict) else {}
    del_mode = gov_cfg.get("delegation_hook_mode", "auto")
    if del_mode is False or str(del_mode or "").strip().lower() == "off":
        return {"decision": "allow"}

    db_path = os.path.join(project_root, ".ngpowers", "state.db")
    if not os.path.isfile(db_path):
        return {"decision": "allow"}

    try:
        prof = load_profile(project_root) or {}
    except Exception:
        prof = {}
    org_mode = str(prof.get("org_mode") or "small_team").strip().lower()
    pdlc_depth = str(prof.get("pdlc_depth") or "standard").strip().lower()
    del_low = str(del_mode or "auto").strip().lower()
    if org_mode == "solo" or (pdlc_depth == "lite" and del_low not in ("blocking", "strict")):
        return {"decision": "allow"}

    matched_tid = ""
    matched_wt_abs = ""
    matched_repo_dir = ""
    open_row = None
    try:
        conn = sqlite3.connect(db_path, timeout=1.0)
        try:
            rows = conn.execute(
                "SELECT tw.task_id, tw.worktree_path, COALESCE(t.track, 'full'), COALESCE(tw.repo_dir, '') "
                "FROM task_worktrees tw LEFT JOIN tasks t ON tw.task_id = t.task_id "
                "WHERE LOWER(COALESCE(tw.status, 'active')) = 'active';"
            ).fetchall() or []
            for tid, wt_raw, track, repo_dir_raw in rows:
                if str(track or "").strip().lower() == "fast_track":
                    continue
                wt_str = str(wt_raw or "").strip()
                if not wt_str:
                    continue
                wt_abs = wt_str if os.path.isabs(wt_str) else os.path.join(project_root, wt_str)
                if _is_within(abs_target, wt_abs):
                    matched_tid = str(tid)
                    matched_wt_abs = os.path.abspath(wt_abs)
                    matched_repo_dir = str(repo_dir_raw or "").strip()
                    break
            if not matched_tid:
                return {"decision": "allow"}
            open_row = conn.execute(
                "SELECT handoff_id, stream, role, payload FROM handoffs "
                "WHERE task_id = ? AND LOWER(COALESCE(status, '')) = 'dispatched' "
                "ORDER BY id DESC LIMIT 1;",
                (matched_tid,),
            ).fetchone()
        finally:
            conn.close()
    except Exception:
        return {"decision": "allow"}

    try:
        rel_in_wt = os.path.relpath(abs_target, matched_wt_abs).replace("\\", "/")
    except ValueError:
        rel_in_wt = ""
    if os.path.basename(abs_target) in (".ngpowers_task.json", ".ngpowers_handoff.json") or rel_in_wt.startswith(".ngpowers/"):
        return {"decision": "allow"}

    scope_desc: Optional[Dict[str, Any]] = None
    marker_path = os.path.join(matched_wt_abs, ".ngpowers_handoff.json")
    if os.path.isfile(marker_path):
        try:
            with open(marker_path, "r", encoding="utf-8") as mf:
                m_obj = json.load(mf)
            if isinstance(m_obj, dict) and m_obj.get("handoff_id"):
                scope_desc = m_obj
        except Exception:
            scope_desc = None

    if scope_desc is None and open_row:
        parsed_payload: Dict[str, Any] = {}
        if open_row[3]:
            try:
                loaded = json.loads(open_row[3])
                if isinstance(loaded, dict):
                    parsed_payload = loaded
            except Exception:
                parsed_payload = {}
        scope_desc = {
            "handoff_id": str(open_row[0] or ""),
            "stream": str(open_row[1] or ""),
            "role": str(open_row[2] or ""),
            "in_scope_files": parsed_payload.get("in_scope_files") or [],
            "out_of_scope_files": parsed_payload.get("out_of_scope_files") or [],
        }

    is_blocking = del_low in ("blocking", "strict") or (del_low == "auto" and pdlc_depth == "strict")
    if scope_desc is not None:
        hid = str(scope_desc.get("handoff_id") or "")
        stream = str(scope_desc.get("stream") or scope_desc.get("role") or "worker")
        in_scope = [str(x) for x in (scope_desc.get("in_scope_files") or []) if str(x).strip()]
        out_scope = [str(x) for x in (scope_desc.get("out_of_scope_files") or []) if str(x).strip()]
        repo_prefix = _derive_repo_prefix(matched_wt_abs, project_root, repo_dir=matched_repo_dir, cfg=cfg)
        project_name = os.path.basename(os.path.abspath(project_root)) if project_root else ""
        if out_scope and _path_matches_scope(
            rel_in_wt, out_scope, repo_prefix=repo_prefix, project_name=project_name
        ):
            return {
                "decision": "deny",
                "reason": (
                    f"NGPowers scope guard ({stream}): '{rel_in_wt}' is explicitly OUT-OF-SCOPE "
                    f"for handoff {hid} (owned by another stream)."
                ),
            }
        if in_scope and not _path_matches_scope(
            rel_in_wt, in_scope, repo_prefix=repo_prefix, project_name=project_name
        ):
            msg = (
                f"NGPowers scope guard ({stream}): '{rel_in_wt}' is outside IN-SCOPE files "
                f"for handoff {hid} ({', '.join(in_scope[:5])})."
            )
            if is_blocking:
                return {"decision": "deny", "reason": msg}
            return {"decision": "allow", "warning": f"Advisory: {msg}"}
        return {"decision": "allow"}

    if is_blocking:
        return {
            "decision": "deny",
            "reason": (
                f"NGPowers strict delegation gate: open a dispatch handoff via "
                f"'ngpowers dispatch prepare --task {matched_tid} --role <role>' before editing worktree code."
            ),
        }
    return {
        "decision": "allow",
        "warning": (
            f"Advisory: no active dispatch handoff found for {matched_tid}. "
            f"Prefer delegating via 'ngpowers dispatch prepare --task {matched_tid} --role <role>' + subagent."
        ),
    }


def _count_open_worktrees(project_root: str, wt_rel: str) -> int:
    ws_abs = wt_rel if os.path.isabs(wt_rel) else os.path.join(project_root, wt_rel)
    if not os.path.isdir(ws_abs):
        return 0
    count = 0
    try:
        for entry in os.listdir(ws_abs):
            full = os.path.join(ws_abs, entry)
            if os.path.isdir(full) and not entry.startswith("."):
                count += 1
    except OSError:
        return 0
    return count


def _handle_session_start(project_root: str) -> Dict[str, Any]:
    cfg = load_config(project_root) or {}
    wt_cfg = cfg.get("worktrees") if isinstance(cfg.get("worktrees"), dict) else {}
    ws_rel = str(wt_cfg.get("workspace_dir") or ".ngpowers/workspaces")

    active_tasks: List[str] = []
    active_flows = 0
    open_dispatches = 0
    db_path = os.path.join(project_root, ".ngpowers", "state.db")
    if os.path.isfile(db_path):
        try:
            conn = sqlite3.connect(db_path, timeout=1.0)
            try:
                from ngpowers.core.state_db import NON_EXECUTION_TASK_STATUSES
                placeholders = ", ".join("?" for _ in NON_EXECUTION_TASK_STATUSES)
                rows = conn.execute(
                    f"SELECT task_id, current_phase, status FROM tasks "
                    f"WHERE LOWER(COALESCE(status, 'active')) NOT IN ({placeholders}) "
                    "ORDER BY updated_at DESC LIMIT 3;",
                    NON_EXECUTION_TASK_STATUSES,
                ).fetchall()
                for tid, phase, status in rows:
                    active_tasks.append(f"{tid}(p{phase}:{status})")
                fr_row = conn.execute(
                    "SELECT COUNT(*) FROM flow_runs WHERE status IN ('RUNNING', 'WAITING_HUMAN');"
                ).fetchone()
                active_flows = int(fr_row[0]) if fr_row else 0
                hd_row = conn.execute(
                    "SELECT COUNT(*) FROM handoffs WHERE LOWER(COALESCE(status, '')) = 'dispatched';"
                ).fetchone()
                open_dispatches = int(hd_row[0]) if hd_row else 0
            finally:
                conn.close()
        except Exception:
            pass

    try:
        prof = load_profile(project_root) or {}
    except Exception:
        prof = {}
    org_mode = str(prof.get("org_mode") or "small_team").strip().lower()
    delegation_label = "solo-lens" if org_mode == "solo" else f"subagent-default (org_mode={org_mode})"

    cb_cfg = cfg.get("context_budget") if isinstance(cfg.get("context_budget"), dict) else {}
    doc_warn_bytes = int(cb_cfg.get("doc_warn_bytes") or 16384)
    max_log_bytes = int(float(cb_cfg.get("max_log_mb") or 5.0) * 1024 * 1024)

    wt_count = _count_open_worktrees(project_root, ws_rel)
    warnings: List[str] = []
    for doc_name in ("AGENTS.md", "GEMINI.md", "CLAUDE.md", "GIGACODE.md"):
        doc_p = os.path.join(project_root, doc_name)
        if os.path.isfile(doc_p):
            try:
                sz = os.path.getsize(doc_p)
                if sz > doc_warn_bytes:
                    warnings.append(f"{doc_name}={sz // 1024}KB(>{doc_warn_bytes // 1024}KB)")
            except OSError:
                pass

    for log_name in ("audit.jsonl", "telemetry.jsonl"):
        log_p = os.path.join(project_root, ".ngpowers", log_name)
        if os.path.isfile(log_p):
            try:
                sz = os.path.getsize(log_p)
                if sz > max_log_bytes:
                    warnings.append(f"{log_name}={sz // (1024 * 1024)}MB")
            except OSError:
                pass

    lines = [
        "[NGPowers Session]",
        f"Delegation: {delegation_label} | Active flows: {active_flows} | Open dispatches: {open_dispatches}",
        f"Active tasks: {', '.join(active_tasks) if active_tasks else 'none'}",
        f"Open worktrees: {wt_count} (mandatory={bool(wt_cfg.get('mandatory', False))})",
    ]
    board_cfg = cfg.get("board") if isinstance(cfg.get("board"), dict) else {}
    if bool(board_cfg.get("enabled", False)):
        try:
            from ngpowers.board.server import ensure_board_running, is_board_running

            if str(board_cfg.get("launch_mode") or "on_demand").strip().lower() == "auto_on_ide":
                wake = ensure_board_running(project_root)
                rt = wake.get("runtime") if isinstance(wake, dict) else None
                if rt and rt.get("url"):
                    lines.append(f"Board: {rt['url']}")
                else:
                    lines.append("Board: starting (run `ngpowers board url`)")
            else:
                rt = is_board_running(project_root)
                if rt and rt.get("url"):
                    lines.append(f"Board: {rt['url']}")
        except Exception:
            pass
        if os.path.isfile(db_path):
            try:
                from ngpowers.core.state_db import StateDB

                with StateDB(db_path) as db:
                    pending_cmds_raw = db.list_board_commands(status="PENDING", limit=5)
                    dispatched_raw = db.list_board_commands(status="DISPATCHED", limit=5)
                    seen_cmd_ids = set()
                    pickup_cmds = []
                    for cmd in list(pending_cmds_raw) + [
                        c for c in dispatched_raw if str(c.get("driver") or "").lower() in ("antigravity", "ide_pickup")
                    ]:
                        cid = str(cmd.get("cmd_id") or "")
                        if cid and cid not in seen_cmd_ids:
                            seen_cmd_ids.add(cid)
                            pickup_cmds.append(cmd)
                    pending_prompts = db.list_human_prompts(status="PENDING", limit=5)
                if pickup_cmds:
                    cmd_summary = ", ".join(
                        f"{c['cmd_id']}({c['command_type']}:{c.get('task_id') or '-'})"
                        for c in pickup_cmds[:3]
                    )
                    lines.append(
                        f"Board queued commands ({len(pickup_cmds)}): {cmd_summary} — run `ngpowers board pickup <CMD-ID>`"
                    )
                if pending_prompts:
                    prm_summary = ", ".join(
                        f"{p['prompt_id']}({p['task_id']})" for p in pending_prompts[:3]
                    )
                    lines.append(
                        f"Board pending HITL prompts ({len(pending_prompts)}): {prm_summary} — run `ngpowers prompt list`"
                    )
            except Exception:
                pass
    if warnings:
        lines.append(f"Budget warnings: {', '.join(warnings)} (run `ngpowers context-audit` / `ngpowers hygiene`)")

    msg = "\n".join(lines[:12])
    return {"injectSteps": [{"systemMessage": {"systemMessage": msg}}]}


def format_hook_response(
    event_name: str,
    result: Dict[str, Any],
    ide_format: str = "antigravity",
) -> Dict[str, Any]:
    """Translate canonical NGPowers hook result into IDE-native response JSON schema."""
    fmt = str(ide_format or "antigravity").strip().lower()
    if fmt == "antigravity" or not isinstance(result, dict):
        return result if isinstance(result, dict) else {}

    ev_low = str(event_name or "").strip().lower()
    if fmt == "claude":
        if ev_low in ("pretooluse", "beforeshellexecution"):
            dec = str(result.get("decision") or "allow").strip().lower()
            if dec == "deny":
                return {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": str(result.get("reason") or "Blocked by NGPowers policy"),
                    }
                }
            if result.get("warning"):
                return {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "allow",
                        "additionalContext": str(result["warning"]),
                    }
                }
            return {}
        if ev_low == "sessionstart":
            steps = result.get("injectSteps") or []
            msg = ""
            if isinstance(steps, list) and steps and isinstance(steps[0], dict):
                msg = str(((steps[0].get("systemMessage") or {}).get("systemMessage")) or "")
            if msg:
                return {
                    "hookSpecificOutput": {
                        "hookEventName": "SessionStart",
                        "additionalContext": msg,
                    }
                }
            return {}
        return {}

    if fmt == "cursor":
        if ev_low in ("pretooluse", "beforeshellexecution"):
            dec = str(result.get("decision") or "allow").strip().lower()
            if dec == "deny":
                reason = str(result.get("reason") or "Blocked by NGPowers policy")
                return {
                    "permission": "deny",
                    "user_message": reason,
                    "agent_message": reason,
                }
            if result.get("warning"):
                return {
                    "permission": "allow",
                    "agent_message": str(result["warning"]),
                }
            return {"permission": "allow"}
        if ev_low == "sessionstart":
            steps = result.get("injectSteps") or []
            msg = ""
            if isinstance(steps, list) and steps and isinstance(steps[0], dict):
                msg = str(((steps[0].get("systemMessage") or {}).get("systemMessage")) or "")
            return {"additionalContext": msg} if msg else {}
        return {}

    return result


def evaluate_hook(
    event_name: str,
    payload: Optional[Dict[str, Any]] = None,
    project_root: Optional[str] = None,
) -> Dict[str, Any]:
    """Evaluate a single IDE lifecycle hook event fail-open."""
    data = payload if isinstance(payload, dict) else {}
    ev = str(event_name or data.get("hookEventName") or data.get("hook_event_name") or "").strip()
    ev_low = ev.lower()

    if ev_low == "posttooluse":
        return {}
    if ev_low == "stop":
        # Always allow stop when continuationActive is true (prevent infinite loop) and safely otherwise.
        return {"decision": "allow"}

    root = project_root
    if not root:
        ws_paths = data.get("workspacePaths")
        if isinstance(ws_paths, list) and ws_paths and isinstance(ws_paths[0], str) and os.path.isdir(ws_paths[0]):
            root = ws_paths[0]
        elif isinstance(data.get("cwd"), str) and os.path.isdir(data["cwd"]):
            root = data["cwd"]
        else:
            root = get_project_root()
    root = os.path.abspath(root)

    if ev_low == "beforeshellexecution":
        data = {**data, "hook_event_name": "beforeShellExecution"}
        return _handle_pre_tool_use(data, root)
    if ev_low == "pretooluse":
        return _handle_pre_tool_use(data, root)
    if ev_low == "sessionstart":
        return _handle_session_start(root)
    return {}


def main() -> int:
    parser = argparse.ArgumentParser(description="NGPowers Multi-IDE Lifecycle Hooks")
    parser.add_argument(
        "--event",
        default="",
        help="IDE hook event name (SessionStart, PreToolUse, beforeShellExecution, preToolUse, PostToolUse, Stop)",
    )
    parser.add_argument(
        "--format",
        choices=["antigravity", "claude", "cursor"],
        default="antigravity",
        help="Target IDE hook JSON output format",
    )
    parser.add_argument("--project-root", default=None, help="Optional project root override")
    args, _ = parser.parse_known_args()

    try:
        raw_stdin = sys.stdin.read() if not sys.stdin.isatty() else ""
        payload: Dict[str, Any] = {}
        if raw_stdin and raw_stdin.strip():
            parsed = json.loads(raw_stdin)
            if isinstance(parsed, dict):
                payload = parsed
        ev_name = str(args.event or payload.get("hookEventName") or payload.get("hook_event_name") or "").strip()
        raw_res = evaluate_hook(ev_name, payload, project_root=args.project_root)
        result = format_hook_response(ev_name, raw_res, ide_format=args.format)
    except Exception:
        ev_low = str(args.event or "").strip().lower()
        fallback = {"decision": "allow"} if ev_low in ("pretooluse", "beforeshellexecution", "stop") else {}
        result = format_hook_response(args.event, fallback, ide_format=args.format)

    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())

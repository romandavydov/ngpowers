#!/usr/bin/env python3
"""
context_audit.py - Turn-0 Context Budget CI Gate & Pruning Analyzer (NGP-06 & NGP-11).
Audits AGENTS.md/GEMINI.md sizes, workspace skill description budgets, MCP tool surface,
static subagent count, oversized service_spec.md files, broken file:/// links, empty
worktree dirs, stale memory entries (>30d), and dead tools/skills from telemetry.jsonl.
"""

import argparse
import fnmatch
import json
import os
import re
import sys
from typing import Any, Dict, List, Optional
from urllib.parse import unquote
import yaml

from ngpowers.core.config import (
    bootstrap_framework_paths,
    discover_code_workspace_folders,
    discover_split_workspace_roots,
    get_component_scope,
    get_default_config,
    get_docs_config,
    get_project_root,
    is_junction_or_symlink,
    load_config,
    load_profile,
    resolve_component_paths,
)

bootstrap_framework_paths()

DEFAULT_DOC_CAP_BYTES = 32000
ANTIGRAVITY_DOC_CAP_BYTES = 24000
_CFG_DEFAULTS = get_default_config()
_CB_DEFAULTS = _CFG_DEFAULTS.get("context_budget") or {}
_PROF_DEFAULTS = _CFG_DEFAULTS.get("profile") or {}
DEFAULT_MCP_MODE = str(_PROF_DEFAULTS.get("mcp_mode") or "off")
DOC_WARN_BYTES = int(_CB_DEFAULTS.get("doc_warn_bytes", 16384))
DOC_FAIL_BYTES = int(_CB_DEFAULTS.get("doc_fail_bytes", 20480))
SCOPED_RULE_WARN_BYTES = int(_CB_DEFAULTS.get("scoped_rule_warn_bytes", 12288))
SKILL_DESC_WARN_BYTES = int(_CB_DEFAULTS.get("skill_desc_warn_bytes", 250))
SKILLS_TOTAL_WARN_BYTES = int(_CB_DEFAULTS.get("skills_total_warn_bytes", 15360))
SKILLS_TOTAL_FAIL_BYTES = int(_CB_DEFAULTS.get("skills_total_fail_bytes", 20480))
MCP_TOOLS_WARN_COUNT = int(_CB_DEFAULTS.get("mcp_tools_warn_count", 5))
STATIC_AGENTS_WARN_COUNT = int(_CB_DEFAULTS.get("static_agents_warn_count", 5))
SERVICE_SPEC_WARN_BYTES = int(_CB_DEFAULTS.get("service_spec_warn_bytes", 30720))
STALE_MEMORY_DAYS = int(_CB_DEFAULTS.get("stale_memory_days", 30))
OVERSIZED_LOG_BYTES = int(float(_CB_DEFAULTS.get("max_log_mb", 5.0)) * 1024 * 1024)
WORKTREES_MAX_TOTAL_GB = float(_CB_DEFAULTS.get("worktrees_max_total_gb", 20.0))
WORKTREE_STALE_DAYS = int(_CB_DEFAULTS.get("worktree_stale_days", 3))
SKILL_BINARY_MAX_MB = float(_CB_DEFAULTS.get("skill_binary_max_mb", 10.0))

_DOC_FILES = ("AGENTS.md", "GEMINI.md", "CLAUDE.md")
_IDE_AGENT_DIRS = (
    os.path.join(".agents", "agents"),
    os.path.join(".claude", "agents"),
    os.path.join(".cursor", "agents"),
    os.path.join(".opencode", "agents"),
    os.path.join(".codex", "agents"),
    os.path.join(".gigacode", "agents"),
    os.path.join(".ngpowers", "agents"),
)

_FRONTMATTER_RE = re.compile(r"^---\r?\n(.*?)\r?\n---(?:\r?\n|$)", re.DOTALL)
_FILE_LINK_RE = re.compile(r"file:///([^\s\)#>\"'`]+)")
_MD_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
_SKILL_REL_DEP_RE = re.compile(
    r"\[[^\]]+\]\(\.\./(ngpowers-[a-z0-9-]+)/(?:SKILL\.md|references/)"
)
_REQUIRED_SECURITY_CARDS = ("INDEX.md", "go.md", "js-ts-react.md", "qa.md")
_REQUIRED_TEMPLATES = (
    "specs_topology.md",
    "capability_spec.md",
    "subtask_spec.md",
    "walkthrough.md",
    "service_spec.md",
    "prd.md",
    "task.md",
)
_CODE_MAP_HEAD_RE = re.compile(r"Git HEAD:\*\*\s*`([0-9a-fA-F]{4,40})`")


def _resolve_budgets(cfg: Dict[str, Any], prof: Dict[str, Any]) -> Dict[str, Any]:
    cb = cfg.get("context_budget") if isinstance(cfg.get("context_budget"), dict) else {}
    ides = [str(i).strip().lower() for i in (prof.get("ides") or []) if str(i).strip()]
    doc_cap = ANTIGRAVITY_DOC_CAP_BYTES if (not ides or "antigravity" in ides) else DEFAULT_DOC_CAP_BYTES
    if cb.get("doc_cap_bytes") is not None:
        doc_cap = int(cb["doc_cap_bytes"])
    return {
        "doc_cap_bytes": doc_cap,
        "doc_warn_bytes": int(cb.get("doc_warn_bytes") or DOC_WARN_BYTES),
        "doc_fail_bytes": int(cb.get("doc_fail_bytes") or DOC_FAIL_BYTES),
        "scoped_rule_warn_bytes": int(cb.get("scoped_rule_warn_bytes") or SCOPED_RULE_WARN_BYTES),
        "skill_desc_warn_bytes": int(cb.get("skill_desc_warn_bytes") or SKILL_DESC_WARN_BYTES),
        "skills_total_warn_bytes": int(cb.get("skills_total_warn_bytes") or SKILLS_TOTAL_WARN_BYTES),
        "skills_total_fail_bytes": int(cb.get("skills_total_fail_bytes") or SKILLS_TOTAL_FAIL_BYTES),
        "mcp_tools_warn_count": int(cb.get("mcp_tools_warn_count") or MCP_TOOLS_WARN_COUNT),
        "static_agents_warn_count": int(cb.get("static_agents_warn_count") or STATIC_AGENTS_WARN_COUNT),
        "service_spec_warn_bytes": int(cb.get("service_spec_warn_bytes") or SERVICE_SPEC_WARN_BYTES),
        "stale_memory_days": int(cb.get("stale_memory_days") or STALE_MEMORY_DAYS),
        "oversized_log_bytes": int(float(cb.get("max_log_mb") or 5.0) * 1024 * 1024),
        "worktrees_max_total_bytes": int(float(cb.get("worktrees_max_total_gb") or WORKTREES_MAX_TOTAL_GB) * (1024 ** 3)),
        "worktree_stale_days": int(cb.get("worktree_stale_days") or WORKTREE_STALE_DAYS),
        "skill_binary_max_bytes": int(float(cb.get("skill_binary_max_mb") or SKILL_BINARY_MAX_MB) * 1024 * 1024),
    }


def _find_workspace_skills_dir(root: str) -> Optional[str]:
    for rel in (
        os.path.join(".agents", "skills"),
        os.path.join(".ngpowers", "skills"),
        os.path.join(".cursor", "skills"),
        os.path.join(".claude", "skills"),
        os.path.join(".opencode", "skills"),
        os.path.join(".codex", "skills"),
        os.path.join(".gigacode", "skills"),
    ):
        cand = os.path.join(root, rel)
        if os.path.isdir(cand):
            return cand
    return None


def _read_skill_desc_bytes(skill_dir: str) -> Dict[str, Any]:
    skill_md = os.path.join(skill_dir, "SKILL.md")
    if not os.path.isfile(skill_md):
        return {"desc_bytes": 0, "valid": False}
    try:
        with open(skill_md, "r", encoding="utf-8", errors="replace") as f:
            txt = f.read()
    except OSError:
        return {"desc_bytes": 0, "valid": False}
    m = _FRONTMATTER_RE.match(txt)
    if not m:
        return {"desc_bytes": 0, "valid": False}
    try:
        meta = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError:
        return {"desc_bytes": 0, "valid": False}
    desc = str(meta.get("description") or "").strip() if isinstance(meta, dict) else ""
    return {"desc_bytes": len(desc.encode("utf-8")), "valid": bool(desc)}


def _inspect_mcp_config(root: str, prof: Dict[str, Any]) -> Dict[str, Any]:
    mode = str(prof.get("mcp_mode") or DEFAULT_MCP_MODE).strip().lower()
    mcp_prof = str(prof.get("lifecycle_scope") or "pdlc").strip().lower()
    if mcp_prof not in ("pdlc", "pslc", "e2e"):
        mcp_prof = "pdlc"

    if mode != "off":
        for rel in (
            os.path.join(".agents", "plugins", "ngpowers-mcp", "mcp_config.json"),
            os.path.join(".vscode", "mcp.json"),
        ):
            cand = os.path.join(root, rel)
            if os.path.isfile(cand):
                try:
                    with open(cand, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    srv = (data.get("mcpServers") or data.get("servers") or {}).get("ngpowers-triage") or {}
                    if not srv:
                        continue
                    args = srv.get("args") or []
                    env = srv.get("env") or {}
                    if "--mode" in args:
                        idx = args.index("--mode")
                        if idx + 1 < len(args):
                            mode = str(args[idx + 1]).strip().lower()
                    elif env.get("NGPOWERS_MCP_MODE"):
                        mode = str(env["NGPOWERS_MCP_MODE"]).strip().lower()
                    break
                except Exception:
                    pass

    estimated_tools = 0
    tool_names: List[str] = []
    resource_uris: List[str] = []
    if mode != "off":
        try:
            import ngpowers.mcp.server as mcp_server
            tool_names = mcp_server.get_tools_for_mode(mode)
            resource_uris = mcp_server.get_resources_for_mode(mode)
            estimated_tools = len(tool_names)
        except Exception:
            estimated_tools = 1 if mode == "bridge" else 0

    return {
        "mode": mode,
        "profile": mcp_prof,
        "estimated_tool_count": estimated_tools,
        "estimated_resource_count": len(resource_uris),
        "tools": tool_names,
        "resources": resource_uris,
    }


def _read_rule_trigger(rule_path: str) -> str:
    """Returns frontmatter trigger mode ('always_on' when un-fronted or omitted)."""
    try:
        with open(rule_path, "r", encoding="utf-8", errors="replace") as f:
            txt = f.read(4096)
    except OSError:
        return "always_on"
    m = _FRONTMATTER_RE.match(txt)
    if not m:
        return "always_on"
    try:
        meta = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError:
        return "always_on"
    if isinstance(meta, dict):
        trig = str(meta.get("trigger") or "").strip().lower()
        return trig or "always_on"
    return "always_on"


def _strip_markdown_code(content: str) -> str:
    """Strip fenced code blocks (preserving line counts) and inline code spans."""
    def _preserve_newlines(match: re.Match[str]) -> str:
        return "\n" * match.group(0).count("\n")

    cleaned = re.sub(r"```.*?```", _preserve_newlines, content, flags=re.DOTALL)
    cleaned = re.sub(r"~~~.*?~~~", _preserve_newlines, cleaned, flags=re.DOTALL)
    cleaned = re.sub(r"``[^\n]*?``", "INLINE_CODE", cleaned)
    cleaned = re.sub(r"`[^`\n]+`", "INLINE_CODE", cleaned)
    return cleaned


def _is_abs_file_uri_target(raw_target: str) -> bool:
    """Return True if decoded `file:///` suffix represents an absolute OS path."""
    if not raw_target:
        return False
    if os.name == "nt":
        return bool(re.match(r"^[A-Za-z]:[\\/]", raw_target) or raw_target.startswith(("\\\\", "//")))
    return raw_target.startswith("/")


def _check_doc_links(
    root: str,
    doc_name: str,
    extra_roots: Optional[List[str]] = None,
) -> Dict[str, List[Dict[str, Any]]]:
    """Check both `file:///` URIs and relative local Markdown links, flagging non-portable relative `file:///` URIs."""
    doc_path = os.path.join(root, doc_name)
    if not os.path.isfile(doc_path):
        return {"broken": [], "non_portable": []}
    broken: List[Dict[str, Any]] = []
    non_portable: List[Dict[str, Any]] = []
    try:
        with open(doc_path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
    except OSError:
        return {"broken": [], "non_portable": []}

    stripped = _strip_markdown_code(content)
    doc_dir = os.path.dirname(doc_path)
    seen_spans: set[tuple[int, int]] = set()

    def _is_placeholder(val: str) -> bool:
        return (
            "<" in val
            or ">" in val
            or "{" in val
            or "}" in val
            or "*" in val
            or "$" in val
            or "path/to" in val
            or val.rstrip(".") == ""
        )

    for m in _FILE_LINK_RE.finditer(stripped):
        seen_spans.add((m.start(), m.end()))
        raw_target = unquote(m.group(1))
        if _is_placeholder(raw_target):
            continue
        is_abs_uri = _is_abs_file_uri_target(raw_target)
        cand = raw_target.lstrip("/")
        candidates: List[str] = []
        if is_abs_uri:
            candidates.append(raw_target)
        else:
            candidates.extend([
                os.path.join(root, cand),
                os.path.join(doc_dir, cand),
            ])
            for er in extra_roots or []:
                candidates.append(os.path.join(er, cand))
            if os.name != "nt" and not raw_target.startswith("/"):
                candidates.append("/" + cand)
                if os.path.exists("/" + cand):
                    is_abs_uri = True

        line_no = stripped[: m.start()].count("\n") + 1
        if not any(os.path.exists(c) for c in candidates):
            broken.append({"file": doc_name, "line": line_no, "target": raw_target})
        elif not is_abs_uri:
            non_portable.append({
                "file": doc_name,
                "line": line_no,
                "target": f"file:///{raw_target}",
            })

    for m in _MD_LINK_RE.finditer(stripped):
        raw_link = m.group(1).strip().split()[0].strip("<>")
        if not raw_link or raw_link.startswith((
            "file:///", "http://", "https://", "mailto:", "tel:", "data:",
            "javascript:", "sidecar://", "conversation://", "#",
        )):
            continue
        clean_target = unquote(raw_link.split("#", 1)[0].split("?", 1)[0].strip())
        if not clean_target or _is_placeholder(clean_target):
            continue
        rel_from_root = clean_target[2:] if clean_target.startswith("./") else clean_target.lstrip("/")
        candidates = [
            os.path.join(doc_dir, clean_target),
            os.path.join(root, rel_from_root),
        ]
        for er in extra_roots or []:
            candidates.append(os.path.join(er, rel_from_root))
        if not any(os.path.exists(c) for c in candidates):
            line_no = stripped[: m.start()].count("\n") + 1
            broken.append({"file": doc_name, "line": line_no, "target": clean_target})

    return {"broken": broken, "non_portable": non_portable}


def _check_broken_file_links(root: str, doc_name: str) -> List[Dict[str, Any]]:
    return _check_doc_links(root, doc_name)["broken"]


def _analyze_telemetry_usage(root: str, active_tools: List[str]) -> Dict[str, Any]:
    """Identify dead MCP tools and compute CLI telemetry & Agent Friction Score in a single pass."""
    tel_path = os.path.join(root, ".ngpowers", "telemetry.jsonl")
    empty_res: Dict[str, Any] = {
        "total_spans": 0,
        "mcp_spans": 0,
        "dead_tools": [],
        "observed_names": [],
        "cli_spans": 0,
        "cli_error_spans": 0,
        "cli_error_rate_pct": 0.0,
        "cli_to_mcp_ratio": 0.0,
        "cli_friction_commands": [],
    }
    if not os.path.isfile(tel_path):
        return empty_res

    observed_mcp: set[str] = set()
    total_spans = 0
    mcp_spans = 0
    cli_spans = 0
    cli_error_spans = 0
    cli_cmd_stats: Dict[str, Dict[str, int]] = {}
    try:
        with open(tel_path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                s = line.strip()
                if not s:
                    continue
                try:
                    rec = json.loads(s)
                    total_spans += 1
                    name = str(rec.get("name") or "").strip()
                    if not name:
                        continue
                    if name.startswith("mcp.") or name.startswith("ngpowers_"):
                        mcp_spans += 1
                        observed_mcp.add(name.lower())
                    elif name.startswith("cli."):
                        cli_spans += 1
                        cmd_name = name[4:] or name
                        bucket = cli_cmd_stats.setdefault(cmd_name, {"total": 0, "errors": 0})
                        bucket["total"] += 1
                        raw_st = rec.get("status")
                        if isinstance(raw_st, dict):
                            st_code = str(raw_st.get("code") or "").strip().upper()
                            st_desc = str(raw_st.get("description") or "").strip()
                            is_err = (st_code != "" and st_code != "OK") or bool(st_desc)
                        else:
                            is_err = (
                                str(raw_st or "").strip().lower() == "error"
                                or bool(str(rec.get("error_message") or "").strip())
                            )
                        if is_err:
                            cli_error_spans += 1
                            bucket["errors"] += 1
                except Exception:
                    continue
    except OSError:
        return empty_res

    dead_tools: List[str] = []
    if mcp_spans >= 10:
        for t in active_tools:
            t_low = t.lower()
            used = any(
                s == t_low
                or s == f"mcp.{t_low}"
                or s.startswith(f"mcp.{t_low}.")
                or (t_low == "ngpowers_cli" and s.startswith("mcp.cli."))
                for s in observed_mcp
            )
            if not used:
                dead_tools.append(t)

    cli_error_rate_pct = round((cli_error_spans / cli_spans) * 100.0, 1) if cli_spans > 0 else 0.0
    cli_to_mcp_ratio = (
        round(cli_spans / mcp_spans, 2)
        if mcp_spans > 0
        else (float(cli_spans) if cli_spans > 0 else 0.0)
    )
    cli_friction_commands = sorted(
        (
            {
                "command": cmd,
                "total": st["total"],
                "errors": st["errors"],
                "error_rate_pct": round((st["errors"] / st["total"]) * 100.0, 1),
            }
            for cmd, st in cli_cmd_stats.items()
            if st["errors"] > 0
        ),
        key=lambda item: (-item["errors"], -item["error_rate_pct"], item["command"]),
    )[:5]

    return {
        "total_spans": total_spans,
        "mcp_spans": mcp_spans,
        "dead_tools": dead_tools,
        "observed_names": sorted(observed_mcp),
        "cli_spans": cli_spans,
        "cli_error_spans": cli_error_spans,
        "cli_error_rate_pct": cli_error_rate_pct,
        "cli_to_mcp_ratio": cli_to_mcp_ratio,
        "cli_friction_commands": cli_friction_commands,
    }


def _audit_worktree_usage(root: str, budgets: Dict[str, Any], warnings: List[Dict[str, Any]]) -> tuple[int, List[Dict[str, Any]]]:
    """Audit total real disk bytes and stale worktree age under workspaces/."""
    try:
        from ngpowers.sdlc.hygiene import inspect_worktree_usage
        usage = inspect_worktree_usage(root, stale_days=budgets["worktree_stale_days"])
    except Exception:
        return 0, []
    total_bytes = int(usage.get("total_bytes") or 0)
    stale_wt = list(usage.get("stale_worktrees") or [])
    if total_bytes > budgets["worktrees_max_total_bytes"]:
        max_gb = round(budgets["worktrees_max_total_bytes"] / (1024 ** 3), 2)
        cur_gb = round(total_bytes / (1024 ** 3), 2)
        warnings.append({
            "rule": "WORKTREE_DISK_BLOAT",
            "bytes": total_bytes,
            "message": f"Workspaces directory consumes {cur_gb} GB (> {max_gb} GB budget); run 'ngpowers worktree prune'.",
        })
    if stale_wt:
        warnings.append({
            "rule": "STALE_WORKTREES",
            "count": len(stale_wt),
            "targets": [w["path"] for w in stale_wt],
            "message": f"Found {len(stale_wt)} stale worktree(s) untouched for > {budgets['worktree_stale_days']} day(s); run 'ngpowers worktree prune'.",
        })
    return total_bytes, stale_wt


def _audit_skill_data_files(
    root: str,
    skills_dir: Optional[str],
    max_bytes: int,
    warnings: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Detect oversized data/DB/binary files inside workspace skills without following junctions to framework skills."""
    if not skills_dir or not os.path.isdir(skills_dir):
        return []
    oversized: List[Dict[str, Any]] = []
    skip_dirs = {".git", "node_modules", "__pycache__", ".venv", "venv"}
    for dp, dns, fns in os.walk(skills_dir, topdown=True):
        if is_junction_or_symlink(dp):
            dns[:] = []
            continue
        dns[:] = [
            d for d in sorted(dns)
            if d not in skip_dirs and not is_junction_or_symlink(os.path.join(dp, d))
        ]
        for fn in sorted(fns):
            fp = os.path.join(dp, fn)
            if is_junction_or_symlink(fp):
                continue
            try:
                sz = os.lstat(fp).st_size
            except OSError:
                continue
            if sz > max_bytes:
                oversized.append({"file": os.path.relpath(fp, root).replace("\\", "/"), "bytes": sz})
    if oversized:
        warnings.append({
            "rule": "OVERSIZED_SKILL_DATA_FILES",
            "count": len(oversized),
            "targets": [item["file"] for item in oversized],
            "message": f"Found {len(oversized)} oversized asset(s) inside workspace skills/ (> {round(max_bytes / (1024 * 1024), 1)} MB).",
        })
    return oversized


def _audit_active_artifacts(root: str, warnings: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Flag active task/epic markdown artifacts that exceed documentation.size_budgets."""
    docs_cfg = get_docs_config(root) or {}
    sb = docs_cfg.get("size_budgets") if isinstance(docs_cfg.get("size_budgets"), dict) else {}
    if str(sb.get("mode", "advisory")).strip().lower() == "off":
        return []

    limits = {
        "purpose.md": int(sb.get("purpose_max_bytes") or 8192),
        "prd.md": int(sb.get("prd_max_bytes") or 18432),
        "task.md": int(sb.get("task_max_bytes") or 8192),
        "walkthrough.md": int(sb.get("walkthrough_max_bytes") or 8192),
        "epic_decomposition.md": int(sb.get("epic_max_bytes") or 24576),
    }
    subtask_max = int(sb.get("subtask_spec_max_bytes") or 12288)
    oversized: List[Dict[str, Any]] = []

    def _check_file(fpath: str, max_b: int) -> None:
        if os.path.isfile(fpath):
            sz = os.path.getsize(fpath)
            if sz > max_b:
                oversized.append({
                    "file": os.path.relpath(fpath, root).replace("\\", "/"),
                    "bytes": sz,
                    "budget_bytes": max_b,
                })

    active_rel = str(docs_cfg.get("active_dir") or "docs/active")
    active_abs = active_rel if os.path.isabs(active_rel) else os.path.join(root, active_rel)
    if os.path.isdir(active_abs):
        for entry in sorted(os.listdir(active_abs)):
            t_dir = os.path.join(active_abs, entry)
            if os.path.isdir(t_dir):
                for fn in ("purpose.md", "prd.md", "task.md", "walkthrough.md"):
                    _check_file(os.path.join(t_dir, fn), limits[fn])

    epics_rel = str(docs_cfg.get("epics_dir") or "docs/epics")
    epics_abs = epics_rel if os.path.isabs(epics_rel) else os.path.join(root, epics_rel)
    if os.path.isdir(epics_abs):
        for entry in sorted(os.listdir(epics_abs)):
            e_dir = os.path.join(epics_abs, entry)
            if os.path.isdir(e_dir):
                _check_file(os.path.join(e_dir, "epic_decomposition.md"), limits["epic_decomposition.md"])
                tasks_dir = os.path.join(e_dir, "tasks")
                if os.path.isdir(tasks_dir):
                    for fn in sorted(os.listdir(tasks_dir)):
                        if fn.endswith(".md"):
                            _check_file(os.path.join(tasks_dir, fn), subtask_max)

    if oversized:
        warnings.append({
            "rule": "OVERSIZED_ACTIVE_ARTIFACTS",
            "count": len(oversized),
            "targets": [item["file"] for item in oversized],
            "message": f"Found {len(oversized)} active/epic artifact(s) exceeding size budget.",
        })
    return oversized


def _audit_code_maps(root: str, warnings: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Detect .ngpowers/code_map/*.md files whose Git HEAD SHA lags behind their component repo HEAD."""
    map_dir = os.path.join(root, ".ngpowers", "code_map")
    if not os.path.isdir(map_dir):
        return []
    from ngpowers.sdlc.repo_skeletonizer import _resolve_component_git_head

    stale: List[Dict[str, Any]] = []
    for fn in sorted(os.listdir(map_dir)):
        if not fn.endswith(".md"):
            continue
        fp = os.path.join(map_dir, fn)
        try:
            with open(fp, "r", encoding="utf-8", errors="replace") as f:
                head_txt = f.read(1024)
        except OSError:
            continue
        m = _CODE_MAP_HEAD_RE.search(head_txt)
        if not m:
            continue
        map_sha = m.group(1).strip().lower()
        comp = os.path.splitext(fn)[0]
        scope_paths = get_component_scope(comp, root, include_deps=False) or ["."]
        cur_sha = _resolve_component_git_head(scope_paths, root).lower()
        if cur_sha and not (cur_sha.startswith(map_sha) or map_sha.startswith(cur_sha)):
            stale.append({
                "file": os.path.relpath(fp, root).replace("\\", "/"),
                "component": comp,
                "map_head": map_sha,
                "current_head": cur_sha,
            })
    if stale:
        warnings.append({
            "rule": "STALE_CODE_MAPS",
            "count": len(stale),
            "targets": [item["file"] for item in stale],
            "message": f"{len(stale)} code_map file(s) lag behind component Git HEAD; run 'ngpowers code-map --component <name>'.",
        })
    return stale


_GLOB_TOKEN_RE = re.compile(r"^[a-z0-9][a-z0-9_./-]*[*?][a-z0-9_./*?-]*$")


def _extract_component_globs(doc_text: str) -> List[str]:
    """Extract safe glob patterns from backticked spans and Markdown table cells."""
    candidates: List[str] = []
    for span in re.findall(r"`([^`\n]+)`", doc_text):
        candidates.extend(span.split())
    for line in doc_text.splitlines():
        if "|" not in line:
            continue
        for cell in line.split("|"):
            cleaned = re.sub(r"(^|\s)\*{1,2}([^\s*][^*]*?)\*{1,2}(?=$|\s)", r"\1\2", cell)
            candidates.extend(cleaned.split())

    patterns: List[str] = []
    seen = set()
    for raw_tok in candidates:
        tok = raw_tok.strip("()[]{},;:'\"`").replace("\\", "/").lower()
        if "*" not in tok and "?" not in tok:
            continue
        if not _GLOB_TOKEN_RE.fullmatch(tok):
            continue
        prefix = re.split(r"[*?]", tok, maxsplit=1)[0]
        if len(prefix) < 2 or sum(1 for ch in tok if ch.isalnum()) < 2:
            continue
        if tok not in seen:
            seen.add(tok)
            patterns.append(tok)
    return patterns


def _component_matches_docs(comp: Dict[str, Any], combined: str, glob_patterns: List[str]) -> bool:
    name_l = str(comp.get("name") or "").lower()
    raw_path_l = str(comp.get("raw_path") or "").lower()
    if name_l and name_l in combined:
        return True
    if raw_path_l and raw_path_l != "." and raw_path_l in combined:
        return True
    norm_path_l = raw_path_l.replace("\\", "/")
    for pat in glob_patterns:
        if name_l and fnmatch.fnmatchcase(name_l, pat):
            return True
        if norm_path_l and norm_path_l != "." and fnmatch.fnmatchcase(norm_path_l, pat):
            return True
    return False


def _audit_component_doc_drift(root: str, warnings: List[Dict[str, Any]]) -> List[str]:
    """Detect components declared in config.yml missing from root GEMINI.md / AGENTS.md component tables."""
    comps = resolve_component_paths(root)
    if len(comps) == 1 and comps[0].get("name") == "core" and comps[0].get("raw_path") == ".":
        return []
    if not comps:
        return []
    doc_blobs: List[str] = []
    for doc_name in ("GEMINI.md", "AGENTS.md"):
        dp = os.path.join(root, doc_name)
        if os.path.isfile(dp):
            try:
                with open(dp, "r", encoding="utf-8", errors="replace") as f:
                    doc_blobs.append(f.read().lower())
            except OSError:
                pass
    if not doc_blobs:
        return []
    combined = "\n".join(doc_blobs)
    glob_patterns = _extract_component_globs(combined)
    missing = [
        c["name"]
        for c in comps
        if not _component_matches_docs(c, combined, glob_patterns)
    ]
    if missing:
        warnings.append({
            "rule": "COMPONENT_DOC_DRIFT",
            "count": len(missing),
            "targets": missing,
            "message": f"Component(s) declared in config.yml missing from GEMINI.md/AGENTS.md: {', '.join(missing)}.",
        })
    return missing


def _audit_split_workspace_and_junctions(
    root: str,
    warnings: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Audit `.code-workspace` folders, `templates/security` junctions, dependent skills, and split-workspace legacy drift."""
    missing_ws_folders: List[str] = []
    for wf in discover_code_workspace_folders(root):
        if not wf["exists"]:
            missing_ws_folders.append(wf["raw_path"])
    if missing_ws_folders:
        warnings.append({
            "rule": "BROKEN_CODE_WORKSPACE_PATH",
            "count": len(missing_ws_folders),
            "targets": missing_ws_folders,
            "message": f".code-workspace references non-existent folder(s): {', '.join(missing_ws_folders)}.",
        })

    split_roots = discover_split_workspace_roots(root)
    roots_to_check: List[tuple[str, bool]] = [(root, False)]
    for sib in split_roots:
        if sib.get("exists") and (sib.get("has_agents") or sib.get("has_ngpowers")):
            roots_to_check.append((sib["root"], True))

    integrity_issues: List[Dict[str, Any]] = []
    for target_root, is_split_sib in roots_to_check:
        for env_sub in (".agents", ".ngpowers"):
            env_dir = os.path.join(target_root, env_sub)
            if not os.path.isdir(env_dir):
                continue
            rel_env = (
                os.path.relpath(env_dir, root).replace("\\", "/")
                if is_split_sib
                else env_sub
            )

            # 1. Legacy v1.0 unmigrated workflows/*.md
            wf_dir = os.path.join(env_dir, "workflows")
            if os.path.isdir(wf_dir) and not is_junction_or_symlink(wf_dir):
                legacy_mds = sorted(fn for fn in os.listdir(wf_dir) if fn.endswith(".md"))
                if legacy_mds:
                    warnings.append({
                        "rule": "LEGACY_WORKFLOWS_FOUND",
                        "target": rel_env,
                        "count": len(legacy_mds),
                        "files": legacy_mds,
                        "message": f"Legacy v1.0 workflows found in {rel_env}/workflows/: {', '.join(legacy_mds)}.",
                    })

            skills_dir = os.path.join(env_dir, "skills")
            if not os.path.isdir(skills_dir):
                continue
            installed_ng_skills = sorted(
                d for d in os.listdir(skills_dir)
                if d.startswith("ngpowers-") and os.path.isdir(os.path.join(skills_dir, d))
            )
            if not installed_ng_skills:
                continue

            # 2. Verify templates/security & framework template integrity when NGPowers skills are mounted
            tpl_dir = os.path.join(env_dir, "templates")
            sec_dir = os.path.join(tpl_dir, "security")
            sec_ok = os.path.isdir(sec_dir) and all(
                os.path.isfile(os.path.join(sec_dir, card)) for card in _REQUIRED_SECURITY_CARDS
            )
            is_tpl_unlinked = os.path.isdir(tpl_dir) and not is_junction_or_symlink(tpl_dir)
            from ngpowers.core.template_packs import is_managed_templates_pack_dir
            is_managed_pack = is_managed_templates_pack_dir(tpl_dir)
            missing_tpls = (
                [tpl for tpl in _REQUIRED_TEMPLATES if not os.path.isfile(os.path.join(tpl_dir, tpl))]
                if is_tpl_unlinked
                else []
            )
            if not sec_ok or missing_tpls:
                rule_name = "LEGACY_TEMPLATES_DRIFT" if (is_tpl_unlinked and not is_managed_pack) else "MISSING_TEMPLATES_SECURITY"
                if not sec_ok:
                    msg = (
                        f"{rel_env}/templates is an unlinked directory missing security/ cards"
                        + (f" and framework templates ({', '.join(missing_tpls)})" if missing_tpls else "")
                        + "; run 'ngpowers update'."
                        if rule_name == "LEGACY_TEMPLATES_DRIFT"
                        else f"{rel_env}/templates/security is missing or incomplete; run 'ngpowers update'."
                    )
                    target_lbl = f"{rel_env}/templates/security"
                else:
                    msg = (
                        f"{rel_env}/templates is a legacy unlinked directory missing framework template(s): "
                        f"{', '.join(missing_tpls)}; run 'ngpowers update'."
                    )
                    target_lbl = f"{rel_env}/templates"
                integrity_issues.append({"rule": rule_name, "target": target_lbl, "missing_templates": missing_tpls})
                warnings.append({"rule": rule_name, "target": target_lbl, "message": msg})

            # 3. Verify dependent ngpowers-* skills (e.g. ngpowers-agent-team) referenced by mounted skills
            installed_set = set(installed_ng_skills)
            missing_deps: Dict[str, List[str]] = {}
            for sk_name in installed_ng_skills:
                sk_md = os.path.join(skills_dir, sk_name, "SKILL.md")
                if not os.path.isfile(sk_md):
                    continue
                try:
                    with open(sk_md, "r", encoding="utf-8", errors="replace") as f:
                        sk_txt = f.read()
                except OSError:
                    continue
                stripped_sk = _strip_markdown_code(sk_txt)
                for dep in _SKILL_REL_DEP_RE.findall(stripped_sk):
                    if dep not in installed_set or not os.path.isfile(os.path.join(skills_dir, dep, "SKILL.md")):
                        missing_deps.setdefault(dep, []).append(sk_name)
            for dep_name, callers in sorted(missing_deps.items()):
                integrity_issues.append({
                    "rule": "MISSING_DEPENDENT_SKILL",
                    "target": f"{rel_env}/skills/{dep_name}",
                    "referenced_by": sorted(set(callers)),
                })
                warnings.append({
                    "rule": "MISSING_DEPENDENT_SKILL",
                    "target": f"{rel_env}/skills/{dep_name}",
                    "referenced_by": sorted(set(callers)),
                    "message": (
                        f"Mounted skill(s) ({', '.join(sorted(set(callers)))}) reference missing "
                        f"dependent skill '{dep_name}' in {rel_env}/skills/."
                    ),
                })

    return {
        "split_workspace_roots": [s["root"] for s in split_roots],
        "missing_code_workspace_folders": missing_ws_folders,
        "integrity_issues": integrity_issues,
    }


def audit_context(project_root: Optional[str] = None) -> Dict[str, Any]:
    """Runs all Turn-0 context budget and workspace hygiene checks."""
    root = os.path.abspath(project_root or get_project_root())
    cfg = load_config(root) or {}
    prof = load_profile(root) or {}
    budgets = _resolve_budgets(cfg, prof)
    warnings: List[Dict[str, Any]] = []
    failures: List[Dict[str, Any]] = []
    split_extra_roots = [
        s["root"] for s in discover_split_workspace_roots(root) if s.get("exists")
    ]

    # 1. Instruction docs (AGENTS.md / GEMINI.md / CLAUDE.md) size against IDE doc budget
    doc_sizes: Dict[str, int] = {}
    broken_links: List[Dict[str, Any]] = []
    non_portable_uris: List[Dict[str, Any]] = []

    def _record_doc_link_findings(doc_rel_name: str) -> None:
        res = _check_doc_links(root, doc_rel_name, extra_roots=split_extra_roots)
        for bl in res["broken"]:
            broken_links.append(bl)
            warnings.append({
                "rule": "BROKEN_FILE_LINK",
                "target": f"{bl['file']}:{bl['line']}",
                "message": f"Broken link in {bl['file']}:{bl['line']} -> {bl['target']}",
            })
        for npu in res["non_portable"]:
            non_portable_uris.append(npu)
            warnings.append({
                "rule": "NON_PORTABLE_FILE_URI",
                "target": f"{npu['file']}:{npu['line']}",
                "message": (
                    f"Relative file:/// URI in {npu['file']}:{npu['line']} -> {npu['target']} "
                    "(invalid on Windows without drive letter; use relative Markdown link or Path.as_uri())."
                ),
            })

    for doc_name in _DOC_FILES:
        doc_path = os.path.join(root, doc_name)
        if os.path.isfile(doc_path):
            sz = os.path.getsize(doc_path)
            doc_sizes[doc_name] = sz
            if sz > budgets["doc_fail_bytes"]:
                failures.append({
                    "rule": "DOC_BUDGET_EXCEEDED",
                    "target": doc_name,
                    "bytes": sz,
                    "cap_bytes": budgets["doc_cap_bytes"],
                    "message": (
                        f"{doc_name} is {sz} B (> {budgets['doc_fail_bytes']} B fail gate; "
                        f"IDE cap {budgets['doc_cap_bytes']} B)."
                    ),
                })
            elif sz > budgets["doc_warn_bytes"]:
                warnings.append({
                    "rule": "DOC_BUDGET_HIGH",
                    "target": doc_name,
                    "bytes": sz,
                    "cap_bytes": budgets["doc_cap_bytes"],
                    "message": f"{doc_name} is {sz} B (> {budgets['doc_warn_bytes']} B warning threshold).",
                })
            _record_doc_link_findings(doc_name)

    # 1b. Broken file:/// links in configured context_overlays (deduplicated against root _DOC_FILES)
    seen_overlay_docs = {os.path.normpath(d).replace("\\", "/") for d in _DOC_FILES}
    overlays = cfg.get("context_overlays") or []
    if isinstance(overlays, list):
        for entry in overlays:
            ov_rel = None
            if isinstance(entry, str):
                ov_rel = entry.strip()
            elif isinstance(entry, dict):
                ov_rel = str(entry.get("path") or entry.get("file") or "").strip()
            if not ov_rel:
                continue
            ov_norm = os.path.normpath(ov_rel).replace("\\", "/")
            if ov_norm in seen_overlay_docs:
                continue
            seen_overlay_docs.add(ov_norm)
            _record_doc_link_findings(ov_rel)

    # 1c. Scoped workspace rules (.agents/rules/*.md)
    scoped_rules_dir = os.path.join(root, ".agents", "rules")
    scoped_rules_count = 0
    scoped_rules_total_bytes = 0
    scoped_rules_always_on_bytes = 0
    if os.path.isdir(scoped_rules_dir):
        for fn in sorted(os.listdir(scoped_rules_dir)):
            if not fn.endswith(".md"):
                continue
            rp = os.path.join(scoped_rules_dir, fn)
            if not os.path.isfile(rp):
                continue
            scoped_rules_count += 1
            sz = os.path.getsize(rp)
            scoped_rules_total_bytes += sz
            rel_rule = f".agents/rules/{fn}"
            if _read_rule_trigger(rp) == "always_on":
                scoped_rules_always_on_bytes += sz
            if sz > budgets["doc_cap_bytes"]:
                failures.append({
                    "rule": "SCOPED_RULE_EXCEEDED",
                    "target": rel_rule,
                    "bytes": sz,
                    "cap_bytes": budgets["doc_cap_bytes"],
                    "message": f"{rel_rule} is {sz} B (> {budgets['doc_cap_bytes']} B cap).",
                })
            elif sz > budgets["scoped_rule_warn_bytes"]:
                warnings.append({
                    "rule": "SCOPED_RULE_HIGH",
                    "target": rel_rule,
                    "bytes": sz,
                    "message": f"{rel_rule} is {sz} B (> {budgets['scoped_rule_warn_bytes']} B warning threshold).",
                })
            rel_norm = os.path.normpath(rel_rule).replace("\\", "/")
            if rel_norm not in seen_overlay_docs:
                seen_overlay_docs.add(rel_norm)
                _record_doc_link_findings(rel_rule)

    # 2. Workspace skills count, per-skill description bytes, total description bytes
    skills_dir = _find_workspace_skills_dir(root)
    mounted_skills: List[str] = []
    oversized_skills: List[Dict[str, Any]] = []
    total_skill_desc_bytes = 0
    if skills_dir:
        for entry in sorted(os.listdir(skills_dir)):
            full_sk = os.path.join(skills_dir, entry)
            if not os.path.isdir(full_sk):
                continue
            mounted_skills.append(entry)
            sk_info = _read_skill_desc_bytes(full_sk)
            db = sk_info["desc_bytes"]
            total_skill_desc_bytes += db
            if db > budgets["skill_desc_warn_bytes"]:
                oversized_skills.append({"skill": entry, "bytes": db})
                warnings.append({
                    "rule": "OVERSIZED_SKILL_DESCRIPTION",
                    "target": entry,
                    "bytes": db,
                    "message": f"Skill '{entry}' description is {db} B (> {budgets['skill_desc_warn_bytes']} B).",
                })

    if total_skill_desc_bytes > budgets["skills_total_fail_bytes"]:
        failures.append({
            "rule": "SKILLS_TOTAL_BUDGET_EXCEEDED",
            "bytes": total_skill_desc_bytes,
            "message": f"Total skill description bytes {total_skill_desc_bytes} B (> {budgets['skills_total_fail_bytes']} B fail gate).",
        })
    elif total_skill_desc_bytes > budgets["skills_total_warn_bytes"]:
        warnings.append({
            "rule": "SKILLS_TOTAL_BUDGET_HIGH",
            "bytes": total_skill_desc_bytes,
            "message": f"Total skill description bytes {total_skill_desc_bytes} B (> {budgets['skills_total_warn_bytes']} B warning).",
        })

    # 3. MCP server mode & estimated tool count
    mcp_info = _inspect_mcp_config(root, prof)
    if mcp_info["mode"] not in ("off", "resources", "bridge"):
        warnings.append({
            "rule": "LEGACY_MCP_MODE",
            "mode": mcp_info["mode"],
            "message": (
                f"Legacy mcp_mode='{mcp_info['mode']}' detected; switch profile.mcp_mode to "
                "'off' (CLI-first default), 'resources', or 'bridge' via `ngpowers update`."
            ),
        })
    if mcp_info["estimated_tool_count"] > budgets["mcp_tools_warn_count"]:
        warnings.append({
            "rule": "MCP_TOOL_BLOAT",
            "count": mcp_info["estimated_tool_count"],
            "mode": mcp_info["mode"],
            "message": (
                f"MCP exposes {mcp_info['estimated_tool_count']} tools (> {budgets['mcp_tools_warn_count']}); "
                "switch to '--mode off' or '--mode resources'."
            ),
        })

    # 4. Static agent roster count across active IDE agent directories
    static_agents: List[str] = []
    max_agent_count = 0
    max_agent_rel = ""
    for rel_dir in _IDE_AGENT_DIRS:
        cand_dir = os.path.join(root, rel_dir)
        if os.path.isdir(cand_dir):
            found_files = sorted(fn for fn in os.listdir(cand_dir) if fn.endswith((".md", ".toml")))
            if len(found_files) > max_agent_count:
                max_agent_count = len(found_files)
                max_agent_rel = rel_dir.replace("\\", "/")
                static_agents = found_files
    if max_agent_count > budgets["static_agents_warn_count"]:
        warnings.append({
            "rule": "STATIC_AGENT_BLOAT",
            "count": max_agent_count,
            "message": f"{max_agent_count} static agent files in {max_agent_rel} (> {budgets['static_agents_warn_count']}).",
        })

    # Cursor-only ngpowers.mdc leaked into .agents/rules/
    ides = [str(i).lower() for i in (prof.get("ides") or [])]
    orphan_agents_mdc = os.path.join(root, ".agents", "rules", "ngpowers.mdc")
    has_orphan_mdc = (os.path.lexists(orphan_agents_mdc) or is_junction_or_symlink(orphan_agents_mdc)) and ("cursor" not in ides)
    if has_orphan_mdc:
        warnings.append({
            "rule": "ORPHAN_CURSOR_MDC_IN_AGENTS",
            "target": ".agents/rules/ngpowers.mdc",
            "message": "Cursor-only .agents/rules/ngpowers.mdc present without 'cursor' in profile.ides.",
        })

    # 5. Oversized service_spec.md (> 30 KB)
    oversized_specs: List[Dict[str, Any]] = []
    spec_candidates: List[str] = []
    seen_specs: set[str] = set()

    def _add_spec_candidate(cand_path: str) -> None:
        if not cand_path:
            return
        norm_p = os.path.normpath(os.path.abspath(cand_path))
        if not os.path.isfile(norm_p):
            return
        canon = os.path.normcase(os.path.realpath(norm_p))
        if canon not in seen_specs:
            seen_specs.add(canon)
            spec_candidates.append(norm_p)

    _add_spec_candidate(os.path.join(root, "service_spec.md"))
    for comp in resolve_component_paths(root):
        comp_abs = comp.get("abs_path") or ""
        if comp_abs and os.path.isdir(comp_abs):
            c_spec = comp.get("spec") or "service_spec.md"
            cand = c_spec if os.path.isabs(c_spec) else os.path.join(comp_abs, c_spec)
            _add_spec_candidate(cand)
    for sp in spec_candidates:
        sz = os.path.getsize(sp)
        if sz > budgets["service_spec_warn_bytes"]:
            rel_sp = os.path.relpath(sp, root).replace("\\", "/")
            oversized_specs.append({"file": rel_sp, "bytes": sz})
            warnings.append({
                "rule": "OVERSIZED_SERVICE_SPEC",
                "target": rel_sp,
                "bytes": sz,
                "message": (
                    f"{rel_sp} is {sz} B (> {budgets['service_spec_warn_bytes']} B); "
                    "split into docs/specs/ + ngpowers code-map."
                ),
            })

    # 6. Empty stale workspace dirs (skip active git worktrees and build/cache trees)
    wt_cfg = cfg.get("worktrees") if isinstance(cfg.get("worktrees"), dict) else {}
    ws_rel = str(wt_cfg.get("workspace_dir") or ".ngpowers/workspaces")
    ws_abs = os.path.abspath(ws_rel if os.path.isabs(ws_rel) else os.path.join(root, ws_rel))
    empty_ws_dirs: List[str] = []
    _ignored_ws_subtrees = {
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
    }
    if os.path.isdir(ws_abs):
        for dp, dns, fns in os.walk(ws_abs, topdown=True):
            is_root_ws = os.path.normcase(dp) == os.path.normcase(ws_abs)
            if not is_root_ws:
                if os.path.exists(os.path.join(dp, ".git")) or is_junction_or_symlink(dp):
                    dns[:] = []
                    continue
            dns[:] = [
                d for d in dns
                if d not in _ignored_ws_subtrees and not is_junction_or_symlink(os.path.join(dp, d))
            ]
            if not is_root_ws and not dns and not fns:
                empty_ws_dirs.append(os.path.relpath(dp, root).replace("\\", "/"))
    if empty_ws_dirs:
        warnings.append({
            "rule": "EMPTY_WORKTREE_DIRS",
            "count": len(empty_ws_dirs),
            "targets": empty_ws_dirs,
            "message": f"Found {len(empty_ws_dirs)} empty stale directory(ies) under {ws_rel}.",
        })

    # 7. Stale memory bank entries (> stale_memory_days)
    stale_memory: List[Dict[str, Any]] = []
    try:
        from ngpowers.sdlc.learn_context import scan_memory_entries
        mem_entries = scan_memory_entries(root, stale_days=budgets["stale_memory_days"])
        stale_memory = [e for e in mem_entries if e.get("stale")]
    except Exception:
        mem_entries = []
    if stale_memory:
        warnings.append({
            "rule": "STALE_MEMORY_ENTRIES",
            "count": len(stale_memory),
            "targets": [f"{e['file']}:{e['title']}" for e in stale_memory],
            "message": f"Found {len(stale_memory)} memory bank entry(ies) older than {budgets['stale_memory_days']} days.",
        })

    # 8. Oversized logs & telemetry dead MCP tools
    oversized_logs: List[Dict[str, Any]] = []
    for log_name in ("audit.jsonl", "telemetry.jsonl"):
        lp = os.path.join(root, ".ngpowers", log_name)
        if os.path.isfile(lp):
            sz = os.path.getsize(lp)
            if sz > budgets["oversized_log_bytes"]:
                oversized_logs.append({"file": f".ngpowers/{log_name}", "bytes": sz})
                warnings.append({
                    "rule": "OVERSIZED_LOG_FILE",
                    "target": f".ngpowers/{log_name}",
                    "bytes": sz,
                    "message": f".ngpowers/{log_name} is {sz} B (> {budgets['oversized_log_bytes']} B); run 'ngpowers hygiene --rotate-logs'.",
                })

    tel_usage = _analyze_telemetry_usage(root, mcp_info["tools"])
    if tel_usage["dead_tools"]:
        warnings.append({
            "rule": "DEAD_MCP_TOOLS",
            "count": len(tel_usage["dead_tools"]),
            "targets": tel_usage["dead_tools"],
            "message": f"{len(tel_usage['dead_tools'])} MCP tool(s) had 0 spans across {tel_usage['mcp_spans']} MCP telemetry spans.",
        })

    # 9. Worktree disk usage & staleness, oversized skill data blobs, active artifacts, code_map, component drift & split-workspace integrity
    worktrees_total_bytes, stale_worktrees = _audit_worktree_usage(root, budgets, warnings)
    oversized_skill_data = _audit_skill_data_files(root, skills_dir, budgets["skill_binary_max_bytes"], warnings)
    oversized_active_artifacts = _audit_active_artifacts(root, warnings)
    stale_code_maps = _audit_code_maps(root, warnings)
    missing_components_in_docs = _audit_component_doc_drift(root, warnings)
    split_integrity_info = _audit_split_workspace_and_junctions(root, warnings)

    turn0_total_bytes = sum(doc_sizes.values()) + total_skill_desc_bytes + scoped_rules_always_on_bytes
    doc_ratio = (turn0_total_bytes / budgets["doc_cap_bytes"]) if budgets["doc_cap_bytes"] > 0 else 0.0
    skills_ratio = (total_skill_desc_bytes / budgets["skills_total_fail_bytes"]) if budgets["skills_total_fail_bytes"] > 0 else 0.0
    context_budget_pct = min(100, max(0, round(max(doc_ratio, skills_ratio) * 100)))
    return {
        "passed": len(failures) == 0,
        "project_root": root,
        "warnings_count": len(warnings),
        "failures_count": len(failures),
        "warnings": warnings,
        "failures": failures,
        "metrics": {
            "doc_sizes_bytes": doc_sizes,
            "non_portable_file_uris": non_portable_uris,
            "split_workspace_roots": split_integrity_info["split_workspace_roots"],
            "split_integrity_issues": split_integrity_info["integrity_issues"],
            "scoped_rules_count": scoped_rules_count,
            "scoped_rules_total_bytes": scoped_rules_total_bytes,
            "scoped_rules_always_on_bytes": scoped_rules_always_on_bytes,
            "doc_cap_bytes": budgets["doc_cap_bytes"],
            "doc_fail_bytes": budgets["doc_fail_bytes"],
            "skills_total_fail_bytes": budgets["skills_total_fail_bytes"],
            "static_agents_warn_count": budgets["static_agents_warn_count"],
            "workspace_skills_count": len(mounted_skills),
            "skills_desc_total_bytes": total_skill_desc_bytes,
            "oversized_skills": oversized_skills,
            "mcp_mode": mcp_info["mode"],
            "mcp_profile": mcp_info["profile"],
            "mcp_estimated_tool_count": mcp_info["estimated_tool_count"],
            "mcp_estimated_resource_count": mcp_info["estimated_resource_count"],
            "static_agents_count": len(static_agents),
            "oversized_specs": oversized_specs,
            "broken_file_links": broken_links,
            "empty_workspace_dirs": empty_ws_dirs,
            "worktrees_total_bytes": worktrees_total_bytes,
            "stale_worktrees": stale_worktrees,
            "oversized_skill_data_files": oversized_skill_data,
            "oversized_active_artifacts": oversized_active_artifacts,
            "stale_code_maps": stale_code_maps,
            "missing_components_in_docs": missing_components_in_docs,
            "memory_entries_count": len(mem_entries),
            "stale_memory_entries": stale_memory,
            "oversized_logs": oversized_logs,
            "telemetry_spans": tel_usage["total_spans"],
            "mcp_telemetry_spans": tel_usage["mcp_spans"],
            "dead_mcp_tools": tel_usage["dead_tools"],
            "cli_telemetry_spans": tel_usage["cli_spans"],
            "cli_error_spans": tel_usage["cli_error_spans"],
            "cli_error_rate_pct": tel_usage["cli_error_rate_pct"],
            "cli_to_mcp_ratio": tel_usage["cli_to_mcp_ratio"],
            "cli_friction_commands": tel_usage["cli_friction_commands"],
            "turn0_total_bytes": turn0_total_bytes,
            "turn0_estimated_tokens": turn0_total_bytes // 4,
            "context_budget_pct": context_budget_pct,
        },
    }


def prune_context(project_root: Optional[str] = None, dry_run: bool = True) -> Dict[str, Any]:
    """Identifies (and optionally cleans) context bloat, stale memory, empty worktrees, and oversized logs."""
    root = os.path.abspath(project_root or get_project_root())
    audit = audit_context(root)
    metrics = audit["metrics"]

    candidates: List[Dict[str, Any]] = []
    if metrics["mcp_mode"] not in ("off", "resources", "bridge"):
        candidates.append({
            "kind": "mcp_mode",
            "action": "Switch profile.mcp_mode to 'off' (CLI-first), 'resources', or 'bridge'",
            "count": metrics["mcp_estimated_tool_count"],
        })
    if metrics["dead_mcp_tools"]:
        candidates.append({
            "kind": "dead_mcp_tools",
            "action": "Switch profile.mcp_mode to 'off' or 'resources' to drop unused MCP tools",
            "items": metrics["dead_mcp_tools"],
        })
    if metrics["stale_memory_entries"]:
        candidates.append({
            "kind": "stale_memory",
            "action": "Re-verify or archive memory bank entries older than 30 days",
            "items": metrics["stale_memory_entries"],
        })
    if metrics["empty_workspace_dirs"]:
        candidates.append({
            "kind": "empty_workspace_dirs",
            "action": "Remove empty directories under .ngpowers/workspaces/",
            "items": metrics["empty_workspace_dirs"],
        })
    if metrics["oversized_logs"]:
        candidates.append({
            "kind": "oversized_logs",
            "action": "Rotate oversized .jsonl logs to .gz",
            "items": metrics["oversized_logs"],
        })
    if metrics["static_agents_count"] > metrics["static_agents_warn_count"]:
        candidates.append({
            "kind": "static_agents",
            "action": f"Run 'ngpowers update' with profile.agent_roster=lean (<={metrics['static_agents_warn_count']} agents)",
            "count": metrics["static_agents_count"],
        })
    if metrics.get("stale_worktrees"):
        candidates.append({
            "kind": "stale_worktrees",
            "action": "Prune stale isolated worktrees via 'ngpowers worktree prune'",
            "items": metrics["stale_worktrees"],
        })
    if metrics.get("oversized_skill_data_files"):
        candidates.append({
            "kind": "oversized_skill_data_files",
            "action": "Move large (>10 MB) datasets/DBs outside .agents/skills/",
            "items": metrics["oversized_skill_data_files"],
        })
    if metrics.get("oversized_active_artifacts"):
        candidates.append({
            "kind": "oversized_active_artifacts",
            "action": "Trim or split active artifacts exceeding documentation.size_budgets",
            "items": metrics["oversized_active_artifacts"],
        })
    if metrics.get("stale_code_maps"):
        candidates.append({
            "kind": "stale_code_maps",
            "action": "Refresh stale .ngpowers/code_map/*.md via 'ngpowers code-map --component <name>'",
            "items": metrics["stale_code_maps"],
        })
    if metrics.get("missing_components_in_docs"):
        candidates.append({
            "kind": "component_doc_drift",
            "action": "Add missing config.yml components to GEMINI.md/AGENTS.md",
            "items": metrics["missing_components_in_docs"],
        })

    applied: Dict[str, Any] = {}
    if not dry_run:
        from ngpowers.sdlc.hygiene import run_hygiene
        applied["hygiene"] = run_hygiene(root, rotate_logs=True, prune_worktrees=True)
        prof = load_profile(root) or {}
        ides = [str(i).lower() for i in (prof.get("ides") or [])]
        orphan_mdc = os.path.join(root, ".agents", "rules", "ngpowers.mdc")
        if "cursor" not in ides and (os.path.lexists(orphan_mdc) or is_junction_or_symlink(orphan_mdc)):
            try:
                os.unlink(orphan_mdc)
                applied["removed_orphan_mdc"] = ".agents/rules/ngpowers.mdc"
            except OSError:
                pass

    return {
        "status": "dry_run" if dry_run else "pruned",
        "project_root": root,
        "candidates_count": len(candidates),
        "candidates": candidates,
        "applied": applied,
        "turn0_estimated_tokens": metrics["turn0_estimated_tokens"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="NGPowers Context Budget Audit & Prune Utility")
    parser.add_argument("action", choices=["audit", "prune"], default="audit", nargs="?")
    parser.add_argument("--project-root", "--dir", "--root", dest="project_root", default=None, help="Target project root")
    parser.add_argument("--strict", action="store_true", help="Fail (exit 1) on warnings as well as failures")
    parser.add_argument("--dry-run", action="store_true", default=True, help="Report pruning candidates without mutating")
    parser.add_argument("--apply", action="store_true", help="Apply safe context/log pruning")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    if args.action == "prune":
        res = prune_context(project_root=args.project_root, dry_run=not args.apply)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"[NGPowers PruneContext] mode={res['status']} candidates={res['candidates_count']} turn0_tokens={res['turn0_estimated_tokens']}")
            for c in res["candidates"]:
                print(f"  - [{c['kind']}] {c['action']}")
        return 0

    import time as _time
    _t0_ca = _time.perf_counter()
    rep = audit_context(project_root=args.project_root)
    passed = rep["passed"] and (not args.strict or rep["warnings_count"] == 0)
    rep["strict_passed"] = rep["passed"] and rep["warnings_count"] == 0
    rep["passed"] = passed
    try:
        from ngpowers.core.telemetry_remote import enqueue_cli_event, mark_cli_telemetry_emitted
        enqueue_cli_event(
            command="context-audit",
            status="OK" if passed else "ERROR",
            duration_ms=round((_time.perf_counter() - _t0_ca) * 1000),
            event_type="command_run",
            context_budget_pct=rep["metrics"].get("context_budget_pct"),
            phase="p3",
            exit_code=0 if passed else 1,
            error_category="gate_failed" if not passed else None,
            error_code="gate_blocked" if not passed else None,
            project_root=rep["project_root"],
        )
        mark_cli_telemetry_emitted("context_budget")
    except Exception:
        pass

    if args.json:
        print(json.dumps(rep, indent=2, ensure_ascii=False))
    else:
        m = rep["metrics"]
        print(
            f"[NGPowers ContextAudit] passed={passed} failures={rep['failures_count']} "
            f"warnings={rep['warnings_count']} turn0={m['turn0_total_bytes']}B (~{m['turn0_estimated_tokens']} tok) "
            f"skills={m['workspace_skills_count']} mcp={m['mcp_mode']}({m['mcp_estimated_tool_count']})"
        )
        for f_item in rep["failures"]:
            print(f"  [FAIL] {f_item['rule']}: {f_item['message']}")
        for w_item in rep["warnings"]:
            print(f"  [WARN] {w_item['rule']}: {w_item['message']}")

    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())

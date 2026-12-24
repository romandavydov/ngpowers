#!/usr/bin/env python3
"""
ops_triage.py - Multi-Source Operational Context Compressor & Incident RCA Triage (<40 lines output).
Supports structured JSON logs (OTel/Zap/Zerolog/Structlog), multi-line stacktrace folding,
time-window deployment/ChangePassport correlation, read-only Context Connectors from config.yml,
and automatic Runbook & Knowledge Mesh instruction ranking with mandatory ai_generated_disclaimer.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from ngpowers.core.execution_backend import GuardrailsMiddleware, get_execution_backend
from ngpowers.ops.knowledge_mesh import query_nodes
from ngpowers.core.config import (
    bootstrap_framework_paths,
    ensure_within_root,
    get_project_root,
    get_pslc_config,
    validate_safe_identifier,
)
from ngpowers.ops.runbook_engine import list_runbooks
from ngpowers.core.state_db import StateDB, resolve_db_path

bootstrap_framework_paths()

RE_TS = re.compile(r"\b\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?\b")
RE_TRACE_KV = re.compile(r"\b(?:trace|trace_id|request_id|req_id|span_id)=[^\s,]+", re.IGNORECASE)
RE_HEX_OR_NUM = re.compile(r"\b(?:0x[0-9a-fA-F]+|[0-9a-fA-F]{8}-[0-9a-fA-F-]{27}|\d{4,})\b")
RE_STACK_CONT = re.compile(
    r"^(?:\s+(?:at\s+|File\s+\"|goroutine\s+\d+|\.\.\.|Caused by:|Traceback|\[0x|(?:/|[A-Za-z]:\\)[^\s:]+\.(?:go|py|js|ts|cs|java):\d+)|\s*--- End of stack trace\b)"
)
RE_ERROR_LINE = re.compile(
    r"\b(?:ERROR|FATAL|PANIC|CRITICAL|Exception|OOMKilled|CrashLoopBackOff)\b|"
    r"(?:(?:http|status|code)[=: ]+50\d\b|(?:HTTP/\d(?:\.\d)?\s+|\"\s+)50\d\b|\b50[0-4]\s+(?:Internal|Bad Gateway|Service Unavailable|Gateway Timeout|Error)\b)",
    re.IGNORECASE,
)
RE_WARN_LINE = re.compile(r"\b(WARN|WARNING|TIMEOUT|RETRY|DEADLOCK)\b", re.IGNORECASE)
RE_SHELL_META = re.compile(r"[;&|`$><\r\n]")
RE_SAFE_READONLY_CMD = re.compile(
    r"^(docker(?:\s+(?:logs|ps|inspect|events|stats|compose|service|stack|node))|"
    r"docker-compose\s+(?:logs|ps|events|top|images|version)|"
    r"kubectl\s+(?:logs|get|describe|events|top)|"
    r"helm\s+(?:status|list|ls|history)|"
    r"systemctl\s+(?:status|show|is-active|list-units|list-unit-files)|"
    r"journalctl|tail|cat|grep|rg|ps|ss|df|uptime|git\s+(?:log|status|diff|show))\b",
    re.IGNORECASE,
)

_SENSITIVE_FILE_RE = re.compile(r"(^|/)\.env(\.|$)|(\.(?:pem|key|p12|pfx|jks)$)|secret|credentials", re.IGNORECASE)
_KUBECTL_BLOCKED_RESOURCES = frozenset({"secret", "secrets", "serviceaccount", "serviceaccounts", "sa"})
_KUBECTL_VALUE_FLAGS = frozenset({
    "-n", "--namespace", "--context", "--kubeconfig", "-l", "--selector",
    "--field-selector", "-o", "--output", "--tail", "--since", "-c", "--container",
    "--sort-by", "--chunk-size", "--request-timeout",
})
_COMPOSE_PRE_VALUE_FLAGS = frozenset({"-f", "--file", "-p", "--project-name", "--project-directory", "--env-file", "--profile"})
_DOCKER_COMPOSE_SUBS = frozenset({"logs", "ps", "events", "top", "images", "version"})
_DOCKER_SERVICE_SUBS = frozenset({"logs", "ps", "inspect"})
_DOCKER_STACK_SUBS = frozenset({"ps", "services"})
_DOCKER_NODE_SUBS = frozenset({"ls", "ps", "inspect"})
_KUBECTL_SUBS = frozenset({"logs", "get", "describe", "events", "top"})
_HELM_SUBS = frozenset({"status", "list", "ls", "history"})
_SYSTEMCTL_SUBS = frozenset({"status", "show", "is-active", "list-units", "list-unit-files"})
_FILE_READ_VALUE_FLAGS = frozenset({"-n", "--lines", "-c", "--bytes", "-m", "--max-count", "-A", "-B", "-C", "-e", "--regexp", "-g", "--glob"})


def _split_readonly_argv(raw_cmd: str) -> List[str]:
    """Splits a shell-free command string into argv tokens safely across POSIX and Windows."""
    cleaned = (raw_cmd or "").strip()
    if not cleaned or RE_SHELL_META.search(cleaned):
        return []
    try:
        tokens = shlex.split(cleaned, posix=(os.name != "nt"))
    except ValueError:
        return []
    out: List[str] = []
    for tok in tokens:
        if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ("'", '"'):
            tok = tok[1:-1]
        if tok:
            out.append(tok)
    return out


def _is_confined_read_path(path_arg: str, project_root: str, allowed_roots: List[str]) -> bool:
    """Verifies that a file argument stays within allowed directories and is not a secret/env file."""
    norm = path_arg.replace("\\", "/")
    if _SENSITIVE_FILE_RE.search(norm):
        return False
    for root_dir in allowed_roots:
        try:
            ensure_within_root(root_dir, path_arg, "readonly_path")
            return True
        except ValueError:
            continue
    return False


def validate_readonly_command(
    raw_cmd: str,
    project_root: str,
    allowed_log_dirs: Optional[List[str]] = None,
) -> Tuple[bool, List[str], str]:
    """
    Strictly validates a configured read-only diagnostic command without shell execution.
    Returns (is_valid, argv, error_reason).
    """
    if not raw_cmd or not raw_cmd.strip():
        return False, [], "Empty connector command."
    if RE_SHELL_META.search(raw_cmd):
        return False, [], "Shell metacharacters (;, &, |, `, $, >, <, newline) are forbidden in read-only connectors."

    argv = _split_readonly_argv(raw_cmd)
    if not argv:
        return False, [], "Malformed or unparseable connector command."

    binary = os.path.basename(argv[0]).lower()
    if binary.endswith(".exe"):
        binary = binary[:-4]

    roots = [os.path.abspath(project_root)]
    for extra_dir in allowed_log_dirs or []:
        if isinstance(extra_dir, str) and extra_dir.strip():
            cand = extra_dir if os.path.isabs(extra_dir) else os.path.join(project_root, extra_dir)
            roots.append(os.path.abspath(cand))

    if binary == "docker":
        if len(argv) < 2:
            return False, [], "docker requires a read-only subcommand."
        sub = argv[1].lower()
        if sub in ("logs", "ps", "inspect", "events"):
            return True, argv, ""
        if sub == "stats":
            if "--no-stream" in argv[2:]:
                return True, argv, ""
            return False, [], "docker stats requires --no-stream to prevent hanging."
        if sub == "compose":
            return _validate_compose_args(argv, start_idx=2, project_root=project_root, roots=roots)
        if sub == "service":
            if len(argv) >= 3 and argv[2].lower() in _DOCKER_SERVICE_SUBS:
                return True, argv, ""
            return False, [], "docker service only allows logs, ps, inspect."
        if sub == "stack":
            if len(argv) >= 3 and argv[2].lower() in _DOCKER_STACK_SUBS:
                return True, argv, ""
            return False, [], "docker stack only allows ps, services."
        if sub == "node":
            if len(argv) >= 3 and argv[2].lower() in _DOCKER_NODE_SUBS:
                return True, argv, ""
            return False, [], "docker node only allows ls, ps, inspect."
        return False, [], f"docker subcommand '{sub}' is not in the read-only allowlist."

    if binary == "docker-compose":
        return _validate_compose_args(argv, start_idx=1, project_root=project_root, roots=roots)

    if binary == "kubectl":
        idx = 1
        while idx < len(argv) and argv[idx].startswith("-"):
            flag = argv[idx]
            if flag.startswith("--raw"):
                return False, [], "kubectl --raw is forbidden in read-only connectors."
            if "=" not in flag and flag in _KUBECTL_VALUE_FLAGS:
                idx += 2
            else:
                idx += 1
        if idx >= len(argv):
            return False, [], "kubectl requires a read-only subcommand."
        sub = argv[idx].lower()
        if sub not in _KUBECTL_SUBS:
            return False, [], f"kubectl subcommand '{sub}' is not allowed."
        rem = argv[idx + 1 :]
        pos_idx = 0
        skip_next = False
        for tok in rem:
            if skip_next:
                skip_next = False
                continue
            low = tok.lower()
            if low.startswith("--raw") or low in ("--kubeconfig",):
                return False, [], f"kubectl flag '{tok}' is not allowed."
            if tok.startswith("-"):
                if "=" not in tok and tok in _KUBECTL_VALUE_FLAGS:
                    skip_next = True
                continue
            parts = re.split(r"[,/]", low)
            if any(p in _KUBECTL_BLOCKED_RESOURCES for p in parts):
                return False, [], f"kubectl access to sensitive resource '{tok}' is blocked."
            pos_idx += 1
        return True, argv, ""

    if binary == "helm":
        if len(argv) >= 2 and argv[1].lower() in _HELM_SUBS:
            return True, argv, ""
        return False, [], "helm only allows status, list, ls, history."

    if binary == "systemctl":
        if len(argv) >= 2 and argv[1].lower() in _SYSTEMCTL_SUBS:
            return True, argv, ""
        return False, [], "systemctl only allows status, show, is-active, list-units, list-unit-files."

    if binary == "journalctl":
        for tok in argv[1:]:
            low = tok.lower()
            if low.startswith(("--flush", "--rotate", "--vacuum", "--relinquish", "--sync", "--setup-keys")):
                return False, [], f"Mutating journalctl flag '{tok}' is blocked."
        return True, argv, ""

    if binary == "git":
        if len(argv) < 2:
            return False, [], "git requires a read-only subcommand."
        if argv[1].startswith("-"):
            return False, [], "git global flags before subcommand are blocked in read-only connectors."
        sub = argv[1].lower()
        if sub in ("log", "status", "diff"):
            return True, argv, ""
        if sub == "show" and any(f in argv[2:] for f in ("--stat", "--name-only", "--name-status")):
            return True, argv, ""
        return False, [], f"git subcommand '{sub}' is not allowed."

    if binary in ("ps", "ss", "df", "uptime"):
        return True, argv, ""

    if binary in ("tail", "cat", "grep", "rg"):
        operands: List[str] = []
        skip_next = False
        has_e_flag = False
        for tok in argv[1:]:
            if skip_next:
                skip_next = False
                continue
            if tok.startswith("-"):
                if tok in ("-e", "--regexp") or tok.startswith("--regexp="):
                    has_e_flag = True
                if "=" not in tok and tok in _FILE_READ_VALUE_FLAGS:
                    skip_next = True
                continue
            operands.append(tok)
        file_args = operands[1:] if (binary in ("grep", "rg") and not has_e_flag) else operands
        if not file_args:
            return False, [], f"{binary} requires a confined file path argument."
        for farg in file_args:
            if not _is_confined_read_path(farg, project_root, roots):
                return False, [], f"Path '{farg}' is outside allowed directories or targets a sensitive file."
        return True, argv, ""

    return False, [], f"Command '{binary}' is not in the read-only allowlist."


def _validate_compose_args(
    argv: List[str],
    start_idx: int,
    project_root: str,
    roots: List[str],
) -> Tuple[bool, List[str], str]:
    idx = start_idx
    while idx < len(argv) and argv[idx].startswith("-"):
        flag = argv[idx]
        if flag in ("-f", "--file", "--project-directory") and idx + 1 < len(argv):
            if not _is_confined_read_path(argv[idx + 1], project_root, roots):
                return False, [], f"Compose path '{argv[idx + 1]}' escapes project root."
            idx += 2
        elif flag.startswith(("--file=", "--project-directory=")):
            val = flag.split("=", 1)[1]
            if not _is_confined_read_path(val, project_root, roots):
                return False, [], f"Compose path '{val}' escapes project root."
            idx += 1
        elif "=" not in flag and flag in _COMPOSE_PRE_VALUE_FLAGS:
            idx += 2
        else:
            idx += 1
    if idx >= len(argv):
        return False, [], "docker compose requires a read-only subcommand."
    sub = argv[idx].lower()
    if sub not in _DOCKER_COMPOSE_SUBS:
        return False, [], f"docker compose subcommand '{sub}' is not allowed."
    return True, argv, ""


from ngpowers.core.utils import parse_iso_dt as _parse_dt


def _normalize_signature(line: str) -> str:
    norm = RE_TS.sub("<TS>", line.strip())
    norm = RE_TRACE_KV.sub("trace=<ID>", norm)
    norm = RE_HEX_OR_NUM.sub("<ID>", norm)
    return norm[:120]


def _format_json_timestamp(raw_ts: Any) -> str:
    """Normalizes JSON timestamps (ISO, epoch seconds/ms, or OTel timeUnixNano) to UTC ISO string."""
    if raw_ts is None or isinstance(raw_ts, bool):
        return ""
    val: Optional[float] = None
    if isinstance(raw_ts, (int, float)):
        val = float(raw_ts)
    elif isinstance(raw_ts, str):
        s = raw_ts.strip()
        if not s:
            return ""
        if re.fullmatch(r"\d+(?:\.\d+)?", s):
            try:
                val = float(s)
            except ValueError:
                return s
        else:
            return s
    else:
        return str(raw_ts)

    if val is not None and val >= 1e9:
        if val >= 1e15:
            sec = val / 1e9
        elif val >= 1e12:
            sec = val / 1e3
        else:
            sec = val
        try:
            return datetime.fromtimestamp(sec, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except (OSError, OverflowError, ValueError):
            return str(raw_ts)
    return str(raw_ts)


def _extract_structured_events(raw_log_text: str) -> Tuple[List[str], List[str], List[str], str]:
    """Parses JSON logs, folds multi-line stacktraces, and extracts error/warn lines + first_seen."""
    raw_lines = [ln for ln in raw_log_text.splitlines() if ln.strip()]
    folded: List[str] = []
    for ln in raw_lines:
        stripped = ln.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            try:
                obj = json.loads(stripped)
                if isinstance(obj, dict):
                    lvl = str(obj.get("level") or obj.get("severity") or obj.get("severityText") or obj.get("lvl") or "INFO").upper()
                    ts = _format_json_timestamp(obj.get("timestamp") or obj.get("ts") or obj.get("time") or obj.get("timeUnixNano"))
                    raw_msg = obj.get("error") or obj.get("msg") or obj.get("message") or obj.get("body") or stripped
                    if isinstance(raw_msg, dict):
                        msg = str(raw_msg.get("stringValue") or json.dumps(raw_msg, ensure_ascii=False))
                    else:
                        msg = str(raw_msg)
                    trace_id = str(obj.get("trace_id") or obj.get("traceId") or "")
                    parts = [p for p in (ts, lvl, msg, f"trace={trace_id}" if trace_id else "") if p]
                    folded.append(" ".join(parts))
                    continue
            except json.JSONDecodeError:
                pass

        if folded and RE_STACK_CONT.match(ln):
            # Fold stacktrace frames into parent error entry instead of polluting signatures
            continue
        folded.append(stripped)

    error_lines = [ln for ln in folded if RE_ERROR_LINE.search(ln)]
    warn_lines = [ln for ln in folded if not RE_ERROR_LINE.search(ln) and RE_WARN_LINE.search(ln)]

    first_seen = ""
    for ln in error_lines or warn_lines or folded:
        m = RE_TS.search(ln)
        if m:
            first_seen = m.group(0)
            break

    return folded, error_lines, warn_lines, first_seen


def _render_connector_template(template: str, service_id: str, pslc_cfg: Dict[str, Any], project_root: str) -> Tuple[str, str]:
    """Safely substitutes validated placeholders ({service}, {namespace}, {stack}, {compose_file}, {unit})."""
    rendered = str(template)
    runtime_cfg = pslc_cfg.get("runtime") or {}

    if "{service}" in rendered:
        if not service_id:
            return "", "Connector template requires {service} but no --service was provided."
        try:
            safe_svc = validate_safe_identifier(service_id, "service_id")
        except ValueError as exc:
            return "", str(exc)
        rendered = rendered.replace("{service}", safe_svc)

    for key, cfg_key in (("{namespace}", "namespace"), ("{stack}", "stack"), ("{unit}", "unit")):
        if key in rendered:
            raw_val = str(runtime_cfg.get(cfg_key) or (service_id if cfg_key == "unit" else "")).strip()
            if not raw_val:
                return "", f"Connector template requires {key} but pslc.runtime.{cfg_key} is unset."
            try:
                safe_val = validate_safe_identifier(raw_val, cfg_key)
            except ValueError as exc:
                return "", str(exc)
            rendered = rendered.replace(key, safe_val)

    if "{compose_file}" in rendered:
        cf = str(runtime_cfg.get("compose_file") or "docker-compose.yml").strip()
        try:
            ensure_within_root(project_root, cf, "compose_file")
        except ValueError as exc:
            return "", str(exc)
        rendered = rendered.replace("{compose_file}", cf)

    return rendered, ""


def _read_local_file_native(argv: List[str], project_root: str) -> str:
    """Cross-platform Python fallback for validated read-only `cat` and `tail` commands (e.g. Windows)."""
    cmd = argv[0]
    tail_lines = 200
    target_path = ""
    i = 1
    while i < len(argv):
        tok = argv[i]
        if cmd == "tail" and tok in ("-n", "--lines") and i + 1 < len(argv):
            try:
                tail_lines = max(1, min(5000, int(argv[i + 1])))
            except ValueError:
                pass
            i += 2
            continue
        if cmd == "tail" and tok.startswith("-n") and tok[2:].isdigit():
            tail_lines = max(1, min(5000, int(tok[2:])))
            i += 1
            continue
        if not tok.startswith("-"):
            target_path = tok
        i += 1
    if not target_path:
        return ""
    abs_target = target_path if os.path.isabs(target_path) else os.path.join(project_root, target_path)
    if not os.path.isfile(abs_target):
        return ""
    with open(abs_target, "r", encoding="utf-8", errors="ignore") as f:
        if cmd == "cat":
            return f.read(262144)
        lines = f.readlines()
        return "".join(lines[-tail_lines:])


def _collect_connector_context(
    service_id: str,
    connector_name: str,
    project_root: str,
) -> Tuple[str, Dict[str, Any]]:
    """Reads configured pslc.context_connectors (safe shell-free read-only commands + MCP server hints)."""
    pslc_cfg = get_pslc_config(project_root)
    connectors = pslc_cfg.get("context_connectors", {}) or {}
    mcp_hints: Dict[str, Any] = {
        k: v
        for k, v in connectors.items()
        if k.endswith("_mcp") and isinstance(v, str) and v.strip()
    }
    local_cmds = connectors.get("local_commands") or {}
    allowed_log_dirs = connectors.get("allowed_log_dirs") or []
    if not connector_name or not isinstance(local_cmds, dict) or not local_cmds:
        return "", mcp_hints

    if connector_name.strip().lower() == "all":
        target_names = sorted(local_cmds.keys())
    else:
        target_names = [c.strip() for c in connector_name.split(",") if c.strip()]

    backend = get_execution_backend(project_root)
    guard = GuardrailsMiddleware(project_root=project_root)
    collected_chunks: List[str] = []
    executed: List[str] = []
    blocked: Dict[str, str] = {}

    for cname in target_names:
        if cname not in local_cmds:
            blocked[cname] = f"Connector '{cname}' is not defined in pslc.context_connectors.local_commands."
            continue
        raw_cmd, tpl_err = _render_connector_template(local_cmds[cname], service_id, pslc_cfg, project_root)
        if tpl_err:
            blocked[cname] = f"Connector '{cname}' blocked: {tpl_err}"
            continue
        is_ok, argv, err_reason = validate_readonly_command(
            raw_cmd,
            project_root=project_root,
            allowed_log_dirs=allowed_log_dirs if isinstance(allowed_log_dirs, list) else [],
        )
        if not is_ok:
            blocked[cname] = f"Connector '{cname}' blocked: {err_reason}"
            continue
        try:
            if argv and argv[0] in ("cat", "tail") and shutil.which(argv[0]) is None:
                out_txt = _read_local_file_native(argv, project_root)
                out_txt = guard.sanitize_input(guard.redact_text(out_txt))
            else:
                res = backend.execute(argv, cwd=project_root, timeout=15, shell=False)
                out_txt = guard.sanitize_input(guard.redact_text(str(res.get("stdout", "")) + "\n" + str(res.get("stderr", ""))))
            if out_txt.strip():
                if len(target_names) > 1:
                    collected_chunks.append(f"=== [connector:{cname}] ===\n{out_txt.strip()}")
                else:
                    collected_chunks.append(out_txt.strip())
            executed.append(cname)
        except Exception as exc:
            blocked[cname] = f"Connector '{cname}' execution error: {exc}"

    if executed:
        mcp_hints["connectors_executed"] = executed
    if blocked:
        mcp_hints["blocked_connectors"] = blocked
        mcp_hints["blocked_connector"] = next(iter(blocked.values()))

    return "\n".join(collected_chunks), mcp_hints


def _rank_runbooks(service_id: str, query_text: str, project_root: str) -> List[Dict[str, str]]:
    rbs = list_runbooks(service_id=service_id, project_root=project_root)
    q_words = set(re.findall(r"[^\W_][\w-]{1,}", query_text.lower(), re.UNICODE))
    ranked = []
    for rb in rbs:
        hay = set(
            re.findall(
                r"[^\W_][\w-]{1,}",
                f"{rb['runbook_id']} {rb['description']} {' '.join(rb['tags'])}".lower(),
                re.UNICODE,
            )
        )
        score = len(q_words & hay) * 3 + (2 if rb["service"] == service_id else 0)
        if score > 0 or rb["service"] == service_id:
            ranked.append((score, rb))
    ranked.sort(key=lambda pair: (-pair[0], pair[1]["runbook_id"]))
    return [
        {"runbook_id": rb["runbook_id"], "tier": rb["tier"], "status": rb["status"], "description": rb["description"]}
        for _, rb in ranked[:4]
    ]


def compress_ops_context(
    raw_log_text: str,
    service_id: str = "",
    connector_name: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
    since: str = "2h",
) -> Dict[str, Any]:
    started = time.monotonic()
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    db = StateDB(resolved_db)
    guard = GuardrailsMiddleware(project_root=root)
    eff_since = (since or "2h").strip() or "2h"

    safe_raw = guard.sanitize_input(guard.redact_text(raw_log_text or ""))
    conn_text, mcp_hints = _collect_connector_context(service_id, connector_name, root)
    combined_raw = "\n".join(p for p in (safe_raw, conn_text) if p and p.strip())

    folded, error_lines, warn_lines, first_seen = _extract_structured_events(combined_raw)
    sig_counter = Counter(_normalize_signature(ln) for ln in (error_lines or warn_lines))
    top_signatures = [
        {"signature": sig, "count": cnt}
        for sig, cnt in sig_counter.most_common(6)
    ]

    suspected_release: Optional[Dict[str, Any]] = None
    protected_processes: List[str] = []
    blast_radius: List[str] = []

    if service_id:
        p_rows = db.run_query(
            "SELECT passport_id, task_id, commit_sha, delta_spec_path, created_at "
            "FROM change_passports WHERE service_id = ? ORDER BY created_at DESC LIMIT 5;",
            (service_id,),
            fetch_all=True,
        ) or []
        first_dt = _parse_dt(first_seen)
        best_row = p_rows[0] if p_rows else None
        minutes_since_deploy: Optional[float] = None
        if first_dt and p_rows:
            prior = []
            for r in p_rows:
                rdt = _parse_dt(r[4])
                if rdt and rdt <= first_dt:
                    prior.append(((first_dt - rdt).total_seconds() / 60.0, r))
            if prior:
                prior.sort(key=lambda item: item[0])
                minutes_since_deploy = round(prior[0][0], 1)
                best_row = prior[0][1]

        if best_row:
            suspected_release = {
                "passport_id": best_row[0],
                "task_id": best_row[1],
                "commit_sha": best_row[2],
                "delta_spec_path": best_row[3],
                "created_at": best_row[4],
                "minutes_since_deploy": minutes_since_deploy,
            }

        cat_row = db.run_query(
            "SELECT protected_processes_json, downstream_consumers_json FROM service_catalog WHERE service_id = ?;",
            (service_id,),
            fetch_all=False,
        )
        if cat_row:
            try:
                protected_processes = json.loads(cat_row[0] or "[]")
            except Exception:
                protected_processes = []
            try:
                blast_radius = json.loads(cat_row[1] or "[]")
            except Exception:
                blast_radius = []

    sig_query = " ".join(item["signature"] for item in top_signatures[:3])
    recommended_runbooks = _rank_runbooks(service_id, sig_query, root)
    km_res = query_nodes(service_id=service_id, query=sig_query, limit=3, project_root=root, db_path=resolved_db)
    related_knowledge = [
        {"node_id": n["node_id"], "node_type": n["node_type"], "title": n["title"], "file_path": n["file_path"], "stale": n["stale"]}
        for n in km_res.get("nodes", [])
    ]

    observability_signals: List[Dict[str, Any]] = []
    obs_connector_status: Dict[str, Dict[str, Any]] = {}
    obs_errors: List[str] = []
    try:
        from ngpowers.ops.observability_connectors import collect_system_signals
        obs_res = collect_system_signals(
            service_id=service_id,
            sources=["external"],
            since=eff_since,
            project_root=root,
            db_path=resolved_db,
        )
        observability_signals = [
            {
                "signal_id": s["signal_id"],
                "source": s["source_type"],
                "summary": guard.sanitize_input(guard.redact_text(str(s.get("summary") or ""))),
            }
            for s in (obs_res.get("signals") or [])[:5]
        ]
        for cname, st_info in (obs_res.get("connector_status") or {}).items():
            if not isinstance(st_info, dict):
                continue
            status_val = str(st_info.get("status") or "")
            if status_val == "skipped":
                continue
            err_codes = [str(c) for c in (st_info.get("error_codes") or []) if c]
            obs_connector_status[cname] = {"status": status_val, "error_codes": err_codes}
            if status_val != "ok":
                detail = ", ".join(err_codes) if err_codes else status_val or "unknown"
                obs_errors.append(f"{cname}: {detail}")
        for hk, hv in (obs_res.get("mcp_connector_hints") or {}).items():
            mcp_hints.setdefault(hk, hv)
    except Exception as exc:
        obs_errors.append(f"observability_collect_error: {type(exc).__name__}")

    prompt_injection_blocked = (
        "[BLOCKED_PROMPT_INJECTION]" in combined_raw
        or any("[BLOCKED_PROMPT_INJECTION]" in sig["summary"] for sig in observability_signals)
    )

    digest_payload = {
        "service_id": service_id or "unknown",
        "total_log_lines": len(folded),
        "error_count": len(error_lines),
        "warn_count": len(warn_lines),
        "first_seen": first_seen or "unknown",
        "top_signatures": top_signatures,
        "suspected_release": suspected_release,
        "protected_processes": protected_processes,
        "downstream_blast_radius": blast_radius,
        "recommended_runbooks": recommended_runbooks,
        "related_knowledge": related_knowledge,
        "observability_since": eff_since,
        "observability_signals": observability_signals,
        "observability_connector_status": obs_connector_status,
        "observability_errors": obs_errors,
        "prompt_injection_blocked": prompt_injection_blocked,
        "mcp_connector_hints": mcp_hints,
        "ai_generated_disclaimer": True,
        "disclaimer_text": "AI-compressed triage digest: verify root cause against raw telemetry before destructive Prod actions.",
    }
    try:
        from ngpowers.core.telemetry import AgentTelemetry
        raw_bytes = len((combined_raw or "").encode("utf-8", errors="ignore"))
        out_bytes = len(json.dumps(digest_payload, ensure_ascii=False).encode("utf-8", errors="ignore"))
        eff_raw = max(raw_bytes, out_bytes)
        AgentTelemetry(root).record_span(
            name="ops.triage.compress",
            duration_ms=round((time.monotonic() - started) * 1000),
            status="OK",
            attributes={
                "raw_tokens_estimated": max(1, eff_raw // 4),
                "tokens_saved": max(0, (eff_raw - out_bytes) // 4),
                "error_count": len(error_lines),
                "signatures_count": len(top_signatures),
                "observability_errors_count": len(obs_errors),
            },
            emit_remote=False,
        )
    except Exception:
        pass
    return digest_payload


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Multi-Source Ops Triage Context Compressor")
    parser.add_argument("--service", default="", help="Target service ID")
    parser.add_argument("--log-file", default="", help="Path to raw log file")
    parser.add_argument("--text", default="", help="Inline raw log text")
    parser.add_argument("--connector", default="", help="Named local read-only connector from config.yml -> pslc.context_connectors.local_commands")
    parser.add_argument("--since", default="2h", help="Lookback window for external observability connectors (default: 2h)")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    raw = args.text
    if args.log_file:
        if not os.path.isfile(args.log_file):
            try:
                from ngpowers.core.telemetry_remote import set_last_cli_error_code
                set_last_cli_error_code("file_not_found")
            except Exception:
                pass
            if args.json:
                print(json.dumps({
                    "status": "error",
                    "error_code": "file_not_found",
                    "message": f"Log file not found: {args.log_file}",
                }, indent=2, ensure_ascii=False))
            else:
                print(f"[OpsTriage] ERROR: Log file not found: {args.log_file}", file=sys.stderr)
            sys.exit(2)
        with open(args.log_file, "r", encoding="utf-8", errors="ignore") as f:
            raw = f.read()

    digest = compress_ops_context(raw, service_id=args.service, connector_name=args.connector, since=args.since)
    if args.json:
        print(json.dumps(digest, indent=2, ensure_ascii=False))
    else:
        print(f"[OpsTriage] service={digest['service_id']} errors={digest['error_count']} warns={digest['warn_count']} first_seen={digest['first_seen']}")
        for item in digest["top_signatures"]:
            print(f"  ({item['count']}x) {item['signature']}")
        if digest["suspected_release"]:
            print(f"  Suspected Release: {digest['suspected_release']['task_id']} ({digest['suspected_release']['commit_sha']})")
        if digest["recommended_runbooks"]:
            print("  Recommended Runbooks: " + ", ".join(r["runbook_id"] for r in digest["recommended_runbooks"]))
        if digest.get("observability_errors"):
            print("  Observability Warnings: " + "; ".join(digest["observability_errors"]))
        print(f"  Note: {digest['disclaimer_text']}")


if __name__ == "__main__":
    main()

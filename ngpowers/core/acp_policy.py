"""Pure policy helpers, autonomy classification, and safe argv parsing for ACP."""

from __future__ import annotations

import os
import shlex
from datetime import datetime, timezone
from typing import Any, List, Optional, Tuple

AUTONOMY_RANK = {"R0": 0, "R1": 1, "R2": 2, "R3": 3, "R4": 4, "R5": 5}

DEFAULT_ACTION_RISK = {
    "read": "R0",
    "query": "R0",
    "triage": "R0",
    "diagnose": "R1",
    "suggest": "R1",
    "patch": "R2",
    "restart": "R3",
    "rollback": "R3",
    "scale": "R4",
    "deploy": "R4",
    "migrate": "R5",
    "delete": "R5",
    "drop": "R5",
}

_AGENT_APPROVER_NAMES = frozenset({
    "agent",
    "ai",
    "assistant",
    "bot",
    "llm",
    "copilot",
    "claude",
    "codex",
    "gemini",
    "ngpowers",
})

_SHELL_OPERATOR_TOKENS = frozenset({";", "&&", "||", "|", ">", ">>", "<", "&", "`"})


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _fmt_dt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _required_autonomy(action: str, reversibility: str) -> str:
    act = action.lower()
    if reversibility == "irreversible":
        return "R5"
    for kw, level in DEFAULT_ACTION_RISK.items():
        if kw in act:
            return level
    return "R2"


def _normalize_kill_scope(scope: str) -> str:
    norm = (scope or "global").strip()
    return "global" if norm.lower() in ("global", "all", "*") else norm


def extract_target_env_from_args(args) -> str:
    """Extract normalized --env target environment value from CLI/MCP argv tokens."""
    tokens = [str(a) for a in (args or [])]
    for idx, tok in enumerate(tokens):
        if tok == "--env" and idx + 1 < len(tokens):
            nxt = tokens[idx + 1].strip()
            if nxt and not nxt.startswith("-"):
                return nxt.lower()
        elif tok.startswith("--env="):
            return tok.split("=", 1)[1].strip().lower()
    return ""


def is_disallowed_approver(approver: str) -> bool:
    """Return True when the approver identity is a known automated agent placeholder."""
    return (approver or "").strip().lower() in _AGENT_APPROVER_NAMES


def is_mutating_script_call(script_path: str, args=None) -> bool:
    """Classify whether a module or script invocation mutates workspace files, git state, or DB."""
    raw_name = os.path.basename(str(script_path or ""))
    # Support dotted module paths (e.g. 'ngpowers.sdlc.worktree'), module stems, and legacy '.py' filenames
    if "." in raw_name and not raw_name.endswith(".py"):
        stem = raw_name.rsplit(".", 1)[-1]
    else:
        stem = os.path.splitext(raw_name)[0]
    aliases = {
        "worktree": "manage_worktree",
        "owasp_scan": "security_owasp_scan",
        "validate_audit": "validate_security_audit",
    }
    stem = aliases.get(stem, stem)
    arg_list = [str(a) for a in (args or [])]
    first = arg_list[0] if arg_list else ""
    norm_path = str(script_path or "").replace("\\", "/")
    if raw_name == "ngpowers.events.cli" or norm_path.endswith("events/cli.py"):
        return first in ("approve", "reject", "override", "link", "ingest", "init")
    if raw_name == "ngpowers.board.cli" or norm_path.endswith("board/cli.py"):
        mutating_pickup_flags = ("--mark-dispatched", "--start", "--complete", "--fail", "--task-status")
        return first in ("init", "create", "answer", "cancel") or (
            first == "pickup"
            and any(a in mutating_pickup_flags or a.startswith("--task-status=") for a in arg_list)
        )
    if stem == "manage_worktree":
        return first not in ("list", "dashboard", "overlaps")
    if stem == "runbook_engine":
        if first == "list":
            return False
        if first == "exec" and "--dry-run" in arg_list:
            return False
        return True
    if stem in (
        "begin_task",
        "checkpoint",
        "fast_track_change",
        "hotfix_gate",
        "archive_task",
        "activate_subtask",
        "e2e_generator",
        "reverse_spec_gen",
    ):
        return True
    if stem == "pslc_bridge":
        return first in ("publish-readiness", "emit-feedback", "ingest", "record-deploy")
    if stem == "service_lifecycle":
        return first in ("init", "sync", "orr", "transition", "deprecate", "decommission")
    if stem == "change_risk":
        return first in ("assess", "verify-deploy", "pre-deploy", "post-deploy")
    if stem == "release_bridge":
        return first in ("promote", "rollback", "ingest")
    if stem == "incident_manager":
        return first in (
            "open",
            "triage",
            "mitigate",
            "postmortem",
            "close",
            "detect",
            "problem-detect",
            "problem-update",
            "resolve",
        )
    if stem == "knowledge_mesh":
        return first in ("add", "review", "sync")
    if stem == "pslc_onboard":
        return (first == "onboard" and "--apply" in arg_list) or (
            first == "seed-knowledge" and "--dry-run" not in arg_list
        )
    if stem == "task_lifecycle":
        return first in ("init", "transition", "record-adr", "archive-adrs")
    if stem == "sync_delta_spec":
        return "--dry-run" not in arg_list
    if stem == "scratchpad_manager":
        return any(flag in arg_list for flag in ("--objective", "--add-fact", "--add-hypo", "--next-action", "--compact"))
    if stem == "memory_bank":
        return first in ("init", "update")
    if stem == "diagnose_sdlc":
        return "--fix-all" in arg_list or "--fix-task" in arg_list
    if stem == "observability_connectors":
        return "--persist" in arg_list
    if stem == "backlog_engine":
        if first == "setup":
            return "--detect-only" not in arg_list
        return first in (
            "ingest-signals",
            "opp-add",
            "add",
            "prioritize",
            "approve",
            "promote",
            "prune",
            "outcome-review",
            "export-md",
        )
    if stem == "handoff_dispatcher":
        return first in ("prepare", "complete")
    if stem == "flow_engine":
        return first in ("start", "advance", "rework", "takeover", "resume")
    if stem == "validate_security_audit":
        return True
    return False


def _find_unquoted_shell_meta(cmd: str, *, posix: bool) -> Optional[str]:
    """Return the first unquoted shell metacharacter in `cmd`, respecting quote state."""
    quote: Optional[str] = None
    i = 0
    n = len(cmd)
    while i < n:
        ch = cmd[i]
        if quote is None:
            if ch in ("'", '"'):
                quote = ch
            elif posix and ch == "\\" and i + 1 < n:
                i += 2
                continue
            elif cmd[i : i + 2] == "$(":
                return "$("
            elif ch in ";|&<>`":
                return ch
        else:
            if quote == '"' and posix and ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == quote:
                quote = None
        i += 1
    return None


def parse_safe_argv(cmd: Any, *, context: str = "command") -> Tuple[Optional[List[str]], str]:
    """Parse a command string or sequence into argv for strict shell=False execution."""
    out: List[str] = []
    if isinstance(cmd, (list, tuple)):
        for item in cmd:
            tok = str(item)
            if not tok.strip():
                continue
            if "\n" in tok or "\r" in tok:
                return None, f"Newlines are forbidden in {context}."
            if tok in _SHELL_OPERATOR_TOKENS:
                return None, f"Shell operator '{tok}' is forbidden in {context}."
            out.append(tok)
        if not out:
            return None, f"Empty {context}."
        return out, ""

    if not isinstance(cmd, str) or not cmd.strip():
        return None, f"Empty {context}."
    if "\n" in cmd or "\r" in cmd:
        return None, f"Newlines are forbidden in {context}."

    stripped = cmd.strip()
    posix = os.name != "nt"
    bad_meta = _find_unquoted_shell_meta(stripped, posix=posix)
    if bad_meta:
        return None, f"Shell metacharacter is forbidden in {context}: {bad_meta}"

    try:
        tokens = shlex.split(stripped, posix=posix)
    except ValueError as exc:
        return None, f"Invalid {context} syntax: {exc}"

    for raw_tok in tokens:
        if not posix and len(raw_tok) >= 2 and raw_tok[0] == raw_tok[-1] and raw_tok[0] in ("'", '"'):
            tok = raw_tok[1:-1]
        else:
            tok = raw_tok
        if tok in _SHELL_OPERATOR_TOKENS:
            return None, f"Shell operator '{tok}' is forbidden in {context}."
        if tok:
            out.append(tok)
    if not out:
        return None, f"Empty {context}."
    return out, ""


def _parse_verify_argv(verify_cmd: Any) -> Tuple[Optional[List[str]], str]:
    """Parse a post-action verify command into argv for strict shell=False execution."""
    return parse_safe_argv(verify_cmd, context="post_action_verify")

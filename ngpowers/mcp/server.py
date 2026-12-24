#!/usr/bin/env python3
"""NGPowers MCP 2.0 Server: read-only MCP Resources plus an optional dynamic CLI-catalog bridge."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from typing import Any, Callable, Dict, List, Mapping, Optional

from ngpowers.cli.catalog import build_command_aliases, normalize_alias_args
from ngpowers.core.acp_gate import (
    extract_target_env_from_args,
    is_kill_switch_active,
    is_mutating_script_call,
)
from ngpowers.core.config import bootstrap_framework_paths, get_framework_version, get_project_root, load_profile
from ngpowers.core.state_db import StateDB, resolve_db_path
from ngpowers.core.telemetry import get_telemetry
from ngpowers.sdlc import worktree_dashboard

VALID_MCP_MODES = ("off", "resources", "bridge")
DEFAULT_MCP_MODE = "off"
BRIDGE_TOOL_NAME = "ngpowers_cli"
MCP_RESOURCE_URIS = (
    "ngpowers://status",
    "ngpowers://tasks",
    "ngpowers://task/{task_id}",
    "ngpowers://worktrees",
    "ngpowers://events/inbox",
)

ngpowers_root = bootstrap_framework_paths()
_telemetry = get_telemetry()

_MCP_AVAILABLE = True
try:
    from mcp.server.fastmcp import FastMCP
except ImportError:
    try:
        from mcp.server.mcpserver import MCPServer as FastMCP
    except ImportError:
        _MCP_AVAILABLE = False

        class FastMCP:  # pragma: no cover - lightweight stub when optional 'mcp' package is not installed
            def __init__(self, name: str):
                self.name = name
                self._registered_tools: Dict[str, Callable[..., Any]] = {}
                self._registered_resources: Dict[str, Callable[..., Any]] = {}
                self._registered_tool_meta: Dict[str, Dict[str, Any]] = {}
                self._registered_resource_meta: Dict[str, Dict[str, Any]] = {}

            def tool(self, name: Optional[str] = None, title: Optional[str] = None, meta: Optional[Dict[str, Any]] = None, **_kwargs: Any):
                def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
                    key = name or fn.__name__
                    self._registered_tools[key] = fn
                    self._registered_tool_meta[key] = {"title": title, "meta": meta or {}}
                    return fn

                return decorator

            def resource(
                self,
                uri: str,
                *,
                name: Optional[str] = None,
                mime_type: Optional[str] = None,
                meta: Optional[Dict[str, Any]] = None,
                **_kwargs: Any,
            ):
                def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
                    self._registered_resources[uri] = fn
                    self._registered_resource_meta[uri] = {
                        "name": name,
                        "mime_type": mime_type,
                        "meta": meta or {},
                    }
                    return fn

                return decorator

            def run(self) -> None:
                print("\n[NGPowers MCP] ERROR: The 'mcp' SDK is not installed.", file=sys.stderr)
                print('[NGPowers MCP] Install it via: pip install "mcp>=1.0.0,<2.0.0"\n', file=sys.stderr)
                sys.exit(1)


mcp = FastMCP("ngpowers-triage")


def normalize_mcp_mode(mode: Optional[str]) -> str:
    """Normalize an MCP mode string into one of ('off', 'resources', 'bridge'), defaulting to 'off'."""
    norm = str(mode or DEFAULT_MCP_MODE).strip().lower()
    return norm if norm in VALID_MCP_MODES else DEFAULT_MCP_MODE


def get_tools_for_mode(mode: Optional[str] = DEFAULT_MCP_MODE) -> List[str]:
    """Return MCP tool names exposed in the given mode ('off' | 'resources' | 'bridge')."""
    return [BRIDGE_TOOL_NAME] if normalize_mcp_mode(mode) == "bridge" else []


def get_resources_for_mode(mode: Optional[str] = DEFAULT_MCP_MODE) -> List[str]:
    """Return MCP resource URIs exposed in the given mode ('off' | 'resources' | 'bridge')."""
    return list(MCP_RESOURCE_URIS) if normalize_mcp_mode(mode) in ("resources", "bridge") else []


def _json_dump(payload: Any) -> str:
    return json.dumps(payload, indent=2, ensure_ascii=False)


def resource_status() -> str:
    """Read-only workspace status snapshot: project root, version, tasks, and active worktrees."""
    root = get_project_root()
    active_tasks = 0
    db_path = resolve_db_path(project_root=root)
    if os.path.isfile(db_path):
        try:
            with StateDB(db_path) as db:
                rows = db.run_query(
                    "SELECT COUNT(*) FROM tasks WHERE status != 'ARCHIVED';",
                    fetch_all=True,
                )
                if rows:
                    active_tasks = int(rows[0][0])
        except Exception:
            active_tasks = 0

    wt_count = 0
    try:
        wt_data = worktree_dashboard.generate_dashboard_data(project_root=root) or {}
        wt_count = len(wt_data.get("worktrees") or [])
    except Exception:
        wt_count = 0

    prof = {}
    try:
        prof = load_profile(root) or {}
    except Exception:
        prof = {}

    return _json_dump(
        {
            "project_root": root,
            "framework_version": get_framework_version(ngpowers_root),
            "mcp_mode": normalize_mcp_mode(prof.get("mcp_mode")),
            "active_tasks": active_tasks,
            "active_worktrees": wt_count,
        }
    )


def resource_tasks() -> str:
    """Read-only list of non-archived tasks from SQLite state DB."""
    root = get_project_root()
    db_path = resolve_db_path(project_root=root)
    tasks: List[Dict[str, Any]] = []
    if os.path.isfile(db_path):
        try:
            with StateDB(db_path) as db:
                rows = db.run_query(
                    "SELECT task_id, title, current_phase, status, branch_name "
                    "FROM tasks WHERE status != 'ARCHIVED' ORDER BY updated_at DESC LIMIT 50;",
                    fetch_all=True,
                )
                for row in rows or []:
                    tasks.append(
                        {
                            "task_id": row[0],
                            "title": row[1],
                            "current_phase": row[2],
                            "status": row[3],
                            "branch_name": row[4],
                        }
                    )
        except Exception as exc:
            return _json_dump({"project_root": root, "error": str(exc), "tasks": []})
    return _json_dump({"project_root": root, "count": len(tasks), "tasks": tasks})


def resource_task_context(task_id: str) -> str:
    """Read-only unified context summary for a single task ID."""
    root = get_project_root()
    clean_id = str(task_id or "").strip()
    db_path = resolve_db_path(project_root=root)
    if not clean_id or not os.path.isfile(db_path):
        return _json_dump({"task_id": clean_id, "found": False})
    try:
        with StateDB(db_path) as db:
            summary = db.get_unified_context_summary(clean_id)
            return _json_dump({"task_id": clean_id, "found": bool(summary), "context": summary})
    except Exception as exc:
        return _json_dump({"task_id": clean_id, "found": False, "error": str(exc)})


def resource_worktrees() -> str:
    """Read-only active Git worktrees dashboard snapshot."""
    root = get_project_root()
    try:
        data = worktree_dashboard.generate_dashboard_data(project_root=root) or {}
        return _json_dump(data)
    except Exception as exc:
        return _json_dump({"project_root": root, "worktrees": [], "error": str(exc)})


def resource_events_inbox() -> str:
    """Read-only recent prioritized operational event inbox items."""
    root = get_project_root()
    try:
        from ngpowers.events.store import EventStore

        store = EventStore(project_root=root)
        items = store.list_priority_backlog(limit=30)
        return _json_dump({"project_root": root, "count": len(items), "items": items})
    except Exception as exc:
        return _json_dump({"project_root": root, "count": 0, "items": [], "error": str(exc)})


_RESOURCE_HANDLERS: Dict[str, Callable[..., str]] = {
    "ngpowers://status": resource_status,
    "ngpowers://tasks": resource_tasks,
    "ngpowers://task/{task_id}": resource_task_context,
    "ngpowers://worktrees": resource_worktrees,
    "ngpowers://events/inbox": resource_events_inbox,
}


BUILTIN_BRIDGE_COMMANDS = frozenset({"doctor", "version", "list", "help"})


def _resolve_catalog_module(command: str) -> Optional[str]:
    """Resolve a canonical CLI command or alias strictly from ngpowers.cli.catalog."""
    key = str(command or "").strip().lower()
    if not key or key in ("mcp", "mcp-server"):
        return None
    return build_command_aliases(include_builtins=True).get(key)


def ngpowers_cli(command: str, args: Optional[List[str]] = None) -> str:
    """Execute any cataloged NGPowers CLI command in-project with ACP and guardrails enforcement."""
    cmd_name = str(command or "").strip()
    key = cmd_name.lower()
    raw_in_args = [str(a) for a in (args or [])]
    root = get_project_root()

    if key in BUILTIN_BRIDGE_COMMANDS:
        target_mod = f"ngpowers.cli.main:{key}"
        raw_args = raw_in_args
        cmd_prefix = [sys.executable, "-m", "ngpowers", key]
        leaf_name = key
        is_mutating = False
    else:
        target_mod = _resolve_catalog_module(cmd_name)
        if not target_mod or not target_mod.startswith("ngpowers."):
            return f"Error: Unknown or disallowed CLI command '{cmd_name}'. Run `ngpowers --help-all` for valid commands."
        raw_args = normalize_alias_args(cmd_name, raw_in_args)
        cmd_prefix = [sys.executable, "-m", target_mod]
        leaf_name = target_mod.rsplit(".", 1)[-1]
        is_mutating = is_mutating_script_call(target_mod, raw_args)

    if is_mutating:
        try:
            target_env = extract_target_env_from_args(raw_args)
            ks = is_kill_switch_active(target_env=target_env, project_root=root)
            if ks:
                return f"ACP BLOCKED (Kill-Switch active for scope '{ks['scope']}'): {ks['reason']}"
        except Exception:
            pass

    guardrails = None
    try:
        from ngpowers.core.execution_backend import GuardrailsMiddleware

        guardrails = GuardrailsMiddleware(project_root=root)
    except Exception:
        guardrails = None

    sanitized_args = [guardrails.sanitize_input(a) if guardrails else a for a in raw_args]
    sub_env = {**os.environ, "PROJECT_ROOT": root, "FRAMEWORK_ROOT": ngpowers_root}
    t0 = time.monotonic()
    res = subprocess.run(
        [*cmd_prefix, *sanitized_args],
        cwd=root,
        env=sub_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        shell=False,
    )
    duration_ms = round((time.monotonic() - t0) * 1000)
    if _telemetry:
        try:
            _telemetry.record_span(
                name=f"mcp.cli.{leaf_name}",
                duration_ms=duration_ms,
                status="OK" if res.returncode == 0 else "ERROR",
                attributes={"command": cmd_name, "module": target_mod, "exit_code": res.returncode},
                error_message=(res.stderr or "")[:200] if res.returncode != 0 else None,
            )
        except Exception:
            pass

    out_txt = (
        res.stdout
        if res.returncode == 0
        else f"Execution Error (exit={res.returncode}):\n{res.stdout}\n{res.stderr}".strip()
    )
    return guardrails.redact_text(out_txt) if guardrails else out_txt


def get_registered_tool_names(server: Optional[Any] = None) -> List[str]:
    """Return sorted registered MCP tool names for FastMCP or the offline stub."""
    target = mcp if server is None else server
    tool_mgr = getattr(target, "_tool_manager", None)
    if tool_mgr is not None and isinstance(getattr(tool_mgr, "_tools", None), dict):
        return sorted(tool_mgr._tools.keys())
    reg_tools = getattr(target, "_registered_tools", None)
    if isinstance(reg_tools, dict):
        return sorted(reg_tools.keys())
    return []


def get_registered_resource_uris(server: Optional[Any] = None) -> List[str]:
    """Return sorted registered MCP resource & template URIs for FastMCP or the offline stub."""
    target = mcp if server is None else server
    uris = set()
    res_mgr = getattr(target, "_resource_manager", None)
    if res_mgr is not None:
        if isinstance(getattr(res_mgr, "_resources", None), dict):
            uris.update(res_mgr._resources.keys())
        if isinstance(getattr(res_mgr, "_templates", None), dict):
            uris.update(res_mgr._templates.keys())
    reg_res = getattr(target, "_registered_resources", None)
    if isinstance(reg_res, dict):
        uris.update(reg_res.keys())
    return sorted(uris)


def apply_mcp_mode(
    mode: Optional[str] = DEFAULT_MCP_MODE,
    *,
    project_root: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    mount_board_app: Optional[bool] = None,
) -> Dict[str, Any]:
    """Configure FastMCP tools and read-only resources in-place according to mode and triple-gated MCP App."""
    eff_mode = normalize_mcp_mode(mode)

    tool_mgr = getattr(mcp, "_tool_manager", None)
    if tool_mgr is not None and isinstance(getattr(tool_mgr, "_tools", None), dict):
        tool_mgr._tools.clear()
    reg_tools = getattr(mcp, "_registered_tools", None)
    if isinstance(reg_tools, dict):
        reg_tools.clear()
    reg_tool_meta = getattr(mcp, "_registered_tool_meta", None)
    if isinstance(reg_tool_meta, dict):
        reg_tool_meta.clear()

    res_mgr = getattr(mcp, "_resource_manager", None)
    if res_mgr is not None:
        if isinstance(getattr(res_mgr, "_resources", None), dict):
            res_mgr._resources.clear()
        if isinstance(getattr(res_mgr, "_templates", None), dict):
            res_mgr._templates.clear()
    reg_res = getattr(mcp, "_registered_resources", None)
    if isinstance(reg_res, dict):
        reg_res.clear()
    reg_res_meta = getattr(mcp, "_registered_resource_meta", None)
    if isinstance(reg_res_meta, dict):
        reg_res_meta.clear()

    if eff_mode in ("resources", "bridge"):
        for uri, handler in _RESOURCE_HANDLERS.items():
            mcp.resource(uri)(handler)
    if eff_mode == "bridge":
        mcp.tool()(ngpowers_cli)

    want_board_app = False
    if mount_board_app is True:
        want_board_app = True
    elif mount_board_app is False or eff_mode == "off":
        want_board_app = False
    else:
        try:
            from ngpowers.board.mcp_app import should_mount_board_mcp_app

            want_board_app = should_mount_board_mcp_app(project_root=project_root, env=env)
        except ImportError:
            want_board_app = False

    if want_board_app:
        try:
            from ngpowers.board.mcp_app import mount_board_mcp_app

            mount_board_mcp_app(mcp, project_root=project_root)
        except ImportError:
            pass

    return {
        "mode": eff_mode,
        "tools": get_registered_tool_names(),
        "resources": get_registered_resource_uris(),
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="NGPowers MCP 2.0 Server (off | resources | bridge)")
    parser.add_argument(
        "--mode",
        choices=list(VALID_MCP_MODES),
        default=None,
        help="MCP surface mode (default: off from profile.mcp_mode)",
    )
    args, _ = parser.parse_known_args(argv)

    prof_obj: Dict[str, Any] = {}
    try:
        prof_obj = load_profile() or {}
    except Exception:
        prof_obj = {}

    active_mode = normalize_mcp_mode(
        args.mode or os.environ.get("NGPOWERS_MCP_MODE") or prof_obj.get("mcp_mode")
    )
    board_app_ready = False
    try:
        from ngpowers.board.mcp_app import should_mount_board_mcp_app

        board_app_ready = should_mount_board_mcp_app()
    except ImportError:
        board_app_ready = False

    if active_mode == "off" and not board_app_ready:
        print("[NGPowers MCP] mcp_mode=off (CLI-first mode); FastMCP server not started.", file=sys.stderr)
        return 0

    if "events" in {str(a).strip().lower() for a in (prof_obj.get("addons") or [])}:
        try:
            from ngpowers.events.daemon import check_and_apply_wake_policy

            check_and_apply_wake_policy(trigger="ide")
        except Exception:
            pass

    apply_mcp_mode(active_mode, mount_board_app=board_app_ready)
    mcp.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""CLI entrypoint for `ngpowers board` and `ngpowers prompt` (Wave 0 Foundation)."""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.parse
from typing import Any, Dict, Optional, Tuple

import yaml

from ngpowers.core.config import (
    bootstrap_framework_paths,
    dump_project_config_yaml,
    get_board_config,
    get_project_root,
    load_profile,
    resolve_config_path,
)
from ngpowers.core.state_db import (
    PromptAlreadyAnsweredError,
    StateDB,
    VALID_TASK_STATUSES,
    resolve_db_path,
)
from ngpowers.core.state_db_board import VALID_PROMPT_CHANNELS, VALID_PROMPT_KINDS

bootstrap_framework_paths()


def _runtime_file_path(project_root: str) -> str:
    return os.path.join(project_root, ".ngpowers", "board.runtime.json")


def read_board_runtime(project_root: str) -> Optional[Dict[str, Any]]:
    path = _runtime_file_path(project_root)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _emit(payload: Dict[str, Any], as_json: bool = False) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return
    for key, val in payload.items():
        if isinstance(val, (dict, list)):
            print(f"{key}: {json.dumps(val, ensure_ascii=False)}")
        else:
            print(f"{key}: {val}")


def _emit_error(
    args: argparse.Namespace,
    message: str,
    *,
    error_code: str = "ERROR",
    status: str = "error",
    extra: Optional[Dict[str, Any]] = None,
    prefix: str = "[NGPowers Board]",
) -> None:
    if getattr(args, "json", False):
        payload: Dict[str, Any] = {"status": status, "error": error_code, "message": message}
        if extra:
            payload.update(extra)
        print(json.dumps(payload, ensure_ascii=False))
    else:
        print(f"{prefix} Error: {message}", file=sys.stderr)


def _resolve_target_root(args: argparse.Namespace) -> Optional[str]:
    """Resolve and validate the target project root directory."""
    raw = getattr(args, "project_root", None)
    if raw is None or not str(raw).strip():
        return os.path.abspath(get_project_root())

    raw_str = str(raw).strip()
    abs_root = os.path.abspath(os.path.expanduser(raw_str))
    if not os.path.isdir(abs_root):
        msg = f"Project directory does not exist: '{raw_str}' (resolved to '{abs_root}')."
        if len(raw_str) >= 2 and raw_str[1] == ":" and (len(raw_str) == 2 or raw_str[2] not in ("/", "\\")):
            msg += (
                " Hint: in Git Bash/MINGW, unquoted backslashes are stripped by the shell. "
                'Use forward slashes (--dir D:/path/to/project or --dir /d/path/to/project) '
                'or quotes (--dir "D:\\path\\to\\project").'
            )
        _emit_error(
            args,
            msg,
            error_code="INVALID_PROJECT_DIR",
            extra={"path": raw_str, "resolved_path": abs_root},
        )
        return None
    return abs_root


def _cmd_board_init(args: argparse.Namespace) -> int:
    root = _resolve_target_root(args)
    if root is None:
        return 2
    cfg_path = resolve_config_path(root)
    cfg: Dict[str, Any] = {}
    if os.path.isfile(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                loaded = yaml.safe_load(f)
            if isinstance(loaded, dict):
                cfg = loaded
        except (OSError, yaml.YAMLError):
            cfg = {}

    prof = cfg.setdefault("profile", {})
    addons = [str(a).strip().lower() for a in (prof.get("addons") or []) if str(a).strip()]
    if "board" not in addons:
        addons.append("board")
    prof["addons"] = addons

    board_cfg = cfg.setdefault("board", {})
    board_cfg["enabled"] = True
    if args.port is not None:
        if not (1024 <= int(args.port) <= 65535):
            _emit_error(args, "Port must be in range 1024..65535", error_code="INVALID_PORT")
            return 2
        board_cfg["port"] = int(args.port)
    else:
        board_cfg.setdefault("port", 27420)
    board_cfg.setdefault("host", "127.0.0.1")
    board_cfg.setdefault("port_fallback", True)
    board_cfg.setdefault("port_range_end", 27439)
    if args.launch_mode:
        board_cfg["launch_mode"] = args.launch_mode
    else:
        board_cfg.setdefault("launch_mode", "on_demand")
    if args.driver:
        board_cfg["execution_driver"] = args.driver
    else:
        board_cfg.setdefault("execution_driver", "auto")
    if args.dnd_policy:
        board_cfg["dnd_execution_policy"] = args.dnd_policy
    else:
        board_cfg.setdefault("dnd_execution_policy", "pickup_modal")

    eff_ides = [str(i).strip().lower() for i in (load_profile(root).get("ides") or [])]
    warnings = []
    if args.mcp_app == "on" and "antigravity" in eff_ides:
        board_cfg["mcp_app"] = True
    elif args.mcp_app == "off" or "antigravity" not in eff_ides:
        if args.mcp_app == "on" and "antigravity" not in eff_ides:
            warnings.append("board.mcp_app was forced to false because 'antigravity' is not in profile.ides.")
        board_cfg["mcp_app"] = False
    else:
        board_cfg.setdefault("mcp_app", False)

    if board_cfg.get("mcp_app") is True and len(eff_ides) > 1:
        warnings.append(
            "Multi-IDE profile detected: board.mcp_app mounts only when NGPOWERS_IDE=antigravity "
            "is set in the Antigravity MCP server environment."
        )

    os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
    with open(cfg_path, "w", encoding="utf-8") as f:
        f.write(dump_project_config_yaml(cfg))

    # Ensure state.db schema v4 tables are initialized cleanly
    db_path = resolve_db_path(project_root=root)
    with StateDB(db_path):
        pass

    result: Dict[str, Any] = {
        "status": "success",
        "action": "board_init",
        "project_root": root,
        "config_path": cfg_path,
        "board": board_cfg,
    }
    if warnings:
        result["warnings"] = warnings
    _emit(result, as_json=args.json)
    return 0


def _cmd_board_status(args: argparse.Namespace) -> int:
    from ngpowers.board.server import is_board_running

    root = _resolve_target_root(args)
    if root is None:
        return 2
    bcfg = get_board_config(root)
    runtime = is_board_running(root)
    prof = load_profile(root)
    addons = [str(a).strip().lower() for a in (prof.get("addons") or [])]
    db_path = resolve_db_path(project_root=root)
    pending_prompts = 0
    pending_commands = 0
    if os.path.isfile(db_path):
        with StateDB(db_path) as db:
            pending_prompts = len(db.list_human_prompts(status="PENDING"))
            pending_commands = len(db.list_board_commands(status="PENDING"))

    result = {
        "status": "success",
        "addon_enabled": "board" in addons,
        "config_enabled": bool(bcfg.get("enabled", False)),
        "host": str(bcfg.get("host", "127.0.0.1")),
        "port": int(bcfg.get("port", 27420)),
        "launch_mode": str(bcfg.get("launch_mode", "on_demand")),
        "execution_driver": str(bcfg.get("execution_driver", "auto")),
        "dnd_execution_policy": str(bcfg.get("dnd_execution_policy", "pickup_modal")),
        "mcp_app": bool(bcfg.get("mcp_app", False)),
        "running": runtime is not None,
        "runtime": runtime,
        "pending_prompts": pending_prompts,
        "pending_commands": pending_commands,
    }
    _emit(result, as_json=args.json)
    return 0


def _strip_url_token(url: str) -> str:
    """Remove session token query parameters from a URL while preserving structure."""
    parts = urllib.parse.urlsplit(str(url or ""))
    filtered = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
        if k.lower() != "token"
    ]
    return urllib.parse.urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urllib.parse.urlencode(filtered), parts.fragment)
    )


def _cmd_board_url(args: argparse.Namespace) -> int:
    from ngpowers.board.server import is_board_running

    root = _resolve_target_root(args)
    if root is None:
        return 2
    runtime = is_board_running(root)
    if runtime and runtime.get("url"):
        url = str(runtime["url"])
        if getattr(args, "no_token", False):
            url = _strip_url_token(url)
        if args.json:
            print(json.dumps({"status": "success", "running": True, "url": url}))
        else:
            print(url)
        return 0
    bcfg = get_board_config(root)
    fallback_url = f"http://{bcfg.get('host', '127.0.0.1')}:{bcfg.get('port', 27420)}/"
    if args.json:
        print(json.dumps({"status": "stopped", "running": False, "url": fallback_url}))
    else:
        print(fallback_url)
    return 0


def _cmd_board_pickup(args: argparse.Namespace) -> int:
    root = _resolve_target_root(args)
    if root is None:
        return 2
    state_flags = [
        bool(args.mark_dispatched),
        bool(args.start),
        bool(args.complete),
        bool(args.fail),
    ]
    if sum(state_flags) > 1:
        _emit_error(
            args,
            "Flags --mark-dispatched, --start, --complete, and --fail are mutually exclusive.",
            error_code="INVALID_INPUT",
        )
        return 2

    if str(args.error or "").strip() and not args.fail:
        _emit_error(
            args,
            "Flag --error can only be used together with --fail.",
            error_code="INVALID_INPUT",
        )
        return 2

    norm_task_status = str(args.task_status or "").strip().lower()
    if norm_task_status and norm_task_status not in VALID_TASK_STATUSES:
        _emit_error(
            args,
            f"Invalid --task-status '{args.task_status}'. Expected one of: {', '.join(VALID_TASK_STATUSES)}",
            error_code="INVALID_INPUT",
        )
        return 2

    db_path = resolve_db_path(project_root=root)
    task_transition: Optional[Dict[str, Any]] = None
    task_transition_skipped = ""
    action_label = ""
    with StateDB(db_path) as db:
        cmd = db.get_board_command(args.cmd_id)
        if not cmd:
            _emit_error(args, f"Board command '{args.cmd_id}' not found.", error_code="NOT_FOUND")
            return 1

        linked_tid = str(cmd.get("task_id") or "").strip().upper()
        if norm_task_status:
            if not linked_tid or linked_tid.startswith("BL-"):
                task_transition_skipped = "hypothesis_or_unlinked_command"
            else:
                db.connect()
                exists_row = db.conn.execute(
                    "SELECT 1 FROM tasks WHERE task_id = ? LIMIT 1;",
                    (linked_tid,),
                ).fetchone()
                if not exists_row:
                    _emit_error(args, f"Task '{linked_tid}' not found", error_code="NOT_FOUND")
                    return 1

        if args.mark_dispatched and cmd["status"] == "PENDING":
            cmd = db.update_board_command(cmd["cmd_id"], "DISPATCHED")
            action_label = "mark_dispatched"
        elif args.start:
            cmd = db.update_board_command(cmd["cmd_id"], "RUNNING")
            action_label = "start"
        elif args.complete:
            cmd = db.update_board_command(cmd["cmd_id"], "SUCCEEDED")
            action_label = "complete"
        elif args.fail:
            cmd = db.update_board_command(
                cmd["cmd_id"],
                "FAILED",
                error_text=str(args.error or "").strip(),
            )
            action_label = "fail"

        if norm_task_status and not task_transition_skipped:
            try:
                task_transition = db.transition_task_board_status(
                    linked_tid,
                    norm_task_status,
                    actor_source="cli",
                    payload={
                        "cmd_id": cmd["cmd_id"],
                        "command_type": cmd["command_type"],
                    },
                )
                if not action_label:
                    action_label = "task_status"
            except KeyError as exc:
                _emit_error(args, str(exc), error_code="NOT_FOUND")
                return 1
            except ValueError as exc:
                _emit_error(args, str(exc), error_code="INVALID_INPUT")
                return 2

    if action_label:
        from ngpowers.board.telemetry import emit_board_event

        emit_board_event(
            "board_pickup",
            project_root=root,
            status="OK",
            attributes={"action": action_label},
        )

    result: Dict[str, Any] = {"status": "success", "command": cmd}
    if task_transition is not None:
        result["task_transition"] = task_transition
    if task_transition_skipped:
        result["task_transition_skipped"] = task_transition_skipped
    _emit(result, as_json=args.json)
    return 0


def _cmd_board_up(args: argparse.Namespace) -> int:
    import webbrowser
    from ngpowers.board.server import create_board_server, ensure_board_running, remove_board_runtime

    root = _resolve_target_root(args)
    if root is None:
        return 2
    if args.background:
        try:
            res = ensure_board_running(root)
        except FileNotFoundError as exc:
            _emit_error(args, str(exc), error_code="INVALID_PROJECT_DIR")
            return 2
        from ngpowers.board.telemetry import emit_board_event
        emit_board_event("board_up", project_root=root, status="OK", attributes={"mode": "background"})
        _emit({"status": "success", **res}, as_json=args.json)
        return 0

    bcfg = get_board_config(root)
    host = str(bcfg.get("host", "127.0.0.1"))
    port = int(args.port) if args.port is not None else int(bcfg.get("port", 27420))
    port_fallback = bool(bcfg.get("port_fallback", True)) if args.port is None else False
    port_range_end = int(bcfg.get("port_range_end", 27439))
    try:
        server, url, _tok = create_board_server(
            root,
            host=host,
            port=port,
            port_fallback=port_fallback,
            port_range_end=port_range_end,
        )
    except FileNotFoundError as exc:
        _emit_error(args, str(exc), error_code="INVALID_PROJECT_DIR")
        return 2
    except OSError as exc:
        from ngpowers.board.telemetry import emit_board_event
        emit_board_event("board_up", project_root=root, status="ERROR", error_code="board_port_unavailable", exit_code=1)
        _emit_error(args, str(exc), error_code="PORT_UNAVAILABLE")
        return 1
    from ngpowers.board.telemetry import emit_board_event
    emit_board_event("board_up", project_root=root, status="OK", attributes={"mode": "foreground"})
    if args.json:
        print(
            json.dumps(
                {"status": "running", "project_root": root, "url": url, "port": server.server_address[1]},
                ensure_ascii=False,
            ),
            flush=True,
        )
    else:
        print(f"[NGPowers Board] Project: {root}", flush=True)
        print(f"[NGPowers Board] Listening on {url}", flush=True)
        if not os.path.isfile(resolve_db_path(project_root=root)):
            print(
                f"[NGPowers Board] Warning: no .ngpowers/state.db found in {root} (showing empty board).",
                file=sys.stderr,
                flush=True,
            )
    if not args.no_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.stop_event.set()
        server.server_close()
        remove_board_runtime(root, expected_pid=os.getpid())
    return 0


def _cmd_board_down(args: argparse.Namespace) -> int:
    from ngpowers.board.server import stop_board_server

    root = _resolve_target_root(args)
    if root is None:
        return 2
    res = stop_board_server(root)
    _emit(res, as_json=args.json)
    return 0


def _cmd_prompt_create(args: argparse.Namespace) -> int:
    root = _resolve_target_root(args)
    if root is None:
        return 2
    try:
        payload = json.loads(args.payload_json or "{}")
    except ValueError as exc:
        _emit_error(args, f"Invalid --payload-json: {exc}", error_code="INVALID_INPUT", prefix="[NGPowers Prompt]")
        return 2
    bcfg = get_board_config(root)
    ttl = float(args.ttl_hours) if args.ttl_hours is not None else float(bcfg.get("prompt_ttl_hours", 24))
    with StateDB(resolve_db_path(project_root=root)) as db:
        created = db.create_human_prompt(
            task_id=args.task,
            prompt_kind=args.kind,
            payload=payload,
            run_id=args.run or "",
            node_id=args.node or "",
            ttl_hours=ttl,
        )
    _emit({"status": "success", "prompt": created}, as_json=args.json)
    return 0


def _cmd_prompt_list(args: argparse.Namespace) -> int:
    root = _resolve_target_root(args)
    if root is None:
        return 2
    status_filter = None if (args.status and args.status.upper() == "ALL") else (args.status or "PENDING")
    with StateDB(resolve_db_path(project_root=root)) as db:
        prompts = db.list_human_prompts(task_id=args.task, status=status_filter)
    _emit({"status": "success", "count": len(prompts), "prompts": prompts}, as_json=args.json)
    return 0


def _cmd_prompt_answer(args: argparse.Namespace) -> int:
    from ngpowers.board.prompts import answer_and_sync

    root = _resolve_target_root(args)
    if root is None:
        return 2
    try:
        answers = json.loads(args.answers_json or "{}")
    except ValueError as exc:
        _emit_error(args, f"Invalid --answers-json: {exc}", error_code="INVALID_INPUT", prefix="[NGPowers Prompt]")
        return 2
    if not isinstance(answers, dict):
        _emit_error(args, "--answers-json must decode to a JSON object", error_code="INVALID_INPUT", prefix="[NGPowers Prompt]")
        return 2
    try:
        res = answer_and_sync(
            root,
            args.id,
            decision=args.decision or "",
            answers=answers,
            comment=args.comment or "",
            via=args.via,
            actor=args.actor or "",
        )
    except PromptAlreadyAnsweredError as exc:
        from ngpowers.board.telemetry import emit_board_event
        emit_board_event(
            "board_prompt_answer",
            project_root=root,
            status="ERROR",
            command="prompt",
            error_code="prompt_already_answered",
            exit_code=4,
            attributes={"via": str(args.via or "cli")},
        )
        _emit_error(
            args,
            str(exc),
            status="conflict",
            error_code="ALREADY_ANSWERED",
            extra={
                "prompt_id": exc.prompt_id,
                "current_status": exc.status,
                "answered_via": exc.answered_via,
                "answered_at": exc.answered_at,
            },
            prefix="[NGPowers Prompt]",
        )
        return 4
    except KeyError as exc:
        from ngpowers.board.telemetry import emit_board_event
        emit_board_event(
            "board_prompt_answer",
            project_root=root,
            status="ERROR",
            command="prompt",
            error_code="prompt_not_found",
            exit_code=1,
            attributes={"via": str(args.via or "cli")},
        )
        _emit_error(args, str(exc), error_code="NOT_FOUND", prefix="[NGPowers Prompt]")
        return 1
    except ValueError as exc:
        _emit_error(args, str(exc), error_code="INVALID_INPUT", prefix="[NGPowers Prompt]")
        return 2
    _emit(
        {
            "status": "success",
            "prompt": res["prompt"],
            "flow_result": res.get("flow_result"),
            "resume_result": res.get("resume_result"),
        },
        as_json=args.json,
    )
    return 0


def _cmd_prompt_cancel(args: argparse.Namespace) -> int:
    root = _resolve_target_root(args)
    if root is None:
        return 2
    with StateDB(resolve_db_path(project_root=root)) as db:
        cancelled = db.cancel_human_prompts(prompt_id=args.id, task_id=args.task, answered_via=args.via)
    _emit({"status": "success", "cancelled_count": cancelled}, as_json=args.json)
    return 0


def _cmd_prompt_preview(args: argparse.Namespace) -> int:
    root = _resolve_target_root(args)
    if root is None:
        return 2
    task_id = str(args.task or "").strip().upper()
    bl_id = str(args.backlog_item or "").strip().upper()
    title = str(args.title or "").strip()
    desc = str(args.description or "").strip()
    if not (task_id or bl_id or title or desc):
        _emit_error(
            args,
            "Provide at least one of --task, --backlog-item, --title, or --description.",
            error_code="INVALID_INPUT",
            prefix="[NGPowers Prompt]",
        )
        return 2

    db_path = resolve_db_path(project_root=root)
    if not (title or desc):
        if task_id:
            if not os.path.isfile(db_path):
                _emit_error(args, f"Task '{task_id}' not found.", error_code="NOT_FOUND", prefix="[NGPowers Prompt]")
                return 1
            with StateDB(db_path) as db:
                db.connect()
                row = db.conn.execute(
                    "SELECT 1 FROM tasks WHERE task_id = ? LIMIT 1;",
                    (task_id,),
                ).fetchone()
            if not row:
                _emit_error(args, f"Task '{task_id}' not found.", error_code="NOT_FOUND", prefix="[NGPowers Prompt]")
                return 1
        elif bl_id:
            if not os.path.isfile(db_path):
                _emit_error(args, f"Backlog item '{bl_id}' not found.", error_code="NOT_FOUND", prefix="[NGPowers Prompt]")
                return 1
            with StateDB(db_path) as db:
                db.connect()
                row = db.conn.execute(
                    "SELECT 1 FROM backlog_items WHERE item_id = ? LIMIT 1;",
                    (bl_id,),
                ).fetchone()
            if not row:
                _emit_error(args, f"Backlog item '{bl_id}' not found.", error_code="NOT_FOUND", prefix="[NGPowers Prompt]")
                return 1

    payload: Dict[str, Any] = {}
    for key, val in (
        ("task_id", task_id),
        ("backlog_item_id", bl_id),
        ("kind", str(args.kind or "").strip()),
        ("title", title),
        ("description", desc),
        ("service_id", str(args.service or "").strip()),
        ("constraints_text", str(args.constraints or "").strip()),
        ("acceptance_criteria", str(args.acceptance_criteria or "").strip()),
        ("role", str(args.role or "").strip()),
        ("language", str(args.lang or "").strip()),
    ):
        if val:
            payload[key] = val

    from ngpowers.board.prompt_compiler import compile_item_prompt

    res = compile_item_prompt(root, payload, db_path=db_path)
    if args.json:
        _emit({"status": "success", **res}, as_json=True)
    else:
        print(res.get("prompt") or "")
    return 0


def _build_common_parsers() -> Tuple[argparse.ArgumentParser, argparse.ArgumentParser]:
    common_root = argparse.ArgumentParser(add_help=False)
    common_root.add_argument(
        "--dir",
        "--project-root",
        "--root",
        dest="project_root",
        default=None,
        help="Target project root directory",
    )
    common_root.add_argument("--json", action="store_true", default=False, help="Emit structured JSON output")

    common_sub = argparse.ArgumentParser(add_help=False)
    common_sub.add_argument(
        "--dir",
        "--project-root",
        "--root",
        dest="project_root",
        default=argparse.SUPPRESS,
        help="Target project root directory",
    )
    common_sub.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="Emit structured JSON output")
    return common_root, common_sub


def _build_board_parser() -> argparse.ArgumentParser:
    common_root, common_sub = _build_common_parsers()

    parser = argparse.ArgumentParser(
        prog="ngpowers board",
        description="NGPowers Local Kanban Board Addon CLI",
        parents=[common_root],
    )
    sub = parser.add_subparsers(dest="subcmd")

    p_init = sub.add_parser("init", parents=[common_sub], help="Enable and configure the board addon in .ngpowers/config.yml")
    p_init.add_argument("--port", type=int, default=None, help="Preferred loopback port (1024..65535, default: 27420)")
    p_init.add_argument("--launch-mode", choices=["on_demand", "auto_on_ide"], default=None, help="Server start mode on IDE session launch")
    p_init.add_argument("--driver", choices=["auto", "antigravity", "cli_runner", "builtin_llm", "ide_pickup"], default=None, help="Execution driver for dispatched board commands")
    p_init.add_argument("--dnd-policy", choices=["pickup_modal", "require_autonomous"], default=None, help="Behavior when dragging a card to execution without an autonomous driver")
    p_init.add_argument("--mcp-app", choices=["on", "off"], default=None, help="Enable or disable the opt-in Antigravity MCP App side pane")

    sub.add_parser("status", parents=[common_sub], help="Show board addon config, runtime state, and pending queues")
    p_url = sub.add_parser("url", parents=[common_sub], help="Print the active board URL")
    p_url.add_argument(
        "--no-token",
        action="store_true",
        help="Strip the session token query parameter from the output URL",
    )

    p_pickup = sub.add_parser("pickup", parents=[common_sub], help="Read or update a queued board command brief")
    p_pickup.add_argument("cmd_id", help="Command ID (CMD-...)")
    p_pickup.add_argument("--mark-dispatched", action="store_true", help="Acknowledge pickup (PENDING -> DISPATCHED)")
    p_pickup.add_argument("--start", action="store_true", help="Mark command RUNNING")
    p_pickup.add_argument("--complete", action="store_true", help="Mark command SUCCEEDED")
    p_pickup.add_argument("--fail", action="store_true", help="Mark command FAILED")
    p_pickup.add_argument("--error", default="", help="Optional error summary when passing --fail")
    p_pickup.add_argument("--task-status", default="", help="Optionally transition the linked task status")

    p_up = sub.add_parser("up", parents=[common_sub], help="Start the local Kanban HTTP/SSE server")
    p_up.add_argument("--port", type=int, default=None, help="Bind a specific loopback port (disables fallback range)")
    p_up.add_argument("--no-browser", action="store_true", help="Do not open the default browser after startup")
    p_up.add_argument("--background", action="store_true", help="Start the server as a detached background process")
    sub.add_parser("down", parents=[common_sub], help="Stop the local Kanban HTTP/SSE server")
    return parser


def _build_prompt_parser() -> argparse.ArgumentParser:
    common_root, common_sub = _build_common_parsers()

    parser = argparse.ArgumentParser(
        prog="ngpowers prompt",
        description="NGPowers Structured HITL Prompt CLI",
        parents=[common_root],
    )
    sub = parser.add_subparsers(dest="subcmd")

    p_create = sub.add_parser("create", parents=[common_sub], help="Create a PENDING human_prompt record")
    p_create.add_argument("--task", required=True, help="Linked task ID (e.g. NGP-1)")
    p_create.add_argument("--run", default="", help="Optional FlowEngine run ID")
    p_create.add_argument("--node", default="", help="Optional FlowEngine node ID")
    p_create.add_argument("--kind", choices=list(VALID_PROMPT_KINDS), default="gate_approval", help="Structured prompt category")
    p_create.add_argument("--payload-json", default="{}", help="JSON object with title, context files, and questions")
    p_create.add_argument("--ttl-hours", type=float, default=None, help="Hours before the prompt expires automatically")

    p_list = sub.add_parser("list", parents=[common_sub], help="List human_prompts records")
    p_list.add_argument("--task", default=None, help="Filter prompts by task ID")
    p_list.add_argument("--status", default="PENDING", help="Filter by status (PENDING, ANSWERED, CANCELLED, EXPIRED, or ALL)")

    p_ans = sub.add_parser("answer", parents=[common_sub], help="Atomically answer a PENDING human_prompt")
    p_ans.add_argument("--id", required=True, help="Prompt ID (PRM-...)")
    p_ans.add_argument("--decision", default="", help="Decision label (e.g. approve, rework, cancel)")
    p_ans.add_argument("--answers-json", default="{}", help="JSON object mapping question IDs to selected answers")
    p_ans.add_argument("--comment", default="", help="Optional human review comment")
    p_ans.add_argument("--via", choices=list(VALID_PROMPT_CHANNELS), default="cli", help="Answer source channel for audit trail")
    p_ans.add_argument("--actor", default="", help="Optional actor identifier")

    p_cancel = sub.add_parser("cancel", parents=[common_sub], help="Cancel PENDING human_prompt(s)")
    p_cancel.add_argument("--id", default=None, help="Cancel a specific prompt ID (PRM-...)")
    p_cancel.add_argument("--task", default=None, help="Cancel all PENDING prompts for a task ID")
    p_cancel.add_argument("--via", choices=list(VALID_PROMPT_CHANNELS), default="cli", help="Cancellation source channel for audit trail")

    p_preview = sub.add_parser("preview", parents=[common_sub], help="Compile a structured Context Brief prompt offline")
    p_preview.add_argument("--task", default="", help="Existing task ID (TASK-...)")
    p_preview.add_argument("--backlog-item", default="", help="Existing backlog hypothesis ID (BL-...)")
    p_preview.add_argument("--kind", choices=["task", "bug", "epic", "initiative", "spike", "hypothesis"], default="")
    p_preview.add_argument("--title", default="")
    p_preview.add_argument("--description", default="")
    p_preview.add_argument("--service", default="", help="Target service_id")
    p_preview.add_argument("--constraints", default="", help="Constraints / non-goals text")
    p_preview.add_argument("--acceptance-criteria", default="", help="Acceptance criteria text")
    p_preview.add_argument("--role", default="", help="Requested owner role ID")
    p_preview.add_argument("--lang", choices=["en", "ru"], default="", help="Output language override (en | ru)")
    return parser


def main() -> None:
    argv0 = str(sys.argv[0] or "").strip().lower().replace("\\", "/")
    is_prompt_mode = argv0 == "prompt" or argv0.endswith(" prompt") or argv0.endswith("/prompt")
    if is_prompt_mode:
        parser = _build_prompt_parser()
        args = parser.parse_args()
        if args.subcmd == "create":
            raise SystemExit(_cmd_prompt_create(args))
        if args.subcmd == "list":
            raise SystemExit(_cmd_prompt_list(args))
        if args.subcmd == "answer":
            raise SystemExit(_cmd_prompt_answer(args))
        if args.subcmd == "cancel":
            raise SystemExit(_cmd_prompt_cancel(args))
        if args.subcmd == "preview":
            raise SystemExit(_cmd_prompt_preview(args))
        parser.print_help()
        return

    parser = _build_board_parser()
    args = parser.parse_args()
    if args.subcmd == "init":
        raise SystemExit(_cmd_board_init(args))
    if args.subcmd == "status":
        raise SystemExit(_cmd_board_status(args))
    if args.subcmd == "url":
        raise SystemExit(_cmd_board_url(args))
    if args.subcmd == "pickup":
        raise SystemExit(_cmd_board_pickup(args))
    if args.subcmd == "up":
        raise SystemExit(_cmd_board_up(args))
    if args.subcmd == "down":
        raise SystemExit(_cmd_board_down(args))
    parser.print_help()


if __name__ == "__main__":
    main()

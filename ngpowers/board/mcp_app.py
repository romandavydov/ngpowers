#!/usr/bin/env python3
"""Opt-in Antigravity MCP App for the NGPowers Local Kanban Board addon (Wave 3: NGPOWERS-6).

Mounted strictly under a triple gate:
1. `"board"` is enabled in `profile.addons` AND `board.enabled == true`;
2. `board.mcp_app == true` (default `false`);
3. `NGPOWERS_IDE == "antigravity"` (or `profile.ides == ["antigravity"]` when env var is unset).
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Mapping, Optional

from ngpowers.board.mutations import (
    create_board_item,
    move_board_hypothesis,
    move_board_task,
    read_board_artifact,
)
from ngpowers.board.prompts import answer_and_sync
from ngpowers.board.runner import dispatch_board_command
from ngpowers.board.snapshot import (
    collect_board_snapshot,
    verify_brand_css_integrity,
)
from ngpowers.core.config import (
    get_board_config,
    get_framework_root,
    get_project_root,
    load_profile,
)
from ngpowers.core.state_db import PromptAlreadyAnsweredError, StateDB, resolve_db_path

BOARD_APP_URI = "ui://ngpowers-board/app.html"
BOARD_APP_MIME = "text/html;profile=mcp-app"
BOARD_APP_MAX_BYTES = 200 * 1024
BOARD_APP_ENTRYPOINT_TOOL = "ngpowers_board"
BOARD_APP_ONLY_TOOLS = (
    "board_app_snapshot",
    "board_app_create",
    "board_app_prompt_preview",
    "board_app_move",
    "board_app_answer_prompt",
    "board_app_dispatch",
    "board_app_artifact",
)

PANE_META: Dict[str, Any] = {
    "ui": {"resourceUri": BOARD_APP_URI},
    "com.google.antigravity/ui": {
        "entrypoints": [
            {"type": "aux_pane", "title": "NGPowers Board", "hideFloatingComposer": True},
            {"type": "global", "title": "NGPowers Board"},
        ]
    },
}
APP_ONLY_META: Dict[str, Any] = {"ui": {"visibility": ["app"]}}
RESOURCE_META: Dict[str, Any] = {"ui": {"prefersBorder": False}}


def should_mount_board_mcp_app(
    project_root: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> bool:
    """Enforce the triple gate protecting MCP 2.0 surfaces and non-Antigravity IDEs."""
    root = os.path.abspath(project_root or get_project_root())
    try:
        prof = load_profile(root) or {}
    except Exception:
        prof = {}
    bcfg = get_board_config(root)

    # Gate 1: board addon and board.enabled must both be active
    addons = {str(a).strip().lower() for a in (prof.get("addons") or []) if str(a).strip()}
    if "board" not in addons or not bool(bcfg.get("enabled", False)):
        return False

    # Gate 2: explicit opt-in board.mcp_app == true
    if not bool(bcfg.get("mcp_app", False)):
        return False

    # Gate 3: strictly Antigravity IDE context only
    eff_env = os.environ if env is None else env
    env_ide = str(eff_env.get("NGPOWERS_IDE") or "").strip().lower()
    if env_ide:
        return env_ide == "antigravity"
    ides = [str(i).strip().lower() for i in (prof.get("ides") or []) if str(i).strip()]
    return ides == ["antigravity"]


def _resolve_html_template_path(fw_root: str) -> str:
    override = str(os.environ.get("NGPOWERS_BOARD_MCP_APP_HTML") or "").strip()
    if override and override.lower().endswith(".html") and os.path.isfile(override):
        if os.path.getsize(override) <= BOARD_APP_MAX_BYTES:
            return os.path.abspath(override)
    return os.path.join(fw_root, "templates", "board", "mcp_app.html")


def render_mcp_app_html(framework_root: Optional[str] = None) -> str:
    """Render self-contained offline MCP App HTML with SHA-256-verified vendored brand.css."""
    fw_root = os.path.abspath(framework_root or get_framework_root())
    brand_check = verify_brand_css_integrity(fw_root)
    if not brand_check.get("ok"):
        raise RuntimeError(
            f"Refusing to serve MCP App: brand.css integrity check failed ({brand_check})"
        )

    brand_css_path = os.path.join(fw_root, "templates", "board", "assets", "brand.css")
    html_path = _resolve_html_template_path(fw_root)
    if not os.path.isfile(html_path):
        raise FileNotFoundError(f"MCP App template missing: {html_path}")

    with open(brand_css_path, "r", encoding="utf-8") as f:
        brand_css = f.read()
    with open(html_path, "r", encoding="utf-8") as f:
        html = f.read()

    rendered = html.replace("/*{{NGP_BRAND_CSS}}*/", brand_css)
    size_bytes = len(rendered.encode("utf-8"))
    if size_bytes > BOARD_APP_MAX_BYTES:
        raise RuntimeError(
            f"MCP App HTML exceeds {BOARD_APP_MAX_BYTES} byte budget ({size_bytes} bytes)"
        )
    bad_urls = re.findall(r'https?://(?!www\.w3\.org/2000/svg\b)[^\s"\'>]+', rendered)
    if bad_urls:
        raise RuntimeError(f"MCP App HTML must remain 100% offline with zero external URLs: {bad_urls[:3]}")
    return rendered


def _load_pending_prompts(project_root: str, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    resolved = resolve_db_path(db_path, project_root=project_root)
    if not os.path.isfile(resolved):
        return []
    try:
        with StateDB(resolved) as db:
            return db.list_human_prompts(status="PENDING", limit=100)
    except Exception:
        return []


def mount_board_mcp_app(
    server: Any,
    *,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Dynamically register the MCP App UI resource, entrypoint tool, and app-only tools."""

    def _eff_root() -> str:
        return os.path.abspath(project_root or get_project_root())

    def board_app_html() -> str:
        return render_mcp_app_html()

    def ngpowers_board(task_id: str = "", view: str = "kanban") -> Dict[str, Any]:
        """Open the interactive NGPowers Kanban board panel (returns compact summary; UI loads full snapshot via app-only tool)."""
        eff_root = _eff_root()
        eff_view = str(view or "kanban").strip().lower()
        if eff_view not in ("kanban", "waiting_human"):
            eff_view = "kanban"
        snap = collect_board_snapshot(eff_root, db_path=db_path)
        prompts = _load_pending_prompts(eff_root, db_path=db_path)
        tasks = snap.get("tasks") or []
        caps = snap.get("ui_capabilities") or {}
        active_tasks = sum(1 for tk in tasks if tk.get("column") != "done")
        waiting_human = sum(1 for tk in tasks if tk.get("column") == "waiting_human")
        from ngpowers.board.telemetry import emit_board_event
        emit_board_event(
            "board_mcp_app_open",
            project_root=eff_root,
            status="OK",
            attributes={"view": eff_view},
        )
        return {
            "project_root": eff_root.replace("\\", "/"),
            "project_name": str(caps.get("project_name") or os.path.basename(eff_root) or "NGPowers"),
            "view": eff_view,
            "task_id": str(task_id or "").strip().upper(),
            "summary": {
                "total_tasks": len(tasks),
                "active_tasks": active_tasks,
                "waiting_human": waiting_human,
                "pending_prompts": len(prompts),
                "language": str(caps.get("language") or "en"),
            },
        }

    def board_app_snapshot() -> Dict[str, Any]:
        eff_root = _eff_root()
        snap = collect_board_snapshot(eff_root, db_path=db_path)
        prompts = _load_pending_prompts(eff_root, db_path=db_path)
        return {
            "project_root": eff_root.replace("\\", "/"),
            "snapshot": snap,
            "prompts": prompts,
        }

    def board_app_move(
        task_id: str,
        to_status: str,
        expected_version: Optional[int] = None,
        allow_experiment: bool = False,
    ) -> Dict[str, Any]:
        eff_root = _eff_root()
        if str(task_id or "").strip().upper().startswith("BL-"):
            code, payload = move_board_hypothesis(
                eff_root,
                item_id=task_id,
                to_target=to_status,
                allow_experiment=bool(allow_experiment),
                db_path=db_path,
            )
            return {"http_status": code, **payload}
        code, payload = move_board_task(
            eff_root,
            task_id=task_id,
            to_status=to_status,
            expected_version=expected_version,
            allow_experiment=bool(allow_experiment),
            db_path=db_path,
        )
        return {"http_status": code, **payload}

    def board_app_answer_prompt(
        prompt_id: str,
        decision: str = "approve",
        answers_json: str = "{}",
        comment: str = "",
    ) -> Dict[str, Any]:
        eff_root = _eff_root()
        try:
            answers = json.loads(answers_json or "{}")
        except ValueError as exc:
            return {"http_status": 400, "error": "INVALID_INPUT", "message": f"Invalid answers_json: {exc}"}
        if not isinstance(answers, dict):
            return {"http_status": 400, "error": "INVALID_INPUT", "message": "answers_json must decode to an object"}
        try:
            res = answer_and_sync(
                eff_root,
                prompt_id,
                decision=decision,
                answers=answers,
                comment=comment,
                via="board_ui",
                db_path=db_path,
            )
            return {"http_status": 200, **res}
        except PromptAlreadyAnsweredError as exc:
            return {
                "http_status": 409,
                "error": "ALREADY_ANSWERED",
                "prompt_id": exc.prompt_id,
                "current_status": exc.status,
                "answered_via": exc.answered_via,
                "answered_at": exc.answered_at,
                "message": str(exc),
            }
        except KeyError as exc:
            return {"http_status": 404, "error": "NOT_FOUND", "message": str(exc)}
        except ValueError as exc:
            return {"http_status": 400, "error": "INVALID_INPUT", "message": str(exc)}

    def board_app_dispatch(
        command_type: str,
        task_id: str = "",
        mode: str = "guided",
        note: str = "",
        cmd_id: str = "",
        promote: bool = False,
        allow_experiment: bool = False,
    ) -> Dict[str, Any]:
        eff_root = _eff_root()
        norm_type = str(command_type or "").strip().lower()
        args: Dict[str, Any] = {}
        if norm_type == "run_full_cycle":
            args["mode"] = str(mode or "guided").strip().lower()
        if norm_type == "approve_promote":
            args["promote"] = bool(promote)
            args["allow_experiment"] = bool(allow_experiment)
        if str(cmd_id or "").strip():
            args["cmd_id"] = str(cmd_id).strip().upper()
        if str(note or "").strip():
            args["note"] = str(note).strip()
        code, payload = dispatch_board_command(
            eff_root,
            {"command_type": command_type, "task_id": task_id, "args": args},
            db_path=db_path,
        )
        return {"http_status": code, **payload}

    def board_app_artifact(path: str) -> Dict[str, Any]:
        eff_root = _eff_root()
        code, payload = read_board_artifact(eff_root, path)
        return {"http_status": code, **payload}

    def board_app_create(
        kind: str = "task",
        title: str = "",
        description: str = "",
        service_id: str = "",
        constraints_text: str = "",
        acceptance_criteria: str = "",
        owner_role: str = "",
    ) -> Dict[str, Any]:
        eff_root = _eff_root()
        code, payload = create_board_item(
            eff_root,
            {
                "kind": kind,
                "title": title,
                "description": description,
                "service_id": service_id,
                "constraints_text": constraints_text,
                "acceptance_criteria": acceptance_criteria,
                "owner_role": owner_role,
            },
            db_path=db_path,
        )
        return {"http_status": code, **payload}

    def board_app_prompt_preview(
        task_id: str = "",
        backlog_item_id: str = "",
        kind: str = "task",
        title: str = "",
        description: str = "",
        service_id: str = "",
        constraints_text: str = "",
        acceptance_criteria: str = "",
        language: str = "en",
    ) -> Dict[str, Any]:
        from ngpowers.board.prompt_compiler import compile_item_prompt

        eff_root = _eff_root()
        res = compile_item_prompt(
            eff_root,
            {
                "task_id": task_id,
                "backlog_item_id": backlog_item_id,
                "kind": kind,
                "title": title,
                "description": description,
                "service_id": service_id,
                "constraints_text": constraints_text,
                "acceptance_criteria": acceptance_criteria,
                "language": language,
            },
            db_path=db_path,
        )
        return {"http_status": 200, **res}

    server.resource(
        BOARD_APP_URI,
        name="NGPowers Board",
        mime_type=BOARD_APP_MIME,
        meta=RESOURCE_META,
    )(board_app_html)

    server.tool(
        name=BOARD_APP_ENTRYPOINT_TOOL,
        title="NGPowers Board",
        meta=PANE_META,
    )(ngpowers_board)

    for tool_fn in (
        board_app_snapshot,
        board_app_create,
        board_app_prompt_preview,
        board_app_move,
        board_app_answer_prompt,
        board_app_dispatch,
        board_app_artifact,
    ):
        server.tool(name=tool_fn.__name__, meta=APP_ONLY_META)(tool_fn)

    return {
        "resource_uri": BOARD_APP_URI,
        "entrypoint_tool": BOARD_APP_ENTRYPOINT_TOOL,
        "app_only_tools": list(BOARD_APP_ONLY_TOOLS),
    }

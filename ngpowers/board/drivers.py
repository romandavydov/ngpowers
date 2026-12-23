#!/usr/bin/env python3
"""Execution drivers for NGPowers Board orchestration (independent of events addon)."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from ngpowers.core.config import (
    ensure_within_root,
    get_board_config,
    get_project_root,
    load_profile,
)
from ngpowers.core.execution_backend import GuardrailsMiddleware
from ngpowers.core.state_db import StateDB

CLI_PRESETS: Dict[str, List[str]] = {
    "claude": ["claude", "-p", "{prompt}"],
    "codex": ["codex", "exec", "{prompt}"],
    "opencode": ["opencode", "run", "{prompt}"],
    "gemini": ["gemini", "-p", "{prompt}"],
}

_SHELL_META_CHARS = frozenset({"|", "&", ";", "`", "$", "(", ")", "<", ">", "\n", "\r"})
_ACTIVE_PROCS: Dict[str, subprocess.Popen[Any]] = {}
_ACTIVE_THREADS: Dict[str, threading.Thread] = {}
_PROCS_LOCK = threading.Lock()


def detect_driver_capabilities(
    project_root: Optional[str] = None,
    board_cfg: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Detect available CLI binaries and resolve effective driver + honest autonomous dispatch capability."""
    root = os.path.abspath(project_root or get_project_root())
    bcfg = board_cfg if isinstance(board_cfg, dict) else get_board_config(root)
    driver = str(bcfg.get("execution_driver") or "auto").strip().lower()
    cr = bcfg.get("cli_runner") if isinstance(bcfg.get("cli_runner"), dict) else {}
    preset = str(cr.get("preset") or "claude").strip().lower()
    custom_tmpl = cr.get("cmd_template")
    has_custom_tmpl = isinstance(custom_tmpl, list) and len(custom_tmpl) > 0 and bool(str(custom_tmpl[0]).strip())

    available_clis = sorted(name for name in CLI_PRESETS if shutil.which(name))

    if driver in ("ide_pickup", "antigravity"):
        return {
            "effective_driver": driver,
            "can_dispatch_autonomous": False,
            "autonomous_commands": [],
            "available_clis": available_clis,
        }
    if driver == "builtin_llm":
        return {
            "effective_driver": "builtin_llm",
            "can_dispatch_autonomous": False,
            "autonomous_commands": ["po_refine", "decompose_epic"],
            "available_clis": available_clis,
        }
    if driver == "cli_runner":
        can_auto = has_custom_tmpl or (preset in available_clis)
        return {
            "effective_driver": "cli_runner",
            "can_dispatch_autonomous": can_auto,
            "autonomous_commands": (
                ["po_refine", "decompose_epic", "start_flow", "run_full_cycle", "run_epic_dag"]
                if can_auto
                else []
            ),
            "available_clis": available_clis,
        }

    # driver == "auto": honor explicit cli_runner.cmd_template even inside Antigravity workspaces
    if has_custom_tmpl:
        return {
            "effective_driver": "cli_runner",
            "can_dispatch_autonomous": True,
            "autonomous_commands": ["po_refine", "decompose_epic", "start_flow", "run_full_cycle", "run_epic_dag"],
            "available_clis": available_clis,
        }
    prof = load_profile(root) or {}
    ides = [str(i).strip().lower() for i in (prof.get("ides") or [])]
    env_ide = str(os.environ.get("NGPOWERS_IDE") or "").strip().lower()
    if env_ide == "antigravity" or "antigravity" in ides:
        return {
            "effective_driver": "antigravity",
            "can_dispatch_autonomous": False,
            "autonomous_commands": [],
            "available_clis": available_clis,
        }
    return {
        "effective_driver": "ide_pickup",
        "can_dispatch_autonomous": False,
        "autonomous_commands": [],
        "available_clis": available_clis,
    }


def _safe_sanitize(guardrails: GuardrailsMiddleware, text: str) -> str:
    return guardrails.redact_text(guardrails.sanitize_input(str(text or "")))


def write_command_brief(
    project_root: str,
    cmd: Dict[str, Any],
    task_info: Optional[Dict[str, Any]] = None,
    extra_context: str = "",
    db_path: Optional[str] = None,
) -> str:
    """Write a sanitized markdown command brief under .ngpowers/inbox/ for IDE or CLI pickup."""
    root = os.path.abspath(project_root or get_project_root())
    guardrails = GuardrailsMiddleware(root)
    cmd_id = str(cmd.get("cmd_id") or "CMD")
    rel_path = os.path.join(".ngpowers", "inbox", f"board_{cmd_id}.md")
    abs_path = ensure_within_root(root, os.path.join(root, rel_path), "board_brief")
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)

    args = cmd.get("args") if isinstance(cmd.get("args"), dict) else {}
    task_id = str(cmd.get("task_id") or "")
    lines = [
        f"# NGPowers Board Command: {cmd_id}",
        "",
        f"- **Command Type:** `{cmd.get('command_type', '')}`",
        f"- **Task ID:** `{task_id or 'N/A'}`",
        f"- **Driver:** `{cmd.get('driver', 'auto')}`",
    ]
    if task_info:
        lines.append(f"- **Title:** {_safe_sanitize(guardrails, str(task_info.get('title') or ''))}")
        lines.append(f"- **Status:** `{task_info.get('status', '')}`")
        if task_info.get("spec_path"):
            lines.append(f"- **Spec:** `{task_info['spec_path']}`")
    if args.get("mode"):
        lines.append(f"- **Mode:** `{args['mode']}`")
    if args.get("worktrees_mandatory"):
        lines.append("- **Safety:** `worktrees.mandatory=true`, Phase 4 verification gates enforced.")
    if args.get("resume_from_prompt"):
        lines.append(f"- **Resumed From Prompt:** `{args['resume_from_prompt']}`")
        lines.append(
            "- **Prompt Answer:** "
            + _safe_sanitize(guardrails, json.dumps(args.get("resume_answer") or {}, ensure_ascii=False))
        )
    if args.get("note") or args.get("instruction") or args.get("prompt"):
        user_txt = str(args.get("note") or args.get("instruction") or args.get("prompt") or "")
        lines.extend(["", "## Instructions", _safe_sanitize(guardrails, user_txt)])
    if task_id or task_info:
        try:
            from ngpowers.board.prompt_compiler import compile_item_prompt

            compile_payload: Dict[str, Any] = {}
            if task_id.startswith("BL-"):
                compile_payload["backlog_item_id"] = task_id
                compile_payload["kind"] = "hypothesis"
            elif task_id:
                compile_payload["task_id"] = task_id
            if task_info:
                for src_k, dst_k in (
                    ("title", "title"),
                    ("item_type", "kind"),
                    ("description", "description"),
                    ("constraints_text", "constraints_text"),
                    ("acceptance_criteria", "acceptance_criteria"),
                    ("owner_role", "role"),
                    ("service_id", "service_id"),
                ):
                    if task_info.get(src_k):
                        compile_payload[dst_k] = task_info[src_k]
            compiled = compile_item_prompt(root, compile_payload, db_path=db_path)
            if compiled.get("prompt"):
                lines.extend(["", "## Compiled Context Brief", _safe_sanitize(guardrails, str(compiled["prompt"]))])
        except Exception:
            pass
    if extra_context:
        lines.extend(["", "## Context", _safe_sanitize(guardrails, extra_context)])
    lines.extend(
        [
            "",
            "## Pickup & Board Sync Protocol",
            "Sync command and task status back to `.ngpowers/state.db` so the Kanban board updates live:",
            "```powershell",
            f"ngpowers board pickup {cmd_id} --start",
            f"ngpowers board pickup {cmd_id} --complete --task-status waiting_human",
            f"ngpowers board pickup {cmd_id} --complete",
            f"# Legacy dispatch acknowledgement: ngpowers board pickup {cmd_id} --mark-dispatched",
            "```",
            "- Run `--start` when you begin working on this command.",
            "- If you ask clarifying questions in chat (instead of creating a structured `human_prompt`), run `--complete --task-status waiting_human` so the pickup badge clears and the card moves to **Waiting Human**.",
            "- When you finish without blocking questions, run `--complete` (optionally with `--task-status planned` or `--task-status in_review`).",
            "",
        ]
    )
    with open(abs_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return rel_path.replace("\\", "/")


def _log_file_path(project_root: str, cmd_id: str) -> Tuple[str, str]:
    rel = os.path.join(".ngpowers", "logs", f"board_{cmd_id}.log").replace("\\", "/")
    abs_p = ensure_within_root(project_root, os.path.join(project_root, rel), "board_log")
    os.makedirs(os.path.dirname(abs_p), exist_ok=True)
    return rel, abs_p


def _append_sanitized_log(project_root: str, abs_log_path: str, text: str) -> None:
    guardrails = GuardrailsMiddleware(project_root)
    safe = _safe_sanitize(guardrails, text)
    with open(abs_log_path, "a", encoding="utf-8") as f:
        f.write(safe)
        if not safe.endswith("\n"):
            f.write("\n")


def _default_llm_caller(url: str, payload: Dict[str, Any], headers: Dict[str, str], timeout: int = 60) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req_hdrs = {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "NGPowers-Board/1.0"}
    req_hdrs.update(headers)
    req = urllib.request.Request(url, data=body, headers=req_hdrs, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=max(5, int(timeout))) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace")), None
    except urllib.error.HTTPError as exc:
        return None, f"HTTP {exc.code}: {exc.reason}"
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        return None, str(exc)


class _BriefPickupDriver:
    """Shared base driver that writes a sanitized command brief for IDE/CLI pickup."""

    name = "ide_pickup"

    def dispatch(
        self,
        project_root: str,
        cmd: Dict[str, Any],
        *,
        db_path: str,
        task_info: Optional[Dict[str, Any]] = None,
        extra_context: str = "",
    ) -> Dict[str, Any]:
        brief_rel = write_command_brief(
            project_root,
            cmd,
            task_info=task_info,
            extra_context=extra_context,
            db_path=db_path,
        )
        with StateDB(db_path) as db:
            db.update_board_command(cmd["cmd_id"], "DISPATCHED", log_path=brief_rel)
        return {
            "driver": self.name,
            "dispatch_mode": "pickup_only",
            "status": "DISPATCHED",
            "brief_path": brief_rel,
            "pickup_cli": f"ngpowers board pickup {cmd['cmd_id']}",
        }


class AntigravityDriver(_BriefPickupDriver):
    """Writes a command brief to .ngpowers/inbox/ for Antigravity hook or skill pickup."""

    name = "antigravity"


class IdePickupDriver(_BriefPickupDriver):
    """Universal IDE pickup fallback (Cursor/Windsurf/VS Code/Qwen/GigaCode)."""

    name = "ide_pickup"


class BuiltinLlmDriver:
    """Lightweight PO refinement reusing BuiltinAnalyzer HTTP helper without requiring events addon."""

    name = "builtin_llm"

    def __init__(
        self,
        llm_caller: Optional[Callable[..., Tuple[Optional[Dict[str, Any]], Optional[str]]]] = None,
        *,
        sync: bool = False,
    ) -> None:
        self.llm_caller = llm_caller
        self.sync = bool(sync)

    def dispatch(
        self,
        project_root: str,
        cmd: Dict[str, Any],
        *,
        db_path: str,
        task_info: Optional[Dict[str, Any]] = None,
        extra_context: str = "",
    ) -> Dict[str, Any]:
        cmd_type = str(cmd.get("command_type") or "").lower()
        if cmd_type not in ("po_refine", "decompose_epic"):
            return IdePickupDriver().dispatch(
                project_root,
                cmd,
                db_path=db_path,
                task_info=task_info,
                extra_context=extra_context,
            )

        rel_log, abs_log = _log_file_path(project_root, cmd["cmd_id"])
        brief_rel = write_command_brief(
            project_root,
            cmd,
            task_info=task_info,
            extra_context=extra_context,
            db_path=db_path,
        )
        with open(os.path.join(project_root, brief_rel), "r", encoding="utf-8", errors="replace") as f:
            brief_txt = f.read()

        caller = self.llm_caller
        if caller is None:
            try:
                from ngpowers.events.analyzer import _http_post_json

                caller = _http_post_json
            except ImportError:
                caller = _default_llm_caller

        bcfg = get_board_config(project_root)
        llm_cfg = bcfg.get("builtin_llm") if isinstance(bcfg.get("builtin_llm"), dict) else {}
        base_url = str(llm_cfg.get("base_url") or "http://127.0.0.1:11434/v1").rstrip("/")
        model = str(llm_cfg.get("model") or "qwen2.5-coder:14b")
        api_key = os.environ.get(str(llm_cfg.get("api_key_env") or "NGP_LLM_API_KEY"), "").strip()
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        url = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"
        cmd_id = cmd["cmd_id"]

        messages = [
            {
                "role": "system",
                "content": "You are NGPowers Product Owner assistant. Refine the request into concise scope, risks, and acceptance criteria.",
            },
            {"role": "user", "content": brief_txt[:6000]},
        ]

        def _execute() -> Dict[str, Any]:
            try:
                resp, err = caller(url, {"model": model, "temperature": 0.2, "messages": messages}, headers, timeout=60)
            except Exception as exc:
                resp, err = None, str(exc)
            if err or not isinstance(resp, dict):
                _append_sanitized_log(project_root, abs_log, f"[ERROR] BuiltinLlmDriver failed: {err or 'empty response'}")
                with StateDB(db_path) as db:
                    cur = db.get_board_command(cmd_id)
                    if cur and cur.get("status") != "CANCELLED":
                        db.update_board_command(cmd_id, "FAILED", log_path=rel_log, error_text=str(err or "empty"))
                return {
                    "driver": self.name,
                    "dispatch_mode": "autonomous",
                    "status": "FAILED",
                    "log_path": rel_log,
                    "brief_path": brief_rel,
                    "error": str(err or "empty response"),
                }

            choices = resp.get("choices") or []
            content = str(((choices[0].get("message") or {}).get("content")) or "") if choices else ""
            _append_sanitized_log(project_root, abs_log, content or "[OK] Refinement completed.")
            with StateDB(db_path) as db:
                cur = db.get_board_command(cmd_id)
                if cur and cur.get("status") != "CANCELLED":
                    db.update_board_command(cmd_id, "SUCCEEDED", log_path=rel_log)
            return {
                "driver": self.name,
                "dispatch_mode": "autonomous",
                "status": "SUCCEEDED",
                "log_path": rel_log,
                "brief_path": brief_rel,
                "result": GuardrailsMiddleware(project_root).redact_text(content),
            }

        if self.sync:
            return _execute()

        cmd_key = str(cmd_id or "").upper()

        def _run_worker() -> None:
            try:
                _execute()
            finally:
                with _PROCS_LOCK:
                    if _ACTIVE_THREADS.get(cmd_key) is threading.current_thread():
                        _ACTIVE_THREADS.pop(cmd_key, None)

        with StateDB(db_path) as db:
            db.update_board_command(cmd_id, "RUNNING", log_path=rel_log)
        worker = threading.Thread(target=_run_worker, daemon=True)
        with _PROCS_LOCK:
            _ACTIVE_THREADS[cmd_key] = worker
        worker.start()
        return {
            "driver": self.name,
            "dispatch_mode": "autonomous",
            "status": "RUNNING",
            "log_path": rel_log,
            "brief_path": brief_rel,
        }


def _validate_argv(argv: Sequence[str]) -> List[str]:
    cleaned = [str(part) for part in argv if str(part) != ""]
    if not cleaned:
        raise ValueError("CLI runner command template is empty")
    exe = cleaned[0]
    if any(ch in exe for ch in _SHELL_META_CHARS):
        raise ValueError(f"Unsafe executable name rejected: {exe!r}")
    return cleaned


def _task_waiting_for_human(db_path: str, task_id: str) -> bool:
    if not task_id:
        return False
    try:
        with StateDB(db_path) as db:
            if db.list_human_prompts(task_id=task_id, status="PENDING"):
                return True
            row = db.run_query(
                "SELECT status FROM flow_runs WHERE task_id = ? ORDER BY updated_at DESC, rowid DESC LIMIT 1;",
                (task_id,),
                fetch_all=False,
            )
            if row and str(row[0] or "").upper() == "WAITING_HUMAN":
                return True
    except Exception:
        return False
    return False


class CliRunnerDriver:
    """Headless CLI runner (`claude -p`, `codex exec`, `opencode run`, `gemini -p`, `custom`) with shell=False."""

    name = "cli_runner"

    def __init__(self, popen_factory: Optional[Callable[..., Any]] = None) -> None:
        self.popen_factory = popen_factory or subprocess.Popen

    def build_argv(self, project_root: str, cmd: Dict[str, Any], brief_rel: str) -> List[str]:
        bcfg = get_board_config(project_root)
        cr = bcfg.get("cli_runner") if isinstance(bcfg.get("cli_runner"), dict) else {}
        preset = str(cr.get("preset") or "claude").strip().lower()
        custom = cr.get("cmd_template")
        if preset == "custom" or (isinstance(custom, list) and custom):
            tmpl = [str(t) for t in (custom or [])]
        else:
            tmpl = list(CLI_PRESETS.get(preset, CLI_PRESETS["claude"]))

        brief_abs = os.path.join(project_root, brief_rel)
        prompt_text = f"Execute NGPowers board command {cmd['cmd_id']} described in {brief_rel}"
        argv = [
            tok.replace("{brief_file}", brief_abs)
            .replace("{prompt}", prompt_text)
            .replace("{cmd_id}", str(cmd["cmd_id"]))
            .replace("{task_id}", str(cmd.get("task_id") or ""))
            for tok in tmpl
        ]
        return _validate_argv(argv)

    def dispatch(
        self,
        project_root: str,
        cmd: Dict[str, Any],
        *,
        db_path: str,
        task_info: Optional[Dict[str, Any]] = None,
        extra_context: str = "",
    ) -> Dict[str, Any]:
        brief_rel = write_command_brief(
            project_root,
            cmd,
            task_info=task_info,
            extra_context=extra_context,
            db_path=db_path,
        )
        rel_log, abs_log = _log_file_path(project_root, cmd["cmd_id"])
        argv = self.build_argv(project_root, cmd, brief_rel)
        bcfg = get_board_config(project_root)
        cr = bcfg.get("cli_runner") if isinstance(bcfg.get("cli_runner"), dict) else {}
        timeout_sec = max(5, int(cr.get("timeout_sec", 900)))
        cmd_id = cmd["cmd_id"]
        task_id = str(cmd.get("task_id") or "")
        args = cmd.get("args") if isinstance(cmd.get("args"), dict) else {}
        is_guided = str(cmd.get("command_type") or "") == "run_full_cycle" and str(args.get("mode") or "guided") == "guided"

        guardrails = GuardrailsMiddleware(project_root)
        try:
            proc = self.popen_factory(
                argv,
                cwd=project_root,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=False,
            )
        except Exception as exc:
            _append_sanitized_log(project_root, abs_log, f"[ERROR] Failed to start CLI runner: {exc}")
            with StateDB(db_path) as db:
                db.update_board_command(cmd_id, "FAILED", log_path=rel_log, error_text=str(exc))
            return {
                "driver": self.name,
                "dispatch_mode": "autonomous",
                "status": "FAILED",
                "log_path": rel_log,
                "error": str(exc),
            }

        pid = int(getattr(proc, "pid", 0) or 0) or None
        with _PROCS_LOCK:
            _ACTIVE_PROCS[cmd_id] = proc
        with StateDB(db_path) as db:
            db.update_board_command(cmd_id, "RUNNING", pid=pid, log_path=rel_log)

        def _drain_stdout() -> None:
            stream = getattr(proc, "stdout", None)
            if stream is None or not hasattr(stream, "readline"):
                return
            try:
                with open(abs_log, "a", encoding="utf-8") as log_fh:
                    while True:
                        line = stream.readline()
                        if not line:
                            break
                        log_fh.write(guardrails.redact_text(str(line)))
                        log_fh.flush()
            except Exception:
                return
            finally:
                try:
                    stream.close()
                except Exception:
                    pass

        def _watch() -> None:
            pump: Optional[threading.Thread] = None
            stream = getattr(proc, "stdout", None)
            if stream is not None and hasattr(stream, "readline"):
                pump = threading.Thread(target=_drain_stdout, daemon=True)
                pump.start()
            try:
                rc = proc.wait(timeout=timeout_sec)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                except Exception:
                    pass
                if pump is not None:
                    pump.join(timeout=1.0)
                with _PROCS_LOCK:
                    _ACTIVE_PROCS.pop(cmd_id, None)
                _append_sanitized_log(project_root, abs_log, f"[ERROR] Timed out after {timeout_sec}s")
                with StateDB(db_path) as db:
                    db.update_board_command(cmd_id, "FAILED", error_text=f"Timed out after {timeout_sec}s")
                return
            except Exception as exc:
                if pump is not None:
                    pump.join(timeout=1.0)
                with _PROCS_LOCK:
                    _ACTIVE_PROCS.pop(cmd_id, None)
                with StateDB(db_path) as db:
                    db.update_board_command(cmd_id, "FAILED", error_text=str(exc))
                return

            if pump is not None:
                pump.join(timeout=2.0)
            with _PROCS_LOCK:
                _ACTIVE_PROCS.pop(cmd_id, None)

            # Checkpoint-and-Resume: free the process cleanly while waiting at a human gate
            if rc == 0 and is_guided and _task_waiting_for_human(db_path, task_id):
                _append_sanitized_log(project_root, abs_log, "[CHECKPOINT] Paused at human_gate; waiting for prompt answer.")
                cp_args = {**args, "checkpointed": True}
                with StateDB(db_path) as db:
                    db.update_board_command(cmd_id, "DISPATCHED", log_path=rel_log, args=cp_args)
                return

            final_status = "SUCCEEDED" if rc == 0 else "FAILED"
            err_txt = "" if rc == 0 else f"CLI runner exited with code {rc}"
            with StateDB(db_path) as db:
                cur = db.get_board_command(cmd_id)
                if cur and cur.get("status") != "CANCELLED":
                    db.update_board_command(cmd_id, final_status, log_path=rel_log, error_text=err_txt)

        cmd_key = str(cmd_id or "").upper()

        def _watch_guarded() -> None:
            try:
                _watch()
            finally:
                with _PROCS_LOCK:
                    if _ACTIVE_THREADS.get(cmd_key) is threading.current_thread():
                        _ACTIVE_THREADS.pop(cmd_key, None)

        watcher = threading.Thread(target=_watch_guarded, daemon=True)
        with _PROCS_LOCK:
            _ACTIVE_THREADS[cmd_key] = watcher
        watcher.start()

        return {
            "driver": self.name,
            "dispatch_mode": "autonomous",
            "status": "RUNNING",
            "pid": pid,
            "log_path": rel_log,
            "brief_path": brief_rel,
        }


def wait_for_command_worker(cmd_id: str, timeout: float = 5.0) -> bool:
    """Wait for an active background driver worker thread (if any) to finish."""
    cmd_key = str(cmd_id or "").upper()
    with _PROCS_LOCK:
        thread = _ACTIVE_THREADS.get(cmd_key)
    if thread is None:
        return True
    thread.join(timeout=timeout)
    return not thread.is_alive()


def stop_active_process(cmd_id: str, pid: Optional[int] = None) -> bool:
    """Terminate an active CLI runner subprocess by cmd_id or PID."""
    stopped = False
    with _PROCS_LOCK:
        proc = _ACTIVE_PROCS.pop(str(cmd_id or "").upper(), None)
    if proc is not None:
        try:
            proc.terminate()
            stopped = True
        except Exception:
            try:
                proc.kill()
                stopped = True
            except Exception:
                pass
    elif pid and int(pid) > 0 and int(pid) != os.getpid():
        try:
            if sys.platform == "win32":
                subprocess.run(
                    ["taskkill", "/PID", str(int(pid)), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
            else:
                os.kill(int(pid), signal.SIGTERM)
            stopped = True
        except Exception:
            stopped = False
    return stopped


def get_driver(driver_name: str) -> Any:
    norm = str(driver_name or "ide_pickup").strip().lower()
    if norm == "antigravity":
        return AntigravityDriver()
    if norm == "cli_runner":
        return CliRunnerDriver()
    if norm == "builtin_llm":
        return BuiltinLlmDriver()
    return IdePickupDriver()

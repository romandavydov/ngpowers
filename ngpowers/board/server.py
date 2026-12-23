#!/usr/bin/env python3
"""Local zero-dependency HTTP/SSE Kanban server with P4 security shield and Wave 2 plugin hooks."""

from __future__ import annotations

import hmac
import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional, Tuple

from ngpowers.board.mutations import (
    bulk_transition_board_tasks,
    create_board_item,
    move_board_hypothesis,
    move_board_task,
    read_board_artifact,
)
from ngpowers.board.snapshot import (
    collect_board_snapshot,
    compute_board_cursor,
    verify_brand_css_integrity,
)
from ngpowers.core.config import get_board_config, get_framework_root, get_project_root
from ngpowers.core.state_db import resolve_db_path

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_ASSET_MIME_MAP: Dict[str, str] = {
    "brand.css": "text/css; charset=utf-8",
    "board.css": "text/css; charset=utf-8",
    "board.js": "application/javascript; charset=utf-8",
    "views.js": "application/javascript; charset=utf-8",
    "modals.js": "application/javascript; charset=utf-8",
    "i18n.js": "application/javascript; charset=utf-8",
    "prompt_panel.js": "application/javascript; charset=utf-8",
    "runner_panel.js": "application/javascript; charset=utf-8",
    "lockup-dark.svg": "image/svg+xml; charset=utf-8",
    "lockup-light.svg": "image/svg+xml; charset=utf-8",
    "mark-dark.svg": "image/svg+xml; charset=utf-8",
    "mark-light.svg": "image/svg+xml; charset=utf-8",
}
_OPTIONAL_PLUGIN_ASSETS = frozenset({"prompt_panel.js", "runner_panel.js"})
_MAX_POST_BYTES = 256 * 1024
_MAX_DRAIN_BYTES = 2 * 1024 * 1024

ApiExtensionHandler = Callable[[str, str, Dict[str, Any], Dict[str, Any]], Tuple[int, Dict[str, Any]]]
_API_EXTENSIONS: List[Tuple[str, str, ApiExtensionHandler]] = []
_EXT_LOCK = threading.Lock()


def register_api_extension(method: str, prefix: str, handler: ApiExtensionHandler) -> None:
    """Register a pluggable HTTP API route (used by Wave 2 prompt/runner plugins without editing server.py)."""
    norm_method = str(method or "GET").strip().upper()
    norm_prefix = str(prefix or "").strip()
    if not norm_prefix.startswith("/api/"):
        raise ValueError(f"API extension prefix must start with '/api/', got '{prefix}'")
    with _EXT_LOCK:
        _API_EXTENSIONS[:] = [
            item for item in _API_EXTENSIONS if not (item[0] == norm_method and item[1] == norm_prefix)
        ]
        _API_EXTENSIONS.append((norm_method, norm_prefix, handler))


def clear_api_extensions() -> None:
    with _EXT_LOCK:
        _API_EXTENSIONS.clear()


def _ensure_default_extensions_registered() -> None:
    """Auto-register Wave 2 prompt and runner route plugins if present (idempotent)."""
    try:
        from ngpowers.board.prompts import register_prompt_routes

        register_prompt_routes()
    except ImportError:
        pass
    try:
        from ngpowers.board.runner import register_runner_routes

        register_runner_routes()
    except ImportError:
        pass


def _find_api_extension(method: str, path: str) -> Optional[ApiExtensionHandler]:
    norm_method = str(method or "GET").strip().upper()
    with _EXT_LOCK:
        for ext_method, prefix, handler in _API_EXTENSIONS:
            if ext_method == norm_method and path.startswith(prefix):
                return handler
    return None


def _runtime_file_path(project_root: str) -> str:
    return os.path.join(project_root, ".ngpowers", "board.runtime.json")


def write_board_runtime(project_root: str, host: str, port: int, url: str, pid: Optional[int] = None) -> Dict[str, Any]:
    path = _runtime_file_path(project_root)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    payload = {
        "pid": int(pid if pid is not None else os.getpid()),
        "host": str(host),
        "port": int(port),
        "url": str(url),
        "started_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    os.replace(tmp_path, path)
    return payload


def remove_board_runtime(project_root: str, expected_pid: Optional[int] = None) -> None:
    path = _runtime_file_path(project_root)
    if not os.path.isfile(path):
        return
    if expected_pid is not None:
        try:
            with open(path, "r", encoding="utf-8") as f:
                cur = json.load(f)
            if int(cur.get("pid") or 0) != int(expected_pid):
                return
        except (OSError, ValueError):
            pass
    try:
        os.unlink(path)
    except OSError:
        pass


def _is_tcp_listening(host: str, port: int, timeout: float = 0.08) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def is_board_running(project_root: str) -> Optional[Dict[str, Any]]:
    """Return active runtime metadata if the board server is reachable, else clean stale file and return None."""
    root = os.path.abspath(project_root or get_project_root())
    path = _runtime_file_path(root)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        remove_board_runtime(root)
        return None
    host = str(data.get("host") or "127.0.0.1")
    port = int(data.get("port") or 0)
    if port > 0 and _is_tcp_listening(host, port):
        return data
    remove_board_runtime(root)
    return None


def ensure_board_running(
    project_root: str,
    spawn_fn: Optional[Callable[[str], int]] = None,
) -> Dict[str, Any]:
    """Fast opportunistic wakeup for IDE SessionStart hooks (zero OS autostart writes)."""
    root = os.path.abspath(project_root or get_project_root())
    if not os.path.isdir(root):
        raise FileNotFoundError(f"Project root directory does not exist: {root}")
    existing = is_board_running(root)
    if existing is not None:
        return {"action": "already_running", "runtime": existing}
    if spawn_fn is not None:
        pid = spawn_fn(root)
        return {"action": "spawned", "pid": int(pid)}

    cmd = [sys.executable, "-m", "ngpowers", "board", "up", "--no-browser", "--dir", root]
    kwargs: Dict[str, Any] = {
        "cwd": root,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "stdin": subprocess.DEVNULL,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(cmd, **kwargs)
    return {"action": "spawned", "pid": proc.pid}


def stop_board_server(project_root: str) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    runtime = is_board_running(root)
    if runtime is None:
        return {"status": "already_stopped", "stopped": False}
    pid = int(runtime.get("pid") or 0)
    stopped = False
    if pid > 0 and pid != os.getpid():
        try:
            if sys.platform == "win32":
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
            else:
                os.kill(pid, signal.SIGTERM)
            stopped = True
        except Exception:
            stopped = False
    remove_board_runtime(root, expected_pid=pid if pid > 0 else None)
    return {"status": "stopped" if stopped else "not_found", "stopped": stopped, "pid": pid}


_BENIGN_DISCONNECT_ERRORS = (ConnectionAbortedError, ConnectionResetError, BrokenPipeError, TimeoutError)


class _BoardHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows, SO_REUSEADDR allows two live listeners on the exact same port.
    allow_reuse_address = sys.platform != "win32"

    def __init__(self, server_address, handler_cls, *, stop_event: threading.Event):
        self.stop_event = stop_event
        super().__init__(server_address, handler_cls)

    def handle_error(self, request: Any, client_address: Any) -> None:
        exc = sys.exc_info()[1]
        if isinstance(exc, _BENIGN_DISCONNECT_ERRORS):
            return
        super().handle_error(request, client_address)


def _bind_server_with_fallback(
    host: str,
    port: int,
    handler_cls: type,
    stop_event: threading.Event,
    port_fallback: bool = True,
    port_range_end: int = 27439,
) -> _BoardHTTPServer:
    if port == 0:
        return _BoardHTTPServer((host, 0), handler_cls, stop_event=stop_event)
    candidates = range(port, max(port, port_range_end) + 1) if port_fallback else [port]
    last_err: Optional[OSError] = None
    for cand in candidates:
        if _is_tcp_listening(host, int(cand)):
            last_err = OSError(f"Port {cand} already has an active listener on {host}")
            continue
        try:
            return _BoardHTTPServer((host, int(cand)), handler_cls, stop_event=stop_event)
        except OSError as exc:
            last_err = exc
    raise OSError(f"No free port available for NGPowers Board in range {port}..{port_range_end}: {last_err}")


def create_board_server(
    project_root: Optional[str] = None,
    *,
    host: str = "127.0.0.1",
    port: int = 27420,
    port_fallback: bool = True,
    port_range_end: int = 27439,
    db_path: Optional[str] = None,
    api_token: Optional[str] = None,
    write_runtime: bool = True,
) -> Tuple[_BoardHTTPServer, str, str]:
    """Create a P4-hardened local Kanban HTTP/SSE server bound strictly to loopback."""
    norm_host = str(host or "127.0.0.1").strip().lower()
    if norm_host not in _LOOPBACK_HOSTS:
        raise ValueError(f"Refusing non-loopback board host '{host}'. Allowed: {', '.join(sorted(_LOOPBACK_HOSTS))}")

    root = os.path.abspath(project_root or get_project_root())
    if not os.path.isdir(root):
        raise FileNotFoundError(f"Project root directory does not exist: {root}")
    fw_root = get_framework_root()
    board_dir = os.path.join(fw_root, "templates", "board")
    assets_dir = os.path.join(board_dir, "assets")
    resolved_db = resolve_db_path(db_path, project_root=root)
    bcfg = get_board_config(root)
    poll_ms = max(50, min(5000, int(bcfg.get("sse_poll_ms", 400))))
    poll_sec = poll_ms / 1000.0
    tok = api_token or secrets.token_urlsafe(24)
    stop_event = threading.Event()
    brand_check = verify_brand_css_integrity(fw_root)
    _ensure_default_extensions_registered()

    class _BoardHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            return

        def handle_one_request(self) -> None:
            try:
                super().handle_one_request()
            except _BENIGN_DISCONNECT_ERRORS:
                self.close_connection = True

        def _allowed_hosts(self) -> set[str]:
            actual_port = self.server.server_address[1]
            return {f"127.0.0.1:{actual_port}", f"localhost:{actual_port}", f"[::1]:{actual_port}"}

        def _check_host(self) -> bool:
            req_host = str(self.headers.get("Host") or "").strip().lower()
            return req_host in self._allowed_hosts()

        def _check_origin(self) -> bool:
            origin = str(self.headers.get("Origin") or "").strip().lower()
            if not origin:
                return True
            actual_port = self.server.server_address[1]
            return origin in {
                f"http://127.0.0.1:{actual_port}",
                f"http://localhost:{actual_port}",
                f"http://[::1]:{actual_port}",
            }

        def _cookie_token(self) -> str:
            raw = str(self.headers.get("Cookie") or "")
            for part in raw.split(";"):
                k, _, v = part.strip().partition("=")
                if k == "ngp_board_tok":
                    return v.strip()
            return ""

        def _is_authenticated(self, query_token: str = "") -> bool:
            hdr_tok = str(self.headers.get("X-NGP-Token") or "").strip()
            ck_tok = self._cookie_token()
            return any(c and hmac.compare_digest(c, tok) for c in (hdr_tok, query_token, ck_tok))

        def _send_bytes(
            self,
            code: int,
            body: bytes,
            content_type: str,
            extra_headers: Optional[List[Tuple[str, str]]] = None,
        ) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (extra_headers or []):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, code: int, obj: Dict[str, Any]) -> None:
            self._send_bytes(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def _handle_sse(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()

            last_cursor = ""
            last_heartbeat = time.monotonic()
            try:
                while not self.server.stop_event.is_set():
                    cur_cursor = compute_board_cursor(root, db_path=resolved_db)
                    if cur_cursor != last_cursor:
                        snap = collect_board_snapshot(root, db_path=resolved_db)
                        last_cursor = snap["cursor"]
                        chunk = f"event: snapshot\ndata: {json.dumps(snap, ensure_ascii=False)}\n\n".encode("utf-8")
                        self.wfile.write(chunk)
                        self.wfile.flush()
                        last_heartbeat = time.monotonic()
                    elif (time.monotonic() - last_heartbeat) >= 15.0:
                        self.wfile.write(b": heartbeat\n\n")
                        self.wfile.flush()
                        last_heartbeat = time.monotonic()
                    self.server.stop_event.wait(poll_sec)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                return

        def do_GET(self) -> None:
            if not self._check_host():
                self._send_json(403, {"error": "DNS rebinding blocked: invalid Host header"})
                return
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            q_tok = (qs.get("token") or [""])[0]

            if parsed.path.startswith("/assets/"):
                asset_name = parsed.path[len("/assets/"):].strip()
                mime = _ASSET_MIME_MAP.get(asset_name)
                if not mime:
                    self._send_json(404, {"error": "Asset not found"})
                    return
                asset_path = os.path.join(assets_dir, asset_name)
                if os.path.isfile(asset_path):
                    with open(asset_path, "rb") as f:
                        self._send_bytes(200, f.read(), mime)
                    return
                if asset_name in _OPTIONAL_PLUGIN_ASSETS:
                    self._send_bytes(200, b"/* optional plugin not installed */\n", mime)
                    return
                self._send_json(404, {"error": "Asset not found"})
                return

            if not self._is_authenticated(q_tok):
                self._send_json(401, {"error": "Unauthorized: missing or invalid session token"})
                return

            if parsed.path in ("/", "/index.html"):
                html_path = os.path.join(board_dir, "index.html")
                if not os.path.isfile(html_path):
                    self._send_json(500, {"error": "Board UI index.html missing"})
                    return
                with open(html_path, "r", encoding="utf-8") as f:
                    rendered = f.read().replace("{{NGP_API_TOKEN}}", tok)
                self._send_bytes(
                    200,
                    rendered.encode("utf-8"),
                    "text/html; charset=utf-8",
                    extra_headers=[("Set-Cookie", f"ngp_board_tok={tok}; HttpOnly; SameSite=Strict; Path=/")],
                )
                return

            if parsed.path == "/api/snapshot":
                snap = collect_board_snapshot(root, db_path=resolved_db)
                snap["brand_integrity"] = brand_check
                self._send_json(200, snap)
                return

            if parsed.path == "/api/events":
                self._handle_sse()
                return

            if parsed.path == "/api/artifact":
                rel_p = (qs.get("path") or [""])[0]
                code, payload = read_board_artifact(root, rel_p)
                self._send_json(code, payload)
                return

            ext_handler = _find_api_extension("GET", parsed.path)
            if ext_handler is not None:
                code, payload = ext_handler("GET", parsed.path, qs, {"project_root": root, "db_path": resolved_db})
                self._send_json(code, payload)
                return

            self._send_json(404, {"error": "Not found"})

        def do_POST(self) -> None:
            if not self._check_host():
                self._send_json(403, {"error": "DNS rebinding blocked: invalid Host header"})
                return
            if not self._check_origin():
                self._send_json(403, {"error": "CSRF blocked: invalid Origin header"})
                return
            hdr_tok = str(self.headers.get("X-NGP-Token") or "").strip()
            if not hdr_tok or not hmac.compare_digest(hdr_tok, tok):
                self._send_json(401, {"error": "Unauthorized: X-NGP-Token header required for mutations"})
                return

            length = int(self.headers.get("Content-Length") or 0)
            if length > _MAX_POST_BYTES:
                if length <= _MAX_DRAIN_BYTES:
                    remaining = length
                    while remaining > 0:
                        try:
                            chunk = self.rfile.read(min(remaining, 65536))
                        except _BENIGN_DISCONNECT_ERRORS:
                            break
                        if not chunk:
                            break
                        remaining -= len(chunk)
                self.close_connection = True
                self._send_bytes(
                    413,
                    json.dumps({"error": "Payload too large"}).encode("utf-8"),
                    "application/json; charset=utf-8",
                    extra_headers=[("Connection", "close")],
                )
                return
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                body = json.loads(raw.decode("utf-8", errors="replace")) if raw else {}
            except ValueError:
                self._send_json(400, {"error": "Invalid JSON"})
                return
            if not isinstance(body, dict):
                self._send_json(400, {"error": "JSON object expected"})
                return

            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/api/items":
                code, payload = create_board_item(root, body, db_path=resolved_db)
                self._send_json(code, payload)
                return

            if parsed.path == "/api/prompt-preview":
                from ngpowers.board.prompt_compiler import compile_item_prompt

                self._send_json(200, compile_item_prompt(root, body, db_path=resolved_db))
                return

            if parsed.path == "/api/tasks/bulk-transition":
                raw_ids = body.get("task_ids")
                task_ids = [str(x) for x in raw_ids] if isinstance(raw_ids, list) else []
                code, payload = bulk_transition_board_tasks(
                    root,
                    task_ids=task_ids,
                    to_status=str(body.get("to_status") or body.get("column") or ""),
                    db_path=resolved_db,
                )
                self._send_json(code, payload)
                return

            if parsed.path.startswith("/api/hypotheses/") and parsed.path.endswith("/move"):
                item_id = parsed.path[len("/api/hypotheses/"):-len("/move")].strip("/")
                code, payload = move_board_hypothesis(
                    root,
                    item_id=item_id,
                    to_target=str(body.get("to_status") or body.get("column") or ""),
                    allow_experiment=bool(body.get("allow_experiment", False)),
                    db_path=resolved_db,
                )
                self._send_json(code, payload)
                return

            if parsed.path.startswith("/api/tasks/") and parsed.path.endswith("/move"):
                task_id = parsed.path[len("/api/tasks/"):-len("/move")].strip("/")
                code, payload = move_board_task(
                    root,
                    task_id=task_id,
                    to_status=str(body.get("to_status") or body.get("column") or ""),
                    expected_version=body.get("expected_version"),
                    allow_experiment=bool(body.get("allow_experiment", False)),
                    track=str(body.get("track") or ""),
                    db_path=resolved_db,
                )
                self._send_json(code, payload)
                return

            ext_handler = _find_api_extension("POST", parsed.path)
            if ext_handler is not None:
                code, payload = ext_handler("POST", parsed.path, body, {"project_root": root, "db_path": resolved_db})
                self._send_json(code, payload)
                return

            self._send_json(404, {"error": "Not found"})

    server = _bind_server_with_fallback(
        norm_host,
        int(port),
        _BoardHandler,
        stop_event=stop_event,
        port_fallback=bool(port_fallback),
        port_range_end=int(port_range_end),
    )
    actual_port = server.server_address[1]
    url_host = f"[{norm_host}]" if ":" in norm_host else norm_host
    url = f"http://{url_host}:{actual_port}/?token={tok}"
    if write_runtime:
        write_board_runtime(root, norm_host, actual_port, url)
    return server, url, tok

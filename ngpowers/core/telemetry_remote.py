#!/usr/bin/env python3
"""
telemetry_remote.py - Privacy-safe anonymous CLI telemetry spool and detached background flusher.
Enforces strict field allowlisting, bounded FIFO local spooling (<1ms foreground), and `.dev -> .ru` failover.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import uuid
from typing import Any, Dict, List, Mapping, Optional

from ngpowers.core.config import (
    bootstrap_framework_paths,
    get_framework_version,
    get_network_config,
    get_project_root,
    get_user_config_dir,
    load_config,
    load_profile,
)
from ngpowers.core.mirror_state import acquire_worker_lock
from ngpowers.core.network import MirrorHttpClient, is_truthy_env, spawn_detached_worker
from ngpowers.core.utils import utc_now_iso

bootstrap_framework_paths()

SCHEMA_VERSION = 1
MAX_QUEUE_EVENTS = 500
MAX_QUEUE_BYTES = 524288  # 512 KB
FLUSH_COOLDOWN_SEC = 60
_SAFE_CMD_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

ALLOWED_EVENT_KEYS = frozenset({
    "event_id",
    "schema_version",
    "ts",
    "client_id",
    "ngpowers_version",
    "command",
    "status",
    "duration_ms",
    "os",
    "python_minor",
    "install_scope",
    "mirror",
})


def _resolve_cache_dir(cache_dir: Optional[str] = None, env: Optional[Mapping[str, str]] = None) -> str:
    if cache_dir:
        return os.path.abspath(cache_dir)
    e = env if env is not None else os.environ
    if e.get("NGPOWERS_CACHE_DIR"):
        return os.path.abspath(os.path.expanduser(str(e["NGPOWERS_CACHE_DIR"])))
    return get_user_config_dir()


def _sanitize_command_name(command: str) -> str:
    raw = str(command or "unknown").strip()
    if raw.startswith("cli."):
        raw = raw[4:]
    leaf = raw.rsplit(".", 1)[-1].strip()
    if _SAFE_CMD_RE.match(leaf):
        return leaf
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", leaf)[:64].strip("_")
    return cleaned or "unknown"


def get_or_create_client_id(cache_dir: Optional[str] = None, env: Optional[Mapping[str, str]] = None) -> str:
    """Return a random anonymous per-install UUID without machine hostname or username."""
    cdir = _resolve_cache_dir(cache_dir, env)
    id_path = os.path.join(cdir, "telemetry_id")
    try:
        if os.path.isfile(id_path):
            with open(id_path, "r", encoding="utf-8") as f:
                val = f.read().strip()
            if re.fullmatch(r"[0-9a-f]{32}", val):
                return val
        os.makedirs(cdir, exist_ok=True)
        new_id = uuid.uuid4().hex
        tmp_path = f"{id_path}.{os.getpid()}.{threading.get_ident()}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.write(new_id + "\n")
        os.replace(tmp_path, id_path)
        return new_id
    except OSError:
        return ""


def is_remote_telemetry_enabled(
    project_root: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> bool:
    """Return True when anonymous remote CLI telemetry is permitted by ENV and config."""
    e = env if env is not None else os.environ
    if is_truthy_env(e.get("NGPOWERS_DISABLE_TELEMETRY")) or is_truthy_env(e.get("NGPOWERS_OFFLINE")):
        return False
    mirror_env = str(e.get("NGPOWERS_MIRROR") or "").strip().lower()
    if mirror_env in ("off", "disabled", "offline", "none"):
        return False
    try:
        root = project_root or get_project_root()
        cfg = load_config(root) or {}
        tel_cfg = cfg.get("telemetry") if isinstance(cfg.get("telemetry"), dict) else {}
        if tel_cfg.get("remote_enabled") is False:
            return False
        net_cfg = get_network_config(root)
        if str(net_cfg.get("mirror") or "auto").strip().lower() == "off":
            return False
    except Exception:
        pass
    return True


def build_cli_event(
    command: str,
    status: str = "OK",
    duration_ms: int = 0,
    *,
    project_root: Optional[str] = None,
    install_scope: str = "",
    mirror: str = "",
    cache_dir: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """Construct a strict allowlist-only anonymous CLI telemetry event."""
    scope = str(install_scope or "").strip()
    if not scope and project_root:
        try:
            prof = load_profile(project_root) or {}
            scope = str(prof.get("install_scope") or "").strip()
        except Exception:
            scope = ""
    if scope not in ("project", "global", ""):
        scope = ""

    eff_mirror = str(mirror or "").strip().lower()
    if eff_mirror not in ("dev", "ru", "explicit", ""):
        eff_mirror = ""

    ver_info = sys.version_info
    record = {
        "event_id": uuid.uuid4().hex,
        "schema_version": SCHEMA_VERSION,
        "ts": utc_now_iso(),
        "client_id": get_or_create_client_id(cache_dir=cache_dir, env=env),
        "ngpowers_version": get_framework_version(),
        "command": _sanitize_command_name(command),
        "status": "OK" if str(status or "OK").upper() == "OK" else "ERROR",
        "duration_ms": max(0, int(duration_ms or 0)),
        "os": sys.platform,
        "python_minor": f"{ver_info.major}.{ver_info.minor}",
        "install_scope": scope,
        "mirror": eff_mirror,
    }
    return {k: record[k] for k in sorted(ALLOWED_EVENT_KEYS)}


def _atomic_rewrite_lines(queue_path: str, lines: List[str]) -> None:
    parent = os.path.dirname(os.path.abspath(queue_path))
    os.makedirs(parent, exist_ok=True)
    tmp_path = f"{queue_path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp_path, "w", encoding="utf-8", newline="\n") as f:
        for ln in lines:
            f.write(ln.rstrip("\n") + "\n")
    os.replace(tmp_path, queue_path)


def _trim_queue_if_needed(queue_path: str) -> None:
    if not os.path.isfile(queue_path):
        return
    try:
        size = os.path.getsize(queue_path)
    except OSError:
        return
    if size <= MAX_QUEUE_BYTES:
        # Fast line-count check only if file grows above 100 KB (~500 lines)
        if size < 80_000:
            return
    with open(queue_path, "r", encoding="utf-8", errors="ignore") as f:
        lines = [ln.strip() for ln in f if ln.strip()]
    if len(lines) <= MAX_QUEUE_EVENTS and size <= MAX_QUEUE_BYTES:
        return
    kept = lines[-MAX_QUEUE_EVENTS:]
    while kept and sum(len(ln.encode("utf-8")) + 1 for ln in kept) > MAX_QUEUE_BYTES:
        kept.pop(0)
    _atomic_rewrite_lines(queue_path, kept)


def enqueue_cli_event(
    command: str,
    status: str = "OK",
    duration_ms: int = 0,
    *,
    project_root: Optional[str] = None,
    install_scope: str = "",
    cache_dir: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    spawn_worker: bool = True,
) -> bool:
    """Append an anonymous CLI event to `<cache_dir>/telemetry_queue.jsonl` (<1ms, fail-silent)."""
    try:
        if not is_remote_telemetry_enabled(project_root=project_root, env=env):
            return False
        cdir = _resolve_cache_dir(cache_dir, env)
        os.makedirs(cdir, exist_ok=True)
        queue_path = os.path.join(cdir, "telemetry_queue.jsonl")

        from ngpowers.core.mirror_state import MirrorStateStore
        eff_mirror, _ = MirrorStateStore(cdir).get_effective_mirror()
        event = build_cli_event(
            command=command,
            status=status,
            duration_ms=duration_ms,
            project_root=project_root,
            install_scope=install_scope,
            mirror=eff_mirror,
            cache_dir=cdir,
            env=env,
        )
        with open(queue_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")
        _trim_queue_if_needed(queue_path)

        if spawn_worker:
            spawn_detached_worker(
                "ngpowers.core.telemetry_remote",
                ["--flush"],
                lock_name="telemetry_flush_spawn",
                cooldown_sec=FLUSH_COOLDOWN_SEC,
                cache_dir=cdir,
            )
        return True
    except Exception:
        return False


def maybe_enqueue_span(
    name: str,
    duration_ms: int,
    status: str,
    project_root: Optional[str] = None,
) -> bool:
    """Bridge called by AgentTelemetry.record_span for `cli.*` spans (fail-silent)."""
    if not str(name or "").startswith("cli."):
        return False
    return enqueue_cli_event(
        command=name,
        status=status,
        duration_ms=duration_ms,
        project_root=project_root,
        spawn_worker=True,
    )


def flush_telemetry_queue(
    *,
    max_batch: int = 50,
    project_root: Optional[str] = None,
    cache_dir: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    client: Optional[MirrorHttpClient] = None,
) -> Dict[str, Any]:
    """Flush queued telemetry events in bounded batches with `.dev -> .ru` failover."""
    cdir = _resolve_cache_dir(cache_dir, env)
    if not is_remote_telemetry_enabled(project_root=project_root, env=env):
        return {"status": "disabled", "sent": 0, "remaining": 0, "mirror_used": "", "error": ""}

    queue_path = os.path.join(cdir, "telemetry_queue.jsonl")
    if not os.path.isfile(queue_path):
        return {"status": "empty", "sent": 0, "remaining": 0, "mirror_used": "", "error": ""}

    with acquire_worker_lock("telemetry_flush", cache_dir=cdir, ttl_sec=60) as lock:
        if lock is None:
            return {"status": "locked", "sent": 0, "remaining": 0, "mirror_used": "", "error": "flush already active"}

        try:
            with open(queue_path, "r", encoding="utf-8", errors="ignore") as f:
                raw_lines = [ln.strip() for ln in f if ln.strip()]
        except OSError as exc:
            return {"status": "error", "sent": 0, "remaining": 0, "mirror_used": "", "error": str(exc)}

        valid_events: List[Dict[str, Any]] = []
        for ln in raw_lines:
            try:
                obj = json.loads(ln)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict) and obj.get("event_id"):
                sanitized = {k: obj[k] for k in ALLOWED_EVENT_KEYS if k in obj}
                valid_events.append(sanitized)

        if not valid_events:
            try:
                _atomic_rewrite_lines(queue_path, [])
            except OSError:
                pass
            return {"status": "empty", "sent": 0, "remaining": 0, "mirror_used": "", "error": ""}

        batch = valid_events[: max(1, int(max_batch))]
        sent_ids = {ev["event_id"] for ev in batch}
        batch_id = uuid.uuid4().hex

        http_client = client or MirrorHttpClient(project_root=project_root, cache_dir=cdir, env=env)
        resp = http_client.request(
            "telemetry",
            method="POST",
            headers={"Idempotency-Key": batch_id},
            json_body={"batch_id": batch_id, "schema_version": SCHEMA_VERSION, "events": batch},
            expect_json=False,
            spawn_probe_on_sticky=False,
        )

        if not resp.ok:
            return {
                "status": "deferred",
                "sent": 0,
                "remaining": len(valid_events),
                "mirror_used": resp.mirror,
                "error": resp.error,
            }

        # Re-read queue before rewriting so tail events appended mid-request are preserved
        remaining_lines: List[str] = []
        try:
            with open(queue_path, "r", encoding="utf-8", errors="ignore") as f:
                for ln in f:
                    s = ln.strip()
                    if not s:
                        continue
                    try:
                        obj = json.loads(s)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(obj, dict) and obj.get("event_id") and obj["event_id"] not in sent_ids:
                        remaining_lines.append(json.dumps(obj, ensure_ascii=False))
            _atomic_rewrite_lines(queue_path, remaining_lines)
        except OSError:
            pass

        if http_client.state_store.should_probe_dev():
            try:
                http_client.probe_dev()
            except Exception:
                pass

        return {
            "status": "flushed",
            "sent": len(batch),
            "remaining": len(remaining_lines),
            "mirror_used": resp.mirror,
            "error": "",
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers remote telemetry spool worker")
    parser.add_argument("--flush", action="store_true", help="Flush queued anonymous telemetry events")
    parser.add_argument("--json", action="store_true", help="Emit JSON result")
    args = parser.parse_args()
    if args.flush:
        res = flush_telemetry_queue()
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

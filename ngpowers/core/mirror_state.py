#!/usr/bin/env python3
"""
mirror_state.py - Atomic negative-cache, sticky-mirror TTL, and worker lockfile store
for NGPowers endpoint failover (`~/.config/ngpowers/mirror_state.json`).
"""

from __future__ import annotations

import copy
import json
import os
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Tuple

from ngpowers.core.config import get_user_config_dir

MIRROR_STATE_FILENAME = "mirror_state.json"
SCHEMA_VERSION = 1
DEFAULT_STICKY_TTL_HOURS = 12
DEFAULT_PROBE_INTERVAL_MINUTES = 60
DEFAULT_OFFLINE_BACKOFF_SECONDS = 300


def _utc_iso(ts: Optional[float] = None) -> str:
    val = time.time() if ts is None else float(ts)
    return datetime.fromtimestamp(val, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _default_state() -> Dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "active_mirror": "dev",
        "switched_at": 0.0,
        "expires_at": 0.0,
        "ttl_seconds": DEFAULT_STICKY_TTL_HOURS * 3600,
        "last_probe_at": 0.0,
        "next_probe_after": 0.0,
        "offline_until": 0.0,
        "consecutive_dev_failures": 0,
        "last_failure": None,
        "mirrors": {
            "dev": {"status": "unknown", "last_ok_at": None, "last_fail_at": None, "rtt_ms": None},
            "ru": {"status": "unknown", "last_ok_at": None, "last_fail_at": None, "rtt_ms": None},
        },
    }


def _atomic_write_text(target_path: str, content: str) -> bool:
    """Atomically write UTF-8 text via temp file + os.replace(); fails open on read-only FS."""
    try:
        parent = os.path.dirname(os.path.abspath(target_path))
        os.makedirs(parent, exist_ok=True)
        tmp_path = f"{target_path}.{os.getpid()}.{threading.get_ident()}.tmp"
        with open(tmp_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
        os.replace(tmp_path, target_path)
        return True
    except OSError:
        return False


def _atomic_write_json(target_path: str, payload: Dict[str, Any]) -> bool:
    return _atomic_write_text(target_path, json.dumps(payload, indent=2, ensure_ascii=False) + "\n")


class WorkerLock:
    """Context-managed exclusive lockfile preventing stampedes across concurrent CLI processes."""

    def __init__(self, lock_path: str):
        self.lock_path = lock_path
        self._released = False

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        try:
            if os.path.exists(self.lock_path):
                os.unlink(self.lock_path)
        except OSError:
            pass

    def __enter__(self) -> "WorkerLock":
        return self

    def __exit__(self, _exc_type, _exc, _tb) -> None:
        self.release()


def acquire_worker_lock(
    name: str,
    cache_dir: Optional[str] = None,
    ttl_sec: int = 60,
) -> Optional[WorkerLock]:
    """Try to acquire an exclusive single-flight lockfile, cleaning stale locks older than `ttl_sec`."""
    base_dir = os.path.abspath(cache_dir or get_user_config_dir())
    try:
        os.makedirs(base_dir, exist_ok=True)
    except OSError:
        return None

    lock_path = os.path.join(base_dir, f"{name}.lock")
    now = time.time()
    for attempt in range(2):
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            try:
                os.write(fd, f"{os.getpid()}\n{now:.3f}\n".encode("ascii", errors="ignore"))
            finally:
                os.close(fd)
            return WorkerLock(lock_path)
        except FileExistsError:
            if attempt == 0:
                try:
                    mtime = os.path.getmtime(lock_path)
                    if (now - mtime) > max(1, int(ttl_sec)):
                        os.unlink(lock_path)
                        continue
                except OSError:
                    pass
            return None
        except OSError:
            return None
    return None


def is_cooldown_active(
    name: str,
    cooldown_sec: int,
    cache_dir: Optional[str] = None,
    now: Optional[float] = None,
) -> bool:
    """Return True when a worker cooldown stamp exists within `cooldown_sec` seconds."""
    if cooldown_sec <= 0:
        return False
    base_dir = os.path.abspath(cache_dir or get_user_config_dir())
    stamp_path = os.path.join(base_dir, f"{name}.cooldown")
    try:
        with open(stamp_path, "r", encoding="utf-8") as f:
            ts = float(f.read().strip() or "0")
    except (OSError, ValueError):
        return False
    cur = time.time() if now is None else float(now)
    return (cur - ts) < float(cooldown_sec)


def touch_cooldown(
    name: str,
    cache_dir: Optional[str] = None,
    now: Optional[float] = None,
) -> bool:
    """Record current timestamp in `<cache_dir>/<name>.cooldown`."""
    base_dir = os.path.abspath(cache_dir or get_user_config_dir())
    stamp_path = os.path.join(base_dir, f"{name}.cooldown")
    cur = time.time() if now is None else float(now)
    return _atomic_write_text(stamp_path, f"{cur:.3f}\n")


class MirrorStateStore:
    """Persists sticky-mirror negative cache and probe cadence in `<cache_dir>/mirror_state.json`."""

    def __init__(self, cache_dir: Optional[str] = None):
        self.cache_dir = os.path.abspath(cache_dir or get_user_config_dir())
        self.state_path = os.path.join(self.cache_dir, MIRROR_STATE_FILENAME)

    def load(self) -> Dict[str, Any]:
        """Load mirror state from disk, recovering silently from missing or corrupt files."""
        base = _default_state()
        if not os.path.isfile(self.state_path):
            return base
        try:
            with open(self.state_path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if not isinstance(raw, dict):
                return base
        except (OSError, ValueError, json.JSONDecodeError):
            return base

        merged = copy.deepcopy(base)
        for key in (
            "schema_version",
            "active_mirror",
            "switched_at",
            "expires_at",
            "ttl_seconds",
            "last_probe_at",
            "next_probe_after",
            "offline_until",
            "consecutive_dev_failures",
            "last_failure",
        ):
            if key in raw:
                merged[key] = raw[key]

        if merged.get("active_mirror") not in ("dev", "ru"):
            merged["active_mirror"] = "dev"
        raw_mirrors = raw.get("mirrors")
        if isinstance(raw_mirrors, dict):
            for m_key in ("dev", "ru"):
                if isinstance(raw_mirrors.get(m_key), dict):
                    merged["mirrors"][m_key].update(raw_mirrors[m_key])
        return merged

    def save(self, state: Dict[str, Any]) -> bool:
        """Persist mirror state atomically."""
        payload = copy.deepcopy(state)
        payload["schema_version"] = SCHEMA_VERSION
        return _atomic_write_json(self.state_path, payload)

    def get_effective_mirror(self, now: Optional[float] = None) -> Tuple[str, str]:
        """Return `(mirror, reason)` respecting active sticky TTL before falling back to `dev`."""
        cur = time.time() if now is None else float(now)
        state = self.load()
        if state.get("active_mirror") == "ru" and cur < float(state.get("expires_at") or 0.0):
            return "ru", "sticky_cache"
        return "dev", "default"

    def is_offline_cooldown(self, now: Optional[float] = None) -> bool:
        """Return True when both mirrors recently failed and short offline cooldown is active."""
        cur = time.time() if now is None else float(now)
        state = self.load()
        return cur < float(state.get("offline_until") or 0.0)

    def should_probe_dev(self, now: Optional[float] = None) -> bool:
        """Return True when `.ru` is sticky and the periodic `.dev` probe interval has elapsed."""
        cur = time.time() if now is None else float(now)
        state = self.load()
        if state.get("active_mirror") != "ru":
            return False
        next_probe = float(state.get("next_probe_after") or 0.0)
        expires_at = float(state.get("expires_at") or 0.0)
        return cur >= next_probe or cur >= expires_at

    def record_success(
        self,
        mirror: str,
        rtt_ms: int = 0,
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Record a healthy response for `mirror`; restoring `dev` clears sticky failover."""
        cur = time.time() if now is None else float(now)
        norm_mirror = "ru" if mirror == "ru" else "dev"
        state = self.load()
        m_entry = state["mirrors"][norm_mirror]
        m_entry["status"] = "healthy"
        m_entry["last_ok_at"] = cur
        m_entry["rtt_ms"] = int(max(0, rtt_ms))

        if norm_mirror == "dev":
            state["active_mirror"] = "dev"
            state["switched_at"] = 0.0
            state["expires_at"] = 0.0
            state["last_probe_at"] = cur
            state["next_probe_after"] = 0.0
            state["offline_until"] = 0.0
            state["consecutive_dev_failures"] = 0
        else:
            state["offline_until"] = 0.0
        self.save(state)
        return state

    def record_failover_to_ru(
        self,
        service: str,
        reason: str,
        detail: str = "",
        rtt_ms: int = 0,
        ttl_hours: int = DEFAULT_STICKY_TTL_HOURS,
        probe_interval_min: int = DEFAULT_PROBE_INTERVAL_MINUTES,
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Promote `.ru` to sticky mirror when `.dev` failed and `.ru` succeeded."""
        cur = time.time() if now is None else float(now)
        clamped_ttl_hours = max(1, min(168, int(ttl_hours or DEFAULT_STICKY_TTL_HOURS)))
        ttl_sec = clamped_ttl_hours * 3600
        probe_sec = max(60, int(probe_interval_min or DEFAULT_PROBE_INTERVAL_MINUTES) * 60)

        state = self.load()
        state["active_mirror"] = "ru"
        state["switched_at"] = cur
        state["expires_at"] = cur + ttl_sec
        state["ttl_seconds"] = ttl_sec
        state["last_probe_at"] = cur
        state["next_probe_after"] = cur + probe_sec
        state["offline_until"] = 0.0
        state["consecutive_dev_failures"] = int(state.get("consecutive_dev_failures") or 0) + 1
        state["last_failure"] = {
            "mirror": "dev",
            "service": str(service or ""),
            "reason": str(reason or "unknown"),
            "detail": str(detail or "")[:240],
            "at": _utc_iso(cur),
        }
        state["mirrors"]["dev"]["status"] = "unhealthy"
        state["mirrors"]["dev"]["last_fail_at"] = cur
        state["mirrors"]["dev"]["rtt_ms"] = None
        state["mirrors"]["ru"]["status"] = "healthy"
        state["mirrors"]["ru"]["last_ok_at"] = cur
        state["mirrors"]["ru"]["rtt_ms"] = int(max(0, rtt_ms))
        self.save(state)
        return state

    def record_dev_probe_failure(
        self,
        reason: str,
        detail: str = "",
        probe_interval_min: int = DEFAULT_PROBE_INTERVAL_MINUTES,
        ttl_hours: int = DEFAULT_STICKY_TTL_HOURS,
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Extend the next `.dev` probe timestamp when `.dev` remains unavailable."""
        cur = time.time() if now is None else float(now)
        probe_sec = max(60, int(probe_interval_min or DEFAULT_PROBE_INTERVAL_MINUTES) * 60)
        ttl_sec = max(1, min(168, int(ttl_hours or DEFAULT_STICKY_TTL_HOURS))) * 3600

        state = self.load()
        state["active_mirror"] = "ru"
        state["last_probe_at"] = cur
        state["next_probe_after"] = cur + probe_sec
        if cur >= float(state.get("expires_at") or 0.0):
            state["expires_at"] = cur + ttl_sec
            state["ttl_seconds"] = ttl_sec
        state["consecutive_dev_failures"] = int(state.get("consecutive_dev_failures") or 0) + 1
        state["last_failure"] = {
            "mirror": "dev",
            "service": "probe",
            "reason": str(reason or "unknown"),
            "detail": str(detail or "")[:240],
            "at": _utc_iso(cur),
        }
        state["mirrors"]["dev"]["status"] = "unhealthy"
        state["mirrors"]["dev"]["last_fail_at"] = cur
        state["mirrors"]["dev"]["rtt_ms"] = None
        self.save(state)
        return state

    def record_offline(
        self,
        service: str,
        reason: str,
        detail: str = "",
        backoff_sec: int = DEFAULT_OFFLINE_BACKOFF_SECONDS,
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Record short offline cooldown when both `.dev` and `.ru` fail (no 12h `.ru` lock-in)."""
        cur = time.time() if now is None else float(now)
        cooldown = max(10, int(backoff_sec or DEFAULT_OFFLINE_BACKOFF_SECONDS))
        state = self.load()
        state["offline_until"] = cur + cooldown
        state["last_failure"] = {
            "mirror": "both",
            "service": str(service or ""),
            "reason": str(reason or "offline"),
            "detail": str(detail or "")[:240],
            "at": _utc_iso(cur),
        }
        state["mirrors"]["dev"]["status"] = "unhealthy"
        state["mirrors"]["dev"]["last_fail_at"] = cur
        state["mirrors"]["ru"]["status"] = "unhealthy"
        state["mirrors"]["ru"]["last_fail_at"] = cur
        self.save(state)
        return state

    def reset(self) -> bool:
        """Clear persisted sticky-mirror cache back to default `.dev` primary."""
        try:
            if os.path.isfile(self.state_path):
                os.unlink(self.state_path)
            return True
        except OSError:
            return False

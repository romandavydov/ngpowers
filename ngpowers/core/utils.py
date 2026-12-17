#!/usr/bin/env python3
"""Shared stdlib-only core utilities for timestamps, ISO parsing, and safe subprocesses."""

from __future__ import annotations

import subprocess
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Sequence, Tuple


def utc_now_iso() -> str:
    """Return current UTC timestamp in canonical ISO-8601 format (`YYYY-MM-DDTHH:MM:SSZ`)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso_dt(value: Any) -> Optional[datetime]:
    """Parse an ISO-8601 date/time string into a timezone-aware UTC datetime, or None."""
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(raw, fmt)
                break
            except ValueError:
                dt = None  # type: ignore[assignment]
        if dt is None:
            return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def run_subprocess(
    cmd: Sequence[str],
    cwd: Optional[str] = None,
    timeout: Optional[int] = None,
    env: Optional[Dict[str, str]] = None,
) -> Tuple[bool, str, str]:
    """Execute a subprocess safely with `shell=False` and UTF-8 output decoding."""
    try:
        proc = subprocess.run(
            list(cmd),
            cwd=cwd,
            timeout=timeout,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
        )
        return (
            proc.returncode == 0,
            (proc.stdout or "").rstrip(),
            (proc.stderr or "").rstrip(),
        )
    except subprocess.TimeoutExpired:
        return False, "", f"Command timed out after {timeout}s"
    except OSError as exc:
        return False, "", str(exc)

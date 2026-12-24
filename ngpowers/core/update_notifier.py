#!/usr/bin/env python3
"""
update_notifier.py - Non-blocking 24h cached CLI Update Notifier for NGPowers.
Fetches version manifest in a detached background worker via `.dev -> .ru` failover
and prints at most one line to interactive human `stderr` (never `stdout`, CI, `--json`, or agents).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import time
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

from ngpowers.core.config import (
    bootstrap_framework_paths,
    get_framework_version,
    get_network_config,
    get_project_root,
    get_updates_config,
    get_user_config_dir,
)
from ngpowers.core.mirror_state import acquire_worker_lock
from ngpowers.core.network import MirrorHttpClient, is_truthy_env, rewrite_mirror_url, spawn_detached_worker

bootstrap_framework_paths()

UPDATE_STATE_FILENAME = "update_state.json"
SCHEMA_VERSION = 1
DEFAULT_CHECK_INTERVAL_HOURS = 24
NOTICE_REPEAT_INTERVAL_SEC = 86400
_SEMVER_PARSE_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")

MACHINE_COMMANDS = frozenset({
    "help",
    "version",
    "agy-hooks",
    "mcp",
    "mcp-server",
    "run-compact",
    "network",
    "mirror",
    "state",
    "context-slice",
    "telemetry",
    "agent-telemetry",
    "hydrate",
    "hydrate-state",
    "triage-go",
    "triage-rust",
    "triage-csharp",
    "triage-python",
    "triage-frontend",
    "triage-qa",
    "triage-db",
    "triage-security",
})

CI_ENV_KEYS = (
    "CI",
    "GITHUB_ACTIONS",
    "GITLAB_CI",
    "JENKINS_URL",
    "BUILDKITE",
    "TF_BUILD",
    "NGPOWERS_AGENT",
    "NGPOWERS_NON_INTERACTIVE",
)

_MACHINE_FLAGS = frozenset({
    "--json",
    "--quiet",
    "-q",
    "-h",
    "--help",
    "--help-all",
    "-V",
    "--version",
    "--format=json",
    "--format=sarif",
})


def _resolve_cache_dir(cache_dir: Optional[str] = None, env: Optional[Mapping[str, str]] = None) -> str:
    if cache_dir:
        return os.path.abspath(cache_dir)
    e = env if env is not None else os.environ
    if e.get("NGPOWERS_CACHE_DIR"):
        return os.path.abspath(os.path.expanduser(str(e["NGPOWERS_CACHE_DIR"])))
    return get_user_config_dir()


def parse_semver(version_str: str) -> Optional[Tuple[int, int, int, int, str]]:
    """Parse SemVer into a sortable tuple where stable releases outrank prereleases."""
    clean = str(version_str or "").strip().lstrip("vV")
    m = _SEMVER_PARSE_RE.match(clean)
    if not m:
        return None
    major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
    pre = m.group(4) or ""
    is_stable = 1 if not pre else 0
    return (major, minor, patch, is_stable, pre)


def is_newer_version(latest: str, current: str) -> bool:
    """Return True when `latest` is strictly newer than `current`."""
    p_latest = parse_semver(latest)
    p_current = parse_semver(current)
    if p_latest is None or p_current is None:
        return False
    return p_latest > p_current


def _load_update_state(cache_dir: str) -> Dict[str, Any]:
    path = os.path.join(cache_dir, UPDATE_STATE_FILENAME)
    base: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "checked_at": 0.0,
        "latest_version": "",
        "release_url": "",
        "last_notified_at": 0.0,
        "mirror": "",
        "error": "",
    }
    if not os.path.isfile(path):
        return base
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            base.update({k: raw[k] for k in base if k in raw})
    except (OSError, ValueError, json.JSONDecodeError):
        pass
    return base


def _save_update_state(cache_dir: str, state: Dict[str, Any]) -> bool:
    path = os.path.join(cache_dir, UPDATE_STATE_FILENAME)
    try:
        os.makedirs(cache_dir, exist_ok=True)
        tmp_path = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
        payload = dict(state)
        payload["schema_version"] = SCHEMA_VERSION
        with open(tmp_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
        os.replace(tmp_path, path)
        return True
    except OSError:
        return False


def _is_ci_or_agent_env(env: Mapping[str, str]) -> bool:
    for key in CI_ENV_KEYS:
        val = str(env.get(key) or "").strip().lower()
        if val and val not in ("0", "false", "no", "off"):
            return True
    return False


def _is_notifier_enabled(project_root: Optional[str], env: Mapping[str, str]) -> bool:
    if (
        is_truthy_env(env.get("NGPOWERS_DISABLE_UPDATE_NOTIFIER"))
        or is_truthy_env(env.get("NO_UPDATE_NOTIFIER"))
        or is_truthy_env(env.get("NGPOWERS_OFFLINE"))
    ):
        return False
    mirror_env = str(env.get("NGPOWERS_MIRROR") or "").strip().lower()
    if mirror_env in ("off", "disabled", "offline", "none"):
        return False
    try:
        root = project_root or get_project_root()
        upd_cfg = get_updates_config(root)
        if upd_cfg.get("notifier_enabled") is False:
            return False
        net_cfg = get_network_config(root)
        if str(net_cfg.get("mirror") or "auto").strip().lower() == "off":
            return False
    except Exception:
        pass
    return True


def should_display_update_notice(
    argv: Sequence[str],
    *,
    is_tty_stdout: Optional[bool] = None,
    is_tty_stderr: Optional[bool] = None,
    env: Optional[Mapping[str, str]] = None,
    project_root: Optional[str] = None,
) -> bool:
    """Return True strictly for interactive human CLI sessions (never in CI, --json, --help, or agent hooks)."""
    e = env if env is not None else os.environ
    if not _is_notifier_enabled(project_root, e):
        return False
    if _is_ci_or_agent_env(e):
        return False

    tty_out = sys.stdout.isatty() if is_tty_stdout is None else bool(is_tty_stdout)
    tty_err = sys.stderr.isatty() if is_tty_stderr is None else bool(is_tty_stderr)
    if not (tty_out and tty_err):
        return False

    args = [str(a) for a in (argv or [])]
    if not args:
        return False
    for idx, tok in enumerate(args):
        low = tok.lower()
        if low in _MACHINE_FLAGS:
            return False
        if low == "--format" and idx + 1 < len(args) and args[idx + 1].lower() in ("json", "sarif"):
            return False

    first_cmd = next((a.lower() for a in args if not a.startswith("-")), "")
    if not first_cmd or first_cmd in MACHINE_COMMANDS:
        return False
    return True


def check_updates_now(
    *,
    force: bool = False,
    project_root: Optional[str] = None,
    cache_dir: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    client: Optional[MirrorHttpClient] = None,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Check the updates manifest synchronously (used by detached worker or explicit `--check-update`)."""
    e = env if env is not None else os.environ
    cdir = _resolve_cache_dir(cache_dir, e)
    cur_ts = time.time() if now is None else float(now)
    current_ver = get_framework_version()

    if not force and not _is_notifier_enabled(project_root, e):
        return {
            "status": "disabled",
            "current_version": current_ver,
            "latest_version": "",
            "update_available": False,
            "release_url": "",
            "mirror": "",
            "checked_at": 0.0,
            "error": "",
        }

    state = _load_update_state(cdir)
    try:
        interval_hours = max(1, int(get_updates_config(project_root).get("check_interval_hours") or DEFAULT_CHECK_INTERVAL_HOURS))
    except Exception:
        interval_hours = DEFAULT_CHECK_INTERVAL_HOURS

    if not force and (cur_ts - float(state.get("checked_at") or 0.0)) < (interval_hours * 3600):
        latest = str(state.get("latest_version") or "")
        return {
            "status": "cached",
            "current_version": current_ver,
            "latest_version": latest,
            "update_available": is_newer_version(latest, current_ver),
            "release_url": str(state.get("release_url") or ""),
            "mirror": str(state.get("mirror") or ""),
            "checked_at": float(state.get("checked_at") or 0.0),
            "error": "",
        }

    http_client = client or MirrorHttpClient(project_root=project_root, cache_dir=cdir, env=e)
    resp = http_client.request(
        "updates",
        method="GET",
        expect_json=True,
        allow_offline_cooldown_bypass=force,
        spawn_probe_on_sticky=False,
        now=cur_ts,
    )

    if not resp.ok or not isinstance(resp.json_data, dict):
        state["checked_at"] = cur_ts
        state["error"] = resp.error or f"HTTP {resp.status_code}"
        _save_update_state(cdir, state)
        return {
            "status": "error",
            "current_version": current_ver,
            "latest_version": str(state.get("latest_version") or ""),
            "update_available": is_newer_version(str(state.get("latest_version") or ""), current_ver),
            "release_url": str(state.get("release_url") or ""),
            "mirror": resp.mirror,
            "checked_at": cur_ts,
            "error": state["error"],
        }

    latest_ver = str(resp.json_data.get("latest_version") or "").strip().lstrip("vV")
    raw_rel_url = str(resp.json_data.get("release_url") or "").strip()
    rel_url = rewrite_mirror_url(raw_rel_url, resp.mirror) if resp.mirror in ("dev", "ru") else raw_rel_url

    state["checked_at"] = cur_ts
    state["latest_version"] = latest_ver
    state["release_url"] = rel_url
    state["mirror"] = resp.mirror
    state["error"] = ""
    _save_update_state(cdir, state)

    return {
        "status": "ok",
        "current_version": current_ver,
        "latest_version": latest_ver,
        "update_available": is_newer_version(latest_ver, current_ver),
        "release_url": rel_url,
        "mirror": resp.mirror,
        "checked_at": cur_ts,
        "error": "",
    }


def maybe_notify_and_refresh(
    argv: Sequence[str],
    *,
    project_root: Optional[str] = None,
    cache_dir: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    stderr_stream: Optional[Any] = None,
    is_tty_stdout: Optional[bool] = None,
    is_tty_stderr: Optional[bool] = None,
    now: Optional[float] = None,
) -> Optional[str]:
    """Read cached update notice (<2ms) and spawn background check if stale; prints strictly to stderr."""
    try:
        e = env if env is not None else os.environ
        if not should_display_update_notice(
            argv,
            is_tty_stdout=is_tty_stdout,
            is_tty_stderr=is_tty_stderr,
            env=e,
            project_root=project_root,
        ):
            return None

        cdir = _resolve_cache_dir(cache_dir, e)
        cur_ts = time.time() if now is None else float(now)
        state = _load_update_state(cdir)
        try:
            interval_hours = max(1, int(get_updates_config(project_root).get("check_interval_hours") or DEFAULT_CHECK_INTERVAL_HOURS))
        except Exception:
            interval_hours = DEFAULT_CHECK_INTERVAL_HOURS

        if (cur_ts - float(state.get("checked_at") or 0.0)) >= (interval_hours * 3600):
            spawn_detached_worker(
                "ngpowers.core.update_notifier",
                ["--check"],
                lock_name="update_check_spawn",
                cooldown_sec=300,
                cache_dir=cdir,
            )

        current_ver = get_framework_version()
        latest_ver = str(state.get("latest_version") or "").strip()
        if not is_newer_version(latest_ver, current_ver):
            return None
        if (cur_ts - float(state.get("last_notified_at") or 0.0)) < NOTICE_REPEAT_INTERVAL_SEC:
            return None

        msg = f"[ngpowers] Update available: {current_ver} -> {latest_ver} (run 'uv tool upgrade ngpowers' or 'ngpowers update')"
        target_err = stderr_stream if stderr_stream is not None else sys.stderr
        target_err.write(msg + "\n")
        state["last_notified_at"] = cur_ts
        _save_update_state(cdir, state)
        return msg
    except Exception:
        return None


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers non-blocking update check worker")
    parser.add_argument("--check", action="store_true", help="Fetch latest version manifest and update local cache")
    parser.add_argument("--force", action="store_true", help="Ignore cached interval and offline cooldown")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()
    if args.check:
        with acquire_worker_lock("update_check", ttl_sec=60) as lock:
            if lock is None and not args.force:
                res = {"status": "locked", "update_available": False}
            else:
                res = check_updates_now(force=args.force)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

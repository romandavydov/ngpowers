#!/usr/bin/env python3
"""
telemetry_remote.py - Privacy-safe anonymous CLI telemetry spool and detached background flusher.
Conforms to SSOT v1 (`ngpowers/contracts/telemetry/telemetry-v1.schema.json`):
strict field allowlisting, privacy-safe error taxonomy, bounded FIFO local spooling (<1ms foreground),
symmetric local/remote opt-out gates (0 network requests on opt-out), and `.dev -> .ru` failover.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import sys
import threading
import uuid
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Set, Tuple

from ngpowers.core.config import (
    bootstrap_framework_paths,
    get_framework_root,
    get_framework_version,
    get_network_config,
    get_project_root,
    get_user_config_dir,
    load_user_network_config,
    load_user_telemetry_config,
    _read_raw_project_config,
    load_profile,
)
from ngpowers.core.mirror_state import MirrorStateStore, acquire_worker_lock
from ngpowers.core.network import EndpointResolver, MirrorHttpClient, is_truthy_env, spawn_detached_worker
from ngpowers.core.utils import utc_now_iso

bootstrap_framework_paths()

SCHEMA_VERSION = 1
MAX_QUEUE_EVENTS = 500
MAX_QUEUE_BYTES = 524288  # 512 KB
FLUSH_COOLDOWN_SEC = 60
MAX_DURATION_MS = 86_400_000

NOTICE_MARKER_FILENAME = "telemetry_notice_shown"

_FALSY_VALUES = frozenset({"0", "false", "off", "no"})
_OFF_MIRROR_VALUES = frozenset({"off", "disabled", "disable", "offline", "none"})
_CI_ENV_KEYS = (
    "CI",
    "GITHUB_ACTIONS",
    "GITLAB_CI",
    "JENKINS_URL",
    "BUILDKITE",
    "TF_BUILD",
)

_SAFE_IDENT_RE = re.compile(r"^[a-z0-9][a-z0-9_.:-]{0,63}$")
_SAFE_EVENT_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{8,64}$")
_SAFE_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_SAFE_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_SAFE_PY_MINOR_RE = re.compile(r"^[0-9]{1,2}\.[0-9]{1,2}$")
_SAFE_SEMVER_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+([+-][a-zA-Z0-9.-]{1,32})?$")
_FORBIDDEN_VALUE_RE = re.compile(
    r"(/|\\|\.\.|@|\s|sk-|ghp_|github_pat_|glpat-|atbb|bearer|token=|secret|password|traceback|(?:\d{1,3}\.){3}\d{1,3})",
    re.IGNORECASE,
)

ALLOWED_EVENT_TYPES = frozenset({
    "command_run",
    "install_init",
    "doctor_check",
    "profile_configured",
    "flow_start",
    "flow_complete",
    "task_close",
    "gate_check",
    "skill_run",
    "observe_run",
    "discovery_action",
    "uninstall",
})

ALLOWED_CONNECTOR_TYPES = frozenset({
    "prometheus",
    "grafana",
    "loki",
    "opensearch",
    "sentry",
    "clickhouse",
    "alertmanager",
    "datadog",
    "posthog",
    "zabbix",
    "traces",
    "tracker",
    "http_json",
    "custom_pipe",
    "files",
    "commands",
    "internal",
})

ALLOWED_DISCOVERY_ACTIONS = frozenset({
    "setup",
    "ingest_signals",
    "opp_add",
    "backlog_add",
    "prioritize",
    "approve",
    "promote",
    "outcome_review",
})

_DISCOVERY_ACTION_ALIASES: Dict[str, str] = {
    "ingest-signals": "ingest_signals",
    "opp-add": "opp_add",
    "add": "backlog_add",
    "outcome-review": "outcome_review",
}

ALLOWED_OS = frozenset({"windows", "macos", "linux", "other"})
ALLOWED_CHANNELS = frozenset({"git", "pypi", "local", "unknown"})
ALLOWED_TASK_OUTCOMES = frozenset({"completed", "incomplete"})
ALLOWED_GATE_OUTCOMES = frozenset({"pass", "fail", "bypass"})
ALLOWED_PHASES = frozenset({"p-1", "p0", "p1", "p2", "p3", "p4", "pslc"})
ALLOWED_MODES = frozenset({"full_sdd", "lite", "fast_track", "epic_slice", "hotfix", "pslc"})

ALLOWED_ERROR_CATEGORIES = frozenset({
    "config_error",
    "validation_error",
    "gate_failed",
    "git_error",
    "worktree_error",
    "spec_drift",
    "test_failure",
    "coverage_failure",
    "security_scan_failed",
    "dependency_error",
    "environment_error",
    "network_error",
    "io_error",
    "timeout_error",
    "cli_usage_error",
    "internal_error",
    "user_aborted",
    "unknown_error",
})

CANONICAL_ERROR_CODES: Dict[str, str] = {
    "config_missing": "config_error",
    "config_invalid": "config_error",
    "config_parse_failed": "config_error",
    "config_key_invalid": "config_error",
    "validation_failed": "validation_error",
    "schema_invalid": "validation_error",
    "contract_mismatch": "validation_error",
    "gate_blocked": "gate_failed",
    "verify_failed": "gate_failed",
    "handoff_incomplete": "gate_failed",
    "honesty_violation": "gate_failed",
    "git_command_failed": "git_error",
    "git_merge_conflict": "git_error",
    "git_dirty_tree": "git_error",
    "git_not_repo": "git_error",
    "worktree_spawn_failed": "worktree_error",
    "worktree_merge_failed": "worktree_error",
    "worktree_overlap": "worktree_error",
    "worktree_missing": "worktree_error",
    "verify_spec_drift": "spec_drift",
    "spec_missing": "spec_drift",
    "spec_invalid": "spec_drift",
    "spec_overwrite_blocked": "gate_failed",
    "sync_spec_source_missing": "cli_usage_error",
    "tests_failed": "test_failure",
    "test_honesty_failed": "test_failure",
    "db_migration_unsafe": "gate_failed",
    "db_migrations_empty": "validation_error",
    "coverage_below_threshold": "coverage_failure",
    "diff_coverage_below_threshold": "coverage_failure",
    "owasp_finding_blocking": "security_scan_failed",
    "secret_detected": "security_scan_failed",
    "dependency_missing": "dependency_error",
    "import_failed": "dependency_error",
    "env_doctor_failed": "environment_error",
    "runtime_version_unsupported": "environment_error",
    "toolchain_missing": "environment_error",
    "network_unreachable": "network_error",
    "dns_failed": "network_error",
    "tls_failed": "network_error",
    "http_upstream_error": "network_error",
    "connector_unreachable": "network_error",
    "connector_tls_failed": "network_error",
    "connector_auth_failed": "config_error",
    "connector_config_invalid": "config_error",
    "connector_query_failed": "validation_error",
    "connector_timeout": "timeout_error",
    "release_auth_failed": "config_error",
    "release_config_invalid": "config_error",
    "release_provider_error": "network_error",
    "release_timeout": "timeout_error",
    "release_hitl_required": "gate_failed",
    "release_verdict_invalid": "validation_error",
    "release_rollback_failed": "gate_failed",
    "file_not_found": "io_error",
    "permission_denied": "io_error",
    "io_failed": "io_error",
    "sqlite_busy": "io_error",
    "board_port_unavailable": "io_error",
    "board_driver_config_invalid": "config_error",
    "board_discovery_disabled": "validation_error",
    "board_kill_switch_active": "gate_failed",
    "board_dependency_blocked": "gate_failed",
    "board_pol_prod_001_blocked": "gate_failed",
    "board_workflow_transition_invalid": "validation_error",
    "prompt_already_answered": "validation_error",
    "prompt_not_found": "validation_error",
    "operation_timeout": "timeout_error",
    "cli_usage_error": "cli_usage_error",
    "cli_unknown_command": "cli_usage_error",
    "cli_exit_nonzero": "cli_usage_error",
    "unclassified_error": "internal_error",
    "archive_failed": "internal_error",
    "fast_track_close_failed": "internal_error",
    "hotfix_close_failed": "internal_error",
    "task_cancelled": "user_aborted",
    "keyboard_interrupt": "user_aborted",
    "unknown_error": "unknown_error",
}

DEFAULT_ERROR_CODE_BY_CATEGORY: Dict[str, str] = {
    "config_error": "config_invalid",
    "validation_error": "validation_failed",
    "gate_failed": "gate_blocked",
    "git_error": "git_command_failed",
    "worktree_error": "worktree_missing",
    "spec_drift": "spec_invalid",
    "test_failure": "tests_failed",
    "coverage_failure": "coverage_below_threshold",
    "security_scan_failed": "owasp_finding_blocking",
    "dependency_error": "dependency_missing",
    "environment_error": "env_doctor_failed",
    "network_error": "network_unreachable",
    "io_error": "io_failed",
    "timeout_error": "operation_timeout",
    "cli_usage_error": "cli_usage_error",
    "internal_error": "unclassified_error",
    "user_aborted": "task_cancelled",
    "unknown_error": "unknown_error",
}

ALLOWED_EVENT_KEYS = frozenset({
    "event_id",
    "occurred_at",
    "event_type",
    "command",
    "skill",
    "preset",
    "ide",
    "os",
    "app_version",
    "project_hash",
    "task_outcome",
    "error_category",
    "error_code",
    "exit_code",
    "duration_ms",
    "channel",
    "is_dev",
    "gate_name",
    "gate_outcome",
    "rework_iteration",
    "context_budget_pct",
    "previous_preset",
    "phase",
    "mode",
    "python_minor",
    "connector_type",
    "discovery_action",
})

FALLBACK_ERROR: Tuple[str, str] = ("internal_error", "unclassified_error")

_OPT_OUT_ENV_VARS = [
    "NGPOWERS_TELEMETRY=0",
    "NGPOWERS_DISABLE_TELEMETRY=1",
    "NGPOWERS_LOCAL_TELEMETRY=0|1",
    "NGPOWERS_REMOTE_TELEMETRY=0|1",
    "NGPOWERS_OFFLINE=1",
    "NGPOWERS_MIRROR=auto|dev|ru|off",
    "DO_NOT_TRACK=1",
    "CI=true",
    "GITHUB_ACTIONS=true",
    "GITLAB_CI=true",
    "JENKINS_URL",
    "BUILDKITE=true",
    "TF_BUILD=True",
]

_OPT_OUT_CONFIG_KEYS = [
    "telemetry.enabled=false",
    "telemetry.local_enabled=false",
    "telemetry.remote_enabled=false",
    "network.mirror=off",
]

_builtin_skills_cache: Optional[FrozenSet[str]] = None
_emitted_tls = threading.local()


def mark_cli_telemetry_emitted(kind: str) -> None:
    """Record that the active CLI module already emitted a specialized telemetry event."""
    kinds: Optional[Set[str]] = getattr(_emitted_tls, "kinds", None)
    if kinds is None:
        kinds = set()
        _emitted_tls.kinds = kinds
    kinds.add(str(kind))


def consume_cli_telemetry_emitted() -> Set[str]:
    """Return and clear the set of specialized telemetry events emitted during the current call."""
    kinds: Optional[Set[str]] = getattr(_emitted_tls, "kinds", None)
    out = set(kinds) if kinds else set()
    _emitted_tls.kinds = set()
    return out


def set_last_cli_error_code(error_code: Optional[str]) -> None:
    """Record a canonical error code emitted by the active CLI module before exiting."""
    _emitted_tls.last_error_code = str(error_code).strip().lower() if error_code else None


def consume_last_cli_error_code() -> Optional[str]:
    """Return and clear the last canonical error code recorded by the active CLI module."""
    val = getattr(_emitted_tls, "last_error_code", None)
    _emitted_tls.last_error_code = None
    return val if isinstance(val, str) and val else None


def _get_builtin_skill_names() -> FrozenSet[str]:
    """Load the allowlist of built-in framework skill identifiers (fail-open to empty set)."""
    global _builtin_skills_cache
    if _builtin_skills_cache is not None:
        return _builtin_skills_cache
    try:
        from ngpowers.cli.profile_manager import load_skill_catalog
        catalog = load_skill_catalog(get_framework_root()) or {}
        _builtin_skills_cache = frozenset(
            str(name).strip().lower()
            for name in catalog.keys()
            if str(name).strip() and not _FORBIDDEN_VALUE_RE.search(str(name))
        )
    except Exception:
        _builtin_skills_cache = frozenset()
    return _builtin_skills_cache


def _is_falsy_env(value: Optional[str]) -> bool:
    return value is not None and str(value).strip().lower() in _FALSY_VALUES


def _resolve_cache_dir(cache_dir: Optional[str] = None, env: Optional[Mapping[str, str]] = None) -> str:
    if cache_dir:
        return os.path.abspath(cache_dir)
    e = env if env is not None else os.environ
    if e.get("NGPOWERS_CACHE_DIR"):
        return os.path.abspath(os.path.expanduser(str(e["NGPOWERS_CACHE_DIR"])))
    return get_user_config_dir(env=dict(e) if isinstance(e, Mapping) else None)


def _write_private_file(target_path: str, content: str) -> bool:
    """Atomically write UTF-8 text with 0o600 permissions; fail-silent on read-only/broken FS."""
    tmp_path = f"{target_path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        parent = os.path.dirname(os.path.abspath(target_path))
        os.makedirs(parent, exist_ok=True)
        fd = os.open(tmp_path, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                f.write(content)
        except Exception:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            return False
        os.replace(tmp_path, target_path)
        return True
    except OSError:
        try:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
        except OSError:
            pass
        return False


def _append_private_line(target_path: str, line: str) -> bool:
    """Append a single JSONL line creating the file with 0o600 permissions when absent."""
    try:
        parent = os.path.dirname(os.path.abspath(target_path))
        os.makedirs(parent, exist_ok=True)
        fd = os.open(target_path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8", newline="\n") as f:
            f.write(line.rstrip("\n") + "\n")
        return True
    except OSError:
        return False


def _sanitize_identifier(raw: Any) -> Optional[str]:
    """Validate and normalize a safe identifier; reject paths, secrets, emails, IPs, and whitespace."""
    if raw is None:
        return None
    text = str(raw).strip().lower()
    if not text:
        return None
    if text.startswith("cli."):
        text = text[4:]
    if _FORBIDDEN_VALUE_RE.search(text):
        return None
    if len(text) > 64:
        return None
    if _SAFE_IDENT_RE.match(text):
        return text
    return None


def _sanitize_skill_name(raw: Any) -> Optional[str]:
    """Allow only built-in framework skill names so custom/private skill names never leave the machine."""
    ident = _sanitize_identifier(raw)
    if not ident:
        return None
    allowed = _get_builtin_skill_names()
    if allowed and ident not in allowed:
        return None
    return ident if ident.startswith("ngpowers-") or ident in allowed else None


def _normalize_mode(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    key = str(raw).strip().lower().replace("-", "_")
    if key in ALLOWED_MODES:
        return key
    if key.startswith("pslc"):
        return "pslc"
    return None


def _normalize_phase(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    key = str(raw).strip().lower()
    return key if key in ALLOWED_PHASES else None


def normalize_os(platform_name: Optional[str] = None) -> str:
    """Map Python `sys.platform` values to SSOT v1 `os` enum."""
    raw = str(platform_name if platform_name is not None else sys.platform).strip().lower()
    if raw.startswith("win"):
        return "windows"
    if raw == "darwin" or raw.startswith("mac"):
        return "macos"
    if raw.startswith("linux"):
        return "linux"
    return "other"


def detect_channel(project_root: Optional[str] = None) -> str:
    """Detect distribution channel (`local` | `git` | `pypi` | `unknown`)."""
    try:
        fw_root = os.path.abspath(get_framework_root())
        if "site-packages" in fw_root.replace("\\", "/") or "dist-packages" in fw_root.replace("\\", "/"):
            return "pypi"
        if os.path.isdir(os.path.join(fw_root, ".git")):
            return "local"
        if project_root and os.path.isdir(os.path.join(project_root, ".git")):
            return "git"
    except Exception:
        pass
    return "unknown"


def _is_dev_build(channel: str, app_version: str) -> bool:
    if channel == "local":
        return True
    low = (app_version or "").lower()
    return (
        low.startswith("0.0.0")
        or "-dev" in low
        or "+dev" in low
        or "-test" in low
        or "-local" in low
        or ".dev" in low
    )


def get_or_create_install_id(cache_dir: Optional[str] = None, env: Optional[Mapping[str, str]] = None) -> str:
    """Return a canonical lowercase hyphenated UUID per install (migrates legacy 32-hex IDs)."""
    cdir = _resolve_cache_dir(cache_dir, env)
    id_path = os.path.join(cdir, "telemetry_id")
    try:
        if os.path.isfile(id_path):
            with open(id_path, "r", encoding="utf-8", errors="ignore") as f:
                val = f.read().strip().lower()
            if _SAFE_UUID_RE.match(val) or _SAFE_HEX64_RE.match(val):
                return val
            if re.fullmatch(r"[0-9a-f]{32}", val):
                migrated = str(uuid.UUID(val))
                _write_private_file(id_path, migrated + "\n")
                return migrated
        new_id = str(uuid.uuid4())
        return new_id if _write_private_file(id_path, new_id + "\n") else ""
    except OSError:
        return ""


def get_or_create_client_id(cache_dir: Optional[str] = None, env: Optional[Mapping[str, str]] = None) -> str:
    """Backward-compatible alias for `get_or_create_install_id`."""
    return get_or_create_install_id(cache_dir=cache_dir, env=env)


def compute_project_hash(project_root: Optional[str], install_id: str) -> Optional[str]:
    """Compute a non-reversible local HMAC-SHA256 hex digest of the project root."""
    if not project_root or not install_id:
        return None
    try:
        norm = os.path.abspath(project_root).encode("utf-8")
        return hmac.new(install_id.encode("utf-8"), norm, hashlib.sha256).hexdigest()
    except Exception:
        return None


def classify_error(
    exc: Optional[BaseException] = None,
    error_code: Optional[str] = None,
    error_category: Optional[str] = None,
    exit_code: Optional[int] = None,
    command: str = "",
) -> Tuple[str, str]:
    """Map an error strictly into the SSOT v1 privacy-safe taxonomy (never leaks raw messages/paths)."""
    # 1. Explicit allowlisted error_code
    if error_code is not None:
        cand_code = str(error_code).strip().lower()
        if cand_code and not _FORBIDDEN_VALUE_RE.search(cand_code) and cand_code in CANONICAL_ERROR_CODES:
            return CANONICAL_ERROR_CODES[cand_code], cand_code
        # Reject unknown/unsafe explicit error codes to fallback unless a safe category was also supplied
        if error_category is not None:
            cand_cat = str(error_category).strip().lower()
            if cand_cat in ALLOWED_ERROR_CATEGORIES:
                return cand_cat, DEFAULT_ERROR_CODE_BY_CATEGORY[cand_cat]
        return FALLBACK_ERROR

    # 2. Explicit allowlisted error_category -> canonical default code
    if error_category is not None:
        cand_cat = str(error_category).strip().lower()
        if cand_cat in ALLOWED_ERROR_CATEGORIES:
            return cand_cat, DEFAULT_ERROR_CODE_BY_CATEGORY[cand_cat]
        return FALLBACK_ERROR

    # 3. Exception type mapping (never inspects str(exc) to avoid PII leakage)
    if exc is not None:
        if isinstance(exc, KeyboardInterrupt):
            return "user_aborted", "keyboard_interrupt"
        if isinstance(exc, FileNotFoundError):
            return "io_error", "file_not_found"
        if isinstance(exc, PermissionError):
            return "io_error", "permission_denied"
        if isinstance(exc, TimeoutError):
            return "timeout_error", "operation_timeout"
        if isinstance(exc, ImportError):
            return "dependency_error", "import_failed"
        if isinstance(exc, OSError):
            return "io_error", "io_failed"
        if isinstance(exc, (ValueError, KeyError)):
            return "validation_error", "validation_failed"
        if isinstance(exc, SystemExit):
            code = exc.code if isinstance(exc.code, int) else 1
            if code == 130:
                return "user_aborted", "keyboard_interrupt"
            if code == 2:
                return "cli_usage_error", "cli_usage_error"

    # 4. Command-level safe fallback when exit_code != 0
    cmd = str(command or "").strip().lower()
    if cmd == "doctor" and (exit_code is None or exit_code != 0):
        return "environment_error", "env_doctor_failed"
    if cmd in ("detect-spec-drift", "detect-drift"):
        return "spec_drift", "verify_spec_drift"
    if cmd == "test-honesty":
        return "test_failure", "test_honesty_failed"
    if cmd == "validate-verify":
        return "gate_failed", "verify_failed"
    if cmd in ("owasp-scan", "security-scan", "security-owasp-scan"):
        return "security_scan_failed", "owasp_finding_blocking"
    if cmd in ("code-review", "run-code-review"):
        return "gate_failed", "gate_blocked"
    if cmd in ("archive", "archive-task"):
        return "internal_error", "archive_failed"
    if cmd == "fast-track":
        return "internal_error", "fast_track_close_failed"
    if cmd == "hotfix":
        return "internal_error", "hotfix_close_failed"
    if cmd == "release":
        if exit_code == 2:
            return "gate_failed", "release_hitl_required"
        if exit_code == 3:
            return "gate_failed", "gate_blocked"
    if cmd == "prompt":
        if exit_code == 4:
            return "validation_error", "prompt_already_answered"
        if exit_code == 1:
            return "validation_error", "prompt_not_found"
    if cmd == "board" and exit_code == 1:
        return "validation_error", "validation_failed"
    if cmd == "events" and exit_code == 1:
        return "validation_error", "validation_failed"
    if cmd == "triage-db" and exit_code == 1:
        return "gate_failed", "db_migration_unsafe"
    if cmd in ("acp", "runbook") and exit_code == 1:
        return "gate_failed", "gate_blocked"
    if cmd in ("knowledge", "bridge", "pslc-bridge") and exit_code == 1:
        return "validation_error", "validation_failed"
    if cmd in ("pslc", "pslc-onboard", "pslc-doctor") and exit_code == 1:
        return "gate_failed", "gate_blocked"
    if exit_code == 2:
        return "cli_usage_error", "cli_usage_error"
    if exit_code is not None and exit_code != 0:
        return "cli_usage_error", "cli_exit_nonzero"
    return FALLBACK_ERROR


def _safe_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _read_config_sections(
    project_root: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
    """Load `(user_tel, user_net, proj_tel, proj_net)` safely ignoring corrupt files or bad types."""
    env_dict = dict(env) if env is not None else None
    try:
        user_tel = _safe_dict(load_user_telemetry_config(env=env_dict))
    except Exception:
        user_tel = {}
    try:
        user_net = _safe_dict(load_user_network_config(env=env_dict))
    except Exception:
        user_net = {}
    try:
        root = project_root or get_project_root()
        raw_proj = _safe_dict(_read_raw_project_config(root))
        proj_tel = _safe_dict(raw_proj.get("telemetry"))
        proj_net = _safe_dict(raw_proj.get("network"))
    except Exception:
        proj_tel = {}
        proj_net = {}
    return user_tel, user_net, proj_tel, proj_net


def get_local_telemetry_opt_out_reason(
    project_root: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Optional[str]:
    """Return opt-out reason for local `.ngpowers/telemetry.jsonl`, or `None` when permitted."""
    e = env if env is not None else os.environ

    # Explicit local opt-in overrides global kill-switches (local logs never hit the network).
    if is_truthy_env(e.get("NGPOWERS_LOCAL_TELEMETRY")):
        return None
    if _is_falsy_env(e.get("NGPOWERS_LOCAL_TELEMETRY")):
        return "env:NGPOWERS_LOCAL_TELEMETRY=0"
    if _is_falsy_env(e.get("NGPOWERS_TELEMETRY")):
        return "env:NGPOWERS_TELEMETRY=0"
    if is_truthy_env(e.get("NGPOWERS_DISABLE_TELEMETRY")):
        return "env:NGPOWERS_DISABLE_TELEMETRY=1"

    user_tel, _user_net, proj_tel, _proj_net = _read_config_sections(project_root=project_root, env=e)
    if user_tel.get("enabled") is False:
        return "user_config:telemetry.enabled=false"
    if user_tel.get("local_enabled") is False:
        return "user_config:telemetry.local_enabled=false"
    if proj_tel.get("enabled") is False:
        return "config:telemetry.enabled=false"
    if proj_tel.get("local_enabled") is False:
        return "config:telemetry.local_enabled=false"
    return None


def is_local_telemetry_enabled(
    project_root: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> bool:
    """Return True when local telemetry span recording is permitted."""
    return get_local_telemetry_opt_out_reason(project_root=project_root, env=env) is None


def get_remote_telemetry_opt_out_reason(
    project_root: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Optional[str]:
    """Return the first active opt-out reason for remote telemetry, or `None` when permitted."""
    e = env if env is not None else os.environ

    # Hard network/privacy kill-switches always win over NGPOWERS_REMOTE_TELEMETRY=1.
    if _is_falsy_env(e.get("NGPOWERS_TELEMETRY")):
        return "env:NGPOWERS_TELEMETRY=0"
    if is_truthy_env(e.get("NGPOWERS_DISABLE_TELEMETRY")):
        return "env:NGPOWERS_DISABLE_TELEMETRY=1"
    if is_truthy_env(e.get("NGPOWERS_OFFLINE")):
        return "env:NGPOWERS_OFFLINE=1"

    mirror_env = str(e.get("NGPOWERS_MIRROR") or "").strip().lower()
    if mirror_env in _OFF_MIRROR_VALUES:
        return "env:NGPOWERS_MIRROR=off"

    if is_truthy_env(e.get("DO_NOT_TRACK")):
        return "env:DO_NOT_TRACK=1"

    for ci_key in _CI_ENV_KEYS:
        val = e.get(ci_key)
        if val is not None:
            norm = str(val).strip().lower()
            if norm and norm not in _FALSY_VALUES:
                return f"env:{ci_key}"

    if _is_falsy_env(e.get("NGPOWERS_REMOTE_TELEMETRY")):
        return "env:NGPOWERS_REMOTE_TELEMETRY=0"
    if is_truthy_env(e.get("NGPOWERS_REMOTE_TELEMETRY")):
        return None

    user_tel, user_net, proj_tel, proj_net = _read_config_sections(project_root=project_root, env=e)
    if user_tel.get("enabled") is False:
        return "user_config:telemetry.enabled=false"
    if user_tel.get("remote_enabled") is False:
        return "user_config:telemetry.remote_enabled=false"
    if str(user_net.get("mirror") or "").strip().lower() == "off":
        return "user_config:network.mirror=off"
    if proj_tel.get("enabled") is False:
        return "config:telemetry.enabled=false"
    if proj_tel.get("remote_enabled") is False:
        return "config:telemetry.remote_enabled=false"
    if str(proj_net.get("mirror") or "").strip().lower() == "off":
        return "config:network.mirror=off"
    return None


def get_telemetry_opt_out_reason(
    project_root: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Optional[str]:
    """Alias for `get_remote_telemetry_opt_out_reason`."""
    return get_remote_telemetry_opt_out_reason(project_root=project_root, env=env)


def is_remote_telemetry_enabled(
    project_root: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> bool:
    """Return True when anonymous remote CLI telemetry is permitted by ENV, CI, and config."""
    return get_remote_telemetry_opt_out_reason(project_root=project_root, env=env) is None


def _resolve_profile_meta(project_root: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    if not project_root:
        return None, None
    try:
        prof = load_profile(project_root) or {}
        preset = _sanitize_identifier(prof.get("preset") or prof.get("pdlc_depth"))
        ides = prof.get("ides")
        ide = _sanitize_identifier(ides[0]) if isinstance(ides, list) and ides else None
        return preset, ide
    except Exception:
        return None, None


def _sanitize_event_dict(raw: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """Enforce strict SSOT v1 allowlist on an event dict before queueing or sending."""
    event_id = str(raw.get("event_id") or "").strip()
    occurred_at = str(raw.get("occurred_at") or "").strip()
    event_type = str(raw.get("event_type") or "").strip()
    if not _SAFE_EVENT_ID_RE.match(event_id) or not occurred_at or event_type not in ALLOWED_EVENT_TYPES:
        return None

    out: Dict[str, Any] = {
        "event_id": event_id,
        "occurred_at": occurred_at,
        "event_type": event_type,
    }

    for key in ("command", "preset", "ide", "gate_name", "previous_preset"):
        val = _sanitize_identifier(raw.get(key))
        if val is not None:
            out[key] = val

    if raw.get("skill") is not None:
        skill_val = _sanitize_skill_name(raw.get("skill"))
        if skill_val is not None:
            out["skill"] = skill_val
        elif event_type == "skill_run":
            return None
    elif event_type == "skill_run":
        return None

    os_val = str(raw.get("os") or "").strip().lower()
    if os_val in ALLOWED_OS:
        out["os"] = os_val

    app_ver = str(raw.get("app_version") or "").strip()
    if app_ver and ".." not in app_ver and _SAFE_SEMVER_RE.match(app_ver):
        out["app_version"] = app_ver

    proj_hash = str(raw.get("project_hash") or "").strip().lower()
    if _SAFE_HEX64_RE.match(proj_hash):
        out["project_hash"] = proj_hash

    task_outcome = str(raw.get("task_outcome") or "").strip().lower()
    if task_outcome in ALLOWED_TASK_OUTCOMES and event_type not in ("flow_complete", "observe_run", "discovery_action"):
        out["task_outcome"] = task_outcome

    raw_conn_type = raw.get("connector_type")
    if raw_conn_type is not None:
        norm_conn = str(raw_conn_type).strip().lower()
        if norm_conn in ALLOWED_CONNECTOR_TYPES:
            out["connector_type"] = norm_conn

    raw_disc_action = raw.get("discovery_action")
    if raw_disc_action is not None:
        norm_disc = str(raw_disc_action).strip().lower()
        norm_disc = _DISCOVERY_ACTION_ALIASES.get(norm_disc, norm_disc)
        if norm_disc in ALLOWED_DISCOVERY_ACTIONS:
            out["discovery_action"] = norm_disc
        elif event_type == "discovery_action":
            return None
    elif event_type == "discovery_action":
        return None

    raw_err_cat = raw.get("error_category")
    raw_err_code = raw.get("error_code")
    if raw_err_cat is not None or raw_err_code is not None:
        norm_cat = str(raw_err_cat or "").strip().lower()
        norm_code = str(raw_err_code or "").strip().lower()
        if norm_code and not _FORBIDDEN_VALUE_RE.search(norm_code) and norm_code in CANONICAL_ERROR_CODES:
            out["error_category"] = CANONICAL_ERROR_CODES[norm_code]
            out["error_code"] = norm_code
        elif norm_cat in ALLOWED_ERROR_CATEGORIES:
            out["error_category"] = norm_cat
            out["error_code"] = DEFAULT_ERROR_CODE_BY_CATEGORY[norm_cat]
        else:
            out["error_category"], out["error_code"] = FALLBACK_ERROR

    if raw.get("exit_code") is not None:
        try:
            code = int(raw["exit_code"])
            if 0 <= code <= 255:
                out["exit_code"] = code
        except (TypeError, ValueError):
            pass

    if raw.get("duration_ms") is not None:
        try:
            ms = max(0, min(MAX_DURATION_MS, int(raw["duration_ms"])))
            out["duration_ms"] = ms
        except (TypeError, ValueError):
            pass

    ch = str(raw.get("channel") or "").strip().lower()
    if ch in ALLOWED_CHANNELS:
        out["channel"] = ch

    if isinstance(raw.get("is_dev"), bool):
        out["is_dev"] = raw["is_dev"]

    gate_out = str(raw.get("gate_outcome") or "").strip().lower()
    if gate_out in ALLOWED_GATE_OUTCOMES:
        out["gate_outcome"] = gate_out

    for int_key in ("rework_iteration", "context_budget_pct"):
        if raw.get(int_key) is not None:
            try:
                ival = int(raw[int_key])
                if 0 <= ival <= 100:
                    out[int_key] = ival
            except (TypeError, ValueError):
                pass

    phase = _normalize_phase(raw.get("phase"))
    if phase is not None:
        out["phase"] = phase

    mode = _normalize_mode(raw.get("mode"))
    if mode is not None:
        out["mode"] = mode

    py_minor = str(raw.get("python_minor") or "").strip()
    if _SAFE_PY_MINOR_RE.match(py_minor):
        out["python_minor"] = py_minor

    return {k: v for k, v in out.items() if k in ALLOWED_EVENT_KEYS}


def build_cli_event(
    command: str,
    status: str = "OK",
    duration_ms: int = 0,
    *,
    event_type: str = "command_run",
    project_root: Optional[str] = None,
    preset: Optional[str] = None,
    previous_preset: Optional[str] = None,
    ide: Optional[str] = None,
    skill: Optional[str] = None,
    task_outcome: Optional[str] = None,
    error_category: Optional[str] = None,
    error_code: Optional[str] = None,
    exit_code: Optional[int] = None,
    gate_name: Optional[str] = None,
    gate_outcome: Optional[str] = None,
    rework_iteration: Optional[int] = None,
    context_budget_pct: Optional[int] = None,
    phase: Optional[str] = None,
    mode: Optional[str] = None,
    connector_type: Optional[str] = None,
    discovery_action: Optional[str] = None,
    channel: Optional[str] = None,
    is_dev: Optional[bool] = None,
    cache_dir: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    exc: Optional[BaseException] = None,
) -> Optional[Dict[str, Any]]:
    """Construct a strict SSOT v1 allowlist-only anonymous CLI telemetry event."""
    clean_cmd = _sanitize_identifier(command) or "unknown"
    eff_event_type = event_type if event_type in ALLOWED_EVENT_TYPES else "command_run"
    install_id = get_or_create_install_id(cache_dir=cache_dir, env=env)
    app_ver = get_framework_version()
    eff_channel = channel if (channel in ALLOWED_CHANNELS) else detect_channel(project_root)
    eff_is_dev = is_dev if isinstance(is_dev, bool) else _is_dev_build(eff_channel, app_ver)
    prof_preset, prof_ide = _resolve_profile_meta(project_root)

    is_error = str(status or "OK").upper() != "OK" or (exit_code is not None and exit_code != 0) or exc is not None
    eff_exit_code = (
        exit_code
        if exit_code is not None
        else (
            1
            if is_error and eff_event_type in ("doctor_check", "install_init", "gate_check")
            else (0 if eff_event_type in ("doctor_check", "install_init", "gate_check") else None)
        )
    )
    eff_err_cat: Optional[str] = None
    eff_err_code: Optional[str] = None
    if is_error or error_category is not None or error_code is not None:
        eff_err_cat, eff_err_code = classify_error(
            exc=exc,
            error_code=error_code,
            error_category=error_category,
            exit_code=eff_exit_code,
            command=clean_cmd,
        )

    ver_info = sys.version_info
    raw: Dict[str, Any] = {
        "event_id": f"ev-{uuid.uuid4().hex}",
        "occurred_at": utc_now_iso(),
        "event_type": eff_event_type,
        "command": clean_cmd,
        "skill": skill,
        "preset": preset or prof_preset,
        "previous_preset": previous_preset,
        "ide": ide or prof_ide,
        "os": normalize_os(),
        "app_version": app_ver,
        "project_hash": compute_project_hash(project_root, install_id),
        "task_outcome": None if eff_event_type in ("flow_complete", "observe_run", "discovery_action") else task_outcome,
        "connector_type": connector_type,
        "discovery_action": discovery_action,
        "error_category": eff_err_cat,
        "error_code": eff_err_code,
        "exit_code": eff_exit_code,
        "duration_ms": max(0, int(duration_ms or 0)),
        "channel": eff_channel,
        "is_dev": eff_is_dev,
        "gate_name": gate_name,
        "gate_outcome": gate_outcome,
        "rework_iteration": rework_iteration,
        "context_budget_pct": context_budget_pct,
        "phase": phase,
        "mode": mode,
        "python_minor": f"{ver_info.major}.{ver_info.minor}",
    }
    return _sanitize_event_dict(raw)


def build_batch_payload(
    events: List[Dict[str, Any]],
    install_id: str,
) -> Dict[str, Any]:
    """Wrap sanitized SSOT v1 events into the `RawBatchRequest` envelope (no `batch_id`)."""
    norm_id = str(install_id or "").strip().lower()
    if re.fullmatch(r"[0-9a-f]{32}", norm_id):
        norm_id = str(uuid.UUID(norm_id))
    return {
        "schema_version": SCHEMA_VERSION,
        "install_id": norm_id,
        "events": events[:100],
    }


def compute_idempotency_key(install_id: str, event_ids: List[str]) -> str:
    """Compute a deterministic HTTP `Idempotency-Key` for a batch so retries remain idempotent."""
    material = f"{install_id}:{','.join(sorted(str(eid) for eid in event_ids))}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:32]


def _atomic_rewrite_lines(queue_path: str, lines: List[str]) -> bool:
    content = "".join(ln.rstrip("\n") + "\n" for ln in lines)
    return _write_private_file(queue_path, content)


def _trim_queue_if_needed(queue_path: str) -> None:
    if not os.path.isfile(queue_path):
        return
    try:
        size = os.path.getsize(queue_path)
    except OSError:
        return
    if size <= MAX_QUEUE_BYTES and size < 80_000:
        return
    try:
        with open(queue_path, "r", encoding="utf-8", errors="ignore") as f:
            lines = [ln.strip() for ln in f if ln.strip()]
    except OSError:
        return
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
    event_type: str = "command_run",
    project_root: Optional[str] = None,
    preset: Optional[str] = None,
    previous_preset: Optional[str] = None,
    ide: Optional[str] = None,
    skill: Optional[str] = None,
    task_outcome: Optional[str] = None,
    error_category: Optional[str] = None,
    error_code: Optional[str] = None,
    exit_code: Optional[int] = None,
    gate_name: Optional[str] = None,
    gate_outcome: Optional[str] = None,
    rework_iteration: Optional[int] = None,
    context_budget_pct: Optional[int] = None,
    phase: Optional[str] = None,
    mode: Optional[str] = None,
    connector_type: Optional[str] = None,
    discovery_action: Optional[str] = None,
    cache_dir: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    spawn_worker: bool = True,
    exc: Optional[BaseException] = None,
) -> bool:
    """Append an anonymous SSOT v1 event to `<cache_dir>/telemetry_queue.jsonl` (<1ms, fail-silent)."""
    try:
        if not is_remote_telemetry_enabled(project_root=project_root, env=env):
            return False
        cdir = _resolve_cache_dir(cache_dir, env)
        queue_path = os.path.join(cdir, "telemetry_queue.jsonl")

        event = build_cli_event(
            command=command,
            status=status,
            duration_ms=duration_ms,
            event_type=event_type,
            project_root=project_root,
            preset=preset,
            previous_preset=previous_preset,
            ide=ide,
            skill=skill,
            task_outcome=task_outcome,
            error_category=error_category,
            error_code=error_code,
            exit_code=exit_code,
            gate_name=gate_name,
            gate_outcome=gate_outcome,
            rework_iteration=rework_iteration,
            context_budget_pct=context_budget_pct,
            phase=phase,
            mode=mode,
            connector_type=connector_type,
            discovery_action=discovery_action,
            cache_dir=cdir,
            env=env,
            exc=exc,
        )
        if event is None:
            return False
        if not _append_private_line(queue_path, json.dumps(event, ensure_ascii=False)):
            return False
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


def emit_flow_complete_event(
    command: str = "flow",
    duration_ms: int = 0,
    *,
    mode: Optional[str] = None,
    phase: Optional[str] = "p4",
    preset: Optional[str] = None,
    project_root: Optional[str] = None,
    cache_dir: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    spawn_worker: bool = True,
) -> bool:
    """Emit `flow_complete` WITHOUT `task_outcome` so TCR counts only canonical `task_close` events."""
    ok = enqueue_cli_event(
        command=command,
        status="OK",
        duration_ms=duration_ms,
        event_type="flow_complete",
        mode=mode,
        phase=phase,
        preset=preset,
        task_outcome=None,
        exit_code=0,
        project_root=project_root,
        cache_dir=cache_dir,
        env=env,
        spawn_worker=spawn_worker,
    )
    if ok:
        mark_cli_telemetry_emitted("domain_event")
    return ok


def emit_task_close_event(
    outcome: str,
    command: str,
    duration_ms: int = 0,
    *,
    phase: Optional[str] = None,
    mode: Optional[str] = None,
    preset: Optional[str] = None,
    error_category: Optional[str] = None,
    error_code: Optional[str] = None,
    exit_code: Optional[int] = None,
    project_root: Optional[str] = None,
    cache_dir: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    spawn_worker: bool = True,
) -> bool:
    """Emit canonical `task_close` lifecycle span (`completed` | `incomplete`)."""
    eff_outcome = "completed" if str(outcome).strip().lower() == "completed" else "incomplete"
    status = "OK" if eff_outcome == "completed" else "ERROR"
    ok = enqueue_cli_event(
        command=command,
        status=status,
        duration_ms=duration_ms,
        event_type="task_close",
        task_outcome=eff_outcome,
        phase=phase,
        mode=mode,
        preset=preset,
        error_category=error_category,
        error_code=error_code,
        exit_code=exit_code if exit_code is not None else (0 if eff_outcome == "completed" else 1),
        project_root=project_root,
        cache_dir=cache_dir,
        env=env,
        spawn_worker=spawn_worker,
    )
    if ok:
        mark_cli_telemetry_emitted("domain_event")
    return ok


def emit_gate_event(
    gate_name: str,
    gate_outcome: str,
    command: str,
    duration_ms: int = 0,
    *,
    phase: Optional[str] = None,
    mode: Optional[str] = None,
    error_category: Optional[str] = None,
    error_code: Optional[str] = None,
    exit_code: Optional[int] = None,
    project_root: Optional[str] = None,
    cache_dir: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    spawn_worker: bool = True,
) -> bool:
    """Emit canonical `gate_check` lifecycle span (`pass` | `fail` | `bypass`)."""
    eff_out = str(gate_outcome or "pass").strip().lower()
    if eff_out not in ALLOWED_GATE_OUTCOMES:
        eff_out = "fail"
    status = "OK" if eff_out == "pass" else "ERROR"
    eff_exit = exit_code if exit_code is not None else (0 if eff_out in ("pass", "bypass") else 1)
    if eff_out == "bypass" and error_category is None and error_code is None:
        status = "OK"
    return enqueue_cli_event(
        command=command,
        status=status,
        duration_ms=duration_ms,
        event_type="gate_check",
        gate_name=gate_name,
        gate_outcome=eff_out,
        phase=phase,
        mode=mode,
        error_category=error_category,
        error_code=error_code,
        exit_code=eff_exit,
        project_root=project_root,
        cache_dir=cache_dir,
        env=env,
        spawn_worker=spawn_worker,
    )


def emit_skill_run_event(
    skill: str,
    command: str = "flow",
    duration_ms: int = 0,
    *,
    phase: Optional[str] = None,
    preset: Optional[str] = None,
    project_root: Optional[str] = None,
    cache_dir: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    spawn_worker: bool = True,
) -> bool:
    """Emit `skill_run` only for allowlisted built-in framework skills."""
    safe_skill = _sanitize_skill_name(skill)
    if not safe_skill:
        return False
    return enqueue_cli_event(
        command=command,
        status="OK",
        duration_ms=duration_ms,
        event_type="skill_run",
        skill=safe_skill,
        phase=phase,
        preset=preset,
        project_root=project_root,
        cache_dir=cache_dir,
        env=env,
        spawn_worker=spawn_worker,
    )


def emit_profile_configured_event(
    command: str = "profile",
    duration_ms: int = 0,
    *,
    preset: Optional[str] = None,
    previous_preset: Optional[str] = None,
    ide: Optional[str] = None,
    phase: Optional[str] = "p0",
    project_root: Optional[str] = None,
    cache_dir: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    spawn_worker: bool = True,
) -> bool:
    """Emit `profile_configured` recording preset selection or migration."""
    return enqueue_cli_event(
        command=command,
        status="OK",
        duration_ms=duration_ms,
        event_type="profile_configured",
        preset=preset,
        previous_preset=previous_preset,
        ide=ide,
        phase=phase,
        project_root=project_root,
        cache_dir=cache_dir,
        env=env,
        spawn_worker=spawn_worker,
    )


def emit_observe_run_event(
    connector_type: Optional[str] = None,
    status: str = "OK",
    duration_ms: int = 0,
    *,
    phase: Optional[str] = "p-1",
    error_category: Optional[str] = None,
    error_code: Optional[str] = None,
    exit_code: Optional[int] = 0,
    project_root: Optional[str] = None,
    cache_dir: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    spawn_worker: bool = True,
) -> bool:
    """Emit canonical SSOT v1.1 `observe_run` signal (allowlisted `connector_type`, no `task_outcome`)."""
    mark_cli_telemetry_emitted("domain_event")
    clean_conn = str(connector_type).strip().lower() if connector_type is not None else None
    if clean_conn is not None and clean_conn not in ALLOWED_CONNECTOR_TYPES:
        clean_conn = None
    return enqueue_cli_event(
        command="observe",
        status=status,
        duration_ms=duration_ms,
        event_type="observe_run",
        project_root=project_root,
        connector_type=clean_conn,
        phase=phase,
        error_category=error_category,
        error_code=error_code,
        exit_code=exit_code,
        cache_dir=cache_dir,
        env=env,
        spawn_worker=spawn_worker,
    )


def emit_discovery_action_event(
    action: str,
    status: str = "OK",
    duration_ms: int = 0,
    *,
    phase: Optional[str] = "p-1",
    error_category: Optional[str] = None,
    error_code: Optional[str] = None,
    exit_code: Optional[int] = 0,
    project_root: Optional[str] = None,
    cache_dir: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    spawn_worker: bool = True,
) -> bool:
    """Emit canonical SSOT v1.1 `discovery_action` funnel event (allowlisted action, no `task_outcome`)."""
    norm_action = str(action or "").strip().lower()
    norm_action = _DISCOVERY_ACTION_ALIASES.get(norm_action, norm_action)
    if norm_action not in ALLOWED_DISCOVERY_ACTIONS:
        return False
    mark_cli_telemetry_emitted("domain_event")
    return enqueue_cli_event(
        command="backlog",
        status=status,
        duration_ms=duration_ms,
        event_type="discovery_action",
        project_root=project_root,
        discovery_action=norm_action,
        phase=phase,
        error_category=error_category,
        error_code=error_code,
        exit_code=exit_code,
        cache_dir=cache_dir,
        env=env,
        spawn_worker=spawn_worker,
    )


def maybe_enqueue_span(
    name: str,
    duration_ms: int,
    status: str,
    project_root: Optional[str] = None,
    *,
    event_type: Optional[str] = None,
    exit_code: Optional[int] = None,
    error_category: Optional[str] = None,
    error_code: Optional[str] = None,
    gate_name: Optional[str] = None,
    gate_outcome: Optional[str] = None,
    mode: Optional[str] = None,
    phase: Optional[str] = None,
    preset: Optional[str] = None,
    previous_preset: Optional[str] = None,
    ide: Optional[str] = None,
    skill: Optional[str] = None,
    rework_iteration: Optional[int] = None,
    context_budget_pct: Optional[int] = None,
    connector_type: Optional[str] = None,
    discovery_action: Optional[str] = None,
    cache_dir: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> bool:
    """Bridge called by AgentTelemetry.record_span for `cli.*` spans (never forwards raw error_message, task_id, or args)."""
    raw_name = str(name or "")
    if not raw_name.startswith("cli."):
        return False
    cmd = raw_name[4:]
    eff_type = event_type or "command_run"
    return enqueue_cli_event(
        command=cmd,
        status=status,
        duration_ms=duration_ms,
        event_type=eff_type,
        project_root=project_root,
        preset=preset,
        previous_preset=previous_preset,
        ide=ide,
        skill=skill,
        exit_code=exit_code,
        error_category=error_category,
        error_code=error_code,
        gate_name=gate_name,
        gate_outcome=gate_outcome,
        rework_iteration=rework_iteration,
        context_budget_pct=context_budget_pct,
        mode=mode,
        phase=phase,
        connector_type=connector_type,
        discovery_action=discovery_action,
        cache_dir=cache_dir,
        env=env,
        spawn_worker=True,
    )


def read_queued_events(
    cache_dir: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    """Read and sanitize currently queued remote events without touching the network."""
    cdir = _resolve_cache_dir(cache_dir, env)
    queue_path = os.path.join(cdir, "telemetry_queue.jsonl")
    if not os.path.isfile(queue_path):
        return []
    events: List[Dict[str, Any]] = []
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
                if isinstance(obj, dict):
                    sanitized = _sanitize_event_dict(obj)
                    if sanitized is not None:
                        events.append(sanitized)
                if len(events) >= limit:
                    break
    except OSError:
        return []
    return events


def get_telemetry_runtime_status(
    project_root: Optional[str] = None,
    cache_dir: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """Return separate local/remote telemetry status, queue count, and active mirror metadata (0 network)."""
    cdir = _resolve_cache_dir(cache_dir, env)
    local_reason = get_local_telemetry_opt_out_reason(project_root=project_root, env=env)
    remote_reason = get_remote_telemetry_opt_out_reason(project_root=project_root, env=env)
    queued = read_queued_events(cache_dir=cdir, env=env, limit=MAX_QUEUE_EVENTS)

    active_mirror = "dev"
    mirror_mode = "auto"
    mirror_source = "default"
    sticky_active = False
    try:
        resolver = EndpointResolver(project_root=project_root, cache_dir=cdir, env=env)
        target = resolver.resolve("telemetry")
        mirror_mode = target.mode
        mirror_source = target.source
        active_mirror = target.primary_mirror or ("off" if target.mode == "off" else "dev")
        sticky_active = "sticky_cache" in (target.source or "")
    except Exception:
        pass

    return {
        "local_enabled": local_reason is None,
        "local_opt_out_reason": local_reason,
        "remote_enabled": remote_reason is None,
        "remote_opt_out_reason": remote_reason,
        "opt_out_reason": remote_reason,
        "queued_events": len(queued),
        "active_mirror": active_mirror,
        "mirror_mode": mirror_mode,
        "mirror_source": mirror_source,
        "sticky_active": sticky_active,
        "opt_out_env_vars": list(_OPT_OUT_ENV_VARS),
        "opt_out_config_keys": list(_OPT_OUT_CONFIG_KEYS),
    }


def ensure_telemetry_health(
    project_root: Optional[str] = None,
    *,
    repair: bool = False,
    cache_dir: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """Inspect (and optionally self-heal) local telemetry state files without ever failing the caller."""
    cdir = _resolve_cache_dir(cache_dir, env)
    status = get_telemetry_runtime_status(project_root=project_root, cache_dir=cdir, env=env)
    repairs: List[str] = []

    id_path = os.path.join(cdir, "telemetry_id")
    id_state = "missing"
    try:
        if os.path.isfile(id_path):
            with open(id_path, "r", encoding="utf-8", errors="ignore") as f:
                raw_id = f.read().strip().lower()
            if _SAFE_UUID_RE.match(raw_id) or _SAFE_HEX64_RE.match(raw_id):
                id_state = "ok"
            elif re.fullmatch(r"[0-9a-f]{32}", raw_id):
                id_state = "legacy_32hex"
            else:
                id_state = "corrupt"
    except OSError:
        id_state = "unreadable"

    if repair and status["remote_enabled"] and id_state in ("missing", "legacy_32hex", "corrupt"):
        if get_or_create_install_id(cache_dir=cdir, env=env):
            repairs.append(f"telemetry_id:{id_state}->repaired")
            id_state = "ok"

    mirror_path = os.path.join(cdir, "mirror_state.json")
    mirror_state = "missing"
    try:
        if os.path.isfile(mirror_path):
            with open(mirror_path, "r", encoding="utf-8", errors="ignore") as f:
                raw_m = json.load(f)
            if isinstance(raw_m, dict) and raw_m.get("active_mirror") in ("dev", "ru"):
                mirror_state = "ok"
            else:
                mirror_state = "corrupt"
    except (OSError, ValueError, json.JSONDecodeError):
        mirror_state = "corrupt"

    if repair and mirror_state == "corrupt":
        try:
            store = MirrorStateStore(cdir)
            if store.reset():
                repairs.append("mirror_state:corrupt->reset")
                mirror_state = "missing"
        except Exception:
            pass

    queue_path = os.path.join(cdir, "telemetry_queue.jsonl")
    valid_lines = 0
    invalid_lines = 0
    try:
        if os.path.isfile(queue_path):
            with open(queue_path, "r", encoding="utf-8", errors="ignore") as f:
                for ln in f:
                    s = ln.strip()
                    if not s:
                        continue
                    try:
                        obj = json.loads(s)
                    except json.JSONDecodeError:
                        invalid_lines += 1
                        continue
                    if isinstance(obj, dict) and _sanitize_event_dict(obj) is not None:
                        valid_lines += 1
                    else:
                        invalid_lines += 1
    except OSError:
        pass

    if repair and invalid_lines > 0 and os.path.isfile(queue_path):
        try:
            with acquire_worker_lock("telemetry_flush", cache_dir=cdir, ttl_sec=30) as lock:
                if lock is not None:
                    kept: List[Dict[str, Any]] = []
                    pruned = 0
                    with open(queue_path, "r", encoding="utf-8", errors="ignore") as f:
                        for ln in f:
                            s = ln.strip()
                            if not s:
                                continue
                            try:
                                obj = json.loads(s)
                            except json.JSONDecodeError:
                                pruned += 1
                                continue
                            san = _sanitize_event_dict(obj) if isinstance(obj, dict) else None
                            if san is not None:
                                kept.append(san)
                            else:
                                pruned += 1
                    if len(kept) > MAX_QUEUE_EVENTS:
                        kept = kept[-MAX_QUEUE_EVENTS:]
                    if pruned > 0:
                        if kept:
                            tmp_path = f"{queue_path}.repair.{os.getpid()}.tmp"
                            try:
                                with open(tmp_path, "w", encoding="utf-8") as tf:
                                    for ev in kept:
                                        tf.write(json.dumps(ev, separators=(",", ":"), ensure_ascii=True) + "\n")
                                os.replace(tmp_path, queue_path)
                            except OSError:
                                try:
                                    if os.path.exists(tmp_path):
                                        os.remove(tmp_path)
                                except OSError:
                                    pass
                                raise
                        else:
                            os.remove(queue_path)
                        repairs.append(f"telemetry_queue:pruned_{pruned}_invalid")
                    valid_lines = len(kept)
                    invalid_lines = 0
        except OSError:
            pass

    notice_path = os.path.join(cdir, NOTICE_MARKER_FILENAME)
    notice_shown = False
    try:
        notice_shown = os.path.isfile(notice_path)
    except OSError:
        notice_shown = False

    return {
        "local_enabled": status["local_enabled"],
        "local_opt_out_reason": status["local_opt_out_reason"],
        "remote_enabled": status["remote_enabled"],
        "remote_opt_out_reason": status["remote_opt_out_reason"],
        "active_mirror": status["active_mirror"],
        "mirror_mode": status["mirror_mode"],
        "mirror_source": status["mirror_source"],
        "install_id_state": id_state,
        "mirror_state": mirror_state,
        "queued_events": valid_lines,
        "invalid_queue_lines": invalid_lines,
        "notice_shown": notice_shown,
        "repairs": repairs,
    }


def _resolve_notice_lang(project_root: Optional[str], lang: Optional[str]) -> str:
    if lang:
        return "ru" if str(lang).strip().lower().startswith("ru") else "en"
    if project_root:
        try:
            prof = load_profile(project_root) or {}
            if str(prof.get("language") or "").strip().lower().startswith("ru"):
                return "ru"
        except Exception:
            pass
    return "en"


def maybe_print_first_run_telemetry_notice(
    project_root: Optional[str] = None,
    *,
    lang: Optional[str] = None,
    quiet: bool = False,
    as_json: bool = False,
    cache_dir: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    stream: Any = None,
) -> bool:
    """Print a single-line telemetry transparency notice once per machine (fail-silent)."""
    if quiet or as_json:
        return False
    try:
        if not is_remote_telemetry_enabled(project_root=project_root, env=env):
            return False
        cdir = _resolve_cache_dir(cache_dir, env)
        marker_path = os.path.join(cdir, NOTICE_MARKER_FILENAME)
        if os.path.isfile(marker_path):
            return False
        eff_lang = _resolve_notice_lang(project_root, lang)
        if eff_lang == "ru":
            msg = (
                "[Телеметрия] Анонимная телеметрия CLI включена (без кода, путей и промптов). "
                "Проверка: ngpowers telemetry preview | Отключение: ngpowers telemetry disable --scope all | "
                "Политика: https://ngpowers.ru/privacy"
            )
        else:
            msg = (
                "[Telemetry] Anonymous CLI telemetry is enabled (no code, paths, or prompts). "
                "Inspect: ngpowers telemetry preview | Disable: ngpowers telemetry disable --scope all | "
                "Privacy: https://ngpowers.dev/privacy"
            )
        out = stream if stream is not None else sys.stdout
        print(msg, file=out)
        _write_private_file(marker_path, utc_now_iso() + "\n")
        return True
    except Exception:
        return False


def preview_telemetry_payload(
    project_root: Optional[str] = None,
    cache_dir: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """Build a local-only preview of what would be sent (0 network requests)."""
    cdir = _resolve_cache_dir(cache_dir, env)
    reason = get_remote_telemetry_opt_out_reason(project_root=project_root, env=env)
    install_id = get_or_create_install_id(cache_dir=cdir, env=env) or "00000000-0000-4000-8000-000000000000"
    queued = read_queued_events(cache_dir=cdir, env=env, limit=10)
    if queued:
        sample_events = queued
        source = "queue"
    else:
        sample = build_cli_event(
            command="doctor",
            status="OK",
            duration_ms=42,
            event_type="doctor_check",
            exit_code=0,
            phase="p0",
            project_root=project_root,
            cache_dir=cdir,
            env=env,
        )
        sample_events = [sample] if sample is not None else []
        source = "synthetic_example"
    return {
        "enabled": reason is None,
        "opt_out_reason": reason,
        "source": source,
        "payload": build_batch_payload(sample_events, install_id),
    }


def flush_telemetry_queue(
    *,
    max_batch: int = 50,
    project_root: Optional[str] = None,
    cache_dir: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    client: Optional[MirrorHttpClient] = None,
) -> Dict[str, Any]:
    """Flush queued telemetry events in bounded batches with `.dev -> .ru` failover (fail-silent)."""
    try:
        cdir = _resolve_cache_dir(cache_dir, env)
        reason = get_remote_telemetry_opt_out_reason(project_root=project_root, env=env)
        if reason is not None:
            return {"status": "disabled", "sent": 0, "remaining": 0, "mirror_used": "", "error": "", "reason": reason}

        ensure_telemetry_health(project_root=project_root, repair=True, cache_dir=cdir, env=env)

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
                if isinstance(obj, dict):
                    sanitized = _sanitize_event_dict(obj)
                    if sanitized is not None:
                        valid_events.append(sanitized)

            if not valid_events:
                _atomic_rewrite_lines(queue_path, [])
                return {"status": "empty", "sent": 0, "remaining": 0, "mirror_used": "", "error": ""}

            install_id = get_or_create_install_id(cache_dir=cdir, env=env)
            if not install_id:
                return {"status": "error", "sent": 0, "remaining": len(valid_events), "mirror_used": "", "error": "install_id unavailable"}

            batch = valid_events[: max(1, min(100, int(max_batch)))]
            sent_ids = [ev["event_id"] for ev in batch]
            sent_id_set = set(sent_ids)
            idempotency_key = compute_idempotency_key(install_id, sent_ids)
            body = build_batch_payload(batch, install_id)

            http_client = client or MirrorHttpClient(project_root=project_root, cache_dir=cdir, env=env)
            resp = http_client.request(
                "telemetry",
                method="POST",
                headers={"Idempotency-Key": idempotency_key},
                json_body=body,
                expect_json=False,
                spawn_probe_on_sticky=False,
            )

            if not resp.ok:
                try:
                    if http_client.state_store.should_probe_dev():
                        http_client.probe_dev()
                except Exception:
                    pass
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
                        if isinstance(obj, dict) and obj.get("event_id") and obj["event_id"] not in sent_id_set:
                            remaining_lines.append(json.dumps(obj, ensure_ascii=False))
                _atomic_rewrite_lines(queue_path, remaining_lines)
            except OSError:
                pass

            try:
                if http_client.state_store.should_probe_dev():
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
    except Exception as exc:
        return {"status": "error", "sent": 0, "remaining": 0, "mirror_used": "", "error": str(exc)}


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

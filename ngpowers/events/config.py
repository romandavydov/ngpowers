#!/usr/bin/env python3
"""
event_config.py - Schema defaults and fail-closed validator for ngpowers-events.

Enforces:
- Trust boundaries (untrusted sources such as email cannot exceed L2_analyze).
- Secret hygiene (credentials must reference ENV variables via *_env, never literals).
- Mandatory deploy safety gates (deploy_cmd, verify_cmd, rollback_cmd for L4/L5 + accountable_human/canary_watch for L5).
- Strict NO SYNTHETIC IN PROD invariant (prod verify_cmd allows only passive deploy-readiness probes).
- Budget, quiet_hours, wake_policy, loopback webhook binding, and human_approve_only dedup policy checks.
"""

import argparse
import json
import os
import re
import shlex
import sys
import urllib.parse
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ngpowers.core.config import bootstrap_framework_paths, get_events_config, get_project_root, validate_safe_identifier

bootstrap_framework_paths()

VALID_EVENT_MODES = ("off", "hooks", "ci", "daemon")
VALID_WAKE_POLICIES = ("auto_respawn_on_ide", "notify_only", "manual")
VALID_TRUST_LEVELS = ("untrusted", "semi_trusted", "trusted")
ACTION_TIERS = (
    "L1_register",
    "L2_analyze",
    "L3_solve",
    "L4_deploy_nonprod",
    "L5_deploy_prod",
)
ACTION_TIER_RANK = {tier: idx + 1 for idx, tier in enumerate(ACTION_TIERS)}
VALID_SOURCE_TYPES = (
    "log_stream",
    "metrics_alert",
    "mail_imap",
    "tracker_git",
    "chat_intake",
    "local_inbox",
    "custom_pipe",
    "internal_bus",
)
VALID_CATCHUP_MODES = ("batch_digest", "skip_to_tail", "bounded_replay")
VALID_L3_STRATEGIES = ("ide_inbox", "builtin_analyzer", "custom_cli_cmd")
VALID_ANALYZER_PROVIDERS = ("openai_compatible", "anthropic")
VALID_RULE_APPROVAL_POLICIES = ("human_approve_only",)

RE_SHELL_META = re.compile(r"[;&|`$><\r\n]")
RE_HHMM_WINDOW = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)$")
RE_LITERAL_SECRET_KEY = re.compile(
    r"^(?:password|passwd|secret|token|api[_-]?key|bot[_-]?token|webhook[_-]?secret|auth[_-]?token|private[_-]?key)$",
    re.IGNORECASE,
)

# Synthetic / test / load / DB-write binaries strictly forbidden in production verify_cmd
_FORBIDDEN_PROD_BINARIES = frozenset({
    "pytest", "py.test", "playwright", "k6", "locust", "wrk", "hey", "ab",
    "artillery", "jmeter", "newman", "cypress", "jest", "vitest", "mocha",
    "psql", "mysql", "mariadb", "mongosh", "mongo", "redis-cli", "sqlcmd",
    "bash", "sh", "zsh", "cmd", "powershell", "pwsh", "eval", "exec",
})
_FORBIDDEN_PROD_TEST_RUNNERS = {
    "python": {"pytest", "unittest", "playwright", "locust"},
    "python3": {"pytest", "unittest", "playwright", "locust"},
    "go": {"test"},
    "cargo": {"test"},
    "npm": {"test", "run"},
    "npx": {"playwright", "jest", "vitest", "cypress", "k6", "newman"},
    "yarn": {"test"},
    "pnpm": {"test"},
    "dotnet": {"test"},
    "mvn": {"test", "verify"},
    "gradle": {"test"},
}
_KUBECTL_BLOCKED_RESOURCES = frozenset({"secret", "secrets", "serviceaccount", "serviceaccounts", "sa"})
_CURL_MUTATING_FLAGS = frozenset({
    "-d", "--data", "--data-raw", "--data-binary", "--data-urlencode", "--data-ascii",
    "-F", "--form", "--form-string", "-T", "--upload-file", "--json",
})
_WGET_MUTATING_FLAGS = frozenset({"--post-data", "--post-file", "--body-data", "--body-file"})
_PASSIVE_HTTP_PATH_TOKENS = (
    "/health", "/healthz", "/ready", "/readyz", "/live", "/livez",
    "/ping", "/version", "/status", "/metrics", "/info",
    "/actuator/health", "/actuator/info",
)


def _split_argv(raw_cmd: Any) -> Tuple[Optional[List[str]], str]:
    """Parse a command string or list into argv tokens while rejecting shell metacharacters."""
    if isinstance(raw_cmd, (list, tuple)):
        tokens = [str(item).strip() for item in raw_cmd if str(item).strip()]
        if not tokens:
            return None, "Empty command list."
        for tok in tokens:
            if RE_SHELL_META.search(tok):
                return None, f"Shell metacharacters are forbidden in command token: {tok!r}"
        return tokens, ""

    if not isinstance(raw_cmd, str) or not raw_cmd.strip():
        return None, "Empty command string."
    cleaned = raw_cmd.strip()
    if RE_SHELL_META.search(cleaned):
        return None, "Shell metacharacters (;, &, |, `, $, >, <, newline) are forbidden."
    try:
        tokens = shlex.split(cleaned, posix=(os.name != "nt"))
    except ValueError as exc:
        return None, f"Unparseable command syntax: {exc}"
    out: List[str] = []
    for tok in tokens:
        if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ("'", '"'):
            tok = tok[1:-1]
        if tok:
            out.append(tok)
    if not out:
        return None, "Empty command after tokenization."
    return out, ""


def _validate_passive_http_url(url: str) -> Tuple[bool, str]:
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False, f"Invalid HTTP(S) probe URL: {url!r}"
    path_low = (parsed.path or "/").lower().rstrip("/") or "/"
    if any(path_low == tok or path_low.startswith(tok + "/") or path_low.endswith(tok) for tok in _PASSIVE_HTTP_PATH_TOKENS):
        return True, ""
    return (
        False,
        f"Production verify URL path '{parsed.path}' is not a passive readiness/health/version endpoint "
        f"(allowed patterns: {', '.join(_PASSIVE_HTTP_PATH_TOKENS)}). Synthetic/business requests in prod are forbidden.",
    )


def validate_prod_verify_command(raw_cmd: Any) -> Tuple[bool, str]:
    """
    Strictly validates `verify_cmd` for production (`L5_deploy_prod`).
    Enforces NO SYNTHETIC IN PROD: only passive deploy-readiness checks (rollout status,
    container health inspect, systemd active state, or read-only GET health/version probes) are permitted.
    """
    if isinstance(raw_cmd, str) and raw_cmd.strip().lower().startswith("http_get:"):
        url = raw_cmd.strip()[len("http_get:"):].strip()
        return _validate_passive_http_url(url)

    argv, err = _split_argv(raw_cmd)
    if err or not argv:
        return False, err or "Invalid production verify_cmd."

    binary = os.path.basename(argv[0]).lower()
    if binary.endswith(".exe"):
        binary = binary[:-4]

    if binary in _FORBIDDEN_PROD_BINARIES:
        return (
            False,
            f"Forbidden binary '{binary}' in production verify_cmd: synthetic tests, load tools, "
            "DB clients, and shells are strictly banned in production.",
        )

    if binary in _FORBIDDEN_PROD_TEST_RUNNERS:
        sub_tokens = {tok.lower() for tok in argv[1:]}
        blocked_hit = sub_tokens & _FORBIDDEN_PROD_TEST_RUNNERS[binary]
        if blocked_hit:
            return (
                False,
                f"Synthetic/test execution ('{binary} {' '.join(sorted(blocked_hit))}') is strictly forbidden "
                "in production verify_cmd. Use passive deploy-readiness checks only.",
            )
        return (
            False,
            f"Arbitrary runner '{binary}' is not allowed in production verify_cmd. "
            "Use passive deploy-readiness probes (kubectl rollout status, docker inspect, systemctl is-active, "
            "http_get:<health_url>, or read-only curl/wget GET).",
        )

    if binary == "kubectl":
        if len(argv) < 3:
            return False, "kubectl production verify requires a passive subcommand (rollout status | get | describe)."
        sub = argv[1].lower()
        if sub == "rollout":
            if argv[2].lower() != "status":
                return False, f"Only 'kubectl rollout status' is allowed in prod verify_cmd (got 'rollout {argv[2]}')."
            return True, ""
        if sub in ("get", "describe"):
            for tok in argv[2:]:
                low = tok.lower().split("/")[0]
                if low in _KUBECTL_BLOCKED_RESOURCES:
                    return False, f"Reading '{tok}' is blocked in prod verify_cmd."
            return True, ""
        return False, f"Unsupported kubectl subcommand '{sub}' in prod verify_cmd."

    if binary == "helm":
        if len(argv) >= 2 and argv[1].lower() in ("status", "history", "list", "ls"):
            return True, ""
        return False, "Only passive helm subcommands (status, history, list) are allowed in prod verify_cmd."

    if binary == "docker":
        if len(argv) < 2:
            return False, "docker prod verify requires a passive subcommand."
        sub = argv[1].lower()
        if sub in ("inspect", "ps"):
            return True, ""
        if sub == "service" and len(argv) >= 3 and argv[2].lower() in ("ps", "inspect"):
            return True, ""
        if sub == "compose" and "ps" in [t.lower() for t in argv[2:]]:
            return True, ""
        return False, f"Only passive docker readiness checks (inspect, ps, service ps/inspect, compose ps) are allowed in prod verify_cmd."

    if binary == "systemctl":
        if len(argv) >= 2 and argv[1].lower() in ("is-active", "status", "show"):
            return True, ""
        return False, "Only passive systemctl checks (is-active, status, show) are allowed in prod verify_cmd."

    if binary == "curl":
        urls: List[str] = []
        idx = 1
        while idx < len(argv):
            tok = argv[idx]
            low = tok.lower()
            if low in _CURL_MUTATING_FLAGS or any(low.startswith(f + "=") for f in _CURL_MUTATING_FLAGS):
                return False, f"Mutating curl flag '{tok}' is strictly forbidden in prod verify_cmd (NO SYNTHETIC IN PROD)."
            if low in ("-x", "--request"):
                if idx + 1 >= len(argv):
                    return False, "curl -X/--request missing HTTP method."
                method = argv[idx + 1].upper()
                if method not in ("GET", "HEAD"):
                    return False, f"Non-read-only HTTP method '{method}' is strictly forbidden in prod verify_cmd."
                idx += 2
                continue
            if low.startswith("--request="):
                method = tok.split("=", 1)[1].upper()
                if method not in ("GET", "HEAD"):
                    return False, f"Non-read-only HTTP method '{method}' is strictly forbidden in prod verify_cmd."
            elif tok.startswith(("http://", "https://")):
                urls.append(tok)
            idx += 1
        if not urls:
            return False, "curl prod verify_cmd must specify an explicit passive http(s) health/version URL."
        for u in urls:
            ok, reason = _validate_passive_http_url(u)
            if not ok:
                return False, reason
        return True, ""

    if binary == "wget":
        urls = []
        idx = 1
        while idx < len(argv):
            tok = argv[idx]
            low = tok.lower()
            if low in _WGET_MUTATING_FLAGS or any(low.startswith(f + "=") for f in _WGET_MUTATING_FLAGS):
                return False, f"Mutating wget flag '{tok}' is strictly forbidden in prod verify_cmd."
            if low == "--method":
                if idx + 1 >= len(argv) or argv[idx + 1].upper() not in ("GET", "HEAD"):
                    return False, "wget --method in prod verify_cmd must be GET or HEAD."
                idx += 2
                continue
            if low.startswith("--method="):
                method = tok.split("=", 1)[1].upper()
                if method not in ("GET", "HEAD"):
                    return False, f"Non-read-only HTTP method '{method}' is strictly forbidden in prod verify_cmd."
            elif tok.startswith(("http://", "https://")):
                urls.append(tok)
            idx += 1
        if not urls:
            return False, "wget prod verify_cmd must specify an explicit passive http(s) health/version URL."
        for u in urls:
            ok, reason = _validate_passive_http_url(u)
            if not ok:
                return False, reason
        return True, ""

    return (
        False,
        f"Command '{binary}' is not in the passive production verify allowlist. "
        "Allowed: http_get:<health_url>, kubectl rollout status/get/describe, helm status, "
        "docker inspect/ps/service ps, systemctl is-active/status, read-only curl/wget GET on health/version endpoints.",
    )


def _scan_literal_secrets(obj: Any, path: str, errors: List[str]) -> None:
    """Recursively reject literal secret/password/token fields (must use *_env instead)."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            key_str = str(k)
            full_path = f"{path}.{key_str}" if path else key_str
            if RE_LITERAL_SECRET_KEY.match(key_str) and not key_str.lower().endswith("_env"):
                if isinstance(v, str) and v.strip():
                    errors.append(
                        f"Secret hygiene violation at '{full_path}': literal secret value forbidden. "
                        f"Use '{key_str}_env' pointing to an environment variable instead."
                    )
            _scan_literal_secrets(v, full_path, errors)
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _scan_literal_secrets(item, f"{path}[{idx}]", errors)


def _is_loopback_bind(bind_val: str) -> bool:
    raw = bind_val.strip()
    if "://" in raw:
        host = urllib.parse.urlparse(raw).hostname or ""
    else:
        if raw.startswith("[") and "]" in raw:
            host = raw[1:raw.index("]")]
        else:
            host = raw.split(":", 1)[0]
    return host.lower() in ("127.0.0.1", "localhost", "::1")


def _extract_deploy_spec(rule: Dict[str, Any]) -> Dict[str, Any]:
    nested = rule.get("deploy") if isinstance(rule.get("deploy"), dict) else {}
    return {
        "deploy_cmd": rule.get("deploy_cmd") or nested.get("deploy_cmd"),
        "verify_cmd": rule.get("verify_cmd") or nested.get("verify_cmd"),
        "rollback_cmd": rule.get("rollback_cmd") or nested.get("rollback_cmd"),
        "accountable_human": rule.get("accountable_human") or nested.get("accountable_human") or "",
        "canary_watch": rule.get("canary_watch") if isinstance(rule.get("canary_watch"), dict) else nested.get("canary_watch"),
        "synthetic_tests": bool(rule.get("synthetic_tests") or nested.get("synthetic_tests") or rule.get("run_e2e_in_prod") or nested.get("run_e2e_in_prod")),
    }


def validate_events_config(
    events_cfg: Dict[str, Any],
    project_root: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Fail-closed validator for the `events:` configuration manifest.
    Returns {"valid": bool, "errors": [...], "warnings": [...], "enabled": bool, "mode": str}.
    """
    errors: List[str] = []
    warnings: List[str] = []

    if not isinstance(events_cfg, dict):
        return {
            "valid": False,
            "errors": ["`events` configuration block must be a mapping."],
            "warnings": [],
            "enabled": False,
            "mode": "off",
        }

    enabled = bool(events_cfg.get("enabled", False))
    mode = str(events_cfg.get("mode", "off")).strip().lower()
    if mode not in VALID_EVENT_MODES:
        errors.append(f"Invalid events.mode '{mode}'. Allowed: {', '.join(VALID_EVENT_MODES)}.")

    if enabled and mode == "off":
        warnings.append("events.enabled is True while events.mode is 'off'; set mode to 'daemon', 'hooks', or 'ci'.")

    # Secret hygiene applies even when disabled so secrets never sit in config.yml
    _scan_literal_secrets(events_cfg, "events", errors)

    iso = str(events_cfg.get("workspace_isolation", "worktree")).strip().lower()
    if iso != "worktree":
        errors.append(
            f"events.workspace_isolation='{iso}' is forbidden: background solvers must always use 'worktree' "
            "to protect the developer's main working directory."
        )

    # Daemon block checks
    daemon = events_cfg.get("daemon") if isinstance(events_cfg.get("daemon"), dict) else {}
    wake_policy = str(daemon.get("wake_policy", "auto_respawn_on_ide")).strip().lower()
    if wake_policy not in VALID_WAKE_POLICIES:
        errors.append(f"Invalid events.daemon.wake_policy '{wake_policy}'. Allowed: {', '.join(VALID_WAKE_POLICIES)}.")

    wh_bind = daemon.get("local_webhook_bind")
    allow_non_loopback = bool(daemon.get("allow_non_loopback_webhook", False))
    if wh_bind is not None and str(wh_bind).strip():
        if not _is_loopback_bind(str(wh_bind)) and not allow_non_loopback:
            errors.append(
                f"events.daemon.local_webhook_bind='{wh_bind}' binds a non-loopback address without "
                "allow_non_loopback_webhook=true."
            )

    dash_host = str(daemon.get("dashboard_host", "127.0.0.1")).strip()
    if not _is_loopback_bind(dash_host):
        errors.append(f"events.daemon.dashboard_host='{dash_host}' must be loopback (127.0.0.1 / localhost).")

    dash_port = daemon.get("dashboard_port", 8788)
    if not isinstance(dash_port, int) or not (1024 <= dash_port <= 65535):
        errors.append(f"events.daemon.dashboard_port must be an integer between 1024 and 65535 (got {dash_port!r}).")

    qh = daemon.get("quiet_hours") if isinstance(daemon.get("quiet_hours"), dict) else {}
    if qh.get("enabled", False):
        win = str(qh.get("window", "")).strip()
        if not RE_HHMM_WINDOW.match(win):
            errors.append(f"Invalid events.daemon.quiet_hours.window '{win}' (expected 'HH:MM-HH:MM').")
        q_max = str(qh.get("max_action_tier", "L3_solve")).strip()
        if q_max not in ACTION_TIER_RANK:
            errors.append(f"Invalid events.daemon.quiet_hours.max_action_tier '{q_max}'.")

    budgets = daemon.get("budgets") if isinstance(daemon.get("budgets"), dict) else {}
    max_daily = budgets.get("max_daily_cost_usd", 5.0)
    if not isinstance(max_daily, (int, float)) or float(max_daily) <= 0:
        errors.append("events.daemon.budgets.max_daily_cost_usd must be a positive number.")
    p0_res = budgets.get("p0_reserve_pct", 0.30)
    if not isinstance(p0_res, (int, float)) or not (0.0 <= float(p0_res) <= 0.8):
        errors.append("events.daemon.budgets.p0_reserve_pct must be between 0.0 and 0.8.")
    max_runs_hr = budgets.get("max_llm_runs_per_hour", 10)
    if not isinstance(max_runs_hr, int) or max_runs_hr < 1:
        errors.append("events.daemon.budgets.max_llm_runs_per_hour must be an integer >= 1.")
    hard_to = budgets.get("hard_job_timeout_sec", 900)
    if not isinstance(hard_to, int) or hard_to < 30:
        errors.append("events.daemon.budgets.hard_job_timeout_sec must be an integer >= 30.")

    # Executors checks
    executors = events_cfg.get("executors") if isinstance(events_cfg.get("executors"), dict) else {}
    l3_strat = str(executors.get("l3_strategy", "ide_inbox")).strip().lower()
    if l3_strat not in VALID_L3_STRATEGIES:
        errors.append(f"Invalid events.executors.l3_strategy '{l3_strat}'. Allowed: {', '.join(VALID_L3_STRATEGIES)}.")
    ba = executors.get("builtin_analyzer") if isinstance(executors.get("builtin_analyzer"), dict) else {}
    ba_prov = str(ba.get("provider", "openai_compatible")).strip().lower()
    if ba_prov not in VALID_ANALYZER_PROVIDERS:
        errors.append(f"Invalid events.executors.builtin_analyzer.provider '{ba_prov}'.")
    if l3_strat == "custom_cli_cmd":
        cli_cmd = executors.get("custom_cli_cmd")
        argv, cli_err = _split_argv(cli_cmd)
        if cli_err or not argv:
            errors.append(f"events.executors.custom_cli_cmd is required and must be shell-free when l3_strategy='custom_cli_cmd': {cli_err}")
    if executors.get("repro_cmd"):
        _, repro_err = _split_argv(executors["repro_cmd"])
        if repro_err:
            errors.append(f"events.executors.repro_cmd is unsafe: {repro_err}")

    # Dedup checks
    dedup = events_cfg.get("dedup") if isinstance(events_cfg.get("dedup"), dict) else {}
    approval_pol = str(dedup.get("rule_approval_policy", "human_approve_only")).strip().lower()
    if approval_pol not in VALID_RULE_APPROVAL_POLICIES:
        errors.append(
            f"events.dedup.rule_approval_policy='{approval_pol}' is not allowed: "
            "agent-proposed dedup rules require explicit human approval ('human_approve_only')."
        )

    # Sources validation
    sources_raw = events_cfg.get("sources") or []
    source_map: Dict[str, Dict[str, Any]] = {}
    if not isinstance(sources_raw, list):
        errors.append("events.sources must be a list.")
    else:
        for idx, src in enumerate(sources_raw):
            if not isinstance(src, dict):
                errors.append(f"events.sources[{idx}] must be a mapping.")
                continue
            sid = str(src.get("id", "")).strip()
            try:
                validate_safe_identifier(sid, label=f"events.sources[{idx}].id")
            except ValueError as exc:
                errors.append(str(exc))
                continue
            if sid in source_map:
                errors.append(f"Duplicate source id '{sid}' in events.sources.")
                continue
            stype = str(src.get("type", "")).strip().lower()
            if stype not in VALID_SOURCE_TYPES:
                errors.append(f"Source '{sid}': invalid type '{stype}'. Allowed: {', '.join(VALID_SOURCE_TYPES)}.")
            default_trust = "untrusted" if stype in ("mail_imap", "custom_pipe") else (
                "trusted" if stype == "internal_bus" else "semi_trusted"
            )
            trust = str(src.get("trust_level", default_trust)).strip().lower()
            if trust not in VALID_TRUST_LEVELS:
                errors.append(f"Source '{sid}': invalid trust_level '{trust}'.")
            if stype == "mail_imap" and trust != "untrusted":
                errors.append(
                    f"Source '{sid}': mail_imap sources must remain trust_level='untrusted' "
                    "to defend against indirect prompt injection."
                )
            catchup = str(src.get("catchup_mode", "batch_digest")).strip().lower()
            if catchup not in VALID_CATCHUP_MODES:
                errors.append(f"Source '{sid}': invalid catchup_mode '{catchup}'.")
            if stype == "custom_pipe":
                _, pipe_err = _split_argv(src.get("cmd"))
                if pipe_err:
                    errors.append(f"Source '{sid}': invalid custom_pipe cmd: {pipe_err}")
            if stype == "chat_intake":
                raw_allowed = src.get("allowed_user_ids")
                valid_ids = [
                    str(u).strip()
                    for u in (raw_allowed if isinstance(raw_allowed, list) else [])
                    if str(u).strip()
                ]
                if not valid_ids:
                    errors.append(
                        f"Source '{sid}': chat_intake requires a non-empty 'allowed_user_ids' list "
                        "(fail-closed against unauthorized prompt injection)."
                    )
            source_map[sid] = {"type": stype, "trust_level": trust, "raw": src}

    # Rules validation
    rules_raw = events_cfg.get("rules") or []
    seen_rules = set()
    if not isinstance(rules_raw, list):
        errors.append("events.rules must be a list.")
    else:
        for idx, rule in enumerate(rules_raw):
            if not isinstance(rule, dict):
                errors.append(f"events.rules[{idx}] must be a mapping.")
                continue
            rid = str(rule.get("id", "")).strip()
            try:
                validate_safe_identifier(rid, label=f"events.rules[{idx}].id")
            except ValueError as exc:
                errors.append(str(exc))
                continue
            if rid in seen_rules:
                errors.append(f"Duplicate rule id '{rid}' in events.rules.")
                continue
            seen_rules.add(rid)

            tier = str(rule.get("action_tier", "L1_register")).strip()
            if tier not in ACTION_TIER_RANK:
                errors.append(f"Rule '{rid}': invalid action_tier '{tier}'. Allowed: {', '.join(ACTION_TIERS)}.")
                continue

            linked_sources = rule.get("sources") or []
            if not isinstance(linked_sources, list):
                errors.append(f"Rule '{rid}': sources must be a list of source ids.")
                linked_sources = []

            for sid in linked_sources:
                if sid not in source_map:
                    errors.append(f"Rule '{rid}': references unknown source '{sid}'.")
                    continue
                src_trust = source_map[sid]["trust_level"]
                if src_trust == "untrusted" and ACTION_TIER_RANK[tier] > ACTION_TIER_RANK["L2_analyze"]:
                    errors.append(
                        f"Trust boundary violation in rule '{rid}': untrusted source '{sid}' "
                        f"cannot trigger action_tier='{tier}' (maximum allowed is 'L2_analyze')."
                    )

            if rule.get("repro_cmd"):
                _, r_repro_err = _split_argv(rule["repro_cmd"])
                if r_repro_err:
                    errors.append(f"Rule '{rid}': unsafe repro_cmd: {r_repro_err}")

            # Deploy safety gates (L4 / L5)
            if tier in ("L4_deploy_nonprod", "L5_deploy_prod"):
                dep = _extract_deploy_spec(rule)
                for req_field in ("deploy_cmd", "verify_cmd", "rollback_cmd"):
                    val = dep.get(req_field)
                    if not val or (isinstance(val, str) and not val.strip()):
                        errors.append(
                            f"Rule '{rid}' ({tier}): missing mandatory '{req_field}'. "
                            "Deploy rules fail closed without deploy_cmd, verify_cmd, and rollback_cmd."
                        )
                    elif req_field != "verify_cmd" or tier == "L4_deploy_nonprod":
                        # Validate shell safety for deploy/rollback and nonprod verify
                        if isinstance(val, str) and val.strip().lower().startswith("http_get:"):
                            ok_u, u_err = _validate_passive_http_url(val.strip()[len("http_get:"):])
                            if not ok_u:
                                errors.append(f"Rule '{rid}' ({tier}): invalid {req_field}: {u_err}")
                        else:
                            _, cmd_err = _split_argv(val)
                            if cmd_err:
                                errors.append(f"Rule '{rid}' ({tier}): unsafe {req_field}: {cmd_err}")

                if tier == "L5_deploy_prod":
                    if not str(dep.get("accountable_human", "")).strip():
                        errors.append(
                            f"Rule '{rid}' (L5_deploy_prod): missing mandatory 'accountable_human'."
                        )
                    cw = dep.get("canary_watch")
                    if not isinstance(cw, dict) or int(cw.get("window_sec", 0) or 0) < 60:
                        errors.append(
                            f"Rule '{rid}' (L5_deploy_prod): missing mandatory 'canary_watch' with window_sec >= 60."
                        )
                    if dep.get("synthetic_tests"):
                        errors.append(
                            f"Rule '{rid}' (L5_deploy_prod): synthetic_tests / run_e2e_in_prod is strictly forbidden in production."
                        )
                    if dep.get("verify_cmd"):
                        ok_pv, pv_err = validate_prod_verify_command(dep["verify_cmd"])
                        if not ok_pv:
                            errors.append(f"Rule '{rid}' (L5_deploy_prod): {pv_err}")

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "enabled": enabled,
        "mode": mode,
        "source_count": len(source_map),
        "rule_count": len(seen_rules),
        "shadow_mode": bool(events_cfg.get("shadow_mode", True)),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate NGPowers events configuration (fail-closed).")
    parser.add_argument("--dir", dest="project_root", default=None, help="Target project root")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    root = os.path.abspath(args.project_root or get_project_root())
    cfg = get_events_config(root)
    report = validate_events_config(cfg, project_root=root)

    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        status = "VALID" if report["valid"] else "INVALID"
        print(f"[ngpowers-events config] {status} (enabled={report['enabled']}, mode={report['mode']}, shadow={report['shadow_mode']})")
        for w in report["warnings"]:
            print(f"  WARN: {w}")
        for e in report["errors"]:
            print(f"  ERROR: {e}")

    sys.exit(0 if report["valid"] else 1)


if __name__ == "__main__":
    main()

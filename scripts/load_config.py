#!/usr/bin/env python3
import copy
import json
import os
import re
import site
import sys
from typing import Any, Dict, Optional, Tuple
import yaml

SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")

AGENT_ENV_DIRS = frozenset({
    ".ngpowers", ".agents", ".cursor", ".claude", ".windsurf",
    ".opencode", ".qwen", ".vscode", ".gigacode", ".worktrees",
})


def is_junction_or_symlink(path: str) -> bool:
    """Return True when path is a symbolic link or Windows Directory Junction / reparse point."""
    if not path:
        return False
    if os.path.islink(path):
        return True
    if hasattr(os.path, "isjunction") and os.path.isjunction(path):
        return True
    if sys.platform == "win32":
        try:
            st = os.lstat(path)
            if hasattr(st, "st_file_attributes") and (st.st_file_attributes & 0x400):
                return True
        except OSError:
            pass
    return False


def validate_safe_identifier(value: str, label: str = "identifier") -> str:
    """Validate an identifier so it cannot contain path traversal or shell metacharacters."""
    if not isinstance(value, str):
        raise ValueError(f"Unsafe {label}: {value!r}")
    cleaned = value.strip()
    if (
        not cleaned
        or ".." in cleaned
        or "/" in cleaned
        or "\\" in cleaned
        or "\x00" in cleaned
        or ":" in cleaned
        or not SAFE_ID_RE.match(cleaned)
    ):
        raise ValueError(f"Unsafe {label}: {value!r}")
    return cleaned


def ensure_within_root(base_dir: str, candidate_path: str, label: str = "path") -> str:
    """Resolve candidate_path and verify it stays strictly within base_dir."""
    base_real = os.path.realpath(os.path.abspath(base_dir))
    cand_raw = candidate_path if os.path.isabs(candidate_path) else os.path.join(base_real, candidate_path)
    cand_real = os.path.realpath(os.path.abspath(cand_raw))
    try:
        common = os.path.commonpath([base_real, cand_real])
    except ValueError as exc:
        raise ValueError(f"Path traversal blocked for {label}: {candidate_path!r}") from exc
    if common != base_real:
        raise ValueError(f"Path traversal blocked for {label}: {candidate_path!r}")
    return cand_real


def normalize_rel_path(raw_path: str) -> str:
    """Normalize a relative POSIX path, stripping leading './' and '/' without mangling dotfiles."""
    norm = str(raw_path or "").strip().strip('"').replace("\\", "/")
    while norm.startswith("/") or norm.startswith("./"):
        norm = norm[1:] if norm.startswith("/") else norm[2:]
    return norm


def get_framework_root():
    """
    Returns the canonical root directory of the NGPowers framework repository (FRAMEWORK_ROOT).
    Supports environment overrides, editable repo checkout, and wheel share/ngpowers installs.
    """
    for env_key in ("FRAMEWORK_ROOT", "NGPOWERS_ROOT"):
        env_val = os.environ.get(env_key)
        if env_val and os.path.isdir(env_val):
            cand = os.path.abspath(env_val)
            if os.path.isdir(os.path.join(cand, "scripts")):
                return cand

    real_script = os.path.realpath(__file__)
    candidate = os.path.dirname(os.path.dirname(real_script))
    if os.path.isdir(os.path.join(candidate, "scripts")) and os.path.isdir(os.path.join(candidate, "skills")):
        return candidate

    wheel_candidates = [
        os.path.join(sys.prefix, "share", "ngpowers"),
        os.path.join(sys.base_prefix, "share", "ngpowers"),
    ]
    try:
        user_base = site.getuserbase()
        if user_base:
            wheel_candidates.append(os.path.join(user_base, "share", "ngpowers"))
    except Exception:
        pass
    for wc in wheel_candidates:
        if os.path.isdir(os.path.join(wc, "scripts")) and os.path.isdir(os.path.join(wc, "skills")):
            return os.path.abspath(wc)

    return candidate


_SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")


def get_framework_version(framework_root: Optional[str] = None) -> str:
    """Resolve NGPowers framework version from VERSION SSOT, plugin.json, or package metadata."""
    fw_root = os.path.abspath(framework_root or get_framework_root())
    version_file = os.path.join(fw_root, "VERSION")
    if os.path.isfile(version_file):
        try:
            with open(version_file, "r", encoding="utf-8") as f:
                for line in f:
                    val = line.strip()
                    if val:
                        return val
        except OSError:
            pass

    manifest_path = os.path.join(fw_root, "plugin.json")
    if os.path.isfile(manifest_path):
        try:
            with open(manifest_path, "r", encoding="utf-8") as f:
                ver = json.load(f).get("version")
            if ver:
                return str(ver).strip()
        except (OSError, json.JSONDecodeError):
            pass

    try:
        from importlib.metadata import version
        return version("ngpowers")
    except Exception:
        return "0.0.0-dev"


def bump_framework_version(new_version: str, framework_root: Optional[str] = None) -> Dict[str, Any]:
    """Validate SemVer and atomically update VERSION SSOT, plugin.json, and README.md."""
    clean_ver = str(new_version or "").strip().lstrip("vV")
    if not _SEMVER_RE.match(clean_ver):
        raise ValueError(f"Invalid SemVer version '{new_version}'. Expected X.Y.Z (e.g. 2.1.0).")

    fw_root = os.path.abspath(framework_root or get_framework_root())
    old_ver = get_framework_version(fw_root)
    updated_files = []

    version_path = os.path.join(fw_root, "VERSION")
    with open(version_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(f"{clean_ver}\n")
    updated_files.append("VERSION")

    manifest_path = os.path.join(fw_root, "plugin.json")
    if os.path.isfile(manifest_path):
        with open(manifest_path, "r", encoding="utf-8") as f:
            manifest_data = json.load(f)
        manifest_data["version"] = clean_ver
        with open(manifest_path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(manifest_data, f, indent=2, ensure_ascii=False)
            f.write("\n")
        updated_files.append("plugin.json")

    readme_path = os.path.join(fw_root, "README.md")
    if os.path.isfile(readme_path):
        with open(readme_path, "r", encoding="utf-8") as f:
            readme_text = f.read()
        new_readme, count = re.subn(
            r"^(#\s+NGPowers\s+\(`v)[^`]+(`\))",
            rf"\g<1>{clean_ver}\g<2>",
            readme_text,
            count=1,
            flags=re.MULTILINE,
        )
        if count > 0 and new_readme != readme_text:
            with open(readme_path, "w", encoding="utf-8", newline="\n") as f:
                f.write(new_readme)
            updated_files.append("README.md")

    return {
        "status": "success",
        "old_version": old_ver,
        "new_version": clean_ver,
        "updated_files": updated_files,
    }


def bootstrap_framework_paths():
    """Ensures NGPowers core scripts and all skill script directories are on sys.path."""
    fw_root = get_framework_root()
    core_scripts = os.path.join(fw_root, "scripts")
    if os.path.isdir(core_scripts) and core_scripts not in sys.path:
        sys.path.insert(0, core_scripts)

    skills_dir = os.path.join(fw_root, "skills")
    if os.path.isdir(skills_dir):
        for skill_name in os.listdir(skills_dir):
            skill_scripts = os.path.join(skills_dir, skill_name, "scripts")
            if os.path.isdir(skill_scripts) and skill_scripts not in sys.path:
                sys.path.insert(0, skill_scripts)
    return fw_root


bootstrap_framework_paths()


def _is_configured_ngpowers_root(root_dir: str) -> bool:
    """Return True when root_dir contains an explicit NGPowers config, profile, or install manifest."""
    for env_dir in (".ngpowers", ".agents"):
        base = os.path.join(root_dir, env_dir)
        if not os.path.isdir(base):
            continue
        for marker in ("config.yml", "config.yaml", ".installed_manifest.json", "profile.yml"):
            if os.path.isfile(os.path.join(base, marker)):
                return True
    return False


def get_project_root(target_dir=None):
    """
    Resolves the root directory of the active user project (PROJECT_ROOT).
    Never uses __file__ so that external projects at any nesting depth do not conflict with FRAMEWORK_ROOT.
    Prioritizes explicit .ngpowers / .agents markers before falling back to .git / service_spec.md.
    """
    if target_dir and os.path.exists(target_dir):
        start_dir = os.path.abspath(target_dir)
        if os.path.isfile(start_dir):
            start_dir = os.path.dirname(start_dir)
    elif os.environ.get("PROJECT_ROOT") and os.path.exists(os.environ["PROJECT_ROOT"]):
        return os.path.abspath(os.environ["PROJECT_ROOT"])
    else:
        start_dir = os.path.abspath(os.getcwd())

    if os.path.basename(start_dir) in (".ngpowers", ".agents"):
        start_dir = os.path.dirname(start_dir)

    home_norm = os.path.normcase(os.path.abspath(os.path.expanduser("~")))
    start_norm = os.path.normcase(os.path.abspath(start_dir))
    ngp_home_env = os.environ.get("NGPOWERS_HOME")
    ngp_home_norm = os.path.normcase(os.path.abspath(ngp_home_env)) if ngp_home_env else ""

    # Pass 1: Prioritize NGPowers installation markers (.ngpowers or .agents).
    # Ignore $HOME/.ngpowers and $NGPOWERS_HOME when resolving a nested project root.
    # If the nearest marker is unconfigured (e.g. child `.agents/skills` or stray `.ngpowers/state.db`),
    # prefer an enclosing configured polyrepo workspace root if one exists.
    marker_candidates = []
    curr = start_dir
    while curr != os.path.dirname(curr):
        curr_norm = os.path.normcase(os.path.abspath(curr))
        skip_global_home = (curr_norm == home_norm and start_norm != home_norm)
        if ngp_home_norm and start_norm != curr_norm:
            cand_ngp = os.path.normcase(os.path.abspath(os.path.join(curr, ".ngpowers")))
            if cand_ngp == ngp_home_norm:
                skip_global_home = True
        if not skip_global_home:
            if os.path.exists(os.path.join(curr, ".ngpowers")) or os.path.exists(os.path.join(curr, ".agents")):
                marker_candidates.append(curr)
        curr = os.path.dirname(curr)

    if marker_candidates:
        nearest = marker_candidates[0]
        if _is_configured_ngpowers_root(nearest):
            return nearest
        for ancestor in marker_candidates[1:]:
            if _is_configured_ngpowers_root(ancestor):
                return ancestor
        return nearest

    # Pass 2: Fallback to repository/spec markers for uninitialized projects
    curr = start_dir
    while curr != os.path.dirname(curr):
        if os.path.exists(os.path.join(curr, "service_spec.md")) or os.path.exists(os.path.join(curr, ".git")):
            return curr
        curr = os.path.dirname(curr)

    return start_dir


def resolve_project_root_from_db(db_path=None, target_dir=None):
    """Safely resolves PROJECT_ROOT from a state.db file path without fragile '..' traversal."""
    if db_path:
        abs_db = os.path.abspath(db_path)
        db_dir = os.path.dirname(abs_db)
        if os.path.basename(db_dir) in (".ngpowers", ".agents"):
            return os.path.dirname(db_dir)
        return get_project_root(db_dir)
    return get_project_root(target_dir)

def resolve_config_path(project_root=None):
    if not project_root:
        project_root = get_project_root()
    candidates = [
        os.path.join(project_root, ".ngpowers", "config.yml"),
        os.path.join(project_root, ".agents", "config.yml"),
        os.path.join(project_root, ".ngpowers", "config.yaml"),
        os.path.join(project_root, ".agents", "config.yaml"),
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    return candidates[0]

def _deep_merge(defaults, override):
    """Recursively merges override dict into a copy of defaults dict."""
    merged = {}
    for k, v in defaults.items():
        if isinstance(v, dict) and isinstance(override.get(k), dict):
            merged[k] = _deep_merge(v, override[k])
        elif k in override:
            merged[k] = override[k]
        else:
            merged[k] = v
    for k, v in override.items():
        if k not in merged:
            merged[k] = v
    return merged


_TEMPLATE_DEFAULT_CONFIG_CACHE: Optional[Dict[str, Any]] = None


def _build_fallback_default_config() -> Dict[str, Any]:
    """Structural fallback default configuration used if templates/config.yml is unavailable."""
    return {
        "version": "2.0",
        "project": {"name": "Unknown", "type": "monorepo", "primary_language": "go"},
        "profile": {
            "install_scope": "project",
            "org_mode": "small_team",
            "lifecycle_scope": "pdlc",
            "pdlc_subscope": "all",
            "pdlc_depth": "standard",
            "pslc_autonomy": "R2",
            "bridge_transport": "local_db",
            "mcp_mode": "core",
            "agent_roster": "lean",
            "include_admin_skills": False,
            "stacks": [],
            "addons": [],
            "ides": [],
        },
        "context_overlays": [],
        "specs": {
            "topology": "capability",
            "strict_validation": True,
            "enforce_rfc2119_must": False,
            "store": {"mode": "local", "name": "", "references": []},
        },
        "documentation": {
            "root_dir": "docs",
            "active_dir": "docs/active",
            "epics_dir": "docs/epics",
            "archive_dir": "docs/archive",
            "mode": "local",
            "repo_url": "",
            "anti_slop": {"mode": "advisory", "max_score": 25},
            "size_budgets": {
                "mode": "advisory",
                "purpose_max_bytes": 8192,
                "prd_max_bytes": 18432,
                "task_max_bytes": 8192,
                "walkthrough_max_bytes": 8192,
                "subtask_spec_max_bytes": 12288,
                "epic_max_bytes": 24576,
            },
        },
        "git": {
            "strategy": "tracker_based",
            "target_branch": "main",
            "tracker_prefix": "NGP",
            "use_pull_requests": True,
            "branch_prefixes": {
                "feature": "feat/",
                "bugfix": "fix/",
                "hotfix": "hotfix/",
                "chore": "chore/",
            },
            "branch_template": "{tracker_id}_{description}",
            "commit_template": "{tracker_id}: {description}",
        },
        "tracker": {
            "mode": "local_ephemeral",  # local_ephemeral | external_single | polyrepo_per_component | monorepo_multi_tracker | hybrid
            "default_prefix": "NGP",
            "commit_id_policy": "optional",  # required | external_only | optional | none
            "legacy_prefixes": [],
            "external_system": "",  # jira | linear | github | gitlab | youtrack | ""
        },
        "governance": {
            "fail_mode": "closed",
            "require_accountable_human": True,
            "require_human_spec_approval": True,
            "audit_log_path": ".ngpowers/audit.jsonl",
            "external_policy_hooks": [],
            "delegation_hook_mode": "auto",
        },
        "harness": {
            "runtime": "local",
            "guardrails": {"pii": True, "secrets": True, "jailbreak": True},
        },
        "telemetry": {
            "mandatory": False,
            "export": ["html", "jsonl"],
        },
        "verify": {
            "min_test_coverage": 80.0,
            "min_diff_coverage": 80.0,
            "strict_spec_drift": False,
            "enforce_test_honesty": True,
            "enforce_traceability": "auto",
            "enforce_diff_coverage": True,
            "enforce_contract_diff": "auto",
            "require_coverage_report": False,
            "default_execution_tier": "pr_gate",
            "testing_tiers": {
                "unit": {"enabled": True, "min_coverage": 80.0},
                "api_e2e": {
                    "enabled": False,
                    "path": "",
                    "repo_mode": "auto",
                    "command": "",
                    "pr_command": "",
                    "release_command": "",
                },
                "ui_e2e": {
                    "enabled": False,
                    "path": "",
                    "repo_mode": "auto",
                    "command": "",
                    "pr_command": "",
                    "release_command": "",
                },
            },
        },
        "test_honesty": {
            "forbidden_sql_tables": [],
            "forbidden_db_clean_hooks": [],
            "duplicate_e2e_prefixes": [],
            "business_api_tokens": ["/api/"],
            "custom_assert_helpers": [],
        },
        "pslc": {
            "orr_enforcement": "strict_only",  # strict_only | always | advisory | off
            "hitl_token_ttl_minutes": 30,
            "runtime": {
                "mode": "",  # kubernetes | docker_compose | docker_swarm | systemd | release_artifact | local_dev
                "namespace": "",
                "stack": "",
                "compose_file": "",
                "deploy_target": "local",  # local | ssh | ci
            },
            "orr": {
                "min_bus_factor": None,  # None -> 1 for org_mode=solo, 2 for high-tier in team modes
                "require_custom_runbooks_for_high_tier": False,
            },
            "environments": {
                "local": {"max_autonomy": "R5", "hitl_required": False},
                "stage": {"max_autonomy": "R4", "hitl_required": False},
                "prod": {"max_autonomy": "R2", "hitl_required": True, "require_rollback_plan": True},
            },
            "context_connectors": {
                "logs_mcp": "",
                "metrics_mcp": "",
                "traces_mcp": "local_otel",
                "cmdb_mcp": "",
                "itsm_mcp": "",
                "allowed_log_dirs": [],
                "local_commands": {},
            },
            "anti_degradation": {
                "manual_task_quota_pct": 15,
                "no_ai_drill_interval_days": 30,
            },
        },
        "observability": {
            "timeout_seconds": 10,
            "signals_dir": "docs/signals",
            "prometheus": {
                "enabled": False,
                "url": "",
                "token_env": "",
                "queries": {},
            },
            "grafana": {
                "enabled": False,
                "url": "",
                "token_env": "GRAFANA_API_TOKEN",
                "dashboard_uids": [],
            },
            "loki": {
                "enabled": False,
                "url": "",
                "token_env": "",
                "queries": {},
            },
            "local_commands": {},
            "mcp_hints": {},
        },
        "product": {
            "context_file": "docs/product/product_context.md",
            "ost_file": "docs/product/opportunity_tree.md",
            "backlog_file": "docs/product/backlog.md",
            "backlog_dir": "docs/product/backlog",
            "scoring_model": "hybrid",
            "weights": {"value": 0.4, "engagement": 0.3, "quality": 0.3},
            "require_evidence_for_promotion": True,
            "outcome_review_after_days": 14,
        },
        "security": {
            "strictness": "maximum",
            "risk_adaptive": True,
            "high_risk_path_patterns": [
                "auth", "iam", "rbac", "oauth", "jwt", "crypto", "secret", "token",
                "sql", "migration", "k8s", "helm", "terraform", "dockerfile",
                ".github/workflows", "trading", "order", "execution", "wallet",
                "payment", "billing", "exchange", "mcp", "gateway", "middleware",
            ],
            "asvs_level": "L3",
            "require_all_applicable_scanners": True,
            "block_on_severities": ["CRITICAL", "HIGH"],
            "require_negative_security_tests": True,
            "require_variant_analysis": True,
            "sync_findings_to_po_backlog": True,
            "exclude_paths": [],
        },
        "events": {
            "enabled": False,
            "mode": "off",  # off | hooks | ci | daemon | broker
            "shadow_mode": True,
            "workspace_isolation": "worktree",
            "daemon": {
                "wake_policy": "auto_respawn_on_ide",  # auto_respawn_on_ide | notify_only | manual
                "poll_interval_sec": 30,
                "heartbeat_interval_sec": 10,
                "startup_grace_sec": 45,
                "local_webhook_bind": None,
                "allow_non_loopback_webhook": False,
                "dashboard_host": "127.0.0.1",
                "dashboard_port": 8788,
                "max_concurrent_jobs": 2,
                "pause_on_battery": True,
                "clean_retry_worktree": False,
                "quiet_hours": {
                    "enabled": True,
                    "window": "23:00-08:00",
                    "timezone": "UTC",
                    "max_action_tier": "L3_solve",
                },
                "budgets": {
                    "max_llm_runs_per_hour": 10,
                    "max_daily_cost_usd": 5.0,
                    "p0_reserve_pct": 0.30,
                    "hard_job_timeout_sec": 900,
                },
                "retention": {
                    "worktree_ttl_hours": 48,
                    "raw_payload_ttl_days": 14,
                    "backup_interval_hours": 24,
                    "max_backups": 3,
                },
            },
            "executors": {
                "default": "builtin_analyzer",
                "l3_strategy": "ide_inbox",  # ide_inbox | builtin_analyzer | custom_cli_cmd
                "builtin_analyzer": {
                    "provider": "openai_compatible",  # openai_compatible | anthropic
                    "base_url": "http://127.0.0.1:11434/v1",
                    "api_key_env": "NGP_LLM_API_KEY",
                    "model_fast": "qwen2.5-coder:14b",
                    "model_strong": "",
                    "max_turns": 15,
                    "timeout_sec": 60,
                },
                "ide_inbox": {
                    "dir": ".ngpowers/inbox",
                    "precreate_worktree": False,
                },
                "custom_cli_cmd": [],
            },
            "dedup": {
                "burst_window_sec": 20,
                "cooldown_sec": 900,
                "global_storm_threshold": 25,
                "global_storm_window_sec": 300,
                "upstream_deploy_window_sec": 180,
                "reservoir_sample_size": 20,
                "rule_approval_policy": "human_approve_only",
                "doctor": {
                    "enabled": True,
                    "interval_minutes": 60,
                    "post_deploy_grace_minutes": 10,
                    "stale_pending_deploy_hours": 24,
                    "entropy_split_threshold": 3,
                    "volume_spike_multiplier": 10.0,
                    "flap_threshold_24h": 3,
                },
            },
            "sources": [],
            "rules": [],
            "notifications": {
                "channels": ["inbox"],
            },
        },
        "worktrees": {
            "mandatory": True,
            "workspace_dir": ".ngpowers/workspaces",
            "node_modules_mode": "auto",
            "cargo_target_dir": "auto",
            "python_venv_mode": "auto",
        },
        "hooks": {
            "enabled": True,
            "protect_kubernetes_resources": False,
            "blocked_command_patterns": [],
            "allow_non_worktree_prefixes": [".ngpowers/", ".agents/", ".cursor/", ".claude/", ".vscode/", "docs/"],
            "allow_non_worktree_exts": [".md", ".mdx", ".txt"],
        },
        "context_budget": {
            "doc_warn_bytes": 16384,
            "doc_fail_bytes": 20480,
            "scoped_rule_warn_bytes": 12288,
            "skill_desc_warn_bytes": 250,
            "skills_total_warn_bytes": 15360,
            "skills_total_fail_bytes": 20480,
            "mcp_tools_warn_count": 20,
            "static_agents_warn_count": 5,
            "service_spec_warn_bytes": 30720,
            "stale_memory_days": 30,
            "max_log_mb": 5.0,
            "max_cli_output_bytes": 4096,
            "worktrees_max_total_gb": 20.0,
            "worktree_stale_days": 3,
            "skill_binary_max_mb": 10.0,
        },
        "parallelism": {
            "shared_lock_patterns": [
                "go.mod",
                "go.sum",
                "Cargo.toml",
                "Cargo.lock",
                "package.json",
                "package-lock.json",
                "pnpm-lock.yaml",
                "yarn.lock",
                "pyproject.toml",
                "routes.*",
                "main.*",
                "db/migrations/*",
            ],
        },
        "circuit_breaker": {
            "max_file_edits_without_check": 5,
            "max_triage_errors": 5,
            "max_parallel_dev_subagents": 5,
        },
    }


def get_default_config():
    """Returns canonical NGPowers default configuration sourced from templates/config.yml (SSOT)."""
    global _TEMPLATE_DEFAULT_CONFIG_CACHE
    if _TEMPLATE_DEFAULT_CONFIG_CACHE is None:
        base = _build_fallback_default_config()
        try:
            tmpl_path = os.path.join(get_framework_root(), "templates", "config.yml")
            if os.path.isfile(tmpl_path):
                with open(tmpl_path, "r", encoding="utf-8") as f:
                    tmpl_data = yaml.safe_load(f) or {}
                if isinstance(tmpl_data, dict):
                    tmpl_clean = {k: v for k, v in tmpl_data.items() if k != "components"}
                    # Keep project.name as Unknown by default unless overridden in user config
                    if isinstance(tmpl_clean.get("project"), dict):
                        tmpl_clean["project"] = dict(tmpl_clean["project"])
                        tmpl_clean["project"]["name"] = base["project"]["name"]
                    base = _deep_merge(base, tmpl_clean)
        except Exception:
            pass
        _TEMPLATE_DEFAULT_CONFIG_CACHE = base
    return copy.deepcopy(_TEMPLATE_DEFAULT_CONFIG_CACHE)


def load_config(project_root=None):
    if not project_root:
        project_root = get_project_root()
    config_path = resolve_config_path(project_root)
    default_config = get_default_config()

    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
                if isinstance(data, dict):
                    merged = _deep_merge(default_config, data)
                    # Backward compatibility: sync legacy documentation.mode == separate_repo into specs.store
                    doc_mode = merged.get("documentation", {}).get("mode")
                    store_cfg = merged.get("specs", {}).get("store", {})
                    if doc_mode == "separate_repo" and store_cfg.get("mode") == "local":
                        store_cfg["mode"] = "separate_repo"
                    # Backward compatibility: sync legacy git.tracker_prefix into tracker.default_prefix when tracker.default_prefix is omitted
                    raw_git_prefix = str((data.get("git") or {}).get("tracker_prefix") or "").strip()
                    raw_tracker = data.get("tracker") if isinstance(data.get("tracker"), dict) else {}
                    if raw_git_prefix and not raw_tracker.get("default_prefix"):
                        merged.setdefault("tracker", {})["default_prefix"] = raw_git_prefix.upper()
                    elif raw_tracker.get("default_prefix") and not raw_git_prefix:
                        merged.setdefault("git", {})["tracker_prefix"] = str(raw_tracker["default_prefix"]).strip().upper()
                    return merged
        except Exception as e:
            print(f"Warning: Failed to load config from {config_path}: {e}", file=sys.stderr)
    return default_config


def load_profile(project_root=None):
    """Loads resolved modular profile merging .ngpowers/profile.yml over config.yml -> profile."""
    if not project_root:
        project_root = get_project_root()
    cfg = load_config(project_root)
    profile = dict(cfg.get("profile", {}))
    prof_path = os.path.join(project_root, ".ngpowers", "profile.yml")
    if os.path.isfile(prof_path):
        try:
            with open(prof_path, "r", encoding="utf-8") as f:
                raw = yaml.safe_load(f) or {}
                override = raw.get("profile", raw) if isinstance(raw, dict) else {}
                if isinstance(override, dict):
                    profile = _deep_merge(profile, override)
        except Exception:
            pass
    return profile


def get_governance_config(project_root=None):
    return load_config(project_root).get("governance", {})


def get_pslc_config(project_root=None):
    return load_config(project_root).get("pslc", {})


def get_observability_config(project_root=None):
    return load_config(project_root).get("observability", {})


def get_product_config(project_root=None):
    return load_config(project_root).get("product", {})


def get_security_config(project_root=None):
    return load_config(project_root).get("security", {})


def get_tracker_config(project_root=None):
    """Return resolved tracker configuration with legacy git.tracker_prefix fallback."""
    cfg = load_config(project_root)
    tracker_cfg = dict(cfg.get("tracker") or {})
    git_prefix = str((cfg.get("git") or {}).get("tracker_prefix") or "").strip().upper()
    if not str(tracker_cfg.get("default_prefix") or "").strip():
        tracker_cfg["default_prefix"] = git_prefix or "NGP"
    else:
        tracker_cfg["default_prefix"] = str(tracker_cfg["default_prefix"]).strip().upper()
    tracker_cfg.setdefault("mode", "local_ephemeral")
    tracker_cfg.setdefault("commit_id_policy", "optional")
    tracker_cfg.setdefault("legacy_prefixes", [])
    tracker_cfg.setdefault("external_system", "")
    return tracker_cfg


def resolve_tracker_prefix(project_root=None, service_id=None):
    """Resolve the tracker prefix for a component/service or project default."""
    cfg = load_config(project_root)
    if service_id:
        comps = cfg.get("components") or {}
        if isinstance(comps, dict):
            svc_norm = str(service_id).strip().lower()
            meta = comps.get(service_id)
            if not isinstance(meta, dict):
                for cname, cmeta in comps.items():
                    if str(cname).strip().lower() == svc_norm and isinstance(cmeta, dict):
                        meta = cmeta
                        break
            if isinstance(meta, dict):
                comp_prefix = str(meta.get("tracker_prefix") or "").strip().upper()
                if comp_prefix:
                    return comp_prefix
    tracker_cfg = get_tracker_config(project_root)
    return str(tracker_cfg.get("default_prefix") or "NGP").strip().upper() or "NGP"


def get_all_configured_prefixes(project_root=None):
    """Return deduplicated list of all active and legacy tracker prefixes configured in the project."""
    cfg = load_config(project_root)
    tracker_cfg = get_tracker_config(project_root)
    seen = []

    def _add(val):
        clean = str(val or "").strip().upper()
        if clean and clean not in seen:
            seen.append(clean)

    _add(tracker_cfg.get("default_prefix"))
    _add((cfg.get("git") or {}).get("tracker_prefix"))
    for lp in (tracker_cfg.get("legacy_prefixes") or []):
        _add(lp)
    comps = cfg.get("components") or {}
    if isinstance(comps, dict):
        for cmeta in comps.values():
            if isinstance(cmeta, dict):
                _add(cmeta.get("tracker_prefix"))
    if not seen:
        seen.append("NGP")
    return seen


def find_missing_config_keys(project_root=None):
    """Compares raw .ngpowers/config.yml on disk against get_default_config() to detect schema drift after framework updates."""
    if not project_root:
        project_root = get_project_root()
    cfg_path = resolve_config_path(project_root)
    defaults = get_default_config()
    if not os.path.isfile(cfg_path):
        return {"config_exists": False, "config_path": cfg_path, "missing_sections": sorted(defaults.keys()), "missing_keys": sorted(defaults.keys())}

    try:
        with open(cfg_path, "r", encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
        if not isinstance(raw, dict):
            raw = {}
    except Exception:
        raw = {}

    missing_sections = []
    missing_keys = []

    def _walk(def_obj, raw_obj, prefix=""):
        for k, v in def_obj.items():
            full_k = f"{prefix}.{k}" if prefix else k
            if k not in raw_obj:
                if not prefix:
                    missing_sections.append(k)
                missing_keys.append(full_k)
            elif isinstance(v, dict) and isinstance(raw_obj.get(k), dict) and v:
                _walk(v, raw_obj[k], full_k)

    _walk(defaults, raw)
    return {
        "config_exists": True,
        "config_path": cfg_path,
        "missing_sections": sorted(missing_sections),
        "missing_keys": sorted(missing_keys),
    }


def migrate_project_config(project_root=None):
    """Non-destructively backfills missing default sections/keys into .ngpowers/config.yml preserving all user values."""
    if not project_root:
        project_root = get_project_root()
    cfg_path = resolve_config_path(project_root)
    before = find_missing_config_keys(project_root)
    os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
    merged = load_config(project_root)
    with open(cfg_path, "w", encoding="utf-8") as f:
        yaml.dump(merged, f, default_flow_style=False, allow_unicode=True, sort_keys=False)
    return {
        "status": "migrated" if before["missing_keys"] or not before["config_exists"] else "up_to_date",
        "config_path": cfg_path,
        "added_sections": before["missing_sections"],
        "added_keys": before["missing_keys"],
    }


def get_specs_config(project_root=None):
    return load_config(project_root).get("specs", {})


def get_target_branch(project_root=None, component=None):
    if not project_root:
        project_root = get_project_root()
    cfg = load_config(project_root)
    if component:
        comps = cfg.get("components") or {}
        comp_cfg = {}
        if isinstance(comps, dict):
            comp_cfg = comps.get(component, {}) or {}
        elif isinstance(comps, list):
            for item in comps:
                if isinstance(item, dict) and str(item.get("name") or item.get("id") or "") == str(component):
                    comp_cfg = item
                    break
        if isinstance(comp_cfg, dict) and comp_cfg.get("target_branch"):
            return comp_cfg["target_branch"]
    git_cfg = cfg.get("git", {})
    configured = git_cfg.get("target_branch") or cfg.get("target_branch")
    if configured and configured != "main":
        return configured
    # If config has default "main" (or unset), verify against actual repository branch
    try:
        from profile_manager import _detect_default_git_branch
        detected = _detect_default_git_branch(project_root)
        if detected:
            return detected
    except Exception:
        pass
    return configured or "main"


def get_git_strategy(project_root=None):
    cfg = load_config(project_root)
    git_cfg = cfg.get("git", {})
    return git_cfg.get("strategy", "tracker_based")


def should_use_pull_requests(project_root=None):
    cfg = load_config(project_root)
    git_cfg = cfg.get("git", {})
    strategy = git_cfg.get("strategy", "tracker_based")
    if strategy == "single_branch":
        return False
    return git_cfg.get("use_pull_requests", True)


def get_docs_config(project_root=None):
    cfg = load_config(project_root)
    return cfg.get("documentation", {
        "root_dir": "docs",
        "active_dir": "docs/active",
        "epics_dir": "docs/epics",
        "archive_dir": "docs/archive",
        "mode": "local",
        "repo_url": "",
    })


def get_docs_path(doc_type="active", project_root=None):
    if not project_root:
        project_root = get_project_root()
    cfg = load_config(project_root)
    docs_cfg = cfg.get("documentation", {})
    if doc_type == "archive":
        rel = docs_cfg.get("archive_dir", "docs/archive")
    elif doc_type == "epics":
        rel = docs_cfg.get("epics_dir", "docs/epics")
    elif doc_type == "active":
        rel = docs_cfg.get("active_dir", "docs/active")
    else:
        rel = docs_cfg.get("root_dir", "docs")

    store_cfg = cfg.get("specs", {}).get("store", {})
    if store_cfg.get("mode") == "separate_repo" or docs_cfg.get("mode") == "separate_repo":
        store_name = store_cfg.get("name") or ""
        try:
            from spec_store import resolve_store_path
            store_root = resolve_store_path(store_name, project_root=project_root)
            if store_root and os.path.isdir(store_root):
                return os.path.abspath(os.path.join(store_root, rel))
        except Exception:
            pass
        repo_url = docs_cfg.get("repo_url") or ""
        if repo_url and os.path.isdir(os.path.join(project_root, repo_url)):
            return os.path.abspath(os.path.join(project_root, repo_url, rel))

    return os.path.abspath(os.path.join(project_root, rel))


def extract_task_frontmatter(task_file: str) -> Dict[str, Any]:
    """Parse optional YAML frontmatter from a task.md file, returning an empty dict on absence or error."""
    if not task_file or not os.path.isfile(task_file):
        return {}
    try:
        with open(task_file, "r", encoding="utf-8", errors="ignore") as f:
            head = f.read(4096)
        m = re.match(r"^---\r?\n(.*?)\r?\n---(?:\r?\n|$)", head, re.DOTALL)
        if not m:
            return {}
        loaded = yaml.safe_load(m.group(1))
        return loaded if isinstance(loaded, dict) else {}
    except Exception:
        return {}


def resolve_task_source_spec(
    artifact_dir: str,
    project_root: Optional[str] = None,
    task_id: Optional[str] = None,
    db: Any = None,
) -> Optional[str]:
    """Resolve the upstream epic subtask spec path from state.db (sdd_spec_id) or task.md frontmatter."""
    raw_spec = ""
    if db is not None and task_id:
        try:
            row = db.run_query(
                "SELECT sdd_spec_id FROM tasks WHERE task_id = ? LIMIT 1;",
                (task_id,),
                fetch_all=False,
            )
            if row and row[0]:
                raw_spec = str(row[0]).strip()
        except Exception:
            raw_spec = ""

    if not raw_spec and artifact_dir:
        base_dir = artifact_dir
        if not os.path.isabs(base_dir) and project_root:
            base_dir = os.path.join(project_root, base_dir)
        fm = extract_task_frontmatter(os.path.join(base_dir, "task.md"))
        raw_spec = str(fm.get("source_spec") or "").strip()

    if not raw_spec:
        return None
    if raw_spec.startswith("file:///"):
        raw_spec = raw_spec[len("file:///"):]
    return raw_spec.replace("\\", "/")


DELTA_TAG_CANONICAL_MAP: Dict[str, str] = {
    "ADDED": "ADDED",
    "ADD": "ADDED",
    "NEW": "ADDED",  # legacy fallback alias; canonical NGPowers marker is [ADDED]
    "MODIFIED": "MODIFIED",
    "MOD": "MODIFIED",
    "REMOVED": "REMOVED",
    "REM": "REMOVED",
    "DELETED": "REMOVED",  # legacy fallback alias; canonical NGPowers marker is [REMOVED]
    "DEL": "REMOVED",
}

DELTA_TAG_LINE_RE = re.compile(
    r"^\s*(?:(?:[-*]|\d+\.)\s+(?:`?\[[ xX/]\]`?\s+)?)?\*{0,2}\[(?P<tag>ADDED|ADD|NEW|MODIFIED|MOD|REMOVED|REM|DELETED|DEL)\]:?\*{0,2}\s*:?\s*(?P<body>.*)$",
    re.IGNORECASE,
)


def parse_delta_tag_line(line: str) -> Optional[Tuple[str, str]]:
    """Parse a Delta Specs line into `(canonical_action, body_text)`.

    Canonical actions are `"ADDED"`, `"MODIFIED"`, and `"REMOVED"`.
    Short forms (`[ADD]`, `[MOD]`, `[REM]`) and legacy aliases (`[NEW]`, `[DELETED]`, `[DEL]`)
    normalize to canonical actions so preflight, coder compliance, and spec sync stay aligned.
    """
    m = DELTA_TAG_LINE_RE.match(line or "")
    if not m:
        return None
    canonical = DELTA_TAG_CANONICAL_MAP.get(m.group("tag").upper())
    if not canonical:
        return None
    return canonical, m.group("body").strip()


def find_epic_subtask_spec_by_task_id(task_id: str, project_root: Optional[str] = None) -> Optional[str]:
    """Scan `<epics_dir>/*/tasks/` for a subtask markdown spec matching `<task_id>`."""
    clean_id = str(task_id or "").strip()
    if not clean_id:
        return None
    root = project_root or get_project_root()
    epics_base = get_docs_path("epics", root)
    if not os.path.isdir(epics_base):
        return None

    low_id = clean_id.lower()
    for epic_entry in sorted(os.listdir(epics_base)):
        tasks_dir = os.path.join(epics_base, epic_entry, "tasks")
        if not os.path.isdir(tasks_dir):
            continue
        for fname in sorted(os.listdir(tasks_dir)):
            if not fname.lower().endswith(".md"):
                continue
            stem = os.path.splitext(fname)[0].lower()
            if stem == low_id or stem.startswith(f"{low_id}_") or stem.startswith(f"{low_id}-"):
                return os.path.join(tasks_dir, fname)
    return None

def format_branch_name(task_id, description="", change_type="feature", external_key="", project_root=None):
    cfg = load_config(project_root)
    git_cfg = cfg.get("git", {})
    tracker_cfg = get_tracker_config(project_root)
    strategy = git_cfg.get("strategy", "tracker_based")
    prefixes = git_cfg.get("branch_prefixes", {})
    prefix = prefixes.get(change_type, "")

    clean_desc = description.lower().replace(" ", "-").replace("_", "-") if description else ""
    policy = str(tracker_cfg.get("commit_id_policy") or "optional").strip().lower()
    ext_val = str(external_key or "").strip()
    effective_id = ext_val or str(task_id or "").strip()
    if policy == "none" or (policy == "external_only" and not ext_val):
        effective_id = ""

    if strategy == "github_flow" or strategy == "gitflow":
        return f"{prefix}{clean_desc or (effective_id.lower() if effective_id else 'update')}"
    elif strategy == "single_branch":
        return get_target_branch(project_root)
    else:  # tracker_based default
        if not effective_id:
            return f"{prefix}{clean_desc}" if clean_desc else str(task_id or "feat")
        branch_tpl = str(git_cfg.get("branch_template") or "{tracker_id}_{description}")
        if not clean_desc:
            return effective_id
        try:
            rendered = branch_tpl.format(tracker_id=effective_id, description=clean_desc)
            return rendered.strip("_-/ ") or effective_id
        except Exception:
            return f"{effective_id}_{clean_desc}"


def format_commit_message(task_id, description="", external_key="", project_root=None):
    """Format a Git commit message honoring tracker.commit_id_policy."""
    cfg = load_config(project_root)
    git_cfg = cfg.get("git", {})
    tracker_cfg = get_tracker_config(project_root)
    policy = str(tracker_cfg.get("commit_id_policy") or "optional").strip().lower()
    desc = str(description or "").strip()
    ext_val = str(external_key or "").strip()
    effective_id = ext_val or str(task_id or "").strip()

    if policy == "none" or (policy == "external_only" and not ext_val) or not effective_id:
        return desc or effective_id
    commit_tpl = str(git_cfg.get("commit_template") or "{tracker_id}: {description}")
    try:
        return commit_tpl.format(tracker_id=effective_id, description=desc).strip()
    except Exception:
        return f"{effective_id}: {desc}" if desc else effective_id

def get_components(project_root=None):
    """Returns declared components map from config.yml."""
    cfg = load_config(project_root)
    return cfg.get("components", {})

def get_component_scope(component_name, project_root=None, include_deps: bool = True):
    """
    Computes paths for a component and, when include_deps=True, the transitive closure of its 'depends_on' dependencies.
    Returns normalized paths relative to project root.
    """
    if not project_root:
        project_root = get_project_root()
    comps = get_components(project_root)

    visited = set()
    paths = []

    def resolve_dep(name):
        if name in visited:
            return
        visited.add(name)
        comp_data = comps.get(name, {})
        comp_path = comp_data.get("path") if isinstance(comp_data, dict) else None

        if not comp_path:
            # Check if name is already a valid relative directory
            cand = os.path.normpath(name).replace("\\", "/")
            if os.path.isdir(os.path.join(project_root, cand)):
                comp_path = cand
            else:
                for parent in ("services", "apps", "pkg", "libs"):
                    c_cand = f"{parent}/{name}"
                    if os.path.isdir(os.path.join(project_root, c_cand)):
                        comp_path = c_cand
                        break

        if comp_path:
            norm_p = os.path.normpath(comp_path).replace("\\", "/")
            if norm_p not in paths:
                paths.append(norm_p)

        # Recursively resolve depends_on when requested
        if include_deps:
            deps = comp_data.get("depends_on", []) if isinstance(comp_data, dict) else []
            for dep in deps:
                resolve_dep(dep)

    resolve_dep(component_name)

    # If nothing resolved, fallback to component_name as directory if it exists
    if not paths and os.path.isdir(os.path.join(project_root, component_name)):
        paths.append(os.path.normpath(component_name).replace("\\", "/"))

    return paths

def get_component_spec(component_name, project_root=None):
    """Retrieves declared or inferred living spec for a component."""
    if not project_root:
        project_root = get_project_root()
    comps = get_components(project_root)
    comp_data = comps.get(component_name, {})
    if isinstance(comp_data, dict) and comp_data.get("spec"):
        cand = comp_data["spec"]
        if not os.path.isabs(cand):
            cand = os.path.join(project_root, comp_data.get("path", ""), cand)
        if os.path.isfile(cand):
            return os.path.normpath(cand)

    # Search in component paths
    scope_paths = get_component_scope(component_name, project_root)
    for p in scope_paths:
        for s_name in ("service_spec.md", "spec.md", f"{component_name}.spec.md"):
            cand = os.path.join(project_root, p, s_name)
            if os.path.isfile(cand):
                return os.path.normpath(cand)

    return None

_WORKSPACE_INDEX_MARKERS = (
    "workspace master specification",
    "workspace master index",
    "мастер-спецификация",
    "глобальный индекс",
    "карта компонентов и спецификаций воркспейса",
    "дерево компонентов воркспейса",
    "индекс компонентов воркспейса",
)

_STRICT_WORKSPACE_INDEX_MARKERS = (
    "workspace master specification",
    "workspace master index",
    "глобальный индекс",
    "мастер-спецификация платформы",
    "карта компонентов и спецификаций воркспейса",
    "дерево компонентов воркспейса",
    "индекс компонентов воркспейса",
)


def _strip_jsonc_comments_and_trailing_commas(raw_text: str) -> str:
    """Strip // line comments, /* block comments */, and trailing commas from JSONC text."""
    out: list[str] = []
    i = 0
    n = len(raw_text)
    in_str = False
    escape = False
    while i < n:
        ch = raw_text[i]
        if in_str:
            out.append(ch)
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
        elif ch == "/" and i + 1 < n and raw_text[i + 1] == "/":
            i += 2
            while i < n and raw_text[i] not in ("\r", "\n"):
                i += 1
        elif ch == "/" and i + 1 < n and raw_text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (raw_text[i] == "*" and raw_text[i + 1] == "/"):
                i += 1
            i += 2
        else:
            out.append(ch)
            i += 1
    cleaned = "".join(out)
    return re.sub(r",(\s*[}\]])", r"\1", cleaned)


def discover_code_workspace_folders(project_root: Optional[str] = None) -> list[Dict[str, Any]]:
    """Parse `*.code-workspace` files in `project_root` and return normalized folder entries."""
    import json

    root_abs = os.path.abspath(project_root or get_project_root())
    if not os.path.isdir(root_abs):
        return []

    folders: list[Dict[str, Any]] = []
    seen: set[str] = set()
    try:
        ws_files = sorted(fn for fn in os.listdir(root_abs) if fn.endswith(".code-workspace"))
    except OSError:
        return []

    for ws_fn in ws_files:
        ws_path = os.path.join(root_abs, ws_fn)
        if not os.path.isfile(ws_path):
            continue
        try:
            with open(ws_path, "r", encoding="utf-8", errors="replace") as f:
                raw_txt = f.read()
            data = json.loads(_strip_jsonc_comments_and_trailing_commas(raw_txt))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        for item in data.get("folders") or []:
            if not isinstance(item, dict):
                continue
            raw_p = str(item.get("path") or "").strip()
            if not raw_p:
                continue
            abs_p = os.path.abspath(raw_p if os.path.isabs(raw_p) else os.path.join(root_abs, raw_p))
            norm_p = os.path.normcase(abs_p)
            if norm_p in seen:
                continue
            seen.add(norm_p)
            folders.append({
                "name": str(item.get("name") or os.path.basename(abs_p) or raw_p),
                "raw_path": raw_p.replace("\\", "/"),
                "abs_path": abs_p,
                "exists": os.path.isdir(abs_p),
                "workspace_file": ws_fn,
            })
    return folders


def _is_within_dir(parent_dir: str, child_path: str) -> bool:
    """Return True when child_path is equal to or nested inside parent_dir."""
    parent_real = os.path.normcase(os.path.realpath(os.path.abspath(parent_dir)))
    child_real = os.path.normcase(os.path.realpath(os.path.abspath(child_path)))
    try:
        return os.path.commonpath([parent_real, child_real]) == parent_real
    except ValueError:
        return False


def _resolve_external_workspace_root(ext_abs: str, project_root: str) -> str:
    """Resolve enclosing sibling root directory for an external split-workspace folder."""
    root_real = os.path.realpath(os.path.abspath(project_root))
    ext_real = os.path.realpath(os.path.abspath(ext_abs))
    try:
        common = os.path.commonpath([root_real, ext_real])
        common_norm = os.path.normcase(common)
    except ValueError:
        common = ""
        common_norm = ""

    # Walk upward from ext_real (strictly below common ancestor) preferring topmost .agents/.ngpowers root
    curr = ext_real if os.path.isdir(ext_real) else os.path.dirname(ext_real)
    env_candidate = ""
    git_candidate = ""
    while curr:
        curr_norm = os.path.normcase(curr)
        if common_norm and curr_norm == common_norm:
            break
        if (
            os.path.isdir(os.path.join(curr, ".agents"))
            or os.path.isdir(os.path.join(curr, ".ngpowers"))
        ):
            env_candidate = curr
        if os.path.exists(os.path.join(curr, ".git")):
            git_candidate = curr
        parent = os.path.dirname(curr)
        if parent == curr:
            break
        curr = parent

    if env_candidate:
        return env_candidate
    if git_candidate:
        return git_candidate
    if common:
        rel_from_common = os.path.relpath(ext_real, common)
        first_seg = rel_from_common.split(os.sep)[0]
        if first_seg and first_seg not in (".", ".."):
            return os.path.join(common, first_seg)
    return ext_real


def discover_split_workspace_roots(project_root: Optional[str] = None) -> list[Dict[str, Any]]:
    """
    Discover external sibling root directories referenced by `*.code-workspace` or `components`
    outside `project_root` (split-workspace topology).
    """
    root_abs = os.path.abspath(project_root or get_project_root())
    external_targets: list[tuple[str, str]] = []

    for wf in discover_code_workspace_folders(root_abs):
        if not _is_within_dir(root_abs, wf["abs_path"]):
            external_targets.append((wf["abs_path"], wf["raw_path"]))

    for comp in resolve_component_paths(root_abs):
        if not _is_within_dir(root_abs, comp["abs_path"]):
            external_targets.append((comp["abs_path"], comp["raw_path"]))

    by_root: Dict[str, Dict[str, Any]] = {}
    for ext_abs, raw_ref in external_targets:
        sib_root = _resolve_external_workspace_root(ext_abs, root_abs)
        if _is_within_dir(root_abs, sib_root) or _is_within_dir(sib_root, root_abs):
            continue
        norm_sib = os.path.normcase(sib_root)
        entry = by_root.get(norm_sib)
        if entry is None:
            entry = {
                "root": sib_root,
                "exists": os.path.isdir(sib_root),
                "has_agents": os.path.isdir(os.path.join(sib_root, ".agents")),
                "has_ngpowers": os.path.isdir(os.path.join(sib_root, ".ngpowers")),
                "has_git": os.path.exists(os.path.join(sib_root, ".git")),
                "sources": [],
            }
            by_root[norm_sib] = entry
        if raw_ref not in entry["sources"]:
            entry["sources"].append(raw_ref)

    return [by_root[k] for k in sorted(by_root.keys())]


def resolve_component_paths(project_root=None):
    """Returns normalized component metadata entries declared in config.yml."""
    root = os.path.abspath(project_root or get_project_root())
    if not os.path.isfile(resolve_config_path(root)):
        return []
    comps = get_components(root)
    resolved = []
    items = []
    if isinstance(comps, dict):
        for comp_name, comp_meta in comps.items():
            if isinstance(comp_meta, dict):
                items.append((str(comp_name), comp_meta))
    elif isinstance(comps, list):
        for idx, comp_meta in enumerate(comps):
            if isinstance(comp_meta, dict):
                items.append((str(comp_meta.get("name") or f"component-{idx}"), comp_meta))

    for comp_name, comp_meta in items:
        raw_path = str(comp_meta.get("path") or "").strip()
        if not raw_path:
            continue
        norm_raw = raw_path.replace("\\", "/").strip("/") or "."
        abs_path = os.path.abspath(raw_path if os.path.isabs(raw_path) else os.path.join(root, raw_path))
        resolved.append({
            "name": comp_name,
            "raw_path": norm_raw,
            "abs_path": abs_path,
            "spec": str(comp_meta.get("spec") or "").strip(),
        })
    return resolved


_TIER_SCAN_SKIP_DIRS = frozenset({
    ".git", "node_modules", ".next", "dist", "build", "vendor", "target", "target-linux",
    "bin", "obj", ".vs", "TestResults", "packages", "__pycache__", ".venv", "venv",
    "test-results", "playwright-report", "allure-report", "allure-results", ".cache",
}) | AGENT_ENV_DIRS

_UI_E2E_PKG_MAP = {
    "@playwright/test": "playwright",
    "playwright": "playwright",
    "playwright-core": "playwright",
    "cypress": "cypress",
    "webdriverio": "webdriverio",
    "@wdio/cli": "webdriverio",
    "@wdio/local-runner": "webdriverio",
    "puppeteer": "puppeteer",
    "puppeteer-core": "puppeteer",
    "selenium-webdriver": "selenium",
    "testcafe": "testcafe",
    "nightwatch": "nightwatch",
}

_API_E2E_PKG_MAP = {
    "@playwright/test": "playwright",
    "playwright": "playwright",
    "supertest": "supertest",
    "pactum": "pactum",
    "frisby": "frisby",
    "k6": "k6",
    "newman": "newman",
}

_JS_UNIT_PKG_MAP = {
    "vitest": "vitest",
    "jest": "jest",
    "@jest/globals": "jest",
    "mocha": "mocha",
}

_UI_E2E_IMPORT_RE = re.compile(
    r"""(?:from\s+['"]|require\(\s*['"])(@playwright/test|playwright(?:-core)?|cypress|webdriverio|puppeteer(?:-core)?|selenium-webdriver)['"]"""
)
_API_E2E_IMPORT_RE = re.compile(
    r"""(?:from\s+['"]|require\(\s*['"])(@playwright/test|playwright|supertest|pactum|frisby)['"]"""
)


def _read_head_text(file_path: str, max_lines: int = 35, max_bytes: int = 8192) -> str:
    try:
        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            lines = []
            total = 0
            for _ in range(max_lines):
                ln = f.readline()
                if not ln:
                    break
                lines.append(ln)
                total += len(ln)
                if total >= max_bytes:
                    break
            return "".join(lines)
    except OSError:
        return ""


def inspect_testing_tier_path(abs_path: str, tier_key: str) -> Dict[str, Any]:
    """
    Inspect a configured E2E testing-tier directory for real framework/dependency evidence.

    Returns 3-state framework_status:
      - 'missing': directory does not exist on disk
      - 'valid': matching E2E framework dependencies, config, or test imports found
      - 'mismatch': project manifest(s) exist without matching E2E framework dependencies
      - 'unverified': empty/stub directory with neither manifests nor test files
    """
    if not abs_path or not os.path.isdir(abs_path):
        return {
            "framework_status": "missing",
            "framework_valid": False,
            "detected_frameworks": [],
            "unit_frameworks": [],
            "warning": "",
        }

    detected_frameworks: set[str] = set()
    unit_frameworks: set[str] = set()
    manifests_found = False

    root_norm = os.path.abspath(abs_path)
    for dirpath, dirnames, filenames in os.walk(root_norm):
        rel_dir = os.path.relpath(dirpath, root_norm).replace("\\", "/") if dirpath != root_norm else "."
        depth = 0 if rel_dir == "." else rel_dir.count("/") + 1
        dirnames[:] = sorted(d for d in dirnames if d not in _TIER_SCAN_SKIP_DIRS and not d.startswith("target-"))
        if depth >= 3:
            dirnames[:] = []

        for fn in filenames:
            low = fn.lower()
            fpath = os.path.join(dirpath, fn)

            if low.startswith("vitest.config."):
                unit_frameworks.add("vitest")
            elif low.startswith("jest.config."):
                unit_frameworks.add("jest")

            if low == "package.json":
                manifests_found = True
                try:
                    with open(fpath, "r", encoding="utf-8", errors="ignore") as pf:
                        pkg = json.load(pf)
                    if isinstance(pkg, dict):
                        dep_keys: set[str] = set()
                        for sec in ("dependencies", "devDependencies"):
                            sec_val = pkg.get(sec)
                            if isinstance(sec_val, dict):
                                dep_keys.update(str(k).strip().lower() for k in sec_val.keys())
                        for dep_k in dep_keys:
                            if dep_k in _JS_UNIT_PKG_MAP:
                                unit_frameworks.add(_JS_UNIT_PKG_MAP[dep_k])
                            if tier_key == "ui_e2e" and dep_k in _UI_E2E_PKG_MAP:
                                detected_frameworks.add(_UI_E2E_PKG_MAP[dep_k])
                            elif tier_key == "api_e2e" and dep_k in _API_E2E_PKG_MAP:
                                detected_frameworks.add(_API_E2E_PKG_MAP[dep_k])
                except (OSError, json.JSONDecodeError, ValueError):
                    pass

            elif low == "go.mod":
                manifests_found = True
            elif low == "cargo.toml":
                manifests_found = True
                if tier_key == "api_e2e":
                    txt = _read_head_text(fpath, max_lines=120)
                    if re.search(r"\breqwest\b", txt):
                        detected_frameworks.add("cargo_test")
            elif low.endswith(".csproj"):
                manifests_found = True
                if tier_key == "api_e2e":
                    txt = _read_head_text(fpath, max_lines=120)
                    if re.search(r"(?:xunit|nunit|mstest|Microsoft\.AspNetCore\.Mvc\.Testing)", txt, re.IGNORECASE):
                        detected_frameworks.add("xunit")
            elif low == "pyproject.toml" or (low.startswith("requirements") and low.endswith(".txt")):
                manifests_found = True
                txt = _read_head_text(fpath, max_lines=150)
                if tier_key == "ui_e2e":
                    for pat, fw in (
                        (r"\bpytest-playwright\b", "playwright"),
                        (r"\bplaywright\b", "playwright"),
                        (r"\bselenium\b", "selenium"),
                    ):
                        if re.search(pat, txt, re.IGNORECASE):
                            detected_frameworks.add(fw)
                elif tier_key == "api_e2e":
                    if re.search(r"\bpytest\b", txt, re.IGNORECASE) and re.search(
                        r"\b(?:httpx|requests|aiohttp|tavern|schemathesis)\b", txt, re.IGNORECASE
                    ):
                        detected_frameworks.add("pytest")

            if tier_key == "ui_e2e":
                if low.startswith("playwright.config."):
                    detected_frameworks.add("playwright")
                elif low.startswith("cypress.config.") or low == "cypress.json":
                    detected_frameworks.add("cypress")
                elif low.startswith("wdio.conf."):
                    detected_frameworks.add("webdriverio")
                elif low.startswith(".testcaferc."):
                    detected_frameworks.add("testcafe")
                elif low.startswith("nightwatch.conf."):
                    detected_frameworks.add("nightwatch")
                elif low.endswith((".spec.ts", ".spec.js", ".e2e.ts", ".e2e.js")):
                    head = _read_head_text(fpath, max_lines=30)
                    m = _UI_E2E_IMPORT_RE.search(head)
                    if m:
                        dep = m.group(1).lower()
                        detected_frameworks.add(_UI_E2E_PKG_MAP.get(dep, dep))
            elif tier_key == "api_e2e":
                if low.endswith("_test.go"):
                    detected_frameworks.add("gotest")
                elif low.startswith("test_") and low.endswith(".py"):
                    detected_frameworks.add("pytest")
                elif low.endswith("tests.cs"):
                    detected_frameworks.add("xunit")
                elif low.endswith(".rs") and (rel_dir == "tests" or rel_dir.startswith("tests/")):
                    detected_frameworks.add("cargo_test")
                elif low.endswith(".hurl"):
                    detected_frameworks.add("hurl")
                elif low.endswith(".bru"):
                    detected_frameworks.add("bruno")
                elif low.endswith(".postman_collection.json"):
                    detected_frameworks.add("postman")
                elif low.endswith((".api.spec.ts", ".api.spec.js", ".e2e.spec.ts", ".e2e.spec.js", ".spec.ts", ".spec.js")):
                    head = _read_head_text(fpath, max_lines=30)
                    m = _API_E2E_IMPORT_RE.search(head)
                    if m:
                        dep = m.group(1).lower()
                        detected_frameworks.add(_API_E2E_PKG_MAP.get(dep, dep))

    if detected_frameworks:
        return {
            "framework_status": "valid",
            "framework_valid": True,
            "detected_frameworks": sorted(detected_frameworks),
            "unit_frameworks": sorted(unit_frameworks),
            "warning": "",
        }
    if manifests_found:
        if unit_frameworks:
            warn = (
                f"{tier_key} path '{abs_path}' has no matching E2E framework dependencies "
                f"(found unit-only: {', '.join(sorted(unit_frameworks))})"
            )
        else:
            warn = f"{tier_key} path '{abs_path}' has project manifest(s) without {tier_key} framework dependencies"
        return {
            "framework_status": "mismatch",
            "framework_valid": False,
            "detected_frameworks": [],
            "unit_frameworks": sorted(unit_frameworks),
            "warning": warn,
        }
    return {
        "framework_status": "unverified",
        "framework_valid": False,
        "detected_frameworks": [],
        "unit_frameworks": sorted(unit_frameworks),
        "warning": "",
    }


def resolve_testing_tiers(project_root=None):
    """Resolves verify.testing_tiers paths, execution commands, framework validity, and git repo boundaries."""
    root_abs = os.path.abspath(project_root or get_project_root())
    cfg = load_config(root_abs) if os.path.isfile(resolve_config_path(root_abs)) else {}
    verify_cfg = cfg.get("verify") if isinstance(cfg.get("verify"), dict) else {}
    tiers_cfg = verify_cfg.get("testing_tiers") if isinstance(verify_cfg.get("testing_tiers"), dict) else {}

    default_tier = str(verify_cfg.get("default_execution_tier") or "pr_gate").strip() or "pr_gate"
    unit_raw = tiers_cfg.get("unit") if isinstance(tiers_cfg.get("unit"), dict) else {}
    try:
        min_cov = float(unit_raw.get("min_coverage", verify_cfg.get("min_test_coverage", 80.0)))
    except (TypeError, ValueError):
        min_cov = 80.0

    root_git = find_git_root(root_abs)
    norm_root_git = os.path.normcase(os.path.abspath(root_git)) if root_git else None

    result = {
        "default_execution_tier": default_tier,
        "unit": {
            "enabled": bool(unit_raw.get("enabled", True)),
            "min_coverage": min_cov,
        },
    }

    for tier_key in ("api_e2e", "ui_e2e"):
        raw_tier = tiers_cfg.get(tier_key) if isinstance(tiers_cfg.get(tier_key), dict) else {}
        enabled = bool(raw_tier.get("enabled", False))
        raw_path = str(raw_tier.get("path") or "").strip().replace("\\", "/")
        abs_path = ""
        exists = False
        is_external = False
        git_root = None

        if raw_path:
            expanded = os.path.expanduser(raw_path)
            candidate = expanded if os.path.isabs(expanded) else os.path.join(root_abs, expanded)
            abs_path = os.path.abspath(candidate)
            exists = os.path.exists(abs_path)
            try:
                common = os.path.commonpath([root_abs, abs_path])
                is_external = os.path.normcase(common) != os.path.normcase(root_abs)
            except ValueError:
                is_external = True
            if exists:
                git_root = find_git_root(abs_path) if is_external else find_git_root(abs_path, boundary_root=root_abs)

        raw_repo_mode = str(raw_tier.get("repo_mode") or "auto").strip().lower()
        if raw_repo_mode in ("same_repo", "separate_repo"):
            repo_mode = raw_repo_mode
        else:
            if git_root and norm_root_git:
                repo_mode = "separate_repo" if os.path.normcase(os.path.abspath(git_root)) != norm_root_git else "same_repo"
            elif git_root and is_external:
                repo_mode = "separate_repo"
            else:
                repo_mode = "same_repo"

        base_cmd = str(raw_tier.get("command") or "").strip()
        pr_cmd = str(raw_tier.get("pr_command") or "").strip() or base_cmd
        release_cmd = str(raw_tier.get("release_command") or "").strip() or base_cmd

        if exists and os.path.isdir(abs_path):
            fw_info = inspect_testing_tier_path(abs_path, tier_key)
        else:
            fw_info = {
                "framework_status": "missing",
                "framework_valid": False,
                "detected_frameworks": [],
                "unit_frameworks": [],
                "warning": "",
            }

        result[tier_key] = {
            "tier": tier_key,
            "enabled": enabled,
            "raw_path": raw_path,
            "abs_path": abs_path,
            "exists": exists,
            "is_external": is_external,
            "repo_mode": repo_mode,
            "git_root": git_root,
            "command": base_cmd,
            "pr_command": pr_cmd,
            "release_command": release_cmd,
            "framework_status": fw_info["framework_status"],
            "framework_valid": fw_info["framework_valid"],
            "detected_frameworks": fw_info["detected_frameworks"],
            "unit_frameworks": fw_info["unit_frameworks"],
            "framework_warning": fw_info["warning"],
        }

    return result


def get_external_test_roots(project_root=None):
    """Returns deduplicated resolved E2E testing-tier entries (api_e2e, ui_e2e) from verify.testing_tiers."""
    tiers = resolve_testing_tiers(project_root)
    roots = []
    seen = set()
    for tier_key in ("api_e2e", "ui_e2e"):
        entry = tiers.get(tier_key)
        if not isinstance(entry, dict):
            continue
        abs_path = entry.get("abs_path") or ""
        if not entry.get("enabled") or not entry.get("exists") or not abs_path:
            continue
        norm_key = os.path.normcase(os.path.abspath(abs_path))
        if norm_key in seen:
            continue
        seen.add(norm_key)
        roots.append(entry)
    return roots


def get_e2e_test_roots(project_root=None):
    """Returns enabled, existing E2E testing-tier roots from verify.testing_tiers."""
    return get_external_test_roots(project_root)


def get_component_test_roots(project_root=None, components=None):
    """
    Returns deduplicated service/component test roots declared under `components.*.path`.

    Keeps unit/component test discovery separate from `verify.testing_tiers` E2E contours.
    Respects `verify.testing_tiers.unit.enabled` (defaults to True) and excludes `path: "."`
    (the project root itself) so single-repo configs do not blindly scan non-test directories.
    """
    root_abs = os.path.abspath(project_root or get_project_root())
    tiers = resolve_testing_tiers(root_abs)
    if not (tiers.get("unit") or {}).get("enabled", True):
        return []

    comp_filter = None
    if components is not None:
        comp_filter = {str(c).strip().lower() for c in components if str(c).strip()}
        if not comp_filter:
            return []

    roots = []
    seen = set()
    norm_root = os.path.normcase(root_abs)
    for entry in resolve_component_paths(root_abs):
        comp_name = str(entry.get("name") or "").strip()
        if comp_filter is not None and comp_name.lower() not in comp_filter:
            continue
        abs_path = entry.get("abs_path") or ""
        if not abs_path or not os.path.isdir(abs_path):
            continue
        resolved_abs = os.path.abspath(abs_path)
        norm_key = os.path.normcase(resolved_abs)
        if norm_key == norm_root or norm_key in seen:
            continue
        seen.add(norm_key)
        roots.append({
            "component": comp_name,
            "tier": "unit",
            "source": "components",
            "raw_path": entry.get("raw_path") or "",
            "abs_path": resolved_abs,
            "exists": True,
            "is_external": not _is_within_dir(root_abs, resolved_abs),
        })
    return roots


def find_git_root(start_dir, boundary_root=None):
    """Locates the nearest enclosing .git repository root without crossing unrelated parent boundaries."""
    if not start_dir:
        return None
    curr = os.path.abspath(start_dir)
    if os.path.isfile(curr):
        curr = os.path.dirname(curr)
    while curr and not os.path.isdir(curr):
        parent = os.path.dirname(curr)
        if parent == curr:
            return None
        curr = parent
    if not os.path.isdir(curr):
        return None

    common = None
    include_common = True
    if boundary_root:
        abs_boundary = os.path.abspath(boundary_root)
        try:
            common = os.path.commonpath([abs_boundary, curr])
            include_common = os.path.normcase(common) in (
                os.path.normcase(abs_boundary),
                os.path.normcase(curr),
            )
        except ValueError:
            common = None

    while True:
        norm_curr = os.path.normcase(curr)
        if common and norm_curr == os.path.normcase(common) and not include_common:
            return None
        if os.path.exists(os.path.join(curr, ".git")):
            return curr
        if common and norm_curr == os.path.normcase(common):
            return None
        parent = os.path.dirname(curr)
        if parent == curr:
            return None
        curr = parent


def find_git_repo_root(start_dir, stop_at=None):
    """Alias for find_git_root supporting the `stop_at` boundary parameter."""
    return find_git_root(start_dir, boundary_root=stop_at)


def read_worktree_task_manifest(worktree_path):
    """Safely reads .ngpowers_task.json from a worktree directory, returning a dict."""
    if not worktree_path:
        return {}
    manifest_path = os.path.join(os.path.abspath(worktree_path), ".ngpowers_task.json")
    if not os.path.isfile(manifest_path):
        return {}
    try:
        import json as _json
        with open(manifest_path, "r", encoding="utf-8", errors="ignore") as f:
            data = _json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def discover_git_repos(project_root=None, config=None):
    """Discovers deduplicated Git repositories across root, declared components, and child folders."""
    root_abs = os.path.abspath(project_root or get_project_root())
    cfg = config if isinstance(config, dict) else (load_config(root_abs) if os.path.isfile(resolve_config_path(root_abs)) else {})
    repos = []
    seen = set()

    def _add(repo_path, component=None, target_branch=None):
        if not repo_path:
            return
        abs_p = os.path.abspath(repo_path)
        norm_p = os.path.normcase(abs_p)
        if norm_p in seen or not os.path.exists(os.path.join(abs_p, ".git")):
            return
        seen.add(norm_p)
        entry = {"path": abs_p, "component": component}
        if target_branch:
            entry["target_branch"] = target_branch
        repos.append(entry)

    _add(root_abs, component=None, target_branch=(cfg.get("git") or {}).get("target_branch"))

    comps = cfg.get("components") or {}
    comp_items = []
    if isinstance(comps, dict):
        for name, meta in comps.items():
            if isinstance(meta, dict):
                comp_items.append((str(name), meta))
    elif isinstance(comps, list):
        for idx, meta in enumerate(comps):
            if isinstance(meta, dict):
                comp_items.append((str(meta.get("name") or meta.get("id") or f"component-{idx}"), meta))

    for comp_name, meta in comp_items:
        raw_path = str(meta.get("path") or "").strip()
        if not raw_path:
            continue
        comp_abs = os.path.abspath(raw_path if os.path.isabs(raw_path) else os.path.join(root_abs, raw_path))
        if os.path.isdir(comp_abs):
            g_root = find_git_root(comp_abs, boundary_root=root_abs)
            if g_root:
                _add(g_root, component=comp_name, target_branch=meta.get("target_branch"))

    for wf in discover_code_workspace_folders(root_abs):
        w_abs = wf["abs_path"]
        if os.path.isdir(w_abs):
            g_root = find_git_root(w_abs, boundary_root=root_abs)
            if g_root:
                _add(g_root, component=wf["name"])

    skip = {".git", "node_modules", "vendor", "target", "dist", "build", ".venv"} | set(AGENT_ENV_DIRS)
    try:
        for entry in sorted(os.listdir(root_abs)):
            if entry.startswith(".") or entry in skip:
                continue
            sub1 = os.path.join(root_abs, entry)
            if not os.path.isdir(sub1):
                continue
            if os.path.exists(os.path.join(sub1, ".git")):
                _add(sub1, component=entry)
                continue
            for sub_entry in sorted(os.listdir(sub1)):
                if sub_entry.startswith(".") or sub_entry in skip:
                    continue
                sub2 = os.path.join(sub1, sub_entry)
                if os.path.isdir(sub2) and os.path.exists(os.path.join(sub2, ".git")):
                    _add(sub2, component=sub_entry)
    except OSError:
        pass

    return repos


def is_workspace_master_index(file_path, content, project_root=None, meta=None):
    """Returns True when a spec file is a Workspace Master Index rather than a single service spec."""
    text = content or ""
    if meta is None and text.startswith("---"):
        fm_match = re.match(r"^---\r?\n(.*?)\r?\n---(?:\r?\n|$)", text, re.DOTALL)
        if fm_match:
            try:
                loaded = yaml.safe_load(fm_match.group(1))
                if isinstance(loaded, dict):
                    meta = loaded
            except Exception:
                meta = None

    if isinstance(meta, dict):
        doc_type = str(meta.get("type", "")).strip().lower()
        if doc_type in ("workspace", "workspace_index", "workspace_master", "master_index"):
            return True

    if os.path.basename(file_path) != "service_spec.md":
        return False

    if project_root is not None:
        is_root_spec = os.path.normcase(os.path.abspath(file_path)) == os.path.normcase(
            os.path.join(os.path.abspath(project_root), "service_spec.md")
        )
        if not is_root_spec:
            return False
        markers = _WORKSPACE_INDEX_MARKERS
    else:
        markers = _STRICT_WORKSPACE_INDEX_MARKERS

    lines = text.splitlines()
    header_sample = "\n".join(lines[:25]).lower()
    if any(marker in header_sample for marker in markers):
        return True

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("# ") or stripped.startswith("## "):
            low_h = stripped.lower()
            if any(marker in low_h for marker in markers):
                return True

    return False


def get_events_config(project_root=None):
    """Returns the merged `events` configuration block with defaults applied."""
    cfg = load_config(project_root)
    events = cfg.get("events")
    return events if isinstance(events, dict) else get_default_config()["events"]


_GENERIC_BASE_BRANCHES = frozenset({"", "main", "master", "develop", "dev", "trunk", "head"})


def _git_branch_exists(repo_path, branch_name):
    """Return True when local branch `refs/heads/<branch_name>` exists in `repo_path`."""
    if not repo_path or not branch_name:
        return False
    import subprocess
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{branch_name}"],
            cwd=repo_path,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
        return res.returncode == 0
    except Exception:
        return False


def _git_stdout(repo_path, args):
    """Run a read-only Git command in `repo_path` and return stripped stdout on success."""
    if not repo_path or not os.path.isdir(repo_path):
        return ""
    import subprocess
    try:
        res = subprocess.run(
            ["git", "-c", "core.quotepath=false", *args],
            cwd=repo_path,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        if res.returncode == 0:
            return res.stdout.strip()
    except Exception:
        pass
    return ""


_NODE_MODULES_MODE_ALIASES = {
    "auto": "auto",
    "isolate": "isolate",
    "isolated": "isolate",
    "clone": "isolate",
    "cow": "cow",
    "hardlink": "hardlink",
    "copy": "copy",
    "offline_install": "offline_install",
    "offline": "offline_install",
    "symlink": "symlink",
    "junction": "symlink",
    "skip": "skip",
    "none": "skip",
}


def normalize_node_modules_mode(raw_mode) -> str:
    """Normalize worktrees.node_modules_mode configuration values to canonical names."""
    key = str(raw_mode or "auto").strip().lower()
    return _NODE_MODULES_MODE_ALIASES.get(key, "auto")


_PYTHON_VENV_MODE_ALIASES = {
    "auto": "auto",
    "symlink": "symlink",
    "junction": "symlink",
    "off": "off",
    "none": "off",
    "skip": "off",
    "false": "off",
}


def normalize_python_venv_mode(raw_mode) -> str:
    """Normalize worktrees.python_venv_mode configuration values to canonical names."""
    if raw_mode is False:
        return "off"
    if raw_mode is None or raw_mode is True:
        return "auto"
    key = str(raw_mode).strip().lower()
    if not key:
        return "off"
    return _PYTHON_VENV_MODE_ALIASES.get(key, "auto")


def get_worktree_settings(project_root=None):
    """Return resolved worktree settings (`mandatory`, `workspace_dir`, `workspace_dir_rel`, `node_modules_mode`, `cargo_target_dir`, `python_venv_mode`) from config.yml."""
    root_abs = os.path.abspath(project_root or get_project_root())
    cfg = load_config(root_abs)
    wt_cfg = cfg.get("worktrees") if isinstance(cfg.get("worktrees"), dict) else {}
    mandatory = bool(wt_cfg.get("mandatory", True))
    raw_ws = str(wt_cfg.get("workspace_dir") or ".ngpowers/workspaces").strip() or ".ngpowers/workspaces"
    ws_abs = os.path.abspath(raw_ws if os.path.isabs(raw_ws) else os.path.join(root_abs, raw_ws))
    nm_mode = normalize_node_modules_mode(wt_cfg.get("node_modules_mode", "auto"))
    raw_cargo = wt_cfg.get("cargo_target_dir", "auto")
    cargo_mode = "off" if raw_cargo is False else (str(raw_cargo or "auto").strip() or "auto")
    venv_mode = normalize_python_venv_mode(wt_cfg.get("python_venv_mode", "auto"))
    return {
        "mandatory": mandatory,
        "workspace_dir": ws_abs,
        "workspace_dir_rel": raw_ws.replace("\\", "/").rstrip("/"),
        "node_modules_mode": nm_mode,
        "cargo_target_dir": cargo_mode,
        "python_venv_mode": venv_mode,
    }


def resolve_repo_target_branch(repo_path, project_root=None, component=None):
    """Resolve the effective target branch existing locally in `repo_path`."""
    root_abs = os.path.abspath(project_root or get_project_root())
    target_branch = get_target_branch(root_abs, component=component) or "main"
    if _git_branch_exists(repo_path, target_branch):
        return target_branch
    for alt in ("master", "main", "develop", "dev", "trunk"):
        if alt != target_branch and _git_branch_exists(repo_path, alt):
            return alt
    return target_branch


def list_repo_worktrees(repo_dir):
    """Parse `git worktree list --porcelain` for `repo_dir` into structured entries."""
    out = _git_stdout(repo_dir, ["worktree", "list", "--porcelain"])
    if not out:
        return []
    repo_abs = os.path.abspath(repo_dir)
    repo_norm = os.path.normcase(repo_abs)
    entries = []
    curr = {}

    def _flush():
        if not curr.get("path"):
            return
        wt_abs = os.path.abspath(curr["path"])
        entries.append({
            "path": wt_abs,
            "branch": curr.get("branch", ""),
            "repo_root": repo_abs,
            "is_main": os.path.normcase(wt_abs) == repo_norm,
        })

    for raw in out.splitlines():
        line = raw.strip()
        if not line:
            _flush()
            curr = {}
            continue
        if line.startswith("worktree "):
            curr["path"] = line[len("worktree "):].strip()
        elif line.startswith("branch "):
            ref = line[len("branch "):].strip()
            curr["branch"] = ref.replace("refs/heads/", "")
    _flush()
    return entries


def find_task_worktrees(project_root, task_id="", branch_name="", resolved_db=None):
    """Discover active task worktrees across single-repo and polyrepo layouts."""
    root_abs = os.path.abspath(project_root or get_project_root())
    wt_settings = get_worktree_settings(root_abs)
    ws_roots = [wt_settings["workspace_dir"]]
    default_ws = os.path.abspath(os.path.join(root_abs, ".ngpowers", "workspaces"))
    if os.path.normcase(default_ws) != os.path.normcase(wt_settings["workspace_dir"]):
        ws_roots.append(default_ws)

    task_scope = resolve_task_components_and_repos(
        project_root=root_abs,
        task_id=task_id,
        branch_name=branch_name,
        db_path=resolved_db,
    )
    resolved_branch = (branch_name or task_scope.get("branch_name") or "").strip()

    candidate_repos = []
    seen_repo_norms = set()
    for repo in (task_scope.get("repos") or []) + discover_git_repos(root_abs):
        norm_r = os.path.normcase(os.path.abspath(repo["path"]))
        if norm_r not in seen_repo_norms:
            seen_repo_norms.add(norm_r)
            candidate_repos.append(repo)

    found = []
    seen_wt_norms = set()

    def _add_wt(wt_path, repo_root, component=None, branch=""):
        if not wt_path or not os.path.isdir(wt_path):
            return
        wt_abs = os.path.abspath(wt_path)
        wt_norm = os.path.normcase(wt_abs)
        if wt_norm in seen_wt_norms:
            return
        seen_wt_norms.add(wt_norm)
        found.append({
            "path": wt_abs,
            "repo_root": os.path.abspath(repo_root),
            "component": component,
            "branch": branch,
            "target_branch": resolve_repo_target_branch(repo_root, root_abs, component=component),
        })

    # 0. Explicitly registered worktrees in SQLite task_worktrees table
    if task_id:
        db_file = resolved_db
        if not db_file:
            for folder in (".ngpowers", ".agents"):
                cand = os.path.join(root_abs, folder, "state.db")
                if os.path.isfile(cand):
                    db_file = cand
                    break
        if db_file and os.path.isfile(db_file):
            import sqlite3
            conn = None
            try:
                conn = sqlite3.connect(db_file, timeout=10.0)
                rows = conn.cursor().execute(
                    "SELECT repo_dir, component, branch_name, worktree_path "
                    "FROM task_worktrees WHERE task_id = ? AND status = 'active' ORDER BY id ASC;",
                    (task_id,),
                ).fetchall() or []
                for r_dir, r_comp, r_branch, r_wt in rows:
                    if not r_wt:
                        continue
                    wt_abs = os.path.abspath(r_wt if os.path.isabs(r_wt) else os.path.join(root_abs, r_wt))
                    repo_abs = os.path.abspath(r_dir if os.path.isabs(r_dir) else os.path.join(root_abs, r_dir)) if r_dir else wt_abs
                    _add_wt(wt_abs, repo_abs, component=(r_comp or None), branch=(r_branch or ""))
            except sqlite3.Error:
                pass
            finally:
                if conn:
                    try:
                        conn.close()
                    except sqlite3.Error:
                        pass

    # 1. Linked worktrees registered via `git worktree list --porcelain`
    for repo in candidate_repos:
        r_path = repo["path"]
        comp = repo.get("component")
        for wt in list_repo_worktrees(r_path):
            if wt["is_main"] or not os.path.isdir(wt["path"]):
                continue
            wt_branch = wt.get("branch", "")
            manifest = read_worktree_task_manifest(wt["path"])
            m_tid = str(manifest.get("task_id") or "").strip()
            m_br = str(manifest.get("branch") or "").strip()
            manifest_valid = bool(m_tid) and not (wt_branch and m_br and m_br != wt_branch)
            branch_match = bool(
                resolved_branch
                and resolved_branch.lower() not in _GENERIC_BASE_BRANCHES
                and wt_branch == resolved_branch
            )
            task_match = bool(task_id and manifest_valid and m_tid.upper() == task_id.upper())
            ws_folder_match = False
            wt_norm = os.path.normcase(wt["path"])
            for ws_r in ws_roots:
                ws_r_norm = os.path.normcase(os.path.abspath(ws_r))
                if wt_norm.startswith(ws_r_norm + os.sep):
                    rel_parts = os.path.relpath(wt["path"], ws_r).replace("\\", "/").split("/")
                    if task_id and rel_parts and rel_parts[0].upper() == task_id.upper():
                        ws_folder_match = True
                        break
            if branch_match or task_match or ws_folder_match:
                _add_wt(wt["path"], r_path, component=comp, branch=wt_branch)

    # 2. Direct filesystem worktree folders (single-repo or polyrepo component clones)
    repo_by_comp = {
        str(r["component"]).lower(): r
        for r in candidate_repos
        if r.get("component")
    }
    for ws_r in ws_roots:
        if not os.path.isdir(ws_r):
            continue
        if resolved_branch and resolved_branch.lower() not in _GENERIC_BASE_BRANCHES:
            br_dir = os.path.join(ws_r, resolved_branch)
            if os.path.exists(os.path.join(br_dir, ".git")):
                _add_wt(br_dir, br_dir, component=None, branch=resolved_branch)
        if task_id:
            tid_dir = os.path.join(ws_r, task_id)
            if os.path.exists(os.path.join(tid_dir, ".git")):
                head_br = _git_stdout(tid_dir, ["rev-parse", "--abbrev-ref", "HEAD"])
                _add_wt(tid_dir, tid_dir, component=None, branch=head_br or resolved_branch)
            elif os.path.isdir(tid_dir):
                try:
                    for sub in sorted(os.listdir(tid_dir)):
                        sub_p = os.path.join(tid_dir, sub)
                        if not os.path.isdir(sub_p) or not os.path.exists(os.path.join(sub_p, ".git")):
                            continue
                        head_br = _git_stdout(sub_p, ["rev-parse", "--abbrev-ref", "HEAD"])
                        manifest = read_worktree_task_manifest(sub_p)
                        m_tid = str(manifest.get("task_id") or "").strip()
                        m_br = str(manifest.get("branch") or "").strip()
                        manifest_valid = bool(m_tid) and not (head_br and m_br and m_br != head_br)
                        if (
                            (resolved_branch and head_br == resolved_branch)
                            or (manifest_valid and m_tid.upper() == task_id.upper() and head_br.lower() not in _GENERIC_BASE_BRANCHES)
                        ):
                            parent_repo = repo_by_comp.get(sub.lower(), {}).get("path", sub_p)
                            _add_wt(sub_p, parent_repo, component=sub, branch=head_br or resolved_branch)
                except OSError:
                    pass

    return found


def is_task_branch_merged(project_root, task_id="", branch_name="", resolved_db=None):
    """Return True when the task branch or task commits have already been merged into target_branch."""
    root_abs = os.path.abspath(project_root or get_project_root())
    task_scope = resolve_task_components_and_repos(
        project_root=root_abs,
        task_id=task_id,
        branch_name=branch_name,
        db_path=resolved_db,
    )
    resolved_branch = (branch_name or task_scope.get("branch_name") or "").strip()
    if not resolved_branch and not task_id:
        return False

    candidate_repos = []
    seen_repo_norms = set()
    for repo in (task_scope.get("repos") or []) + discover_git_repos(root_abs):
        norm_r = os.path.normcase(os.path.abspath(repo["path"]))
        if norm_r not in seen_repo_norms:
            seen_repo_norms.add(norm_r)
            candidate_repos.append(repo)

    if not candidate_repos:
        return False

    task_re = (
        re.compile(rf"(?<![A-Za-z0-9]){re.escape(task_id)}(?![0-9])", re.IGNORECASE)
        if task_id
        else None
    )
    branch_re = (
        re.compile(rf"(?<![A-Za-z0-9_/-]){re.escape(resolved_branch)}(?![A-Za-z0-9_/-])")
        if resolved_branch and resolved_branch.lower() not in _GENERIC_BASE_BRANCHES
        else None
    )

    def _subject_matches(subject):
        if task_re and task_re.search(subject):
            return True
        if branch_re and branch_re.search(subject):
            return True
        return False

    merged_repos = 0
    unmerged_branch_repos = 0

    for repo in candidate_repos:
        r_path = repo["path"]
        comp = repo.get("component")
        target_branch = resolve_repo_target_branch(r_path, root_abs, component=comp)
        if not _git_branch_exists(r_path, target_branch):
            continue

        branch_exists = bool(
            resolved_branch
            and resolved_branch.lower() not in _GENERIC_BASE_BRANCHES
            and _git_branch_exists(r_path, resolved_branch)
        )
        if branch_exists:
            import subprocess
            anc = subprocess.run(
                ["git", "merge-base", "--is-ancestor", f"refs/heads/{resolved_branch}", f"refs/heads/{target_branch}"],
                cwd=r_path,
                capture_output=True,
                text=True,
                timeout=10,
            )
            if anc.returncode != 0:
                unmerged_branch_repos += 1
                continue
            br_sha = _git_stdout(r_path, ["rev-parse", f"refs/heads/{resolved_branch}"])
            tg_sha = _git_stdout(r_path, ["rev-parse", f"refs/heads/{target_branch}"])
            if br_sha and tg_sha and br_sha != tg_sha:
                merged_repos += 1
                continue
            subjects = _git_stdout(r_path, ["log", "-n", "50", "--format=%s", f"refs/heads/{target_branch}"]).splitlines()
            if any(_subject_matches(s) for s in subjects):
                merged_repos += 1
            else:
                unmerged_branch_repos += 1
        else:
            subjects = _git_stdout(r_path, ["log", "-n", "100", "--format=%s", f"refs/heads/{target_branch}"]).splitlines()
            if any(_subject_matches(s) for s in subjects):
                merged_repos += 1

    return merged_repos > 0 and unmerged_branch_repos == 0


def resolve_task_components_and_repos(
    project_root=None,
    task_id="",
    branch_name="",
    service_id="",
    artifact_dir="",
    db_path=None,
):
    """
    Resolve target component names and enclosing Git repositories for a task
    in both single-repo and polyrepo workspaces.

    Priority:
    1. Explicit `service_id`.
    2. Child/root Git repositories containing `refs/heads/<branch_name>` or a task worktree.
    3. Task artifacts (`.delta.md` frontmatter `service`, then component mentions in `task.md`/`prd.md`/`purpose.md`).
    4. Active `change_capability_locks` in `state.db` for `task_id`.
    5. Root `.git` repository fallback (for single-repo/monorepo workspaces).
    """
    root_abs = os.path.abspath(project_root or get_project_root())
    all_repos = discover_git_repos(root_abs)
    comp_entries = resolve_component_paths(root_abs)

    comp_by_lower = {}
    for entry in comp_entries:
        comp_by_lower[entry["name"].lower()] = entry

    repo_by_norm = {os.path.normcase(r["path"]): r for r in all_repos}
    repo_by_comp_lower = {}
    for r in all_repos:
        if r.get("component"):
            repo_by_comp_lower[str(r["component"]).lower()] = r
        base_name = os.path.basename(r["path"]).lower()
        repo_by_comp_lower.setdefault(base_name, r)

    resolved_branch = (branch_name or "").strip()
    resolved_art = (artifact_dir or "").strip()
    locked_services = []
    registered_wt_rows = []

    if task_id:
        db_file = db_path
        if not db_file:
            for folder in (".ngpowers", ".agents"):
                cand = os.path.join(root_abs, folder, "state.db")
                if os.path.isfile(cand):
                    db_file = cand
                    break
        if db_file and os.path.isfile(db_file):
            import sqlite3
            conn = None
            try:
                conn = sqlite3.connect(db_file, timeout=10.0)
                cur = conn.cursor()
                if not resolved_branch:
                    row = cur.execute(
                        "SELECT branch_name FROM tasks WHERE task_id = ? LIMIT 1;",
                        (task_id,),
                    ).fetchone()
                    if row and row[0]:
                        resolved_branch = str(row[0]).strip()
                if not resolved_art:
                    row = cur.execute(
                        "SELECT artifact_dir FROM task_artifacts WHERE task_id = ? LIMIT 1;",
                        (task_id,),
                    ).fetchone()
                    if row and row[0]:
                        resolved_art = str(row[0]).strip()
                try:
                    rows = cur.execute(
                        "SELECT DISTINCT service FROM change_capability_locks WHERE task_id = ? AND service != '';",
                        (task_id,),
                    ).fetchall()
                    locked_services = [str(r[0]).strip() for r in rows if r and r[0]]
                except sqlite3.Error:
                    pass
                try:
                    registered_wt_rows = cur.execute(
                        "SELECT repo_dir, component, branch_name FROM task_worktrees WHERE task_id = ? ORDER BY id ASC;",
                        (task_id,),
                    ).fetchall() or []
                except sqlite3.Error:
                    registered_wt_rows = []
            except sqlite3.Error:
                pass
            finally:
                if conn:
                    try:
                        conn.close()
                    except sqlite3.Error:
                        pass

    matched_components = []
    matched_comp_seen = set()
    matched_repos = []
    matched_repo_seen = set()

    def _add_repo(repo_entry):
        if not repo_entry:
            return
        norm_p = os.path.normcase(os.path.abspath(repo_entry["path"]))
        if norm_p not in matched_repo_seen:
            matched_repo_seen.add(norm_p)
            matched_repos.append(repo_entry)
        comp = repo_entry.get("component")
        if comp:
            comp_key = str(comp).lower()
            if comp_key not in matched_comp_seen:
                matched_comp_seen.add(comp_key)
                matched_components.append(str(comp))

    def _add_component(comp_name):
        cleaned = str(comp_name or "").strip()
        if not cleaned or cleaned.lower() == "default":
            return
        key = cleaned.lower()
        entry = comp_by_lower.get(key)
        canonical_name = entry["name"] if entry else cleaned
        if canonical_name.lower() not in matched_comp_seen:
            matched_comp_seen.add(canonical_name.lower())
            matched_components.append(canonical_name)

        if key in repo_by_comp_lower:
            _add_repo(repo_by_comp_lower[key])
            return
        if entry:
            g_root = find_git_root(entry["abs_path"], boundary_root=root_abs)
            if g_root:
                norm_g = os.path.normcase(os.path.abspath(g_root))
                if norm_g in repo_by_norm:
                    _add_repo(repo_by_norm[norm_g])
                else:
                    _add_repo({"path": os.path.abspath(g_root), "component": canonical_name})
            return
        # Fallback: check if comp_name is a direct directory path inside root_abs
        cand_dir = os.path.abspath(cleaned if os.path.isabs(cleaned) else os.path.join(root_abs, cleaned))
        if os.path.isdir(cand_dir):
            g_root = find_git_root(cand_dir, boundary_root=root_abs)
            if g_root:
                norm_g = os.path.normcase(os.path.abspath(g_root))
                _add_repo(repo_by_norm.get(norm_g, {"path": os.path.abspath(g_root), "component": canonical_name}))

    # 1. Explicit service_id
    if service_id and str(service_id).strip().lower() != "default":
        _add_component(service_id)

    # 1b. Registered task_worktrees rows
    for wt_repo_raw, wt_comp, _ in registered_wt_rows:
        if wt_comp:
            _add_component(wt_comp)
        if wt_repo_raw:
            wt_repo_abs = os.path.abspath(wt_repo_raw if os.path.isabs(wt_repo_raw) else os.path.join(root_abs, wt_repo_raw))
            norm_r = os.path.normcase(wt_repo_abs)
            if norm_r in repo_by_norm:
                _add_repo(repo_by_norm[norm_r])
            elif os.path.exists(os.path.join(wt_repo_abs, ".git")):
                _add_repo({"path": wt_repo_abs, "component": wt_comp or None})

    # 2. Repositories containing refs/heads/<branch_name>
    if resolved_branch and resolved_branch.lower() not in _GENERIC_BASE_BRANCHES:
        for repo in all_repos:
            if _git_branch_exists(repo["path"], resolved_branch):
                _add_repo(repo)

    # 2b. Polyrepo worktree folders (.ngpowers/workspaces/<task_id>/<component>)
    if task_id:
        cfg = load_config(root_abs)
        ws_rel = str((cfg.get("worktrees") or {}).get("workspace_dir") or ".ngpowers/workspaces")
        ws_task_dir = os.path.join(root_abs, ws_rel, task_id)
        if os.path.isdir(ws_task_dir):
            try:
                for child in sorted(os.listdir(ws_task_dir)):
                    child_p = os.path.join(ws_task_dir, child)
                    if os.path.isdir(child_p) and (
                        child.lower() in comp_by_lower or child.lower() in repo_by_comp_lower
                    ):
                        _add_component(child)
            except OSError:
                pass

    # 3. Task artifacts (.delta.md frontmatter service + component mentions in task.md/prd.md/purpose.md)
    art_abs = ""
    if resolved_art:
        art_abs = resolved_art if os.path.isabs(resolved_art) else os.path.join(root_abs, resolved_art)
    elif task_id:
        active_base = get_docs_path("active", root_abs)
        cand = os.path.join(active_base, task_id)
        if os.path.isdir(cand):
            art_abs = cand
        elif os.path.isdir(active_base):
            prefix = f"{task_id}_"
            for entry_name in sorted(os.listdir(active_base)):
                if entry_name.startswith(prefix) and os.path.isdir(os.path.join(active_base, entry_name)):
                    art_abs = os.path.join(active_base, entry_name)
                    break

    if art_abs and os.path.isdir(art_abs):
        # 3a. Delta specs frontmatter `service:`
        for walk_root, _, files in os.walk(art_abs):
            for fn in sorted(files):
                if fn.endswith(".delta.md"):
                    try:
                        with open(os.path.join(walk_root, fn), "r", encoding="utf-8", errors="ignore") as f:
                            txt = f.read()
                        fm_m = re.match(r"^---\r?\n(.*?)\r?\n---(?:\r?\n|$)", txt, re.DOTALL)
                        if fm_m:
                            meta = yaml.safe_load(fm_m.group(1)) or {}
                            if isinstance(meta, dict) and meta.get("service"):
                                _add_component(meta["service"])
                    except Exception:
                        pass

        # 3b. Component mentions in task.md / prd.md / purpose.md / walkthrough.md (only if nothing resolved yet)
        if not matched_components and (comp_entries or all_repos):
            doc_texts = []
            for doc_name in ("task.md", "prd.md", "purpose.md", "walkthrough.md"):
                doc_p = os.path.join(art_abs, doc_name)
                if os.path.isfile(doc_p):
                    try:
                        with open(doc_p, "r", encoding="utf-8", errors="ignore") as f:
                            doc_texts.append(f.read())
                    except OSError:
                        pass
            combined_docs = "\n".join(doc_texts)
            if combined_docs:
                candidates = []
                for entry in comp_entries:
                    candidates.append((entry["name"], entry["raw_path"]))
                for repo in all_repos:
                    comp_n = repo.get("component")
                    if comp_n and comp_n.lower() not in comp_by_lower:
                        rel_r = os.path.relpath(repo["path"], root_abs).replace("\\", "/")
                        candidates.append((comp_n, rel_r))

                for comp_name, raw_path in candidates:
                    tokens = [comp_name]
                    if raw_path and raw_path not in (".", comp_name):
                        tokens.append(raw_path)
                    for tok in tokens:
                        if len(tok) < 2:
                            continue
                        pat = rf"(?<![A-Za-z0-9_-]){re.escape(tok)}(?![A-Za-z0-9_-])"
                        if re.search(pat, combined_docs, re.IGNORECASE):
                            _add_component(comp_name)
                            break

    # 4. Capability locks fallback
    if not matched_components and locked_services:
        for svc in locked_services:
            _add_component(svc)

    # 5. Single-repo root fallback
    if not matched_repos and os.path.exists(os.path.join(root_abs, ".git")):
        root_norm = os.path.normcase(root_abs)
        _add_repo(repo_by_norm.get(root_norm, {"path": root_abs, "component": None}))

    return {
        "components": matched_components,
        "repos": matched_repos,
        "branch_name": resolved_branch,
    }


if __name__ == "__main__":
    print(yaml.dump(load_config(), default_flow_style=False))



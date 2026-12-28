"""Framework semver metadata and project configuration fallback/migration helpers."""

import json
import os
import re
from typing import Any, Dict, Optional
import yaml


def _cfg():
    import ngpowers.core.config as mod
    return mod


_SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")

def get_framework_version(framework_root: Optional[str] = None) -> str:
    """Resolve NGPowers framework version from VERSION SSOT, plugin.json, or package metadata."""
    fw_root = os.path.abspath(framework_root or _cfg().get_framework_root())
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
    """Validate SemVer and atomically update SSOT version files across manifests, docs, issue template, and golden fixtures."""
    clean_ver = str(new_version or "").strip().lstrip("vV")
    if not _SEMVER_RE.match(clean_ver):
        raise ValueError(f"Invalid SemVer version '{new_version}'. Expected X.Y.Z (e.g. 2.3.0).")

    fw_root = os.path.abspath(framework_root or _cfg().get_framework_root())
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

    for readme_name in ("README.md", "README.ru.md"):
        readme_path = os.path.join(fw_root, readme_name)
        if os.path.isfile(readme_path):
            with open(readme_path, "r", encoding="utf-8") as f:
                readme_text = f.read()
            new_readme, count = re.subn(
                r"(\bNGPowers\s+\(`v)[^`]+(`\))",
                rf"\g<1>{clean_ver}\g<2>",
                readme_text,
            )
            if count > 0 and new_readme != readme_text:
                with open(readme_path, "w", encoding="utf-8", newline="\n") as f:
                    f.write(new_readme)
                updated_files.append(readme_name)

    for doc_rel in ("docs/README.md", "docs/README.ru.md"):
        doc_path = os.path.join(fw_root, *doc_rel.split("/"))
        if os.path.isfile(doc_path):
            with open(doc_path, "r", encoding="utf-8") as f:
                doc_text = f.read()
            new_doc, count = re.subn(
                r"^(#\s+[^\n`]+\(`v)[^`]+(`\))",
                rf"\g<1>{clean_ver}\g<2>",
                doc_text,
                count=1,
                flags=re.MULTILINE,
            )
            if count > 0 and new_doc != doc_text:
                with open(doc_path, "w", encoding="utf-8", newline="\n") as f:
                    f.write(new_doc)
                updated_files.append(doc_rel)

    issue_tpl_rel = ".github/ISSUE_TEMPLATE/bug_report.yml"
    issue_tpl_path = os.path.join(fw_root, *issue_tpl_rel.split("/"))
    if os.path.isfile(issue_tpl_path):
        with open(issue_tpl_path, "r", encoding="utf-8") as f:
            tpl_text = f.read()
        new_tpl, count = re.subn(
            r'(id:\s*version\b[\s\S]*?placeholder:\s*")[^"]+(")',
            rf"\g<1>{clean_ver}\g<2>",
            tpl_text,
            count=1,
        )
        if count > 0 and new_tpl != tpl_text:
            with open(issue_tpl_path, "w", encoding="utf-8", newline="\n") as f:
                f.write(new_tpl)
            updated_files.append(issue_tpl_rel)

    golden_dir = os.path.join(fw_root, "ngpowers", "contracts", "telemetry", "golden")
    if os.path.isdir(golden_dir):
        for fname in sorted(os.listdir(golden_dir)):
            if not (fname.startswith("valid_") and fname.endswith(".json")):
                continue
            fpath = os.path.join(golden_dir, fname)
            if not os.path.isfile(fpath):
                continue
            with open(fpath, "r", encoding="utf-8") as f:
                data = json.load(f)
            changed = False
            for ev in data.get("events", []):
                if isinstance(ev, dict) and "app_version" in ev and ev["app_version"] != clean_ver:
                    ev["app_version"] = clean_ver
                    changed = True
            if changed:
                with open(fpath, "w", encoding="utf-8", newline="\n") as f:
                    json.dump(data, f, indent=2, ensure_ascii=False)
                    f.write("\n")
                updated_files.append(f"ngpowers/contracts/telemetry/golden/{fname}")

    return {
        "status": "success",
        "old_version": old_ver,
        "new_version": clean_ver,
        "updated_files": updated_files,
    }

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
            "mcp_mode": "off",
            "agent_roster": "lean",
            "include_admin_skills": False,
            "language": "en",
            "stacks": [],
            "addons": [],
            "ides": [],
        },
        "templates": {"pack": "en"},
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
            "enabled": True,
            "local_enabled": True,
            "mandatory": False,
            "export": ["html", "jsonl"],
            "remote_enabled": True,
        },
        "network": {
            "mirror": "auto",
            "connect_timeout_ms": 800,
            "read_timeout_ms": 1200,
            "attempt_deadline_ms": 1500,
            "sticky_ttl_hours": 12,
            "probe_interval_minutes": 60,
            "offline_backoff_seconds": 300,
            "ca_bundle": "",
            "proxy_url": "",
            "endpoints": {
                "telemetry": "",
                "updates": "",
                "docs": "",
            },
        },
        "updates": {
            "notifier_enabled": True,
            "check_interval_hours": 24,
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
            "run_component_checks": False,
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
            "ci": {
                "provider": "",
                "base_url": "",
                "token_env": "",
                "user_env": "",
                "project": "",
                "default_workflow": "",
                "rollback_workflow": "",
                "default_ref": "",
                "batch_mode": "per_service",
                "batch_service": "",
                "services_var": "",
                "api_prefix": "",
                "auth_scheme": "",
                "poll_interval_sec": 10,
                "watch_timeout_sec": 900,
                "services": {},
                "custom_cli": {},
            },
            "environments": {
                "local": {"runtime_mode": "", "max_autonomy": "R5", "hitl_required": False},
                "stage": {"runtime_mode": "", "max_autonomy": "R4", "hitl_required": False},
                "prod": {"runtime_mode": "", "max_autonomy": "R2", "hitl_required": True, "require_rollback_plan": True},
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
            "default_window": "24h",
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
            "opensearch": {
                "enabled": False,
                "url": "",
                "mode": "direct",
                "index": "logs-*",
                "time_field": "@timestamp",
                "tenant": "",
                "xsrf_header": "",
                "include_alerts": False,
                "token_env": "",
                "queries": {},
            },
            "sentry": {
                "enabled": False,
                "url": "https://sentry.io",
                "org": "",
                "project": "",
                "token_env": "SENTRY_AUTH_TOKEN",
                "query": "is:unresolved",
            },
            "clickhouse": {
                "enabled": False,
                "url": "",
                "database": "",
                "token_env": "",
                "queries": {},
            },
            "alertmanager": {
                "enabled": False,
                "url": "",
                "token_env": "",
            },
            "datadog": {
                "enabled": False,
                "site": "datadoghq.com",
                "url": "",
                "api_key_env": "DD_API_KEY",
                "app_key_env": "DD_APPLICATION_KEY",
                "tags": [],
                "queries": {},
            },
            "posthog": {
                "enabled": False,
                "url": "https://app.posthog.com",
                "project_id": "",
                "token_env": "POSTHOG_API_KEY",
                "insight_ids": [],
                "queries": {},
            },
            "zabbix": {
                "enabled": False,
                "url": "",
                "token_env": "ZABBIX_API_TOKEN",
                "groupids": [],
                "min_severity": 2,
            },
            "traces": {
                "enabled": False,
                "backend": "tempo",
                "url": "",
                "min_duration": "500ms",
                "token_env": "",
            },
            "tracker": {
                "enabled": False,
                "provider": "github",
                "url": "",
                "repo": "",
                "project_id": "",
                "labels": [],
                "query": "",
                "token_env": "",
            },
            "http_json": {
                "enabled": False,
                "endpoints": {},
            },
            "custom_pipes": {
                "enabled": False,
                "pipes": {},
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
            "semgrep_config": "auto",
            "exclude_paths": [],
        },
        "events": {
            "enabled": False,
            "mode": "off",  # off | hooks | ci | daemon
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
        "board": {
            "enabled": False,
            "mcp_app": False,
            "host": "127.0.0.1",
            "port": 27420,
            "port_fallback": True,
            "port_range_end": 27439,
            "launch_mode": "on_demand",
            "execution_driver": "auto",
            "dnd_execution_policy": "pickup_modal",
            "cli_runner": {
                "preset": "claude",
                "cmd_template": [],
                "timeout_sec": 900,
            },
            "prompt_ttl_hours": 24,
            "sse_poll_ms": 400,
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
            "install_pre_push": False,
            "pre_push_enabled": True,
            "pre_push_stages": ["build_cmd", "lint_cmd", "test_cmd"],
            "pre_push_extra_cmds": [],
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
            "mcp_tools_warn_count": 5,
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
                "uv.lock",
                "pylock.toml",
                "poetry.lock",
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

def find_missing_config_keys(project_root=None):
    """Compares raw .ngpowers/config.yml on disk against _cfg().get_default_config() to detect schema drift after framework updates."""
    if not project_root:
        project_root = _cfg().get_project_root()
    cfg_path = _cfg().resolve_config_path(project_root)
    defaults = _cfg().get_default_config()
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
        project_root = _cfg().get_project_root()
    cfg_path = _cfg().resolve_config_path(project_root)
    before = find_missing_config_keys(project_root)
    os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
    merged = _cfg().load_config(project_root)
    with open(cfg_path, "w", encoding="utf-8") as f:
        f.write(_cfg().dump_project_config_yaml(merged))
    return {
        "status": "migrated" if before["missing_keys"] or not before["config_exists"] else "up_to_date",
        "config_path": cfg_path,
        "added_sections": before["missing_sections"],
        "added_keys": before["missing_keys"],
    }

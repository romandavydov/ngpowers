#!/usr/bin/env python3
"""NGPowers Adaptive Multi-IDE Lifecycle Manager (`init` / `reconfigure` / `install` / `update` / `uninstall`)."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import yaml

from ngpowers.cli.installer_adapters import (
    ANTIGRAVITY_AGENT_TOOLS,
    ANTIGRAVITY_READONLY_AUDIT_TOOLS,
    ANTIGRAVITY_WRITE_TOOLS,
    _AGENT_FRONTMATTER_RE,
    _clean_antigravity_discovery,
    _clean_claude_hooks,
    _clean_cursor_hooks,
    _cleanup_cursor_rules,
    _discover_framework_agents,
    _group_component_rows,
    _is_framework_symlink_escape,
    _is_ngpowers_hook_entry,
    _mcp_server_entry,
    _parse_agent_markdown,
    _read_clean_cursor_template,
    _read_framework_version,
    _remove_legacy_antigravity_root_manifest,
    _remove_managed_agents,
    _remove_managed_skills_json,
    _render_agent_profile_for_env,
    _strip_marker_block,
    _sync_antigravity_discovery,
    _sync_antigravity_rules,
    _sync_claude_hooks,
    _sync_cursor_hooks,
    _sync_cursor_rules,
    _sync_managed_agents,
    render_entry_doc_block,
    strip_entry_doc,
    upsert_entry_doc,
)
from ngpowers.cli.installer_links import (
    AGENTS_SUBDIR,
    GITIGNORE_END,
    GITIGNORE_START,
    MANAGED_SKILL_MARKER,
    MARKER_END,
    MARKER_START,
    NATIVE_AGENT_ENVS,
    SHARED_SUBDIRS,
    SUBDIRS_TO_LINK,
    SUPPORTED_ENVS,
    _REQUIRED_SECURITY_CARDS,
    _REQUIRED_TEMPLATES,
    _SKILL_REL_DEP_RE,
    _collect_missing_skill_deps,
    _has_non_framework_entries,
    _is_managed_skill_copy,
    _load_manifest,
    _mount_single_skill,
    _remove_dir_if_empty,
    _repair_split_workspace_roots,
    _safe_replace_dir_with_junction,
    _save_manifest,
    _strip_managed_gitignore,
    _sync_managed_gitignore,
    _sync_selective_skills,
    _sync_shared_subdir,
    _verify_and_repair_env_integrity,
    auto_discover_envs,
    cleanup_legacy_scripts_link,
    create_symlink,
    ensure_editable_cli,
    get_ngpowers_home,
    is_junction_or_symlink,
    remove_ngpowers_links,
    remove_single_link,
)
from ngpowers.cli.profile_manager import (
    PRESETS,
    apply_preset,
    detect_repo_profile,
    resolve_agent_roster,
    resolve_enabled_skills,
    resolve_mcp_profile,
    resolve_skill_dependencies,
    save_profile,
)
from ngpowers.core.config import (
    discover_split_workspace_roots,
    get_framework_root,
    get_framework_version,
    get_project_root,
    inspect_testing_tier_path,
    is_ephemeral_uvx_path,
    is_ephemeral_uvx_runtime,
    load_config,
    load_profile,
    resolve_config_path,
    resolve_testing_tiers,
)


def run_interactive_wizard(target_dir: str) -> Dict[str, Any]:
    """7-step adaptive interactive setup wizard ('what is needed & how strictly')."""
    detected = detect_repo_profile(target_dir)
    print(f"\n=== NGPowers v{get_framework_version()} Interactive Installer ===")
    print(f"Detected stacks: {', '.join(detected['detected_stacks']) or 'none'}")
    print(f"Detected IDEs  : {', '.join(detected['detected_ides']) or 'none'}\n")

    def ask(prompt_txt: str, default: str) -> str:
        ans = input(f"{prompt_txt} [{default}]: ").strip()
        return ans or default

    scope_map = {"1": "pdlc", "2": "pslc", "3": "e2e"}
    print("Step 1 - Choose Lifecycle Contour:")
    print("  1) PDLC Only (Product/Feature Delivery)")
    print("  2) AI-PSLC Only (Operations, Runbooks, Incidents)")
    print("  3) E2E (PDLC + PSLC + Seamless Bridge)")
    s1 = ask("Selection (1/2/3)", "1")
    lifecycle = scope_map.get(s1, "pdlc")

    pdlc_subscope = "all"
    pdlc_depth = "standard"
    pslc_autonomy = "R2"

    print("\nStep 2 - Depth & Autonomy:")
    if lifecycle in ("pdlc", "e2e"):
        sub_map = {"1": "all", "2": "discovery", "3": "delivery"}
        pdlc_subscope = sub_map.get(ask("  PDLC Subscope (1=all, 2=discovery, 3=delivery)", "1"), "all")
        dep_map = {"1": "lite", "2": "standard", "3": "strict"}
        pdlc_depth = dep_map.get(ask("  PDLC Strictness (1=lite, 2=standard, 3=strict)", "2"), "standard")
    detected_rt = detected.get("detected_runtime") or {}
    runtime_mode = ""
    runtime_ns = ""
    runtime_stack = ""
    runtime_compose = ""
    if lifecycle in ("pslc", "e2e"):
        auto_map = {"1": "R1", "2": "R2", "3": "R3", "4": "R4"}
        pslc_autonomy = auto_map.get(
            ask("  PSLC Autonomy (1=Advisory R1, 2=Supervised R2, 3=Guided R3, 4=Autonomous R4)", "2"),
            "R2",
        )
        orr_map = {"1": "strict_only", "2": "always", "3": "advisory", "4": "off"}
        orr_enforcement = orr_map.get(
            ask("  ORR Gate Enforcement (1=strict_only, 2=always, 3=advisory, 4=off)", "1"),
            "strict_only",
        )
        det_mode = detected_rt.get("primary_mode", "local_only")
        default_rt = "release_artifact" if det_mode == "local_only" else det_mode
        if det_mode == "local_only":
            print("  [Note] No cluster/server orchestrator detected (local_only). Consider 'release_artifact' or 'local_dev' (or pdlc-only).")
        rt_map = {
            "1": "kubernetes",
            "2": "docker_compose",
            "3": "docker_swarm",
            "4": "systemd",
            "5": "release_artifact",
            "6": "local_dev",
        }
        rt_rev = {v: k for k, v in rt_map.items()}
        rt_choice = ask(
            "  PSLC Runtime (1=kubernetes, 2=docker_compose, 3=docker_swarm, 4=systemd, 5=release_artifact, 6=local_dev)",
            rt_rev.get(default_rt, "5"),
        )
        runtime_mode = rt_map.get(rt_choice, default_rt)
        if runtime_mode == "kubernetes":
            runtime_ns = ask("  Kubernetes Namespace", detected_rt.get("namespace_hint") or "default")
        elif runtime_mode == "docker_compose":
            runtime_compose = ask("  Compose File", detected_rt.get("compose_file") or "docker-compose.yml")
        elif runtime_mode == "docker_swarm":
            runtime_stack = ask("  Docker Swarm Stack Name", "app")
    else:
        orr_enforcement = "strict_only"

    print("\nStep 3 - Install Scope, Language & Team Size:")
    inst_scope = {"1": "project", "2": "global"}.get(ask("  Install scope (1=project, 2=global)", "1"), "project")
    raw_lang = ask("  Artifact & template language (en / ru / custom)", "en").strip().lower() or "en"
    lang_code = "en" if raw_lang.startswith("en") else ("ru" if raw_lang.startswith("ru") else raw_lang.split("-", 1)[0])
    default_pack = "ru" if lang_code == "ru" else "en"
    template_pack = default_pack
    try:
        from ngpowers.core.template_packs import discover_template_packs
        avail_packs = discover_template_packs(project_root=target_dir)
        custom_packs = [n for n, m in sorted(avail_packs.items()) if m.get("scope") != "builtin"]
        if custom_packs:
            print(f"    Available custom template packs: {', '.join(custom_packs)}")
        chosen_pack = ask(
            f"  Template pack ({', '.join(sorted(avail_packs.keys()))})",
            default_pack if default_pack in avail_packs else "en",
        ).strip()
        if chosen_pack in avail_packs:
            template_pack = chosen_pack
    except Exception:
        template_pack = default_pack
    org_mode = {"1": "solo", "2": "small_team", "3": "platform_enabling"}.get(
        ask("  Org profile (1=solo, 2=small_team, 3=platform_enabling)", "2"), "small_team"
    )

    print("\nStep 4 - Stacks, Addons & Specs Topology:")
    default_stacks = ",".join(detected["detected_stacks"])
    raw_stacks = ask("  Stacks (comma-separated)", default_stacks)
    stacks = [s.strip() for s in raw_stacks.split(",") if s.strip()]
    raw_addons = ask("  Optional addons (comma-separated, e.g. events,board)", "")
    addons = [a.strip().lower() for a in raw_addons.split(",") if a.strip()]

    board_setup: Optional[Dict[str, Any]] = None
    if "board" in addons:
        print("  [Board Addon] Local Kanban cockpit configuration:")
        raw_port = ask("    Board port (1024-65535)", "27420")
        try:
            b_port = int(raw_port)
            if not (1024 <= b_port <= 65535):
                b_port = 27420
        except ValueError:
            b_port = 27420
        b_launch = {"1": "on_demand", "2": "auto_on_ide"}.get(
            ask("    Launch mode (1=on_demand, 2=auto_on_ide)", "1"),
            "on_demand",
        )
        b_driver = ask(
            "    Execution driver (auto / antigravity / cli_runner / builtin_llm / ide_pickup)",
            "auto",
        ).strip().lower() or "auto"
        board_setup = {
            "port": b_port,
            "launch_mode": b_launch,
            "execution_driver": b_driver,
            "mcp_app": False,
        }

    print("\nStep 5 - Target IDEs & Base Branch:")
    default_ides = ",".join(detected["detected_ides"] or ["antigravity"])
    raw_ides = ask(f"  IDEs ({', '.join(SUPPORTED_ENVS)})", default_ides)
    ides = [i.strip() for i in raw_ides.split(",") if i.strip() in SUPPORTED_ENVS] or ["antigravity"]
    # Double-gate: prompt for Antigravity MCP App ONLY when BOTH board addon AND antigravity IDE are selected
    if board_setup is not None and "antigravity" in ides:
        ans_mcp_app = ask("  Enable native Antigravity MCP App board panel (aux_pane/global)? [y/N]", "n")
        board_setup["mcp_app"] = ans_mcp_app.strip().lower() in ("y", "yes", "true", "1")
    target_branch = ask("  Target Git Branch (main / master / develop)", detected.get("default_branch") or "main")

    detected_testing = detected.get("detected_testing") or {}
    detected_testing_paths = detected.get("detected_testing_paths") or {}
    detected_candidates = detected.get("detected_testing_candidates") or {}

    def _format_candidate(cand: Dict[str, Any]) -> str:
        fws = ", ".join(cand.get("frameworks") or []) or "heuristic"
        emb = " [embedded in frontend]" if cand.get("embedded_in_frontend") else ""
        return f"{cand.get('path')} ({fws}){emb}"

    def _prompt_tier_path(tier_key: str, label: str, default_path: str) -> str:
        cands = list(detected_candidates.get(tier_key) or [])
        if cands:
            print(f"    Detected {label} candidate(s):")
            for idx, cand in enumerate(cands, 1):
                print(f"      {idx}. {_format_candidate(cand)}")
        best_default = (cands[0].get("path") if cands else "") or default_path
        chosen = ask(
            f"    {label} directory/repo path (relative like ../qa or absolute)",
            best_default,
        )
        while chosen:
            abs_chosen = os.path.abspath(chosen if os.path.isabs(chosen) else os.path.join(target_dir, chosen))
            if os.path.isdir(abs_chosen):
                fw_info = inspect_testing_tier_path(abs_chosen, tier_key)
                if fw_info.get("framework_status") == "mismatch":
                    print(f"    [WARN] {fw_info.get('warning')}")
                    keep = ask("    Keep this path anyway? (y/n)", "n").lower().startswith("y")
                    if keep:
                        break
                    chosen = ask(f"    Enter corrected {label} path (or leave empty to skip)", best_default if best_default != chosen else "")
                    continue
            break
        return chosen

    print("\nStep 6 - Testing Contours (auto-detected; confirm or adjust, do NOT invent missing contours):")
    has_api_e2e = ask(
        "  Enable API E2E testing gate? (y/n)",
        "y" if detected_testing.get("api_e2e") else "n",
    ).lower().startswith("y")
    api_e2e_path = ""
    api_e2e_cmd = ""
    if has_api_e2e:
        api_e2e_path = _prompt_tier_path("api_e2e", "API E2E", detected_testing_paths.get("api_e2e", ""))
        api_e2e_cmd = ask("    API E2E command (optional, Enter for default)", "")

    has_ui_e2e = ask(
        "  Enable UI/Playwright E2E testing gate? (y/n)",
        "y" if detected_testing.get("ui_e2e") else "n",
    ).lower().startswith("y")
    ui_e2e_path = ""
    ui_e2e_cmd = ""
    if has_ui_e2e:
        ui_e2e_path = _prompt_tier_path("ui_e2e", "UI/Playwright E2E", detected_testing_paths.get("ui_e2e", ""))
        ui_e2e_cmd = ask("    UI E2E command (optional, Enter for Playwright default)", "")

    obs_setup: Optional[Dict[str, Any]] = None
    init_product_ctx = False
    if lifecycle in ("pdlc", "e2e") and pdlc_subscope in ("all", "discovery"):
        obs_hints: Dict[str, Any] = {}
        try:
            from ngpowers.ops.observability_connectors import detect_observability_hints
            obs_hints = detect_observability_hints(target_dir)
        except Exception:
            obs_hints = {}
        _obs_hint_keys = (
            "prometheus", "grafana", "loki", "opensearch", "kibana",
            "sentry", "clickhouse", "alertmanager", "datadog", "posthog", "zabbix", "traces",
        )
        detected_obs_names = [k for k in _obs_hint_keys if (obs_hints.get(k) or {}).get("detected")]
        print("\nStep 7 - Product Owner Context & Observability (Optional, auto-detected):")
        if detected_obs_names:
            print(f"  [Auto-detected observability hints]: {', '.join(detected_obs_names)}")
        init_product_ctx = ask("  Create docs/product/product_context.md if missing? (y/n)", "y").lower().startswith("y")
        want_obs = ask(
            "  Connect read-only Observability (Prometheus / Grafana / Loki / OpenSearch / Sentry / ClickHouse / ...) for PO & SRE? (y/n)",
            "y" if detected_obs_names else "n",
        ).lower().startswith("y")
        if want_obs:
            available_obs = (
                "prometheus", "grafana", "loki", "opensearch", "sentry",
                "clickhouse", "alertmanager", "datadog", "posthog", "zabbix", "traces",
            )
            default_list: List[str] = []
            for k in detected_obs_names:
                mapped = "opensearch" if k == "kibana" else k
                if mapped in available_obs and mapped not in default_list:
                    default_list.append(mapped)
            default_sel = ",".join(default_list) if default_list else "prometheus,grafana"
            print(f"    Available: {', '.join(available_obs)} (or 'all')")
            sel_raw = ask("    Select connectors (comma-separated)", default_sel)
            sel_tokens = [s.strip().lower() for s in sel_raw.split(",") if s.strip()]
            selected_obs = set(available_obs) if "all" in sel_tokens else set(sel_tokens)

            p_url = ask("    Prometheus / VictoriaMetrics URL", (obs_hints.get("prometheus") or {}).get("url_hint", "")) if "prometheus" in selected_obs else ""
            g_url = ask("    Grafana URL", (obs_hints.get("grafana") or {}).get("url_hint", "")) if "grafana" in selected_obs else ""
            g_tok = ask("    Grafana token ENV var name", "GRAFANA_API_TOKEN") if g_url else "GRAFANA_API_TOKEN"
            l_url = ask("    Loki URL", (obs_hints.get("loki") or {}).get("url_hint", "")) if "loki" in selected_obs else ""
            os_hint = (obs_hints.get("opensearch") or {}).get("url_hint", "") or (obs_hints.get("kibana") or {}).get("url_hint", "")
            os_url = ask("    OpenSearch / Elasticsearch / Kibana (PVS) URL", os_hint) if "opensearch" in selected_obs else ""
            s_url = ask("    Sentry / GlitchTip URL", (obs_hints.get("sentry") or {}).get("url_hint", "")) if "sentry" in selected_obs else ""
            ch_url = ask("    ClickHouse HTTP URL", (obs_hints.get("clickhouse") or {}).get("url_hint", "")) if "clickhouse" in selected_obs else ""
            am_url = ask("    Alertmanager URL", (obs_hints.get("alertmanager") or {}).get("url_hint", "")) if "alertmanager" in selected_obs else ""
            dd_hint = "datadoghq.com"
            dd_site = ask("    Datadog site (e.g. datadoghq.com)", dd_hint) if "datadog" in selected_obs else ""
            ph_url = ask("    PostHog URL", (obs_hints.get("posthog") or {}).get("url_hint", "")) if "posthog" in selected_obs else ""
            zb_url = ask("    Zabbix URL", (obs_hints.get("zabbix") or {}).get("url_hint", "")) if "zabbix" in selected_obs else ""
            tr_url = ask("    Traces URL — Tempo / Jaeger", (obs_hints.get("traces") or {}).get("url_hint", "")) if "traces" in selected_obs else ""
            any_obs_url = any((p_url, g_url, l_url, os_url, s_url, ch_url, am_url, dd_site, ph_url, zb_url, tr_url))
            obs_setup = {
                "prometheus_url": p_url,
                "grafana_url": g_url,
                "grafana_token_env": g_tok,
                "loki_url": l_url,
                "opensearch_url": os_url,
                "sentry_url": s_url,
                "clickhouse_url": ch_url,
                "alertmanager_url": am_url,
                "datadog_site": dd_site,
                "posthog_url": ph_url,
                "zabbix_url": zb_url,
                "traces_url": tr_url,
                "skip_observability": not any_obs_url,
            }
        else:
            obs_setup = {"skip_observability": True}

    return {
        "install_scope": inst_scope,
        "language": lang_code,
        "template_pack": template_pack,
        "org_mode": org_mode,
        "lifecycle_scope": lifecycle,
        "pdlc_subscope": pdlc_subscope,
        "pdlc_depth": pdlc_depth,
        "pslc_autonomy": pslc_autonomy,
        "orr_enforcement": orr_enforcement,
        "pslc_runtime": {
            "mode": runtime_mode,
            "namespace": runtime_ns,
            "stack": runtime_stack,
            "compose_file": runtime_compose,
            "deploy_target": "local",
        } if runtime_mode else None,
        "observability_setup": obs_setup,
        "board_setup": board_setup,
        "init_product_context": init_product_ctx,
        "bridge_transport": "local_db",
        "stacks": stacks,
        "addons": addons,
        "ides": ides,
        "target_branch": target_branch,
        "testing_tiers": {
            "unit": {"enabled": True, "min_coverage": 80.0},
            "api_e2e": {
                "enabled": has_api_e2e,
                "path": api_e2e_path,
                "repo_mode": "auto",
                "command": api_e2e_cmd,
                "pr_command": "",
                "release_command": "",
            },
            "ui_e2e": {
                "enabled": has_ui_e2e,
                "path": ui_e2e_path,
                "repo_mode": "auto",
                "command": ui_e2e_cmd,
                "pr_command": "",
                "release_command": "",
            },
        },
    }

def install_ngpowers(
    target_dir: str,
    selected_envs=None,
    install_cli: bool = False,
    preset: Optional[str] = None,
    install_scope: Optional[str] = None,
    profile: Optional[Dict[str, Any]] = None,
    quiet: bool = False,
    onboard_pslc: bool = False,
    events_toggle: Optional[str] = None,
    board_toggle: Optional[str] = None,
    board_port: Optional[int] = None,
    board_launch: Optional[str] = None,
    board_driver: Optional[str] = None,
    board_mcp_app: Optional[str] = None,
    org_mode: Optional[str] = None,
    agent_roster: Optional[str] = None,
    include_admin_skills: Optional[bool] = None,
    mcp_mode: Optional[str] = None,
    language: Optional[str] = None,
    template_pack: Optional[str] = None,
    action_name: str = "install",
    as_json: bool = False,
) -> Dict[str, Any]:
    ngpowers_root = get_framework_root()
    target_dir = os.path.abspath(target_dir)

    existing_raw_tiers: Dict[str, Any] = {}
    existing_raw_cfg: Dict[str, Any] = {}
    raw_cfg_path = resolve_config_path(target_dir)
    if os.path.isfile(raw_cfg_path):
        try:
            with open(raw_cfg_path, "r", encoding="utf-8") as f:
                raw_cfg = yaml.safe_load(f) or {}
            if isinstance(raw_cfg, dict):
                existing_raw_cfg = dict(raw_cfg)
                raw_verify = raw_cfg.get("verify")
                if isinstance(raw_verify, dict) and isinstance(raw_verify.get("testing_tiers"), dict):
                    existing_raw_tiers = dict(raw_verify["testing_tiers"])
        except Exception:
            existing_raw_tiers = {}

    detected = detect_repo_profile(target_dir)
    if selected_envs and "all" in selected_envs:
        selected_envs = list(SUPPORTED_ENVS.keys())
    elif selected_envs:
        selected_envs = list(selected_envs)
    else:
        raw_prof = existing_raw_cfg.get("profile") if isinstance(existing_raw_cfg.get("profile"), dict) else {}
        existing_ides = [str(i).strip().lower() for i in (raw_prof.get("ides") or []) if str(i).strip()]
        selected_envs = (profile or {}).get("ides") or existing_ides or auto_discover_envs(target_dir)

    ngpowers_dir = os.path.join(target_dir, ".ngpowers")
    os.makedirs(ngpowers_dir, exist_ok=True)
    os.makedirs(os.path.join(ngpowers_dir, "workspaces"), exist_ok=True)
    os.makedirs(os.path.join(ngpowers_dir, "memory_bank"), exist_ok=True)
    os.makedirs(os.path.join(ngpowers_dir, "reports"), exist_ok=True)

    prev_manifest = _load_manifest(ngpowers_dir)
    prev_managed_skills = prev_manifest.get("managed_skills", [])
    prev_managed_agents = prev_manifest.get("managed_agents", [])

    resolved_profile = dict(load_profile(target_dir))
    if profile:
        resolved_profile.update(profile)
    if not resolved_profile.get("stacks") and detected["detected_stacks"]:
        resolved_profile["stacks"] = detected["detected_stacks"]
    resolved_profile["ides"] = list(selected_envs)
    if install_scope:
        resolved_profile["install_scope"] = install_scope
    if preset:
        resolved_profile = apply_preset(preset, resolved_profile)

    # Re-apply explicit overrides after apply_preset so --preset never clobbers explicit flags or profile values
    explicit_org = org_mode if org_mode is not None else (profile or {}).get("org_mode")
    if explicit_org is not None:
        resolved_profile["org_mode"] = str(explicit_org)
    explicit_roster = agent_roster if agent_roster is not None else (profile or {}).get("agent_roster")
    if explicit_roster is not None:
        resolved_profile["agent_roster"] = str(explicit_roster)
    explicit_admin = (
        include_admin_skills
        if include_admin_skills is not None
        else (profile or {}).get("include_admin_skills")
    )
    if explicit_admin is not None:
        resolved_profile["include_admin_skills"] = bool(explicit_admin)
    explicit_mcp_mode = mcp_mode if mcp_mode is not None else (profile or {}).get("mcp_mode")
    if explicit_mcp_mode is not None:
        resolved_profile["mcp_mode"] = str(explicit_mcp_mode).strip().lower()

    # Resolve language & template pack (precedence: explicit flag > wizard/profile > existing config > 'en')
    from ngpowers.core.template_packs import discover_template_packs, get_global_packs_dir, sync_templates_dir

    available_packs = discover_template_packs(project_root=target_dir, framework_root=ngpowers_root)
    explicit_lang = language if language is not None else (profile or {}).get("language")
    explicit_pack = template_pack if template_pack is not None else (profile or {}).get("template_pack")

    def _norm_lang(val: str) -> str:
        clean = str(val or "").strip().lower().replace("_", "-")
        if not clean:
            return "en"
        if clean == "en" or clean.startswith("en-"):
            return "en"
        if clean == "ru" or clean.startswith("ru-"):
            return "ru"
        return clean.split("-", 1)[0]

    existing_tpl_section = existing_raw_cfg.get("templates") if isinstance(existing_raw_cfg.get("templates"), dict) else {}
    existing_pack = str(existing_tpl_section.get("pack") or "").strip()
    existing_prof_section = existing_raw_cfg.get("profile") if isinstance(existing_raw_cfg.get("profile"), dict) else {}
    existing_lang = str(existing_prof_section.get("language") or "").strip()

    if explicit_pack is not None:
        eff_pack = str(explicit_pack).strip()
        if eff_pack not in available_packs:
            raise ValueError(
                f"Unknown template pack '{eff_pack}'. Available: {', '.join(sorted(available_packs.keys()))}"
            )
        if explicit_lang is not None:
            eff_lang = _norm_lang(explicit_lang)
        else:
            eff_lang = _norm_lang(available_packs[eff_pack].get("language") or existing_lang or "en")
    elif explicit_lang is not None:
        eff_lang = _norm_lang(explicit_lang)
        if eff_lang in available_packs:
            eff_pack = eff_lang
        elif existing_pack and existing_pack in available_packs:
            eff_pack = existing_pack
        else:
            eff_pack = "en"
    else:
        eff_lang = _norm_lang(existing_lang or resolved_profile.get("language") or "en")
        if existing_pack:
            if existing_pack not in available_packs:
                raise ValueError(
                    f"Unknown template pack '{existing_pack}' in config.yml. Available: {', '.join(sorted(available_packs.keys()))}"
                )
            eff_pack = existing_pack
        elif eff_lang in available_packs:
            eff_pack = eff_lang
        else:
            eff_pack = "en"

    resolved_profile["language"] = eff_lang
    resolved_profile.pop("template_pack", None)

    # Orthogonal ngpowers-events addon toggle (`--events on|off`)
    addons_list = [str(a).strip().lower() for a in (resolved_profile.get("addons") or []) if str(a).strip()]
    if events_toggle == "on":
        if "events" not in addons_list:
            addons_list.append("events")
    elif events_toggle == "off":
        addons_list = [a for a in addons_list if a != "events"]
    # Orthogonal ngpowers-board addon toggle (`--board on|off`; independent of events)
    if board_toggle == "on":
        if "board" not in addons_list:
            addons_list.append("board")
    elif board_toggle == "off":
        addons_list = [a for a in addons_list if a != "board"]
    resolved_profile["addons"] = addons_list

    effective_scope = str(resolved_profile.get("install_scope", "project")).lower()
    enabled_skills = resolve_skill_dependencies(
        resolve_enabled_skills(resolved_profile, ngpowers_root),
        ngpowers_root,
    )
    mcp_profile = resolve_mcp_profile(resolved_profile)
    mcp_mode = str(resolved_profile.get("mcp_mode", "off") or "off").strip().lower()
    if mcp_mode not in ("off", "resources", "bridge"):
        mcp_mode = "off"
    resolved_profile["mcp_mode"] = mcp_mode
    ng_agents = resolve_agent_roster(
        resolved_profile,
        selected_envs=selected_envs,
        framework_root=ngpowers_root,
    )

    def log(msg: str) -> None:
        if not quiet:
            print(msg)

    ephemeral_uvx = is_ephemeral_uvx_runtime(ngpowers_root)
    warnings_list: List[str] = []

    log(f"[NGPowers Installer] Framework Root : {ngpowers_root}")
    log(f"[NGPowers Installer] Target Project : {target_dir}")
    log(f"[NGPowers Installer] Profile        : scope={effective_scope}, lifecycle={resolved_profile.get('lifecycle_scope')}, depth={resolved_profile.get('pdlc_depth')}, lang={eff_lang}, pack={eff_pack}, skills={len(enabled_skills)}")
    log(f"[NGPowers Installer] Target IDEs    : {', '.join(selected_envs)}")
    if ephemeral_uvx:
        uvx_warn = (
            "Ephemeral 'uvx' cache detected. Copying skills, templates, and rules locally so "
            "'uv cache clean' will not break links. Recommended: run 'uv tool install ngpowers' "
            "for persistent CLI, Git hooks, and updates."
        )
        warnings_list.append(uvx_warn)
        log(f"[WARN] {uvx_warn}")

    if install_cli:
        if ensure_editable_cli(ngpowers_root):
            log("[OK] Editable CLI ('ngpowers' / 'ngp') registered in Python environment.")

    try:
        from ngpowers.core.state_db import StateDB
        StateDB(os.path.join(ngpowers_dir, "state.db")).close()
    except Exception as e:
        print(f"Warning initializing state.db: {e}")

    # Link (or copy under ephemeral uvx) shared subdirs, active template pack & selective skills inside .ngpowers/
    for sdir in SHARED_SUBDIRS:
        if sdir == "templates":
            sync_templates_dir(
                os.path.join(ngpowers_dir, "templates"),
                eff_pack,
                project_root=target_dir,
                framework_root=ngpowers_root,
                materialize_copies=ephemeral_uvx,
            )
            continue
        src_path = os.path.join(ngpowers_root, sdir)
        dst_path = os.path.join(ngpowers_dir, sdir)
        _sync_shared_subdir(src_path, dst_path, materialize_copies=ephemeral_uvx)
    cleanup_legacy_scripts_link(ngpowers_dir, ngpowers_root)

    mounted_skills = _sync_selective_skills(
        os.path.join(ngpowers_dir, "skills"),
        enabled_skills,
        prev_managed_skills,
        ngpowers_root,
        materialize_copies=ephemeral_uvx,
    )
    integrity_repairs: List[str] = []
    integrity_warnings: List[str] = []
    ngp_integrity = _verify_and_repair_env_integrity(
        ngpowers_dir,
        ngpowers_root,
        materialize_copies=ephemeral_uvx,
        check_templates=True,
        active_pack=eff_pack,
        project_root=target_dir,
    )
    integrity_repairs.extend(ngp_integrity["repaired"])
    integrity_warnings.extend(ngp_integrity["warnings"])
    for r_sk in ngp_integrity["repaired_skills"]:
        if r_sk not in mounted_skills:
            mounted_skills.append(r_sk)
    mounted_agents = _sync_managed_agents(
        os.path.join(ngpowers_dir, AGENTS_SUBDIR),
        ngpowers_root,
        prev_managed_agents,
        agent_files=ng_agents,
    )
    mounted_agents_set = set(mounted_agents)

    legacy_ng_workflows = os.path.join(ngpowers_dir, "workflows")
    if is_junction_or_symlink(legacy_ng_workflows):
        remove_single_link(legacy_ng_workflows)

    # Save .ngpowers/profile.yml & .ngpowers/config.yml cleanly
    save_profile(target_dir, resolved_profile, preset_name=preset)
    cfg_data = load_config(target_dir)
    proj_meta = cfg_data.setdefault("project", {})
    if proj_meta.get("name") in (None, "", "Unknown", "NGPowers Project"):
        proj_meta["name"] = os.path.basename(target_dir) or "NGPowers Project"
    stack_lang_map = {
        "go": "go",
        "rust": "rust",
        "csharp": "csharp",
        "frontend": "typescript",
        "python": "python",
        "sql": "sql",
    }
    detected_stacks = list(detected.get("detected_stacks") or [])
    if detected_stacks and proj_meta.get("primary_language", "go") == "go" and "go" not in detected_stacks:
        for st in detected_stacks:
            if st in stack_lang_map:
                proj_meta["primary_language"] = stack_lang_map[st]
                break

    prev_fw_cfg = str((cfg_data.get("paths") or {}).get("framework_root") or "").strip()
    if ephemeral_uvx:
        safe_fw_cfg = prev_fw_cfg if (prev_fw_cfg and not is_ephemeral_uvx_path(prev_fw_cfg)) else ""
        cfg_data["paths"] = {
            "framework_root": safe_fw_cfg,
            "project_root": target_dir.replace("\\", "/"),
            "install_mode": "ephemeral_uvx_copy",
        }
    else:
        cfg_data["paths"] = {
            "framework_root": ngpowers_root.replace("\\", "/"),
            "project_root": target_dir.replace("\\", "/"),
        }
    git_cfg = cfg_data.setdefault("git", {})
    explicit_branch = (profile or {}).get("target_branch")
    if explicit_branch:
        git_cfg["target_branch"] = explicit_branch
    elif git_cfg.get("target_branch") in (None, "", "main") and detected.get("default_branch"):
        git_cfg["target_branch"] = detected["default_branch"]

    # Record per-component target_branch if multiple child repositories exist
    repo_branches = detected.get("repo_branches") or {}
    comps_cfg = cfg_data.setdefault("components", {})
    if isinstance(comps_cfg, dict):
        for comp_name, comp_meta in comps_cfg.items():
            if isinstance(comp_meta, dict):
                raw_c_path = str(comp_meta.get("path", ".")).strip()
                c_path = os.path.normpath(raw_c_path).replace("\\", "/").strip("/") or "."
                if c_path in repo_branches and not comp_meta.get("target_branch"):
                    comp_meta["target_branch"] = repo_branches[c_path]

    # Populate verify.testing_tiers from wizard or non-destructive repo auto-detection
    verify_cfg = cfg_data.setdefault("verify", {})
    verify_cfg.setdefault("default_execution_tier", "pr_gate")
    explicit_tiers = (profile or {}).get("testing_tiers")
    if isinstance(explicit_tiers, dict):
        verify_cfg["testing_tiers"] = explicit_tiers
    else:
        det_test = detected.get("detected_testing") or {}
        det_paths = detected.get("detected_testing_paths") or {}
        tiers = verify_cfg.setdefault("testing_tiers", {})
        tiers.setdefault("unit", {"enabled": True, "min_coverage": 80.0})
        for tier_key in ("api_e2e", "ui_e2e"):
            raw_tier = existing_raw_tiers.get(tier_key)
            curr_tier = tiers.get(tier_key) if isinstance(tiers.get(tier_key), dict) else {}
            det_path = str(det_paths.get(tier_key, "") or "")
            if isinstance(raw_tier, dict):
                merged_tier = {
                    "enabled": bool(raw_tier["enabled"]) if "enabled" in raw_tier else bool(det_test.get(tier_key, False)),
                    "path": str(raw_tier["path"] or "") if "path" in raw_tier else (str(curr_tier.get("path", "") or "") or det_path),
                    "repo_mode": str(raw_tier.get("repo_mode", curr_tier.get("repo_mode", "auto")) or "auto"),
                    "command": str(raw_tier.get("command", curr_tier.get("command", "")) or ""),
                    "pr_command": str(raw_tier.get("pr_command", curr_tier.get("pr_command", "")) or ""),
                    "release_command": str(raw_tier.get("release_command", curr_tier.get("release_command", "")) or ""),
                }
                for extra_k, extra_v in raw_tier.items():
                    if extra_k not in merged_tier:
                        merged_tier[extra_k] = extra_v
                tiers[tier_key] = merged_tier
            else:
                tiers[tier_key] = {
                    "enabled": bool(det_test.get(tier_key, False)),
                    "path": str(curr_tier.get("path", "") or "") or det_path,
                    "repo_mode": str(curr_tier.get("repo_mode", "auto") or "auto"),
                    "command": str(curr_tier.get("command", "") or ""),
                    "pr_command": str(curr_tier.get("pr_command", "") or ""),
                    "release_command": str(curr_tier.get("release_command", "") or ""),
                }

    # Sync configurable PSLC ORR enforcement & runtime metadata non-destructively
    pslc_section = cfg_data.setdefault("pslc", {})
    explicit_orr = (profile or {}).get("orr_enforcement")
    if explicit_orr is not None:
        pslc_section["orr_enforcement"] = str(explicit_orr)

    lifecycle_eff = str(resolved_profile.get("lifecycle_scope", "pdlc")).lower()
    if lifecycle_eff in ("pslc", "e2e"):
        os.makedirs(os.path.join(ngpowers_dir, "services"), exist_ok=True)
        os.makedirs(os.path.join(ngpowers_dir, "runbooks", "custom"), exist_ok=True)
        os.makedirs(os.path.join(ngpowers_dir, "knowledge"), exist_ok=True)
        rt_section = pslc_section.setdefault("runtime", {})
        explicit_rt = (profile or {}).get("pslc_runtime")
        det_rt = detected.get("detected_runtime") or {}
        if isinstance(explicit_rt, dict) and explicit_rt.get("mode"):
            rt_section.update({k: v for k, v in explicit_rt.items() if v is not None})
        elif not rt_section.get("mode"):
            det_mode = str(det_rt.get("primary_mode", "local_only"))
            rt_section["mode"] = "release_artifact" if det_mode == "local_only" else det_mode
            if det_rt.get("namespace_hint") and not rt_section.get("namespace"):
                rt_section["namespace"] = det_rt["namespace_hint"]
            if det_rt.get("compose_file") and not rt_section.get("compose_file"):
                rt_section["compose_file"] = det_rt["compose_file"]
        orr_section = pslc_section.setdefault("orr", {})
        if str(resolved_profile.get("org_mode", "")).lower() == "solo" and orr_section.get("min_bus_factor") is None:
            orr_section["min_bus_factor"] = 1

    # Sync orthogonal events addon flag into config.yml non-destructively (never deletes state.db history)
    ev_section = cfg_data.setdefault("events", {})
    if events_toggle == "on":
        ev_section["enabled"] = True
        if str(ev_section.get("mode", "off")).lower() == "off":
            ev_section["mode"] = "daemon"
        ev_section.setdefault("shadow_mode", True)
    elif events_toggle == "off":
        ev_section["enabled"] = False

    # Sync orthogonal board addon settings into config.yml non-destructively (independent of events)
    board_wizard_setup = (profile or {}).get("board_setup")
    board_section = cfg_data.setdefault("board", {})
    if board_toggle == "on" or "board" in addons_list:
        board_section["enabled"] = True
    elif board_toggle == "off":
        board_section["enabled"] = False
        board_section["mcp_app"] = False

    if isinstance(board_wizard_setup, dict):
        if board_wizard_setup.get("port") is not None:
            board_section["port"] = int(board_wizard_setup["port"])
        if board_wizard_setup.get("launch_mode"):
            board_section["launch_mode"] = str(board_wizard_setup["launch_mode"])
        if board_wizard_setup.get("execution_driver"):
            board_section["execution_driver"] = str(board_wizard_setup["execution_driver"])
        if board_wizard_setup.get("mcp_app") is not None:
            board_section["mcp_app"] = bool(board_wizard_setup["mcp_app"])

    if board_port is not None:
        if not (1024 <= int(board_port) <= 65535):
            raise ValueError(f"Invalid --board-port '{board_port}'. Must be between 1024 and 65535.")
        board_section["port"] = int(board_port)
    if board_launch is not None:
        board_section["launch_mode"] = str(board_launch)
    if board_driver is not None:
        board_section["execution_driver"] = str(board_driver)

    eff_ides = [str(e).strip().lower() for e in (selected_envs or resolved_profile.get("ides") or [])]
    if board_mcp_app == "off":
        board_section["mcp_app"] = False
    elif board_mcp_app == "on":
        # Double-gate: allow mcp_app ONLY when BOTH board addon AND antigravity IDE are active
        board_section["mcp_app"] = ("board" in addons_list) and ("antigravity" in eff_ides)
    elif not ("board" in addons_list and "antigravity" in eff_ides):
        board_section["mcp_app"] = False

    # Remove transient wizard helper keys from saved profile
    obs_wizard_setup = (profile or {}).get("observability_setup")
    init_prod_ctx_wizard = bool((profile or {}).get("init_product_context", False))
    resolved_profile.pop("pslc_runtime", None)
    resolved_profile.pop("observability_setup", None)
    resolved_profile.pop("board_setup", None)
    resolved_profile.pop("init_product_context", None)
    cfg_data["profile"] = dict(resolved_profile)
    cfg_data.setdefault("templates", {})["pack"] = eff_pack

    config_yml = os.path.join(ngpowers_dir, "config.yml")
    from ngpowers.core.config import dump_project_config_yaml
    with open(config_yml, "w", encoding="utf-8") as f:
        f.write(dump_project_config_yaml(cfg_data))
    log("[OK] Created/updated .ngpowers/config.yml and .ngpowers/profile.yml")

    tiers_verification = _collect_testing_tiers_verification(
        target_dir,
        detected,
        existing_raw_tiers=existing_raw_tiers,
        user_confirmed=isinstance(explicit_tiers, dict),
    )
    for item in tiers_verification:
        t_name = item.get("tier")
        reason = item.get("reason")
        cands_str = ", ".join(
            f"{c.get('path')} ({'/'.join(c.get('frameworks') or ['detected'])}{' [embedded in frontend]' if c.get('embedded_in_frontend') else ''})"
            for c in (item.get("suggested_candidates") or [])
        )
        if reason == "framework_mismatch":
            log(f"[WARN] Testing tier '{t_name}' verification required: {item.get('warning')}")
            if cands_str:
                log(f"       Detected candidate(s): {cands_str}")
        elif reason == "unconfirmed_candidate":
            log(f"[ACTION REQUIRED] Testing tier '{t_name}' path is unset, but candidate(s) were detected: {cands_str}")
        elif reason == "auto_detected_unconfirmed":
            log(f"[VERIFY] Testing tier '{t_name}' was auto-populated as '{item.get('configured_path')}'. Please verify with user (candidate(s): {cands_str or item.get('configured_path')}).")

    if isinstance(obs_wizard_setup, dict) or init_prod_ctx_wizard:
        try:
            from ngpowers.sdlc.backlog_engine import setup_product_and_observability
            setup_product_and_observability(
                detect_only=False,
                prometheus_url=str((obs_wizard_setup or {}).get("prometheus_url", "")),
                grafana_url=str((obs_wizard_setup or {}).get("grafana_url", "")),
                grafana_token_env=str((obs_wizard_setup or {}).get("grafana_token_env", "GRAFANA_API_TOKEN")),
                loki_url=str((obs_wizard_setup or {}).get("loki_url", "")),
                opensearch_url=str((obs_wizard_setup or {}).get("opensearch_url", "")),
                sentry_url=str((obs_wizard_setup or {}).get("sentry_url", "")),
                clickhouse_url=str((obs_wizard_setup or {}).get("clickhouse_url", "")),
                alertmanager_url=str((obs_wizard_setup or {}).get("alertmanager_url", "")),
                datadog_site=str((obs_wizard_setup or {}).get("datadog_site", "")),
                posthog_url=str((obs_wizard_setup or {}).get("posthog_url", "")),
                zabbix_url=str((obs_wizard_setup or {}).get("zabbix_url", "")),
                traces_url=str((obs_wizard_setup or {}).get("traces_url", "")),
                skip_observability=bool((obs_wizard_setup or {}).get("skip_observability", False)),
                project_root=target_dir,
            )
            log("[OK] Product Owner context & observability settings initialized.")
        except Exception as exc:
            print(f"Warning initializing product/observability setup: {exc}")

    entry_block = render_entry_doc_block(target_dir, cfg_data, resolved_profile)
    managed_docs: List[str] = []
    cursor_mdc_hash: Optional[str] = prev_manifest.get("cursor_mdc_template_sha256")

    if effective_scope == "global":
        ng_home = get_ngpowers_home()
        os.makedirs(ng_home, exist_ok=True)
        os.makedirs(get_global_packs_dir(), exist_ok=True)
        global_pack = (
            eff_pack
            if available_packs[eff_pack].get("scope") in ("builtin", "global")
            else ("ru" if eff_lang == "ru" else "en")
        )
        for sdir in SHARED_SUBDIRS:
            if sdir == "templates":
                sync_templates_dir(
                    os.path.join(ng_home, "templates"),
                    global_pack,
                    project_root=target_dir,
                    framework_root=ngpowers_root,
                    materialize_copies=ephemeral_uvx,
                )
                continue
            src_path = os.path.join(ngpowers_root, sdir)
            _sync_shared_subdir(src_path, os.path.join(ng_home, sdir), materialize_copies=ephemeral_uvx)
        cleanup_legacy_scripts_link(ng_home, ngpowers_root)
        _sync_selective_skills(
            os.path.join(ng_home, "skills"),
            enabled_skills,
            prev_managed_skills,
            ngpowers_root,
            materialize_copies=ephemeral_uvx,
        )
        _sync_managed_agents(
            os.path.join(ng_home, AGENTS_SUBDIR),
            ngpowers_root,
            prev_managed_agents,
            agent_files=ng_agents,
        )
        ng_home_integrity = _verify_and_repair_env_integrity(
            ng_home,
            ngpowers_root,
            materialize_copies=ephemeral_uvx,
            check_templates=True,
            active_pack=global_pack,
            project_root=target_dir,
        )
        integrity_repairs.extend(ng_home_integrity["repaired"])
        integrity_warnings.extend(ng_home_integrity["warnings"])
        agents_global_root = (
            os.path.join(os.path.dirname(ng_home), ".agents")
            if os.path.basename(ng_home).lower() == ".ngpowers"
            else os.path.join(ng_home, ".agents")
        )
        materialize_global_copies = ephemeral_uvx or ("antigravity" in selected_envs and sys.platform == "win32")
        _sync_selective_skills(
            os.path.join(agents_global_root, "skills"),
            enabled_skills,
            prev_managed_skills,
            ngpowers_root,
            materialize_copies=materialize_global_copies,
        )
        if "antigravity" in selected_envs:
            ag_global_integrity = _verify_and_repair_env_integrity(
                agents_global_root,
                ngpowers_root,
                materialize_copies=materialize_global_copies,
                check_templates=False,
            )
            integrity_repairs.extend(ag_global_integrity["repaired"])
            integrity_warnings.extend(ag_global_integrity["warnings"])
        if "antigravity" in selected_envs:
            ag_global_agents = resolve_agent_roster(
                resolved_profile,
                env_key="antigravity",
                selected_envs=selected_envs,
                framework_root=ngpowers_root,
            )
            synced_global_ag_agents = _sync_managed_agents(
                os.path.join(agents_global_root, AGENTS_SUBDIR),
                ngpowers_root,
                prev_managed_agents,
                agent_files=ag_global_agents,
                env_key="antigravity",
            )
            mounted_agents_set.update(synced_global_ag_agents)
        log(f"[OK] Global scope skills and role profiles mounted at {ng_home}")
    else:
        for env_key in selected_envs:
            if env_key not in SUPPORTED_ENVS or env_key == "vscode":
                continue
            info = SUPPORTED_ENVS[env_key]
            env_dir = os.path.join(target_dir, info["dir"])
            os.makedirs(env_dir, exist_ok=True)

            for sdir in SHARED_SUBDIRS:
                if sdir == "templates":
                    sync_templates_dir(
                        os.path.join(env_dir, "templates"),
                        eff_pack,
                        project_root=target_dir,
                        framework_root=ngpowers_root,
                        materialize_copies=ephemeral_uvx,
                    )
                    continue
                if env_key == "cursor" and sdir == "rules":
                    cursor_mdc_hash = _sync_cursor_rules(
                        env_dir,
                        ngpowers_root,
                        ensure_ngpowers_link=True,
                        prev_template_sha256=cursor_mdc_hash,
                        materialize_copies=ephemeral_uvx,
                    )
                    continue
                if env_key == "antigravity" and sdir == "rules":
                    _sync_antigravity_rules(
                        env_dir,
                        ngpowers_root,
                        include_cursor_mdc=("cursor" in selected_envs),
                        materialize_copies=ephemeral_uvx,
                    )
                    continue
                src_path = os.path.join(ngpowers_root, sdir)
                _sync_shared_subdir(src_path, os.path.join(env_dir, sdir), materialize_copies=ephemeral_uvx)

            materialize_copies = ephemeral_uvx or (env_key == "antigravity" and sys.platform == "win32")
            _sync_selective_skills(
                os.path.join(env_dir, "skills"),
                enabled_skills,
                prev_managed_skills,
                ngpowers_root,
                materialize_copies=materialize_copies,
            )
            env_integrity = _verify_and_repair_env_integrity(
                env_dir,
                ngpowers_root,
                materialize_copies=materialize_copies,
                check_templates=True,
                active_pack=eff_pack,
                project_root=target_dir,
            )
            integrity_repairs.extend(env_integrity["repaired"])
            integrity_warnings.extend(env_integrity["warnings"])
            for r_sk in env_integrity["repaired_skills"]:
                if r_sk not in mounted_skills:
                    mounted_skills.append(r_sk)

            if env_key in NATIVE_AGENT_ENVS:
                env_agents = resolve_agent_roster(
                    resolved_profile,
                    env_key=env_key,
                    selected_envs=selected_envs,
                    framework_root=ngpowers_root,
                )
                synced_env_agents = _sync_managed_agents(
                    os.path.join(env_dir, AGENTS_SUBDIR),
                    ngpowers_root,
                    prev_managed_agents,
                    agent_files=env_agents,
                    env_key=env_key,
                )
                mounted_agents_set.update(synced_env_agents)

            legacy_env_workflows = os.path.join(env_dir, "workflows")
            if is_junction_or_symlink(legacy_env_workflows):
                remove_single_link(legacy_env_workflows)
            cleanup_legacy_scripts_link(env_dir, ngpowers_root)

            if env_key == "antigravity":
                _sync_antigravity_discovery(
                    env_dir,
                    target_dir,
                    ngpowers_root,
                    mounted_skills,
                    mcp_profile,
                    mcp_mode=mcp_mode,
                    ephemeral_uvx=ephemeral_uvx,
                )
            elif env_key == "claude":
                _sync_claude_hooks(env_dir, target_dir, ngpowers_root)
            elif env_key == "cursor":
                _sync_cursor_hooks(env_dir, target_dir, ngpowers_root)

            mode_label = (
                "Materialized Asset Copies (uvx-safe)"
                if ephemeral_uvx
                else (
                    "Materialized Skill Copies + Role Profiles + MCP Plugin"
                    if materialize_copies
                    else (
                        "Selective Skill Junctions + Role Profiles + MCP Plugin"
                        if env_key == "antigravity"
                        else (
                            "Selective Skill Junctions + Role Profiles"
                            if env_key in NATIVE_AGENT_ENVS
                            else "Selective Skill Junctions"
                        )
                    )
                )
            )
            log(f"[OK] Environment '{info['label']}' configured at {info['dir']} ({mode_label})")

    # Write managed entry-point routing blocks for selected doc-bearing IDEs
    for env_key in selected_envs:
        info = SUPPORTED_ENVS.get(env_key)
        if not info:
            continue
        doc_rel = info.get("doc", "")
        if not doc_rel or doc_rel.endswith(".json"):
            continue
        if env_key == "cursor" and effective_scope == "global":
            cursor_mdc_hash = _sync_cursor_rules(
                os.path.join(target_dir, info["dir"]),
                ngpowers_root,
                ensure_ngpowers_link=False,
                prev_template_sha256=cursor_mdc_hash,
                materialize_copies=ephemeral_uvx,
            )
        doc_abs = os.path.join(target_dir, doc_rel)
        upsert_entry_doc(doc_abs, entry_block)
        managed_docs.append(doc_rel)

    # Auto-clean deselected IDE environment links, entry docs, and empty directories on reconfigure/update
    prev_envs = set(prev_manifest.get("managed_envs", []))
    envs_to_clean = (
        prev_envs
        if effective_scope == "global" and prev_manifest.get("install_scope") == "project"
        else prev_envs - set(selected_envs)
    )
    for old_env in envs_to_clean:
        if old_env in SUPPORTED_ENVS and old_env != "vscode":
            old_info = SUPPORTED_ENVS[old_env]
            old_env_dir = os.path.join(target_dir, old_info["dir"])
            old_doc_rel = old_info.get("doc", "")
            if old_env == "cursor":
                _cleanup_cursor_rules(old_env_dir, ngpowers_root, prev_manifest.get("cursor_mdc_template_sha256"))
            elif old_doc_rel and not old_doc_rel.endswith(".json") and old_doc_rel not in managed_docs:
                old_doc_abs = os.path.join(target_dir, old_doc_rel)
                strip_entry_doc(old_doc_abs)
                _remove_dir_if_empty(os.path.dirname(old_doc_abs))
            if os.path.exists(old_env_dir):
                for sdir in SUBDIRS_TO_LINK:
                    if old_env == "cursor" and sdir == "rules":
                        continue
                    remove_ngpowers_links(
                        os.path.join(old_env_dir, sdir),
                        os.path.join(ngpowers_root, sdir),
                        managed_names=set(prev_managed_skills) if sdir == "skills" else None,
                    )
                cleanup_legacy_scripts_link(old_env_dir, ngpowers_root)
                if old_env == "antigravity":
                    _clean_antigravity_discovery(old_env_dir, ngpowers_root)
                elif old_env == "claude":
                    _clean_claude_hooks(old_env_dir)
                elif old_env == "cursor":
                    _clean_cursor_hooks(old_env_dir)
                _remove_managed_agents(os.path.join(old_env_dir, AGENTS_SUBDIR), set(prev_managed_agents))
                _remove_dir_if_empty(os.path.join(old_env_dir, "rules"))
                _remove_dir_if_empty(os.path.join(old_env_dir, "skills"))
                _remove_dir_if_empty(old_env_dir)

    mounted_agents = sorted(mounted_agents_set)
    manifest_payload = {
        "install_scope": effective_scope,
        "asset_mode": "copy" if ephemeral_uvx else "link",
        "ephemeral_uvx": ephemeral_uvx,
        "managed_envs": list(selected_envs),
        "managed_skills": mounted_skills,
        "managed_agents": mounted_agents,
        "managed_docs": managed_docs,
        "mcp_profile": mcp_profile,
        "mcp_mode": mcp_mode,
        "language": eff_lang,
        "template_pack": eff_pack,
    }
    if cursor_mdc_hash:
        manifest_payload["cursor_mdc_template_sha256"] = cursor_mdc_hash
    _save_manifest(ngpowers_dir, manifest_payload)

    # Setup Git pre-commit hooks
    try:
        from ngpowers.cli.hooks import install_git_hook
        install_git_hook(target_dir)
        log("[OK] Git pre-commit quality gate hook installed.")
    except Exception as e:
        print(f"Warning setting up git hooks: {e}")

    # Keep NGPowers internal state/junctions ignored in git repos cleanly
    _sync_managed_gitignore(target_dir, selected_envs)

    # Generate or clean profile-scoped .vscode/mcp.json (supporting both mcpServers & VS Code servers) without overwriting user servers
    mcp_json_path = os.path.join(target_dir, ".vscode", "mcp.json")
    mcp_config: Dict[str, Any] = {}
    if os.path.isfile(mcp_json_path):
        try:
            with open(mcp_json_path, "r", encoding="utf-8") as f:
                loaded_mcp = json.load(f)
            if isinstance(loaded_mcp, dict):
                mcp_config = loaded_mcp
        except (OSError, json.JSONDecodeError):
            mcp_config = {}
    if mcp_mode == "off":
        changed_mcp = False
        for sec_key in ("mcpServers", "servers"):
            sec = mcp_config.get(sec_key)
            if isinstance(sec, dict) and "ngpowers-triage" in sec:
                sec.pop("ngpowers-triage", None)
                if not sec:
                    mcp_config.pop(sec_key, None)
                changed_mcp = True
        if os.path.isfile(mcp_json_path) and changed_mcp:
            if mcp_config:
                with open(mcp_json_path, "w", encoding="utf-8") as f:
                    json.dump(mcp_config, f, indent=2)
            else:
                try:
                    os.unlink(mcp_json_path)
                    _remove_dir_if_empty(os.path.dirname(mcp_json_path))
                except OSError:
                    pass
        log("[OK] MCP disabled (mcp_mode=off, CLI-first mode).")
    else:
        os.makedirs(os.path.dirname(mcp_json_path), exist_ok=True)
        if not isinstance(mcp_config.get("mcpServers"), dict):
            mcp_config["mcpServers"] = {}
        if not isinstance(mcp_config.get("servers"), dict):
            mcp_config["servers"] = {}
        mcp_config["mcpServers"]["ngpowers-triage"] = _mcp_server_entry(
            ngpowers_root,
            target_dir,
            include_stdio_type=False,
            mcp_mode=mcp_mode,
            ephemeral_uvx=ephemeral_uvx,
            ide_key="vscode",
        )
        mcp_config["servers"]["ngpowers-triage"] = _mcp_server_entry(
            ngpowers_root,
            target_dir,
            include_stdio_type=True,
            mcp_mode=mcp_mode,
            ephemeral_uvx=ephemeral_uvx,
            ide_key="vscode",
        )
        with open(mcp_json_path, "w", encoding="utf-8") as f:
            json.dump(mcp_config, f, indent=2)
        log(f"[OK] MCP 2.0 config generated at .vscode/mcp.json (--mode {mcp_mode})")

    pslc_onboard_res = None
    if lifecycle_eff in ("pslc", "e2e"):
        try:
            from ngpowers.ops.pslc_onboard import check_pslc_completeness, run_pslc_onboard
            if onboard_pslc:
                pslc_onboard_res = run_pslc_onboard(project_root=target_dir, apply=True)
                log(f"[OK] AI-PSLC operational onboarding applied (runtime={pslc_onboard_res.get('runtime', {}).get('mode')}).")
            else:
                doc_check = check_pslc_completeness(project_root=target_dir)
                if not doc_check.get("healthy", True):
                    log(
                        f"[TIP] AI-PSLC detected {doc_check.get('gaps_count', 0)} onboarding gap(s). "
                        "Run 'ngpowers pslc onboard --apply' (or /ngpowers-bootstrap) to populate connectors, custom runbooks & Knowledge Mesh."
                    )
        except Exception:
            pass

    split_integrity = _repair_split_workspace_roots(
        target_dir, ngpowers_root, force_copy=ephemeral_uvx, active_pack=eff_pack
    )
    for sib_res in split_integrity.get("checked_roots", []):
        for rep_item in sib_res.get("repaired", []):
            log(f"[OK] Repaired split-workspace link in {sib_res['root']}: {rep_item}")
        for warn_item in sib_res.get("warnings", []):
            log(f"[WARN] Split-workspace drift in {sib_res['root']}: {warn_item}")

    out_res = {
        "status": "success",
        "framework_root": ngpowers_root,
        "target_dir": target_dir,
        "install_scope": effective_scope,
        "asset_mode": "copy" if ephemeral_uvx else "link",
        "ephemeral_uvx": ephemeral_uvx,
        "mcp_profile": mcp_profile,
        "mcp_mode": mcp_mode,
        "language": eff_lang,
        "template_pack": eff_pack,
        "enabled_skills": mounted_skills,
        "installed_agents": mounted_agents,
        "installed_envs": selected_envs,
        "integrity_repairs": integrity_repairs,
        "integrity_warnings": integrity_warnings,
        "split_workspace_integrity": split_integrity,
    }
    if warnings_list:
        out_res["warnings"] = warnings_list
    if pslc_onboard_res is not None:
        out_res["pslc_onboard"] = pslc_onboard_res
    if tiers_verification:
        out_res["testing_tiers_verification"] = tiers_verification
    if action_name == "init":
        try:
            from ngpowers.core.telemetry_remote import maybe_print_first_run_telemetry_notice
            maybe_print_first_run_telemetry_notice(
                project_root=target_dir,
                lang=eff_lang,
                quiet=quiet,
                as_json=as_json,
            )
        except Exception:
            pass
    return out_res

def _collect_testing_tiers_verification(
    target_dir: str,
    detected: Dict[str, Any],
    existing_raw_tiers: Optional[Dict[str, Any]] = None,
    user_confirmed: bool = False,
) -> List[Dict[str, Any]]:
    """Identify E2E testing tiers needing user confirmation (mismatch, unset with candidates, or auto-filled)."""
    tiers_info = resolve_testing_tiers(target_dir)
    candidates_map = detected.get("detected_testing_candidates") or {}
    det_paths = detected.get("detected_testing_paths") or {}
    raw_tiers = existing_raw_tiers or {}
    items: List[Dict[str, Any]] = []

    for tier_key in ("api_e2e", "ui_e2e"):
        t_info = tiers_info.get(tier_key) or {}
        suggested = [dict(c) for c in (candidates_map.get(tier_key) or [])]
        det_fallback = str(det_paths.get(tier_key) or "").strip()
        if det_fallback and not any(c.get("path") == det_fallback for c in suggested):
            suggested.append({
                "path": det_fallback,
                "frameworks": [],
                "embedded_in_frontend": False,
                "component": None,
            })

        raw_entry = raw_tiers.get(tier_key) if isinstance(raw_tiers.get(tier_key), dict) else {}
        had_explicit_path = bool(str(raw_entry.get("path") or "").strip()) if raw_entry else False
        raw_path = str(t_info.get("raw_path") or "").strip()

        if t_info.get("enabled") and t_info.get("framework_status") == "mismatch":
            items.append({
                "tier": tier_key,
                "reason": "framework_mismatch",
                "configured_path": raw_path,
                "warning": t_info.get("framework_warning") or "",
                "unit_frameworks": list(t_info.get("unit_frameworks") or []),
                "suggested_candidates": suggested,
            })
        elif not raw_path and suggested:
            items.append({
                "tier": tier_key,
                "reason": "unconfirmed_candidate",
                "configured_path": "",
                "enabled": bool(t_info.get("enabled")),
                "suggested_candidates": suggested,
            })
        elif not user_confirmed and not had_explicit_path and raw_path and t_info.get("enabled"):
            items.append({
                "tier": tier_key,
                "reason": "auto_detected_unconfirmed",
                "configured_path": raw_path,
                "enabled": True,
                "suggested_candidates": suggested,
            })

    return items

def _prompt_verify_testing_tiers_on_update(target_dir: str, verification_items: List[Dict[str, Any]]) -> bool:
    """Interactively confirm or update unverified/mismatched testing_tiers entries during `ngpowers update`."""
    if not verification_items:
        return False
    cfg_path = resolve_config_path(target_dir)
    if not os.path.isfile(cfg_path):
        return False
    try:
        with open(cfg_path, "r", encoding="utf-8") as f:
            cfg_data = yaml.safe_load(f) or {}
    except Exception:
        return False
    if not isinstance(cfg_data, dict):
        return False

    verify_cfg = cfg_data.setdefault("verify", {})
    tiers_cfg = verify_cfg.setdefault("testing_tiers", {})
    changed = False

    print("\n[Testing Tiers Verification] Detected E2E contour settings requiring confirmation:")
    for item in verification_items:
        tier_key = item["tier"]
        reason = item["reason"]
        cands = item.get("suggested_candidates") or []
        best_cand = cands[0].get("path") if cands else ""
        if reason == "framework_mismatch":
            print(f"  - {tier_key}: {item.get('warning')}")
        elif reason == "unconfirmed_candidate":
            print(f"  - {tier_key}: path is empty, auto-detected candidate(s):")
        else:
            print(f"  - {tier_key}: auto-detected path '{item.get('configured_path')}':")
        for idx, cand in enumerate(cands, 1):
            emb = " [embedded in frontend]" if cand.get("embedded_in_frontend") else ""
            fws = ", ".join(cand.get("frameworks") or []) or "heuristic"
            print(f"      {idx}. {cand.get('path')} ({fws}){emb}")

        curr_entry = tiers_cfg.get(tier_key) if isinstance(tiers_cfg.get(tier_key), dict) else {}
        default_ans = "y" if best_cand else "n"
        try:
            ans = input(f"  Configure/confirm '{tier_key}' now? (y/n) [{default_ans}]: ").strip().lower() or default_ans
        except EOFError:
            break
        if ans.startswith("y"):
            default_p = best_cand or str(curr_entry.get("path") or "")
            try:
                new_path = input(f"    Path for {tier_key} [{default_p}]: ").strip() or default_p
            except EOFError:
                break
            curr_entry["enabled"] = True
            curr_entry["path"] = new_path
            curr_entry.setdefault("repo_mode", "auto")
            curr_entry.setdefault("command", "")
            curr_entry.setdefault("pr_command", "")
            curr_entry.setdefault("release_command", "")
            tiers_cfg[tier_key] = curr_entry
            changed = True

    if changed:
        from ngpowers.core.config import dump_project_config_yaml
        with open(cfg_path, "w", encoding="utf-8") as f:
            f.write(dump_project_config_yaml(cfg_data))
        print("[OK] Updated verify.testing_tiers in .ngpowers/config.yml")
    return changed

def update_ngpowers(
    target_dir: str,
    selected_envs=None,
    install_cli: bool = False,
    preset: Optional[str] = None,
    install_scope: Optional[str] = None,
    quiet: bool = False,
    org_mode: Optional[str] = None,
    agent_roster: Optional[str] = None,
    include_admin_skills: Optional[bool] = None,
    mcp_mode: Optional[str] = None,
    language: Optional[str] = None,
    template_pack: Optional[str] = None,
    interactive: bool = False,
) -> Dict[str, Any]:
    if not quiet:
        print(f"[NGPowers Installer] Updating NGPowers framework at: {target_dir}")
    res = install_ngpowers(
        target_dir,
        selected_envs=selected_envs,
        install_cli=install_cli,
        preset=preset,
        install_scope=install_scope,
        quiet=quiet,
        org_mode=org_mode,
        agent_roster=agent_roster,
        include_admin_skills=include_admin_skills,
        mcp_mode=mcp_mode,
        language=language,
        template_pack=template_pack,
    )
    if interactive and not quiet and res.get("testing_tiers_verification"):
        if _prompt_verify_testing_tiers_on_update(target_dir, res["testing_tiers_verification"]):
            detected_after = detect_repo_profile(target_dir)
            raw_after = load_config(target_dir).get("verify", {}).get("testing_tiers", {})
            res["testing_tiers_verification"] = _collect_testing_tiers_verification(
                target_dir,
                detected_after,
                existing_raw_tiers=raw_after,
                user_confirmed=True,
            )
    if not quiet:
        print("[OK] NGPowers framework updated successfully (Stale skills auto-cleaned, user config preserved).")
    return res

def uninstall_ngpowers(target_dir: str) -> Dict[str, Any]:
    ngpowers_root = get_framework_root()
    target_dir = os.path.abspath(target_dir)
    print(f"[NGPowers Installer] Uninstalling NGPowers from: {target_dir}")

    ngpowers_dir = os.path.join(target_dir, ".ngpowers")
    manifest = _load_manifest(ngpowers_dir)
    managed_skills = set(manifest.get("managed_skills", []))
    managed_agents = set(manifest.get("managed_agents", []))

    if os.path.exists(ngpowers_dir):
        for sdir in SUBDIRS_TO_LINK:
            remove_ngpowers_links(
                os.path.join(ngpowers_dir, sdir),
                os.path.join(ngpowers_root, sdir),
                managed_names=managed_skills if sdir == "skills" else None,
            )
        cleanup_legacy_scripts_link(ngpowers_dir, ngpowers_root)
        _remove_managed_agents(os.path.join(ngpowers_dir, AGENTS_SUBDIR), managed_agents)

    for env_key, info in SUPPORTED_ENVS.items():
        env_dir = os.path.join(target_dir, info["dir"])
        if os.path.exists(env_dir):
            for sdir in SUBDIRS_TO_LINK:
                if env_key == "cursor" and sdir == "rules":
                    continue
                remove_ngpowers_links(
                    os.path.join(env_dir, sdir),
                    os.path.join(ngpowers_root, sdir),
                    managed_names=managed_skills if sdir == "skills" else None,
                )
            cleanup_legacy_scripts_link(env_dir, ngpowers_root)
            if env_key == "cursor":
                _cleanup_cursor_rules(env_dir, ngpowers_root, manifest.get("cursor_mdc_template_sha256"))
                _clean_cursor_hooks(env_dir)
            elif env_key == "claude":
                _clean_claude_hooks(env_dir)
            _remove_managed_agents(os.path.join(env_dir, AGENTS_SUBDIR), managed_agents)
            if env_key == "antigravity" and (
                manifest.get("install_scope", "project") != "global"
                or os.path.exists(os.path.join(env_dir, "plugins", "ngpowers-mcp"))
            ):
                _clean_antigravity_discovery(env_dir, ngpowers_root)
            _remove_dir_if_empty(os.path.join(env_dir, "skills"))
            if env_key != "vscode":
                _remove_dir_if_empty(os.path.join(env_dir, "rules"))
                _remove_dir_if_empty(env_dir)
            print(f"[OK] Cleaned NGPowers links from {info['dir']}")

    mcp_json_path = os.path.join(target_dir, ".vscode", "mcp.json")
    if os.path.isfile(mcp_json_path):
        try:
            with open(mcp_json_path, "r", encoding="utf-8") as f:
                mcp_cfg = json.load(f)
            if isinstance(mcp_cfg, dict):
                if isinstance(mcp_cfg.get("mcpServers"), dict):
                    mcp_cfg["mcpServers"].pop("ngpowers-triage", None)
                    if not mcp_cfg["mcpServers"]:
                        mcp_cfg.pop("mcpServers", None)
                if isinstance(mcp_cfg.get("servers"), dict):
                    mcp_cfg["servers"].pop("ngpowers-triage", None)
                    if not mcp_cfg["servers"]:
                        mcp_cfg.pop("servers", None)
                if mcp_cfg:
                    with open(mcp_json_path, "w", encoding="utf-8") as f:
                        json.dump(mcp_cfg, f, indent=2)
                else:
                    os.unlink(mcp_json_path)
                    _remove_dir_if_empty(os.path.join(target_dir, ".vscode"))
        except (OSError, json.JSONDecodeError):
            pass

    _strip_managed_gitignore(target_dir)

    for doc_rel in manifest.get("managed_docs", []):
        doc_abs = os.path.join(target_dir, doc_rel)
        strip_entry_doc(doc_abs)
        _remove_dir_if_empty(os.path.dirname(doc_abs))

    _remove_dir_if_empty(os.path.join(ngpowers_dir, "skills"))

    for hook_name in ("pre-commit", "post-merge", "post-checkout"):
        hook_path = os.path.join(target_dir, ".git", "hooks", hook_name)
        if os.path.exists(hook_path):
            try:
                os.unlink(hook_path)
                print(f"[OK] Removed NGPowers Git {hook_name} hook.")
            except OSError:
                pass

    manifest_file = os.path.join(ngpowers_dir, ".installed_manifest.json")
    if os.path.isfile(manifest_file):
        try:
            os.unlink(manifest_file)
        except OSError:
            pass

    print("[OK] NGPowers completely uninstalled (Source code, state.db & user skills untouched).")
    return {"status": "success"}

def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Adaptive Multi-IDE Lifecycle Manager.")
    parser.add_argument("action", choices=["install", "init", "reconfigure", "update", "uninstall"], default="install", nargs="?")
    parser.add_argument("--dir", "--target", dest="dir", default=".", help="Target project directory")
    parser.add_argument("--env", "--agent", dest="env", nargs="*", choices=list(SUPPORTED_ENVS.keys()) + ["all"], help="Target IDE environments")
    parser.add_argument("--preset", default=None, choices=sorted(PRESETS.keys()), help="Quick modular preset")
    parser.add_argument("--scope", choices=["project", "global"], default=None, help="Install scope: project or global")
    parser.add_argument("--interactive", action="store_true", help="Launch 7-step interactive setup wizard")
    parser.add_argument("--non-interactive", action="store_true", help="Disable prompts for CI/automation")
    parser.add_argument("--quiet", action="store_true", help="Minimal installer output")
    parser.add_argument("--check-update", action="store_true", help="Check remote version manifest via mirror failover during update")
    parser.add_argument("--init", action="store_true", help="Alias for action=init")
    parser.add_argument("--reconfigure", action="store_true", help="Alias for action=reconfigure")
    parser.add_argument("--update", action="store_true", help="Alias for action=update")
    parser.add_argument("--uninstall", action="store_true", help="Alias for action=uninstall")
    parser.add_argument("--cli", action="store_true", default=True, help="Register editable CLI (default: True)")
    parser.add_argument("--no-cli", dest="cli", action="store_false", help="Skip pip editable CLI registration")
    parser.add_argument("--onboard-pslc", action="store_true", help="Automatically run AI-PSLC operational onboarding for pslc/e2e profiles")
    parser.add_argument("--events", choices=["on", "off"], default=None, help="Enable or disable the orthogonal ngpowers-events addon")
    parser.add_argument("--board", choices=["on", "off"], default=None, help="Enable or disable the orthogonal ngpowers-board Kanban addon")
    parser.add_argument("--board-port", type=int, default=None, help="Default loopback port for the local Kanban board (default: 27420)")
    parser.add_argument("--board-launch", choices=["on_demand", "auto_on_ide"], default=None, help="Board launch mode (on_demand | auto_on_ide)")
    parser.add_argument("--board-driver", choices=["auto", "antigravity", "cli_runner", "builtin_llm", "ide_pickup"], default=None, help="Execution driver for board commands")
    parser.add_argument("--board-mcp-app", choices=["on", "off"], default=None, help="Enable opt-in Antigravity MCP App board panel (requires --board on and antigravity IDE)")
    parser.add_argument(
        "--org-mode",
        choices=["solo", "small_team", "platform_enabling"],
        default=None,
        help="Explicitly override profile org_mode (preserved across --preset)",
    )
    parser.add_argument(
        "--agent-roster",
        choices=["lean", "full"],
        default=None,
        help="Explicitly override profile agent_roster mode",
    )
    parser.add_argument(
        "--include-admin-skills",
        dest="include_admin_skills",
        action="store_true",
        default=None,
        help="Include pack:admin framework skills",
    )
    parser.add_argument(
        "--no-include-admin-skills",
        dest="include_admin_skills",
        action="store_false",
        help="Exclude pack:admin framework skills",
    )
    parser.add_argument(
        "--mcp-mode",
        choices=["off", "resources", "bridge"],
        default=None,
        help="Explicitly override profile mcp_mode (off | resources | bridge)",
    )
    parser.add_argument(
        "--lang",
        default=None,
        help="Artifact & template language (default: en; built-in: en, ru; or custom locale code)",
    )
    parser.add_argument(
        "--template-pack", "--templates",
        dest="template_pack",
        default=None,
        help="Active template pack name (built-in en|ru or custom folder in .ngpowers/template-packs/ or ~/.ngpowers/template-packs/)",
    )
    parser.add_argument("--json", action="store_true", help="Output as JSON.")
    args = parser.parse_args()

    target_dir = os.path.abspath(args.dir)
    action = (
        "uninstall" if args.uninstall else
        "update" if args.update else
        "reconfigure" if args.reconfigure else
        "init" if args.init else
        args.action
    )

    has_explicit_override = any(
        v is not None
        for v in (
            args.org_mode,
            args.agent_roster,
            args.include_admin_skills,
            args.mcp_mode,
            args.lang,
            args.template_pack,
            args.board,
            args.board_port,
            args.board_launch,
            args.board_driver,
            args.board_mcp_app,
        )
    )
    wizard_profile = None
    use_wizard = (
        (args.interactive or (action in ("init", "reconfigure") and not has_explicit_override))
        and not args.non_interactive
        and not args.preset
        and not args.events
        and not args.board
        and sys.stdin.isatty()
    )
    if use_wizard:
        wizard_profile = run_interactive_wizard(target_dir)

    if action in ("install", "init", "reconfigure"):
        res = install_ngpowers(
            target_dir,
            selected_envs=args.env or (wizard_profile.get("ides") if wizard_profile else None),
            install_cli=args.cli,
            preset=args.preset,
            install_scope=args.scope or (wizard_profile.get("install_scope") if wizard_profile else None),
            profile=wizard_profile,
            quiet=args.quiet,
            onboard_pslc=args.onboard_pslc,
            events_toggle=args.events,
            board_toggle=args.board,
            board_port=args.board_port,
            board_launch=args.board_launch,
            board_driver=args.board_driver,
            board_mcp_app=args.board_mcp_app,
            org_mode=args.org_mode,
            agent_roster=args.agent_roster,
            include_admin_skills=args.include_admin_skills,
            mcp_mode=args.mcp_mode,
            language=args.lang,
            template_pack=args.template_pack,
            action_name=action,
            as_json=args.json,
        )
    elif action == "update":
        res = update_ngpowers(
            target_dir,
            selected_envs=args.env,
            install_cli=args.cli,
            preset=args.preset,
            install_scope=args.scope,
            quiet=args.quiet,
            org_mode=args.org_mode,
            agent_roster=args.agent_roster,
            include_admin_skills=args.include_admin_skills,
            mcp_mode=args.mcp_mode,
            language=args.lang,
            template_pack=args.template_pack,
            interactive=(sys.stdin.isatty() and not args.non_interactive and not args.quiet),
        )
        if args.check_update:
            try:
                from ngpowers.core.update_notifier import check_updates_now
                upd_res = check_updates_now(force=True, project_root=target_dir)
                res["update_check"] = upd_res
                if not args.quiet and not args.json and upd_res.get("update_available"):
                    print(
                        f"[NGPowers] New version available: {upd_res['current_version']} -> "
                        f"{upd_res['latest_version']} (mirror={upd_res.get('mirror') or '-'})"
                    )
            except Exception as exc:
                res["update_check"] = {"status": "error", "error": str(exc)}
    else:
        res = uninstall_ngpowers(target_dir)

    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))

if __name__ == "__main__":
    main()

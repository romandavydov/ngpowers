#!/usr/bin/env python3
"""NGPowers Adaptive Multi-IDE Lifecycle Manager (`init` / `reconfigure` / `install` / `update` / `uninstall`)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional
import yaml

from ngpowers.cli.installer_adapters import (
    ANTIGRAVITY_AGENT_TOOLS,
    ANTIGRAVITY_READONLY_AUDIT_TOOLS,
    ANTIGRAVITY_WRITE_TOOLS,
    _AGENT_FRONTMATTER_RE,
    _cleanup_cursor_rules,
    _cleanup_windsurf_rules,
    _discover_framework_agents,
    _group_component_rows,
    _is_framework_symlink_escape,
    _parse_agent_markdown,
    _read_clean_cursor_template,
    _remove_managed_agents,
    _render_agent_profile_for_env,
    _strip_marker_block,
    _sync_antigravity_rules,
    _sync_cursor_rules,
    _sync_managed_agents,
    _sync_windsurf_rules,
    render_entry_doc_block,
    strip_entry_doc,
    upsert_entry_doc,
)
from ngpowers.cli.installer_hooks import (
    _clean_antigravity_discovery,
    _clean_claude_hooks,
    _clean_cursor_hooks,
    _is_ngpowers_hook_entry,
    _mcp_server_entry,
    _read_framework_version,
    _remove_legacy_antigravity_root_manifest,
    _remove_managed_skills_json,
    _sync_antigravity_discovery,
    _sync_claude_hooks,
    _sync_cursor_hooks,
)
from ngpowers.cli.installer_integrity import (
    _collect_missing_skill_deps,
    _mount_single_skill,
    _repair_split_workspace_roots,
    _strip_managed_gitignore,
    _sync_managed_gitignore,
    _verify_and_repair_env_integrity,
)
from ngpowers.cli.installer_links import (
    AGENTS_SUBDIR,
    GITIGNORE_END,
    GITIGNORE_START,
    LEGACY_ENTRY_DOCS,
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
    _has_non_framework_entries,
    _is_managed_skill_copy,
    _load_manifest,
    _remove_dir_if_empty,
    _safe_replace_dir_with_junction,
    _save_manifest,
    _sync_selective_skills,
    _sync_shared_subdir,
    auto_discover_envs,
    cleanup_legacy_scripts_link,
    create_symlink,
    ensure_editable_cli,
    get_ngpowers_home,
    is_junction_or_symlink,
    remove_ngpowers_links,
    remove_single_link,
)
from ngpowers.cli.installer_scope import (
    VSCODE_MCP_ENVS,
    _cleanup_deselected_envs,
    _sync_entry_docs,
    _sync_global_scope,
    _sync_project_envs,
    _sync_vscode_mcp_json,
)
from ngpowers.cli.installer_tiers import (
    _collect_testing_tiers_verification,
    _prompt_verify_testing_tiers_on_update,
)
from ngpowers.cli.installer_uninstall import uninstall_ngpowers
from ngpowers.cli.installer_wizard import (
    _resolve_action,
    _should_run_wizard,
    run_interactive_wizard,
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
    get_framework_root,
    is_ephemeral_uvx_path,
    is_ephemeral_uvx_runtime,
    load_config,
    load_profile,
    resolve_config_path,
)


def _norm_lang(val: str) -> str:
    clean = str(val or "").strip().lower().replace("_", "-")
    if not clean or clean == "en" or clean.startswith("en-"):
        return "en"
    if clean == "ru" or clean.startswith("ru-"):
        return "ru"
    return clean.split("-", 1)[0]


def _resolve_lang_and_pack(
    target_dir: str,
    ngpowers_root: str,
    existing_raw_cfg: Dict[str, Any],
    resolved_profile: Dict[str, Any],
    profile: Optional[Dict[str, Any]],
    language: Optional[str],
    template_pack: Optional[str],
) -> tuple[str, str, Dict[str, Any]]:
    from ngpowers.core.template_packs import discover_template_packs

    available_packs = discover_template_packs(project_root=target_dir, framework_root=ngpowers_root)
    explicit_lang = language if language is not None else (profile or {}).get("language")
    explicit_pack = template_pack if template_pack is not None else (profile or {}).get("template_pack")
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
        eff_lang = _norm_lang(explicit_lang) if explicit_lang is not None else _norm_lang(
            available_packs[eff_pack].get("language") or existing_lang or "en"
        )
    elif explicit_lang is not None:
        eff_lang = _norm_lang(explicit_lang)
        eff_pack = eff_lang if eff_lang in available_packs else (
            existing_pack if existing_pack in available_packs else "en"
        )
    else:
        eff_lang = _norm_lang(existing_lang or resolved_profile.get("language") or "en")
        if existing_pack:
            if existing_pack not in available_packs:
                raise ValueError(
                    f"Unknown template pack '{existing_pack}' in config.yml. Available: {', '.join(sorted(available_packs.keys()))}"
                )
            eff_pack = existing_pack
        else:
            eff_pack = eff_lang if eff_lang in available_packs else "en"

    return eff_lang, eff_pack, available_packs


def _merge_config_metadata(
    cfg_data: Dict[str, Any],
    target_dir: str,
    ngpowers_root: str,
    detected: Dict[str, Any],
    existing_raw_tiers: Dict[str, Any],
    resolved_profile: Dict[str, Any],
    profile: Optional[Dict[str, Any]],
    ephemeral_uvx: bool,
    ngpowers_dir: str,
    eff_pack: str,
    selected_envs: List[str],
    addons_list: List[str],
    events_toggle: Optional[str],
    board_toggle: Optional[str],
    board_port: Optional[int],
    board_launch: Optional[str],
    board_driver: Optional[str],
    board_mcp_app: Optional[str],
) -> None:
    proj_meta = cfg_data.setdefault("project", {})
    if proj_meta.get("name") in (None, "", "Unknown", "NGPowers Project"):
        proj_meta["name"] = os.path.basename(target_dir) or "NGPowers Project"
    stack_lang_map = {"go": "go", "rust": "rust", "csharp": "csharp", "frontend": "typescript", "python": "python", "sql": "sql"}
    detected_stacks = list(detected.get("detected_stacks") or [])
    if detected_stacks and proj_meta.get("primary_language", "go") == "go" and "go" not in detected_stacks:
        for st in detected_stacks:
            if st in stack_lang_map:
                proj_meta["primary_language"] = stack_lang_map[st]
                break

    prev_fw_cfg = str((cfg_data.get("paths") or {}).get("framework_root") or "").strip()
    if ephemeral_uvx:
        safe_fw_cfg = prev_fw_cfg if (prev_fw_cfg and not is_ephemeral_uvx_path(prev_fw_cfg)) else ""
        cfg_data["paths"] = {"framework_root": safe_fw_cfg, "project_root": target_dir.replace("\\", "/"), "install_mode": "ephemeral_uvx_copy"}
    else:
        cfg_data["paths"] = {"framework_root": ngpowers_root.replace("\\", "/"), "project_root": target_dir.replace("\\", "/")}

    git_cfg = cfg_data.setdefault("git", {})
    explicit_branch = (profile or {}).get("target_branch")
    if explicit_branch:
        git_cfg["target_branch"] = explicit_branch
    elif git_cfg.get("target_branch") in (None, "", "main") and detected.get("default_branch"):
        git_cfg["target_branch"] = detected["default_branch"]

    repo_branches = detected.get("repo_branches") or {}
    comps_cfg = cfg_data.setdefault("components", {})
    if isinstance(comps_cfg, dict):
        for comp_meta in comps_cfg.values():
            if isinstance(comp_meta, dict):
                c_path = os.path.normpath(str(comp_meta.get("path", ".")).strip()).replace("\\", "/").strip("/") or "."
                if c_path in repo_branches and not comp_meta.get("target_branch"):
                    comp_meta["target_branch"] = repo_branches[c_path]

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
                    merged_tier.setdefault(extra_k, extra_v)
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

    pslc_section = cfg_data.setdefault("pslc", {})
    explicit_orr = (profile or {}).get("orr_enforcement")
    if explicit_orr is not None:
        pslc_section["orr_enforcement"] = str(explicit_orr)
    if str(resolved_profile.get("lifecycle_scope", "pdlc")).lower() in ("pslc", "e2e"):
        for sub in ("services", os.path.join("runbooks", "custom"), "knowledge"):
            os.makedirs(os.path.join(ngpowers_dir, sub), exist_ok=True)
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

    ev_section = cfg_data.setdefault("events", {})
    if events_toggle == "on":
        ev_section["enabled"] = True
        if str(ev_section.get("mode", "off")).lower() == "off":
            ev_section["mode"] = "daemon"
        ev_section.setdefault("shadow_mode", True)
    elif events_toggle == "off":
        ev_section["enabled"] = False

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
        board_section["mcp_app"] = ("board" in addons_list) and ("antigravity" in eff_ides)
    elif not ("board" in addons_list and "antigravity" in eff_ides):
        board_section["mcp_app"] = False

    for transient in ("pslc_runtime", "observability_setup", "board_setup", "init_product_context"):
        resolved_profile.pop(transient, None)
    cfg_data["profile"] = dict(resolved_profile)
    cfg_data.setdefault("templates", {})["pack"] = eff_pack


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
    from ngpowers.core.config import dump_project_config_yaml
    from ngpowers.core.template_packs import sync_templates_dir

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
    for sub in ("workspaces", "memory_bank", "reports"):
        os.makedirs(os.path.join(ngpowers_dir, sub), exist_ok=True)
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

    explicit_org = org_mode if org_mode is not None else (profile or {}).get("org_mode")
    if explicit_org is not None:
        resolved_profile["org_mode"] = str(explicit_org)
    explicit_roster = agent_roster if agent_roster is not None else (profile or {}).get("agent_roster")
    if explicit_roster is not None:
        resolved_profile["agent_roster"] = str(explicit_roster)
    explicit_admin = include_admin_skills if include_admin_skills is not None else (profile or {}).get("include_admin_skills")
    if explicit_admin is not None:
        resolved_profile["include_admin_skills"] = bool(explicit_admin)
    explicit_mcp_mode = mcp_mode if mcp_mode is not None else (profile or {}).get("mcp_mode")
    if explicit_mcp_mode is not None:
        resolved_profile["mcp_mode"] = str(explicit_mcp_mode).strip().lower()

    eff_lang, eff_pack, available_packs = _resolve_lang_and_pack(
        target_dir, ngpowers_root, existing_raw_cfg, resolved_profile, profile, language, template_pack
    )
    resolved_profile["language"] = eff_lang
    resolved_profile.pop("template_pack", None)

    addons_list = [str(a).strip().lower() for a in (resolved_profile.get("addons") or []) if str(a).strip()]
    for name, toggle in (("events", events_toggle), ("board", board_toggle)):
        if toggle == "on" and name not in addons_list:
            addons_list.append(name)
        elif toggle == "off":
            addons_list = [a for a in addons_list if a != name]
    resolved_profile["addons"] = addons_list

    effective_scope = str(resolved_profile.get("install_scope", "project")).lower()
    enabled_skills = resolve_skill_dependencies(resolve_enabled_skills(resolved_profile, ngpowers_root), ngpowers_root)
    mcp_profile = resolve_mcp_profile(resolved_profile)
    eff_mcp_mode = str(resolved_profile.get("mcp_mode", "off") or "off").strip().lower()
    if eff_mcp_mode not in ("off", "resources", "bridge"):
        eff_mcp_mode = "off"
    resolved_profile["mcp_mode"] = eff_mcp_mode
    ng_agents = resolve_agent_roster(resolved_profile, selected_envs=selected_envs, framework_root=ngpowers_root)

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

    if install_cli and ensure_editable_cli(ngpowers_root):
        log("[OK] Editable CLI ('ngpowers' / 'ngp') registered in Python environment.")

    try:
        from ngpowers.core.state_db import StateDB
        StateDB(os.path.join(ngpowers_dir, "state.db")).close()
    except Exception as exc:
        print(f"Warning initializing state.db: {exc}", file=sys.stderr)

    for sdir in SHARED_SUBDIRS:
        if sdir == "templates":
            sync_templates_dir(os.path.join(ngpowers_dir, "templates"), eff_pack, project_root=target_dir, framework_root=ngpowers_root, materialize_copies=ephemeral_uvx)
            continue
        _sync_shared_subdir(os.path.join(ngpowers_root, sdir), os.path.join(ngpowers_dir, sdir), materialize_copies=ephemeral_uvx)
    cleanup_legacy_scripts_link(ngpowers_dir, ngpowers_root)

    mounted_skills = _sync_selective_skills(os.path.join(ngpowers_dir, "skills"), enabled_skills, prev_managed_skills, ngpowers_root, materialize_copies=ephemeral_uvx)
    integrity_repairs: List[str] = []
    integrity_warnings: List[str] = []
    ngp_integrity = _verify_and_repair_env_integrity(ngpowers_dir, ngpowers_root, materialize_copies=ephemeral_uvx, check_templates=True, active_pack=eff_pack, project_root=target_dir)
    integrity_repairs.extend(ngp_integrity["repaired"])
    integrity_warnings.extend(ngp_integrity["warnings"])
    for r_sk in ngp_integrity["repaired_skills"]:
        if r_sk not in mounted_skills:
            mounted_skills.append(r_sk)
    mounted_agents_set = set(_sync_managed_agents(os.path.join(ngpowers_dir, AGENTS_SUBDIR), ngpowers_root, prev_managed_agents, agent_files=ng_agents))
    legacy_ng_workflows = os.path.join(ngpowers_dir, "workflows")
    if is_junction_or_symlink(legacy_ng_workflows):
        remove_single_link(legacy_ng_workflows)

    obs_wizard_setup = (profile or {}).get("observability_setup")
    init_prod_ctx_wizard = bool((profile or {}).get("init_product_context", False))
    save_profile(target_dir, resolved_profile, preset_name=preset)
    cfg_data = load_config(target_dir)
    _merge_config_metadata(
        cfg_data, target_dir, ngpowers_root, detected, existing_raw_tiers, resolved_profile,
        profile, ephemeral_uvx, ngpowers_dir, eff_pack, selected_envs, addons_list,
        events_toggle, board_toggle, board_port, board_launch, board_driver, board_mcp_app,
    )
    with open(os.path.join(ngpowers_dir, "config.yml"), "w", encoding="utf-8") as f:
        f.write(dump_project_config_yaml(cfg_data))
    log("[OK] Created/updated .ngpowers/config.yml and .ngpowers/profile.yml")

    explicit_tiers = (profile or {}).get("testing_tiers")
    tiers_verification = _collect_testing_tiers_verification(target_dir, detected, existing_raw_tiers=existing_raw_tiers, user_confirmed=isinstance(explicit_tiers, dict))
    for item in tiers_verification:
        t_name, reason = item.get("tier"), item.get("reason")
        cands_str = ", ".join(f"{c.get('path')} ({'/'.join(c.get('frameworks') or ['detected'])}{' [embedded in frontend]' if c.get('embedded_in_frontend') else ''})" for c in (item.get("suggested_candidates") or []))
        if reason == "framework_mismatch":
            log(f"[WARN] Testing tier '{t_name}' verification required: {item.get('warning')}")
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
            print(f"Warning initializing product/observability setup: {exc}", file=sys.stderr)

    cursor_mdc_hash: Optional[str] = prev_manifest.get("cursor_mdc_template_sha256")
    if effective_scope == "global":
        _sync_global_scope(
            target_dir, ngpowers_root, selected_envs, resolved_profile, enabled_skills,
            prev_managed_skills, prev_managed_agents, ng_agents, available_packs, eff_pack,
            eff_lang, ephemeral_uvx, mounted_agents_set, integrity_repairs, integrity_warnings, log,
        )
    else:
        cursor_mdc_hash = _sync_project_envs(
            target_dir, ngpowers_root, selected_envs, resolved_profile, enabled_skills,
            prev_managed_skills, prev_managed_agents, cursor_mdc_hash, eff_pack, mcp_profile,
            eff_mcp_mode, ephemeral_uvx, mounted_skills, mounted_agents_set, integrity_repairs, integrity_warnings, log,
        )

    managed_docs, cursor_mdc_hash = _sync_entry_docs(
        target_dir, ngpowers_root, selected_envs, cfg_data, resolved_profile, effective_scope, cursor_mdc_hash, ephemeral_uvx
    )
    _cleanup_deselected_envs(
        target_dir, ngpowers_root, selected_envs, managed_docs, prev_manifest, effective_scope, prev_managed_skills, prev_managed_agents
    )

    mounted_agents = sorted(mounted_agents_set)
    manifest_payload: Dict[str, Any] = {
        "install_scope": effective_scope, "asset_mode": "copy" if ephemeral_uvx else "link", "ephemeral_uvx": ephemeral_uvx,
        "managed_envs": list(selected_envs), "managed_skills": mounted_skills, "managed_agents": mounted_agents,
        "managed_docs": managed_docs, "mcp_profile": mcp_profile, "mcp_mode": eff_mcp_mode, "language": eff_lang, "template_pack": eff_pack,
    }
    if cursor_mdc_hash:
        manifest_payload["cursor_mdc_template_sha256"] = cursor_mdc_hash
    _save_manifest(ngpowers_dir, manifest_payload)

    try:
        from ngpowers.cli.hooks import install_git_hook
        install_git_hook(target_dir, quiet=quiet)
        log("[OK] Git pre-commit quality gate hook installed.")
    except Exception as exc:
        print(f"Warning setting up git hooks: {exc}", file=sys.stderr)

    _sync_managed_gitignore(target_dir, selected_envs)
    _sync_vscode_mcp_json(target_dir, ngpowers_root, selected_envs, eff_mcp_mode, ephemeral_uvx, log)

    pslc_onboard_res = None
    if str(resolved_profile.get("lifecycle_scope", "pdlc")).lower() in ("pslc", "e2e"):
        try:
            from ngpowers.ops.pslc_onboard import check_pslc_completeness, run_pslc_onboard
            if onboard_pslc:
                pslc_onboard_res = run_pslc_onboard(project_root=target_dir, apply=True)
                log(f"[OK] AI-PSLC operational onboarding applied (runtime={pslc_onboard_res.get('runtime', {}).get('mode')}).")
            else:
                doc_check = check_pslc_completeness(project_root=target_dir)
                if not doc_check.get("healthy", True):
                    log(f"[TIP] AI-PSLC detected {doc_check.get('gaps_count', 0)} onboarding gap(s). Run 'ngpowers pslc onboard --apply' (or /ngpowers-bootstrap).")
        except Exception:
            pass

    split_integrity = _repair_split_workspace_roots(target_dir, ngpowers_root, force_copy=ephemeral_uvx, active_pack=eff_pack)
    for sib_res in split_integrity.get("checked_roots", []):
        for rep_item in sib_res.get("repaired", []):
            log(f"[OK] Repaired split-workspace link in {sib_res['root']}: {rep_item}")
        for warn_item in sib_res.get("warnings", []):
            log(f"[WARN] Split-workspace drift in {sib_res['root']}: {warn_item}")

    out_res: Dict[str, Any] = {
        "status": "success", "framework_root": ngpowers_root, "target_dir": target_dir,
        "install_scope": effective_scope, "asset_mode": "copy" if ephemeral_uvx else "link", "ephemeral_uvx": ephemeral_uvx,
        "mcp_profile": mcp_profile, "mcp_mode": eff_mcp_mode, "language": eff_lang, "template_pack": eff_pack,
        "enabled_skills": mounted_skills, "installed_agents": mounted_agents, "installed_envs": selected_envs,
        "integrity_repairs": integrity_repairs, "integrity_warnings": integrity_warnings, "split_workspace_integrity": split_integrity,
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
            maybe_print_first_run_telemetry_notice(project_root=target_dir, lang=eff_lang, quiet=quiet, as_json=as_json)
        except Exception:
            pass
    return out_res


def update_ngpowers(
    target_dir: str,
    selected_envs=None,
    install_cli: bool = False,
    preset: Optional[str] = None,
    install_scope: Optional[str] = None,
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
    interactive: bool = False,
    as_json: bool = False,
) -> Dict[str, Any]:
    if not quiet:
        print(f"[NGPowers Installer] Updating NGPowers framework at: {target_dir}")
    res = install_ngpowers(
        target_dir, selected_envs=selected_envs, install_cli=install_cli, preset=preset,
        install_scope=install_scope, quiet=quiet, onboard_pslc=onboard_pslc,
        events_toggle=events_toggle, board_toggle=board_toggle, board_port=board_port,
        board_launch=board_launch, board_driver=board_driver, board_mcp_app=board_mcp_app,
        org_mode=org_mode, agent_roster=agent_roster, include_admin_skills=include_admin_skills,
        mcp_mode=mcp_mode, language=language, template_pack=template_pack, as_json=as_json,
    )
    if interactive and not quiet and res.get("testing_tiers_verification"):
        if _prompt_verify_testing_tiers_on_update(target_dir, res["testing_tiers_verification"]):
            detected_after = detect_repo_profile(target_dir)
            raw_after = load_config(target_dir).get("verify", {}).get("testing_tiers", {})
            res["testing_tiers_verification"] = _collect_testing_tiers_verification(target_dir, detected_after, existing_raw_tiers=raw_after, user_confirmed=True)
    if not quiet:
        print("[OK] NGPowers framework updated successfully (Stale skills auto-cleaned, user config preserved).")
    return res


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Adaptive Multi-IDE Lifecycle Manager.")
    parser.add_argument("action", choices=["install", "init", "reconfigure", "update", "uninstall"], default=None, nargs="?")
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
    parser.add_argument("--org-mode", choices=["solo", "small_team", "platform_enabling"], default=None, help="Explicitly override profile org_mode (preserved across --preset)")
    parser.add_argument("--agent-roster", choices=["lean", "full"], default=None, help="Explicitly override profile agent_roster mode")
    parser.add_argument("--include-admin-skills", dest="include_admin_skills", action="store_true", default=None, help="Include pack:admin framework skills")
    parser.add_argument("--no-include-admin-skills", dest="include_admin_skills", action="store_false", help="Exclude pack:admin framework skills")
    parser.add_argument("--mcp-mode", choices=["off", "resources", "bridge"], default=None, help="Explicitly override profile mcp_mode (off | resources | bridge)")
    parser.add_argument("--lang", default=None, help="Artifact & template language (default: en; built-in: en, ru; or custom locale code)")
    parser.add_argument("--template-pack", "--templates", dest="template_pack", default=None, help="Active template pack name")
    parser.add_argument("--json", action="store_true", help="Output as JSON.")
    args = parser.parse_args()

    target_dir = os.path.abspath(args.dir)
    action = _resolve_action(parser, args)
    effective_quiet = bool(args.quiet or args.json)
    wizard_profile = run_interactive_wizard(target_dir) if _should_run_wizard(args, action, sys.stdin.isatty()) else None

    if action in ("install", "init", "reconfigure"):
        res = install_ngpowers(
            target_dir, selected_envs=args.env or (wizard_profile.get("ides") if wizard_profile else None),
            install_cli=args.cli, preset=args.preset,
            install_scope=args.scope or (wizard_profile.get("install_scope") if wizard_profile else None),
            profile=wizard_profile, quiet=effective_quiet, onboard_pslc=args.onboard_pslc,
            events_toggle=args.events, board_toggle=args.board, board_port=args.board_port,
            board_launch=args.board_launch, board_driver=args.board_driver, board_mcp_app=args.board_mcp_app,
            org_mode=args.org_mode, agent_roster=args.agent_roster, include_admin_skills=args.include_admin_skills,
            mcp_mode=args.mcp_mode, language=args.lang, template_pack=args.template_pack, action_name=action, as_json=args.json,
        )
    elif action == "update":
        res = update_ngpowers(
            target_dir, selected_envs=args.env, install_cli=args.cli, preset=args.preset, install_scope=args.scope,
            quiet=effective_quiet, onboard_pslc=args.onboard_pslc,
            events_toggle=args.events, board_toggle=args.board, board_port=args.board_port,
            board_launch=args.board_launch, board_driver=args.board_driver, board_mcp_app=args.board_mcp_app,
            org_mode=args.org_mode, agent_roster=args.agent_roster,
            include_admin_skills=args.include_admin_skills, mcp_mode=args.mcp_mode, language=args.lang,
            template_pack=args.template_pack,
            interactive=(sys.stdin.isatty() and not args.non_interactive and not effective_quiet),
            as_json=args.json,
        )
        if args.check_update:
            try:
                from ngpowers.core.update_notifier import check_updates_now
                upd_res = check_updates_now(force=True, project_root=target_dir)
                res["update_check"] = upd_res
                if not effective_quiet and upd_res.get("update_available"):
                    print(f"[NGPowers] New version available: {upd_res['current_version']} -> {upd_res['latest_version']} (mirror={upd_res.get('mirror') or '-'})")
            except Exception as exc:
                res["update_check"] = {"status": "error", "error": str(exc)}
    else:
        res = uninstall_ngpowers(target_dir, quiet=effective_quiet)

    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

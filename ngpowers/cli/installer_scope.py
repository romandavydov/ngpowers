"""Scope-specific syncing (global vs project IDE environments), entry docs, cleanup, and VS Code MCP config."""

from __future__ import annotations

import json
import os
import sys
from typing import Any, Callable, Dict, List, Optional, Set

from ngpowers.cli.installer_adapters import (
    _cleanup_cursor_rules,
    _cleanup_windsurf_rules,
    _sync_antigravity_rules,
    _sync_cursor_rules,
    _sync_managed_agents,
    _sync_windsurf_rules,
    _remove_managed_agents,
    render_entry_doc_block,
    strip_entry_doc,
    upsert_entry_doc,
)
from ngpowers.cli.installer_hooks import (
    _clean_antigravity_discovery,
    _clean_claude_hooks,
    _clean_cursor_hooks,
    _mcp_server_entry,
    _sync_antigravity_discovery,
    _sync_claude_hooks,
    _sync_cursor_hooks,
)
from ngpowers.cli.installer_integrity import _verify_and_repair_env_integrity
from ngpowers.cli.installer_links import (
    AGENTS_SUBDIR,
    NATIVE_AGENT_ENVS,
    SHARED_SUBDIRS,
    SUBDIRS_TO_LINK,
    SUPPORTED_ENVS,
    _remove_dir_if_empty,
    _sync_selective_skills,
    _sync_shared_subdir,
    cleanup_legacy_scripts_link,
    get_ngpowers_home,
    is_junction_or_symlink,
    remove_ngpowers_links,
    remove_single_link,
)
from ngpowers.cli.profile_manager import resolve_agent_roster


VSCODE_MCP_ENVS = ("vscode", "cursor", "windsurf")


def _sync_global_scope(
    target_dir: str,
    ngpowers_root: str,
    selected_envs: List[str],
    resolved_profile: Dict[str, Any],
    enabled_skills: List[str],
    prev_managed_skills: List[str],
    prev_managed_agents: List[str],
    ng_agents: List[str],
    available_packs: Dict[str, Any],
    eff_pack: str,
    eff_lang: str,
    ephemeral_uvx: bool,
    mounted_agents_set: Set[str],
    integrity_repairs: List[str],
    integrity_warnings: List[str],
    log: Callable[[str], None],
) -> None:
    """Sync shared skills, templates, rules, and role profiles into `$NGPOWERS_HOME` (and `~/.agents`)."""
    from ngpowers.core.template_packs import get_global_packs_dir, sync_templates_dir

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
        _sync_shared_subdir(
            os.path.join(ngpowers_root, sdir),
            os.path.join(ng_home, sdir),
            materialize_copies=ephemeral_uvx,
        )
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


def _sync_project_envs(
    target_dir: str,
    ngpowers_root: str,
    selected_envs: List[str],
    resolved_profile: Dict[str, Any],
    enabled_skills: List[str],
    prev_managed_skills: List[str],
    prev_managed_agents: List[str],
    cursor_mdc_hash: Optional[str],
    eff_pack: str,
    mcp_profile: str,
    mcp_mode: str,
    ephemeral_uvx: bool,
    mounted_skills: List[str],
    mounted_agents_set: Set[str],
    integrity_repairs: List[str],
    integrity_warnings: List[str],
    log: Callable[[str], None],
) -> Optional[str]:
    """Mount project-scoped IDE rules, selective skills, role profiles, and native hooks."""
    from ngpowers.core.template_packs import sync_templates_dir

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
            if env_key == "windsurf" and sdir == "rules":
                _sync_windsurf_rules(
                    env_dir,
                    ngpowers_root,
                    ensure_ngpowers_link=True,
                    materialize_copies=ephemeral_uvx,
                )
                strip_entry_doc(os.path.join(target_dir, ".windsurfrules"))
                continue
            if env_key == "antigravity" and sdir == "rules":
                _sync_antigravity_rules(
                    env_dir,
                    ngpowers_root,
                    include_cursor_mdc=("cursor" in selected_envs),
                    materialize_copies=ephemeral_uvx,
                )
                continue
            _sync_shared_subdir(
                os.path.join(ngpowers_root, sdir),
                os.path.join(env_dir, sdir),
                materialize_copies=ephemeral_uvx,
            )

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

    return cursor_mdc_hash


def _sync_entry_docs(
    target_dir: str,
    ngpowers_root: str,
    selected_envs: List[str],
    cfg_data: Dict[str, Any],
    resolved_profile: Dict[str, Any],
    effective_scope: str,
    cursor_mdc_hash: Optional[str],
    ephemeral_uvx: bool,
) -> tuple[List[str], Optional[str]]:
    """Upsert managed entry-doc blocks with portable relative links for all selected IDEs."""
    managed_docs: List[str] = []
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
        elif env_key == "windsurf" and effective_scope == "global":
            _sync_windsurf_rules(
                os.path.join(target_dir, info["dir"]),
                ngpowers_root,
                ensure_ngpowers_link=False,
                materialize_copies=ephemeral_uvx,
            )
            strip_entry_doc(os.path.join(target_dir, ".windsurfrules"))
        doc_abs = os.path.join(target_dir, doc_rel)
        entry_block = render_entry_doc_block(target_dir, cfg_data, resolved_profile, doc_rel=doc_rel)
        upsert_entry_doc(doc_abs, entry_block)
        if doc_rel not in managed_docs:
            managed_docs.append(doc_rel)
    return managed_docs, cursor_mdc_hash


def _cleanup_deselected_envs(
    target_dir: str,
    ngpowers_root: str,
    selected_envs: List[str],
    managed_docs: List[str],
    prev_manifest: Dict[str, Any],
    effective_scope: str,
    prev_managed_skills: List[str],
    prev_managed_agents: List[str],
) -> None:
    """Clean links, hooks, entry docs, and empty directories for deselected IDE environments."""
    prev_envs = set(prev_manifest.get("managed_envs", []))
    envs_to_clean = (
        prev_envs
        if effective_scope == "global" and prev_manifest.get("install_scope") == "project"
        else prev_envs - set(selected_envs)
    )
    target_norm = os.path.normcase(os.path.abspath(target_dir))
    for old_env in envs_to_clean:
        if old_env not in SUPPORTED_ENVS:
            continue
        old_info = SUPPORTED_ENVS[old_env]
        old_doc_rel = old_info.get("doc", "")
        if old_env == "vscode":
            if old_doc_rel and old_doc_rel not in managed_docs:
                old_doc_abs = os.path.join(target_dir, old_doc_rel)
                strip_entry_doc(old_doc_abs)
                parent_dir = os.path.dirname(os.path.abspath(old_doc_abs))
                if os.path.normcase(parent_dir) != target_norm:
                    _remove_dir_if_empty(parent_dir)
            continue

        old_env_dir = os.path.join(target_dir, old_info["dir"])
        if old_env == "cursor":
            _cleanup_cursor_rules(old_env_dir, ngpowers_root, prev_manifest.get("cursor_mdc_template_sha256"))
        elif old_env == "windsurf":
            _cleanup_windsurf_rules(old_env_dir, ngpowers_root)
            strip_entry_doc(os.path.join(target_dir, ".windsurfrules"))
        elif old_doc_rel and not old_doc_rel.endswith(".json") and old_doc_rel not in managed_docs:
            old_doc_abs = os.path.join(target_dir, old_doc_rel)
            strip_entry_doc(old_doc_abs)
            parent_dir = os.path.dirname(os.path.abspath(old_doc_abs))
            if os.path.normcase(parent_dir) != target_norm:
                _remove_dir_if_empty(parent_dir)
        if os.path.exists(old_env_dir):
            for sdir in SUBDIRS_TO_LINK:
                if old_env in ("cursor", "windsurf") and sdir == "rules":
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


def _sync_vscode_mcp_json(
    target_dir: str,
    ngpowers_root: str,
    selected_envs: List[str],
    mcp_mode: str,
    ephemeral_uvx: bool,
    log: Callable[[str], None],
) -> None:
    """Write or clean `.vscode/mcp.json` without creating spurious files for unrelated IDEs."""
    mcp_json_path = os.path.join(target_dir, ".vscode", "mcp.json")
    mcp_config: Dict[str, Any] = {}
    file_exists = os.path.isfile(mcp_json_path)
    if file_exists:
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
        if file_exists and changed_mcp:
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
        return

    wants_vscode_mcp = any(e in VSCODE_MCP_ENVS for e in selected_envs) or file_exists
    if not wants_vscode_mcp:
        return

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

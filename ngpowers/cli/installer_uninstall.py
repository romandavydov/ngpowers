"""Clean uninstallation of NGPowers links, IDE hooks, entry docs, and managed Git hooks."""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List

from ngpowers.cli.hooks import uninstall_git_hook
from ngpowers.cli.installer_adapters import (
    _cleanup_cursor_rules,
    _cleanup_windsurf_rules,
    _remove_managed_agents,
    strip_entry_doc,
)
from ngpowers.cli.installer_hooks import (
    _clean_antigravity_discovery,
    _clean_claude_hooks,
    _clean_cursor_hooks,
)
from ngpowers.cli.installer_integrity import _strip_managed_gitignore
from ngpowers.cli.installer_links import (
    AGENTS_SUBDIR,
    LEGACY_ENTRY_DOCS,
    SUBDIRS_TO_LINK,
    SUPPORTED_ENVS,
    _load_manifest,
    _remove_dir_if_empty,
    cleanup_legacy_scripts_link,
    remove_ngpowers_links,
)
from ngpowers.core.config import get_framework_root


def uninstall_ngpowers(target_dir: str, quiet: bool = False) -> Dict[str, Any]:
    """Remove NGPowers-managed assets while preserving user code, custom hooks, state.db, and MCP servers."""
    ngpowers_root = get_framework_root()
    target_dir = os.path.abspath(target_dir)
    target_norm = os.path.normcase(target_dir)
    if not quiet:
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
                if env_key in ("cursor", "windsurf") and sdir == "rules":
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
            elif env_key == "windsurf":
                _cleanup_windsurf_rules(env_dir, ngpowers_root)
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
            if not quiet:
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

    # Strip NGPowers marker blocks even if .installed_manifest.json was lost or corrupted
    docs_to_strip: List[str] = []
    seen_docs = set()
    candidates = (
        list(manifest.get("managed_docs", []))
        + [info["doc"] for info in SUPPORTED_ENVS.values() if info.get("doc") and not info["doc"].endswith(".json")]
        + list(LEGACY_ENTRY_DOCS)
    )
    for doc_rel in candidates:
        norm_rel = doc_rel.replace("\\", "/")
        if norm_rel not in seen_docs:
            seen_docs.add(norm_rel)
            docs_to_strip.append(doc_rel)

    for doc_rel in docs_to_strip:
        doc_abs = os.path.join(target_dir, doc_rel)
        strip_entry_doc(doc_abs)
        parent_dir = os.path.dirname(os.path.abspath(doc_abs))
        if os.path.normcase(parent_dir) != target_norm:
            _remove_dir_if_empty(parent_dir)

    _remove_dir_if_empty(os.path.join(ngpowers_dir, "skills"))

    git_hooks_summary = uninstall_git_hook(target_dir, quiet=quiet)

    manifest_file = os.path.join(ngpowers_dir, ".installed_manifest.json")
    if os.path.isfile(manifest_file):
        try:
            os.unlink(manifest_file)
        except OSError:
            pass

    if not quiet:
        print("[OK] NGPowers completely uninstalled (Source code, state.db & user skills untouched).")
    return {"status": "success", "git_hooks": git_hooks_summary}

"""IDE-specific adapters for rules, agents, MCP config, and hooks (Cursor, Antigravity, Claude)."""

import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import yaml

from ngpowers.cli.installer_links import (
    AGENTS_SUBDIR,
    MARKER_END,
    MARKER_START,
    _remove_dir_if_empty,
    _sync_shared_subdir,
    create_symlink,
    is_junction_or_symlink,
    remove_ngpowers_links,
    remove_single_link,
)
from ngpowers.core.config import (
    discover_split_workspace_roots,
    get_framework_root,
    get_framework_version,
    get_project_root,
    load_config,
)


_AGENT_FRONTMATTER_RE = re.compile(r"^---\r?\n(.*?)\r?\n---(?:\r?\n|$)", re.DOTALL)

ANTIGRAVITY_WRITE_TOOLS: Tuple[str, ...] = (
    "read_file",
    "edit_file",
    "write_file",
    "run_command",
    "manage_task",
    "search_web",
)

ANTIGRAVITY_READONLY_AUDIT_TOOLS: Tuple[str, ...] = (
    "read_file",
    "run_command",
    "manage_task",
    "search_web",
)

ANTIGRAVITY_AGENT_TOOLS: Dict[str, Tuple[str, ...]] = {
    "ngpowers-backend-dev": ANTIGRAVITY_WRITE_TOOLS,
    "ngpowers-frontend-dev": ANTIGRAVITY_WRITE_TOOLS,
    "ngpowers-dba": ANTIGRAVITY_WRITE_TOOLS,
    "ngpowers-qa": ANTIGRAVITY_WRITE_TOOLS,
    "ngpowers-architect": ANTIGRAVITY_READONLY_AUDIT_TOOLS,
    "ngpowers-code-reviewer": ANTIGRAVITY_READONLY_AUDIT_TOOLS,
    "ngpowers-security": ANTIGRAVITY_READONLY_AUDIT_TOOLS,
    "ngpowers-analyst": ANTIGRAVITY_READONLY_AUDIT_TOOLS,
    "ngpowers-product-owner": ANTIGRAVITY_READONLY_AUDIT_TOOLS,
}

def _discover_framework_agents(ngpowers_root: str) -> List[str]:
    """Return sorted NGPowers-managed declarative subagent profile filenames from FRAMEWORK_ROOT/agents."""
    agents_src = os.path.join(ngpowers_root, AGENTS_SUBDIR)
    if not os.path.isdir(agents_src):
        return []
    return sorted(
        fn
        for fn in os.listdir(agents_src)
        if fn.startswith("ngpowers-") and fn.endswith(".md") and os.path.isfile(os.path.join(agents_src, fn))
    )

def _parse_agent_markdown(raw_text: str, filename: str) -> Tuple[Dict[str, Any], str]:
    """Extract YAML frontmatter metadata and markdown body from a declarative agent profile."""
    fallback_name = os.path.splitext(filename)[0]
    match = _AGENT_FRONTMATTER_RE.match(raw_text)
    if not match:
        return {"name": fallback_name, "description": fallback_name}, raw_text
    try:
        parsed = yaml.safe_load(match.group(1))
    except yaml.YAMLError:
        parsed = {}
    meta = dict(parsed) if isinstance(parsed, dict) else {}
    meta.setdefault("name", fallback_name)
    meta.setdefault("description", fallback_name)
    body = raw_text[match.end():]
    return meta, body

def _render_agent_profile_for_env(raw_text: str, filename: str, env_key: Optional[str] = None) -> str:
    """
    Adapt agent YAML frontmatter for target IDE conventions while keeping source markdown untouched.
    Antigravity subagents require explicit `subagent: true`, `mainAgent: false`, and valid built-in
    component names in `tools: [...]` (omitting non-registry identifiers like `call_mcp_tool`, as
    workspace/plugin MCP servers are inherited automatically unless disabled).
    """
    if env_key != "antigravity":
        return raw_text

    meta, body = _parse_agent_markdown(raw_text, filename)
    agent_name = str(meta.get("name") or os.path.splitext(filename)[0]).strip()
    desc = str(meta.get("description") or agent_name).strip()
    tools = list(ANTIGRAVITY_AGENT_TOOLS.get(agent_name, ANTIGRAVITY_READONLY_AUDIT_TOOLS))

    header_payload = {
        "name": agent_name,
        "description": desc,
        "subagent": True,
        "mainAgent": False,
    }
    fm_yaml = yaml.safe_dump(
        header_payload,
        default_flow_style=False,
        allow_unicode=True,
        sort_keys=False,
        width=4096,
    ).rstrip()
    tools_line = f"tools: [{', '.join(tools)}]"
    clean_body = body.lstrip("\r\n")
    if clean_body and not clean_body.endswith("\n"):
        clean_body += "\n"
    if clean_body:
        return f"---\n{fm_yaml}\n{tools_line}\n---\n\n{clean_body}"
    return f"---\n{fm_yaml}\n{tools_line}\n---\n"

def _sync_managed_agents(
    agents_dst_dir: str,
    ngpowers_root: str,
    prev_managed_agents: Optional[List[str]] = None,
    agent_files: Optional[List[str]] = None,
    env_key: Optional[str] = None,
) -> List[str]:
    """
    Copies or adapts NGPowers-managed role profiles (`ngpowers-*.md`) into `agents_dst_dir`,
    auto-cleans stale managed files, and preserves all custom user agent files.
    """
    selected_files = list(agent_files) if agent_files is not None else _discover_framework_agents(ngpowers_root)
    if not selected_files:
        return []

    if is_junction_or_symlink(agents_dst_dir):
        remove_single_link(agents_dst_dir)

    os.makedirs(agents_dst_dir, exist_ok=True)
    active_set = set(selected_files)
    stale_candidates = set(prev_managed_agents or []) - active_set
    for existing in list(os.listdir(agents_dst_dir)):
        if existing.startswith("ngpowers-") and existing.endswith(".md") and existing not in active_set:
            stale_candidates.add(existing)

    for stale_name in stale_candidates:
        stale_path = os.path.join(agents_dst_dir, stale_name)
        if os.path.lexists(stale_path):
            remove_single_link(stale_path)

    effective_env = env_key
    if effective_env is None and os.path.basename(os.path.dirname(os.path.abspath(agents_dst_dir))).lower() == ".agents":
        effective_env = "antigravity"

    agents_src = os.path.join(ngpowers_root, AGENTS_SUBDIR)
    installed: List[str] = []
    for fn in selected_files:
        src = os.path.join(agents_src, fn)
        if not os.path.isfile(src):
            continue
        dst = os.path.join(agents_dst_dir, fn)
        if is_junction_or_symlink(dst):
            remove_single_link(dst)
        if effective_env == "antigravity":
            with open(src, "r", encoding="utf-8") as sf:
                raw_text = sf.read()
            rendered = _render_agent_profile_for_env(raw_text, fn, env_key=effective_env)
            with open(dst, "w", encoding="utf-8", newline="\n") as df:
                df.write(rendered)
        else:
            shutil.copy2(src, dst)
        installed.append(fn)
    return installed

def _remove_managed_agents(agents_dst_dir: str, managed_agents: Optional[set] = None) -> None:
    """Removes only NGPowers-managed agent profiles from `agents_dst_dir`, preserving user agents."""
    if not os.path.lexists(agents_dst_dir) and not is_junction_or_symlink(agents_dst_dir):
        return
    if is_junction_or_symlink(agents_dst_dir):
        remove_single_link(agents_dst_dir)
        return
    if not os.path.isdir(agents_dst_dir):
        return

    managed_set = set(managed_agents or ())
    for item in list(os.listdir(agents_dst_dir)):
        if item in managed_set or (item.startswith("ngpowers-") and item.endswith(".md")):
            remove_single_link(os.path.join(agents_dst_dir, item))
    _remove_dir_if_empty(agents_dst_dir)

def _group_component_rows(comps: Dict[str, Any]) -> List[Tuple[str, str, str, str]]:
    """Builds component routing rows, grouping prefix-similar components when len(comps) > 8."""
    raw_rows: List[Tuple[str, str, str, str]] = []
    for name, meta in comps.items():
        if not isinstance(meta, dict):
            continue
        c_path = str(meta.get("path", "."))
        c_spec = str(meta.get("spec", "service_spec.md"))
        v_cmd = str(meta.get("test_cmd") or meta.get("build_cmd") or meta.get("lint_cmd") or "ngpowers doctor --json")
        raw_rows.append((str(name), c_path, c_spec, v_cmd))

    if len(raw_rows) <= 8:
        return raw_rows

    groups: Dict[Tuple[str, str], List[Tuple[str, str, str, str]]] = {}
    order: List[Tuple[str, str]] = []
    for row in raw_rows:
        name, _p, _s, v_cmd = row
        prefix = name.split("-", 1)[0] if "-" in name else name
        key = (prefix, v_cmd)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(row)

    compact_rows: List[Tuple[str, str, str, str]] = []
    for key in order:
        items = groups[key]
        prefix, v_cmd = key
        if len(items) >= 2 and "-" in items[0][0]:
            specs = {it[2] for it in items}
            spec_label = next(iter(specs)) if len(specs) == 1 else "service_spec.md"
            compact_rows.append((f"`{prefix}-*` ({len(items)} components)", f"`{prefix}-*`", f"`{spec_label}`", f"`{v_cmd}`"))
        else:
            for name, c_path, c_spec, cmd in items:
                compact_rows.append((f"`{name}`", f"`{c_path}`", f"`{c_spec}`", f"`{cmd}`"))
    return compact_rows

def render_entry_doc_block(project_root: str, cfg: Dict[str, Any], profile: Dict[str, Any]) -> str:
    """Renders deterministic Requirement -> Component -> Verify routing and Always-On orchestration block."""
    base_root = os.path.abspath(project_root or get_project_root())
    comps = cfg.get("components") or {}
    scope = profile.get("lifecycle_scope", "pdlc")
    depth = profile.get("pdlc_depth", "standard")
    autonomy = profile.get("pslc_autonomy", "R2")
    org_mode = profile.get("org_mode", "small_team")
    language = profile.get("language", "en")
    tpl_pack = ((cfg.get("templates") or {}).get("pack") if isinstance(cfg.get("templates"), dict) else None) or ("ru" if str(language).lower().startswith("ru") else "en")
    rules_ref = ".ngpowers/rules/ngpowers/RULES.md"
    team_skill_ref = ".ngpowers/skills/ngpowers-agent-team/SKILL.md"
    agents_ref = ".ngpowers/agents/"
    rules_uri = Path(os.path.join(base_root, rules_ref)).as_uri()
    team_skill_uri = Path(os.path.join(base_root, team_skill_ref)).as_uri()
    mode_hint = (
        "competence-lens switching (`org_mode=solo`)"
        if str(org_mode).lower() == "solo"
        else f"parallel subagent orchestration (`org_mode={org_mode}`)"
    )

    lines = [
        MARKER_START,
        "## NGPowers Governing Framework Active",
        "",
        f"- **Profile:** `lifecycle_scope={scope}` | `pdlc_depth={depth}` | `pslc_autonomy={autonomy}` | `org_mode={org_mode}` | `language={language}` | `template_pack={tpl_pack}`",
        f"- **Rules & Gates:** [{rules_ref}]({rules_uri})",
        "",
        "### Multi-Role & Parallel Execution Policy (Always-On)",
        "",
        f"- **Mode:** {mode_hint}. See [{team_skill_ref}]({team_skill_uri}) and `{agents_ref}` (`ngpowers-*.md`).",
        "- **Delegation-by-Default:** Thin Orchestrator (`ngpowers flow` + `ngpowers dispatch`); isolate tasks/streams (up to 5 parallel) and Phase 4 Verify in subagents; switch lenses only when `org_mode=solo`.",
        "",
        "### Component Routing (`Requirement -> Implementation -> Verify`)",
        "",
        "| Component | Path | Spec | Verify |",
        "| :--- | :--- | :--- | :--- |",
    ]
    if isinstance(comps, dict) and comps:
        rows = _group_component_rows(comps)
        if len(comps) <= 8:
            for name, c_path, c_spec, v_cmd in rows:
                lines.append(f"| `{name}` | `{c_path}` | `{c_spec}` | `{v_cmd}` |")
        else:
            for name_col, path_col, spec_col, cmd_col in rows:
                lines.append(f"| {name_col} | {path_col} | {spec_col} | {cmd_col} |")
    else:
        lines.append("| `core` | `.` | `service_spec.md` | `ngpowers doctor --json` |")

    lines.append("")
    lines.append(MARKER_END)
    return "\n".join(lines)

def _strip_marker_block(content: str) -> str:
    """Removes the managed NGPowers marker block from document content."""
    pattern = re.compile(
        r"\n*" + re.escape(MARKER_START) + r"[\s\S]*?" + re.escape(MARKER_END) + r"\n*",
        re.MULTILINE,
    )
    return pattern.sub("\n", content).strip()

def _is_framework_symlink_escape(doc_path: str, ngpowers_root: Optional[str] = None) -> bool:
    """Return True if doc_path sits outside FRAMEWORK_ROOT logically but resolves into it via symlink/junction."""
    fw_abs = os.path.normcase(os.path.abspath(ngpowers_root or get_framework_root()))
    fw_real = os.path.normcase(os.path.realpath(fw_abs))
    doc_abs = os.path.normcase(os.path.abspath(doc_path))
    doc_real = os.path.normcase(os.path.realpath(doc_abs))
    try:
        logical_in_fw = os.path.commonpath([fw_abs, doc_abs]) == fw_abs
    except ValueError:
        logical_in_fw = False
    if logical_in_fw:
        return False
    for cand_real in (doc_real, os.path.normcase(os.path.realpath(os.path.dirname(doc_abs)))):
        try:
            if os.path.commonpath([fw_real, cand_real]) == fw_real:
                return True
        except ValueError:
            pass
    return False

def _read_clean_cursor_template(ngpowers_root: str) -> Tuple[str, str]:
    """Read FRAMEWORK_ROOT/rules/ngpowers.mdc without any marker block and return (clean_text, sha256)."""
    src_mdc = os.path.join(ngpowers_root, "rules", "ngpowers.mdc")
    if not os.path.isfile(src_mdc):
        return "", ""
    with open(src_mdc, "r", encoding="utf-8", errors="ignore") as f:
        raw = f.read()
    clean = _strip_marker_block(raw).replace("\r\n", "\n").strip()
    digest = hashlib.sha256(clean.encode("utf-8")).hexdigest() if clean else ""
    return clean, digest

def _sync_cursor_rules(
    env_dir: str,
    ngpowers_root: str,
    ensure_ngpowers_link: bool = True,
    prev_template_sha256: Optional[str] = None,
    materialize_copies: bool = False,
) -> Optional[str]:
    """
    Ensure .cursor/rules is a real project-local directory (safely unlinking any legacy junction
    without touching its target), mount .cursor/rules/ngpowers -> FRAMEWORK_ROOT/rules/ngpowers,
    and materialize a local .cursor/rules/ngpowers.mdc copy from the framework template.
    """
    rules_dir = os.path.join(env_dir, "rules")
    if is_junction_or_symlink(rules_dir):
        remove_single_link(rules_dir)
    os.makedirs(rules_dir, exist_ok=True)

    if ensure_ngpowers_link:
        src_ng_sub = os.path.join(ngpowers_root, "rules", "ngpowers")
        dst_ng_sub = os.path.join(rules_dir, "ngpowers")
        if os.path.isdir(src_ng_sub):
            _sync_shared_subdir(src_ng_sub, dst_ng_sub, materialize_copies=materialize_copies)

    dst_mdc = os.path.join(rules_dir, "ngpowers.mdc")
    if is_junction_or_symlink(dst_mdc):
        remove_single_link(dst_mdc)

    tpl_clean, tpl_hash = _read_clean_cursor_template(ngpowers_root)
    if not tpl_clean:
        return None

    if not os.path.exists(dst_mdc):
        with open(dst_mdc, "w", encoding="utf-8", newline="\n") as f:
            f.write(tpl_clean + "\n")
    elif os.path.isfile(dst_mdc):
        with open(dst_mdc, "r", encoding="utf-8", errors="ignore") as f:
            cur_raw = f.read()
        cur_clean = _strip_marker_block(cur_raw).replace("\r\n", "\n").strip()
        cur_hash = hashlib.sha256(cur_clean.encode("utf-8")).hexdigest() if cur_clean else ""
        if not cur_clean or (prev_template_sha256 and cur_hash == prev_template_sha256 and cur_clean != tpl_clean):
            with open(dst_mdc, "w", encoding="utf-8", newline="\n") as f:
                f.write(tpl_clean + "\n")

    return tpl_hash

def _cleanup_cursor_rules(
    env_dir: str,
    ngpowers_root: str,
    template_sha256: Optional[str] = None,
) -> None:
    """Safely clean NGPowers links and unmodified materialized ngpowers.mdc from .cursor/rules."""
    rules_dir = os.path.join(env_dir, "rules")
    if not os.path.lexists(rules_dir) and not is_junction_or_symlink(rules_dir):
        return
    if is_junction_or_symlink(rules_dir):
        remove_single_link(rules_dir)
        return
    if not os.path.isdir(rules_dir):
        return

    remove_ngpowers_links(
        os.path.join(rules_dir, "ngpowers"),
        os.path.join(ngpowers_root, "rules", "ngpowers"),
    )

    mdc_path = os.path.join(rules_dir, "ngpowers.mdc")
    if is_junction_or_symlink(mdc_path):
        remove_single_link(mdc_path)
    elif os.path.isfile(mdc_path):
        strip_entry_doc(mdc_path)
        if os.path.isfile(mdc_path):
            with open(mdc_path, "r", encoding="utf-8", errors="ignore") as f:
                remaining = f.read().replace("\r\n", "\n").strip()
            rem_hash = hashlib.sha256(remaining.encode("utf-8")).hexdigest() if remaining else ""
            tpl_clean, _ = _read_clean_cursor_template(ngpowers_root)
            if (tpl_clean and remaining == tpl_clean) or (template_sha256 and rem_hash == template_sha256):
                try:
                    os.unlink(mdc_path)
                except OSError:
                    pass

    _remove_dir_if_empty(rules_dir)

def upsert_entry_doc(doc_path: str, block: str) -> None:
    """Idempotently inserts or updates the NGPowers managed block without disturbing user content."""
    if is_junction_or_symlink(doc_path):
        remove_single_link(doc_path)
    if _is_framework_symlink_escape(doc_path):
        raise RuntimeError(f"Refusing to modify framework file through symlink/junction: {doc_path}")
    os.makedirs(os.path.dirname(os.path.abspath(doc_path)), exist_ok=True)
    if os.path.isfile(doc_path):
        with open(doc_path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()
        pattern = re.compile(
            re.escape(MARKER_START) + r"[\s\S]*?" + re.escape(MARKER_END),
            re.MULTILINE,
        )
        if pattern.search(content):
            updated = pattern.sub(lambda _m: block, content, count=1)
        else:
            sep = "\n\n" if content.strip() else ""
            updated = content.rstrip() + sep + block + "\n"
    else:
        updated = block + "\n"

    with open(doc_path, "w", encoding="utf-8") as f:
        f.write(updated)

def strip_entry_doc(doc_path: str) -> None:
    """Removes only the managed NGPowers marker block from an IDE entry document."""
    if is_junction_or_symlink(doc_path):
        remove_single_link(doc_path)
        return
    if _is_framework_symlink_escape(doc_path):
        return
    if not os.path.isfile(doc_path):
        return
    with open(doc_path, "r", encoding="utf-8", errors="ignore") as f:
        content = f.read()
    updated = _strip_marker_block(content)
    if updated:
        with open(doc_path, "w", encoding="utf-8") as f:
            f.write(updated + "\n")
    else:
        try:
            os.unlink(doc_path)
        except OSError:
            pass

def _mcp_server_entry(
    ngpowers_root: str,
    target_dir: str,
    include_stdio_type: bool = False,
    mcp_mode: str = "resources",
    ephemeral_uvx: bool = False,
    ide_key: Optional[str] = None,
    allow_off: bool = False,
) -> Dict[str, Any]:
    """Build MCP 2.0 server entry (--mode resources | bridge, or off when opt-in MCP App is mounted)."""
    mode = str(mcp_mode or "resources").strip().lower()
    allowed_modes = ("off", "resources", "bridge") if allow_off else ("resources", "bridge")
    if mode not in allowed_modes:
        mode = "resources"
    if ephemeral_uvx:
        env_map: Dict[str, str] = {
            "PROJECT_ROOT": target_dir,
            "NGPOWERS_MCP_MODE": mode,
        }
        if ide_key:
            env_map["NGPOWERS_IDE"] = str(ide_key).strip().lower()
        entry: Dict[str, Any] = {
            "command": "ngpowers",
            "args": [
                "mcp",
                "--mode",
                mode,
            ],
            "env": env_map,
        }
    else:
        env_map = {
            "FRAMEWORK_ROOT": ngpowers_root,
            "PROJECT_ROOT": target_dir,
            "PYTHONPATH": ngpowers_root,
            "NGPOWERS_MCP_MODE": mode,
        }
        if ide_key:
            env_map["NGPOWERS_IDE"] = str(ide_key).strip().lower()
        entry = {
            "command": sys.executable,
            "args": [
                "-m",
                "ngpowers.mcp.server",
                "--mode",
                mode,
            ],
            "env": env_map,
        }
    if include_stdio_type:
        entry = {"type": "stdio", **entry}
    return entry

def _read_framework_version(ngpowers_root: str) -> str:
    """Read NGPowers version via canonical SSOT resolver in load_config."""
    return get_framework_version(ngpowers_root)

def _remove_legacy_antigravity_root_manifest(env_dir: str) -> None:
    """Remove legacy NGPowers-copied .agents/plugin.json without touching user files."""
    legacy_plugin_json = os.path.join(env_dir, "plugin.json")
    if os.path.isfile(legacy_plugin_json):
        try:
            with open(legacy_plugin_json, "r", encoding="utf-8") as f:
                legacy_meta = json.load(f)
            if isinstance(legacy_meta, dict) and legacy_meta.get("name") == "ngpowers":
                os.unlink(legacy_plugin_json)
        except (OSError, json.JSONDecodeError):
            pass

def _remove_managed_skills_json(env_dir: str, ngpowers_root: Optional[str] = None) -> None:
    """Safely remove .agents/skills.json only if it was generated by NGPowers."""
    skills_json_path = os.path.join(env_dir, "skills.json")
    if not os.path.isfile(skills_json_path):
        return
    try:
        with open(skills_json_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        return

    fw_root = ngpowers_root or get_framework_root()
    expected_skills_dir = os.path.normcase(
        os.path.abspath(os.path.join(fw_root, "skills")).replace("\\", "/")
    ).rstrip("/")

    is_managed = False
    for entry in data["entries"]:
        if not isinstance(entry, dict):
            continue
        raw_path = str(entry.get("path") or "").replace("\\", "/").rstrip("/")
        norm_path = os.path.normcase(raw_path)
        matches_path = norm_path.endswith("/ngpowers/skills") or norm_path == expected_skills_dir
        inc = entry.get("include_only")
        matches_include = (
            isinstance(inc, list)
            and len(inc) > 0
            and all(isinstance(s, str) and s.startswith("ngpowers-") for s in inc)
        )
        if matches_path or matches_include:
            is_managed = True
            break

    if is_managed:
        try:
            os.unlink(skills_json_path)
        except OSError:
            pass

def _sync_antigravity_rules(
    env_dir: str,
    ngpowers_root: str,
    include_cursor_mdc: bool = False,
    materialize_copies: bool = False,
) -> None:
    """
    Syncs `.agents/rules` as a real directory containing `.agents/rules/ngpowers/`
    and omits Cursor-only `ngpowers.mdc` unless `'cursor'` is enabled in profile IDEs.
    """
    rules_dir = os.path.join(env_dir, "rules")
    if is_junction_or_symlink(rules_dir):
        remove_single_link(rules_dir)
    os.makedirs(rules_dir, exist_ok=True)

    src_ng_sub = os.path.join(ngpowers_root, "rules", "ngpowers")
    dst_ng_sub = os.path.join(rules_dir, "ngpowers")
    if os.path.isdir(src_ng_sub):
        _sync_shared_subdir(src_ng_sub, dst_ng_sub, materialize_copies=materialize_copies)

    dst_mdc = os.path.join(rules_dir, "ngpowers.mdc")
    if include_cursor_mdc:
        src_mdc = os.path.join(ngpowers_root, "rules", "ngpowers.mdc")
        if os.path.isfile(src_mdc):
            if is_junction_or_symlink(dst_mdc):
                remove_single_link(dst_mdc)
            shutil.copy2(src_mdc, dst_mdc)
    else:
        if os.path.lexists(dst_mdc) or is_junction_or_symlink(dst_mdc):
            remove_single_link(dst_mdc)

def _sync_antigravity_discovery(
    env_dir: str,
    target_dir: str,
    ngpowers_root: str,
    mounted_skills: List[str],
    mcp_profile: str,
    mcp_mode: str = "off",
    ephemeral_uvx: bool = False,
) -> None:
    """Generate native Antigravity workspace plugin manifests + hooks.json (and optional MCP server config)."""
    _remove_managed_skills_json(env_dir, ngpowers_root)
    _remove_legacy_antigravity_root_manifest(env_dir)

    plugin_dir = os.path.join(env_dir, "plugins", "ngpowers-mcp")
    os.makedirs(plugin_dir, exist_ok=True)
    plugin_meta = {
        "name": "ngpowers-mcp",
        "displayName": f"NGPowers {mcp_profile.upper()} Harness",
        "description": "Deterministic hooks and optional MCP 2.0 server (off | resources | bridge) for NGPowers.",
        "version": _read_framework_version(ngpowers_root),
    }
    with open(os.path.join(plugin_dir, "plugin.json"), "w", encoding="utf-8") as f:
        json.dump(plugin_meta, f, indent=2)

    cfg = load_config(target_dir) or {}
    prof_cfg = cfg.get("profile") if isinstance(cfg.get("profile"), dict) else {}
    board_cfg = cfg.get("board") if isinstance(cfg.get("board"), dict) else {}
    cfg_addons = {str(a).strip().lower() for a in (prof_cfg.get("addons") or []) if str(a).strip()}
    board_mcp_app_active = ("board" in cfg_addons) and bool(board_cfg.get("enabled", False)) and bool(board_cfg.get("mcp_app", False))
    eff_mcp_mode = str(mcp_mode or "off").strip().lower()

    mcp_cfg_path = os.path.join(plugin_dir, "mcp_config.json")
    if eff_mcp_mode == "off" and not board_mcp_app_active:
        if os.path.lexists(mcp_cfg_path):
            try:
                os.unlink(mcp_cfg_path)
            except OSError:
                pass
    else:
        mcp_cfg = {
            "mcpServers": {
                "ngpowers-triage": _mcp_server_entry(
                    ngpowers_root,
                    target_dir,
                    include_stdio_type=False,
                    mcp_mode=eff_mcp_mode,
                    ephemeral_uvx=ephemeral_uvx,
                    ide_key="antigravity",
                    allow_off=board_mcp_app_active,
                )
            }
        }
        with open(mcp_cfg_path, "w", encoding="utf-8") as f:
            json.dump(mcp_cfg, f, indent=2)

    hooks_cfg = cfg.get("hooks") if isinstance(cfg.get("hooks"), dict) else {}
    hooks_enabled = hooks_cfg.get("enabled", True) is not False

    if not hooks_enabled:
        for fname in ("hooks.json", "run_hook.cmd", "run_hook.sh"):
            fpath = os.path.join(plugin_dir, fname)
            if os.path.lexists(fpath):
                try:
                    os.unlink(fpath)
                except OSError:
                    pass
        return

    py_exe = sys.executable
    if os.name == "nt":
        launcher_path = os.path.join(plugin_dir, "run_hook.cmd")
        with open(launcher_path, "w", encoding="utf-8", newline="\r\n") as f:
            if ephemeral_uvx:
                f.write(
                    "@echo off\n"
                    "where ngpowers >nul 2>&1\n"
                    "if %errorlevel%==0 (\n"
                    f'  ngpowers agy-hooks --project-root "{target_dir}" %*\n'
                    "  exit /b %errorlevel%\n"
                    ")\n"
                    "echo [NGPowers Hook] 'ngpowers' CLI not found on PATH ^(installed via ephemeral uvx^). Run 'uv tool install ngpowers' for persistent hooks. 1>&2\n"
                    "exit /b 0\n"
                )
            else:
                f.write(
                    f'@echo off\nset "PYTHONPATH={ngpowers_root};%PYTHONPATH%"\n'
                    f'"{py_exe}" -m ngpowers.cli.agy_hooks --project-root "{target_dir}" %*\n'
                )
        cmd_prefix = "run_hook.cmd"
    else:
        launcher_path = os.path.join(plugin_dir, "run_hook.sh")
        with open(launcher_path, "w", encoding="utf-8", newline="\n") as f:
            if ephemeral_uvx:
                f.write(
                    "#!/usr/bin/env sh\n"
                    "if command -v ngpowers >/dev/null 2>&1; then\n"
                    f'    exec ngpowers agy-hooks --project-root "{target_dir}" "$@"\n'
                    "fi\n"
                    "echo \"[NGPowers Hook] 'ngpowers' CLI not found on PATH (installed via ephemeral uvx). Run 'uv tool install ngpowers' for persistent hooks.\" >&2\n"
                    "exit 0\n"
                )
            else:
                f.write(
                    f'#!/usr/bin/env sh\nexport PYTHONPATH="{ngpowers_root}:${{PYTHONPATH:-}}"\n'
                    f'exec "{py_exe}" -m ngpowers.cli.agy_hooks --project-root "{target_dir}" "$@"\n'
                )
        try:
            os.chmod(launcher_path, 0o755)
        except OSError:
            pass
        cmd_prefix = "./run_hook.sh"

    hooks_cfg_out = {
        "ngpowers-governance": {
            "SessionStart": [
                {
                    "type": "command",
                    "command": f"{cmd_prefix} --event SessionStart",
                    "timeout": 5,
                }
            ],
            "PreToolUse": [
                {
                    "matcher": "edit_file|write_file|replace_file_content|multi_replace_file_content|write_to_file|run_command",
                    "hooks": [
                        {
                            "type": "command",
                            "command": f"{cmd_prefix} --event PreToolUse",
                            "timeout": 5,
                        }
                    ],
                }
            ],
        }
    }
    with open(os.path.join(plugin_dir, "hooks.json"), "w", encoding="utf-8") as f:
        json.dump(hooks_cfg_out, f, indent=2)

def _clean_antigravity_discovery(env_dir: str, ngpowers_root: Optional[str] = None) -> None:
    """Remove NGPowers Antigravity workspace MCP plugin and legacy NGPowers skills.json, preserving user assets."""
    _remove_managed_skills_json(env_dir, ngpowers_root)
    _remove_legacy_antigravity_root_manifest(env_dir)

    plugin_dir = os.path.join(env_dir, "plugins", "ngpowers-mcp")
    if os.path.exists(plugin_dir):
        shutil.rmtree(plugin_dir, ignore_errors=True)

    _remove_dir_if_empty(os.path.join(env_dir, "plugins"))

def _is_ngpowers_hook_entry(entry: Any) -> bool:
    """Return True if a Claude Code or Cursor hook entry runs NGPowers hooks."""
    if not isinstance(entry, dict):
        return False
    cmd = str(entry.get("command") or "")
    if "ngpowers.cli.agy_hooks" in cmd or "agy_hooks.py" in cmd or "ngpowers agy-hooks" in cmd:
        return True
    inner = entry.get("hooks")
    if isinstance(inner, list):
        return any(
            isinstance(h, dict)
            and (
                "ngpowers.cli.agy_hooks" in str(h.get("command") or "")
                or "agy_hooks.py" in str(h.get("command") or "")
                or "ngpowers agy-hooks" in str(h.get("command") or "")
            )
            for h in inner
        )
    return False

def _clean_claude_hooks(env_dir: str) -> None:
    """Remove only NGPowers-managed hooks from .claude/settings.json, preserving user settings."""
    settings_path = os.path.join(env_dir, "settings.json")
    if not os.path.isfile(settings_path):
        return
    try:
        with open(settings_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return
    if not isinstance(data, dict):
        return

    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        return

    changed = False
    for ev_key in ("SessionStart", "PreToolUse"):
        ev_list = hooks.get(ev_key)
        if isinstance(ev_list, list):
            filtered = [item for item in ev_list if not _is_ngpowers_hook_entry(item)]
            if len(filtered) != len(ev_list):
                changed = True
            if filtered:
                hooks[ev_key] = filtered
            else:
                hooks.pop(ev_key, None)

    if not hooks:
        data.pop("hooks", None)
    if not changed and data:
        return

    if not data:
        try:
            os.unlink(settings_path)
        except OSError:
            pass
    else:
        with open(settings_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)

def _sync_claude_hooks(env_dir: str, target_dir: str, ngpowers_root: str) -> None:
    """Install/update NGPowers SessionStart & PreToolUse hooks in .claude/settings.json."""
    cfg = load_config(target_dir) or {}
    hooks_cfg = cfg.get("hooks") if isinstance(cfg.get("hooks"), dict) else {}
    if hooks_cfg.get("enabled", True) is False:
        _clean_claude_hooks(env_dir)
        return

    settings_path = os.path.join(env_dir, "settings.json")
    data: Dict[str, Any] = {}
    if os.path.isfile(settings_path):
        try:
            with open(settings_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, json.JSONDecodeError):
            data = {}

    if not isinstance(data.get("hooks"), dict):
        data["hooks"] = {}
    hooks = data["hooks"]

    ss_entry = {
        "matcher": "startup",
        "hooks": [
            {
                "type": "command",
                "command": "ngpowers agy-hooks --format claude --event SessionStart",
                "timeout": 5,
            }
        ],
    }
    ptu_entry = {
        "matcher": "Edit|Write|MultiEdit|Bash",
        "hooks": [
            {
                "type": "command",
                "command": "ngpowers agy-hooks --format claude --event PreToolUse",
                "timeout": 5,
            }
        ],
    }

    for ev_key, new_entry in (("SessionStart", ss_entry), ("PreToolUse", ptu_entry)):
        cur_list = hooks.get(ev_key) if isinstance(hooks.get(ev_key), list) else []
        cleaned = [item for item in cur_list if not _is_ngpowers_hook_entry(item)]
        cleaned.append(new_entry)
        hooks[ev_key] = cleaned

    os.makedirs(env_dir, exist_ok=True)
    with open(settings_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)

def _clean_cursor_hooks(env_dir: str) -> None:
    """Remove only NGPowers-managed hooks from .cursor/hooks.json, preserving user hooks."""
    hooks_path = os.path.join(env_dir, "hooks.json")
    if not os.path.isfile(hooks_path):
        return
    try:
        with open(hooks_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return
    if not isinstance(data, dict):
        return

    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        return

    for ev_key in ("beforeShellExecution", "preToolUse"):
        ev_list = hooks.get(ev_key)
        if isinstance(ev_list, list):
            filtered = [item for item in ev_list if not _is_ngpowers_hook_entry(item)]
            if filtered:
                hooks[ev_key] = filtered
            else:
                hooks.pop(ev_key, None)

    if not hooks:
        try:
            os.unlink(hooks_path)
        except OSError:
            pass
    else:
        with open(hooks_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)

def _sync_cursor_hooks(env_dir: str, target_dir: str, ngpowers_root: str) -> None:
    """Install/update NGPowers beforeShellExecution & preToolUse hooks in .cursor/hooks.json."""
    cfg = load_config(target_dir) or {}
    hooks_cfg = cfg.get("hooks") if isinstance(cfg.get("hooks"), dict) else {}
    if hooks_cfg.get("enabled", True) is False:
        _clean_cursor_hooks(env_dir)
        return

    hooks_path = os.path.join(env_dir, "hooks.json")
    data: Dict[str, Any] = {"version": 1, "hooks": {}}
    if os.path.isfile(hooks_path):
        try:
            with open(hooks_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, json.JSONDecodeError):
            data = {"version": 1, "hooks": {}}

    data.setdefault("version", 1)
    if not isinstance(data.get("hooks"), dict):
        data["hooks"] = {}
    hooks = data["hooks"]

    shell_entry = {
        "command": "ngpowers agy-hooks --format cursor --event beforeShellExecution",
        "timeout": 5,
    }
    tool_entry = {
        "command": "ngpowers agy-hooks --format cursor --event preToolUse",
        "matcher": "Edit|Write|MultiEdit|Bash|Shell",
        "timeout": 5,
    }

    for ev_key, new_entry in (("beforeShellExecution", shell_entry), ("preToolUse", tool_entry)):
        cur_list = hooks.get(ev_key) if isinstance(hooks.get(ev_key), list) else []
        cleaned = [item for item in cur_list if not _is_ngpowers_hook_entry(item)]
        cleaned.append(new_entry)
        hooks[ev_key] = cleaned

    os.makedirs(env_dir, exist_ok=True)
    with open(hooks_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)

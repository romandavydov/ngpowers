"""IDE-specific adapters for role profiles, rules (Cursor/Windsurf/Antigravity), and entry docs."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from typing import Any, Dict, List, Optional, Tuple
import yaml

from ngpowers.cli.installer_links import (
    AGENTS_SUBDIR,
    MARKER_END,
    MARKER_START,
    _remove_dir_if_empty,
    _sync_shared_subdir,
    is_junction_or_symlink,
    remove_ngpowers_links,
    remove_single_link,
)
from ngpowers.core.config import (
    get_framework_root,
    get_project_root,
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

_HOOKS_REEXPORTS = frozenset({
    "_mcp_server_entry",
    "_read_framework_version",
    "_remove_legacy_antigravity_root_manifest",
    "_remove_managed_skills_json",
    "_sync_antigravity_discovery",
    "_clean_antigravity_discovery",
    "_is_ngpowers_hook_entry",
    "_clean_claude_hooks",
    "_sync_claude_hooks",
    "_clean_cursor_hooks",
    "_sync_cursor_hooks",
})


def __getattr__(name: str) -> Any:
    if name in _HOOKS_REEXPORTS:
        from ngpowers.cli import installer_hooks
        return getattr(installer_hooks, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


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


def _render_codex_agent_toml(agent_name: str, desc: str, body: str) -> str:
    """Render a valid OpenAI Codex CLI custom agent TOML profile."""
    clean_body = body.replace("\r\n", "\n").lstrip("\n")
    escaped_body = clean_body.replace("\\", "\\\\").replace('"""', '\\"\\"\\"')
    if escaped_body and not escaped_body.endswith("\n"):
        escaped_body += "\n"
    return (
        f"name = {json.dumps(agent_name, ensure_ascii=False)}\n"
        f"description = {json.dumps(desc, ensure_ascii=False)}\n"
        f'developer_instructions = """\n{escaped_body}"""\n'
    )


def _render_agent_profile_for_env(raw_text: str, filename: str, env_key: Optional[str] = None) -> str:
    """Adapt agent YAML frontmatter for target IDE conventions while keeping source markdown untouched."""
    if env_key not in ("antigravity", "opencode", "codex"):
        return raw_text

    meta, body = _parse_agent_markdown(raw_text, filename)
    agent_name = str(meta.get("name") or os.path.splitext(filename)[0]).strip()
    desc = str(meta.get("description") or agent_name).strip()

    if env_key == "codex":
        return _render_codex_agent_toml(agent_name, desc, body)

    if env_key == "opencode":
        header_payload = {
            "name": agent_name,
            "description": desc,
            "mode": "subagent",
        }
        fm_yaml = yaml.safe_dump(
            header_payload,
            default_flow_style=False,
            allow_unicode=True,
            sort_keys=False,
            width=4096,
        ).rstrip()
        clean_body = body.lstrip("\r\n")
        if clean_body and not clean_body.endswith("\n"):
            clean_body += "\n"
        if clean_body:
            return f"---\n{fm_yaml}\n---\n\n{clean_body}"
        return f"---\n{fm_yaml}\n---\n"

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
    """Copy or adapt NGPowers-managed role profiles (`ngpowers-*.md`), preserving custom user agent files."""
    selected_files = list(agent_files) if agent_files is not None else _discover_framework_agents(ngpowers_root)
    if not selected_files:
        return []

    if is_junction_or_symlink(agents_dst_dir):
        remove_single_link(agents_dst_dir)

    os.makedirs(agents_dst_dir, exist_ok=True)
    effective_env = env_key
    if effective_env is None:
        parent_name = os.path.basename(os.path.dirname(os.path.abspath(agents_dst_dir))).lower()
        if parent_name == ".agents":
            effective_env = "antigravity"
        elif parent_name == ".opencode":
            effective_env = "opencode"
        elif parent_name == ".codex":
            effective_env = "codex"

    target_name_map = {
        fn: (f"{os.path.splitext(fn)[0]}.toml" if effective_env == "codex" else fn)
        for fn in selected_files
    }
    active_set = set(target_name_map.values())
    stale_candidates = set(prev_managed_agents or []) - active_set
    for existing in list(os.listdir(agents_dst_dir)):
        if existing.startswith("ngpowers-") and existing.endswith((".md", ".toml")) and existing not in active_set:
            stale_candidates.add(existing)

    for stale_name in stale_candidates:
        stale_path = os.path.join(agents_dst_dir, stale_name)
        if os.path.lexists(stale_path):
            remove_single_link(stale_path)

    agents_src = os.path.join(ngpowers_root, AGENTS_SUBDIR)
    installed: List[str] = []
    for fn in selected_files:
        src = os.path.join(agents_src, fn)
        if not os.path.isfile(src):
            continue
        dst_name = target_name_map[fn]
        dst = os.path.join(agents_dst_dir, dst_name)
        if is_junction_or_symlink(dst):
            remove_single_link(dst)
        if effective_env in ("antigravity", "opencode", "codex"):
            with open(src, "r", encoding="utf-8") as sf:
                raw_text = sf.read()
            rendered = _render_agent_profile_for_env(raw_text, fn, env_key=effective_env)
            with open(dst, "w", encoding="utf-8", newline="\n") as df:
                df.write(rendered)
        else:
            shutil.copy2(src, dst)
        installed.append(dst_name)
    return installed


def _remove_managed_agents(agents_dst_dir: str, managed_agents: Optional[set] = None) -> None:
    """Remove only NGPowers-managed agent profiles from `agents_dst_dir`, preserving user agents."""
    if not os.path.lexists(agents_dst_dir) and not is_junction_or_symlink(agents_dst_dir):
        return
    if is_junction_or_symlink(agents_dst_dir):
        remove_single_link(agents_dst_dir)
        return
    if not os.path.isdir(agents_dst_dir):
        return

    managed_set = set(managed_agents or ())
    for item in list(os.listdir(agents_dst_dir)):
        if item in managed_set or (item.startswith("ngpowers-") and item.endswith((".md", ".toml"))):
            remove_single_link(os.path.join(agents_dst_dir, item))
    _remove_dir_if_empty(agents_dst_dir)


def _group_component_rows(comps: Dict[str, Any]) -> List[Tuple[str, str, str, str]]:
    """Build component routing rows, grouping prefix-similar components when len(comps) > 8."""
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


def render_entry_doc_block(
    project_root: str,
    cfg: Dict[str, Any],
    profile: Dict[str, Any],
    doc_rel: str = "",
) -> str:
    """Render deterministic Requirement -> Component -> Verify routing block with portable relative links."""
    base_root = os.path.abspath(project_root or get_project_root())
    doc_dir = os.path.dirname(os.path.join(base_root, doc_rel)) if doc_rel else base_root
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
    rules_link = os.path.relpath(os.path.join(base_root, rules_ref), doc_dir).replace("\\", "/")
    team_skill_link = os.path.relpath(os.path.join(base_root, team_skill_ref), doc_dir).replace("\\", "/")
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
        f"- **Rules & Gates:** [{rules_ref}]({rules_link})",
        "",
        "### Multi-Role & Parallel Execution Policy (Always-On)",
        "",
        f"- **Mode:** {mode_hint}. See [{team_skill_ref}]({team_skill_link}) and `{agents_ref}` (`ngpowers-*.md`).",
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
    """Remove the managed NGPowers marker block from document content."""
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
    """Sync `.cursor/rules` as a real dir with `.cursor/rules/ngpowers` link and local `ngpowers.mdc` copy."""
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


def _sync_windsurf_rules(
    env_dir: str,
    ngpowers_root: str,
    ensure_ngpowers_link: bool = True,
    materialize_copies: bool = False,
) -> None:
    """Ensure `.windsurf/rules` is a real directory and mount `.windsurf/rules/ngpowers` safely."""
    rules_dir = os.path.join(env_dir, "rules")
    if is_junction_or_symlink(rules_dir):
        remove_single_link(rules_dir)
    os.makedirs(rules_dir, exist_ok=True)

    if ensure_ngpowers_link:
        src_ng_sub = os.path.join(ngpowers_root, "rules", "ngpowers")
        dst_ng_sub = os.path.join(rules_dir, "ngpowers")
        if os.path.isdir(src_ng_sub):
            _sync_shared_subdir(src_ng_sub, dst_ng_sub, materialize_copies=materialize_copies)


def _cleanup_windsurf_rules(env_dir: str, ngpowers_root: str) -> None:
    """Safely clean NGPowers links and managed ngpowers.md from `.windsurf/rules`."""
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
    rule_md = os.path.join(rules_dir, "ngpowers.md")
    if is_junction_or_symlink(rule_md):
        remove_single_link(rule_md)
    elif os.path.isfile(rule_md):
        strip_entry_doc(rule_md)

    _remove_dir_if_empty(rules_dir)


def _sync_antigravity_rules(
    env_dir: str,
    ngpowers_root: str,
    include_cursor_mdc: bool = False,
    materialize_copies: bool = False,
) -> None:
    """Sync `.agents/rules` as a real directory containing `.agents/rules/ngpowers/`."""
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


def upsert_entry_doc(doc_path: str, block: str) -> None:
    """Idempotently insert or update the NGPowers managed block without disturbing user content."""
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
    """Remove only the managed NGPowers marker block from an IDE entry document."""
    if is_junction_or_symlink(doc_path):
        remove_single_link(doc_path)
        return
    if _is_framework_symlink_escape(doc_path):
        return
    if not os.path.isfile(doc_path):
        return
    with open(doc_path, "r", encoding="utf-8", errors="ignore") as f:
        content = f.read()
    if MARKER_START not in content:
        return
    updated = _strip_marker_block(content)
    if updated:
        with open(doc_path, "w", encoding="utf-8") as f:
            f.write(updated + "\n")
    else:
        try:
            os.unlink(doc_path)
        except OSError:
            pass

#!/usr/bin/env python3
"""
install_agent_env.py - NGPowers v2.0 Adaptive Multi-IDE Lifecycle Manager.
Supports:
- 7-step interactive wizard (`init` / `reconfigure`) & non-interactive CI `--preset` mode
- `install_scope`: project | global (controlled by NGPOWERS_HOME, defaulting to ~/.ngpowers)
- Selective per-skill Directory Junctions preserving custom user skills
- Auto-cleanup on update/reconfigure/uninstall using .ngpowers/.installed_manifest.json
- Managed entry-point routing blocks (MARKER_START..MARKER_END) in IDE root docs
- Profile-scoped .vscode/mcp.json (`--profile pdlc|pslc|e2e`)
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple
import yaml

_script_dir = os.path.dirname(os.path.realpath(__file__))
if _script_dir not in sys.path:
    sys.path.insert(0, _script_dir)

from load_config import (
    bootstrap_framework_paths,
    discover_split_workspace_roots,
    get_framework_root,
    get_framework_version,
    get_project_root,
    inspect_testing_tier_path,
    load_config,
    load_profile,
    resolve_config_path,
    resolve_testing_tiers,
)
from profile_manager import (
    PRESETS,
    apply_preset,
    detect_repo_profile,
    resolve_agent_roster,
    resolve_enabled_skills,
    resolve_mcp_profile,
    resolve_skill_dependencies,
    save_profile,
)

bootstrap_framework_paths()

SUPPORTED_ENVS: Dict[str, Dict[str, str]] = {
    "cursor": {
        "dir": ".cursor",
        "doc": ".cursor/rules/ngpowers.mdc",
        "label": "Cursor IDE",
    },
    "antigravity": {
        "dir": ".agents",
        "doc": "GEMINI.md",
        "label": "Google Antigravity / Gemini",
    },
    "claude": {
        "dir": ".claude",
        "doc": "CLAUDE.md",
        "label": "Claude Code",
    },
    "windsurf": {
        "dir": ".windsurf",
        "doc": ".windsurfrules",
        "label": "Windsurf (Cascade)",
    },
    "opencode": {
        "dir": ".opencode",
        "doc": "AGENTS.md",
        "label": "OpenCode / Codex CLI",
    },
    "qwen": {
        "dir": ".qwen",
        "doc": "QWEN.md",
        "label": "Qwen Code",
    },
    "vscode": {
        "dir": ".vscode",
        "doc": ".vscode/mcp.json",
        "label": "VS Code / Continue / Roo Code",
    },
    "gigacode": {
        "dir": ".gigacode",
        "doc": "GIGACODE.md",
        "label": "GigaCode IDE (Optional)",
    },
}

SHARED_SUBDIRS = ["templates", "rules", "scripts"]
SUBDIRS_TO_LINK = ["skills", "templates", "rules", "scripts"]
NATIVE_AGENT_ENVS = ("claude", "cursor", "opencode", "antigravity", "gigacode")
AGENTS_SUBDIR = "agents"
MARKER_START = "<!-- NGPowers Rules Start -->"
MARKER_END = "<!-- NGPowers Rules End -->"
MANAGED_SKILL_MARKER = ".ngpowers_managed"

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


def get_ngpowers_home() -> str:
    env_home = os.environ.get("NGPOWERS_HOME")
    if env_home:
        return os.path.abspath(env_home)
    return os.path.abspath(os.path.join(os.path.expanduser("~"), ".ngpowers"))


def is_junction_or_symlink(path: str) -> bool:
    """Returns True if path is a Windows Directory Junction or POSIX/Windows symbolic link."""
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


def _is_managed_skill_copy(path: str) -> bool:
    """Return True if path is a real materialized NGPowers skill directory (not a junction/symlink)."""
    return (
        os.path.isdir(path)
        and not is_junction_or_symlink(path)
        and os.path.isfile(os.path.join(path, MANAGED_SKILL_MARKER))
    )


def remove_single_link(link_path: str) -> None:
    """Safely removes a single Directory Junction, symlink, or copied dir/file without deleting targets."""
    if is_junction_or_symlink(link_path):
        try:
            os.unlink(link_path)
            return
        except OSError:
            try:
                os.rmdir(link_path)
                return
            except OSError:
                return
    if os.path.isfile(link_path):
        try:
            os.unlink(link_path)
        except OSError:
            pass
    elif os.path.isdir(link_path):
        try:
            shutil.rmtree(link_path, ignore_errors=True)
        except OSError:
            pass


def _remove_dir_if_empty(dir_path: str) -> None:
    """Removes a real directory only when it is completely empty (preserves user files and junctions)."""
    if os.path.isdir(dir_path) and not is_junction_or_symlink(dir_path):
        try:
            if not os.listdir(dir_path):
                os.rmdir(dir_path)
        except OSError:
            pass


def _has_non_framework_entries(dst_dir: str, src_dir: str) -> bool:
    """Return True if dst_dir contains custom files/dirs not present in framework src_dir."""
    for root, dirs, files in os.walk(dst_dir):
        if is_junction_or_symlink(root):
            dirs[:] = []
            continue
        rel_root = os.path.relpath(root, dst_dir)
        src_root = src_dir if rel_root == "." else os.path.join(src_dir, rel_root)
        if not os.path.isdir(src_root):
            return True
        kept_dirs: List[str] = []
        for d in dirs:
            d_dst = os.path.join(root, d)
            if not os.path.exists(os.path.join(src_root, d)):
                return True
            if not is_junction_or_symlink(d_dst):
                kept_dirs.append(d)
        dirs[:] = kept_dirs
        for fn in files:
            if not os.path.isfile(os.path.join(src_root, fn)):
                return True
    return False


def _safe_replace_dir_with_junction(src_path: str, dst_path: str) -> None:
    """Safely remove an unlinked framework directory (unlinking nested junctions first) and mount a junction."""
    if os.path.isdir(dst_path) and not is_junction_or_symlink(dst_path):
        for root_walk, dirs_walk, _ in os.walk(dst_path):
            kept: List[str] = []
            for d_name in dirs_walk:
                cand = os.path.join(root_walk, d_name)
                if is_junction_or_symlink(cand):
                    remove_single_link(cand)
                else:
                    kept.append(d_name)
            dirs_walk[:] = kept
        shutil.rmtree(dst_path, ignore_errors=True)
    create_symlink(src_path, dst_path, is_dir=True)


def _sync_shared_subdir(src_path: str, dst_path: str) -> None:
    """
    Syncs a framework shared directory (`templates`, `rules`, `scripts`) as a Directory Junction / symlink.
    Cleanly replaces legacy v1.0 unlinked directory copies that hold no user-custom files.
    """
    if not os.path.exists(src_path):
        return
    if os.path.isdir(dst_path) and not is_junction_or_symlink(dst_path):
        if not _has_non_framework_entries(dst_path, src_path):
            _safe_replace_dir_with_junction(src_path, dst_path)
            return
    create_symlink(src_path, dst_path, is_dir=True)


_SKILL_REL_DEP_RE = re.compile(
    r"\[[^\]]+\]\(\.\./(ngpowers-[a-z0-9-]+)/(?:SKILL\.md|references/|scripts/)"
)
_REQUIRED_SECURITY_CARDS = ("INDEX.md", "go.md", "js-ts-react.md", "qa.md")
_REQUIRED_TEMPLATES = (
    "specs_topology.md",
    "capability_spec.md",
    "subtask_spec.md",
    "walkthrough.md",
    "service_spec.md",
    "prd.md",
    "task.md",
)


def _collect_missing_skill_deps(skills_dir: str, ngpowers_root: str) -> List[str]:
    """Find missing sibling `ngpowers-*` skills via frontmatter depends_on, catalog.yml, and relative links."""
    if not os.path.isdir(skills_dir):
        return []
    installed = {
        entry
        for entry in os.listdir(skills_dir)
        if os.path.isdir(os.path.join(skills_dir, entry)) and entry.startswith("ngpowers-")
    }
    if not installed:
        return []

    fw_skills_dir = os.path.join(ngpowers_root, "skills")
    try:
        from profile_manager import load_skill_catalog, parse_skill_frontmatter
        catalog = load_skill_catalog(ngpowers_root) or {}
    except Exception:
        catalog = {}
        parse_skill_frontmatter = None  # type: ignore[assignment]

    missing: List[str] = []
    seen_missing: set[str] = set()
    queue = sorted(installed)
    visited = set(installed)

    while queue:
        cur = queue.pop(0)
        cur_md = os.path.join(skills_dir, cur, "SKILL.md")
        if not os.path.isfile(cur_md):
            cur_md = os.path.join(fw_skills_dir, cur, "SKILL.md")

        deps: set[str] = set()
        # 1. Catalog depends_on
        cat_meta = catalog.get(cur) if isinstance(catalog, dict) else None
        if isinstance(cat_meta, dict):
            for d in (cat_meta.get("depends_on") or []):
                if isinstance(d, str) and d.strip():
                    deps.add(d.strip())

        if os.path.isfile(cur_md):
            # 2. Frontmatter depends_on
            if parse_skill_frontmatter is not None:
                fm = parse_skill_frontmatter(cur_md)
                for d in (fm.get("depends_on") or []):
                    if isinstance(d, str) and d.strip():
                        deps.add(d.strip())
            # 3. Relative markdown links
            try:
                with open(cur_md, "r", encoding="utf-8", errors="replace") as f:
                    txt = f.read()
                stripped = re.sub(r"```.*?```", "", txt, flags=re.DOTALL)
                for d in _SKILL_REL_DEP_RE.findall(stripped):
                    deps.add(d)
            except OSError:
                pass

        for dep in sorted(deps):
            if dep == cur:
                continue
            dep_fw_dir = os.path.join(fw_skills_dir, dep)
            if not os.path.isdir(dep_fw_dir):
                continue
            dep_dst_dir = os.path.join(skills_dir, dep)
            if not (os.path.isdir(dep_dst_dir) and os.path.isfile(os.path.join(dep_dst_dir, "SKILL.md"))):
                if dep not in seen_missing:
                    seen_missing.add(dep)
                    missing.append(dep)
            if dep not in visited:
                visited.add(dep)
                queue.append(dep)
    return sorted(missing)


def _mount_single_skill(
    skills_dst_dir: str,
    skill_name: str,
    ngpowers_root: str,
    materialize_copies: bool = False,
) -> bool:
    """Mount or materialize one NGPowers skill directory into `skills_dst_dir`."""
    src = os.path.join(ngpowers_root, "skills", skill_name)
    dst = os.path.join(skills_dst_dir, skill_name)
    if not os.path.isdir(src):
        return False
    os.makedirs(skills_dst_dir, exist_ok=True)
    if materialize_copies:
        if is_junction_or_symlink(dst):
            remove_single_link(dst)
        elif os.path.isdir(dst) and (_is_managed_skill_copy(dst) or skill_name.startswith("ngpowers-")):
            shutil.rmtree(dst, ignore_errors=True)
        elif os.path.lexists(dst):
            remove_single_link(dst)
        shutil.copytree(
            src,
            dst,
            ignore=shutil.ignore_patterns(".ngpowers", "__pycache__", "*.pyc"),
        )
        with open(os.path.join(dst, MANAGED_SKILL_MARKER), "w", encoding="utf-8") as mf:
            json.dump({"managed_by": "ngpowers", "skill": skill_name}, mf)
    else:
        if _is_managed_skill_copy(dst):
            shutil.rmtree(dst, ignore_errors=True)
        create_symlink(src, dst, is_dir=True)
    return True


def _verify_and_repair_env_integrity(
    env_dir: str,
    ngpowers_root: str,
    materialize_copies: bool = False,
    check_templates: bool = True,
) -> Dict[str, Any]:
    """
    Verify integrity of `templates/security` junctions and dependent skills (e.g. `ngpowers-agent-team`),
    repairing broken or missing links automatically.
    """
    repaired: List[str] = []
    warnings: List[str] = []

    if check_templates:
        src_tpl = os.path.join(ngpowers_root, "templates")
        dst_tpl = os.path.join(env_dir, "templates")
        src_sec = os.path.join(src_tpl, "security")
        dst_sec = os.path.join(dst_tpl, "security")
        sec_ok = os.path.isdir(dst_sec) and all(
            os.path.isfile(os.path.join(dst_sec, card)) for card in _REQUIRED_SECURITY_CARDS
        )
        missing_tpls = [
            tpl for tpl in _REQUIRED_TEMPLATES
            if os.path.isfile(os.path.join(src_tpl, tpl)) and not os.path.isfile(os.path.join(dst_tpl, tpl))
        ]
        if (not sec_ok and os.path.isdir(src_sec)) or missing_tpls:
            if os.path.isdir(dst_tpl) and not is_junction_or_symlink(dst_tpl) and not _has_non_framework_entries(dst_tpl, src_tpl):
                _safe_replace_dir_with_junction(src_tpl, dst_tpl)
                repaired.append(f"{dst_tpl} -> {src_tpl}")
            else:
                if not sec_ok and os.path.isdir(src_sec):
                    create_symlink(src_sec, dst_sec, is_dir=True)
                    repaired.append(f"{dst_sec} -> {src_sec}")
                for tpl in missing_tpls:
                    os.makedirs(dst_tpl, exist_ok=True)
                    shutil.copy2(os.path.join(src_tpl, tpl), os.path.join(dst_tpl, tpl))
                    repaired.append(f"template:{tpl} -> {os.path.join(dst_tpl, tpl)}")

    skills_dir = os.path.join(env_dir, "skills")
    missing_deps = _collect_missing_skill_deps(skills_dir, ngpowers_root)
    for dep in missing_deps:
        if _mount_single_skill(skills_dir, dep, ngpowers_root, materialize_copies=materialize_copies):
            repaired.append(f"skill:{dep} -> {os.path.join(skills_dir, dep)}")
        else:
            warnings.append(f"Missing dependent skill '{dep}' in {skills_dir}")

    return {"repaired": repaired, "warnings": warnings, "repaired_skills": missing_deps}


def _repair_split_workspace_roots(target_dir: str, ngpowers_root: str) -> Dict[str, Any]:
    """
    Inspect sibling code roots referenced by `*.code-workspace` or `components` outside `target_dir`.
    Repairs missing `templates/security` junctions and missing dependent skills when NGPowers skills
    are present, and reports legacy v1.0 `.agents/workflows/*.md` drift.
    """
    results: List[Dict[str, Any]] = []
    for sib in discover_split_workspace_roots(target_dir):
        if not sib.get("exists") or not (sib.get("has_agents") or sib.get("has_ngpowers")):
            continue
        sib_root = sib["root"]
        sib_repairs: List[str] = []
        sib_warnings: List[str] = []

        for env_sub in (".agents", ".ngpowers"):
            env_dir = os.path.join(sib_root, env_sub)
            if not os.path.isdir(env_dir):
                continue
            skills_dir = os.path.join(env_dir, "skills")
            has_ng_skills = os.path.isdir(skills_dir) and any(
                d.startswith("ngpowers-") for d in os.listdir(skills_dir)
            )
            if has_ng_skills:
                use_copies = env_sub == ".agents" and any(
                    _is_managed_skill_copy(os.path.join(skills_dir, d))
                    for d in os.listdir(skills_dir)
                    if d.startswith("ngpowers-")
                )
                rep = _verify_and_repair_env_integrity(
                    env_dir,
                    ngpowers_root,
                    materialize_copies=use_copies,
                    check_templates=True,
                )
                sib_repairs.extend(rep["repaired"])
                sib_warnings.extend(rep["warnings"])

            wf_dir = os.path.join(env_dir, "workflows")
            if os.path.isdir(wf_dir) and not is_junction_or_symlink(wf_dir):
                legacy_mds = sorted(fn for fn in os.listdir(wf_dir) if fn.endswith(".md"))
                if legacy_mds:
                    sib_warnings.append(
                        f"Legacy v1.0 workflows in {wf_dir}: {', '.join(legacy_mds)}"
                    )

        results.append({
            "root": sib_root,
            "sources": sib.get("sources", []),
            "repaired": sib_repairs,
            "warnings": sib_warnings,
        })
    return {"checked_roots": results}


def create_symlink(target_path: str, link_path: str, is_dir: bool = False) -> None:
    """Creates a Directory Junction (Windows) or symlink (POSIX) without file hardlinks."""
    target_path = os.path.normpath(os.path.abspath(target_path))
    link_path = os.path.normpath(os.path.abspath(link_path))

    if os.path.normcase(target_path) == os.path.normcase(link_path):
        return

    if os.path.lexists(link_path) or is_junction_or_symlink(link_path):
        if is_junction_or_symlink(link_path):
            remove_single_link(link_path)
        elif is_dir and os.path.isdir(link_path):
            for item in os.listdir(target_path):
                s_item = os.path.join(target_path, item)
                d_item = os.path.join(link_path, item)
                create_symlink(s_item, d_item, is_dir=os.path.isdir(s_item))
            return
        else:
            try:
                os.unlink(link_path)
            except OSError:
                return

    os.makedirs(os.path.dirname(link_path), exist_ok=True)
    if sys.platform == "win32":
        if is_dir:
            res = subprocess.run(
                ["cmd", "/c", "mklink", "/J", link_path, target_path],
                shell=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if res.returncode != 0:
                shutil.copytree(target_path, link_path, dirs_exist_ok=True)
        else:
            try:
                os.symlink(target_path, link_path, target_is_directory=False)
            except OSError:
                shutil.copy2(target_path, link_path)
    else:
        os.symlink(target_path, link_path, target_is_directory=is_dir)


def ensure_editable_cli(framework_root: str) -> bool:
    pyproject_path = os.path.join(framework_root, "pyproject.toml")
    if not os.path.exists(pyproject_path):
        return False
    cmd = [
        sys.executable, "-m", "pip", "install",
        "--no-build-isolation", "--no-deps", "--quiet", "-e", framework_root,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return res.returncode == 0


def auto_discover_envs(target_dir: str) -> List[str]:
    detected = []
    for env_key, info in SUPPORTED_ENVS.items():
        if os.path.exists(os.path.join(target_dir, info["dir"])):
            detected.append(env_key)
    return detected or ["antigravity"]


def _sync_selective_skills(
    skills_dst_dir: str,
    enabled_skills: List[str],
    prev_managed: List[str],
    ngpowers_root: str,
    materialize_copies: bool = False,
) -> List[str]:
    """
    Mounts ONLY enabled NGPowers skills into a real `skills_dst_dir` via per-skill junctions
    or materialized real directory copies (for Antigravity on Windows), auto-cleans disabled
    skills, and never touches user custom skills.
    """
    # Upgrade legacy whole-directory skills junction into a real container directory
    if is_junction_or_symlink(skills_dst_dir):
        remove_single_link(skills_dst_dir)

    os.makedirs(skills_dst_dir, exist_ok=True)

    enabled_set = set(enabled_skills)
    for stale_name in set(prev_managed) - enabled_set:
        stale_path = os.path.join(skills_dst_dir, stale_name)
        if is_junction_or_symlink(stale_path):
            remove_single_link(stale_path)
        elif _is_managed_skill_copy(stale_path) or (stale_name.startswith("ngpowers-") and os.path.isdir(stale_path)):
            shutil.rmtree(stale_path, ignore_errors=True)

    # Also clean disabled ngpowers-* junctions or managed copies left inside skills_dst_dir
    for existing in list(os.listdir(skills_dst_dir)):
        if existing.startswith("ngpowers-") and existing not in enabled_set:
            p = os.path.join(skills_dst_dir, existing)
            if is_junction_or_symlink(p):
                remove_single_link(p)
            elif _is_managed_skill_copy(p):
                shutil.rmtree(p, ignore_errors=True)

    mounted = []
    for skill_name in enabled_skills:
        src = os.path.join(ngpowers_root, "skills", skill_name)
        dst = os.path.join(skills_dst_dir, skill_name)
        if not os.path.isdir(src):
            continue
        if materialize_copies:
            # Unlink junction BEFORE copying; never call rmtree on a junction target
            if is_junction_or_symlink(dst):
                remove_single_link(dst)
            elif os.path.isdir(dst) and (_is_managed_skill_copy(dst) or skill_name.startswith("ngpowers-")):
                shutil.rmtree(dst, ignore_errors=True)
            elif os.path.lexists(dst):
                remove_single_link(dst)
            shutil.copytree(
                src,
                dst,
                ignore=shutil.ignore_patterns(".ngpowers", "__pycache__", "*.pyc"),
            )
            with open(os.path.join(dst, MANAGED_SKILL_MARKER), "w", encoding="utf-8") as mf:
                json.dump({"managed_by": "ngpowers", "skill": skill_name}, mf)
        else:
            if _is_managed_skill_copy(dst):
                shutil.rmtree(dst, ignore_errors=True)
            create_symlink(src, dst, is_dir=True)
        mounted.append(skill_name)
    return mounted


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
        f"- **Profile:** `lifecycle_scope={scope}` | `pdlc_depth={depth}` | `pslc_autonomy={autonomy}` | `org_mode={org_mode}`",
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
) -> Optional[str]:
    """
    Ensure .cursor/rules is a real project-local directory (safely unlinking any legacy junction
    without touching its target), link .cursor/rules/ngpowers -> FRAMEWORK_ROOT/rules/ngpowers,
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
            create_symlink(src_ng_sub, dst_ng_sub, is_dir=True)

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


def _load_manifest(ngpowers_dir: str) -> Dict[str, Any]:
    path = os.path.join(ngpowers_dir, ".installed_manifest.json")
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def _save_manifest(ngpowers_dir: str, manifest: Dict[str, Any]) -> None:
    path = os.path.join(ngpowers_dir, ".installed_manifest.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)


def run_interactive_wizard(target_dir: str) -> Dict[str, Any]:
    """7-step adaptive interactive setup wizard ('what is needed & how strictly')."""
    detected = detect_repo_profile(target_dir)
    print("\n=== NGPowers v2.0 Interactive Installer ===")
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

    print("\nStep 3 - Install Scope & Team Size:")
    inst_scope = {"1": "project", "2": "global"}.get(ask("  Install scope (1=project, 2=global)", "1"), "project")
    org_mode = {"1": "solo", "2": "small_team", "3": "platform_enabling"}.get(
        ask("  Org profile (1=solo, 2=small_team, 3=platform_enabling)", "2"), "small_team"
    )

    print("\nStep 4 - Stacks, Addons & Specs Topology:")
    default_stacks = ",".join(detected["detected_stacks"])
    raw_stacks = ask("  Stacks (comma-separated)", default_stacks)
    stacks = [s.strip() for s in raw_stacks.split(",") if s.strip()]
    raw_addons = ask("  Optional addons (comma-separated, if any)", "")
    addons = [a.strip() for a in raw_addons.split(",") if a.strip()]

    print("\nStep 5 - Target IDEs & Base Branch:")
    default_ides = ",".join(detected["detected_ides"] or ["antigravity"])
    raw_ides = ask(f"  IDEs ({', '.join(SUPPORTED_ENVS)})", default_ides)
    ides = [i.strip() for i in raw_ides.split(",") if i.strip() in SUPPORTED_ENVS] or ["antigravity"]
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
            from observability_connectors import detect_observability_hints
            obs_hints = detect_observability_hints(target_dir)
        except Exception:
            obs_hints = {}
        detected_obs_names = [k for k in ("prometheus", "grafana", "loki") if (obs_hints.get(k) or {}).get("detected")]
        print("\nStep 7 - Product Owner Context & Observability (Optional, auto-detected):")
        if detected_obs_names:
            print(f"  [Auto-detected observability hints]: {', '.join(detected_obs_names)}")
        init_product_ctx = ask("  Create docs/product/product_context.md if missing? (y/n)", "y").lower().startswith("y")
        want_obs = ask(
            "  Connect read-only Observability (Prometheus / Grafana / Loki) for PO & SRE? (y/n)",
            "y" if detected_obs_names else "n",
        ).lower().startswith("y")
        if want_obs:
            p_url = ask("    Prometheus / VictoriaMetrics URL (Enter to skip)", (obs_hints.get("prometheus") or {}).get("url_hint", ""))
            g_url = ask("    Grafana URL (Enter to skip)", (obs_hints.get("grafana") or {}).get("url_hint", ""))
            g_tok = ask("    Grafana token ENV var name", "GRAFANA_API_TOKEN") if g_url else "GRAFANA_API_TOKEN"
            l_url = ask("    Loki URL (Enter to skip)", (obs_hints.get("loki") or {}).get("url_hint", ""))
            obs_setup = {
                "prometheus_url": p_url,
                "grafana_url": g_url,
                "grafana_token_env": g_tok,
                "loki_url": l_url,
                "skip_observability": not (p_url or g_url or l_url),
            }
        else:
            obs_setup = {"skip_observability": True}

    return {
        "install_scope": inst_scope,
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


GITIGNORE_START = "# >>> NGPowers managed ignores"
GITIGNORE_END = "# <<< NGPowers managed ignores"


def _sync_managed_gitignore(target_dir: str, selected_envs: List[str]) -> None:
    """Append or refresh a managed NGPowers ignore block in target_dir/.gitignore."""
    if not os.path.isdir(os.path.join(target_dir, ".git")):
        return
    gitignore_path = os.path.join(target_dir, ".gitignore")
    existing = ""
    if os.path.isfile(gitignore_path):
        try:
            with open(gitignore_path, "r", encoding="utf-8") as f:
                existing = f.read()
        except OSError:
            existing = ""

    cleaned = re.sub(
        rf"\r?\n?{re.escape(GITIGNORE_START)}[\s\S]*?{re.escape(GITIGNORE_END)}\r?\n?",
        "\n",
        existing,
    ).rstrip()

    entries = [
        ".ngpowers/workspaces/",
        ".ngpowers/cache/",
        ".ngpowers/*.db",
        ".ngpowers/*.db-*",
        ".ngpowers/telemetry.jsonl",
        ".ngpowers/skills/",
        ".ngpowers/agents/",
        ".ngpowers/scripts/",
        ".ngpowers/rules/",
        ".ngpowers/templates/",
        ".ngpowers/.installed_manifest.json",
    ]
    for env_key in selected_envs:
        info = SUPPORTED_ENVS.get(env_key)
        if info and info.get("dir") and info["dir"] not in (".", ".github"):
            for sub in ("skills", "scripts", "rules", "templates"):
                if env_key == "cursor" and sub == "rules":
                    entries.append(".cursor/rules/ngpowers/")
                    entries.append(".cursor/rules/ngpowers.mdc")
                else:
                    entries.append(f"{info['dir']}/{sub}/")
            if env_key in NATIVE_AGENT_ENVS:
                entries.append(f"{info['dir']}/{AGENTS_SUBDIR}/ngpowers-*.md")
            if env_key == "antigravity":
                entries.append(".agents/plugins/ngpowers-mcp/")
    block = "\n".join([GITIGNORE_START] + entries + [GITIGNORE_END])
    new_content = f"{cleaned}\n\n{block}\n" if cleaned else f"{block}\n"
    with open(gitignore_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(new_content)


def _strip_managed_gitignore(target_dir: str) -> None:
    """Remove only NGPowers managed ignore entries from target_dir/.gitignore."""
    gitignore_path = os.path.join(target_dir, ".gitignore")
    if not os.path.isfile(gitignore_path):
        return
    try:
        with open(gitignore_path, "r", encoding="utf-8") as f:
            existing = f.read()
    except OSError:
        return
    if GITIGNORE_START not in existing:
        return
    cleaned = re.sub(
        rf"\r?\n?{re.escape(GITIGNORE_START)}[\s\S]*?{re.escape(GITIGNORE_END)}\r?\n?",
        "\n",
        existing,
    ).strip()
    if cleaned:
        with open(gitignore_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(cleaned + "\n")
    else:
        try:
            os.unlink(gitignore_path)
        except OSError:
            pass


def _mcp_server_entry(
    ngpowers_root: str,
    target_dir: str,
    mcp_profile: str,
    include_stdio_type: bool = False,
    mcp_mode: str = "core",
) -> Dict[str, Any]:
    """Build profile-scoped MCP server entry."""
    mode = str(mcp_mode or "core").strip().lower()
    if mode not in ("core", "compact"):
        mode = "core"
    entry: Dict[str, Any] = {
        "command": sys.executable,
        "args": [
            os.path.join(ngpowers_root, "scripts", "mcp_server.py"),
            "--profile",
            mcp_profile,
            "--mode",
            mode,
        ],
        "env": {
            "FRAMEWORK_ROOT": ngpowers_root,
            "PROJECT_ROOT": target_dir,
            "NGPOWERS_MCP_PROFILE": mcp_profile,
            "NGPOWERS_MCP_MODE": mode,
        },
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
        create_symlink(src_ng_sub, dst_ng_sub, is_dir=True)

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
    mcp_mode: str = "core",
) -> None:
    """Generate native Antigravity workspace MCP plugin manifests + hooks.json and clean legacy skills.json."""
    _remove_managed_skills_json(env_dir, ngpowers_root)
    _remove_legacy_antigravity_root_manifest(env_dir)

    plugin_dir = os.path.join(env_dir, "plugins", "ngpowers-mcp")
    os.makedirs(plugin_dir, exist_ok=True)
    plugin_meta = {
        "name": "ngpowers-mcp",
        "displayName": f"NGPowers {mcp_profile.upper()} MCP",
        "description": "Profile-scoped FastMCP server and deterministic hooks for NGPowers.",
        "version": _read_framework_version(ngpowers_root),
    }
    with open(os.path.join(plugin_dir, "plugin.json"), "w", encoding="utf-8") as f:
        json.dump(plugin_meta, f, indent=2)

    mcp_cfg_path = os.path.join(plugin_dir, "mcp_config.json")
    if str(mcp_mode or "core").strip().lower() == "off":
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
                    mcp_profile,
                    include_stdio_type=False,
                    mcp_mode=mcp_mode,
                )
            }
        }
        with open(mcp_cfg_path, "w", encoding="utf-8") as f:
            json.dump(mcp_cfg, f, indent=2)

    cfg = load_config(target_dir) or {}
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

    hooks_script = os.path.join(ngpowers_root, "scripts", "agy_hooks.py")
    py_exe = sys.executable
    if os.name == "nt":
        launcher_path = os.path.join(plugin_dir, "run_hook.cmd")
        with open(launcher_path, "w", encoding="utf-8", newline="\r\n") as f:
            f.write(f'@echo off\n"{py_exe}" "{hooks_script}" --project-root "{target_dir}" %*\n')
        cmd_prefix = "run_hook.cmd"
    else:
        launcher_path = os.path.join(plugin_dir, "run_hook.sh")
        with open(launcher_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(f'#!/usr/bin/env sh\nexec "{py_exe}" "{hooks_script}" --project-root "{target_dir}" "$@"\n')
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
    if "agy_hooks.py" in cmd or "ngpowers agy-hooks" in cmd:
        return True
    inner = entry.get("hooks")
    if isinstance(inner, list):
        return any(
            isinstance(h, dict)
            and ("agy_hooks.py" in str(h.get("command") or "") or "ngpowers agy-hooks" in str(h.get("command") or ""))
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
    org_mode: Optional[str] = None,
    agent_roster: Optional[str] = None,
    include_admin_skills: Optional[bool] = None,
) -> Dict[str, Any]:
    ngpowers_root = get_framework_root()
    target_dir = os.path.abspath(target_dir)

    existing_raw_tiers: Dict[str, Any] = {}
    raw_cfg_path = resolve_config_path(target_dir)
    if os.path.isfile(raw_cfg_path):
        try:
            with open(raw_cfg_path, "r", encoding="utf-8") as f:
                raw_cfg = yaml.safe_load(f) or {}
            if isinstance(raw_cfg, dict):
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
        selected_envs = (profile or {}).get("ides") or auto_discover_envs(target_dir)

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

    # Orthogonal ngpowers-events addon toggle (`--events on|off`)
    addons_list = [str(a).strip().lower() for a in (resolved_profile.get("addons") or []) if str(a).strip()]
    if events_toggle == "on":
        if "events" not in addons_list:
            addons_list.append("events")
    elif events_toggle == "off":
        addons_list = [a for a in addons_list if a != "events"]
    resolved_profile["addons"] = addons_list

    effective_scope = str(resolved_profile.get("install_scope", "project")).lower()
    enabled_skills = resolve_skill_dependencies(
        resolve_enabled_skills(resolved_profile, ngpowers_root),
        ngpowers_root,
    )
    mcp_profile = resolve_mcp_profile(resolved_profile)
    mcp_mode = str(resolved_profile.get("mcp_mode", "core") or "core").strip().lower()
    if mcp_mode not in ("core", "compact", "off"):
        mcp_mode = "core"
    ng_agents = resolve_agent_roster(
        resolved_profile,
        selected_envs=selected_envs,
        framework_root=ngpowers_root,
    )

    def log(msg: str) -> None:
        if not quiet:
            print(msg)

    log(f"[NGPowers Installer] Framework Root : {ngpowers_root}")
    log(f"[NGPowers Installer] Target Project : {target_dir}")
    log(f"[NGPowers Installer] Profile        : scope={effective_scope}, lifecycle={resolved_profile.get('lifecycle_scope')}, depth={resolved_profile.get('pdlc_depth')}, skills={len(enabled_skills)}")
    log(f"[NGPowers Installer] Target IDEs    : {', '.join(selected_envs)}")

    if install_cli:
        if ensure_editable_cli(ngpowers_root):
            log("[OK] Editable CLI ('ngpowers' / 'ngp') registered in Python environment.")

    try:
        from state_db import StateDB
        StateDB(os.path.join(ngpowers_dir, "state.db")).close()
    except Exception as e:
        print(f"Warning initializing state.db: {e}")

    # Link shared subdirs & selective skills inside .ngpowers/
    for sdir in SHARED_SUBDIRS:
        src_path = os.path.join(ngpowers_root, sdir)
        dst_path = os.path.join(ngpowers_dir, sdir)
        _sync_shared_subdir(src_path, dst_path)

    mounted_skills = _sync_selective_skills(
        os.path.join(ngpowers_dir, "skills"),
        enabled_skills,
        prev_managed_skills,
        ngpowers_root,
    )
    integrity_repairs: List[str] = []
    integrity_warnings: List[str] = []
    ngp_integrity = _verify_and_repair_env_integrity(
        ngpowers_dir, ngpowers_root, materialize_copies=False, check_templates=True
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

    # Remove transient wizard helper keys from saved profile
    obs_wizard_setup = (profile or {}).get("observability_setup")
    init_prod_ctx_wizard = bool((profile or {}).get("init_product_context", False))
    resolved_profile.pop("pslc_runtime", None)
    resolved_profile.pop("observability_setup", None)
    resolved_profile.pop("init_product_context", None)
    cfg_data["profile"] = dict(resolved_profile)

    config_yml = os.path.join(ngpowers_dir, "config.yml")
    with open(config_yml, "w", encoding="utf-8") as f:
        yaml.dump(cfg_data, f, default_flow_style=False, allow_unicode=True, sort_keys=False)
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
            from backlog_engine import setup_product_and_observability
            setup_product_and_observability(
                detect_only=False,
                prometheus_url=str((obs_wizard_setup or {}).get("prometheus_url", "")),
                grafana_url=str((obs_wizard_setup or {}).get("grafana_url", "")),
                grafana_token_env=str((obs_wizard_setup or {}).get("grafana_token_env", "GRAFANA_API_TOKEN")),
                loki_url=str((obs_wizard_setup or {}).get("loki_url", "")),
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
        for sdir in SHARED_SUBDIRS:
            src_path = os.path.join(ngpowers_root, sdir)
            _sync_shared_subdir(src_path, os.path.join(ng_home, sdir))
        _sync_selective_skills(os.path.join(ng_home, "skills"), enabled_skills, prev_managed_skills, ngpowers_root)
        _sync_managed_agents(
            os.path.join(ng_home, AGENTS_SUBDIR),
            ngpowers_root,
            prev_managed_agents,
            agent_files=ng_agents,
        )
        ng_home_integrity = _verify_and_repair_env_integrity(
            ng_home, ngpowers_root, materialize_copies=False, check_templates=True
        )
        integrity_repairs.extend(ng_home_integrity["repaired"])
        integrity_warnings.extend(ng_home_integrity["warnings"])
        agents_global_root = (
            os.path.join(os.path.dirname(ng_home), ".agents")
            if os.path.basename(ng_home).lower() == ".ngpowers"
            else os.path.join(ng_home, ".agents")
        )
        materialize_global_copies = "antigravity" in selected_envs and sys.platform == "win32"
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
                if env_key == "cursor" and sdir == "rules":
                    cursor_mdc_hash = _sync_cursor_rules(
                        env_dir,
                        ngpowers_root,
                        ensure_ngpowers_link=True,
                        prev_template_sha256=cursor_mdc_hash,
                    )
                    continue
                if env_key == "antigravity" and sdir == "rules":
                    _sync_antigravity_rules(
                        env_dir,
                        ngpowers_root,
                        include_cursor_mdc=("cursor" in selected_envs),
                    )
                    continue
                src_path = os.path.join(ngpowers_root, sdir)
                _sync_shared_subdir(src_path, os.path.join(env_dir, sdir))

            materialize_copies = env_key == "antigravity" and sys.platform == "win32"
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

            if env_key == "antigravity":
                _sync_antigravity_discovery(
                    env_dir,
                    target_dir,
                    ngpowers_root,
                    mounted_skills,
                    mcp_profile,
                    mcp_mode=mcp_mode,
                )
            elif env_key == "claude":
                _sync_claude_hooks(env_dir, target_dir, ngpowers_root)
            elif env_key == "cursor":
                _sync_cursor_hooks(env_dir, target_dir, ngpowers_root)

            mode_label = (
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
        "managed_envs": list(selected_envs),
        "managed_skills": mounted_skills,
        "managed_agents": mounted_agents,
        "managed_docs": managed_docs,
        "mcp_profile": mcp_profile,
        "mcp_mode": mcp_mode,
    }
    if cursor_mdc_hash:
        manifest_payload["cursor_mdc_template_sha256"] = cursor_mdc_hash
    _save_manifest(ngpowers_dir, manifest_payload)

    # Setup Git pre-commit hooks
    try:
        from setup_hooks import install_git_hook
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
                changed_mcp = True
        if os.path.isfile(mcp_json_path) and changed_mcp:
            with open(mcp_json_path, "w", encoding="utf-8") as f:
                json.dump(mcp_config, f, indent=2)
        log("[OK] MCP disabled (mcp_mode=off, pure CLI mode).")
    else:
        os.makedirs(os.path.dirname(mcp_json_path), exist_ok=True)
        if not isinstance(mcp_config.get("mcpServers"), dict):
            mcp_config["mcpServers"] = {}
        if not isinstance(mcp_config.get("servers"), dict):
            mcp_config["servers"] = {}
        mcp_config["mcpServers"]["ngpowers-triage"] = _mcp_server_entry(ngpowers_root, target_dir, mcp_profile, include_stdio_type=False, mcp_mode=mcp_mode)
        mcp_config["servers"]["ngpowers-triage"] = _mcp_server_entry(ngpowers_root, target_dir, mcp_profile, include_stdio_type=True, mcp_mode=mcp_mode)
        with open(mcp_json_path, "w", encoding="utf-8") as f:
            json.dump(mcp_config, f, indent=2)
        log(f"[OK] Profile-scoped MCP config generated at .vscode/mcp.json (--profile {mcp_profile}, --mode {mcp_mode})")

    pslc_onboard_res = None
    if lifecycle_eff in ("pslc", "e2e"):
        try:
            from pslc_onboard import check_pslc_completeness, run_pslc_onboard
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

    split_integrity = _repair_split_workspace_roots(target_dir, ngpowers_root)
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
        "mcp_profile": mcp_profile,
        "enabled_skills": mounted_skills,
        "installed_agents": mounted_agents,
        "installed_envs": selected_envs,
        "integrity_repairs": integrity_repairs,
        "integrity_warnings": integrity_warnings,
        "split_workspace_integrity": split_integrity,
    }
    if pslc_onboard_res is not None:
        out_res["pslc_onboard"] = pslc_onboard_res
    if tiers_verification:
        out_res["testing_tiers_verification"] = tiers_verification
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
        with open(cfg_path, "w", encoding="utf-8") as f:
            yaml.dump(cfg_data, f, default_flow_style=False, allow_unicode=True, sort_keys=False)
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


def remove_ngpowers_links(link_path: str, src_path: str, managed_names: Optional[set] = None) -> None:
    link_path = os.path.normpath(os.path.abspath(link_path))
    src_path = os.path.normpath(os.path.abspath(src_path))
    if not os.path.lexists(link_path) and not is_junction_or_symlink(link_path):
        return

    if is_junction_or_symlink(link_path):
        remove_single_link(link_path)
        return

    if _is_managed_skill_copy(link_path):
        shutil.rmtree(link_path, ignore_errors=True)
        return

    if os.path.isfile(link_path):
        remove_single_link(link_path)
        return

    if os.path.isdir(link_path):
        ng_items = set(os.listdir(src_path)) if os.path.exists(src_path) and os.path.isdir(src_path) else set()
        managed_set = set(managed_names) if managed_names else set()
        ng_items |= managed_set
        for item in list(os.listdir(link_path)):
            item_path = os.path.join(link_path, item)
            if _is_managed_skill_copy(item_path):
                shutil.rmtree(item_path, ignore_errors=True)
                continue
            if (
                item in managed_set
                and item.startswith("ngpowers-")
                and os.path.isdir(item_path)
                and not is_junction_or_symlink(item_path)
            ):
                shutil.rmtree(item_path, ignore_errors=True)
                continue
            if item.startswith("ngpowers-") or item in ng_items:
                item_src = os.path.join(src_path, item)
                remove_ngpowers_links(item_path, item_src, managed_names=managed_names)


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
    parser = argparse.ArgumentParser(description="NGPowers v2.0 Adaptive Multi-IDE Lifecycle Manager.")
    parser.add_argument("action", choices=["install", "init", "reconfigure", "update", "uninstall"], default="install", nargs="?")
    parser.add_argument("--dir", "--target", dest="dir", default=".", help="Target project directory")
    parser.add_argument("--env", "--agent", dest="env", nargs="*", choices=list(SUPPORTED_ENVS.keys()) + ["all"], help="Target IDE environments")
    parser.add_argument("--preset", default=None, choices=sorted(PRESETS.keys()), help="Quick modular preset")
    parser.add_argument("--scope", choices=["project", "global"], default=None, help="Install scope: project or global")
    parser.add_argument("--interactive", action="store_true", help="Launch 7-step interactive setup wizard")
    parser.add_argument("--non-interactive", action="store_true", help="Disable prompts for CI/automation")
    parser.add_argument("--quiet", action="store_true", help="Minimal installer output")
    parser.add_argument("--init", action="store_true", help="Alias for action=init")
    parser.add_argument("--reconfigure", action="store_true", help="Alias for action=reconfigure")
    parser.add_argument("--update", action="store_true", help="Alias for action=update")
    parser.add_argument("--uninstall", action="store_true", help="Alias for action=uninstall")
    parser.add_argument("--cli", action="store_true", default=True, help="Register editable CLI (default: True)")
    parser.add_argument("--no-cli", dest="cli", action="store_false", help="Skip pip editable CLI registration")
    parser.add_argument("--onboard-pslc", action="store_true", help="Automatically run AI-PSLC operational onboarding for pslc/e2e profiles")
    parser.add_argument("--events", choices=["on", "off"], default=None, help="Enable or disable the orthogonal ngpowers-events addon")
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
        v is not None for v in (args.org_mode, args.agent_roster, args.include_admin_skills)
    )
    wizard_profile = None
    use_wizard = (
        (args.interactive or (action in ("init", "reconfigure") and not has_explicit_override))
        and not args.non_interactive
        and not args.preset
        and not args.events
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
            org_mode=args.org_mode,
            agent_roster=args.agent_roster,
            include_admin_skills=args.include_admin_skills,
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
            interactive=(sys.stdin.isatty() and not args.non_interactive and not args.quiet),
        )
    else:
        res = uninstall_ngpowers(target_dir)

    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

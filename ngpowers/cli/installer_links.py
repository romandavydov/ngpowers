"""Junction/symlink creation, managed skill mounting, manifests, and gitignore helpers."""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ngpowers.cli.profile_manager import resolve_skill_dependencies
from ngpowers.core.config import (
    discover_split_workspace_roots,
    get_framework_root,
    is_junction_or_symlink,
)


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

SHARED_SUBDIRS = ["templates", "rules"]

SUBDIRS_TO_LINK = ["skills", "templates", "rules"]

NATIVE_AGENT_ENVS = ("claude", "cursor", "opencode", "antigravity", "gigacode")

AGENTS_SUBDIR = "agents"

MARKER_START = "<!-- NGPowers Rules Start -->"

MARKER_END = "<!-- NGPowers Rules End -->"

MANAGED_SKILL_MARKER = ".ngpowers_managed"

_SKILL_REL_DEP_RE = re.compile(
    r"\[[^\]]+\]\(\.\./(ngpowers-[a-z0-9-]+)/(?:SKILL\.md|references/)"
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

GITIGNORE_START = "# >>> NGPowers managed ignores"

GITIGNORE_END = "# <<< NGPowers managed ignores"

def get_ngpowers_home() -> str:
    env_home = os.environ.get("NGPOWERS_HOME")
    if env_home:
        return os.path.abspath(env_home)
    return os.path.abspath(os.path.join(os.path.expanduser("~"), ".ngpowers"))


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
    Syncs a framework shared directory (`templates`, `rules`) as a Directory Junction / symlink.
    Cleanly replaces legacy v1.0 unlinked directory copies that hold no user-custom files.
    """
    if not os.path.exists(src_path):
        return
    if os.path.isdir(dst_path) and not is_junction_or_symlink(dst_path):
        if not _has_non_framework_entries(dst_path, src_path):
            _safe_replace_dir_with_junction(src_path, dst_path)
            return
    create_symlink(src_path, dst_path, is_dir=True)


def cleanup_legacy_scripts_link(parent_dir: str, ngpowers_root: str) -> bool:
    """Remove a legacy dangling junction/symlink `<parent_dir>/scripts` pointing to `<ngpowers_root>/scripts`."""
    candidate = os.path.join(parent_dir, "scripts")
    if not is_junction_or_symlink(candidate):
        return False
    try:
        raw_target = os.readlink(candidate)
    except OSError:
        return False
    if raw_target.startswith("\\\\?\\"):
        raw_target = raw_target[4:]
    resolved_target = os.path.abspath(
        raw_target if os.path.isabs(raw_target) else os.path.join(parent_dir, raw_target)
    )
    expected_legacy = os.path.abspath(os.path.join(ngpowers_root, "scripts"))
    if os.path.normcase(resolved_target) != os.path.normcase(expected_legacy):
        return False
    remove_single_link(candidate)
    return True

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
        from ngpowers.cli.profile_manager import load_skill_catalog, parse_skill_frontmatter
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
        ".ngpowers/rules/",
        ".ngpowers/templates/",
        ".ngpowers/.installed_manifest.json",
    ]
    for env_key in selected_envs:
        info = SUPPORTED_ENVS.get(env_key)
        if info and info.get("dir") and info["dir"] not in (".", ".github"):
            for sub in ("skills", "rules", "templates"):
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

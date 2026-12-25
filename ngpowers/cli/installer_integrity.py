"""Integrity checks, split-workspace link repair, link health inspection, and managed .gitignore."""

from __future__ import annotations

import json
import os
import re
import shutil
from typing import Any, Dict, List, Optional, Tuple

from ngpowers.cli.installer_links import (
    AGENTS_SUBDIR,
    GITIGNORE_END,
    GITIGNORE_START,
    MANAGED_SKILL_MARKER,
    NATIVE_AGENT_ENVS,
    SUPPORTED_ENVS,
    _REQUIRED_SECURITY_CARDS,
    _REQUIRED_TEMPLATES,
    _SKILL_REL_DEP_RE,
    _copy_managed_dir,
    _has_non_framework_entries,
    _is_managed_skill_copy,
    _safe_replace_dir_with_junction,
    create_symlink,
    is_junction_or_symlink,
    remove_single_link,
)
from ngpowers.core.config import (
    discover_split_workspace_roots,
    is_ephemeral_uvx_path,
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
        from ngpowers.cli.profile_manager import extract_frontmatter_list, load_skill_catalog, parse_skill_frontmatter
        catalog = load_skill_catalog(ngpowers_root) or {}
    except Exception:
        catalog = {}
        extract_frontmatter_list = None  # type: ignore[assignment]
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
        cat_meta = catalog.get(cur) if isinstance(catalog, dict) else None
        if isinstance(cat_meta, dict):
            for d in (cat_meta.get("depends_on") or []):
                if isinstance(d, str) and d.strip():
                    deps.add(d.strip())

        if os.path.isfile(cur_md):
            if parse_skill_frontmatter is not None:
                fm = parse_skill_frontmatter(cur_md)
                if extract_frontmatter_list is not None:
                    fm_deps = extract_frontmatter_list(fm, "depends_on")
                else:
                    meta_obj = fm.get("metadata") if isinstance(fm.get("metadata"), dict) else {}
                    fm_deps = list(meta_obj.get("depends_on") or []) + list(fm.get("depends_on") or [])
                for d in fm_deps:
                    if isinstance(d, str) and d.strip():
                        deps.add(d.strip())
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
    active_pack: str = "en",
    project_root: Optional[str] = None,
) -> Dict[str, Any]:
    """Verify integrity of `templates/security` junctions and dependent skills, repairing broken/missing links."""
    repaired: List[str] = []
    warnings: List[str] = []

    if check_templates:
        from ngpowers.core.template_packs import is_managed_templates_pack_dir, resolve_template_pack, sync_templates_dir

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
            if is_managed_templates_pack_dir(dst_tpl):
                sync_templates_dir(
                    dst_tpl,
                    active_pack,
                    project_root=project_root,
                    framework_root=ngpowers_root,
                    materialize_copies=materialize_copies,
                )
                repaired.append(f"pack:{active_pack} -> {dst_tpl}")
            elif materialize_copies:
                if os.path.isdir(dst_tpl) and not is_junction_or_symlink(dst_tpl) and _has_non_framework_entries(dst_tpl, src_tpl):
                    if not sec_ok and os.path.isdir(src_sec):
                        _copy_managed_dir(src_sec, dst_sec, kind="shared_subdir")
                        repaired.append(f"copy:{dst_sec}")
                    resolved_pack = resolve_template_pack(active_pack, project_root=project_root, framework_root=ngpowers_root)
                    for tpl in missing_tpls:
                        os.makedirs(dst_tpl, exist_ok=True)
                        tpl_src = resolved_pack["files"].get(tpl) or os.path.join(src_tpl, tpl)
                        shutil.copy2(tpl_src, os.path.join(dst_tpl, tpl))
                        repaired.append(f"template:{tpl} -> {os.path.join(dst_tpl, tpl)}")
                else:
                    sync_templates_dir(
                        dst_tpl,
                        active_pack,
                        project_root=project_root,
                        framework_root=ngpowers_root,
                        materialize_copies=True,
                    )
                    repaired.append(f"copy:{dst_tpl}")
            elif os.path.isdir(dst_tpl) and not is_junction_or_symlink(dst_tpl) and not _has_non_framework_entries(dst_tpl, src_tpl):
                if active_pack == "en":
                    _safe_replace_dir_with_junction(src_tpl, dst_tpl)
                    repaired.append(f"{dst_tpl} -> {src_tpl}")
                else:
                    sync_templates_dir(
                        dst_tpl,
                        active_pack,
                        project_root=project_root,
                        framework_root=ngpowers_root,
                        materialize_copies=False,
                    )
                    repaired.append(f"pack:{active_pack} -> {dst_tpl}")
            else:
                if not sec_ok and os.path.isdir(src_sec):
                    create_symlink(src_sec, dst_sec, is_dir=True)
                    repaired.append(f"{dst_sec} -> {src_sec}")
                resolved_pack = resolve_template_pack(active_pack, project_root=project_root, framework_root=ngpowers_root)
                for tpl in missing_tpls:
                    os.makedirs(dst_tpl, exist_ok=True)
                    tpl_src = resolved_pack["files"].get(tpl) or os.path.join(src_tpl, tpl)
                    shutil.copy2(tpl_src, os.path.join(dst_tpl, tpl))
                    repaired.append(f"template:{tpl} -> {os.path.join(dst_tpl, tpl)}")

    skills_dir = os.path.join(env_dir, "skills")
    missing_deps = _collect_missing_skill_deps(skills_dir, ngpowers_root)
    for dep in missing_deps:
        if _mount_single_skill(skills_dir, dep, ngpowers_root, materialize_copies=materialize_copies):
            repaired.append(f"skill:{dep} -> {os.path.join(skills_dir, dep)}")
        else:
            warnings.append(f"Missing dependent skill '{dep}' in {skills_dir}")

    return {"repaired": repaired, "warnings": warnings, "repaired_skills": missing_deps}


def _repair_split_workspace_roots(
    target_dir: str,
    ngpowers_root: str,
    force_copy: bool = False,
    active_pack: str = "en",
) -> Dict[str, Any]:
    """Inspect sibling code roots referenced by `*.code-workspace` or `components` outside `target_dir`."""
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
                    materialize_copies=(force_copy or use_copies),
                    check_templates=True,
                    active_pack=active_pack,
                    project_root=target_dir,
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


def read_link_target(path: str) -> Optional[str]:
    """Read the target of a symlink or Windows junction, stripping extended `\\\\?\\` prefix."""
    if not is_junction_or_symlink(path):
        return None
    try:
        raw_target = os.readlink(path)
    except OSError:
        return None
    if raw_target.startswith("\\\\?\\"):
        raw_target = raw_target[4:]
    if not os.path.isabs(raw_target):
        return os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(path)), raw_target))
    return os.path.abspath(raw_target)


def _classify_link_entry(path: str) -> Tuple[str, Optional[str]]:
    """Classify a junction/symlink path into ('ok' | 'broken' | 'ephemeral', resolved_target)."""
    target = read_link_target(path)
    target_exists = os.path.exists(path) and (target is None or os.path.exists(target))
    if not target_exists:
        return "broken", target
    if target and is_ephemeral_uvx_path(target):
        return "ephemeral", target
    return "ok", target


def inspect_env_links(project_root: str) -> Dict[str, Any]:
    """Inspect `.ngpowers` and supported IDE directories for mount mode, broken links, and ephemeral links."""
    linked_status: Dict[str, Dict[str, str]] = {}
    broken_links: List[Dict[str, str]] = []
    ephemeral_links: List[Dict[str, str]] = []

    folders = (".ngpowers",) + tuple(
        info["dir"] for info in SUPPORTED_ENVS.values() if info.get("dir")
    )
    seen_folders = set()
    for folder in folders:
        if folder in seen_folders:
            continue
        seen_folders.add(folder)
        f_path = os.path.join(project_root, folder)
        if not (os.path.lexists(f_path) or is_junction_or_symlink(f_path)):
            continue
        sub_info: Dict[str, str] = {}
        for sub in ("skills", "templates", "rules"):
            s_path = os.path.join(f_path, sub)
            if not (os.path.lexists(s_path) or is_junction_or_symlink(s_path)):
                continue

            if is_junction_or_symlink(s_path):
                link_state, target = _classify_link_entry(s_path)
                rel_p = os.path.relpath(s_path, project_root).replace("\\", "/")
                if link_state == "broken":
                    sub_info[sub] = "broken_link"
                    broken_links.append({"path": rel_p, "target": target or ""})
                elif link_state == "ephemeral":
                    sub_info[sub] = "ephemeral_uvx_link"
                    ephemeral_links.append({"path": rel_p, "target": target or ""})
                else:
                    sub_info[sub] = "junction/symlink"
                continue

            if not os.path.isdir(s_path):
                continue

            if sub == "skills":
                children = [os.path.join(s_path, child) for child in sorted(os.listdir(s_path))]
                has_managed_copy = False
                has_linked_child = False
                child_broken = False
                child_ephemeral = False
                for child_p in children:
                    if is_junction_or_symlink(child_p):
                        has_linked_child = True
                        link_state, target = _classify_link_entry(child_p)
                        rel_p = os.path.relpath(child_p, project_root).replace("\\", "/")
                        if link_state == "broken":
                            child_broken = True
                            broken_links.append({"path": rel_p, "target": target or ""})
                        elif link_state == "ephemeral":
                            child_ephemeral = True
                            ephemeral_links.append({"path": rel_p, "target": target or ""})
                    elif os.path.isdir(child_p) and os.path.isfile(os.path.join(child_p, MANAGED_SKILL_MARKER)):
                        has_managed_copy = True

                if child_broken:
                    sub_info[sub] = "broken_links"
                elif child_ephemeral:
                    sub_info[sub] = "ephemeral_uvx_links"
                elif has_managed_copy and not has_linked_child:
                    sub_info[sub] = "materialized_copies"
                elif has_linked_child:
                    sub_info[sub] = "selective_junctions"
                else:
                    sub_info[sub] = "directory"
            else:
                nested_name = "ngpowers" if sub == "rules" else "security"
                nested_path = os.path.join(s_path, nested_name)
                if os.path.lexists(nested_path) or is_junction_or_symlink(nested_path):
                    if is_junction_or_symlink(nested_path):
                        link_state, target = _classify_link_entry(nested_path)
                        rel_p = os.path.relpath(nested_path, project_root).replace("\\", "/")
                        if link_state == "broken":
                            sub_info[sub] = "broken_link"
                            broken_links.append({"path": rel_p, "target": target or ""})
                        elif link_state == "ephemeral":
                            sub_info[sub] = "ephemeral_uvx_link"
                            ephemeral_links.append({"path": rel_p, "target": target or ""})
                        else:
                            from ngpowers.core.template_packs import is_managed_templates_pack_dir
                            sub_info[sub] = (
                                "template_pack"
                                if sub == "templates" and is_managed_templates_pack_dir(s_path)
                                else "directory_with_link"
                            )
                        continue
                if os.path.isfile(os.path.join(s_path, MANAGED_SKILL_MARKER)) or (
                    os.path.isdir(nested_path) and os.path.isfile(os.path.join(nested_path, MANAGED_SKILL_MARKER))
                ):
                    from ngpowers.core.template_packs import is_managed_templates_pack_dir
                    sub_info[sub] = (
                        "template_pack"
                        if sub == "templates" and is_managed_templates_pack_dir(s_path)
                        else "materialized_copies"
                    )
                else:
                    sub_info[sub] = "directory"
        linked_status[folder] = sub_info

    return {
        "environments": linked_status,
        "broken_links": broken_links,
        "ephemeral_links": ephemeral_links,
    }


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
                elif env_key == "windsurf" and sub == "rules":
                    entries.append(".windsurf/rules/ngpowers/")
                    entries.append(".windsurf/rules/ngpowers.md")
                else:
                    entries.append(f"{info['dir']}/{sub}/")
            if env_key in NATIVE_AGENT_ENVS:
                agent_glob = "ngpowers-*.toml" if env_key == "codex" else "ngpowers-*.md"
                entries.append(f"{info['dir']}/{AGENTS_SUBDIR}/{agent_glob}")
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

"""Skill catalog, dependency resolution, agent roster selection, and preset graph audit."""

from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional
import yaml

from ngpowers.core.config import get_framework_root, load_profile


DEPTH_ORDER = {"lite": 1, "standard": 2, "strict": 3}
AUTONOMY_ORDER = {"R0": 0, "R1": 1, "R2": 2, "R3": 3, "R4": 4, "R5": 5}

_SKILL_DEP_LINK_RE = re.compile(
    r"\[[^\]]+\]\(\.\./(ngpowers-[a-z0-9-]+)/(?:SKILL\.md|references/|scripts/)"
)

_NGP_TOKEN_RE = re.compile(r"\b(ngpowers-[a-z0-9-]+)\b")
_LEGACY_AGENT_ROLE_RE = re.compile(
    r"\b(agent-(?:analyst|architect|backend-dev|code-reviewer|coder|dba|designer|dev|frontend-dev|ops|pm|po|product-owner|qa|reviewer|security|sre|tester|ui-ux-designer))\b"
)
_CONDITIONAL_CUE_RE = re.compile(
    r"(?:when\s+(?:enabled|installed|mounted|available)|"
    r"if\s+(?:enabled|installed|mounted|omitted|missing)|"
    r"optional|inline|define_subagent|agent_roster|lean\s+roster|"
    r"catalog\s+references?|matching\s+(?:language|stack)\s+skill|"
    r"profile-scoped|omitted\s+by\s+profile|otherwise\s+(?:run|execute))",
    re.IGNORECASE,
)

_FRONTMATTER_RE = re.compile(r"^---\r?\n(.*?)\r?\n---(?:\r?\n|$)", re.DOTALL)


def load_skill_catalog(framework_root: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    fw_root = framework_root or get_framework_root()
    cat_path = os.path.join(fw_root, "skills", "catalog.yml")
    if not os.path.isfile(cat_path):
        return {}
    with open(cat_path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return data.get("skills", {}) if isinstance(data, dict) else {}


def resolve_enabled_skills(profile: Dict[str, Any], framework_root: Optional[str] = None) -> List[str]:
    """Filter skills from skills/catalog.yml according to the active modular profile."""
    fw_root = framework_root or get_framework_root()
    catalog = load_skill_catalog(fw_root)
    if not catalog:
        skills_dir = os.path.join(fw_root, "skills")
        return sorted(
            d for d in os.listdir(skills_dir)
            if os.path.isdir(os.path.join(skills_dir, d)) and d.startswith("ngpowers-")
        )

    lifecycle = str(profile.get("lifecycle_scope", "pdlc")).lower()
    subscope = str(profile.get("pdlc_subscope", "all")).lower()
    depth = str(profile.get("pdlc_depth", "standard")).lower()
    autonomy = str(profile.get("pslc_autonomy", "R2")).upper()
    org_mode = str(profile.get("org_mode", "small_team")).lower()
    include_admin = bool(profile.get("include_admin_skills", False))
    enabled_stacks = {str(s).lower() for s in (profile.get("stacks") or [])}
    enabled_addons = {str(a).lower() for a in (profile.get("addons") or [])}

    depth_rank = DEPTH_ORDER.get(depth, 2)
    autonomy_rank = AUTONOMY_ORDER.get(autonomy, 2)

    selected: List[str] = []
    for skill_name, meta in catalog.items():
        skill_dir = os.path.join(fw_root, "skills", skill_name)
        if not os.path.isdir(skill_dir):
            continue

        pack = str(meta.get("pack", "core")).lower()
        sk_subscope = str(meta.get("subscope", "all")).lower()
        min_depth_rank = DEPTH_ORDER.get(str(meta.get("min_depth", "lite")).lower(), 1)
        min_auto_rank = AUTONOMY_ORDER.get(str(meta.get("min_autonomy", "R0")).upper(), 0)
        req_stack = meta.get("stack")
        req_addon = meta.get("addon")

        if pack == "admin":
            if include_admin and min_depth_rank <= depth_rank:
                selected.append(skill_name)
            continue

        if pack == "core":
            if min_depth_rank <= depth_rank:
                selected.append(skill_name)
            continue

        if pack == "org":
            if org_mode != "solo" and min_depth_rank <= depth_rank:
                selected.append(skill_name)
            continue

        if pack == "pdlc":
            if lifecycle not in ("pdlc", "e2e"):
                continue
            if subscope != "all" and sk_subscope not in ("all", subscope):
                continue
            if req_stack and str(req_stack).lower() not in enabled_stacks:
                continue
            if min_depth_rank <= depth_rank:
                selected.append(skill_name)
            continue

        if pack == "pslc":
            if lifecycle not in ("pslc", "e2e"):
                continue
            if min_auto_rank <= autonomy_rank:
                selected.append(skill_name)
            continue

        if pack == "bridge":
            if lifecycle == "e2e":
                selected.append(skill_name)
            continue

        if pack == "stacks":
            if lifecycle not in ("pdlc", "e2e"):
                continue
            if subscope == "discovery":
                continue
            if req_stack and str(req_stack).lower() in enabled_stacks and min_depth_rank <= depth_rank:
                selected.append(skill_name)
            continue

        if pack == "addons":
            if req_addon and str(req_addon).lower() in enabled_addons:
                if not req_stack or str(req_stack).lower() in enabled_stacks:
                    selected.append(skill_name)
            continue

    return sorted(set(selected))


def resolve_skill_dependencies(
    enabled_skills: List[str],
    framework_root: Optional[str] = None,
) -> List[str]:
    """Expand enabled_skills with transitive sibling `ngpowers-*` dependencies linked from SKILL.md."""
    fw_root = framework_root or get_framework_root()
    skills_dir = os.path.join(fw_root, "skills")
    if not os.path.isdir(skills_dir):
        return sorted(set(enabled_skills))

    resolved = set(enabled_skills)
    queue = list(sorted(resolved))
    while queue:
        cur = queue.pop(0)
        skill_md = os.path.join(skills_dir, cur, "SKILL.md")
        if not os.path.isfile(skill_md):
            continue
        try:
            with open(skill_md, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        stripped = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
        for dep in _SKILL_DEP_LINK_RE.findall(stripped):
            if dep not in resolved and os.path.isdir(os.path.join(skills_dir, dep)):
                resolved.add(dep)
                queue.append(dep)
    return sorted(resolved)


def resolve_mcp_profile(profile: Optional[Dict[str, Any]] = None) -> str:
    prof = profile or load_profile()
    scope = str(prof.get("lifecycle_scope", "pdlc")).lower()
    if scope in ("pdlc", "pslc", "e2e"):
        return scope
    return "pdlc"


def resolve_agent_roster(
    profile: Optional[Dict[str, Any]] = None,
    env_key: Optional[str] = None,
    selected_envs: Optional[List[str]] = None,
    framework_root: Optional[str] = None,
) -> List[str]:
    """Resolve declarative subagent profile filenames (`ngpowers-*.md`) uniformly across all IDEs."""
    fw_root = framework_root or get_framework_root()
    agents_src = os.path.join(fw_root, "agents")
    if not os.path.isdir(agents_src):
        return []
    all_agents = sorted(
        fn
        for fn in os.listdir(agents_src)
        if fn.startswith("ngpowers-") and fn.endswith(".md") and os.path.isfile(os.path.join(agents_src, fn))
    )
    if not all_agents:
        return []

    prof = profile or load_profile()
    raw_mode = str(prof.get("agent_roster", "lean") or "lean").strip().lower()
    effective = "full" if raw_mode == "full" else "lean"

    if effective == "full":
        return all_agents

    if str(prof.get("pdlc_subscope", "all")).strip().lower() == "discovery":
        candidates: List[str] = [
            "ngpowers-product-owner.md",
            "ngpowers-analyst.md",
            "ngpowers-architect.md",
            "ngpowers-security.md",
        ]
        all_set = set(all_agents)
        return [fn for fn in candidates if fn in all_set][:4]

    enabled_stacks = {str(s).strip().lower() for s in (prof.get("stacks") or []) if str(s).strip()}
    has_frontend = bool(
        enabled_stacks & {"frontend", "typescript", "javascript", "react", "nextjs", "playwright-e2e", "ts", "js"}
    )
    has_backend = bool(
        enabled_stacks & {"go", "golang", "rust", "csharp", "c#", "dotnet", "python", "sql", "messaging", "cache", "java"}
    ) or not has_frontend

    candidates = []
    if has_backend:
        candidates.append("ngpowers-backend-dev.md")
    if has_frontend:
        candidates.append("ngpowers-frontend-dev.md")
    candidates.extend([
        "ngpowers-qa.md",
        "ngpowers-code-reviewer.md",
        "ngpowers-security.md",
    ])

    all_set = set(all_agents)
    return [fn for fn in candidates if fn in all_set][:5]


def parse_skill_frontmatter(md_path: str) -> Dict[str, Any]:
    """Safely parse YAML frontmatter from a Markdown file, returning {} if absent or invalid."""
    try:
        with open(md_path, "r", encoding="utf-8", errors="replace") as f:
            raw = f.read()
    except OSError:
        return {}
    m = _FRONTMATTER_RE.match(raw)
    if not m:
        return {}
    try:
        data = yaml.safe_load(m.group(1))
    except yaml.YAMLError:
        return {}
    return data if isinstance(data, dict) else {}


def extract_frontmatter_list(fm: Dict[str, Any], key: str) -> List[str]:
    """Extract deduplicated non-empty strings from metadata.<key> (preferred) and legacy top-level <key>."""
    if not isinstance(fm, dict):
        return []
    sources: List[Any] = []
    meta = fm.get("metadata")
    if isinstance(meta, dict):
        sources.append(meta.get(key))
    sources.append(fm.get(key))
    out: List[str] = []
    seen: set[str] = set()
    for raw_list in sources:
        if not isinstance(raw_list, list):
            continue
        for item in raw_list:
            if isinstance(item, str):
                cleaned = item.strip()
                if cleaned and cleaned not in seen:
                    seen.add(cleaned)
                    out.append(cleaned)
    return out


def _extract_doc_dependencies(
    md_path: str,
    self_name: str,
    all_skills: set,
    all_agents: set,
) -> List[Dict[str, Any]]:
    """Extract skill and agent references from a Markdown file with conditional classification."""
    with open(md_path, "r", encoding="utf-8", errors="replace") as f:
        raw = f.read()
    fm = parse_skill_frontmatter(md_path)
    fm_depends = set(extract_frontmatter_list(fm, "depends_on"))
    fm_opt_roles = set(extract_frontmatter_list(fm, "optional_roles"))
    fm_opt_skills = set(extract_frontmatter_list(fm, "optional_skills"))

    body = _FRONTMATTER_RE.sub("", raw, count=1)
    body = re.sub(r"```.*?```", "", body, flags=re.DOTALL)

    deps: List[Dict[str, Any]] = []
    seen_hard_deps = set()
    for fm_dep in sorted(fm_depends):
        if fm_dep != self_name and fm_dep in all_skills and fm_dep not in seen_hard_deps:
            seen_hard_deps.add(fm_dep)
            deps.append({"target": fm_dep, "kind": "skill", "conditional": False, "via": "frontmatter"})

    for link_dep in _SKILL_DEP_LINK_RE.findall(body):
        if link_dep != self_name and link_dep in all_skills and link_dep not in seen_hard_deps:
            seen_hard_deps.add(link_dep)
            deps.append({"target": link_dep, "kind": "skill", "conditional": False, "via": "relative_link"})

    section_opt_level: Optional[int] = None
    block_opt = False
    for line in body.splitlines():
        stripped_line = line.strip()
        heading_m = re.match(r"^(#{1,6})\s+(.*)$", stripped_line)
        if heading_m:
            lvl = len(heading_m.group(1))
            if _CONDITIONAL_CUE_RE.search(heading_m.group(2)):
                section_opt_level = lvl
            elif section_opt_level is not None and lvl <= section_opt_level:
                section_opt_level = None
            block_opt = False
        elif not stripped_line:
            block_opt = False
        else:
            unquoted = stripped_line.lstrip(">").strip()
            if unquoted and not unquoted.startswith(("-", "*", "|")) and _CONDITIONAL_CUE_RE.search(unquoted):
                block_opt = True

        line_conditional = (section_opt_level is not None) or block_opt or bool(_CONDITIONAL_CUE_RE.search(line))
        for tok in _NGP_TOKEN_RE.findall(line):
            if tok == self_name:
                continue
            is_cond = line_conditional or (tok in fm_opt_roles) or (tok in fm_opt_skills)
            if tok in all_skills:
                deps.append({"target": tok, "kind": "skill", "conditional": is_cond, "via": "mention"})
            elif tok in all_agents:
                deps.append({"target": tok, "kind": "agent", "conditional": is_cond, "via": "mention"})
        for legacy_tok in _LEGACY_AGENT_ROLE_RE.findall(line):
            deps.append({"target": legacy_tok, "kind": "agent", "conditional": False, "via": "legacy_agent_role"})
    return deps


def _extract_legacy_role_deps(md_path: str) -> List[Dict[str, Any]]:
    """Scan a Markdown reference file for legacy `agent-*` role mentions outside fenced code blocks."""
    try:
        with open(md_path, "r", encoding="utf-8", errors="replace") as f:
            raw = f.read()
    except OSError:
        return []
    body = _FRONTMATTER_RE.sub("", raw, count=1)
    body = re.sub(r"```.*?```", "", body, flags=re.DOTALL)
    deps: List[Dict[str, Any]] = []
    seen = set()
    for line in body.splitlines():
        for legacy_tok in _LEGACY_AGENT_ROLE_RE.findall(line):
            if legacy_tok not in seen:
                seen.add(legacy_tok)
                deps.append({"target": legacy_tok, "kind": "agent", "conditional": False, "via": "legacy_agent_role"})
    return deps


def audit_dependency_graph(framework_root: Optional[str] = None) -> Dict[str, Any]:
    """Audit Skill <-> Agent <-> Preset dependency graph across all presets."""
    from ngpowers.cli.profile_manager import PRESETS, apply_preset

    fw_root = framework_root or get_framework_root()
    catalog = load_skill_catalog(fw_root)
    all_skills = set(catalog.keys())
    agents_dir = os.path.join(fw_root, "agents")
    all_agents = {
        fn[:-3]
        for fn in (os.listdir(agents_dir) if os.path.isdir(agents_dir) else [])
        if fn.startswith("ngpowers-") and fn.endswith(".md")
    }

    skill_deps: Dict[str, List[Dict[str, Any]]] = {}
    for sk in sorted(all_skills):
        md = os.path.join(fw_root, "skills", sk, "SKILL.md")
        if os.path.isfile(md):
            skill_deps[sk] = _extract_doc_dependencies(md, sk, all_skills, all_agents)
        refs_dir = os.path.join(fw_root, "skills", sk, "references")
        if os.path.isdir(refs_dir):
            for dirpath, dirnames, filenames in os.walk(refs_dir):
                dirnames.sort()
                for fname in sorted(filenames):
                    if fname.endswith(".md"):
                        ref_md = os.path.join(dirpath, fname)
                        legacy_deps = _extract_legacy_role_deps(ref_md)
                        if legacy_deps:
                            skill_deps.setdefault(sk, []).extend(legacy_deps)

    agent_deps: Dict[str, List[Dict[str, Any]]] = {}
    for ag in sorted(all_agents):
        md = os.path.join(agents_dir, f"{ag}.md")
        if os.path.isfile(md):
            agent_deps[ag] = _extract_doc_dependencies(md, ag, all_skills, all_agents)

    stack_combos = [
        ["go"],
        ["rust"],
        ["frontend"],
        ["python"],
        ["csharp"],
        ["go", "frontend", "sql"],
    ]

    hard_collisions: List[Dict[str, Any]] = []
    seen_collisions = set()
    optional_edges = 0
    resolved_edges = 0

    for preset_name in sorted(PRESETS):
        for stacks in stack_combos:
            for roster_mode in ("lean", "full"):
                prof = apply_preset(preset_name, {"stacks": stacks, "agent_roster": roster_mode})
                raw_skills = resolve_enabled_skills(prof, fw_root)
                eff_skills = set(resolve_skill_dependencies(raw_skills, fw_root))
                eff_agents = {fn[:-3] for fn in resolve_agent_roster(prof, framework_root=fw_root)}

                for sk in sorted(eff_skills):
                    for dep in skill_deps.get(sk, []):
                        tgt = dep["target"]
                        present = (tgt in eff_skills) if dep["kind"] == "skill" else (tgt in eff_agents)
                        if present:
                            resolved_edges += 1
                        elif dep["conditional"]:
                            optional_edges += 1
                        else:
                            key = (preset_name, roster_mode, sk, dep["kind"], tgt)
                            if key not in seen_collisions:
                                seen_collisions.add(key)
                                hard_collisions.append({
                                    "preset": preset_name,
                                    "stacks": stacks,
                                    "agent_roster": roster_mode,
                                    "source_kind": "skill",
                                    "source": sk,
                                    "target_kind": dep["kind"],
                                    "target": tgt,
                                    "via": dep["via"],
                                })

                for ag in sorted(eff_agents):
                    for dep in agent_deps.get(ag, []):
                        tgt = dep["target"]
                        present = (tgt in eff_skills) if dep["kind"] == "skill" else (tgt in eff_agents)
                        if present:
                            resolved_edges += 1
                        elif dep["conditional"]:
                            optional_edges += 1
                        else:
                            key = (preset_name, roster_mode, ag, dep["kind"], tgt)
                            if key not in seen_collisions:
                                seen_collisions.add(key)
                                hard_collisions.append({
                                    "preset": preset_name,
                                    "stacks": stacks,
                                    "agent_roster": roster_mode,
                                    "source_kind": "agent",
                                    "source": ag,
                                    "target_kind": dep["kind"],
                                    "target": tgt,
                                    "via": dep["via"],
                                })

    return {
        "status": "PASS" if not hard_collisions else "FAIL",
        "presets_checked": len(PRESETS),
        "skills_count": len(all_skills),
        "agents_count": len(all_agents),
        "resolved_edges_count": resolved_edges,
        "optional_edges_count": optional_edges,
        "hard_collisions": hard_collisions,
    }

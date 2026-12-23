#!/usr/bin/env python3
"""Deterministic offline Context Brief compiler enforcing the active profile role & skill matrix."""

from __future__ import annotations

import os
import sqlite3
from typing import Any, Dict, List, Optional, Tuple

from ngpowers.cli.profile_manager import resolve_agent_roster, resolve_enabled_skills
from ngpowers.core.config import (
    get_framework_root,
    get_project_root,
    load_config,
    load_profile,
    resolve_project_language,
)
from ngpowers.core.execution_backend import GuardrailsMiddleware
from ngpowers.core.state_db import resolve_db_path

_ROLE_LABELS: Dict[str, Tuple[str, str]] = {
    "ngpowers-product-owner": ("Product Owner", "Product Owner (PO)"),
    "ngpowers-analyst": ("Business Analyst", "Аналитик"),
    "ngpowers-architect": ("Software Architect", "Архитектор"),
    "ngpowers-backend-dev": ("Backend Developer", "Backend-разработчик"),
    "ngpowers-frontend-dev": ("Frontend Developer", "Frontend-разработчик"),
    "ngpowers-dba": ("Database Engineer (DBA)", "DBA / Инженер БД"),
    "ngpowers-qa": ("QA Engineer", "QA-инженер"),
    "ngpowers-security": ("Security Engineer", "Инженер безопасности"),
    "ngpowers-code-reviewer": ("Code Reviewer", "Код-ревьюер"),
}

_ROOT_SPEC_FILES = ("service_spec.md", "frontend_spec.md", "SYSTEM_MAP.md")
_AGENT_SEARCH_DIRS = (
    ".ngpowers/agents",
    ".agents/agents",
    ".claude/agents",
    ".cursor/agents",
    ".windsurf/agents",
    ".opencode/agents",
    ".codex/agents",
    ".qwen/agents",
    ".github/agents",
    ".gigacode/agents",
    "agents",
)
_SKILL_SEARCH_DIRS = (
    ".ngpowers/skills",
    ".agents/skills",
    ".claude/skills",
    ".cursor/skills",
    ".windsurf/skills",
    ".opencode/skills",
    ".codex/skills",
    ".qwen/skills",
    ".github/skills",
    ".gigacode/skills",
    "skills",
)


def _resolve_agent_ref(project_root: str, role_id: str) -> str:
    if not role_id:
        return ""
    for rel_dir in _AGENT_SEARCH_DIRS:
        for ext in (".md", ".toml"):
            rel = f"{rel_dir}/{role_id}{ext}"
            if os.path.isfile(os.path.join(project_root, rel)):
                return rel
    return ""


def _resolve_skill_ref(project_root: str, skill_id: str) -> str:
    if not skill_id:
        return ""
    for rel_dir in _SKILL_SEARCH_DIRS:
        rel = f"{rel_dir}/{skill_id}/SKILL.md"
        if os.path.isfile(os.path.join(project_root, rel)):
            return rel
    return ""


def _format_role_label(role_id: str) -> Tuple[str, str]:
    if role_id in _ROLE_LABELS:
        return _ROLE_LABELS[role_id]
    short = role_id.removeprefix("ngpowers-").replace("-", " ").title() or role_id
    return (short, short)


def _extract_component_map(cfg: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    raw = cfg.get("components")
    out: Dict[str, Dict[str, Any]] = {}
    if isinstance(raw, dict):
        for name, meta in raw.items():
            key = str(name).strip()
            if not key:
                continue
            out[key] = meta if isinstance(meta, dict) else {"path": str(meta)}
    elif isinstance(raw, list):
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            key = str(entry.get("name") or entry.get("id") or entry.get("service_id") or "").strip()
            if key:
                out[key] = entry
    return out


def _query_service_catalog(db_path: str) -> Dict[str, Dict[str, Any]]:
    if not db_path or not os.path.isfile(db_path):
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    try:
        conn = sqlite3.connect(db_path, timeout=2.0)
        try:
            rows = conn.execute(
                """
                SELECT service_id, owner, criticality, lifecycle_stage, tier, orr_status, orr_score
                FROM service_catalog
                ORDER BY service_id ASC;
                """
            ).fetchall()
            for r in rows:
                sid = str(r[0] or "").strip()
                if sid:
                    out[sid] = {
                        "service_id": sid,
                        "owner": str(r[1] or ""),
                        "criticality": str(r[2] or ""),
                        "lifecycle_stage": str(r[3] or ""),
                        "tier": str(r[4] or ""),
                        "orr_status": str(r[5] or ""),
                        "orr_score": int(r[6] or 0),
                    }
        finally:
            conn.close()
    except sqlite3.Error:
        return {}
    return out


def resolve_board_context_catalog(
    project_root: Optional[str] = None,
    *,
    cfg: Optional[Dict[str, Any]] = None,
    profile: Optional[Dict[str, Any]] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Return strictly the roles, skills, services, and discovery flag enabled in the active profile."""
    root = os.path.abspath(project_root or get_project_root())
    fw_root = get_framework_root()
    eff_cfg = cfg if isinstance(cfg, dict) else (load_config(root) or {})
    eff_prof = profile if isinstance(profile, dict) else (load_profile(root) or {})
    resolved_db = resolve_db_path(db_path, project_root=root)

    roster_files = resolve_agent_roster(profile=eff_prof, framework_root=fw_root)
    available_roles: List[Dict[str, str]] = []
    for fn in roster_files:
        role_id = fn[:-3] if fn.endswith(".md") else fn
        label_en, label_ru = _format_role_label(role_id)
        available_roles.append({"id": role_id, "label_en": label_en, "label_ru": label_ru})

    enabled_skills = list(resolve_enabled_skills(eff_prof, framework_root=fw_root))
    svc_map = _query_service_catalog(resolved_db)
    comp_map = _extract_component_map(eff_cfg)
    available_services = sorted(set(svc_map.keys()) | set(comp_map.keys()))

    lifecycle = str(eff_prof.get("lifecycle_scope") or "pdlc").strip().lower()
    subscope = str(eff_prof.get("pdlc_subscope") or "all").strip().lower()
    has_discovery = lifecycle in ("pdlc", "e2e") and subscope in ("discovery", "all")

    return {
        "available_roles": available_roles,
        "enabled_skills": enabled_skills,
        "available_services": available_services,
        "has_discovery": has_discovery,
    }


def select_role_and_skill(
    kind: str,
    requested_role: str,
    available_roles: List[Dict[str, str]],
    enabled_skills: List[str],
    profile: Dict[str, Any],
) -> Tuple[str, str]:
    """Select effective role and skill strictly inside the installed profile matrix."""
    avail_ids = [r["id"] for r in available_roles]
    skill_set = set(enabled_skills)
    norm_kind = str(kind or "task").strip().lower()
    req_role = str(requested_role or "").strip().lower()

    eff_role = ""
    if req_role and req_role != "auto" and req_role in avail_ids:
        eff_role = req_role
    else:
        lifecycle = str(profile.get("lifecycle_scope") or "pdlc").strip().lower()
        subscope = str(profile.get("pdlc_subscope") or "all").strip().lower()
        if norm_kind == "hypothesis":
            if lifecycle == "e2e" or subscope in ("discovery", "all"):
                role_prefs = ("ngpowers-product-owner", "ngpowers-analyst", "ngpowers-architect")
            else:
                role_prefs = ("ngpowers-analyst", "ngpowers-product-owner", "ngpowers-architect")
        else:
            role_prefs = (
                "ngpowers-product-owner",
                "ngpowers-analyst",
                "ngpowers-architect",
                "ngpowers-backend-dev",
                "ngpowers-frontend-dev",
            )
        for cand in role_prefs:
            if cand in avail_ids:
                eff_role = cand
                break
        if not eff_role and avail_ids:
            eff_role = avail_ids[0]

    skill_prefs = (
        ("ngpowers-product-discovery", "ngpowers-purpose", "ngpowers-prd-generator")
        if norm_kind == "hypothesis"
        else (
            "ngpowers-purpose",
            "ngpowers-prd-generator",
            "ngpowers-decompose",
            "ngpowers-plan",
            "ngpowers-coder",
        )
    )
    eff_skill = next((s for s in skill_prefs if s in skill_set), "")
    return eff_role, eff_skill


def derive_title_from_description(description: str, max_len: int = 96) -> str:
    """Derive a concise card title from the first non-empty line of a multiline description."""
    for raw_line in str(description or "").splitlines():
        line = raw_line.strip().lstrip("#-*•> ").strip()
        if not line:
            continue
        if len(line) <= max_len:
            return line
        cut = line[: max_len - 1].rsplit(" ", 1)[0].strip()
        return (cut if cut else line[: max_len - 1]) + "…"
    return ""


def _load_existing_item(
    db_path: str,
    task_id: str,
    backlog_item_id: str,
) -> Dict[str, Any]:
    if not db_path or not os.path.isfile(db_path):
        return {}
    try:
        conn = sqlite3.connect(db_path, timeout=2.0)
        try:
            if task_id:
                row = conn.execute(
                    """
                    SELECT task_id, item_type, title, COALESCE(description, ''),
                           COALESCE(constraints_text, ''), COALESCE(acceptance_criteria, ''),
                           COALESCE(service_id, ''), COALESCE(owner_role, ''), COALESCE(spec_path, ''),
                           COALESCE(backlog_item_id, '')
                    FROM tasks WHERE task_id = ? LIMIT 1;
                    """,
                    (task_id,),
                ).fetchone()
                if row:
                    desc_val = str(row[3] or "")
                    cons_val = str(row[4] or "")
                    ac_val = str(row[5] or "")
                    bl_ref = str(row[9] or "").strip()
                    if bl_ref and (not desc_val or not cons_val or not ac_val):
                        bl_row = conn.execute(
                            """
                            SELECT COALESCE(hypothesis, ''), COALESCE(out_of_scope, ''), COALESCE(target_kpi, '')
                            FROM backlog_items WHERE item_id = ? LIMIT 1;
                            """,
                            (bl_ref,),
                        ).fetchone()
                        if bl_row:
                            if not desc_val:
                                desc_val = str(bl_row[0] or "")
                            if not cons_val:
                                cons_val = str(bl_row[1] or "")
                            if not ac_val:
                                ac_val = str(bl_row[2] or "")
                    deps = [
                        str(d[0])
                        for d in conn.execute(
                            "SELECT target_id FROM task_relations WHERE source_id = ? AND relation_type = 'depends_on';",
                            (task_id,),
                        ).fetchall()
                    ]
                    return {
                        "task_id": str(row[0]),
                        "kind": str(row[1] or "task").lower(),
                        "title": str(row[2] or ""),
                        "description": desc_val,
                        "constraints_text": cons_val,
                        "acceptance_criteria": ac_val,
                        "service_id": str(row[6] or ""),
                        "role": str(row[7] or ""),
                        "spec_path": str(row[8] or ""),
                        "backlog_item_id": bl_ref,
                        "depends_on": deps,
                    }
            if backlog_item_id:
                row = conn.execute(
                    """
                    SELECT item_id, title, COALESCE(hypothesis, ''), COALESCE(service_id, ''),
                           COALESCE(out_of_scope, ''), COALESCE(target_kpi, '')
                    FROM backlog_items WHERE item_id = ? LIMIT 1;
                    """,
                    (backlog_item_id,),
                ).fetchone()
                if row:
                    return {
                        "backlog_item_id": str(row[0]),
                        "kind": "hypothesis",
                        "title": str(row[1] or ""),
                        "description": str(row[2] or ""),
                        "service_id": str(row[3] or ""),
                        "constraints_text": str(row[4] or ""),
                        "acceptance_criteria": str(row[5] or ""),
                    }
        finally:
            conn.close()
    except sqlite3.Error:
        return {}
    return {}


def _safe_text(guardrails: GuardrailsMiddleware, val: Any) -> str:
    txt = str(val or "").strip()
    if not txt:
        return ""
    return guardrails.redact_text(guardrails.sanitize_input(txt))


def compile_item_prompt(
    project_root: Optional[str],
    payload: Dict[str, Any],
    *,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Compile a structured, profile-scoped 2026 Context Brief for a board card or draft form."""
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    cfg = load_config(root) or {}
    prof = load_profile(root) or {}
    catalog = resolve_board_context_catalog(root, cfg=cfg, profile=prof, db_path=resolved_db)
    guardrails = GuardrailsMiddleware(root)

    req_task_id = str(payload.get("task_id") or "").strip().upper()
    req_bl_id = str(payload.get("backlog_item_id") or "").strip().upper()
    existing = _load_existing_item(resolved_db, req_task_id, req_bl_id)

    kind = str(payload.get("kind") or existing.get("kind") or "task").strip().lower()
    is_hyp = kind == "hypothesis"
    raw_desc = payload.get("description") if "description" in payload else payload.get("hypothesis")
    if raw_desc is None or not str(raw_desc).strip():
        raw_desc = existing.get("description") or ""
    clean_desc = _safe_text(guardrails, raw_desc)

    raw_title = payload.get("title") or existing.get("title") or ""
    clean_title = _safe_text(guardrails, raw_title) or derive_title_from_description(clean_desc)

    clean_service = _safe_text(guardrails, payload.get("service_id") or existing.get("service_id") or "")
    clean_constraints = _safe_text(
        guardrails, payload.get("constraints_text") or existing.get("constraints_text") or ""
    )
    clean_ac = _safe_text(
        guardrails, payload.get("acceptance_criteria") or existing.get("acceptance_criteria") or ""
    )
    requested_role = str(payload.get("role") or payload.get("owner_role") or existing.get("role") or "").strip()

    eff_role, eff_skill = select_role_and_skill(
        kind=kind,
        requested_role=requested_role,
        available_roles=catalog["available_roles"],
        enabled_skills=catalog["enabled_skills"],
        profile=prof,
    )

    lang = str(payload.get("language") or resolve_project_language(root, cfg=cfg) or "en").strip().lower()
    is_ru = lang == "ru"

    # Ground Truth: service metadata, component paths, existing specs, dependencies
    svc_map = _query_service_catalog(resolved_db)
    comp_map = _extract_component_map(cfg)
    service_ctx: Dict[str, Any] = {}
    if clean_service:
        if clean_service in svc_map:
            service_ctx.update(svc_map[clean_service])
        if clean_service in comp_map:
            comp = comp_map[clean_service]
            for field in ("path", "stack", "test_cmd"):
                if comp.get(field):
                    service_ctx[field] = str(comp[field])

    spec_refs: List[str] = []
    if existing.get("spec_path"):
        spec_refs.append(str(existing["spec_path"]))
    for fname in _ROOT_SPEC_FILES:
        if os.path.isfile(os.path.join(root, fname)) and fname not in spec_refs:
            spec_refs.append(fname)
    deps = [str(d) for d in (existing.get("depends_on") or [])]

    wt_cfg = cfg.get("worktrees") if isinstance(cfg.get("worktrees"), dict) else {}
    depth = str(prof.get("pdlc_depth") or "standard").strip().lower()
    invariants: List[str] = []
    if is_hyp and depth in ("standard", "strict"):
        invariants.append(
            "POL-PROD-001: не переводить в реализацию без доказательств или явного allow_experiment=true."
            if is_ru
            else "POL-PROD-001: do not start implementation without evidence or explicit allow_experiment=true."
        )
    if not is_hyp and wt_cfg.get("mandatory"):
        invariants.append(
            "Соблюдать изоляцию git worktree и обязательные проверки Phase 4."
            if is_ru
            else "Enforce git worktree isolation and mandatory Phase 4 verification gates."
        )

    sections: List[str] = []
    # Role & Contract
    role_lines: List[str] = [f"## {'Роль и контракт' if is_ru else 'Role & Contract'}"]
    if eff_role:
        lbl_en, lbl_ru = _format_role_label(eff_role)
        lbl = lbl_ru if is_ru else lbl_en
        agent_ref = _resolve_agent_ref(root, eff_role)
        role_lines.append(
            f"- **{'Роль' if is_ru else 'Role'}:** {lbl} (`{agent_ref}`)"
            if agent_ref
            else f"- **{'Роль' if is_ru else 'Role'}:** {lbl} (`{eff_role}`)"
        )
    if eff_skill:
        skill_ref = _resolve_skill_ref(root, eff_skill)
        role_lines.append(
            f"- **{'Скилл' if is_ru else 'Skill'}:** `{eff_skill}` (`{skill_ref}`)"
            if skill_ref
            else f"- **{'Скилл' if is_ru else 'Skill'}:** `{eff_skill}`"
        )
    if is_hyp:
        role_lines.append(
            "- **Ожидаемый артефакт:** проверка гипотезы и рисков; при нехватке данных — вопросы через `ngpowers prompt create`, иначе рекомендация к `approved`."
            if is_ru
            else "- **Expected Output:** validate hypothesis and risks; if data is missing ask via `ngpowers prompt create`, otherwise recommend approval."
        )
    else:
        role_lines.append(
            "- **Ожидаемый артефакт:** классифицировать вход (одиночная задача, баг или эпик с декомпозицией), зафиксировать границы, зависимости и план."
            if is_ru
            else "- **Expected Output:** classify request (single task, bug, or epic requiring decomposition), define scope, dependencies, and plan."
        )
    sections.append("\n".join(role_lines))

    # Objective & Context
    obj_lines: List[str] = [f"## {'Цель и контекст' if is_ru else 'Objective & Context'}"]
    if req_task_id or req_bl_id:
        obj_lines.append(f"- **ID:** `{req_task_id or req_bl_id}`")
    if clean_title:
        obj_lines.append(f"- **{'Заголовок' if is_ru else 'Title'}:** {clean_title}")
    if clean_desc:
        desc_lines = clean_desc.splitlines()
        first_idx = next((idx for idx, ln in enumerate(desc_lines) if ln.strip()), None)
        if (
            first_idx is not None
            and clean_title
            and desc_lines[first_idx].strip().lstrip("#-*•> ").strip() == clean_title.strip()
        ):
            body_desc = "\n".join(desc_lines[first_idx + 1 :]).strip()
        else:
            body_desc = clean_desc.strip()
        if body_desc:
            obj_lines.append("")
            obj_lines.append(body_desc)
    sections.append("\n".join(obj_lines))

    # Target Scope & Ground Truth
    scope_lines: List[str] = []
    if clean_service:
        meta_bits = [f"{k}={v}" for k, v in service_ctx.items() if k != "service_id" and v != ""]
        suffix = f" ({', '.join(meta_bits)})" if meta_bits else ""
        scope_lines.append(f"- **{'Сервис' if is_ru else 'Service'}:** `{clean_service}`{suffix}")
    if spec_refs:
        scope_lines.append(
            f"- **{'Спецификации' if is_ru else 'Specs'}:** " + ", ".join(f"`{s}`" for s in spec_refs)
        )
    if deps:
        scope_lines.append(
            f"- **{'Зависимости' if is_ru else 'Depends On'}:** " + ", ".join(f"`{d}`" for d in deps)
        )
    if scope_lines:
        sections.append("\n".join([f"## {'Область и Ground Truth' if is_ru else 'Target Scope & Ground Truth'}", *scope_lines]))

    # Constraints & Non-Goals
    c_lines: List[str] = []
    if clean_constraints:
        for ln in clean_constraints.splitlines():
            s = ln.strip()
            if not s:
                continue
            c_lines.append(s if s.startswith(("- ", "* ")) else f"- {s}")
    for inv in invariants:
        c_lines.append(f"- {inv}")
    if c_lines:
        sections.append("\n".join([f"## {'Ограничения и Non-Goals' if is_ru else 'Constraints & Non-Goals'}", *c_lines]))

    # Acceptance Criteria & Next Step
    ac_lines: List[str] = [f"## {'Критерии готовности и следующий шаг' if is_ru else 'Acceptance Criteria & Next Step'}"]
    if clean_ac:
        ac_lines.append(clean_ac)
    else:
        ac_lines.append(
            "- Сформулировать проверяемые критерии приёмки и команду проверки."
            if is_ru
            else "- Define verifiable acceptance criteria and a deterministic verification command."
        )
    sections.append("\n".join(ac_lines))

    rendered = "\n\n".join(sections)
    return {
        "prompt": rendered,
        "role": eff_role,
        "skill": eff_skill,
        "service_context": service_ctx,
        "readiness": {
            "has_description": bool(clean_desc),
            "has_role_or_skill": bool(eff_role or eff_skill),
            "has_scope": bool(service_ctx or spec_refs or deps),
            "has_constraints_or_ac": bool(clean_constraints or clean_ac),
        },
    }

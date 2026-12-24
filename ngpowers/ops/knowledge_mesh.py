#!/usr/bin/env python3
"""
knowledge_mesh.py - Queryable Operational Knowledge Mesh for AI-PSLC.
Manages service operational knowledge nodes (runbooks, postmortems, known errors,
incident feedback, architecture guides) with lineage tracking, keyword/tag search,
and review SLA staleness enforcement.
"""

import argparse
import hashlib
import json
import os
import re
import sys
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import yaml

from ngpowers.core.config import bootstrap_framework_paths, get_project_root
from ngpowers.core.policy_engine import append_audit_event
from ngpowers.core.state_db import StateDB, resolve_db_path

bootstrap_framework_paths()

DEFAULT_REVIEW_SLA_DAYS = 30

NODE_TYPES = {
    "runbook",
    "postmortem",
    "incident_feedback",
    "known_error",
    "architecture",
    "ops_guide",
}

from ngpowers.core.utils import parse_iso_dt as _parse_dt

TOKEN_RE = re.compile(r"[^\W_][\w.-]{1,}", re.UNICODE)


def _safe_json_loads(raw: Any, default: Any) -> Any:
    try:
        parsed = json.loads(raw) if raw else default
        return parsed if isinstance(parsed, type(default)) else default
    except (TypeError, ValueError, json.JSONDecodeError):
        return default


def _tokenize(text: str) -> List[str]:
    return [t.lower() for t in TOKEN_RE.findall(text or "")]


def _node_content_hash(
    node_type: str,
    service_id: str,
    title: str,
    lineage_obj: Dict[str, Any],
    review_sla_days: int,
    file_path: str,
    tags: List[str],
    summary: str,
    status: str = "active",
) -> str:
    payload = {
        "node_type": node_type,
        "service_id": service_id,
        "title": title,
        "lineage": lineage_obj,
        "review_sla_days": int(review_sla_days),
        "file_path": file_path,
        "tags": sorted({str(t).strip().lower() for t in tags if str(t).strip()}),
        "summary": summary,
        "status": status,
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def add_node(
    title: str,
    node_type: str = "ops_guide",
    service_id: str = "",
    file_path: str = "",
    summary: str = "",
    tags: Optional[List[str]] = None,
    lineage: Optional[Dict[str, Any]] = None,
    review_sla_days: int = DEFAULT_REVIEW_SLA_DAYS,
    node_id: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Creates or updates a Knowledge Mesh node with content-hash idempotency (zero audit spam on unchanged nodes)."""
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))

    ntype = node_type if node_type in NODE_TYPES else "ops_guide"
    nid = node_id.strip() or f"KM-{uuid.uuid4().hex[:8].upper()}"
    clean_tags = sorted({str(t).strip().lower() for t in (tags or []) if str(t).strip()})
    eff_sla = max(1, int(review_sla_days))
    clean_title = title.strip() or nid

    existing = db.run_query(
        """
        SELECT node_type, service_id, title, lineage_json, review_sla_days,
               status, file_path, tags_json, summary
        FROM knowledge_mesh_nodes
        WHERE node_id = ?;
        """,
        (nid,),
        fetch_all=False,
    )
    if existing:
        ex_service = existing[1] or ""
        ex_file_path = existing[6] or ""
        ex_summary = existing[8] or ""
        eff_service = service_id if service_id != "" else ex_service
        eff_file_path = file_path if file_path != "" else ex_file_path
        eff_summary = summary if summary != "" else ex_summary

        ex_lineage = _safe_json_loads(existing[3], {})
        raw_tags = _safe_json_loads(existing[7], [])
        ex_tags = sorted({str(t).strip().lower() for t in raw_tags if str(t).strip()})
        lineage_obj = lineage if isinstance(lineage, dict) else ex_lineage

        ex_hash = _node_content_hash(
            existing[0] or "ops_guide",
            ex_service,
            existing[2] or "",
            ex_lineage,
            int(existing[4] or DEFAULT_REVIEW_SLA_DAYS),
            ex_file_path,
            ex_tags,
            ex_summary,
            existing[5] or "active",
        )
        new_hash = _node_content_hash(
            ntype,
            eff_service,
            clean_title,
            lineage_obj,
            eff_sla,
            eff_file_path,
            clean_tags,
            eff_summary,
            "active",
        )
        if ex_hash == new_hash:
            return {
                "status": "unchanged",
                "changed": False,
                "node_id": nid,
                "node_type": ntype,
                "service_id": eff_service,
                "title": clean_title,
                "file_path": eff_file_path,
                "tags": clean_tags,
                "review_sla_days": eff_sla,
            }
    else:
        eff_service = service_id
        eff_file_path = file_path
        eff_summary = summary
        lineage_obj = lineage if isinstance(lineage, dict) else {}

    db.run_query(
        """
        INSERT INTO knowledge_mesh_nodes (
            node_id, node_type, service_id, title, lineage_json,
            review_sla_days, last_reviewed_at, status, file_path, tags_json, summary
        )
        VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, 'active', ?, ?, ?)
        ON CONFLICT(node_id) DO UPDATE SET
            node_type = excluded.node_type,
            service_id = CASE WHEN excluded.service_id != '' THEN excluded.service_id ELSE knowledge_mesh_nodes.service_id END,
            title = excluded.title,
            lineage_json = excluded.lineage_json,
            review_sla_days = excluded.review_sla_days,
            file_path = CASE WHEN excluded.file_path != '' THEN excluded.file_path ELSE knowledge_mesh_nodes.file_path END,
            tags_json = excluded.tags_json,
            summary = CASE WHEN excluded.summary != '' THEN excluded.summary ELSE knowledge_mesh_nodes.summary END,
            last_reviewed_at = CURRENT_TIMESTAMP,
            status = 'active';
        """,
        (
            nid,
            ntype,
            eff_service,
            clean_title,
            json.dumps(lineage_obj, ensure_ascii=False),
            eff_sla,
            eff_file_path,
            json.dumps(clean_tags, ensure_ascii=False),
            eff_summary,
        ),
        commit=True,
    )
    append_audit_event(
        "knowledge_node_upserted",
        {"node_id": nid, "node_type": ntype, "service_id": eff_service, "title": clean_title},
        project_root=root,
    )
    return {
        "status": "saved",
        "changed": True,
        "node_id": nid,
        "node_type": ntype,
        "service_id": eff_service,
        "title": clean_title,
        "file_path": eff_file_path,
        "tags": clean_tags,
        "review_sla_days": eff_sla,
    }


def query_nodes(
    service_id: str = "",
    query: str = "",
    node_type: str = "",
    include_archived: bool = False,
    limit: int = 10,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Searches Knowledge Mesh nodes by service, type, tags, title, summary, and lineage."""
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))

    clauses = []
    params: List[Any] = []
    if not include_archived:
        clauses.append("status = 'active'")
    if node_type:
        clauses.append("node_type = ?")
        params.append(node_type)
    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""

    rows = db.run_query(
        f"""
        SELECT node_id, node_type, service_id, title, lineage_json, review_sla_days,
               last_reviewed_at, status, file_path, tags_json, summary, reviewed_by
        FROM knowledge_mesh_nodes
        {where_sql}
        ORDER BY last_reviewed_at DESC;
        """,
        tuple(params),
        fetch_all=True,
    ) or []

    q_tokens = set(_tokenize(query))
    now = datetime.now(timezone.utc)
    scored: List[Dict[str, Any]] = []

    for r in rows:
        nid, ntype, svc, title, lineage_raw, sla_days, reviewed_at, status, fpath, tags_raw, summary, rev_by = r
        if service_id and svc and svc != service_id:
            continue
        tags = _safe_json_loads(tags_raw, [])
        lineage = _safe_json_loads(lineage_raw, {})
        haystack = " ".join([title or "", summary or "", " ".join(str(t) for t in tags), json.dumps(lineage), fpath or ""])
        h_tokens = set(_tokenize(haystack))

        score = 0
        if service_id and svc == service_id:
            score += 5
        if q_tokens:
            overlap = q_tokens & h_tokens
            if not overlap:
                continue
            score += len(overlap) * 3
            if query.lower() in (title or "").lower():
                score += 4
        else:
            score += 1

        dt = _parse_dt(reviewed_at)
        age_days = round((now - dt).total_seconds() / 86400.0, 1) if dt else 0.0
        is_stale = age_days > float(sla_days or 30)

        scored.append({
            "node_id": nid,
            "node_type": ntype,
            "service_id": svc,
            "title": title,
            "summary": summary or "",
            "file_path": fpath or "",
            "tags": tags,
            "lineage": lineage,
            "review_sla_days": int(sla_days or 30),
            "age_days": age_days,
            "stale": is_stale,
            "status": status,
            "reviewed_by": rev_by or "",
            "score": score,
        })

    scored.sort(key=lambda item: (-item["score"], item["age_days"], item["node_id"]))
    results = scored[: max(1, int(limit))]
    return {
        "query": query,
        "service_id": service_id,
        "count": len(results),
        "nodes": results,
    }


def list_stale_nodes(
    service_id: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Returns active Knowledge Mesh nodes exceeding their configured review_sla_days."""
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))

    if service_id:
        rows = db.run_query(
            "SELECT node_id, node_type, service_id, title, review_sla_days, last_reviewed_at, file_path "
            "FROM knowledge_mesh_nodes WHERE status = 'active' AND service_id = ? ORDER BY last_reviewed_at ASC;",
            (service_id,),
            fetch_all=True,
        ) or []
    else:
        rows = db.run_query(
            "SELECT node_id, node_type, service_id, title, review_sla_days, last_reviewed_at, file_path "
            "FROM knowledge_mesh_nodes WHERE status = 'active' ORDER BY last_reviewed_at ASC;",
            fetch_all=True,
        ) or []

    now = datetime.now(timezone.utc)
    stale: List[Dict[str, Any]] = []
    for nid, ntype, svc, title, sla_days, reviewed_at, fpath in rows:
        dt = _parse_dt(reviewed_at)
        if not dt:
            continue
        age_days = round((now - dt).total_seconds() / 86400.0, 1)
        sla = int(sla_days or 30)
        if age_days > sla:
            stale.append({
                "node_id": nid,
                "node_type": ntype,
                "service_id": svc,
                "title": title,
                "file_path": fpath or "",
                "review_sla_days": sla,
                "age_days": age_days,
                "overdue_days": round(age_days - sla, 1),
            })

    total_active = len(rows)
    fresh_pct = round(((total_active - len(stale)) / total_active) * 100.0, 1) if total_active > 0 else 100.0
    return {
        "total_active": total_active,
        "stale_count": len(stale),
        "freshness_pct": fresh_pct,
        "stale_nodes": stale,
    }


def review_node(
    node_id: str,
    reviewer: str,
    notes: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Marks a Knowledge Mesh node as reviewed now, resetting its SLA clock."""
    if not reviewer.strip():
        return {"status": "error", "message": "Non-empty reviewer is required."}
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))

    row = db.run_query("SELECT node_id, title FROM knowledge_mesh_nodes WHERE node_id = ?;", (node_id,), fetch_all=False)
    if not row:
        return {"status": "error", "message": f"Knowledge node not found: {node_id}"}

    db.run_query(
        "UPDATE knowledge_mesh_nodes SET last_reviewed_at = CURRENT_TIMESTAMP, reviewed_by = ? WHERE node_id = ?;",
        (reviewer.strip(), node_id),
        commit=True,
    )
    append_audit_event(
        "knowledge_node_reviewed",
        {"node_id": node_id, "reviewer": reviewer.strip(), "notes": notes},
        project_root=root,
    )
    return {"status": "reviewed", "node_id": node_id, "title": row[1], "reviewed_by": reviewer.strip()}


def get_lineage(
    node_id: str,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Resolves full operational lineage for a Knowledge Mesh node across state.db."""
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))

    row = db.run_query(
        "SELECT node_id, node_type, service_id, title, lineage_json, file_path, status, last_reviewed_at, review_sla_days "
        "FROM knowledge_mesh_nodes WHERE node_id = ?;",
        (node_id,),
        fetch_all=False,
    )
    if not row:
        return {"status": "error", "message": f"Knowledge node not found: {node_id}"}

    lineage = _safe_json_loads(row[4], {})
    inc_id = lineage.get("incident_id", "")
    passport_id = lineage.get("suspected_passport", "")

    incident_info = None
    problem_info = None
    feedback_info = None
    if inc_id:
        inc_row = db.run_query(
            "SELECT incident_id, severity, status, root_cause, problem_id, postmortem_path FROM incidents WHERE incident_id = ?;",
            (inc_id,),
            fetch_all=False,
        )
        if inc_row:
            incident_info = {
                "incident_id": inc_row[0],
                "severity": inc_row[1],
                "status": inc_row[2],
                "root_cause": inc_row[3],
                "problem_id": inc_row[4],
                "postmortem_path": inc_row[5],
            }
            if inc_row[4]:
                prob_row = db.run_query(
                    "SELECT problem_id, title, status, recurrence_count, linked_pdlc_task_id, workaround_runbook_id "
                    "FROM problems WHERE problem_id = ?;",
                    (inc_row[4],),
                    fetch_all=False,
                )
                if prob_row:
                    problem_info = {
                        "problem_id": prob_row[0],
                        "title": prob_row[1],
                        "status": prob_row[2],
                        "recurrence_count": prob_row[3],
                        "linked_pdlc_task_id": prob_row[4],
                        "workaround_runbook_id": prob_row[5],
                    }

        fb_row = db.run_query(
            "SELECT event_id, category, scenario_id, generated_delta_path, status "
            "FROM ops_feedback_events WHERE incident_id = ? ORDER BY created_at DESC LIMIT 1;",
            (inc_id,),
            fetch_all=False,
        )
        if fb_row:
            feedback_info = {
                "event_id": fb_row[0],
                "category": fb_row[1],
                "scenario_id": fb_row[2],
                "generated_delta_path": fb_row[3],
                "status": fb_row[4],
            }

    passport_info = None
    if passport_id:
        p_row = db.run_query(
            "SELECT passport_id, task_id, commit_sha, delta_spec_path FROM change_passports WHERE passport_id = ?;",
            (passport_id,),
            fetch_all=False,
        )
        if p_row:
            passport_info = {
                "passport_id": p_row[0],
                "task_id": p_row[1],
                "commit_sha": p_row[2],
                "delta_spec_path": p_row[3],
            }

    scenario_id = lineage.get("scenario_id") or (feedback_info["scenario_id"] if feedback_info else "")
    delta_spec = lineage.get("delta_spec") or (feedback_info["generated_delta_path"] if feedback_info else "")

    return {
        "status": "ok",
        "node_id": row[0],
        "node_type": row[1],
        "service_id": row[2],
        "title": row[3],
        "file_path": row[5],
        "node_status": row[6],
        "last_reviewed_at": row[7],
        "review_sla_days": row[8],
        "lineage": lineage,
        "incident": incident_info,
        "problem": problem_info,
        "change_passport": passport_info,
        "ops_feedback": feedback_info,
        "scenario_id": scenario_id,
        "delta_spec": delta_spec,
    }


def archive_service_nodes(
    service_id: str,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> int:
    """Marks all active Knowledge Mesh nodes for a decommissioned service as archived."""
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))
    cnt_row = db.run_query(
        "SELECT COUNT(*) FROM knowledge_mesh_nodes WHERE service_id = ? AND status = 'active';",
        (service_id,),
        fetch_all=False,
    )
    count = int(cnt_row[0]) if cnt_row else 0
    if count > 0:
        db.run_query(
            "UPDATE knowledge_mesh_nodes SET status = 'archived' WHERE service_id = ? AND status = 'active';",
            (service_id,),
            commit=True,
        )
    return count


def sync_seed_file(
    seed_file: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Idempotently syncs Git-as-Code Knowledge Mesh YAML file(s) from .ngpowers/knowledge/*.yml into state.db."""
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)

    files_to_load: List[str] = []
    if seed_file:
        cand = seed_file if os.path.isabs(seed_file) else os.path.join(root, seed_file)
        if not os.path.isfile(cand):
            return {"status": "error", "message": f"Knowledge seed file not found: {seed_file}"}
        files_to_load.append(cand)
    else:
        km_dir = os.path.join(root, ".ngpowers", "knowledge")
        if os.path.isdir(km_dir):
            for fn in sorted(os.listdir(km_dir)):
                if fn.endswith((".yml", ".yaml")):
                    files_to_load.append(os.path.join(km_dir, fn))

    synced_ids: List[str] = []
    changed_count = 0
    unchanged_count = 0
    errors: List[Dict[str, str]] = []
    for fpath in files_to_load:
        rel_fp = os.path.relpath(fpath, root).replace("\\", "/")
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                raw = yaml.safe_load(f)
        except (OSError, yaml.YAMLError, ValueError, TypeError) as exc:
            errors.append({"file": rel_fp, "error": str(exc)})
            continue
        if raw is None:
            continue
        if not isinstance(raw, (dict, list)):
            errors.append({"file": rel_fp, "error": "Seed YAML root must be a mapping with 'nodes' or a list"})
            continue
        items = raw.get("nodes", []) if isinstance(raw, dict) else raw
        if not isinstance(items, list):
            errors.append({"file": rel_fp, "error": "'nodes' must be a list"})
            continue
        for item in items:
            if not isinstance(item, dict) or not str(item.get("title", "")).strip():
                continue
            title_str = str(item["title"]).strip()
            ntype_str = str(item.get("node_type") or item.get("type") or "ops_guide")
            svc_str = str(item.get("service_id") or item.get("service") or "")
            raw_nid = str(item.get("node_id") or item.get("id") or "").strip()
            if not raw_nid:
                raw_key = f"{svc_str}|{ntype_str}|{title_str}"
                raw_nid = f"KM-SEED-{hashlib.sha256(raw_key.encode('utf-8')).hexdigest()[:10].upper()}"
            res = add_node(
                title=title_str,
                node_type=ntype_str,
                service_id=svc_str,
                file_path=str(item.get("file_path") or item.get("path") or ""),
                summary=str(item.get("summary") or ""),
                tags=list(item.get("tags") or []),
                lineage=item.get("lineage") if isinstance(item.get("lineage"), dict) else None,
                review_sla_days=int(item.get("review_sla_days") or item.get("sla_days") or DEFAULT_REVIEW_SLA_DAYS),
                node_id=raw_nid,
                project_root=root,
                db_path=resolved_db,
            )
            synced_ids.append(res["node_id"])
            if res.get("changed"):
                changed_count += 1
            else:
                unchanged_count += 1

    return {
        "status": "error" if errors else "synced",
        "files_processed": len(files_to_load),
        "synced_count": len(synced_ids),
        "changed_count": changed_count,
        "unchanged_count": unchanged_count,
        "node_ids": synced_ids,
        "errors": errors,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers AI-PSLC Knowledge Mesh CLI")
    parser.add_argument("action", choices=["add", "query", "stale", "review", "lineage", "sync"])
    parser.add_argument("--id", default="", help="Knowledge node ID")
    parser.add_argument("--file", default="", help="YAML seed file for sync (defaults to .ngpowers/knowledge/*.yml)")
    parser.add_argument("--service", default="", help="Service ID")
    parser.add_argument("--type", dest="node_type", default="ops_guide", choices=sorted(NODE_TYPES))
    parser.add_argument("--filter-type", default="", help="Optional node_type filter for query")
    parser.add_argument("--title", default="", help="Node title")
    parser.add_argument("--summary", default="", help="Short summary")
    parser.add_argument("--path", dest="file_path", default="", help="Artifact/document file path")
    parser.add_argument("--tags", nargs="*", default=[], help="Searchable tags")
    parser.add_argument("--lineage", default="", help="Optional JSON object with lineage metadata for add")
    parser.add_argument("--sla-days", type=int, default=DEFAULT_REVIEW_SLA_DAYS, help="Review SLA in days")
    parser.add_argument("--query", default="", help="Search query text")
    parser.add_argument("--limit", type=int, default=10, help="Max results")
    parser.add_argument("--reviewer", default="", help="Reviewer identity")
    parser.add_argument("--notes", default="", help="Review notes")
    parser.add_argument("--project-root", "--root", "--dir", dest="project_root", default=None, help="Target project root directory")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    if args.action == "add":
        if not args.title.strip():
            parser.error("add requires --title")
        parsed_lineage: Optional[Dict[str, Any]] = None
        if args.lineage.strip():
            try:
                loaded_lineage = json.loads(args.lineage)
            except json.JSONDecodeError:
                parser.error("--lineage must be a valid JSON object")
            if not isinstance(loaded_lineage, dict):
                parser.error("--lineage must be a valid JSON object")
            parsed_lineage = loaded_lineage
        res = add_node(
            title=args.title,
            node_type=args.node_type,
            service_id=args.service,
            file_path=args.file_path,
            summary=args.summary,
            tags=args.tags,
            lineage=parsed_lineage,
            review_sla_days=args.sla_days,
            node_id=args.id,
            project_root=args.project_root,
        )
    elif args.action == "query":
        res = query_nodes(
            service_id=args.service,
            query=args.query,
            node_type=args.filter_type,
            limit=args.limit,
            project_root=args.project_root,
        )
    elif args.action == "stale":
        res = list_stale_nodes(service_id=args.service, project_root=args.project_root)
    elif args.action == "review":
        if not args.id or not args.reviewer:
            parser.error("review requires --id and --reviewer")
        res = review_node(args.id, args.reviewer, notes=args.notes, project_root=args.project_root)
    elif args.action == "sync":
        res = sync_seed_file(seed_file=args.file, project_root=args.project_root)
    else:
        if not args.id:
            parser.error("lineage requires --id")
        res = get_lineage(args.id, project_root=args.project_root)

    print(json.dumps(res, indent=2, ensure_ascii=False))
    if isinstance(res, dict) and res.get("status") == "error":
        sys.exit(1)


if __name__ == "__main__":
    main()

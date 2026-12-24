#!/usr/bin/env python3
"""
incident_manager.py - Day 2 Full Incident Lifecycle FSM & Problem Management for AI-PSLC.
- Incident FSM: open -> triaged -> mitigating -> mitigated -> postmortem_pending -> closed
- Integrates multi-source ops_triage, ACP-gated runbook mitigation, Blameless Postmortem
  generation/approval, bidirectional PSLC->PDLC regression feedback, and automatic
  Problem Management clustering for recurring ("chronic minor") defects.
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

from ngpowers.ops.knowledge_mesh import add_node
from ngpowers.core.config import bootstrap_framework_paths, get_docs_path, get_framework_root, get_project_root
from ngpowers.ops.ops_triage import compress_ops_context
from ngpowers.core.policy_engine import append_audit_event
from ngpowers.ops.pslc_bridge import emit_ops_feedback
from ngpowers.ops.runbook_engine import execute_runbook
from ngpowers.core.state_db import StateDB, resolve_db_path

bootstrap_framework_paths()

INCIDENT_SEVERITIES = ("sev1", "sev2", "sev3", "sev4", "critical", "high", "medium", "low")
PROBLEM_STATUSES = ("open", "investigating", "known_error", "resolved")


def _utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load_incident(db: StateDB, incident_id: str) -> Optional[Dict[str, Any]]:
    row = db.run_query(
        """
        SELECT incident_id, service_id, severity, title, root_cause, suspected_passport_id,
               status, env, alert_source, impact_summary, timeline_json, affected_files_json,
               signatures_json, problem_id, mitigation_runbook_id, postmortem_path,
               postmortem_approved_at, commander, triaged_at, mitigated_at, closed_at, created_at
        FROM incidents WHERE incident_id = ?;
        """,
        (incident_id,),
        fetch_all=False,
    )
    if not row:
        return None
    return {
        "incident_id": row[0],
        "service_id": row[1],
        "severity": row[2],
        "title": row[3] or "",
        "root_cause": row[4] or "",
        "suspected_passport_id": row[5] or "",
        "status": row[6] or "open",
        "env": row[7] or "prod",
        "alert_source": row[8] or "",
        "impact_summary": row[9] or "",
        "timeline": json.loads(row[10] or "[]"),
        "affected_files": json.loads(row[11] or "[]"),
        "signatures": json.loads(row[12] or "[]"),
        "problem_id": row[13] or "",
        "mitigation_runbook_id": row[14] or "",
        "postmortem_path": row[15] or "",
        "postmortem_approved_at": row[16] or "",
        "commander": row[17] or "",
        "triaged_at": row[18] or "",
        "mitigated_at": row[19] or "",
        "closed_at": row[20] or "",
        "created_at": row[21] or "",
    }


def _append_timeline(timeline: List[Dict[str, Any]], event: str, detail: str, actor: str = "agent") -> List[Dict[str, Any]]:
    updated = list(timeline)
    updated.append({"ts": _utc_iso(), "actor": actor, "event": event, "detail": detail})
    return updated


def open_incident(
    service_id: str,
    title: str,
    severity: str = "sev2",
    env: str = "prod",
    commander: str = "",
    alert_source: str = "manual",
    impact_summary: str = "",
    incident_id: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Opens a new incident in 'open' status and initializes its timeline."""
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))
    inc_id = incident_id.strip() or f"INC-{uuid.uuid4().hex[:6].upper()}"
    sev = severity.lower() if severity.lower() in INCIDENT_SEVERITIES else "sev2"
    timeline = _append_timeline([], "opened", f"Incident opened ({sev}, env={env}): {title}", actor=commander or "oncall")

    db.run_query(
        """
        INSERT INTO incidents (
            incident_id, service_id, severity, title, status, env, alert_source,
            impact_summary, timeline_json, commander
        )
        VALUES (?, ?, ?, ?, 'open', ?, ?, ?, ?, ?);
        """,
        (inc_id, service_id, sev, title, env, alert_source, impact_summary, json.dumps(timeline, ensure_ascii=False), commander),
        commit=True,
    )
    append_audit_event("incident_opened", {"incident_id": inc_id, "service_id": service_id, "severity": sev, "env": env}, project_root=root)
    return _load_incident(db, inc_id) or {"incident_id": inc_id}


def triage_incident(
    incident_id: str,
    raw_log_text: str = "",
    log_file: str = "",
    connector_name: str = "",
    affected_files: Optional[List[str]] = None,
    root_cause_hint: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
    since: str = "2h",
) -> Dict[str, Any]:
    """Runs multi-source ops_triage, links ChangePassport & signatures, and advances status to 'triaged'."""
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    db = StateDB(resolved_db)
    inc = _load_incident(db, incident_id)
    if not inc:
        return {"status": "error", "message": f"Incident not found: {incident_id}"}

    raw = raw_log_text
    if log_file:
        if not os.path.isfile(log_file):
            try:
                from ngpowers.core.telemetry_remote import set_last_cli_error_code
                set_last_cli_error_code("file_not_found")
            except Exception:
                pass
            return {
                "status": "error",
                "error_code": "file_not_found",
                "message": f"Log file not found: {log_file}",
            }
        with open(log_file, "r", encoding="utf-8", errors="ignore") as f:
            raw = f.read()

    digest = compress_ops_context(
        raw,
        service_id=inc["service_id"],
        connector_name=connector_name,
        project_root=root,
        db_path=resolved_db,
        since=since,
    )
    sigs = [item["signature"] for item in digest.get("top_signatures", [])]
    suspected_passport = (digest.get("suspected_release") or {}).get("passport_id", "") or inc["suspected_passport_id"]
    merged_files = sorted(set(inc["affected_files"]) | set(affected_files or []))
    rc = root_cause_hint.strip() or inc["root_cause"] or (sigs[0] if sigs else "")
    timeline = _append_timeline(
        inc["timeline"],
        "triaged",
        f"errors={digest['error_count']}, top_sig={sigs[0] if sigs else 'none'}, suspected_passport={suspected_passport or 'none'}",
    )

    db.run_query(
        """
        UPDATE incidents
        SET status = 'triaged', root_cause = ?, suspected_passport_id = ?,
            signatures_json = ?, affected_files_json = ?, timeline_json = ?,
            triaged_at = COALESCE(triaged_at, CURRENT_TIMESTAMP)
        WHERE incident_id = ?;
        """,
        (rc, suspected_passport, json.dumps(sigs, ensure_ascii=False), json.dumps(merged_files), json.dumps(timeline, ensure_ascii=False), incident_id),
        commit=True,
    )
    append_audit_event("incident_triaged", {"incident_id": incident_id, "error_count": digest["error_count"]}, project_root=root)
    return {
        "incident": _load_incident(db, incident_id),
        "triage_digest": digest,
    }


def mitigate_incident(
    incident_id: str,
    runbook_id: str,
    target_process: str = "",
    env: str = "",
    hitl_token: str = "",
    dry_run: bool = False,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Executes an ACP-gated runbook to mitigate the incident and records outcome in incident timeline."""
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    db = StateDB(resolved_db)
    inc = _load_incident(db, incident_id)
    if not inc:
        return {"status": "error", "message": f"Incident not found: {incident_id}"}

    target_env = env or inc["env"] or "prod"
    rb_res = execute_runbook(
        runbook_id=runbook_id,
        target_process=target_process or inc["service_id"],
        target_env=target_env,
        dry_run=dry_run,
        hitl_token=hitl_token,
        project_root=root,
        db_path=resolved_db,
    )

    rb_status = rb_res.get("status", "FAILED")
    next_inc_status = inc["status"]
    if not dry_run:
        if rb_status == "SUCCEEDED":
            next_inc_status = "mitigated"
        elif rb_status in ("WAITING_HITL", "DEMOTED_HITL"):
            next_inc_status = "mitigating"

    timeline = _append_timeline(inc["timeline"], "mitigation_runbook", f"runbook={runbook_id} dry_run={dry_run} result={rb_status}")
    db.run_query(
        """
        UPDATE incidents
        SET status = ?, mitigation_runbook_id = ?, timeline_json = ?,
            mitigated_at = CASE WHEN ? = 'mitigated' THEN COALESCE(mitigated_at, CURRENT_TIMESTAMP) ELSE mitigated_at END
        WHERE incident_id = ?;
        """,
        (next_inc_status, runbook_id, json.dumps(timeline, ensure_ascii=False), next_inc_status, incident_id),
        commit=True,
    )
    return {
        "incident_id": incident_id,
        "incident_status": next_inc_status,
        "runbook_result": rb_res,
    }


def generate_postmortem(
    incident_id: str,
    root_cause: str = "",
    approve: bool = False,
    approver: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Generates a structured Blameless Postmortem document and optionally records human approval."""
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    db = StateDB(resolved_db)
    inc = _load_incident(db, incident_id)
    if not inc:
        return {"status": "error", "message": f"Incident not found: {incident_id}"}

    if approve and not approver.strip():
        return {"status": "error", "message": "Non-empty --approver is required when using --approve."}

    effective_rc = root_cause.strip() or inc["root_cause"] or "Pending deep-dive root cause confirmation"
    tpl_path = os.path.join(get_framework_root(), "templates", "postmortem.md")
    if os.path.isfile(tpl_path):
        with open(tpl_path, "r", encoding="utf-8") as f:
            tpl = f.read()
    else:
        tpl = "# Postmortem {incident_id}: {title}\n\nRoot cause: {root_cause}\n"

    timeline_md = "\n".join(
        f"- `{ev.get('ts', '')}` **[{ev.get('event', '')}]** ({ev.get('actor', '')}): {ev.get('detail', '')}"
        for ev in inc["timeline"]
    ) or "- No timeline events recorded."
    sigs_md = "\n".join(f"- `{s}`" for s in inc["signatures"]) or "- None recorded."
    files_md = "\n".join(f"- `{fp}`" for fp in inc["affected_files"]) or "- None recorded."

    rendered = tpl.format(
        incident_id=inc["incident_id"],
        service_id=inc["service_id"],
        severity=inc["severity"],
        env=inc["env"],
        commander=inc["commander"] or "unassigned",
        status="postmortem_approved" if approve else "postmortem_pending",
        created_at=inc["created_at"],
        mitigated_at=inc["mitigated_at"] or _utc_iso(),
        approved_by=approver.strip() if approve else "",
        title=inc["title"],
        impact_summary=inc["impact_summary"] or "Service degradation observed.",
        suspected_passport_id=inc["suspected_passport_id"] or "none",
        mitigation_runbook_id=inc["mitigation_runbook_id"] or "none",
        timeline_markdown=timeline_md,
        root_cause=effective_rc,
        signatures_markdown=sigs_md,
        affected_files_markdown=files_md,
    )

    clean_inc = re.sub(r"[^A-Za-z0-9_-]", "-", incident_id)
    pm_dir = os.path.join(get_docs_path("archive", root), "postmortems")
    os.makedirs(pm_dir, exist_ok=True)
    pm_abs = os.path.join(pm_dir, f"{clean_inc}_postmortem.md")
    with open(pm_abs, "w", encoding="utf-8") as f:
        f.write(rendered)
    pm_rel = os.path.relpath(pm_abs, root).replace("\\", "/")

    timeline = _append_timeline(
        inc["timeline"],
        "postmortem_approved" if approve else "postmortem_drafted",
        f"path={pm_rel}" + (f" approved_by={approver.strip()}" if approve else ""),
        actor=approver.strip() if approve else "agent",
    )
    next_status = inc["status"] if inc["status"] == "closed" else "postmortem_pending"
    db.run_query(
        """
        UPDATE incidents
        SET root_cause = ?, postmortem_path = ?, status = ?, timeline_json = ?,
            postmortem_approved_at = CASE WHEN ? = 1 THEN CURRENT_TIMESTAMP ELSE postmortem_approved_at END
        WHERE incident_id = ?;
        """,
        (effective_rc, pm_rel, next_status, json.dumps(timeline, ensure_ascii=False), 1 if approve else 0, incident_id),
        commit=True,
    )

    add_node(
        title=f"Postmortem: {inc['incident_id']} — {inc['title']}",
        node_type="postmortem",
        service_id=inc["service_id"],
        file_path=pm_rel,
        summary=effective_rc,
        tags=["postmortem", inc["severity"], inc["service_id"]],
        lineage={"incident_id": inc["incident_id"], "suspected_passport": inc["suspected_passport_id"]},
        review_sla_days=30,
        node_id=f"KM-PM-{clean_inc.upper()}",
        project_root=root,
        db_path=resolved_db,
    )
    append_audit_event("incident_postmortem", {"incident_id": incident_id, "path": pm_rel, "approved": approve}, project_root=root)
    return {
        "status": "approved" if approve else "drafted",
        "incident_id": incident_id,
        "postmortem_path": pm_rel,
        "approved_by": approver.strip() if approve else "",
    }


def detect_recurring_problems(
    service_id: str = "",
    min_recurrence: int = 2,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Clusters recurring incidents sharing normalized signatures or (service, affected_files) into Problems."""
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))

    if service_id:
        rows = db.run_query(
            "SELECT incident_id, service_id, title, root_cause, signatures_json, affected_files_json "
            "FROM incidents WHERE service_id = ? ORDER BY created_at ASC;",
            (service_id,),
            fetch_all=True,
        ) or []
    else:
        rows = db.run_query(
            "SELECT incident_id, service_id, title, root_cause, signatures_json, affected_files_json "
            "FROM incidents ORDER BY created_at ASC;",
            fetch_all=True,
        ) or []

    clusters: Dict[str, Dict[str, Any]] = {}
    for inc_id, svc, title, rc, sigs_raw, files_raw in rows:
        sigs = json.loads(sigs_raw or "[]")
        files = sorted(json.loads(files_raw or "[]"))
        key_basis = sigs[0] if sigs else ("|".join(files) if files else (rc or title).lower().strip()[:80])
        if not key_basis:
            continue
        sig_hash = hashlib.sha256(f"{svc}:{key_basis}".encode("utf-8")).hexdigest()[:12]
        cl = clusters.setdefault(
            sig_hash,
            {"service_id": svc, "key_basis": key_basis, "incidents": [], "sample_rc": rc or title},
        )
        cl["incidents"].append(inc_id)

    detected: List[Dict[str, Any]] = []
    for sig_hash, cl in clusters.items():
        if len(cl["incidents"]) < min_recurrence:
            continue
        existing = db.run_query(
            "SELECT problem_id, status FROM problems WHERE signature_hash = ?;",
            (sig_hash,),
            fetch_all=False,
        )
        prob_id = existing[0] if existing else f"PRB-{sig_hash[:6].upper()}"
        status = existing[1] if existing else "open"
        title = f"Recurring failure on {cl['service_id']}: {cl['key_basis'][:80]}"
        db.run_query(
            """
            INSERT INTO problems (problem_id, service_id, title, signature_hash, root_cause_hypothesis, status, recurrence_count, linked_incidents_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(problem_id) DO UPDATE SET
                recurrence_count = excluded.recurrence_count,
                linked_incidents_json = excluded.linked_incidents_json;
            """,
            (prob_id, cl["service_id"], title, sig_hash, cl["sample_rc"], status, len(cl["incidents"]), json.dumps(cl["incidents"])),
            commit=True,
        )
        for inc_id in cl["incidents"]:
            db.run_query("UPDATE incidents SET problem_id = ? WHERE incident_id = ?;", (prob_id, inc_id), commit=True)
        detected.append({
            "problem_id": prob_id,
            "service_id": cl["service_id"],
            "title": title,
            "recurrence_count": len(cl["incidents"]),
            "linked_incidents": cl["incidents"],
            "status": status,
        })

    return {"detected_count": len(detected), "problems": detected}


def close_incident(
    incident_id: str,
    emit_feedback: bool = True,
    category: str = "reliability_risk",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Closes an incident, optionally emits PSLC->PDLC regression feedback, and runs recurrence problem detection."""
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    db = StateDB(resolved_db)
    inc = _load_incident(db, incident_id)
    if not inc:
        return {"status": "error", "message": f"Incident not found: {incident_id}"}

    timeline = _append_timeline(inc["timeline"], "closed", f"Incident closed (emit_feedback={emit_feedback})")
    db.run_query(
        """
        UPDATE incidents
        SET status = 'closed', closed_at = CURRENT_TIMESTAMP,
            resolved_at = COALESCE(resolved_at, CURRENT_TIMESTAMP),
            mitigated_at = COALESCE(mitigated_at, CURRENT_TIMESTAMP),
            timeline_json = ?
        WHERE incident_id = ?;
        """,
        (json.dumps(timeline, ensure_ascii=False), incident_id),
        commit=True,
    )

    feedback_pkg = None
    if emit_feedback:
        feedback_pkg = emit_ops_feedback(
            incident_id=incident_id,
            service_id=inc["service_id"],
            category=category,
            summary=inc["title"],
            affected_files=inc["affected_files"],
            root_cause=inc["root_cause"],
            project_root=root,
            db_path=resolved_db,
        )
        # Preserve closed status & timestamps after emit_ops_feedback upsert
        db.run_query(
            "UPDATE incidents SET status = 'closed', closed_at = COALESCE(closed_at, CURRENT_TIMESTAMP) WHERE incident_id = ?;",
            (incident_id,),
            commit=True,
        )

    probs = detect_recurring_problems(service_id=inc["service_id"], project_root=root, db_path=resolved_db)
    append_audit_event("incident_closed", {"incident_id": incident_id, "service_id": inc["service_id"]}, project_root=root)
    return {
        "status": "closed",
        "incident": _load_incident(db, incident_id),
        "feedback_event": feedback_pkg,
        "detected_problems": probs.get("problems", []),
    }


def list_problems(service_id: str = "", project_root: Optional[str] = None, db_path: Optional[str] = None) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))
    if service_id:
        rows = db.run_query(
            "SELECT problem_id, service_id, title, status, recurrence_count, linked_incidents_json, linked_pdlc_task_id, workaround_runbook_id "
            "FROM problems WHERE service_id = ? ORDER BY recurrence_count DESC;",
            (service_id,),
            fetch_all=True,
        ) or []
    else:
        rows = db.run_query(
            "SELECT problem_id, service_id, title, status, recurrence_count, linked_incidents_json, linked_pdlc_task_id, workaround_runbook_id "
            "FROM problems ORDER BY recurrence_count DESC;",
            fetch_all=True,
        ) or []
    return {
        "count": len(rows),
        "problems": [
            {
                "problem_id": r[0],
                "service_id": r[1],
                "title": r[2],
                "status": r[3],
                "recurrence_count": r[4],
                "linked_incidents": json.loads(r[5] or "[]"),
                "linked_pdlc_task_id": r[6] or "",
                "workaround_runbook_id": r[7] or "",
            }
            for r in rows
        ],
    }


def update_problem(
    problem_id: str,
    status: str = "",
    linked_task_id: str = "",
    workaround_runbook_id: str = "",
    root_cause_hypothesis: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))
    row = db.run_query("SELECT problem_id, status FROM problems WHERE problem_id = ?;", (problem_id,), fetch_all=False)
    if not row:
        return {"status": "error", "message": f"Problem not found: {problem_id}"}
    new_status = status if status in PROBLEM_STATUSES else row[1]
    db.run_query(
        """
        UPDATE problems
        SET status = ?,
            linked_pdlc_task_id = CASE WHEN ? != '' THEN ? ELSE linked_pdlc_task_id END,
            workaround_runbook_id = CASE WHEN ? != '' THEN ? ELSE workaround_runbook_id END,
            root_cause_hypothesis = CASE WHEN ? != '' THEN ? ELSE root_cause_hypothesis END,
            resolved_at = CASE WHEN ? = 'resolved' THEN CURRENT_TIMESTAMP ELSE resolved_at END
        WHERE problem_id = ?;
        """,
        (new_status, linked_task_id, linked_task_id, workaround_runbook_id, workaround_runbook_id, root_cause_hypothesis, root_cause_hypothesis, new_status, problem_id),
        commit=True,
    )
    return {"status": "updated", "problem_id": problem_id, "problem_status": new_status}


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Day 2 Incident & Problem Lifecycle Manager")
    parser.add_argument(
        "action",
        choices=[
            "open", "triage", "mitigate", "postmortem", "close", "list", "show",
            "detect", "problem-detect", "problem-list", "problem-update", "resolve",
        ],
    )
    parser.add_argument("--id", default="", help="Incident or Problem ID")
    parser.add_argument("--service", default="", help="Service ID")
    parser.add_argument("--severity", default="sev2", help="Incident severity (sev1|sev2|sev3|sev4)")
    parser.add_argument("--env", default="prod", help="Environment (local|stage|prod)")
    parser.add_argument("--title", default="", help="Incident title")
    parser.add_argument("--commander", default="", help="Incident commander")
    parser.add_argument("--alert-source", default="manual", help="Alert origin")
    parser.add_argument("--impact", default="", help="Impact summary")
    parser.add_argument("--log-file", default="", help="Raw log file path for triage")
    parser.add_argument("--text", default="", help="Inline log text for triage")
    parser.add_argument("--connector", default="", help="Read-only local context connector name")
    parser.add_argument("--since", default="2h", help="Lookback window for external observability connectors during triage (default: 2h)")
    parser.add_argument("--files", nargs="*", default=[], help="Affected files")
    parser.add_argument("--root-cause", default="", help="Root cause description")
    parser.add_argument("--runbook", default="", help="Runbook ID for mitigation or problem workaround")
    parser.add_argument("--process", default="", help="Target process for mitigation")
    parser.add_argument("--hitl-token", default="", help="Approved single-use HITL token")
    parser.add_argument("--dry-run", action="store_true", help="Dry-run mitigation runbook")
    parser.add_argument("--approve", action="store_true", help="Approve postmortem")
    parser.add_argument("--approver", default="", help="Postmortem approver identity")
    parser.add_argument("--no-feedback", action="store_true", help="Skip automatic OpsFeedbackEvent on close")
    parser.add_argument("--category", default="reliability_risk", help="Ops feedback category")
    parser.add_argument("--status", dest="prob_status", default="", help="Problem status update")
    parser.add_argument("--task", default="", help="Linked PDLC Task ID for problem")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    if args.action == "open":
        if not args.service or not args.title:
            parser.error("open requires --service and --title")
        res: Dict[str, Any] = open_incident(
            service_id=args.service,
            title=args.title,
            severity=args.severity,
            env=args.env,
            commander=args.commander,
            alert_source=args.alert_source,
            impact_summary=args.impact,
            incident_id=args.id,
        )
    elif args.action == "triage":
        if not args.id:
            parser.error("triage requires --id")
        res = triage_incident(
            args.id,
            raw_log_text=args.text,
            log_file=args.log_file,
            connector_name=args.connector,
            affected_files=args.files,
            root_cause_hint=args.root_cause,
            since=args.since,
        )
    elif args.action == "mitigate":
        if not args.id or not args.runbook:
            parser.error("mitigate requires --id and --runbook")
        res = mitigate_incident(
            args.id,
            runbook_id=args.runbook,
            target_process=args.process,
            env=args.env,
            hitl_token=args.hitl_token,
            dry_run=args.dry_run,
        )
    elif args.action == "postmortem":
        if not args.id:
            parser.error("postmortem requires --id")
        res = generate_postmortem(args.id, root_cause=args.root_cause, approve=args.approve, approver=args.approver)
    elif args.action == "close":
        if not args.id:
            parser.error("close requires --id")
        res = close_incident(args.id, emit_feedback=not args.no_feedback, category=args.category)
    elif args.action == "show":
        if not args.id:
            parser.error("show requires --id")
        db = StateDB(resolve_db_path(project_root=get_project_root()))
        res = _load_incident(db, args.id) or {"status": "error", "message": f"Incident not found: {args.id}"}
    elif args.action == "list":
        db = StateDB(resolve_db_path(project_root=get_project_root()))
        if args.service:
            rows = db.run_query(
                "SELECT incident_id, service_id, severity, status, title, problem_id, created_at FROM incidents WHERE service_id = ? ORDER BY created_at DESC;",
                (args.service,),
                fetch_all=True,
            ) or []
        else:
            rows = db.run_query(
                "SELECT incident_id, service_id, severity, status, title, problem_id, created_at FROM incidents ORDER BY created_at DESC;",
                fetch_all=True,
            ) or []
        res = {
            "count": len(rows),
            "incidents": [
                {
                    "incident_id": r[0],
                    "service_id": r[1],
                    "severity": r[2],
                    "status": r[3],
                    "title": r[4],
                    "problem_id": r[5] or "",
                    "created_at": r[6],
                }
                for r in rows
            ],
        }
    elif args.action in ("detect", "problem-detect"):
        res = detect_recurring_problems(service_id=args.service)
    elif args.action == "problem-list":
        res = list_problems(service_id=args.service)
    elif args.action in ("problem-update", "resolve"):
        if not args.id:
            parser.error(f"{args.action} requires --id")
        st = "resolved" if args.action == "resolve" else args.prob_status
        res = update_problem(
            args.id,
            status=st,
            linked_task_id=args.task,
            workaround_runbook_id=args.runbook,
            root_cause_hypothesis=args.root_cause,
        )
    else:
        res = {"status": "error", "message": f"Unknown action: {args.action}"}

    print(json.dumps(res, indent=2, ensure_ascii=False))
    if isinstance(res, dict) and res.get("status") == "error":
        sys.exit(1)


if __name__ == "__main__":
    main()

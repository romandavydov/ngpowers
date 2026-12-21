#!/usr/bin/env python3
"""
pslc_bridge.py - Bidirectional PDLC <-> AI-PSLC Integration Bridge (ngpowers-bridge).
- Forward Contract: publishes OpsReadinessPackage & ChangePassport on merge/archival.
- Backward Contract: turns Production Incidents/Hotfixes into OpsFeedbackEvents,
  Knowledge Mesh lineage nodes, Hotspot File weights, and [ADDED] SCN-OPS-* Delta SDD drafts.
Supports both `local_db` and cross-repo `file_exchange` / `spec_store` transports.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import uuid
from collections import Counter
from typing import Any, Dict, List, Optional

from ngpowers.core.config import bootstrap_framework_paths, discover_git_repos, get_docs_path, get_project_root, load_profile, validate_safe_identifier
from ngpowers.core.policy_engine import append_audit_event
from ngpowers.core.state_db import StateDB, resolve_db_path

bootstrap_framework_paths()

FEEDBACK_CATEGORIES = {"minor_defect", "reliability_risk", "ops_requirement", "runbook_gap"}


def _detect_head_commit_sha(project_root: str, service_id: str = "", repo_dir: Optional[str] = None) -> str:
    """Best-effort short HEAD commit SHA lookup supporting single-repo and polyrepo workspaces."""
    ordered = []
    if repo_dir and os.path.exists(os.path.join(os.path.abspath(repo_dir), ".git")):
        ordered.append(os.path.abspath(repo_dir))
    repos = discover_git_repos(project_root)
    if service_id:
        for r in repos:
            if r.get("component") == service_id and r["path"] not in ordered:
                ordered.append(r["path"])
    for r in repos:
        if r["path"] not in ordered:
            ordered.append(r["path"])
    for repo_path in ordered or [project_root]:
        if not os.path.exists(os.path.join(repo_path, ".git")):
            continue
        try:
            res = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],
                cwd=repo_path,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
            )
            if res.returncode == 0 and res.stdout.strip():
                return res.stdout.strip()
        except Exception:
            continue
    return ""


def _exchange_dir(project_root: str, override_dir: Optional[str] = None) -> str:
    if override_dir:
        ex_dir = os.path.abspath(override_dir)
        os.makedirs(ex_dir, exist_ok=True)
        return ex_dir
    prof = load_profile(project_root)
    if str(prof.get("bridge_transport", "local_db")).lower() == "spec_store":
        try:
            from ngpowers.specs.spec_store import resolve_store_path, list_stores
            s_path = resolve_store_path(project_root=project_root)
            if not s_path:
                stores = list_stores()
                if len(stores) == 1:
                    cand = next(iter(stores.values())).get("path", "")
                    if cand and os.path.isdir(cand):
                        s_path = os.path.abspath(cand)
            if s_path:
                ex_dir = os.path.join(s_path, "exchange")
                os.makedirs(ex_dir, exist_ok=True)
                return ex_dir
        except Exception:
            pass
    ex_dir = os.path.join(project_root, ".ngpowers", "exchange")
    os.makedirs(ex_dir, exist_ok=True)
    return ex_dir


def publish_ops_readiness(
    task_id: str,
    service_id: str,
    commit_sha: str = "",
    changed_files: Optional[List[str]] = None,
    delta_spec_path: str = "",
    slo_targets: Optional[Dict[str, Any]] = None,
    criticality: Optional[str] = None,
    protected_processes: Optional[List[str]] = None,
    runbook_refs: Optional[List[str]] = None,
    rollback_plan_ref: str = "",
    owner: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
    exchange_dir: Optional[str] = None,
    repo_dir: Optional[str] = None,
    _emit_exchange: bool = True,
) -> Dict[str, Any]:
    """Forward Bridge Contract: registers service catalog readiness (preserving existing passport fields) and release ChangePassport."""
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))

    existing = db.run_query(
        "SELECT owner, criticality, slo_json, protected_processes_json, runbook_refs_json, rollback_plan_ref "
        "FROM service_catalog WHERE service_id = ?;",
        (service_id,),
        fetch_all=False,
    )

    if existing:
        eff_owner = owner.strip() if owner and owner.strip() else (existing[0] or "")
        eff_crit = criticality.strip() if criticality and criticality.strip() else (existing[1] or "medium")
        try:
            ex_slo = json.loads(existing[2] or "{}")
        except Exception:
            ex_slo = {}
        try:
            ex_prot = json.loads(existing[3] or "[]")
        except Exception:
            ex_prot = []
        try:
            ex_rbs = json.loads(existing[4] or "[]")
        except Exception:
            ex_rbs = []
        slo_obj = slo_targets if slo_targets else (ex_slo or {"latency_p99_ms": 200, "error_rate_pct": 0.1})
        prot = list(protected_processes) if protected_processes else ex_prot
        rbs = list(runbook_refs) if runbook_refs else (ex_rbs or ["base-service-restart"])
        eff_rb = rollback_plan_ref.strip() if rollback_plan_ref and rollback_plan_ref.strip() else (existing[5] or "")
    else:
        eff_owner = (owner or "").strip()
        eff_crit = (criticality or "medium").strip() or "medium"
        slo_obj = slo_targets or {"latency_p99_ms": 200, "error_rate_pct": 0.1}
        prot = list(protected_processes or [])
        rbs = list(runbook_refs or ["base-service-restart"])
        eff_rb = (rollback_plan_ref or "").strip()

    eff_sha = (commit_sha or "").strip() or _detect_head_commit_sha(root, service_id=service_id, repo_dir=repo_dir)

    catalog_unchanged = bool(
        existing
        and (existing[0] or "") == eff_owner
        and (existing[1] or "medium") == eff_crit
        and ex_slo == slo_obj
        and ex_prot == prot
        and ex_rbs == rbs
        and (existing[5] or "") == eff_rb
    )
    if not catalog_unchanged:
        db.run_query(
            """
            INSERT INTO service_catalog (service_id, owner, criticality, slo_json, protected_processes_json, runbook_refs_json, rollback_plan_ref, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(service_id) DO UPDATE SET
                owner = excluded.owner,
                criticality = excluded.criticality,
                slo_json = excluded.slo_json,
                protected_processes_json = excluded.protected_processes_json,
                runbook_refs_json = excluded.runbook_refs_json,
                rollback_plan_ref = excluded.rollback_plan_ref,
                updated_at = CURRENT_TIMESTAMP;
            """,
            (
                service_id,
                eff_owner,
                eff_crit,
                json.dumps(slo_obj),
                json.dumps(prot),
                json.dumps(rbs),
                eff_rb,
            ),
            commit=True,
        )

    passport_id = f"CP-{task_id}-{uuid.uuid4().hex[:6].upper()}"
    db.run_query(
        """
        INSERT INTO change_passports (passport_id, task_id, service_id, commit_sha, changed_files_json, delta_spec_path, blast_radius_json)
        VALUES (?, ?, ?, ?, ?, ?, '{}');
        """,
        (passport_id, task_id, service_id, eff_sha, json.dumps(changed_files or []), delta_spec_path),
        commit=True,
    )

    pkg = {
        "contract": "OpsReadinessPackage",
        "passport_id": passport_id,
        "task_id": task_id,
        "service_id": service_id,
        "owner": eff_owner,
        "criticality": eff_crit,
        "slo_targets": slo_obj,
        "protected_processes": prot,
        "runbook_refs": rbs,
        "rollback_plan_ref": eff_rb,
        "commit_sha": eff_sha,
        "changed_files": changed_files or [],
        "delta_spec_path": delta_spec_path,
    }

    transport = str(load_profile(root).get("bridge_transport", "local_db")).lower()
    if _emit_exchange and (exchange_dir or transport in ("file_exchange", "spec_store")):
        ex_file = os.path.join(_exchange_dir(root, override_dir=exchange_dir), f"ops_readiness_{task_id}.json")
        with open(ex_file, "w", encoding="utf-8") as f:
            json.dump(pkg, f, indent=2, ensure_ascii=False)
        pkg["exchange_file"] = os.path.relpath(ex_file, root).replace("\\", "/")

    return pkg


def emit_ops_feedback(
    incident_id: str,
    service_id: str,
    category: str = "reliability_risk",
    summary: str = "",
    affected_files: Optional[List[str]] = None,
    root_cause: str = "",
    review_sla_days: int = 14,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
    exchange_dir: Optional[str] = None,
    _emit_exchange: bool = True,
) -> Dict[str, Any]:
    """Backward Bridge Contract: turns Incident/Hotfix into Knowledge Mesh node + [ADDED] SCN-OPS-* Delta SDD."""
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))
    cat = category if category in FEEDBACK_CATEGORIES else "reliability_risk"

    # Link latest change passport as suspected release if present
    p_row = db.run_query(
        "SELECT passport_id FROM change_passports WHERE service_id = ? ORDER BY created_at DESC LIMIT 1;",
        (service_id,),
        fetch_all=False,
    )
    suspected_passport = p_row[0] if p_row else ""

    db.run_query(
        """
        INSERT INTO incidents (incident_id, service_id, severity, title, root_cause, suspected_passport_id, status)
        VALUES (?, ?, 'high', ?, ?, ?, 'resolved')
        ON CONFLICT(incident_id) DO UPDATE SET root_cause = excluded.root_cause, status = 'resolved', resolved_at = CURRENT_TIMESTAMP;
        """,
        (incident_id, service_id, summary or f"Incident {incident_id}", root_cause, suspected_passport),
        commit=True,
    )

    clean_inc = re.sub(r"[^A-Za-z0-9_-]", "-", incident_id).upper()
    scenario_id = f"SCN-OPS-{clean_inc}"
    event_id = f"FB-{uuid.uuid4().hex[:8].upper()}"

    # Generate draft Delta SDD for PDLC regression lock-in
    ops_task_dir = os.path.join(get_docs_path("active", root), f"OPS-{clean_inc}")
    os.makedirs(ops_task_dir, exist_ok=True)
    delta_file = os.path.join(ops_task_dir, f"ops_{clean_inc.lower()}.delta.md")
    delta_rel = os.path.relpath(delta_file, root).replace("\\", "/")

    target_spec_hint = (
        f"services/{service_id}/service_spec.md"
        if os.path.isdir(os.path.join(root, "services", service_id))
        else "service_spec.md"
    )
    delta_md = "\n".join([
        "---",
        f"task_id: OPS-{clean_inc}",
        f"service: {service_id}",
        f"target_spec: {target_spec_hint}",
        f"incident_id: {incident_id}",
        "---",
        "",
        f"# Ops Feedback Regression Spec: {incident_id}",
        "",
        f"### [{scenario_id}] Regression guard for {service_id} ({cat}) [ADDED]",
        "",
        "- **Type:** integration",
        "- **Revision:** 1.0.0",
        f"- **Given** service `{service_id}` operates under failure conditions observed in `{incident_id}`",
        f"- **When** the fault condition triggers ({summary or root_cause or 'production incident scenario'})",
        "- **Then** the service handles it gracefully and emits structured telemetry without regression",
        "",
    ])
    with open(delta_file, "w", encoding="utf-8") as f:
        f.write(delta_md)

    db.run_query(
        """
        INSERT INTO ops_feedback_events (event_id, incident_id, service_id, category, affected_files_json, generated_delta_path, scenario_id, summary, status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open');
        """,
        (event_id, incident_id, service_id, cat, json.dumps(affected_files or []), delta_rel, scenario_id, summary),
        commit=True,
    )

    km_node_id = f"KM-{clean_inc}"
    lineage = {
        "incident_id": incident_id,
        "service_id": service_id,
        "suspected_passport": suspected_passport,
        "scenario_id": scenario_id,
        "delta_spec": delta_rel,
        "affected_files": affected_files or [],
    }
    db.run_query(
        """
        INSERT INTO knowledge_mesh_nodes (
            node_id, node_type, service_id, title, lineage_json,
            review_sla_days, status, file_path, tags_json, summary
        )
        VALUES (?, 'incident_feedback', ?, ?, ?, ?, 'active', ?, ?, ?)
        ON CONFLICT(node_id) DO UPDATE SET
            lineage_json = excluded.lineage_json,
            file_path = excluded.file_path,
            tags_json = excluded.tags_json,
            summary = excluded.summary,
            last_reviewed_at = CURRENT_TIMESTAMP;
        """,
        (
            km_node_id,
            service_id,
            summary or incident_id,
            json.dumps(lineage),
            int(review_sla_days),
            delta_rel,
            json.dumps([cat, service_id, incident_id]),
            root_cause or summary or incident_id,
        ),
        commit=True,
    )

    fb_pkg = {
        "contract": "OpsFeedbackEvent",
        "event_id": event_id,
        "incident_id": incident_id,
        "service_id": service_id,
        "category": cat,
        "scenario_id": scenario_id,
        "generated_delta_path": delta_rel,
        "knowledge_mesh_node": km_node_id,
        "affected_files": affected_files or [],
        "summary": summary,
    }

    # Feed PSLC reliability incident directly into Product Discovery signal stream
    try:
        from ngpowers.observability.models import make_signal as _make_signal
        from ngpowers.ops.observability_connectors import persist_signals
        pslc_sig = _make_signal(
            source_type="pslc_ops",
            service_id=service_id,
            category="reliability",
            severity="high",
            metric_name=f"ops_feedback:{cat}",
            metric_value=incident_id,
            summary=f"PSLC feedback [{incident_id}] on {service_id}: {summary or root_cause or cat}",
            evidence_ref=delta_rel,
        )
        persist_signals([pslc_sig], project_root=root, db_path=db.db_path)
        fb_pkg["product_signal_id"] = pslc_sig["signal_id"]
    except Exception:
        pass

    transport = str(load_profile(root).get("bridge_transport", "local_db")).lower()
    if _emit_exchange and (exchange_dir or transport in ("file_exchange", "spec_store")):
        ex_file = os.path.join(_exchange_dir(root, override_dir=exchange_dir), f"ops_feedback_{event_id}.json")
        with open(ex_file, "w", encoding="utf-8") as f:
            json.dump(fb_pkg, f, indent=2, ensure_ascii=False)
        fb_pkg["exchange_file"] = os.path.relpath(ex_file, root).replace("\\", "/")

    return fb_pkg


def get_service_ops_warnings(
    service_id: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))

    if service_id:
        rows = db.run_query(
            "SELECT event_id, incident_id, service_id, category, scenario_id, generated_delta_path, summary, affected_files_json FROM ops_feedback_events WHERE status = 'open' AND service_id = ? ORDER BY created_at DESC;",
            (service_id,),
            fetch_all=True,
        ) or []
    else:
        rows = db.run_query(
            "SELECT event_id, incident_id, service_id, category, scenario_id, generated_delta_path, summary, affected_files_json FROM ops_feedback_events WHERE status = 'open' ORDER BY created_at DESC;",
            fetch_all=True,
        ) or []

    warnings = []
    hotspot_counter: Counter = Counter()
    for r in rows:
        af = json.loads(r[7] or "[]")
        for fp in af:
            hotspot_counter[fp] += 1
        warnings.append({
            "event_id": r[0],
            "incident_id": r[1],
            "service_id": r[2],
            "category": r[3],
            "scenario_id": r[4],
            "delta_path": r[5],
            "summary": r[6],
        })

    hotspots = [{"file": f, "incident_hits": c} for f, c in hotspot_counter.most_common(10)]
    return {"open_ops_warnings": warnings, "hotspot_files": hotspots}


def ingest_exchange_packages(
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
    exchange_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Consumes cross-repo exchange JSON artifacts into local state.db."""
    root = os.path.abspath(project_root or get_project_root())
    ex_dir = _exchange_dir(root, override_dir=exchange_dir)
    db = StateDB(resolve_db_path(db_path, project_root=root))
    imported = []

    if os.path.isdir(ex_dir):
        for fn in sorted(os.listdir(ex_dir)):
            if not fn.endswith(".json"):
                continue
            full = os.path.join(ex_dir, fn)
            try:
                with open(full, "r", encoding="utf-8") as f:
                    data = json.load(f)
                ctype = data.get("contract")
                if ctype == "OpsReadinessPackage":
                    publish_ops_readiness(
                        task_id=data["task_id"],
                        service_id=data["service_id"],
                        commit_sha=data.get("commit_sha", ""),
                        changed_files=data.get("changed_files", []),
                        delta_spec_path=data.get("delta_spec_path", ""),
                        slo_targets=data.get("slo_targets"),
                        criticality=data.get("criticality", "medium"),
                        protected_processes=data.get("protected_processes", []),
                        runbook_refs=data.get("runbook_refs", []),
                        rollback_plan_ref=data.get("rollback_plan_ref", ""),
                        owner=data.get("owner", ""),
                        project_root=root,
                        db_path=db.db_path,
                        _emit_exchange=False,
                    )
                    imported.append(fn)
                elif ctype == "OpsFeedbackEvent":
                    emit_ops_feedback(
                        incident_id=data["incident_id"],
                        service_id=data["service_id"],
                        category=data.get("category", "reliability_risk"),
                        summary=data.get("summary", ""),
                        affected_files=data.get("affected_files", []),
                        project_root=root,
                        db_path=db.db_path,
                        _emit_exchange=False,
                    )
                    imported.append(fn)
            except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
                print(f"Warning: Skipping malformed exchange file {fn}: {exc}", file=sys.stderr)
    return {"imported_files": imported, "count": len(imported)}


def record_release_deployment(
    service_id: str,
    task_id: str = "",
    environment: str = "prod",
    status: str = "succeeded",
    commit_sha: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
    repo_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Lightweight release deployment recorder feeding `deployments` and DORA metrics without full CI hooks."""
    clean_svc = validate_safe_identifier(service_id or "generic-service", "service_id")
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))
    eff_sha = (commit_sha or "").strip() or _detect_head_commit_sha(root, service_id=clean_svc, repo_dir=repo_dir)
    deployment_id = f"DEP-{uuid.uuid4().hex[:8].upper()}"

    cols_rows = db.run_query("PRAGMA table_info(deployments);", fetch_all=True) or []
    col_names = {r[1] for r in cols_rows if len(r) > 1}
    if "commit_sha" in col_names:
        db.run_query(
            "INSERT INTO deployments (deployment_id, task_id, service_id, environment, status, commit_sha) VALUES (?, ?, ?, ?, ?, ?);",
            (deployment_id, task_id, clean_svc, environment, status, eff_sha),
            commit=True,
        )
    else:
        db.run_query(
            "INSERT INTO deployments (deployment_id, task_id, service_id, environment, status) VALUES (?, ?, ?, ?, ?);",
            (deployment_id, task_id, clean_svc, environment, status),
            commit=True,
        )

    append_audit_event(
        "release_deployment_recorded",
        {
            "deployment_id": deployment_id,
            "service_id": clean_svc,
            "task_id": task_id,
            "environment": environment,
            "status": status,
            "commit_sha": eff_sha,
        },
        project_root=root,
    )
    return {
        "status": "recorded",
        "deployment_id": deployment_id,
        "service_id": clean_svc,
        "task_id": task_id,
        "environment": environment,
        "deployment_status": status,
        "commit_sha": eff_sha,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Bidirectional PDLC <-> AI-PSLC Bridge")
    parser.add_argument("action", choices=["publish-readiness", "emit-feedback", "warnings", "ingest", "record-deploy"])
    parser.add_argument("--task", default="", help="Task ID")
    parser.add_argument("--service", default="", help="Service ID")
    parser.add_argument("--incident", default="", help="Incident ID")
    parser.add_argument("--category", default="reliability_risk", choices=sorted(FEEDBACK_CATEGORIES))
    parser.add_argument("--summary", default="", help="Feedback summary")
    parser.add_argument("--files", nargs="*", default=[], help="Changed or affected files")
    parser.add_argument("--protected", nargs="*", default=None, help="Protected process names")
    parser.add_argument("--runbooks", nargs="*", default=None, help="Linked runbook IDs")
    parser.add_argument("--rollback", default="", help="Rollback plan ref")
    parser.add_argument("--commit", "--commit-sha", dest="commit_sha", default="", help="Release commit SHA (auto-detected if omitted)")
    parser.add_argument("--delta-spec", default="", help="Associated Delta SDD spec path")
    parser.add_argument("--owner", default="", help="Accountable service owner")
    parser.add_argument("--criticality", default=None, help="Optional service criticality override")
    parser.add_argument("--env", default="prod", choices=["local", "stage", "prod"], help="Deployment target environment")
    parser.add_argument("--status", default="succeeded", choices=["succeeded", "failed", "rolled_back", "degraded"], help="Deployment outcome status")
    parser.add_argument("--exchange-dir", default="", help="Optional shared exchange directory path")
    parser.add_argument("--project-root", "--root", "--dir", dest="project_root", default=None, help="Target project root directory")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    ex_dir_arg = args.exchange_dir or None
    if args.action == "publish-readiness":
        res = publish_ops_readiness(
            task_id=args.task or "TASK-MANUAL",
            service_id=args.service or "generic-service",
            commit_sha=args.commit_sha,
            changed_files=args.files,
            delta_spec_path=args.delta_spec,
            criticality=args.criticality,
            protected_processes=args.protected,
            runbook_refs=args.runbooks,
            rollback_plan_ref=args.rollback,
            owner=args.owner,
            project_root=args.project_root,
            exchange_dir=ex_dir_arg,
        )
    elif args.action == "emit-feedback":
        res = emit_ops_feedback(
            incident_id=args.incident or f"INC-{uuid.uuid4().hex[:6].upper()}",
            service_id=args.service or "generic-service",
            category=args.category,
            summary=args.summary,
            affected_files=args.files,
            project_root=args.project_root,
            exchange_dir=ex_dir_arg,
        )
    elif args.action == "ingest":
        res = ingest_exchange_packages(project_root=args.project_root, exchange_dir=ex_dir_arg)
    elif args.action == "record-deploy":
        res = record_release_deployment(
            service_id=args.service or "generic-service",
            task_id=args.task,
            environment=args.env,
            status=args.status,
            commit_sha=args.commit_sha,
            project_root=args.project_root,
        )
    else:
        res = get_service_ops_warnings(service_id=args.service, project_root=args.project_root)

    print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

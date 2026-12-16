#!/usr/bin/env python3
"""
policy_engine.py - Zero-dependency Declarative Policy Engine (PREVENT -> DETECT -> ENFORCE).
Loads Pure YAML/Python policies, evaluates checks with open/closed fail modes, records the 3
resolution forks (fix | risk_acceptance | policy_tech_debt), maintains a tamper-evident
hash-chained audit log (.ngpowers/audit.jsonl), and dispatches generic external policy hooks.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import yaml

_script_dir = os.path.dirname(os.path.realpath(__file__))
if _script_dir not in sys.path:  # mutate: disable  # equivalent: sys.path bootstrap
    sys.path.insert(0, _script_dir)

from load_config import (
    bootstrap_framework_paths,
    get_framework_root,
    get_governance_config,
    get_project_root,
    load_config,
    load_profile,
)
from state_db import StateDB, resolve_db_path

bootstrap_framework_paths()


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _compute_entry_hash(prev_hash: str, timestamp: str, event_type: str, payload: Dict[str, Any]) -> str:
    canonical = json.dumps(
        {"prev_hash": prev_hash, "timestamp": timestamp, "event_type": event_type, "payload": payload},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def append_audit_event(
    event_type: str,
    payload: Dict[str, Any],
    project_root: Optional[str] = None,
) -> Dict[str, Any]:
    """Appends a hash-chained tamper-evident audit entry into .ngpowers/audit.jsonl."""
    root = os.path.abspath(project_root or get_project_root())
    rel_audit = get_governance_config(root).get("audit_log_path", ".ngpowers/audit.jsonl")
    audit_path = os.path.join(root, rel_audit) if not os.path.isabs(rel_audit) else rel_audit
    os.makedirs(os.path.dirname(audit_path), exist_ok=True)
    try:
        from hygiene import rotate_jsonl_if_needed
        rotate_jsonl_if_needed(audit_path)
    except Exception:
        pass

    prev_hash = "GENESIS"
    if os.path.isfile(audit_path):
        with open(audit_path, "r", encoding="utf-8", errors="ignore") as f:
            last_line = ""
            for line in f:
                if line.strip():
                    last_line = line.strip()
            if last_line:
                try:
                    prev_hash = json.loads(last_line).get("hash", "GENESIS")
                except Exception:
                    prev_hash = "CORRUPTED"

    ts = _utc_now()
    entry_hash = _compute_entry_hash(prev_hash, ts, event_type, payload)
    record = {
        "prev_hash": prev_hash,
        "timestamp": ts,
        "event_type": event_type,
        "payload": payload,
        "hash": entry_hash,
    }
    with open(audit_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def verify_audit_chain(audit_path: Optional[str] = None, project_root: Optional[str] = None) -> Dict[str, Any]:
    """Verifies cryptographic hash-chain integrity across every record in audit.jsonl."""
    root = os.path.abspath(project_root or get_project_root())
    if not audit_path:
        rel_audit = get_governance_config(root).get("audit_log_path", ".ngpowers/audit.jsonl")
        audit_path = os.path.join(root, rel_audit) if not os.path.isabs(rel_audit) else rel_audit

    if not os.path.isfile(audit_path):
        return {"valid": True, "entries": 0, "message": "Audit log not yet created."}

    expected_prev = "GENESIS"
    count = 0
    with open(audit_path, "r", encoding="utf-8") as f:
        for line_no, raw in enumerate(f, start=1):
            line = raw.strip()
            if not line:
                continue
            count += 1
            try:
                rec = json.loads(line)
            except json.JSONDecodeError as exc:
                return {"valid": False, "entries": count, "broken_line": line_no, "reason": f"Invalid JSON: {exc}"}

            if rec.get("prev_hash") != expected_prev:
                return {"valid": False, "entries": count, "broken_line": line_no, "reason": "prev_hash mismatch"}

            calc = _compute_entry_hash(
                rec.get("prev_hash", ""),
                rec.get("timestamp", ""),
                rec.get("event_type", ""),
                rec.get("payload", {}),
            )
            if rec.get("hash") != calc:
                return {"valid": False, "entries": count, "broken_line": line_no, "reason": "SHA-256 tamper detected"}

            expected_prev = calc

    return {"valid": True, "entries": count, "head_hash": expected_prev}


def load_policies(project_root: Optional[str] = None) -> List[Dict[str, Any]]:
    """Loads framework default policies merged with project overrides in .ngpowers/policies/*.yml."""
    root = os.path.abspath(project_root or get_project_root())
    fw_root = get_framework_root()
    by_id: Dict[str, Dict[str, Any]] = {}

    sources = [os.path.join(fw_root, "templates", "policies", "default_policies.yml")]
    custom_dir = os.path.join(root, ".ngpowers", "policies")
    if os.path.isdir(custom_dir):
        for fn in sorted(os.listdir(custom_dir)):
            if fn.endswith((".yml", ".yaml")):
                sources.append(os.path.join(custom_dir, fn))

    for src in sources:
        if not os.path.isfile(src):
            continue
        try:
            with open(src, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
            items = data.get("policies", []) if isinstance(data, dict) else []
            for pol in items:
                if isinstance(pol, dict) and pol.get("policy_id"):
                    by_id[pol["policy_id"]] = pol
        except Exception:
            pass

    return list(by_id.values())


def get_applicable_policies(
    stage: str,
    component: str = "",
    env: str = "local",
    track: Optional[str] = None,
    project_root: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """PREVENT stage: retrieves policies matching current PEP stage, env, and track."""
    root = os.path.abspath(project_root or get_project_root())
    active_track = (track or load_profile(root).get("pdlc_depth", "standard")).lower()
    out: List[Dict[str, Any]] = []
    for pol in load_policies(root):
        peps = [str(p).lower() for p in pol.get("pep_points", [])]
        envs = [str(e).lower() for e in pol.get("environments", ["local", "stage", "prod"])]
        tracks = [str(t).lower() for t in pol.get("tracks", ["lite", "standard", "strict", "hotfix"])]
        if stage.lower() in peps and env.lower() in envs and active_track in tracks:
            entry = dict(pol)
            if component:
                entry["component"] = component
            out.append(entry)
    return out


def dispatch_external_hooks(
    event_payload: Dict[str, Any],
    project_root: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Dispatches generic configured CLI or Webhook policy hooks without corporate coupling."""
    root = os.path.abspath(project_root or get_project_root())
    hooks = get_governance_config(root).get("external_policy_hooks", []) or []
    results: List[Dict[str, Any]] = []
    for hook in hooks:
        if not isinstance(hook, dict):
            continue
        htype = str(hook.get("type", "")).lower()
        if htype == "cli" and hook.get("command"):
            try:
                proc = subprocess.run(
                    hook["command"],
                    input=json.dumps(event_payload),
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    shell=True,
                    capture_output=True,
                    timeout=int(hook.get("timeout", 5)),
                    cwd=root,
                )
                results.append({"hook": hook.get("name", "cli"), "ok": proc.returncode == 0, "stdout": proc.stdout[:300]})
            except Exception as exc:
                results.append({"hook": hook.get("name", "cli"), "ok": False, "error": str(exc)})
        elif htype == "webhook" and hook.get("url"):
            try:
                req = urllib.request.Request(
                    hook["url"],
                    data=json.dumps(event_payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=int(hook.get("timeout", 5))) as resp:
                    results.append({"hook": hook.get("name", "webhook"), "ok": 200 <= resp.status < 300, "status": resp.status})
            except Exception as exc:
                results.append({"hook": hook.get("name", "webhook"), "ok": False, "error": str(exc)})
    return results


def evaluate_policy(
    policy_id: str,
    passed: bool,
    details: str = "",
    task_id: str = "",
    stage: str = "merge",
    actor: str = "agent",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    fail_mode = str(get_governance_config(root).get("fail_mode", "closed")).lower()
    db = StateDB(resolve_db_path(db_path, project_root=root))

    if passed:
        decision = "ALLOW"
    else:
        # Check for an active non-expired risk acceptance
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        active_ra = db.run_query(
            "SELECT risk_owner, justification, expires_at FROM risk_acceptances WHERE policy_id = ? AND status = 'active' AND expires_at >= ? AND (task_id = '' OR task_id = ?) ORDER BY id DESC LIMIT 1;",
            (policy_id, today, task_id),
            fetch_all=False,
        )
        if active_ra:
            decision = "ALLOW_WITH_RISK_ACCEPTANCE"
            details = f"{details} [Accepted by {active_ra[0]} until {active_ra[2]}: {active_ra[1]}]"
        else:
            decision = "BLOCK" if fail_mode == "closed" else "ADVISORY"
            db.run_query(
                "INSERT INTO policy_violations (policy_id, task_id, stage, severity, resolution_fork, details) VALUES (?, ?, ?, ?, 'open', ?);",
                (policy_id, task_id, stage, "high" if fail_mode == "closed" else "low", details),
                commit=True,
            )

    payload = {
        "policy_id": policy_id,
        "task_id": task_id,
        "stage": stage,
        "actor": actor,
        "passed": passed,
        "decision": decision,
        "fail_mode": fail_mode,
        "details": details,
    }
    append_audit_event("policy_evaluation", payload, project_root=root)
    if get_governance_config(root).get("external_policy_hooks"):
        payload["external_hook_results"] = dispatch_external_hooks(payload, project_root=root)
    return payload


def resolve_violation_fork(
    policy_id: str,
    fork: str,
    task_id: str = "",
    risk_owner: str = "",
    justification: str = "",
    expires_at: str = "",
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Resolves a blocked policy violation via one of 3 forks: fix | risk_acceptance | policy_tech_debt."""
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))
    fork = fork.lower()
    if fork not in ("fix", "risk_acceptance", "policy_tech_debt"):
        raise ValueError("fork must be one of: fix, risk_acceptance, policy_tech_debt")

    if fork == "risk_acceptance":
        if not (risk_owner.strip() and justification.strip() and expires_at.strip()):
            raise ValueError("risk_acceptance fork requires non-empty risk_owner, justification, and expires_at (YYYY-MM-DD).")
        exp_clean = expires_at.strip()
        try:
            if len(exp_clean) != 10:
                raise ValueError("must be YYYY-MM-DD")
            datetime.strptime(exp_clean, "%Y-%m-%d")
        except ValueError as exc:
            raise ValueError("risk_acceptance expires_at must be a valid ISO date YYYY-MM-DD.") from exc
        db.run_query(
            "INSERT INTO risk_acceptances (policy_id, task_id, risk_owner, justification, expires_at, status) VALUES (?, ?, ?, ?, ?, 'active');",
            (policy_id, task_id, risk_owner.strip(), justification.strip(), exp_clean),
            commit=True,
        )

    db.run_query(
        "UPDATE policy_violations SET resolution_fork = ?, resolved_at = CURRENT_TIMESTAMP WHERE policy_id = ? AND task_id = ? AND resolution_fork = 'open';",
        (fork, policy_id, task_id),
        commit=True,
    )
    event = {
        "policy_id": policy_id,
        "task_id": task_id,
        "fork": fork,
        "risk_owner": risk_owner,
        "justification": justification,
        "expires_at": expires_at,
    }
    append_audit_event("policy_resolution_fork", event, project_root=root)
    return {"status": "resolved", **event}


def guardian_check(
    project_root: Optional[str] = None,
    task_id: str = "",
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """DETECT stage: independent artifact and governance verification without author reasoning bias."""
    root = os.path.abspath(project_root or get_project_root())
    db = StateDB(resolve_db_path(db_path, project_root=root))
    cfg = load_config(root)
    gov = cfg.get("governance", {})
    prof = load_profile(root)
    findings: List[Dict[str, Any]] = []

    if task_id:
        row = db.run_query(
            "SELECT accountable_human, track FROM tasks WHERE task_id = ?;",
            (task_id,),
            fetch_all=False,
        )
        if gov.get("require_accountable_human", True) and prof.get("pdlc_depth") == "strict":
            if not row or not (row[0] or "").strip():
                findings.append({
                    "policy_id": "POL-GOV-001",
                    "severity": "high",
                    "message": f"Task '{task_id}' missing accountable_human under Strict governance.",
                })

        # Check open high/critical vulnerabilities in state.db
        vulns = db.get_vulnerabilities(task_id)
        open_high = [v for v in vulns if v.get("status") == "open" and str(v.get("severity", "")).lower() in ("high", "critical")]
        if open_high:
            findings.append({
                "policy_id": "POL-SEC-001",
                "severity": "high",
                "message": f"{len(open_high)} open HIGH/CRITICAL vulnerabilities in state.db for {task_id}.",
            })

        # Check open QA defects in state.db
        defects = db.get_defects(task_id)
        open_defects = [d for d in defects if d.get("status") == "open"]
        if open_defects:
            findings.append({
                "policy_id": "POL-QUAL-001",
                "severity": "medium",
                "message": f"{len(open_defects)} open QA defect(s) in state.db for {task_id}.",
            })

        # Static Test Honesty Gate (diff-first, <0.5s)
        try:
            from validate_test_honesty import run_audit as run_honesty_audit
            honesty_res = run_honesty_audit(root, [], diff_only="auto")
            if not honesty_res.get("passed", True):
                rules_summary = ", ".join(
                    f"{r}={c}" for r, c in sorted((honesty_res.get("by_rule") or {}).items())
                )
                findings.append({
                    "policy_id": "POL-QUAL-001",
                    "severity": "high",
                    "message": (
                        f"Test Honesty Gate found {honesty_res.get('total_violations', 0)} "
                        f"violation(s) ({rules_summary})."
                    ),
                })
        except Exception:
            pass

        if prof.get("pdlc_depth") == "strict":
            svc_rows = db.run_query(
                "SELECT service_id, rollback_plan_ref FROM service_catalog WHERE lifecycle_stage != 'decommissioned';",
                fetch_all=True,
            ) or []
            missing_rb = [r[0] for r in svc_rows if not (r[1] or "").strip()]
            if missing_rb:
                findings.append({
                    "policy_id": "POL-OPS-001",
                    "severity": "high",
                    "message": f"Strict governance: service_catalog missing rollback_plan_ref for {', '.join(missing_rb)}.",
                })

    # Configurable PSLC ORR gate (pslc.orr_enforcement: strict_only | always | advisory | off | "")
    orr_mode = str((cfg.get("pslc") or {}).get("orr_enforcement", "strict_only")).strip().lower()
    advisory_warnings: List[Dict[str, Any]] = []
    needs_configuration: List[str] = []
    if orr_mode == "":
        needs_configuration.append("pslc.orr_enforcement")
        advisory_warnings.append({
            "policy_id": "POL-OPS-001",
            "severity": "low",
            "message": "pslc.orr_enforcement is not configured; ask user or run 'ngpowers reconfigure' to set strict_only | always | advisory | off.",
        })
    elif orr_mode != "off":
        orr_rows = db.run_query(
            "SELECT service_id, orr_status, lifecycle_stage FROM service_catalog WHERE lifecycle_stage != 'decommissioned';",
            fetch_all=True,
        ) or []
        unready = [r[0] for r in orr_rows if str(r[1] or "pending").lower() != "passed"]
        if unready:
            should_block = (orr_mode == "always") or (
                orr_mode == "strict_only" and prof.get("pdlc_depth") == "strict"
            )
            orr_finding = {
                "policy_id": "POL-OPS-001",
                "severity": "high" if should_block else "low",
                "message": f"Operational Readiness Review (ORR) not passed for service(s): {', '.join(unready)} (mode={orr_mode}).",
            }
            if should_block:
                findings.append(orr_finding)
            else:
                advisory_warnings.append(orr_finding)

    # Run static spec validation on task artifact dir or specs if present
    try:
        from validate_spec import validate_all_specs
        target_dir = None
        if task_id:
            art = db.get_artifact_dir(task_id)
            if art.get("status") == "success":
                cand = os.path.join(root, art["artifact_dir"])
                if os.path.isdir(cand):
                    target_dir = cand
        if target_dir:
            s_res = validate_all_specs(target=target_dir, project_root=root, strict=True)
            if not s_res.get("passed", True):
                findings.append({
                    "policy_id": "POL-ARCH-001",
                    "severity": "medium",
                    "message": f"Spec validator found {s_res.get('error_count')} error(s) in {task_id} specs.",
                })
    except Exception:
        pass

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    ra_rows = db.run_query(
        "SELECT policy_id, risk_owner, justification, expires_at FROM risk_acceptances "
        "WHERE status = 'active' AND expires_at >= ? AND (task_id = '' OR task_id = ?);",
        (today, task_id),
        fetch_all=True,
    ) or []
    accepted_map = {r[0]: r for r in ra_rows}
    remaining_findings: List[Dict[str, Any]] = []
    accepted_findings: List[Dict[str, Any]] = []
    for f in findings:
        pid = f.get("policy_id")
        if pid in accepted_map:
            _, owner, just, exp = accepted_map[pid]
            f_acc = dict(f)
            f_acc["risk_acceptance"] = {"risk_owner": owner, "justification": just, "expires_at": exp}
            accepted_findings.append(f_acc)
        else:
            remaining_findings.append(f)
    findings = remaining_findings

    passed = len(findings) == 0
    payload = {
        "status": "passed" if passed else ("blocked" if gov.get("fail_mode", "closed") == "closed" else "warning"),
        "passed": passed,
        "task_id": task_id,
        "findings": findings,
    }
    if accepted_findings:
        payload["accepted_findings"] = accepted_findings
    if advisory_warnings:
        payload["advisory_warnings"] = advisory_warnings
    if needs_configuration:
        payload["needs_configuration"] = needs_configuration
    append_audit_event("guardian_check", payload, project_root=root)
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Zero-Dependency Declarative Policy Engine")
    parser.add_argument("action", choices=["list", "prevent", "guardian", "evaluate", "resolve", "verify-audit"])
    parser.add_argument("--stage", default="design", help="PEP point (discovery|design|pre_commit|merge|runtime_tool)")
    parser.add_argument("--component", default="", help="Target component")
    parser.add_argument("--env", default="local", help="Environment (local|stage|prod)")
    parser.add_argument("--track", default=None, help="Track depth (lite|standard|strict|hotfix)")
    parser.add_argument("--task", default="", help="Task ID")
    parser.add_argument("--policy", default="", help="Policy ID")
    parser.add_argument("--passed", action="store_true", help="Mark evaluate passed")
    parser.add_argument("--failed", action="store_true", help="Mark evaluate failed")
    parser.add_argument("--fork", default="fix", choices=["fix", "risk_acceptance", "policy_tech_debt"])
    parser.add_argument("--owner", default="", help="Risk owner for risk_acceptance")
    parser.add_argument("--justification", default="", help="Justification for risk_acceptance")
    parser.add_argument("--expires", default="", help="Expiration date YYYY-MM-DD for risk_acceptance")
    parser.add_argument("--details", default="", help="Evaluation details")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    if args.action == "list":
        res = {"policies": load_policies()}
    elif args.action == "prevent":
        res = {"policies": get_applicable_policies(args.stage, args.component, args.env, args.track)}
    elif args.action == "guardian":
        res = guardian_check(task_id=args.task)
    elif args.action == "evaluate":
        is_passed = True if args.passed and not args.failed else (False if args.failed else True)
        res = evaluate_policy(args.policy or "POL-SEC-001", is_passed, details=args.details, task_id=args.task, stage=args.stage)
    elif args.action == "resolve":
        res = resolve_violation_fork(
            args.policy,
            args.fork,
            task_id=args.task,
            risk_owner=args.owner,
            justification=args.justification,
            expires_at=args.expires,
        )
    else:
        res = verify_audit_chain()

    print(json.dumps(res, indent=2, ensure_ascii=False))
    if isinstance(res, dict) and (res.get("valid") is False or res.get("decision") == "BLOCK" or res.get("status") == "blocked"):
        sys.exit(1)


if __name__ == "__main__":
    main()

"""Executable YAML runbook graph runner with ACP, HITL, dry-run validation, and auto-rollback."""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

import yaml

from ngpowers.core.acp_gate import (
    evaluate_acp_action,
    parse_safe_argv,
    post_action_verify,
    record_rollback_status,
    verify_hitl_token,
)
from ngpowers.core.config import get_project_root
from ngpowers.core.execution_backend import GuardrailsMiddleware
from ngpowers.core.policy_engine import append_audit_event
from ngpowers.core.state_db import StateDB, resolve_db_path
from ngpowers.ops.knowledge_mesh import query_nodes
from ngpowers.ops.runbook_store import (
    _check_canary_demotion,
    _find_runbook_file,
    _get_protected_processes,
    _is_readonly_runbook,
    _run_shell_cmd,
    eval_safe_condition,
)


def execute_runbook(
    runbook_id: str,
    target_process: str = "",
    target_env: str = "local",
    actor: str = "agent",
    dry_run: bool = False,
    hitl_token: str = "",
    params: Optional[Dict[str, Any]] = None,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Executes a YAML runbook graph with:
    - Dynamic CANDIDATE blocking until dry-run + human approval
    - Protected-process pre-flight blocking for mutating (R2+) runbooks
    - Real single-use HITL token verification via acp_gate.verify_hitl_token
    - Real context_fetch, knowledge_lookup, safe AST condition, acp_action, post_verify + auto-rollback, escalate
    """
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = resolve_db_path(db_path, project_root=root)
    db = StateDB(resolved_db)

    rb_path = _find_runbook_file(runbook_id, root)
    if not rb_path:
        return {"status": "error", "message": f"Runbook not found: {runbook_id}"}

    with open(rb_path, "r", encoding="utf-8") as f:
        rb = yaml.safe_load(f) or {}

    tier = str(rb.get("tier", "base")).lower()
    rb_status = str(rb.get("status", "APPROVED")).upper()
    service_id = str(rb.get("service", target_process or "generic-service"))
    if service_id == "generic-service" and target_process:
        service_id = target_process

    if tier == "dynamic" and rb_status != "APPROVED" and not dry_run:
        return {
            "status": "BLOCKED_CANDIDATE",
            "runbook_id": runbook_id,
            "message": f"Dynamic runbook '{runbook_id}' has status '{rb_status}'; pass --dry-run and approve first.",
        }

    protected = _get_protected_processes(service_id, rb, db)
    proc_norm = (target_process or "").strip().lower()
    is_readonly_rb = _is_readonly_runbook(rb)
    if proc_norm and proc_norm in protected and not is_readonly_rb:
        return {
            "status": "BLOCKED_PROTECTED_PROCESS",
            "runbook_id": runbook_id,
            "target_process": target_process,
            "protected_processes": protected,
            "message": f"Target '{target_process}' is protected and cannot be touched by automated runbook.",
        }

    canary_demoted = _check_canary_demotion(runbook_id, target_process or service_id, db)

    # Shared execution context passed across graph nodes
    ctx: Dict[str, Any] = {
        "runbook_id": runbook_id,
        "service_id": service_id,
        "target_process": proc_norm or service_id.lower(),
        "target_env": target_env,
        "dry_run": dry_run,
        "protected_processes": protected,
        "canary_demoted": canary_demoted,
        "service_owner": "",
        "service_tier": "tier2_standard",
        "params": dict(params or {}),
    }

    trace: List[Dict[str, Any]] = []
    last_action_id = ""
    last_rollback_cmd = ""
    last_auto_rollback = False
    rollback_outcome = ""
    failed = False
    skip_remaining_actions = False

    for node in rb.get("nodes", []):
        nid = node.get("id", "node")
        ntype = node.get("type", "noop")

        if ntype == "trigger":
            trace.append({"node": nid, "type": ntype, "status": "TRIGGERED", "service_id": service_id})

        elif ntype == "context_fetch":
            cat_row = db.run_query(
                "SELECT owner, criticality, tier, slo_json, rollback_plan_ref, lifecycle_stage "
                "FROM service_catalog WHERE service_id = ?;",
                (service_id,),
                fetch_all=False,
            )
            if cat_row:
                ctx["service_owner"] = cat_row[0] or ""
                ctx["service_criticality"] = cat_row[1] or "medium"
                ctx["service_tier"] = cat_row[2] or "tier2_standard"
                ctx["service_slo"] = json.loads(cat_row[3] or "{}")
                ctx["service_rollback_ref"] = cat_row[4] or ""
                ctx["lifecycle_stage"] = cat_row[5] or "active"
            fetch_cmd = node.get("command", "")
            cmd_out = ""
            if fetch_cmd and dry_run:
                _, fetch_err = parse_safe_argv(fetch_cmd, context=f"context_fetch {nid}")
                if fetch_err:
                    trace.append({"node": nid, "type": ntype, "status": "INVALID_COMMAND", "error": fetch_err})
                    failed = True
                    break
            if fetch_cmd and not dry_run:
                proc = _run_shell_cmd(fetch_cmd, root, timeout=20)
                cmd_out = str(proc.get("stdout", ""))[:300]
                ctx[f"{nid}_rc"] = proc.get("returncode", 1)
                ctx[f"{nid}_stdout"] = cmd_out
            trace.append({
                "node": nid,
                "type": ntype,
                "status": "DRY_RUN_OK" if (dry_run and fetch_cmd) else "FETCHED",
                "service_tier": ctx["service_tier"],
                "owner": ctx["service_owner"],
            })

        elif ntype == "knowledge_lookup":
            q_txt = str(node.get("query") or rb.get("description") or runbook_id)
            km_res = query_nodes(service_id=service_id, query=q_txt, limit=3, project_root=root, db_path=resolved_db)
            gm = GuardrailsMiddleware(root)
            sanitized_hits: List[Dict[str, Any]] = []
            for hit in km_res.get("nodes", []):
                if isinstance(hit, dict):
                    clean_hit = dict(hit)
                    for field in ("title", "summary"):
                        if isinstance(clean_hit.get(field), str):
                            clean_hit[field] = gm.sanitize_input(gm.redact_text(clean_hit[field]))
                    sanitized_hits.append(clean_hit)
                else:
                    sanitized_hits.append(hit)
            ctx["knowledge_hits"] = sanitized_hits
            ctx["knowledge_count"] = km_res.get("count", 0)
            trace.append({"node": nid, "type": ntype, "status": "OK", "hits": km_res.get("count", 0)})

        elif ntype == "condition":
            expr = str(node.get("expr", "")).strip()
            on_false = str(node.get("on_false", "skip")).lower()
            try:
                cond_ok = eval_safe_condition(expr, ctx)
            except ValueError as exc:
                trace.append({"node": nid, "type": ntype, "status": "INVALID_EXPR", "error": str(exc)})
                failed = True
                break
            if cond_ok:
                trace.append({"node": nid, "type": ntype, "status": "TRUE", "expr": expr})
            else:
                trace.append({"node": nid, "type": ntype, "status": "FALSE", "expr": expr, "action": on_false})
                if on_false == "fail":
                    failed = True
                    break
                if on_false in ("skip", "escalate"):
                    skip_remaining_actions = True
                    if on_false == "escalate":
                        failed = True

        elif ntype == "acp_action":
            if skip_remaining_actions:
                trace.append({"node": nid, "type": ntype, "status": "SKIPPED_BY_CONDITION"})
                continue

            action_resource = target_process or service_id
            action_op = node.get("op", "restart_service")
            rb_cmd = str(node.get("rollback_cmd") or "").strip()
            rb_plan = str(node.get("rollback_plan") or rb_cmd).strip()

            token_verified = False
            if hitl_token and not dry_run:
                tok_res = verify_hitl_token(
                    hitl_token,
                    target_resource=action_resource,
                    target_env=target_env,
                    consume=False,
                    expected_action=action_op,
                    project_root=root,
                    db_path=resolved_db,
                )
                if not tok_res.get("valid"):
                    trace.append({"node": nid, "type": ntype, "status": "INVALID_HITL_TOKEN", "detail": tok_res["message"]})
                    return {
                        "status": "INVALID_HITL_TOKEN",
                        "runbook_id": runbook_id,
                        "code": tok_res.get("code", "INVALID_TOKEN"),
                        "message": tok_res["message"],
                        "trace": trace,
                    }
                token_verified = True
                last_action_id = tok_res["action_id"]

            if not token_verified:
                acp_res = evaluate_acp_action(
                    actor_role=actor,
                    action=action_op,
                    target_resource=action_resource,
                    target_env=target_env,
                    reversibility=node.get("reversibility", "reversible"),
                    rollback_plan=rb_plan,
                    reasoning_summary=f"Runbook {runbook_id} node {nid}",
                    project_root=root,
                    db_path=resolved_db,
                    force_hitl=bool(canary_demoted and not dry_run),
                )
                last_action_id = acp_res["action_id"]
                if acp_res["decision"] == "DENY":
                    trace.append({"node": nid, "type": ntype, "status": "DENY", "detail": acp_res["reason"]})
                    failed = True
                    break
                if (acp_res["decision"] == "REQUIRE_HITL" or canary_demoted) and not dry_run:
                    tok_out = acp_res.get("approval_token", "")
                    status_lbl = "DEMOTED_HITL" if canary_demoted else "WAITING_HITL"
                    trace.append({"node": nid, "type": ntype, "status": status_lbl, "token": tok_out})
                    return {
                        "status": status_lbl,
                        "runbook_id": runbook_id,
                        "canary_demoted": canary_demoted,
                        "approval_token": tok_out,
                        "trace": trace,
                    }
            else:
                verify_hitl_token(
                    hitl_token,
                    target_resource=action_resource,
                    target_env=target_env,
                    consume=True,
                    expected_action=action_op,
                    project_root=root,
                    db_path=resolved_db,
                )

            last_rollback_cmd = rb_cmd
            last_auto_rollback = bool(node.get("auto_rollback", False))

            if dry_run:
                action_cmd_str = str(node.get("command", "") or "").strip()
                if action_cmd_str:
                    _, act_err = parse_safe_argv(action_cmd_str, context=f"acp_action {nid}")
                    if act_err:
                        trace.append({"node": nid, "type": ntype, "status": "INVALID_COMMAND", "error": act_err})
                        failed = True
                        break
                if rb_cmd:
                    _, rb_err = parse_safe_argv(rb_cmd, context=f"acp_action {nid} rollback_cmd")
                    if rb_err:
                        trace.append({"node": nid, "type": ntype, "status": "INVALID_COMMAND", "error": rb_err})
                        failed = True
                        break
                trace.append({"node": nid, "type": ntype, "status": "DRY_RUN_OK", "command": node.get("command", "")})
            else:
                cmd = str(node.get("command", "")).strip()
                if cmd:
                    proc = _run_shell_cmd(cmd, root, timeout=30)
                    ctx[f"{nid}_rc"] = proc.get("returncode", 1)
                    ctx[f"{nid}_stdout"] = str(proc.get("stdout", ""))[:300]
                    if proc.get("returncode", 1) != 0:
                        trace.append({"node": nid, "type": ntype, "status": "FAILED", "stderr": str(proc.get("stderr", ""))[:200]})
                        failed = True
                        break
                trace.append({"node": nid, "type": ntype, "status": "EXECUTED", "action_id": last_action_id})

        elif ntype == "post_verify":
            if skip_remaining_actions:
                trace.append({"node": nid, "type": ntype, "status": "SKIPPED_BY_CONDITION"})
                continue
            if dry_run:
                vcmd_str = str(node.get("command", "") or "").strip()
                if vcmd_str:
                    _, v_err = parse_safe_argv(vcmd_str, context=f"post_verify {nid}")
                    if v_err:
                        trace.append({"node": nid, "type": ntype, "status": "INVALID_COMMAND", "error": v_err})
                        failed = True
                        break
                vrb_str = str(node.get("rollback_cmd", "") or "").strip()
                if vrb_str:
                    _, vrb_err = parse_safe_argv(vrb_str, context=f"post_verify {nid} rollback_cmd")
                    if vrb_err:
                        trace.append({"node": nid, "type": ntype, "status": "INVALID_COMMAND", "error": vrb_err})
                        failed = True
                        break
                trace.append({"node": nid, "type": ntype, "status": "DRY_RUN_OK"})
            else:
                vcmd = node.get("command") or None
                ver = post_action_verify(last_action_id or f"RB-{runbook_id}", verify_cmd=vcmd, project_root=root, db_path=resolved_db)
                trace.append({"node": nid, "type": ntype, "status": ver["post_verify_status"], "passed": ver["passed"]})
                if not ver["passed"]:
                    failed = True
                    should_rb = bool(node.get("auto_rollback", last_auto_rollback))
                    rb_exec_cmd = str(node.get("rollback_cmd") or last_rollback_cmd).strip()
                    if should_rb and rb_exec_cmd:
                        rb_proc = _run_shell_cmd(rb_exec_cmd, root, timeout=30)
                        rb_ok = rb_proc.get("returncode", 1) == 0
                        rollback_outcome = "rollback_succeeded" if rb_ok else "rollback_failed"
                        if last_action_id:
                            record_rollback_status(last_action_id, rollback_outcome, project_root=root, db_path=resolved_db)
                        trace.append({
                            "node": f"{nid}_auto_rollback",
                            "type": "auto_rollback",
                            "status": rollback_outcome.upper(),
                            "command": rb_exec_cmd,
                        })
                    break

        elif ntype == "escalate":
            if failed:
                trace.append({
                    "node": nid,
                    "type": ntype,
                    "status": "ESCALATED",
                    "escalate_to": ctx.get("service_owner") or "oncall-sre",
                    "rollback_outcome": rollback_outcome,
                })
            else:
                trace.append({"node": nid, "type": ntype, "status": "SKIPPED"})
        else:
            trace.append({"node": nid, "type": ntype, "status": "OK"})

    if dry_run and not failed and tier == "dynamic":
        rb["dry_run_passed"] = True
        with open(rb_path, "w", encoding="utf-8") as f:
            yaml.dump(rb, f, default_flow_style=False, allow_unicode=True, sort_keys=False)

    final_status = "FAILED" if failed else ("DRY_RUN_PASSED" if dry_run else "SUCCEEDED")
    append_audit_event(
        "runbook_execution",
        {"runbook_id": runbook_id, "status": final_status, "dry_run": dry_run, "rollback_outcome": rollback_outcome},
        project_root=root,
    )
    return {
        "status": final_status,
        "runbook_id": runbook_id,
        "tier": tier,
        "dry_run": dry_run,
        "canary_demoted": canary_demoted,
        "rollback_outcome": rollback_outcome,
        "trace": trace,
    }

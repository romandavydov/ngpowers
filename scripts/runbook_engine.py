#!/usr/bin/env python3
"""
runbook_engine.py - Executable YAML Runbook Engine for AI-PSLC v2.0 (Base / Custom / Dynamic).
Enforces protected_processes pre-flight, ACP R0-R5 gate with real single-use HITL token
verification, safe AST condition evaluation, context_fetch & knowledge_lookup nodes,
post_verify with automatic rollback execution, dynamic CANDIDATE -> dry-run -> review
promotion lifecycle, and canary auto-demotion to HITL on repeated verification failures.
"""

import argparse
import ast
import json
import operator
import os
import sys
from typing import Any, Dict, List, Optional
import yaml

_script_dir = os.path.dirname(os.path.realpath(__file__))
if _script_dir not in sys.path:
    sys.path.insert(0, _script_dir)

from acp_gate import evaluate_acp_action, post_action_verify, record_rollback_status, verify_hitl_token
from execution_backend import get_execution_backend
from knowledge_mesh import query_nodes
from load_config import (
    bootstrap_framework_paths,
    ensure_within_root,
    get_framework_root,
    get_project_root,
    validate_safe_identifier,
)
from policy_engine import append_audit_event
from state_db import StateDB, resolve_db_path

bootstrap_framework_paths()

_CMP_OPS = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
}


def _eval_ast_node(node: ast.AST, ctx: Dict[str, Any]) -> Any:
    if isinstance(node, ast.Expression):
        return _eval_ast_node(node.body, ctx)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return ctx.get(node.id)
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        vals = [_eval_ast_node(el, ctx) for el in node.elts]
        return tuple(vals) if isinstance(node, ast.Tuple) else vals
    if isinstance(node, ast.Attribute):
        base = _eval_ast_node(node.value, ctx)
        if isinstance(base, dict):
            return base.get(node.attr)
        return None
    if isinstance(node, ast.Subscript):
        base = _eval_ast_node(node.value, ctx)
        key = _eval_ast_node(node.slice, ctx)
        if isinstance(base, dict):
            return base.get(key)
        if isinstance(base, (list, tuple)) and isinstance(key, int) and -len(base) <= key < len(base):
            return base[key]
        return None
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return not bool(_eval_ast_node(node.operand, ctx))
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            return all(bool(_eval_ast_node(v, ctx)) for v in node.values)
        if isinstance(node.op, ast.Or):
            return any(bool(_eval_ast_node(v, ctx)) for v in node.values)
    if isinstance(node, ast.Compare):
        left = _eval_ast_node(node.left, ctx)
        for op, comp in zip(node.ops, node.comparators):
            fn = _CMP_OPS.get(type(op))
            if fn is None:
                raise ValueError(f"Unsupported condition operator: {type(op).__name__}")
            right = _eval_ast_node(comp, ctx)
            if not fn(left, right):
                return False
            left = right
        return True
    raise ValueError(f"Unsupported expression node in runbook condition: {type(node).__name__}")


def eval_safe_condition(expr: str, ctx: Dict[str, Any]) -> bool:
    """Safely evaluates a deterministic boolean condition against runbook runtime ctx (no eval())."""
    cleaned = (expr or "").strip()
    if not cleaned:
        return True
    tree = ast.parse(cleaned, mode="eval")
    return bool(_eval_ast_node(tree, ctx))


def _find_runbook_file(runbook_id: str, project_root: str) -> Optional[str]:
    fw_root = get_framework_root()
    proj_rb_root = os.path.join(project_root, ".ngpowers", "runbooks")
    fw_rb_root = os.path.join(fw_root, "templates", "runbooks")

    if os.path.isfile(runbook_id):
        for allowed_root in (proj_rb_root, fw_rb_root):
            try:
                return ensure_within_root(allowed_root, runbook_id, "runbook_path")
            except ValueError:
                continue
        return None

    try:
        safe_id = validate_safe_identifier(runbook_id, "runbook_id")
    except ValueError:
        return None

    candidates = []
    for tier in ("dynamic", "custom", "base"):
        for ext in (".yml", ".yaml"):
            candidates.append((proj_rb_root, os.path.join(proj_rb_root, tier, f"{safe_id}{ext}")))
            candidates.append((proj_rb_root, os.path.join(proj_rb_root, tier, f"{safe_id.replace('-', '_')}{ext}")))
    for ext in (".yml", ".yaml"):
        candidates.append((fw_rb_root, os.path.join(fw_rb_root, f"{safe_id}{ext}")))
        candidates.append((fw_rb_root, os.path.join(fw_rb_root, f"{safe_id.replace('-', '_')}{ext}")))

    for allowed_root, c in candidates:
        if os.path.isfile(c):
            return ensure_within_root(allowed_root, c, "runbook_path")
    return None


def list_runbooks(service_id: str = "", project_root: Optional[str] = None) -> List[Dict[str, Any]]:
    """Lists all available project and framework runbooks with metadata."""
    root = os.path.abspath(project_root or get_project_root())
    fw_root = get_framework_root()
    dirs = [
        os.path.join(root, ".ngpowers", "runbooks", "dynamic"),
        os.path.join(root, ".ngpowers", "runbooks", "custom"),
        os.path.join(root, ".ngpowers", "runbooks", "base"),
        os.path.join(fw_root, "templates", "runbooks"),
    ]
    seen: Dict[str, Dict[str, Any]] = {}
    for d in dirs:
        if not os.path.isdir(d):
            continue
        for fn in sorted(os.listdir(d)):
            if not fn.endswith((".yml", ".yaml")):
                continue
            full = os.path.join(d, fn)
            try:
                with open(full, "r", encoding="utf-8") as f:
                    data = yaml.safe_load(f) or {}
                rb_id = str(data.get("runbook_id") or os.path.splitext(fn)[0])
                if rb_id in seen:
                    continue
                rb_svc = str(data.get("service", "generic-service"))
                if service_id and rb_svc not in ("generic-service", "", service_id):
                    continue
                seen[rb_id] = {
                    "runbook_id": rb_id,
                    "tier": str(data.get("tier", "base")).lower(),
                    "status": str(data.get("status", "APPROVED")).upper(),
                    "service": rb_svc,
                    "description": str(data.get("description", "")),
                    "tags": list(data.get("tags") or []),
                    "path": full,
                }
            except Exception:
                continue
    return list(seen.values())


def _get_protected_processes(service_id: str, rb_data: Dict[str, Any], db: StateDB) -> List[str]:
    protected = {str(p).lower() for p in (rb_data.get("protected_processes") or [])}
    if service_id:
        row = db.run_query(
            "SELECT protected_processes_json FROM service_catalog WHERE service_id = ?;",
            (service_id,),
            fetch_all=False,
        )
        if row and row[0]:
            try:
                for p in json.loads(row[0]):
                    protected.add(str(p).lower())
            except Exception:
                pass
    return sorted(protected)


def _check_canary_demotion(runbook_id: str, target_resource: str, db: StateDB) -> bool:
    """Returns True if recent verified executions show >=2 consecutive failures (canary demotion -> HITL)."""
    rows = db.run_query(
        """
        SELECT post_verify_status, decision FROM acp_audit_log
        WHERE target_resource IN (?, ?)
          AND (post_verify_status IN ('verified_ok', 'verified_failed') OR decision = 'DENY')
        ORDER BY created_at DESC, rowid DESC LIMIT 2;
        """,
        (target_resource, f"runbook:{runbook_id}"),
        fetch_all=True,
    ) or []
    if len(rows) >= 2 and all(r[0] == "verified_failed" or r[1] == "DENY" for r in rows[:2]):
        return True
    return False


def _run_shell_cmd(cmd: str, root: str, timeout: int = 30) -> Dict[str, Any]:
    backend = get_execution_backend(root)
    if os.name == "nt":
        return backend.execute(cmd, cwd=root, timeout=timeout, shell=True)
    return backend.execute(["sh", "-c", cmd], cwd=root, timeout=timeout)


def propose_dynamic_runbook(
    runbook_id: str,
    service: str,
    action_cmd: str,
    rollback_cmd: str,
    verify_cmd: str = "echo ok",
    description: str = "",
    project_root: Optional[str] = None,
) -> Dict[str, Any]:
    """Creates a new CANDIDATE dynamic runbook requiring passing dry-run and human approval."""
    runbook_id = validate_safe_identifier(runbook_id, "runbook_id")
    root = os.path.abspath(project_root or get_project_root())
    dyn_dir = os.path.join(root, ".ngpowers", "runbooks", "dynamic")
    os.makedirs(dyn_dir, exist_ok=True)
    rb_path = ensure_within_root(dyn_dir, os.path.join(dyn_dir, f"{runbook_id}.yml"), "runbook_path")

    data = {
        "runbook_id": runbook_id,
        "version": "2.0",
        "tier": "dynamic",
        "status": "CANDIDATE",
        "dry_run_passed": False,
        "approved_by": "",
        "service": service,
        "description": description or f"Dynamic runbook candidate for {service}",
        "protected_processes": ["postgres", "postgresql", "redis-server", "sshd"],
        "nodes": [
            {"id": "trigger", "type": "trigger", "description": f"Proposed dynamic mitigation for {service}"},
            {"id": "context_fetch", "type": "context_fetch", "description": "Load service catalog metadata"},
            {
                "id": "check_protected",
                "type": "condition",
                "expr": "target_process not in protected_processes",
                "on_false": "fail",
                "description": "Protected process safety check",
            },
            {
                "id": "execute_patch",
                "type": "acp_action",
                "op": "patch_service",
                "reversibility": "reversible",
                "command": action_cmd,
                "rollback_cmd": rollback_cmd,
                "rollback_plan": rollback_cmd,
                "auto_rollback": bool(rollback_cmd.strip()),
            },
            {"id": "verify", "type": "post_verify", "command": verify_cmd or "echo ok", "auto_rollback": bool(rollback_cmd.strip())},
            {"id": "escalate", "type": "escalate", "description": "Escalate if post_verify fails"},
        ],
    }
    with open(rb_path, "w", encoding="utf-8") as f:
        yaml.dump(data, f, default_flow_style=False, allow_unicode=True, sort_keys=False)

    append_audit_event("runbook_proposed", {"runbook_id": runbook_id, "service": service, "status": "CANDIDATE"}, project_root=root)
    return {"status": "CANDIDATE", "runbook_id": runbook_id, "path": rb_path}


def approve_dynamic_runbook(
    runbook_id: str,
    approver: str,
    project_root: Optional[str] = None,
) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    if not approver.strip():
        return {"status": "error", "message": "Non-empty approver is required."}
    rb_path = _find_runbook_file(runbook_id, root)
    if not rb_path:
        return {"status": "error", "message": f"Runbook not found: {runbook_id}"}

    with open(rb_path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}

    if not data.get("dry_run_passed"):
        return {
            "status": "error",
            "message": f"Dynamic runbook '{runbook_id}' must pass --dry-run before human approval.",
        }

    data["status"] = "APPROVED"
    data["approved_by"] = approver.strip()
    with open(rb_path, "w", encoding="utf-8") as f:
        yaml.dump(data, f, default_flow_style=False, allow_unicode=True, sort_keys=False)

    append_audit_event("runbook_approved", {"runbook_id": runbook_id, "approved_by": approver.strip()}, project_root=root)
    return {"status": "APPROVED", "runbook_id": runbook_id, "approved_by": approver.strip()}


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
    - Protected-process pre-flight blocking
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
    if proc_norm and proc_norm in protected:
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
            ctx["knowledge_hits"] = km_res.get("nodes", [])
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

            # Check whether a pre-approved HITL token was provided for live execution
            token_verified = False
            if hitl_token and not dry_run:
                tok_res = verify_hitl_token(
                    hitl_token,
                    target_resource=action_resource,
                    target_env=target_env,
                    consume=False,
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
                )
                last_action_id = acp_res["action_id"]
                if acp_res["decision"] == "DENY":
                    trace.append({"node": nid, "type": ntype, "status": "DENY", "detail": acp_res["reason"]})
                    failed = True
                    break
                if (acp_res["decision"] == "REQUIRE_HITL" or canary_demoted) and not dry_run:
                    # Issue a fresh HITL token if canary demotion forced HITL on an otherwise ALLOW decision
                    tok_out = acp_res.get("approval_token", "")
                    if canary_demoted and not tok_out:
                        forced = evaluate_acp_action(
                            actor_role=actor,
                            action=action_op,
                            target_resource=action_resource,
                            target_env="prod",
                            reversibility=node.get("reversibility", "reversible"),
                            rollback_plan=rb_plan,
                            reasoning_summary=f"Canary-demoted runbook {runbook_id} requires HITL",
                            project_root=root,
                            db_path=resolved_db,
                        )
                        tok_out = forced.get("approval_token", "")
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
                # Consume single-use HITL token right before live execution
                verify_hitl_token(
                    hitl_token,
                    target_resource=action_resource,
                    target_env=target_env,
                    consume=True,
                    project_root=root,
                    db_path=resolved_db,
                )

            last_rollback_cmd = rb_cmd
            last_auto_rollback = bool(node.get("auto_rollback", False))

            if dry_run:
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
                trace.append({"node": nid, "type": ntype, "status": "DRY_RUN_OK"})
            else:
                vcmd = node.get("command") or None
                ver = post_action_verify(last_action_id or f"RB-{runbook_id}", verify_cmd=vcmd, project_root=root, db_path=resolved_db)
                trace.append({"node": nid, "type": ntype, "status": ver["post_verify_status"], "passed": ver["passed"]})
                if not ver["passed"]:
                    failed = True
                    # Auto-rollback if configured and rollback_cmd exists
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


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Executable YAML Runbook Engine v2.0")
    parser.add_argument("action", choices=["exec", "propose", "approve", "list"])
    parser.add_argument("--id", default="", help="Runbook ID")
    parser.add_argument("--service", default="generic-service", help="Service ID")
    parser.add_argument("--process", default="", help="Target OS process/unit")
    parser.add_argument("--env", default="local", help="Environment (local|stage|prod)")
    parser.add_argument("--dry-run", action="store_true", help="Simulate runbook & check protected/ACP gates")
    parser.add_argument("--hitl-token", default="", help="Approved single-use HITL token from acp approve")
    parser.add_argument("--cmd", default="", help="Command for propose (required for propose action)")
    parser.add_argument("--rollback", default="", help="Rollback command for propose")
    parser.add_argument("--verify-cmd", default="echo ok", help="Post-verify command for propose")
    parser.add_argument("--approver", default="", help="Human approver for dynamic promotion")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    if args.action == "list":
        res: Any = {"runbooks": list_runbooks(service_id="" if args.service == "generic-service" else args.service)}
    elif args.action == "propose":
        if not args.id or not args.cmd.strip():
            parser.error("propose requires --id and non-empty --cmd")
        res = propose_dynamic_runbook(args.id, args.service, args.cmd, args.rollback, verify_cmd=args.verify_cmd)
    elif args.action == "approve":
        if not args.id:
            parser.error("approve requires --id")
        res = approve_dynamic_runbook(args.id, args.approver)
    else:
        if not args.id:
            parser.error("exec requires --id")
        res = execute_runbook(
            args.id,
            target_process=args.process or args.service,
            target_env=args.env,
            dry_run=args.dry_run,
            hitl_token=args.hitl_token,
        )

    print(json.dumps(res, indent=2, ensure_ascii=False))
    if isinstance(res, dict) and res.get("status") in (
        "error",
        "FAILED",
        "BLOCKED_PROTECTED_PROCESS",
        "BLOCKED_CANDIDATE",
        "INVALID_HITL_TOKEN",
    ):
        sys.exit(1)


if __name__ == "__main__":
    main()

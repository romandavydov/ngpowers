"""Runbook catalog discovery, safe AST condition evaluation, command execution, and dynamic lifecycle."""

from __future__ import annotations

import ast
import json
import operator
import os
import shutil
import subprocess
from typing import Any, Dict, List, Optional

import yaml

from ngpowers.core.acp_gate import (
    AUTONOMY_RANK,
    _required_autonomy,
    is_disallowed_approver,
    parse_safe_argv,
)
from ngpowers.core.config import (
    ensure_within_root,
    get_framework_root,
    get_project_root,
    validate_safe_identifier,
)
from ngpowers.core.execution_backend import (
    GuardrailsMiddleware,
    LocalProcessBackend,
    get_execution_backend,
)
from ngpowers.core.policy_engine import append_audit_event
from ngpowers.core.state_db import StateDB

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


def _is_readonly_runbook(rb: Dict[str, Any]) -> bool:
    """Return True when every acp_action node in the runbook is strictly read-only (R0/R1)."""
    for node in rb.get("nodes", []):
        if node.get("type") != "acp_action":
            continue
        op = str(node.get("op", "restart_service"))
        reversibility = str(node.get("reversibility", "reversible"))
        req_level = _required_autonomy(op, reversibility)
        if AUTONOMY_RANK.get(req_level, 2) >= 2 or bool(node.get("auto_rollback", False)):
            return False
    return True


def _run_shell_cmd(cmd: str, root: str, timeout: int = 30) -> Dict[str, Any]:
    argv, parse_err = parse_safe_argv(cmd, context="runbook command")
    if parse_err or not argv:
        return {
            "returncode": 1,
            "stdout": "",
            "stderr": parse_err or "Invalid runbook command.",
            "backend": "validation_rejected",
        }
    backend = get_execution_backend(root)
    if (
        isinstance(backend, LocalProcessBackend)
        and os.name == "nt"
        and argv[0].lower() == "echo"
        and shutil.which(argv[0]) is None
    ):
        # Windows has no standalone `echo` binary; handle it in-process without invoking cmd.exe.
        res: Dict[str, Any] = {
            "returncode": 0,
            "stdout": " ".join(argv[1:]) + "\n",
            "stderr": "",
            "backend": "local",
        }
    else:
        try:
            res = backend.execute(argv, cwd=root, timeout=timeout, shell=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            res = {"returncode": 1, "stdout": "", "stderr": str(exc), "backend": "local"}
    gm = GuardrailsMiddleware(root)
    res["stdout"] = gm.sanitize_input(gm.redact_text(str(res.get("stdout", ""))))
    res["stderr"] = gm.sanitize_input(gm.redact_text(str(res.get("stderr", ""))))
    return res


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
    _, cmd_err = parse_safe_argv(action_cmd, context="propose --cmd")
    if cmd_err:
        return {"status": "error", "error_code": "validation_failed", "message": cmd_err}
    if rollback_cmd.strip():
        _, rb_err = parse_safe_argv(rollback_cmd, context="propose --rollback")
        if rb_err:
            return {"status": "error", "error_code": "validation_failed", "message": rb_err}
    if (verify_cmd or "").strip():
        _, ver_err = parse_safe_argv(verify_cmd, context="propose --verify-cmd")
        if ver_err:
            return {"status": "error", "error_code": "validation_failed", "message": ver_err}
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
    if is_disallowed_approver(approver):
        return {
            "status": "error",
            "message": f"Approver '{approver.strip()}' cannot be an automated agent identity; specify an accountable human.",
        }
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

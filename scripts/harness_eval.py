#!/usr/bin/env python3
"""
harness_eval.py - Automated NGPowers Harness Health & Contract Evaluation Runner (NGP-10).
Runs Turn-0 context budget assertions, agy_hooks.py contract checks (allow/deny/SessionStart/Stop),
MCP compact tool count checks, and context-audit pass validation.
"""

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional

_script_dir = os.path.dirname(os.path.realpath(__file__))
if _script_dir not in sys.path:
    sys.path.insert(0, _script_dir)

from load_config import bootstrap_framework_paths, get_project_root

bootstrap_framework_paths()


def run_harness_eval(project_root: Optional[str] = None) -> Dict[str, Any]:
    """Executes automated harness health assertions and returns scored summary."""
    root = os.path.abspath(project_root or get_project_root())
    checks: List[Dict[str, Any]] = []

    def _record(check_id: str, passed: bool, detail: str, weight: int = 1) -> None:
        checks.append({
            "id": check_id,
            "passed": bool(passed),
            "weight": weight,
            "detail": detail,
        })

    # 1 & 2. Context Audit & Turn-0 byte budgets
    try:
        from context_audit import audit_context
        audit = audit_context(root)
        metrics = audit.get("metrics") or {}
        doc_sizes = metrics.get("doc_sizes_bytes") or {}
        max_doc = max(doc_sizes.values()) if doc_sizes else 0
        _record(
            "turn0_doc_budget",
            max_doc <= 20480,
            f"max_doc_bytes={max_doc} (cap=20480)",
        )
        skills_bytes = int(metrics.get("skills_desc_total_bytes") or 0)
        _record(
            "turn0_skills_budget",
            skills_bytes <= 20480,
            f"skills_desc_total_bytes={skills_bytes} (cap=20480)",
        )
        _record(
            "context_audit_pass",
            bool(audit.get("passed", False)),
            f"failures={audit.get('failures_count', 0)}, warnings={audit.get('warnings_count', 0)}",
        )
    except Exception as exc:
        _record("context_audit_pass", False, f"context_audit error: {exc}")

    # 3. MCP compact tool count check
    try:
        import mcp_server
        e2e_compact = mcp_server.get_tools_for_profile("e2e", mode="compact", project_root=root)
        pdlc_compact = mcp_server.get_tools_for_profile("pdlc", mode="compact", project_root=root)
        ok_mcp = (
            1 <= len(e2e_compact) <= 12
            and 1 <= len(pdlc_compact) <= 11
            and "ngpowers_ops" in e2e_compact
            and "ngpowers_ops" not in pdlc_compact
        )
        _record(
            "mcp_compact_tool_budget",
            ok_mcp,
            f"e2e_compact={len(e2e_compact)}, pdlc_compact={len(pdlc_compact)}",
        )
    except Exception as exc:
        _record("mcp_compact_tool_budget", False, f"mcp_server error: {exc}")

    # 4-7. Antigravity lifecycle hooks contract tests
    try:
        import agy_hooks

        sess = agy_hooks.evaluate_hook("SessionStart", {}, project_root=root)
        steps = sess.get("injectSteps") if isinstance(sess, dict) else None
        msg_txt = ""
        if isinstance(steps, list) and steps:
            msg_txt = str(((steps[0] or {}).get("systemMessage") or {}).get("systemMessage") or "")
        sess_ok = bool(msg_txt) and len(msg_txt.splitlines()) <= 12
        _record(
            "agy_hook_session_start",
            sess_ok,
            f"lines={len(msg_txt.splitlines()) if msg_txt else 0}",
        )

        deny_res = agy_hooks.evaluate_hook(
            "PreToolUse",
            {"toolCall": {"name": "run_command", "args": {"CommandLine": "kubectl delete pvc data-0"}}},
            project_root=root,
        )
        _record(
            "agy_hook_pretool_deny_destructive",
            isinstance(deny_res, dict) and deny_res.get("decision") == "deny",
            f"decision={deny_res.get('decision') if isinstance(deny_res, dict) else deny_res}",
        )

        allow_res = agy_hooks.evaluate_hook(
            "PreToolUse",
            {"toolCall": {"name": "edit_file", "args": {"Path": "README.md"}}},
            project_root=root,
        )
        _record(
            "agy_hook_pretool_allow_doc",
            isinstance(allow_res, dict) and allow_res.get("decision") != "deny",
            f"result={allow_res}",
        )

        stop_res = agy_hooks.evaluate_hook("Stop", {"continuationActive": True}, project_root=root)
        _record(
            "agy_hook_stop_loop_safe",
            isinstance(stop_res, dict) and stop_res.get("decision") != "continue",
            f"result={stop_res}",
        )
    except Exception as exc:
        _record("agy_hooks_contract", False, f"agy_hooks error: {exc}")

    score = sum(c["weight"] for c in checks if c["passed"])
    max_score = sum(c["weight"] for c in checks)
    pct = round((score / max_score) * 100.0, 1) if max_score > 0 else 0.0
    all_passed = all(c["passed"] for c in checks)

    return {
        "passed": all_passed,
        "project_root": root,
        "score": score,
        "max_score": max_score,
        "score_pct": pct,
        "checks": checks,
    }


def format_markdown(report: Dict[str, Any]) -> str:
    lines = [
        "# NGPowers Harness Evaluation Report",
        "",
        f"- **Project Root:** `{report['project_root']}`",
        f"- **Score:** `{report['score']}/{report['max_score']}` ({report['score_pct']}%)",
        f"- **Status:** `{'PASSED' if report['passed'] else 'FAILED'}`",
        "",
        "| Check | Status | Detail |",
        "| :--- | :--- | :--- |",
    ]
    for chk in report.get("checks", []):
        st = "PASS" if chk["passed"] else "FAIL"
        lines.append(f"| `{chk['id']}` | {st} | {chk['detail']} |")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="NGPowers Automated Harness Eval Runner")
    parser.add_argument("--project-root", "--dir", dest="project_root", default=None, help="Target project root")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    rep = run_harness_eval(project_root=args.project_root)
    if args.json:
        print(json.dumps(rep, indent=2, ensure_ascii=False))
    else:
        print(format_markdown(rep))
    return 0 if rep["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())

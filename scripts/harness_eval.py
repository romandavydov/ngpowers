#!/usr/bin/env python3
"""
harness_eval.py - NGPowers Harness Self-Test & Project Eval Runner.
Runs Turn-0 context budget assertions, MCP compact contract checks (Literal action enums + <=2 params),
agy_hooks.py universal contract checks, and optional project-defined evals from .ngpowers/evals/*.yml.
"""

import argparse
import inspect
import json
import os
import subprocess
import sys
from typing import Any, Dict, List, Literal, Optional, get_args, get_origin
import yaml

_script_dir = os.path.dirname(os.path.realpath(__file__))
if _script_dir not in sys.path:
    sys.path.insert(0, _script_dir)

from load_config import bootstrap_framework_paths, ensure_within_root, get_project_root

bootstrap_framework_paths()


def _run_custom_project_evals(root: str) -> List[Dict[str, Any]]:
    """Loads and executes optional project eval cases from <project_root>/.ngpowers/evals/*.yml|yaml."""
    evals_dir = os.path.join(root, ".ngpowers", "evals")
    if not os.path.isdir(evals_dir):
        return []

    results: List[Dict[str, Any]] = []
    for fname in sorted(os.listdir(evals_dir)):
        if not fname.endswith((".yml", ".yaml")):
            continue
        fpath = os.path.join(evals_dir, fname)
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
        except Exception as exc:
            results.append({
                "id": f"eval_load:{fname}",
                "passed": False,
                "weight": 1,
                "detail": f"YAML error in {fname}: {exc}",
            })
            continue

        cases = data.get("cases") if isinstance(data, dict) else None
        if not isinstance(cases, list):
            continue

        for idx, case in enumerate(cases):
            if not isinstance(case, dict):
                continue
            cid = str(case.get("id") or f"{fname}#case_{idx + 1}")
            kind = str(case.get("kind") or "").strip().lower()
            weight = int(case.get("weight") or 1)

            if kind == "file_budget":
                rel = str(case.get("path") or "").strip()
                max_bytes = int(case.get("max_bytes") or 0)
                try:
                    target = ensure_within_root(root, rel, label="eval file_budget")
                    if not os.path.isfile(target):
                        results.append({"id": cid, "passed": False, "weight": weight, "detail": f"missing file '{rel}'"})
                    else:
                        sz = os.path.getsize(target)
                        results.append({
                            "id": cid,
                            "passed": sz <= max_bytes,
                            "weight": weight,
                            "detail": f"{rel} size={sz}B (max={max_bytes}B)",
                        })
                except Exception as exc:
                    results.append({"id": cid, "passed": False, "weight": weight, "detail": str(exc)})

            elif kind == "hook_decision":
                try:
                    import agy_hooks
                    ev = str(case.get("event") or "PreToolUse")
                    payload = case.get("payload") if isinstance(case.get("payload"), dict) else {}
                    expect = str(case.get("expect_decision") or "allow")
                    res = agy_hooks.evaluate_hook(ev, payload, project_root=root)
                    actual = res.get("decision") if isinstance(res, dict) else None
                    results.append({
                        "id": cid,
                        "passed": actual == expect,
                        "weight": weight,
                        "detail": f"event={ev}, expected={expect}, actual={actual}",
                    })
                except Exception as exc:
                    results.append({"id": cid, "passed": False, "weight": weight, "detail": str(exc)})

            elif kind == "command":
                cmd = case.get("cmd")
                if not isinstance(cmd, list) or not cmd or not all(isinstance(x, str) for x in cmd):
                    results.append({"id": cid, "passed": False, "weight": weight, "detail": "cmd must be non-empty list[str]"})
                    continue
                timeout_s = max(1, int(case.get("timeout") or 15))
                expect_exit = int(case.get("expect_exit") or 0)
                expect_sub = case.get("expect_stdout_contains")
                try:
                    proc = subprocess.run(
                        cmd,
                        cwd=root,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=timeout_s,
                    )
                    ok = proc.returncode == expect_exit
                    if ok and isinstance(expect_sub, str) and expect_sub:
                        ok = expect_sub in (proc.stdout or "")
                    results.append({
                        "id": cid,
                        "passed": ok,
                        "weight": weight,
                        "detail": f"exit={proc.returncode} (expected={expect_exit})",
                    })
                except Exception as exc:
                    results.append({"id": cid, "passed": False, "weight": weight, "detail": str(exc)})
            else:
                results.append({
                    "id": cid,
                    "passed": False,
                    "weight": weight,
                    "detail": f"Unknown eval kind '{kind}'",
                })

    return results


def run_harness_eval(project_root: Optional[str] = None) -> Dict[str, Any]:
    """Executes automated harness self-test assertions and optional project evals."""
    root = os.path.abspath(project_root or get_project_root())
    checks: List[Dict[str, Any]] = []

    def _record(check_id: str, passed: bool, detail: str, weight: int = 1) -> None:
        checks.append({
            "id": check_id,
            "passed": bool(passed),
            "weight": weight,
            "detail": detail,
        })

    # 1-3. Context Audit & Turn-0 byte budgets
    try:
        from context_audit import audit_context
        audit = audit_context(root)
        metrics = audit.get("metrics") or {}
        doc_sizes = metrics.get("doc_sizes_bytes") or {}
        max_doc = max(doc_sizes.values()) if doc_sizes else 0
        doc_cap = int(metrics.get("doc_fail_bytes") or 20480)
        _record(
            "turn0_doc_budget",
            max_doc <= doc_cap,
            f"max_doc_bytes={max_doc} (cap={doc_cap})",
        )
        skills_bytes = int(metrics.get("skills_desc_total_bytes") or 0)
        skills_cap = int(metrics.get("skills_total_fail_bytes") or 20480)
        _record(
            "turn0_skills_budget",
            skills_bytes <= skills_cap,
            f"skills_desc_total_bytes={skills_bytes} (cap={skills_cap})",
        )
        _record(
            "context_audit_pass",
            bool(audit.get("passed", False)),
            f"failures={audit.get('failures_count', 0)}, warnings={audit.get('warnings_count', 0)}",
        )
    except Exception as exc:
        _record("context_audit_pass", False, f"context_audit error: {exc}")

    # 4. MCP compact tool contract & schema hygiene
    try:
        import mcp_server
        pdlc_compact = mcp_server.get_tools_for_profile("pdlc", addons=[], mode="compact", project_root=root)
        e2e_plain = mcp_server.get_tools_for_profile("e2e", addons=[], mode="compact", project_root=root)
        e2e_events = mcp_server.get_tools_for_profile("e2e", addons=["events"], mode="compact", project_root=root)

        bad_facades: List[str] = []
        for fname, fn in getattr(mcp_server, "_COMPACT_TOOL_FUNCS", {}).items():
            sig = inspect.signature(fn)
            params = list(sig.parameters.values())
            if len(params) > 2 or "action" not in sig.parameters:
                bad_facades.append(f"{fname}(params={len(params)})")
                continue
            act_ann = sig.parameters["action"].annotation
            if get_origin(act_ann) is not Literal or len(get_args(act_ann)) < 2:
                bad_facades.append(f"{fname}(non-enum-action)")

        ok_mcp = (
            1 <= len(pdlc_compact) <= 11
            and 1 <= len(e2e_plain) <= 12
            and "ngpowers_events" in e2e_events
            and "ngpowers_ops" in e2e_plain
            and "ngpowers_ops" not in pdlc_compact
            and not bad_facades
        )
        _record(
            "mcp_compact_contract",
            ok_mcp,
            f"pdlc={len(pdlc_compact)}, e2e={len(e2e_plain)}, e2e+events={len(e2e_events)}, bad={bad_facades}",
        )
    except Exception as exc:
        _record("mcp_compact_contract", False, f"mcp_server error: {exc}")

    # 5-8. Universal lifecycle hooks contract checks (no project-specific runtime assumptions)
    try:
        import agy_hooks

        sess = agy_hooks.evaluate_hook("SessionStart", {}, project_root=root)
        steps = sess.get("injectSteps") if isinstance(sess, dict) else None
        msg_txt = ""
        if isinstance(steps, list) and steps:
            msg_txt = str(((steps[0] or {}).get("systemMessage") or {}).get("systemMessage") or "")
        sess_ok = bool(msg_txt) and len(msg_txt.splitlines()) <= 12
        _record(
            "hooks_session_start",
            sess_ok,
            f"lines={len(msg_txt.splitlines()) if msg_txt else 0}",
        )

        deny_res = agy_hooks.evaluate_hook(
            "PreToolUse",
            {"toolCall": {"name": "run_command", "args": {"CommandLine": "rm -rf .ngpowers"}}},
            project_root=root,
        )
        _record(
            "hooks_pretool_deny_ngpowers_rm",
            isinstance(deny_res, dict) and deny_res.get("decision") == "deny",
            f"decision={deny_res.get('decision') if isinstance(deny_res, dict) else deny_res}",
        )

        allow_res = agy_hooks.evaluate_hook(
            "PreToolUse",
            {"toolCall": {"name": "edit_file", "args": {"Path": "README.md"}}},
            project_root=root,
        )
        _record(
            "hooks_pretool_allow_doc",
            isinstance(allow_res, dict) and allow_res.get("decision") == "allow",
            f"result={allow_res}",
        )

        stop_res = agy_hooks.evaluate_hook("Stop", {"continuationActive": True}, project_root=root)
        _record(
            "hooks_stop_loop_safe",
            isinstance(stop_res, dict) and stop_res.get("decision") != "continue",
            f"result={stop_res}",
        )
    except Exception as exc:
        _record("hooks_contract", False, f"agy_hooks error: {exc}")

    custom_results = _run_custom_project_evals(root)
    checks.extend(custom_results)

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
        "custom_evals_count": len(custom_results),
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

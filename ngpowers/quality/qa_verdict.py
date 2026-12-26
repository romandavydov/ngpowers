#!/usr/bin/env python3
"""
qa_verdict.py - Deterministic QA Gate Aggregator, Handoff Writer & Walkthrough Metrics Builder.

Aggregates test-honesty, coverage & diff-coverage, scenario traceability, contract diff,
open defects, flaky candidates, and optional mutation JSON into:
  1. Compact typed qa_verdict handoff payload (<= 1.5 KB) saved to state.db.
  2. Ready-to-paste EN/RU Markdown snippet matching templates/walkthrough.md (follows profile.language).
"""

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional


from ngpowers.core.config import (
    get_project_root,
    load_config,
    load_profile,
    resolve_task_verification_targets,
)
from ngpowers.core.state_db import StateDB, resolve_db_path
from ngpowers.quality.validate_test_honesty import run_audit as run_honesty_audit
from ngpowers.specs.traceability_engine import TraceabilityEngine
from ngpowers.quality import enforce_test_coverage
from ngpowers.specs import validate_api_contract

MAX_HANDOFF_BYTES = 1536


def _compact_handoff_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Ensure serialized UTF-8 JSON never exceeds MAX_HANDOFF_BYTES (1.5 KB)."""
    data = dict(payload)
    while len(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > MAX_HANDOFF_BYTES:
        trimmed = False
        for key in ("blockers", "flakyCandidates", "risksOrGaps"):
            if isinstance(data.get(key), list) and len(data[key]) > 0:
                data[key] = data[key][:-1]
                trimmed = True
                break
        if trimmed:
            continue
        sc = data.get("serviceCoverage")
        if isinstance(sc, dict):
            for sk in ("directCovered", "transitiveOnly"):
                if isinstance(sc.get(sk), list) and len(sc[sk]) > 3:
                    sc[sk] = sc[sk][:3]
                    trimmed = True
                    break
        if not trimmed:
            break
    return data


def _format_walkthrough_snippet(handoff: Dict[str, Any], diff_cov: Dict[str, Any], trace_sum: Dict[str, Any], lang: str = "en") -> str:
    hygiene = handoff.get("e2eHygiene") or {}
    metrics = handoff.get("metrics") or {}
    svc_cov = handoff.get("serviceCoverage") or {}
    none_lbl = "нет" if lang == "ru" else "none"
    direct_svcs = ", ".join(svc_cov.get("directCovered") or []) or none_lbl
    trans_svcs = ", ".join(svc_cov.get("transitiveOnly") or []) or none_lbl

    honesty_cnt = int(metrics.get("honestyViolations") or 0)
    honesty_status = "PASSED" if honesty_cnt == 0 else "BLOCKED"
    if lang == "ru":
        honesty_detail = "Антипаттерны не обнаружены" if honesty_cnt == 0 else f"Нарушений: {honesty_cnt}"
    else:
        honesty_detail = "No anti-patterns detected" if honesty_cnt == 0 else f"Violations: {honesty_cnt}"

    mut_pct = metrics.get("diffMutationScorePct")
    mut_str = f"{mut_pct}%" if mut_pct is not None else "N/A"
    diff_pct = metrics.get("diffCoveragePct")
    cov_src = metrics.get("coverageSource", "heuristic")
    diff_str = f"{diff_pct}% ({cov_src})" if diff_pct is not None else f"N/A ({cov_src})"
    diff_status = "PASSED" if diff_cov.get("passed", True) is not False else "BLOCKED"

    trace_ok = bool(metrics.get("traceabilityPassed", True))
    trace_status = "PASSED" if trace_ok else ("WARNING" if not handoff.get("blockers") else "BLOCKED")
    hygiene_detail = (
        f"E2E: +{hygiene.get('newE2E', 0)} new, {hygiene.get('extendedE2E', 0)} extended, "
        f"{hygiene.get('reusedRegression', 0)} regression, {hygiene.get('pushedDownLowerTier', 0)} push_down"
    )
    tier = handoff.get("executionTier", "L1_PR")

    if lang == "ru":
        lines = [
            f"| Честность тестов | `ngpowers test-honesty` | {honesty_detail} | {honesty_status} |",
            f"| Профиль и E2E-гигиена | `{tier}` | `{hygiene_detail}` | {handoff.get('verdict', 'PASSED')} |",
            f"| Мутации и дифф-покрытие | `ngpowers mutate --diff` | Mutation `{mut_str}`, diff coverage `{diff_str}` | {diff_status} |",
            f"| Охват сервисов | `ngpowers traceability` | `Direct: {direct_svcs}` \\| `Transitive-only: {trans_svcs}` | {trace_status} |",
        ]
        flaky = handoff.get("flakyCandidates") or []
        if flaky:
            lines.append(f"\n- **Flaky-кандидаты:** {', '.join(flaky)}")
    else:
        lines = [
            f"| Test honesty | `ngpowers test-honesty` | {honesty_detail} | {honesty_status} |",
            f"| Profile & E2E hygiene | `{tier}` | `{hygiene_detail}` | {handoff.get('verdict', 'PASSED')} |",
            f"| Mutation & diff coverage | `ngpowers mutate --diff` | Mutation `{mut_str}`, diff coverage `{diff_str}` | {diff_status} |",
            f"| Service coverage | `ngpowers traceability` | `Direct: {direct_svcs}` \\| `Transitive-only: {trans_svcs}` | {trace_status} |",
        ]
        flaky = handoff.get("flakyCandidates") or []
        if flaky:
            lines.append(f"\n- **Flaky candidates:** {', '.join(flaky)}")
    return "\n".join(lines)


def build_qa_verdict(
    project_root: Optional[str] = None,
    task_id: str = "",
    db_path: Optional[str] = None,
    mutation_json_path: Optional[str] = None,
    write_handoff: bool = False,
) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    cfg = load_config(root) or {}
    verify_cfg = cfg.get("verify") or {}
    trace_cfg = cfg.get("traceability") or {}
    prof = load_profile(root) or {}
    pdlc_depth = str(prof.get("pdlc_depth", "standard")).lower()

    tier_default = str(verify_cfg.get("default_execution_tier", "pr_gate")).lower()
    exec_tier = "L3_RELEASE" if tier_default in ("release", "l3", "l3_release") else "L1_PR"

    artifact_abs: Optional[str] = None
    open_defects_list: List[Dict[str, Any]] = []
    flaky_ids: List[str] = []
    active_worktrees: List[Dict[str, Any]] = []
    verification_targets: List[Dict[str, Any]] = []
    db: Optional[StateDB] = None
    try:
        if task_id or write_handoff:
            resolved_db = resolve_db_path(db_path, project_root=root)
            if os.path.isfile(resolved_db) or write_handoff or db_path:
                db = StateDB(resolved_db)
                if task_id:
                    art = db.get_artifact_dir(task_id)
                    if art.get("status") == "success":
                        cand = os.path.join(root, art["artifact_dir"])
                        if os.path.isdir(cand):
                            artifact_abs = cand
                    open_defects_list = db.get_defects(task_id, status="open") or []
                    try:
                        active_worktrees = db.get_task_worktrees(task_id, active_only=True) or []
                    except Exception:
                        active_worktrees = []
                flaky_rows = db.get_flaky_candidates(task_id=task_id or None) or []
                flaky_ids = [str(r["test_id"]) for r in flaky_rows]
                verification_targets = resolve_task_verification_targets(
                    project_root=root,
                    task_id=task_id,
                    active_worktrees=active_worktrees,
                    artifact_dir=artifact_abs or "",
                    db_path=resolved_db,
                )
        wt_targets = [t for t in verification_targets if t.get("is_worktree")]

        # 1. Test Honesty Gate
        if wt_targets:
            h_results = [
                run_honesty_audit(t["path"], [], diff_only="auto", base_ref=t.get("base_ref", ""))
                for t in wt_targets
            ]
            merged_by_rule: Dict[str, int] = {}
            for r in h_results:
                for rule, cnt in (r.get("by_rule") or {}).items():
                    merged_by_rule[rule] = merged_by_rule.get(rule, 0) + int(cnt)
            honesty_res: Dict[str, Any] = {
                "passed": all(bool(r.get("passed", True)) for r in h_results),
                "scan_mode": "diff" if all(r.get("scan_mode") == "diff" for r in h_results) else "full",
                "total_violations": sum(int(r.get("total_violations", 0)) for r in h_results),
                "by_rule": merged_by_rule,
            }
        else:
            honesty_res = run_honesty_audit(root, [], diff_only="auto")
        honesty_viols = int(honesty_res.get("total_violations") or 0)
        honesty_passed = bool(honesty_res.get("passed", True))

        # 2. Coverage & Diff-Coverage
        cov_res = enforce_test_coverage.measure_coverage_for_targets(
            root,
            verification_targets,
            run_python_tests=False,
        )
        diff_cov = cov_res.get("diff_coverage") or {}
        diff_cov_available = bool(diff_cov.get("available"))
        diff_cov_passed = bool(diff_cov.get("passed", True)) if diff_cov_available else True
        diff_cov_pct = diff_cov.get("percentage") if diff_cov_available else None
        cov_source = "measured" if cov_res.get("measurement_type") == "measured_report" else "heuristic"
        missing_report_targets = list(cov_res.get("missing_report_targets") or [])

        # 3. Scenario Traceability (scoped to artifact_dir and active worktrees if resolved)
        trace_sum: Dict[str, Any] = {}
        new_e2e = extended_e2e = reused_reg = pushed_down = 0
        direct_covered: List[str] = []
        transitive_only: List[str] = []
        trace_passed = True
        try:
            spec_dirs = [artifact_abs] if artifact_abs else None
            build_kwargs: Dict[str, Any] = {"custom_specs_dirs": spec_dirs}
            if wt_targets:
                build_kwargs["worktree_overrides"] = [
                    {
                        "worktree_path": t["worktree_path"],
                        "repo_dir": t["repo_dir"],
                        "component": t["component"],
                    }
                    for t in wt_targets
                ]
            t_report = TraceabilityEngine(root).build_matrix(**build_kwargs)
            trace_sum = t_report.summary or {}
            t_total = int(trace_sum.get("total_scenarios", 0))
            if t_total > 0:
                trace_passed = bool(trace_sum.get("passed", True))
                for item in t_report.items:
                    act = str(getattr(item, "action", "new") or "new").lower()
                    if act == "new":
                        new_e2e += 1
                    elif act == "extend":
                        extended_e2e += 1
                    elif act == "regression":
                        reused_reg += 1
                    elif act == "push_down":
                        pushed_down += 1
                svc_map = trace_sum.get("service_coverage") or {}
                direct_covered = sorted(s for s, m in svc_map.items() if int(m.get("direct_covered", 0)) > 0)
                transitive_only = list(trace_sum.get("transitive_only_services") or [])
        except Exception:
            pass

        # 4. Contract Diff Gate
        contract_res = validate_api_contract.validate_contract_diff_for_targets(root, verification_targets)
        contract_passed = bool(contract_res.get("passed", True))

        # 5. Optional Mutation JSON
        mut_score: Optional[float] = None
        mut_survived: Optional[int] = None
        if mutation_json_path and os.path.isfile(mutation_json_path):
            try:
                with open(mutation_json_path, "r", encoding="utf-8") as mf:
                    m_data = json.load(mf)
                if m_data.get("overall_score") is not None:
                    mut_score = float(m_data["overall_score"])
                if m_data.get("survived") is not None:
                    mut_survived = int(m_data["survived"])
            except Exception:
                pass

        # Compute Verdict & Blockers
        blockers: List[str] = []
        advisories: List[str] = []

        honesty_mode = str(verify_cfg.get("enforce_test_honesty", True)).lower()
        if not honesty_passed:
            msg = f"TestHonesty:{honesty_viols}"
            if honesty_mode == "advisory":
                advisories.append(msg)
            elif honesty_mode not in ("false", "off"):
                blockers.append(msg)

        diff_cov_mode = str(verify_cfg.get("enforce_diff_coverage", True)).lower()
        if diff_cov_available and not diff_cov_passed:
            msg = f"DiffCoverage:{diff_cov_pct}%<{diff_cov.get('threshold')}%"
            if diff_cov_mode == "advisory":
                advisories.append(msg)
            elif diff_cov_mode not in ("false", "off"):
                blockers.append(msg)

        if (
            diff_cov_mode not in ("false", "off")
            and bool(verify_cfg.get("require_coverage_report", False))
            and (cov_res.get("measurement_type") != "measured_report" or missing_report_targets)
        ):
            if missing_report_targets and verification_targets:
                blockers.append(f"CoverageReportMissing:{','.join(missing_report_targets)}")
            elif not diff_cov_available:
                blockers.append("CoverageReportMissing")

        trace_mode = str(verify_cfg.get("enforce_traceability", "auto")).lower()
        if not trace_passed and trace_mode not in ("false", "off"):
            strict_trace = (
                trace_mode in ("true", "strict")
                or (trace_mode == "auto" and (pdlc_depth == "strict" or bool(trace_cfg.get("fail_on_drift", False))))
            )
            msg = f"Traceability:uncov={trace_sum.get('uncovered', 0)}"
            if strict_trace:
                blockers.append(msg)
            else:
                advisories.append(msg)

        if not contract_passed:
            cd_parts = []
            u_cnt = len(contract_res.get("untested_endpoints") or [])
            b_cnt = len(contract_res.get("breaking_changes") or [])
            l_cnt = len(contract_res.get("lint_errors") or [])
            if u_cnt:
                cd_parts.append(f"{u_cnt}untested")
            if b_cnt:
                cd_parts.append(f"{b_cnt}breaking")
            if l_cnt:
                cd_parts.append(f"{l_cnt}lint")
            blockers.append(f"ContractDiff:{','.join(cd_parts) if cd_parts else '0untested'}")

        if open_defects_list:
            blockers.append(f"OpenDefects:{len(open_defects_list)}")

        if blockers:
            verdict = "BLOCKED"
        elif advisories:
            verdict = "ADVISORY"
        else:
            verdict = "PASSED"

        handoff_payload = _compact_handoff_payload({
            "taskId": task_id or "UNSPECIFIED",
            "verdict": verdict,
            "executionTier": exec_tier,
            "e2eHygiene": {
                "newE2E": new_e2e,
                "extendedE2E": extended_e2e,
                "reusedRegression": reused_reg,
                "pushedDownLowerTier": pushed_down,
            },
            "metrics": {
                "diffCoveragePct": diff_cov_pct,
                "coverageSource": cov_source,
                "honestyViolations": honesty_viols,
                "diffMutationScorePct": mut_score,
                "traceabilityPassed": trace_passed,
                "contractDiffPassed": contract_passed,
            },
            "serviceCoverage": {
                "directCovered": direct_covered,
                "transitiveOnly": transitive_only,
            },
            "gates": {
                "testHonesty": honesty_passed,
                "diffCoverage": diff_cov_passed,
                "traceability": trace_passed,
                "contractDiff": contract_passed,
            },
            "flakyCandidates": flaky_ids,
            "transitive_only_services": transitive_only,
            "blockers": blockers,
            "defects": [d.get("description", "")[:80] for d in open_defects_list[:5]],
        })

        handoff_bytes = len(json.dumps(handoff_payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        wrote_db = False
        if write_handoff and task_id and db is not None:
            db.write_handoff(task_id, "ngpowers-qa", "coordinator", "qa_verdict", handoff_payload)
            wrote_db = True
    finally:
        if db is not None:
            db.close()

    from ngpowers.core.config import resolve_project_language
    walkthrough_snippet = _format_walkthrough_snippet(
        handoff_payload,
        diff_cov,
        trace_sum,
        lang=resolve_project_language(root),
    )
    return {
        "verdict": verdict,
        "passed": verdict != "BLOCKED",
        "handoff_written": wrote_db,
        "handoff_bytes": handoff_bytes,
        "handoff_payload": handoff_payload,
        "walkthrough_snippet": walkthrough_snippet,
        "details": {
            "test_honesty": honesty_res,
            "diff_coverage": diff_cov,
            "traceability_summary": trace_sum,
            "contract_diff": contract_res,
            "mutation_survived": mut_survived,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Aggregate QA verification gates into a typed verdict & walkthrough snippet.")
    parser.add_argument("--task", default="", help="Task ID in state.db")
    parser.add_argument("--project-root", "--root", "--dir", dest="project_root", default=None, help="Target project root")
    parser.add_argument("--db", default=None, help="Optional state.db path")
    parser.add_argument("--mutation-json", default=None, help="Optional JSON report produced by ngpowers mutate --report-json")
    parser.add_argument("--write", action="store_true", help="Persist qa_verdict handoff to state.db")
    parser.add_argument("--markdown", action="store_true", help="Print walkthrough.md table rows instead of JSON")
    parser.add_argument("--strict", action="store_true", help="Exit 1 when verdict is BLOCKED")
    parser.add_argument("--json", action="store_true", help="Output full JSON result")
    args = parser.parse_args()

    res = build_qa_verdict(
        project_root=args.project_root,
        task_id=args.task,
        db_path=args.db,
        mutation_json_path=args.mutation_json,
        write_handoff=args.write,
    )

    if args.markdown and not args.json:
        print(res["walkthrough_snippet"])
    elif args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(f"[NGPowers QA Verdict] {res['verdict']} (handoff={res['handoff_bytes']}B, written={res['handoff_written']})")
        if res["handoff_payload"].get("blockers"):
            print(f"  Blockers: {', '.join(res['handoff_payload']['blockers'])}")
        print("\n--- Walkthrough Snippet ---")
        print(res["walkthrough_snippet"])

    if args.strict and res["verdict"] == "BLOCKED":
        sys.exit(1)


if __name__ == "__main__":
    main()

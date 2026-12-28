#!/usr/bin/env python3
import os
import sys
import json
import argparse

from ngpowers.core.config import bootstrap_framework_paths, resolve_project_root_from_db, resolve_task_source_spec
from ngpowers.core.state_db import StateDB, resolve_db_path

def check_task_all_phases_completed(task_file):
    if not os.path.exists(task_file):
        return False, ["task.md file not found"]

    uncompleted = []
    with open(task_file, "r", encoding="utf-8") as f:
        for line_num, line in enumerate(f, 1):
            line_strip = line.strip()

            # Skip header indicator lines like "- [/] Фаза 0"
            if line_strip.startswith("- [/] Фаза") or line_strip.startswith("- `[/]` Фаза") or line_strip.startswith("- [/] Phase") or line_strip.startswith("- `[/]` Phase"):
                continue

            if "- [ ]" in line_strip or "- [/]" in line_strip or "- `[ ]`" in line_strip or "- `[/]`" in line_strip:
                task_desc = line_strip.replace("-", "").replace("`", "").replace("[ ]", "").replace("[/]", "").strip()
                uncompleted.append(f"Line {line_num}: {task_desc}")

    return len(uncompleted) == 0, uncompleted

def validate_verify(
    task_id,
    project_root,
    resolved_db,
    inline_override: bool = False,
    override_reason: str = "",
):
    db = StateDB(resolved_db)
    res = db.get_artifact_dir(task_id)

    if res.get("status") != "success":
        return {
            "status": "error",
            "passed": False,
            "message": f"Artifact directory not registered in state.db for task {task_id}"
        }

    artifact_rel = res["artifact_dir"]
    artifact_dir = os.path.join(project_root, artifact_rel)

    purpose_file = os.path.join(artifact_dir, "purpose.md")
    prd_file = os.path.join(artifact_dir, "prd.md")
    task_file = os.path.join(artifact_dir, "task.md")
    walkthrough_file = os.path.join(artifact_dir, "walkthrough.md")

    prereq_issues = []
    task_track = "feature"
    try:
        task_track = db.get_task_track(task_id) or "feature"
    except Exception:
        task_track = "feature"

    is_light_track = task_track.lower() in ("lite", "epic_slice", "fast_track", "hotfix")
    if task_track.lower() == "epic_slice":
        source_spec = resolve_task_source_spec(artifact_dir, project_root=project_root, task_id=task_id, db=db)
        if not source_spec:
            prereq_issues.append("epic_slice task missing 'source_spec' reference")
        else:
            source_spec_abs = source_spec if os.path.isabs(source_spec) else os.path.join(project_root, source_spec)
            if not os.path.isfile(source_spec_abs):
                prereq_issues.append(f"source_spec not found on disk: {source_spec}")
    elif not is_light_track:
        if not os.path.exists(purpose_file):
            prereq_issues.append("purpose.md (Phase 0) missing")
        if not os.path.exists(prd_file):
            prereq_issues.append("prd.md (Phase 1) missing")
    if not os.path.exists(task_file):
        prereq_issues.append("task.md (Phase 2) missing")
    if not os.path.exists(walkthrough_file):
        prereq_issues.append("walkthrough.md (Phase 4 verification report) missing")

    if prereq_issues:
        return {
            "status": "blocked",
            "passed": False,
            "message": f"Prerequisites missing in {artifact_dir}",
            "issues": prereq_issues
        }

    # Verify task.md all phases checklist completion
    completed, uncompleted_items = check_task_all_phases_completed(task_file)

    # Check open defects & vulnerabilities in state.db
    open_defects = db.get_defects(task_id, status="open")
    open_vulns = db.get_vulnerabilities(task_id, status="open")

    issues = []
    if not completed:
        issues.append(f"Uncompleted tasks in task.md ({len(uncompleted_items)} items): {', '.join(uncompleted_items[:3])}")
    if open_defects:
        issues.append(f"QA Defects Gate blocked: {len(open_defects)} open defects remain in state.db for task {task_id}")
    if open_vulns:
        issues.append(f"CISO Security Gate blocked: {len(open_vulns)} open vulnerabilities remain in state.db for task {task_id}")

    # Load verification, profile, and git configuration once
    config = {}
    verify_cfg = {}
    prof = {}
    pdlc_depth = "standard"
    org_mode = "small_team"
    target_branch = "main"
    strict_spec_drift = False
    try:
        from ngpowers.core.config import get_target_branch, load_config, load_profile
        config = load_config(project_root) or {}
        verify_cfg = config.get("verify") or {}
        prof = load_profile(project_root) or {}
        pdlc_depth = str(prof.get("pdlc_depth", "standard")).lower()
        org_mode = str(prof.get("org_mode", "small_team")).lower()
        target_branch = get_target_branch(project_root) or "main"
        strict_spec_drift = bool(verify_cfg.get("strict_spec_drift", False))
    except Exception:
        pass

    active_worktrees: list = []
    try:
        active_worktrees = db.get_task_worktrees(task_id, active_only=True) or []
    except Exception:
        active_worktrees = []

    task_scope: dict = {}
    verification_targets: list = []
    try:
        from ngpowers.core.config import (
            resolve_task_components_and_repos,
            resolve_task_verification_targets,
        )
        task_scope = resolve_task_components_and_repos(
            project_root=project_root,
            task_id=task_id,
            artifact_dir=artifact_rel,
            db_path=resolved_db,
        ) or {}
        verification_targets = resolve_task_verification_targets(
            project_root=project_root,
            task_id=task_id,
            active_worktrees=active_worktrees,
            task_scope=task_scope,
            target_branch=target_branch,
            artifact_dir=artifact_rel,
            db_path=resolved_db,
        ) or []
    except Exception as exc:
        print(f"Warning: Verification target resolution error: {exc}", file=sys.stderr)

    wt_targets = [t for t in verification_targets if t.get("is_worktree")]
    worktree_overrides = [
        {
            "worktree_path": t["worktree_path"],
            "repo_dir": t["repo_dir"],
            "component": t["component"],
            "base_ref": t["base_ref"],
        }
        for t in wt_targets
    ]

    # Check Architectural Spec Drift (scoped to current task components and active worktrees)
    drift_info = None
    try:
        from ngpowers.specs.detect_spec_drift import detect_all_spec_drift
        scoped_components = task_scope.get("components") or None
        drift_kwargs: dict = {"components": scoped_components, "diff_only": "auto"}
        if worktree_overrides:
            drift_kwargs["worktree_overrides"] = worktree_overrides
        drift_res = detect_all_spec_drift(project_root, **drift_kwargs)
        if drift_res.get("has_drift"):
            drift_info = f"Spec Drift Warning: {drift_res.get('drifting_components_count')} component(s) have code modified after service_spec.md."
    except Exception as e:
        print(f"Warning: Spec drift check error: {e}", file=sys.stderr)

    if drift_info and strict_spec_drift:
        issues.append(drift_info)

    from ngpowers.specs.check_doc_slop import run_doc_gates

    slop_meta, slop_warnings, slop_issues = run_doc_gates(
        walkthrough_file, profile="walkthrough", project_root=project_root
    )
    issues.extend(slop_issues)

    all_warnings: list = []
    if drift_info and not strict_spec_drift:
        all_warnings.append(drift_info)
    all_warnings.extend(slop_warnings)

    gate_meta: dict = {}

    # 0. Base-Branch Drift Check (advisory, local refs only)
    if active_worktrees:
        try:
            from ngpowers.core.config import resolve_repo_target_branch
            from ngpowers.sdlc.worktree_merge import check_branch_behind_target

            drift_entries: list = []
            seen_drift: set = set()
            for wt in active_worktrees:
                br = str(wt.get("branch_name") or "").strip()
                if not br:
                    continue
                r_raw = str(wt.get("repo_dir") or wt.get("worktree_path") or "").strip()
                if not r_raw:
                    continue
                repo_abs = os.path.abspath(r_raw if os.path.isabs(r_raw) else os.path.join(project_root, r_raw))
                if not os.path.isdir(repo_abs):
                    continue
                key = (os.path.normcase(repo_abs), br)
                if key in seen_drift:
                    continue
                seen_drift.add(key)
                comp = wt.get("component") or None
                t_br = resolve_repo_target_branch(repo_abs, project_root, component=comp) or target_branch
                behind = check_branch_behind_target(repo_abs, br, t_br)
                if behind > 0:
                    repo_label = os.path.basename(repo_abs)
                    drift_entries.append({
                        "repo": repo_label,
                        "branch": br,
                        "target_branch": t_br,
                        "behind_commits": behind,
                    })
                    all_warnings.append(
                        f"Base-Branch Drift: branch '{br}' in '{repo_label}' is {behind} commit(s) behind '{t_br}'; rebase/merge '{t_br}' and re-verify if changes interact."
                    )
            if drift_entries:
                gate_meta["base_branch_drift"] = drift_entries
        except Exception as exc:
            print(f"Warning: Base-branch drift check error: {exc}", file=sys.stderr)

    # 1. Test Honesty Gate (Go / Python / TS / E2E / Rust / C#)
    honesty_mode = verify_cfg.get("enforce_test_honesty", True)
    if honesty_mode is not False and str(honesty_mode).lower() not in ("false", "off"):
        try:
            from ngpowers.quality.validate_test_honesty import run_audit as run_honesty_audit
            if wt_targets:
                results = [
                    run_honesty_audit(t["path"], [], diff_only="auto", base_ref=t["base_ref"])
                    for t in wt_targets
                ]
                merged_by_rule: dict = {}
                for r in results:
                    for rule, cnt in (r.get("by_rule") or {}).items():
                        merged_by_rule[rule] = merged_by_rule.get(rule, 0) + int(cnt)
                honesty_res = {
                    "passed": all(bool(r.get("passed", True)) for r in results),
                    "scan_mode": "diff" if all(r.get("scan_mode") == "diff" for r in results) else "full",
                    "total_violations": sum(int(r.get("total_violations", 0)) for r in results),
                    "by_rule": merged_by_rule,
                }
            else:
                honesty_res = run_honesty_audit(project_root, [], diff_only="auto")

            gate_meta["test_honesty"] = {
                "passed": bool(honesty_res.get("passed", True)),
                "scan_mode": honesty_res.get("scan_mode"),
                "total_violations": honesty_res.get("total_violations", 0),
                "by_rule": honesty_res.get("by_rule", {}),
            }
            if not honesty_res.get("passed", True):
                rules_str = ", ".join(
                    f"{r}={c}" for r, c in sorted((honesty_res.get("by_rule") or {}).items())
                )
                msg = (
                    f"Test Honesty Gate blocked: {honesty_res.get('total_violations', 0)} "
                    f"violation(s) ({rules_str})"
                )
                if str(honesty_mode).lower() == "advisory":
                    all_warnings.append(msg)
                else:
                    issues.append(msg)
        except Exception as exc:
            print(f"Warning: Test honesty check error: {exc}", file=sys.stderr)

    # 2. Traceability Gate ([SCN-*] scenarios in task artifact_dir)
    trace_mode = verify_cfg.get("enforce_traceability", "auto")
    trace_cfg = config.get("traceability") or {}
    if (
        trace_mode is not False
        and str(trace_mode).lower() not in ("false", "off")
        and trace_cfg.get("enabled", True) is not False
    ):
        try:
            from ngpowers.specs.traceability_engine import TraceabilityEngine
            engine = TraceabilityEngine(project_root)
            build_kwargs = {"custom_specs_dirs": [artifact_dir]}
            if worktree_overrides:
                build_kwargs["worktree_overrides"] = [
                    {
                        "worktree_path": ov["worktree_path"],
                        "repo_dir": ov["repo_dir"],
                        "component": ov["component"],
                    }
                    for ov in worktree_overrides
                ]
            t_report = engine.build_matrix(**build_kwargs)
            t_sum = t_report.summary or {}
            t_tier_warnings = list(t_sum.get("tier_warnings") or [])
            for tw in t_tier_warnings:
                all_warnings.append(f"Testing Tier Warning: {tw}")
            t_total = int(t_sum.get("total_scenarios", 0))
            if t_total > 0:
                t_cov = int(t_sum.get("covered", 0))
                t_uncov = int(t_sum.get("uncovered", 0))
                t_drift = int(t_sum.get("drift_warning", 0))
                t_taut = int(t_sum.get("tautology_warning", 0))
                t_pct = float(t_sum.get("coverage_percentage", 100.0))
                t_trans = list(t_sum.get("transitive_only_services") or [])
                gate_meta["traceability"] = {
                    "total_scenarios": t_total,
                    "covered": t_cov,
                    "uncovered": t_uncov,
                    "drift_warnings": t_drift,
                    "tautology_warnings": t_taut,
                    "coverage_pct": t_pct,
                    "transitive_only_services": t_trans,
                    "test_roots": t_sum.get("test_roots") or {},
                    "tier_warnings": t_tier_warnings,
                }
                if t_uncov > 0 or t_taut > 0 or t_drift > 0:
                    msg = (
                        f"Traceability Gate: uncovered={t_uncov}, "
                        f"tautology={t_taut}, drift={t_drift} "
                        f"({t_pct}%)"
                    )
                    is_strict_trace = (
                        trace_mode is True
                        or str(trace_mode).lower() == "strict"
                        or (
                            str(trace_mode).lower() == "auto"
                            and (pdlc_depth == "strict" or bool(trace_cfg.get("fail_on_drift", False)))
                        )
                    )
                    if is_strict_trace:
                        issues.append(msg)
                    else:
                        all_warnings.append(msg)
        except Exception as exc:
            print(f"Warning: Traceability check error: {exc}", file=sys.stderr)

    # 3. Diff-Coverage Gate (reads existing coverage reports without re-running tests)
    diff_cov_mode = verify_cfg.get("enforce_diff_coverage", True)
    if diff_cov_mode is not False and str(diff_cov_mode).lower() not in ("false", "off"):
        try:
            from ngpowers.quality import enforce_test_coverage
            cov_res = enforce_test_coverage.measure_coverage_for_targets(
                project_root,
                verification_targets,
                run_python_tests=False,
            )
            if verification_targets and cov_res.get("targets"):
                gate_meta["coverage_targets"] = cov_res["targets"]
            diff_cov = cov_res.get("diff_coverage") or {}
            if diff_cov.get("available"):
                gate_meta["diff_coverage"] = diff_cov
                if not diff_cov.get("passed"):
                    msg = (
                        f"Diff Coverage Gate blocked: {diff_cov.get('percentage')}% < "
                        f"{diff_cov.get('threshold')}% on changed lines."
                    )
                    if str(diff_cov_mode).lower() == "advisory":
                        all_warnings.append(msg)
                    else:
                        issues.append(msg)
            missing_reports = list(cov_res.get("missing_report_targets") or [])
            if bool(verify_cfg.get("require_coverage_report", False)) and (
                cov_res.get("measurement_type") != "measured_report" or missing_reports
            ):
                if missing_reports and verification_targets:
                    issues.append(
                        "Coverage report required (verify.require_coverage_report=true) "
                        f"but none found for: {', '.join(missing_reports)}."
                    )
                elif not diff_cov.get("available"):
                    issues.append(
                        "Coverage report required (verify.require_coverage_report=true) but none found."
                    )
        except Exception as exc:
            print(f"Warning: Diff-coverage check error: {exc}", file=sys.stderr)

    # 4. QA Verdict Handoff Gate (state.db handoffs)
    try:
        handoffs = db.get_handoffs(task_id) or []
        latest_qa_payload = None
        for h in reversed(handoffs):
            action = str(h.get("action") or "").lower()
            sender = str(h.get("sender") or "").lower()
            payload = h.get("payload") if isinstance(h.get("payload"), dict) else {}
            if action == "qa_verdict" or ("verdict" in payload and sender in ("ngpowers-qa", "qa")):
                latest_qa_payload = payload
                break
        if latest_qa_payload is not None:
            qa_verdict = str(latest_qa_payload.get("verdict") or "").strip().upper()
            if qa_verdict:
                gate_meta["qa_verdict"] = qa_verdict
                if qa_verdict in ("BLOCKED", "FAIL", "FAILED"):
                    issues.append(f"QA Verdict Handoff blocked: latest QA verdict is {qa_verdict}.")
    except Exception as exc:
        print(f"Warning: QA handoff check error: {exc}", file=sys.stderr)

    # 5. Contract Diff Gate (0 ms no-op unless OpenAPI / Proto / GraphQL contracts changed)
    cd_mode = verify_cfg.get("enforce_contract_diff", "auto")
    if cd_mode is not False and str(cd_mode).lower() not in ("false", "off"):
        try:
            from ngpowers.specs import validate_api_contract
            cd_res = validate_api_contract.validate_contract_diff_for_targets(
                project_root,
                verification_targets,
            )
            if cd_res.get("status") != "skipped":
                untested_cnt = len(cd_res.get("untested_endpoints") or [])
                breaking_cnt = len(cd_res.get("breaking_changes") or [])
                lint_cnt = len(cd_res.get("lint_errors") or [])
                gate_meta["contract_diff"] = {
                    "passed": bool(cd_res.get("passed", True)),
                    "changed_contracts": list(cd_res.get("changed_contracts") or []),
                    "untested_count": untested_cnt,
                    "breaking_count": breaking_cnt,
                    "lint_count": lint_cnt,
                }
                if not cd_res.get("passed", True):
                    msg = (
                        f"Contract Diff Gate: untested_endpoints={untested_cnt}, "
                        f"breaking_changes={breaking_cnt}, lint_errors={lint_cnt}"
                    )
                    is_strict_cd = (
                        cd_mode is True
                        or str(cd_mode).lower() == "strict"
                        or breaking_cnt > 0
                        or lint_cnt > 0
                        or (str(cd_mode).lower() == "auto" and pdlc_depth == "strict")
                    )
                    if is_strict_cd:
                        issues.append(msg)
                    else:
                        all_warnings.append(msg)
        except Exception as exc:
            print(f"Warning: Contract diff check error: {exc}", file=sys.stderr)

    # 6. Independent Verification Handoffs Gate (QA, Code Reviewer, Security)
    vh_mode_raw = verify_cfg.get("require_verify_handoffs", None)
    vh_mode_low = str(vh_mode_raw).strip().lower() if vh_mode_raw is not None else ""
    skip_vh = (
        vh_mode_low in ("false", "off")
        or org_mode == "solo"
        or task_track.lower() == "fast_track"
        or (pdlc_depth == "lite" and vh_mode_low not in ("true", "blocking", "strict"))
    )
    if not skip_vh:
        if inline_override:
            clean_reason = str(override_reason or "").strip()
            if not clean_reason:
                issues.append("Verification Handoffs Gate: --inline-override requires a non-empty --reason.")
            else:
                try:
                    from ngpowers.core.policy_engine import append_audit_event
                    append_audit_event(
                        "VERIFY_INLINE_OVERRIDE",
                        {"task_id": task_id, "reason": clean_reason},
                        project_root=project_root,
                    )
                except Exception:
                    pass
                try:
                    from ngpowers.core.telemetry_remote import emit_gate_event, mark_cli_telemetry_emitted
                    emit_gate_event(
                        gate_name="validate_verify",
                        gate_outcome="bypass",
                        command="validate-verify",
                        phase="p4",
                        project_root=project_root,
                    )
                    mark_cli_telemetry_emitted("gate_check")
                except Exception:
                    pass
                gate_meta["verify_handoffs"] = {"status": "inline_override", "reason": clean_reason}
        else:
            try:
                role_aliases = {
                    "qa": "ngpowers-qa",
                    "ngpowers-qa": "ngpowers-qa",
                    "code-reviewer": "ngpowers-code-reviewer",
                    "reviewer": "ngpowers-code-reviewer",
                    "ngpowers-code-reviewer": "ngpowers-code-reviewer",
                    "security": "ngpowers-security",
                    "ciso": "ngpowers-security",
                    "ngpowers-security": "ngpowers-security",
                }
                dispatch_items = db.get_dispatch_handoffs(task_id) if hasattr(db, "get_dispatch_handoffs") else []
                flow_row = db.run_query(
                    "SELECT 1 FROM flow_runs WHERE task_id = ? LIMIT 1;",
                    (task_id,),
                    fetch_all=False,
                )
                latest_by_role = {}
                has_global_override = False
                for item in dispatch_items:
                    if item["status"] == "inline_override" and item["role"] in ("orchestrator", ""):
                        has_global_override = True
                    canon = role_aliases.get(str(item.get("role") or "").strip().lower())
                    if canon:
                        latest_by_role[canon] = item

                required_roles = ("ngpowers-qa", "ngpowers-code-reviewer", "ngpowers-security")
                missing_or_incomplete = []
                failed_roles = []
                if not has_global_override:
                    for req_role in required_roles:
                        rec = latest_by_role.get(req_role)
                        if not rec:
                            if req_role == "ngpowers-qa" and gate_meta.get("qa_verdict") in ("PASS", "PASSED", "APPROVED"):
                                continue
                            missing_or_incomplete.append(req_role)
                        elif rec["status"] in ("fail", "blocked", "needs_contract_change"):
                            failed_roles.append(f"{req_role}:{rec['status']}")
                        elif rec["status"] not in ("pass", "done", "inline_override"):
                            missing_or_incomplete.append(f"{req_role}({rec['status']})")

                gate_meta["verify_handoffs"] = {
                    "checked_roles": list(required_roles),
                    "missing_or_incomplete": missing_or_incomplete,
                    "failed": failed_roles,
                }
                if failed_roles:
                    issues.append(
                        f"Verification Handoffs Gate blocked: failed verify verdict(s) {', '.join(failed_roles)}."
                    )
                elif missing_or_incomplete:
                    explicit_blocking = (vh_mode_raw is True) or (vh_mode_low in ("true", "blocking", "strict"))
                    explicit_local_vh = False
                    try:
                        import yaml
                        from ngpowers.core.config import resolve_config_path
                        raw_cfg_p = resolve_config_path(project_root)
                        if os.path.isfile(raw_cfg_p):
                            with open(raw_cfg_p, "r", encoding="utf-8") as cf:
                                raw_cfg = yaml.safe_load(cf) or {}
                            if isinstance(raw_cfg, dict) and isinstance(raw_cfg.get("verify"), dict):
                                explicit_local_vh = "require_verify_handoffs" in raw_cfg["verify"]
                    except Exception:
                        explicit_local_vh = False
                    auto_blocking = (
                        ((explicit_local_vh and vh_mode_low == "auto") or bool(flow_row) or bool(dispatch_items) or pdlc_depth == "strict")
                        and pdlc_depth in ("standard", "strict")
                    )
                    msg = (
                        f"Verification Handoffs Gate: missing/incomplete independent verify handoffs for "
                        f"{', '.join(missing_or_incomplete)}. Run 'ngpowers dispatch prepare --task {task_id} "
                        f"--role <role> --stream verify' or pass --inline-override --reason \"...\"."
                    )
                    if explicit_blocking or auto_blocking:
                        issues.append(msg)
                    else:
                        all_warnings.append(msg)
            except Exception as exc:
                print(f"Warning: Verify handoffs gate error: {exc}", file=sys.stderr)

    # 7. Deterministic Component DoD Checks Gate (verify.run_component_checks)
    run_checks_raw = verify_cfg.get("run_component_checks", False)
    run_checks_low = str(run_checks_raw).strip().lower() if run_checks_raw is not None else ""
    if run_checks_raw is True or run_checks_low in ("true", "strict", "blocking", "advisory"):
        is_advisory_checks = run_checks_low == "advisory"
        try:
            from ngpowers.core.config import resolve_component_paths
            from ngpowers.quality.pre_push_gate import run_component_dod_checks

            check_targets = []
            if wt_targets:
                for t in wt_targets:
                    t_path = str(t.get("path") or "").strip()
                    if t_path and os.path.isdir(t_path):
                        check_targets.append((t.get("component") or None, t_path))
            else:
                scoped_names = {str(n) for n in (task_scope.get("components") or []) if n}
                for comp in resolve_component_paths(project_root):
                    cname = str(comp.get("name") or "")
                    cpath = str(comp.get("abs_path") or "")
                    if cpath and os.path.isdir(cpath) and (not scoped_names or cname in scoped_names):
                        check_targets.append((cname or None, cpath))

            dod_results = []
            dod_failed = []
            for cname, t_path in check_targets:
                res_dod = run_component_dod_checks(
                    project_root,
                    t_path,
                    component_name=cname,
                )
                dod_results.append({
                    "component": res_dod.get("component"),
                    "status": res_dod.get("status"),
                    "passed": bool(res_dod.get("passed", True)),
                    "failed_stage": res_dod.get("failed_stage"),
                    "failed_command": res_dod.get("failed_command"),
                })
                if not res_dod.get("passed", True):
                    label = res_dod.get("component") or os.path.basename(t_path)
                    dod_failed.append(
                        f"{label}:{res_dod.get('failed_stage')} ({res_dod.get('failed_command')})"
                    )
            gate_meta["component_dod_checks"] = dod_results
            if dod_failed:
                msg = f"Component DoD Checks Gate failed: {', '.join(dod_failed)}."
                if is_advisory_checks:
                    all_warnings.append(msg)
                else:
                    issues.append(msg)
        except Exception as exc:
            print(f"Warning: Component DoD checks gate error: {exc}", file=sys.stderr)

    if issues:
        payload = {
            "status": "blocked",
            "passed": False,
            "message": f"Verification Gate failed for task {task_id}",
            "issues": issues,
            **slop_meta,
            **gate_meta,
        }
        if all_warnings:
            payload["warnings"] = all_warnings
        return payload

    res_payload = {
        "status": "success",
        "passed": True,
        "task_id": task_id,
        "track": task_track,
        "message": f"Phase 4 Verification Gate PASSED for task {task_id}",
        "target_branch": target_branch,
        "next_steps": f"Task verified. Merge branch into '{target_branch}' and run 'ngpowers worktree prune'.",
        **slop_meta,
        **gate_meta,
    }
    if drift_info:
        res_payload["drift_warning"] = drift_info
    if all_warnings:
        res_payload["warnings"] = all_warnings
    return res_payload

def main():
    parser = argparse.ArgumentParser(description="Phase 4 Verification & Quality Gate Validator")
    parser.add_argument("pos_task", nargs="?", default=None, help="Task ID to validate Phase 4 (positional)")
    parser.add_argument("--task", default=None, help="Task ID to validate Phase 4")
    parser.add_argument("--db", default=None, help="Path to SQLite database file")
    parser.add_argument("--project-root", "--root", "--dir", dest="project_root", default=None, help="Target project root directory")
    parser.add_argument("--inline-override", action="store_true", help="Explicitly override independent verify handoff gate (audited)")
    parser.add_argument("--reason", default="", help="Required justification when --inline-override is used")
    parser.add_argument("--json", action="store_true", help="Output JSON (always enabled)")

    args = parser.parse_args()
    task_id = args.task or args.pos_task
    if not task_id:
        print(json.dumps({"status": "error", "passed": False, "message": "Task ID is required (pass positional or --task)."}, indent=2, ensure_ascii=False))
        sys.exit(1)

    resolved_db = resolve_db_path(args.db, project_root=args.project_root)
    project_root = os.path.abspath(args.project_root) if args.project_root else resolve_project_root_from_db(resolved_db)

    res = validate_verify(
        task_id,
        project_root,
        resolved_db,
        inline_override=args.inline_override,
        override_reason=args.reason,
    )
    print(json.dumps(res, indent=2, ensure_ascii=False))
    if not res.get("passed"):
        sys.exit(1)

if __name__ == "__main__":
    main()


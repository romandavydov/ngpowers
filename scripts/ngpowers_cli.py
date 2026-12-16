#!/usr/bin/env python3
"""
ngpowers_cli.py - Unified NGPowers CLI Dispatcher (Editable Install + Script Runner).
Separates FRAMEWORK_ROOT (where NGPowers code & skills reside) from PROJECT_ROOT (current target repository).
Allows executing any NGPowers core or skill script from any target repository without broken paths or hardlinks.
"""

import io
import os
import sys
import json
import shutil
import tokenize
from typing import Dict, Optional, Tuple

# Ensure core scripts and all skill scripts are in sys.path via realpath
_cli_dir = os.path.dirname(os.path.realpath(__file__))
if _cli_dir not in sys.path:
    sys.path.insert(0, _cli_dir)

from cli_catalog import (
    get_command_spec,
    get_group_spec,
    render_all_help,
    render_command_header,
    render_group_help,
    render_main_help,
    render_search_results,
    search_commands,
    suggest_names,
)
from load_config import (
    bootstrap_framework_paths,
    bump_framework_version,
    get_framework_root,
    get_framework_version,
    get_project_root,
    load_config,
)

bootstrap_framework_paths()


# Canonical command aliases mapping to script filenames
COMMAND_ALIASES: Dict[str, str] = {
    "state-db": "state_db.py",
    "state": "state_db.py",
    "db": "state_db.py",
    "init": "install_agent_env.py",
    "reconfigure": "install_agent_env.py",
    "profile": "profile_manager.py",
    "validate-spec": "validate_spec.py",
    "spec-diff": "spec_diff.py",
    "status": "spec_diff.py",
    "store": "spec_store.py",
    "spec-store": "spec_store.py",
    "flow": "flow_engine.py",
    "dispatch": "handoff_dispatcher.py",
    "policy": "policy_engine.py",
    "acp": "acp_gate.py",
    "runbook": "runbook_engine.py",
    "ops-triage": "ops_triage.py",
    "service": "service_lifecycle.py",
    "change": "change_risk.py",
    "incident": "incident_manager.py",
    "problem": "incident_manager.py",
    "knowledge": "knowledge_mesh.py",
    "bridge": "pslc_bridge.py",
    "pslc-bridge": "pslc_bridge.py",
    "pslc": "pslc_onboard.py",
    "pslc-onboard": "pslc_onboard.py",
    "pslc-doctor": "pslc_onboard.py",
    "backlog": "backlog_engine.py",
    "observe": "observability_connectors.py",
    "signals": "observability_connectors.py",
    "events": "event_cli.py",
    "daemon": "event_daemon.py",
    "event-doctor": "event_doctor.py",
    "event-dashboard": "event_dashboard.py",
    "drill": "drill_tracker.py",
    "metrics": "metrics_exporter.py",
    "ontology": "semantic_context.py",
    "portfolio": "portfolio_radar.py",
    "worktree": "manage_worktree.py",
    "manage-worktree": "manage_worktree.py",
    "worktree-dashboard": "worktree_dashboard.py",
    "config": "load_config.py",
    "load-config": "load_config.py",
    "detect-tracker": "tracker_detector.py",
    "diagnose": "diagnose_sdlc.py",
    "diagnose-sdlc": "diagnose_sdlc.py",
    "fast-lint": "fast_lint.py",
    "lint": "fast_lint.py",
    "pre-commit-gate": "pre_commit_gate.py",
    "mcp": "mcp_server.py",
    "mcp-server": "mcp_server.py",
    "setup-hooks": "setup_hooks.py",
    "hooks": "setup_hooks.py",
    "hydrate-state": "hydrate_state.py",
    "hydrate": "hydrate_state.py",
    "traceability": "traceability_engine.py",
    "traceability-engine": "traceability_engine.py",
    "context-slice": "context_slice.py",
    "memory-bank": "memory_bank.py",
    "token-budget": "track_token_budget.py",
    "track-token-budget": "track_token_budget.py",
    "compact-context": "compact_code_context.py",
    "compact-code": "repo_skeletonizer.py",
    "validate-purpose": "validate_purpose.py",
    "validate-prd": "validate_prd.py",
    "validate-plan": "validate_plan.py",
    "validate-coder": "validate_coder.py",
    "validate-delta": "validate_delta_compliance.py",
    "validate-delta-compliance": "validate_delta_compliance.py",
    "validate-verify": "validate_verify.py",
    "qa-verdict": "qa_verdict.py",
    "test": "run_tests.py",
    "validate-api": "validate_api_contract.py",
    "api-contract": "validate_api_contract.py",
    "archive-task": "archive_task.py",
    "archive": "archive_task.py",
    "detect-drift": "detect_spec_drift.py",
    "detect-spec-drift": "detect_spec_drift.py",
    "coverage": "enforce_test_coverage.py",
    "enforce-coverage": "enforce_test_coverage.py",
    "enforce-test-coverage": "enforce_test_coverage.py",
    "test-honesty": "validate_test_honesty.py",
    "audit": "codebase_audit.py",
    "codebase-audit": "codebase_audit.py",
    "mutate": "mutation_runner.py",
    "mutation-test": "mutation_runner.py",
    "self-heal": "self_heal_loop.py",
    "code-review": "run_code_review.py",
    "run-code-review": "run_code_review.py",
    "security-scan": "security_owasp_scan.py",
    "owasp-scan": "security_owasp_scan.py",
    "security-owasp-scan": "security_owasp_scan.py",
    "security-surface": "security_surface_mapper.py",
    "validate-security-audit": "validate_security_audit.py",
    "skill-audit": "skill_audit.py",
    "audit-skills": "skill_audit.py",
    "reverse-spec": "reverse_spec_gen.py",
    "sync-spec": "sync_service_spec.py",
    "fast-track": "fast_track_change.py",
    "hotfix": "hotfix_gate.py",
    "refactor-impact": "check_refactor_impact.py",
    "check-refactor-impact": "check_refactor_impact.py",
    "validate-api-contract": "validate_api_contract.py",
    "e2e-gen": "e2e_generator.py",
    "triage-go": "triage_go.py",
    "triage-rust": "triage_rust.py",
    "triage-csharp": "triage_csharp.py",
    "triage-dotnet": "triage_csharp.py",
    "triage-frontend": "triage_frontend.py",
    "triage-db": "triage_db.py",
    "triage-security": "triage_security.py",
    "triage-qa": "triage_qa.py",
    "activate-subtask": "activate_subtask.py",
    "activate-task": "activate_subtask.py",
    "run-preflight": "preflight_run.py",
    "epic-plan": "preflight_run.py",
    "repo-skeletonizer": "repo_skeletonizer.py",
    "skeleton": "repo_skeletonizer.py",
    "self-heal-runner": "self_heal_runner.py",
    "sync-delta-spec": "sync_delta_spec.py",
    "task-lifecycle": "task_lifecycle.py",
    "scratchpad": "scratchpad_manager.py",
    "scratchpad-manager": "scratchpad_manager.py",
    "impact-analyzer": "impact_analyzer.py",
    "agent-telemetry": "agent_telemetry.py",
    "telemetry": "agent_telemetry.py",
    "init-skill": "init_skill.py",
    "package-skill": "package_skill.py",
    "quick-validate": "quick_validate.py",
    "learn-context": "learn_context.py",
    "with-server": "with_server.py",
    "hygiene": "hygiene.py",
    "context-audit": "context_audit.py",
    "prune-context": "context_audit.py",
    "code-map": "repo_skeletonizer.py",
    "run-compact": "run_compact.py",
    "harness-eval": "harness_eval.py",
    "harness-selftest": "harness_eval.py",
    "agy-hooks": "agy_hooks.py",
    "check-doc-slop": "check_doc_slop.py",
    "deslop": "check_doc_slop.py",
    "doc-craft": "check_doc_slop.py",
}


def discover_all_scripts(framework_root: Optional[str] = None) -> Dict[str, str]:
    """
    Returns a dictionary mapping script basename (e.g. 'context_slice.py')
    and normalized stem (e.g. 'context-slice', 'context_slice') to its absolute path
    in the NGPowers framework.
    Priority: scripts/*.py loaded first, then skills/*/scripts/*.py (so canonical
    skill implementations win over compatibility wrappers unless explicitly requested).
    """
    if not framework_root:
        framework_root = get_framework_root()

    registry: Dict[str, str] = {}

    core_scripts_dir = os.path.join(framework_root, "scripts")
    if os.path.isdir(core_scripts_dir):
        for fname in sorted(os.listdir(core_scripts_dir)):
            if fname.endswith(".py") and not fname.startswith("__"):
                full_path = os.path.join(core_scripts_dir, fname)
                stem = fname[:-3]
                registry[fname] = full_path
                registry[stem] = full_path
                registry[stem.replace("_", "-")] = full_path
                registry[f"scripts/{fname}"] = full_path

    skills_dir = os.path.join(framework_root, "skills")
    if os.path.isdir(skills_dir):
        for skill_name in sorted(os.listdir(skills_dir)):
            s_dir = os.path.join(skills_dir, skill_name, "scripts")
            if os.path.isdir(s_dir):
                for fname in sorted(os.listdir(s_dir)):
                    if fname.endswith(".py") and not fname.startswith("__"):
                        full_path = os.path.join(s_dir, fname)
                        stem = fname[:-3]
                        registry[fname] = full_path
                        registry[stem] = full_path
                        registry[stem.replace("_", "-")] = full_path
                        registry[f"skills/{skill_name}/scripts/{fname}"] = full_path

    return registry


def resolve_script_target(target_spec: str, framework_root: Optional[str] = None) -> Optional[str]:
    """Resolves a command name, alias, or relative script path to an absolute Python script path."""
    if not framework_root:
        framework_root = get_framework_root()

    norm_spec = target_spec.strip().replace("\\", "/")

    # Check direct alias first
    if norm_spec in COMMAND_ALIASES:
        norm_spec = COMMAND_ALIASES[norm_spec]

    registry = discover_all_scripts(framework_root)
    if norm_spec in registry:
        return registry[norm_spec]

    # Check basename fallback (e.g. ".ngpowers/scripts/state_db.py" or "scripts/context_slice.py")
    base = os.path.basename(norm_spec)
    if base in COMMAND_ALIASES:
        base = COMMAND_ALIASES[base]
    if base in registry:
        return registry[base]

    # Check explicit path relative to framework_root or current working directory
    for candidate_root in (framework_root, os.getcwd()):
        cand = os.path.abspath(os.path.join(candidate_root, norm_spec))
        if os.path.isfile(cand):
            return cand

    return None


def _is_junction_or_symlink(path: str) -> bool:
    """Checks if a path is a directory junction or symbolic link across Windows and Unix."""
    if os.path.islink(path):
        return True
    if hasattr(os.path, "isjunction") and os.path.isjunction(path):
        return True
    try:
        st = os.lstat(path)
        # FILE_ATTRIBUTE_REPARSE_POINT = 0x400 on Windows
        if hasattr(st, "st_file_attributes") and (st.st_file_attributes & 0x400):
            return True
    except OSError:
        pass
    return False


def run_doctor(
    target_dir: Optional[str] = None,
    as_json: bool = False,
    fix: bool = False,
    qa_only: bool = False,
) -> int:
    """Verifies NGPowers framework linkage, config schema drift, security scanners, PO/PSLC readiness, and isolation."""
    framework_root = get_framework_root()
    project_root = get_project_root(target_dir)
    is_external = os.path.normcase(framework_root) != os.path.normcase(project_root)

    checks = []
    agent_actions_required = []

    if fix:
        try:
            from load_config import migrate_project_config
            mig_res = migrate_project_config(project_root)
            checks.append({
                "check": "config_auto_migration",
                "status": "ok",
                "detail": f"Config migration ({mig_res['status']}): added_sections={mig_res['added_sections']}",
                "added_sections": mig_res["added_sections"],
                "added_keys": mig_res["added_keys"],
            })
        except Exception as exc:
            checks.append({"check": "config_auto_migration", "status": "error", "detail": str(exc)})
        try:
            from state_db import StateDB, resolve_db_path
            StateDB(resolve_db_path(project_root=project_root)).close()
        except Exception:
            pass

    # 1. Framework Root Check
    fw_ok = os.path.isdir(os.path.join(framework_root, "scripts")) and os.path.isdir(
        os.path.join(framework_root, "skills")
    )
    checks.append({
        "check": "framework_root",
        "status": "ok" if fw_ok else "error",
        "path": framework_root,
        "detail": "Core scripts and skills directories located",
    })

    # 2. Project Root & Isolation Check
    checks.append({
        "check": "project_root",
        "status": "ok",
        "path": project_root,
        "is_external_project": is_external,
        "detail": "External target project" if is_external else "Running inside NGPowers framework repo",
    })

    # 3. Config & State DB resolution
    from state_db import resolve_db_path
    old_env = os.environ.get("PROJECT_ROOT")
    try:
        os.environ["PROJECT_ROOT"] = project_root
        resolved_db = resolve_db_path()
        cfg = load_config(project_root)
    finally:
        if old_env is None:
            os.environ.pop("PROJECT_ROOT", None)
        else:
            os.environ["PROJECT_ROOT"] = old_env

    db_inside_project = os.path.normcase(resolved_db).startswith(os.path.normcase(project_root))
    checks.append({
        "check": "state_db_isolation",
        "status": "ok" if db_inside_project else "error",
        "db_path": resolved_db,
        "exists": os.path.exists(resolved_db),
        "config_project_name": cfg.get("project", {}).get("name"),
    })

    # 4. Check Directory Junctions / Links in Target Project
    linked_status = {}
    supported_folders = (
        ".ngpowers", ".agents", ".cursor", ".claude",
        ".windsurf", ".qwen", ".vscode", ".gigacode", ".opencode",
    )
    for folder in supported_folders:
        f_path = os.path.join(project_root, folder)
        if os.path.exists(f_path):
            sub_info = {}
            for sub in ("skills", "templates", "rules", "scripts"):
                s_path = os.path.join(f_path, sub)
                if os.path.exists(s_path):
                    if _is_junction_or_symlink(s_path):
                        sub_info[sub] = "junction/symlink"
                    elif sub == "skills" and os.path.isdir(s_path):
                        children = [os.path.join(s_path, child) for child in os.listdir(s_path)]
                        has_managed_copy = any(
                            os.path.isdir(child_p)
                            and not _is_junction_or_symlink(child_p)
                            and os.path.isfile(os.path.join(child_p, ".ngpowers_managed"))
                            for child_p in children
                        )
                        has_linked_child = any(_is_junction_or_symlink(child_p) for child_p in children)
                        if has_managed_copy:
                            sub_info[sub] = "materialized_copies"
                        elif has_linked_child:
                            sub_info[sub] = "selective_junctions"
                        else:
                            sub_info[sub] = "directory"
                    else:
                        sub_info[sub] = "directory"
            linked_status[folder] = sub_info

    checks.append({
        "check": "environment_links",
        "status": "ok" if linked_status else "warning",
        "environments": linked_status,
    })

    # 5. Optional AI-PSLC Readiness Check (advisory when lifecycle_scope is pslc or e2e)
    pslc_summary = None
    try:
        from load_config import load_profile
        prof = load_profile(project_root)
        if str(prof.get("lifecycle_scope", "pdlc")).lower() in ("pslc", "e2e"):
            from pslc_onboard import check_pslc_completeness
            pslc_summary = check_pslc_completeness(project_root=project_root, db_path=resolved_db)
            checks.append({
                "check": "pslc_readiness",
                "status": "ok" if pslc_summary.get("healthy") else "warning",
                "runtime_mode": pslc_summary.get("runtime_mode"),
                "gaps_count": pslc_summary.get("gaps_count", 0),
                "gaps": pslc_summary.get("gaps", []),
            })
            if not pslc_summary.get("healthy"):
                agent_actions_required.append(
                    f"AI-PSLC has {pslc_summary.get('gaps_count', 0)} onboarding gap(s). Run 'ngpowers pslc onboard --apply'."
                )
    except Exception:
        pass

    # 6. Config Schema Sync Check (detects missing sections/fields after framework updates)
    try:
        from load_config import find_missing_config_keys
        drift = find_missing_config_keys(project_root)
        has_drift = bool(drift.get("missing_keys")) or not drift.get("config_exists")
        checks.append({
            "check": "config_schema_sync",
            "status": "warning" if has_drift else "ok",
            "config_exists": drift.get("config_exists"),
            "missing_sections": drift.get("missing_sections", []),
            "missing_keys_count": len(drift.get("missing_keys", [])),
            "missing_keys_sample": drift.get("missing_keys", [])[:15],
            "action_hint": (
                "Run 'ngpowers doctor --fix' (or 'ngpowers update') to non-destructively backfill missing config sections."
                if has_drift else "All framework config sections are present."
            ),
        })
        if has_drift:
            agent_actions_required.append(
                f"Config schema drift detected (missing sections: {', '.join(drift.get('missing_sections', []) or ['config.yml'])}). "
                "Run 'ngpowers doctor --fix' or 'ngpowers update' to sync .ngpowers/config.yml."
            )
    except Exception:
        pass

    # 7. Security Readiness (strictness + applicable scanners under Zero Theater)
    try:
        from load_config import get_security_config
        from triage_security import check_installed_tools
        sec_cfg = get_security_config(project_root) or {}
        tool_info = check_installed_tools(project_root=project_root)
        missing_sc = tool_info.get("missing_scanners", [])
        strictness = str(sec_cfg.get("strictness", "maximum")).lower()
        checks.append({
            "check": "security_readiness",
            "status": "warning" if missing_sc else "ok",
            "strictness": strictness,
            "asvs_level": sec_cfg.get("asvs_level", "L3"),
            "installed_scanners": tool_info.get("installed_scanners", []),
            "missing_scanners": [m["tool"] for m in missing_sc],
            "install_hints": {m["tool"]: m["install_hint"] for m in missing_sc},
        })
        if missing_sc:
            names = ", ".join(m["tool"] for m in missing_sc)
            agent_actions_required.append(
                f"Security strictness='{strictness}': missing applicable scanners ({names}). "
                "Run 'ngpowers triage-security check-tools' for install hints."
            )
    except Exception:
        pass

    # 8. Product Owner & Observability Readiness (Phase -1)
    try:
        from backlog_engine import setup_product_and_observability
        po_det = setup_product_and_observability(detect_only=True, project_root=project_root)
        po_needs = bool(po_det.get("needs_setup"))
        checks.append({
            "check": "product_discovery_readiness",
            "status": "warning" if po_needs else "ok",
            "product_context_exists": po_det.get("product_context_exists"),
            "observability_configured": po_det.get("observability_configured"),
            "needs_setup": po_needs,
            "action_hint": (
                "Run 'ngpowers backlog setup' (or grill-me onboarding) to create docs/product/product_context.md and optional observability."
                if po_needs else "Product context and observability setup completed."
            ),
        })
        if po_needs:
            agent_actions_required.append(
                "Product Discovery onboarding pending (product_context.md or observability section not configured). "
                "Ask user via grill-me and run 'ngpowers backlog setup'."
            )
    except Exception:
        pass

    # 9. QA Readiness Check (E2E tier paths, framework deps, mutation engines, hooks, coverage cache)
    qa_summary = None
    try:
        from load_config import resolve_testing_tiers
        tiers_info = resolve_testing_tiers(project_root)
        detected_prof = {}
        try:
            from profile_manager import detect_repo_profile
            detected_prof = detect_repo_profile(project_root) or {}
        except Exception:
            detected_prof = {}
        det_candidates = detected_prof.get("detected_testing_candidates") or {}

        tier_statuses = {}
        missing_tier_paths = []
        invalid_tier_frameworks = []
        unconfirmed_tier_candidates = []
        for tier_key in ("api_e2e", "ui_e2e"):
            t_info = tiers_info.get(tier_key) or {}
            enabled = bool(t_info.get("enabled"))
            exists = bool(t_info.get("exists"))
            raw_path = t_info.get("raw_path") or ""
            fw_status = str(t_info.get("framework_status") or "missing")
            cands = list(det_candidates.get(tier_key) or [])
            tier_statuses[tier_key] = {
                "enabled": enabled,
                "path": raw_path,
                "abs_path": t_info.get("abs_path") or "",
                "exists": exists,
                "framework_status": fw_status,
                "framework_valid": bool(t_info.get("framework_valid", False)),
                "detected_frameworks": list(t_info.get("detected_frameworks") or []),
                "unit_frameworks": list(t_info.get("unit_frameworks") or []),
                "framework_warning": t_info.get("framework_warning") or "",
                "detected_candidates": cands,
            }
            if enabled and raw_path and not exists:
                missing_tier_paths.append(f"{tier_key}: {raw_path}")
            elif enabled and exists and fw_status == "mismatch":
                invalid_tier_frameworks.append(
                    t_info.get("framework_warning") or f"{tier_key}: {raw_path} lacks matching E2E dependencies"
                )
            if not raw_path and cands:
                cand_desc = ", ".join(
                    f"{c.get('path')} ({'/'.join(c.get('frameworks') or ['detected'])}"
                    f"{'; embedded in frontend' if c.get('embedded_in_frontend') else ''})"
                    for c in cands
                )
                unconfirmed_tier_candidates.append(f"{tier_key}: {cand_desc}")

        mutation_engines = {
            "python_builtin": True,
            "cargo_mutants": bool(shutil.which("cargo-mutants")),
            "gremlins": bool(shutil.which("gremlins")),
            "stryker_js": bool(shutil.which("npx") or shutil.which("stryker")),
            "stryker_net": bool(shutil.which("dotnet")),
        }
        pre_commit_ok = os.path.isfile(os.path.join(project_root, ".git", "hooks", "pre-commit"))
        cov_cache_ready = os.path.isdir(os.path.join(project_root, ".ngpowers", "cache", "coverage"))
        has_qa_warn = bool(missing_tier_paths or invalid_tier_frameworks or unconfirmed_tier_candidates)
        qa_summary = {
            "check": "qa_readiness",
            "status": "warning" if has_qa_warn else "ok",
            "tiers": tier_statuses,
            "missing_tier_paths": missing_tier_paths,
            "invalid_tier_frameworks": invalid_tier_frameworks,
            "unconfirmed_tier_candidates": unconfirmed_tier_candidates,
            "mutation_engines": mutation_engines,
            "pre_commit_hook_installed": pre_commit_ok,
            "coverage_cache_exists": cov_cache_ready,
        }
        checks.append(qa_summary)
        if missing_tier_paths:
            agent_actions_required.append(
                f"Enabled QA E2E tier path(s) missing on disk: {', '.join(missing_tier_paths)}. "
                "Update verify.testing_tiers in .ngpowers/config.yml."
            )
        if invalid_tier_frameworks:
            agent_actions_required.append(
                f"QA E2E tier path lacks expected E2E framework dependencies: {'; '.join(invalid_tier_frameworks)}. "
                "Verify with the user and update verify.testing_tiers in .ngpowers/config.yml (UI E2E may live inside a frontend project or a dedicated E2E repo)."
            )
        if unconfirmed_tier_candidates:
            agent_actions_required.append(
                f"Auto-detected E2E test contour candidate(s) while verify.testing_tiers path is unset: {'; '.join(unconfirmed_tier_candidates)}. "
                "Ask the user to confirm whether to wire them into verify.testing_tiers in .ngpowers/config.yml."
            )
    except Exception:
        pass

    all_ok = all(c["status"] != "error" for c in checks)
    report = {
        "status": "healthy" if all_ok else "unhealthy",
        "framework_root": framework_root,
        "project_root": project_root,
        "checks": [qa_summary] if (qa_only and qa_summary is not None) else checks,
        "agent_actions_required": agent_actions_required,
    }

    if as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    elif qa_only:
        print("=" * 65)
        print(" NGPowers QA Environment Readiness")
        print("=" * 65)
        if qa_summary:
            for tk, tv in (qa_summary.get("tiers") or {}).items():
                if tv["enabled"] and tv["path"] and not tv["exists"]:
                    st = "MISSING"
                elif tv["enabled"] and tv.get("framework_status") == "mismatch":
                    st = "MISMATCH"
                elif not tv["path"] and tv.get("detected_candidates"):
                    st = "CANDIDATE"
                elif tv["enabled"]:
                    fws = ",".join(tv.get("detected_frameworks") or [])
                    st = f"OK ({fws})" if fws else "OK"
                else:
                    st = "off"
                print(f"  Tier {tk:8s}: {st} (path={tv['path'] or '-'})")
            avail_eng = [k for k, v in (qa_summary.get("mutation_engines") or {}).items() if v]
            print(f"  Mutation Engines : {', '.join(avail_eng)}")
            print(f"  Pre-commit Hook  : {'installed' if qa_summary.get('pre_commit_hook_installed') else 'not installed'}")
            print(f"  Coverage Cache   : {'present' if qa_summary.get('coverage_cache_exists') else 'not created yet'}")
        print("=" * 65)
    else:
        print("=" * 65)
        print(" NGPowers Environment Doctor")
        print("=" * 65)
        print(f"  Framework Root : {framework_root}")
        print(f"  Project Root   : {project_root} ({'External Project' if is_external else 'Framework Repo'})")
        print(f"  State DB Path  : {resolved_db} ({'Isolated OK' if db_inside_project else 'LEAK DETECTED!'})")
        print("-" * 65)
        if linked_status:
            print("  Detected Agent Environments:")
            for env_name, subs in linked_status.items():
                subs_str = ", ".join(f"{k}:{v}" for k, v in subs.items()) or "base only"
                print(f"    - {env_name:12s} -> {subs_str}")
        else:
            print("  [!] No agent environment folders (.ngpowers / .agents) found in project root.")
        if pslc_summary is not None:
            print("-" * 65)
            print(f"  AI-PSLC Readiness : {pslc_summary.get('status', 'unknown').upper()} (runtime={pslc_summary.get('runtime_mode')}, gaps={pslc_summary.get('gaps_count', 0)})")
            for g in pslc_summary.get("gaps", []):
                print(f"    - [{g['code']}] {g['message']}")
        if agent_actions_required:
            print("-" * 65)
            print("  Recommended Sync / Readiness Actions:")
            for act in agent_actions_required:
                print(f"    * {act}")
        print("=" * 65)
        print(f"  Result: {'HEALTHY' if all_ok else 'ISSUES DETECTED'}")

    return 0 if all_ok else 1


def _get_project_banner_info() -> Tuple[str, bool, str]:
    """Return (project_root, is_configured, project_name) safely for CLI help rendering."""
    project_root = get_project_root()
    cfg_path = os.path.join(project_root, ".ngpowers", "config.yml")
    is_configured = os.path.isfile(cfg_path)
    project_name = os.path.basename(os.path.abspath(project_root)) or project_root
    if is_configured:
        try:
            cfg = load_config(project_root)
            if isinstance(cfg, dict):
                name = str((cfg.get("project") or {}).get("name") or "").strip()
                if name:
                    project_name = name
        except Exception:
            pass
    return project_root, is_configured, project_name


def print_help(all_commands: bool = False) -> None:
    """Render concise progressive help or full grouped reference when all_commands=True."""
    version = get_framework_version()
    if all_commands:
        print(render_all_help(version))
        return
    project_root, is_configured, project_name = _get_project_banner_info()
    print(render_main_help(version, project_root, is_configured, project_name))


AUTO_COMPACT_SCRIPTS = frozenset({
    "triage_go.py",
    "triage_rust.py",
    "triage_csharp.py",
    "triage_frontend.py",
    "triage_db.py",
    "triage_security.py",
    "triage_qa.py",
    "mutation_runner.py",
    "enforce_test_coverage.py",
    "security_owasp_scan.py",
})


def _should_auto_compact(script_path: str, script_args: list) -> bool:
    """Return True when a heavy CLI script's text output should be auto-compacted."""
    if os.path.basename(script_path) not in AUTO_COMPACT_SCRIPTS:
        return False
    if os.environ.get("NGPOWERS_NO_COMPACT", "").strip().lower() in ("1", "true", "yes"):
        return False
    args_list = [str(a) for a in (script_args or [])]
    if any(flag in args_list for flag in ("--no-compact", "--raw", "--json", "-h", "--help")):
        return False
    for i, tok in enumerate(args_list):
        low = tok.lower()
        if low in ("--format=json", "--format=sarif"):
            return False
        if low == "--format" and i + 1 < len(args_list) and args_list[i + 1].lower() in ("json", "sarif"):
            return False
    return True


def _exec_script_file(script_path: str) -> None:
    """Execute a Python script as __main__ without clobbering sys.argv[0]."""
    with tokenize.open(script_path) as f:
        source = f.read()
    code = compile(source, script_path, "exec")
    script_globals = {
        "__name__": "__main__",
        "__file__": script_path,
        "__package__": None,
        "__cached__": None,
    }
    exec(code, script_globals)


def execute_script(script_path: str, script_args: list, display_cmd: Optional[str] = None) -> None:
    """Executes a resolved NGPowers Python script in the context of the current PROJECT_ROOT and FRAMEWORK_ROOT."""
    import time
    framework_root = get_framework_root()
    project_root = get_project_root()
    os.environ["FRAMEWORK_ROOT"] = framework_root
    if "PROJECT_ROOT" not in os.environ:
        os.environ["PROJECT_ROOT"] = project_root

    script_dir = os.path.dirname(os.path.realpath(script_path))
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)

    raw_args = list(script_args or [])
    is_help_call = "-h" in raw_args or "--help" in raw_args
    compact_enabled = _should_auto_compact(script_path, raw_args)
    forwarded_args = [a for a in raw_args if a not in ("--no-compact", "--raw")]

    if not is_help_call and os.path.isdir(os.path.join(project_root, ".ngpowers")):
        script_base = os.path.basename(script_path)
        if script_base != "acp_gate.py":
            try:
                from acp_gate import is_kill_switch_active, is_mutating_script_call
                if is_mutating_script_call(script_path, forwarded_args):
                    ks = is_kill_switch_active(project_root=project_root)
                    if ks:
                        orig_stderr = sys.stderr
                        orig_stderr.write(
                            f"ACP BLOCKED (Kill-Switch active for scope '{ks['scope']}'): {ks['reason']}\n"
                        )
                        sys.exit(1)
            except SystemExit:
                raise
            except Exception:
                pass
        try:
            from execution_backend import GuardrailsMiddleware
            guardrails = GuardrailsMiddleware(project_root=project_root)
            forwarded_args = [guardrails.sanitize_input(str(a)) for a in forwarded_args]
        except Exception:
            pass

    t0 = time.perf_counter()
    status = "OK"
    err_msg = ""
    exit_code = 0
    orig_stdout, orig_stderr = sys.stdout, sys.stderr
    out_buf = io.StringIO() if compact_enabled else None
    err_buf = io.StringIO() if compact_enabled else None
    prog = f"ngpowers {display_cmd}" if display_cmd else script_path

    try:
        if compact_enabled:
            sys.stdout = out_buf  # type: ignore[assignment]
            sys.stderr = err_buf  # type: ignore[assignment]
        sys.argv = [prog] + forwarded_args
        _exec_script_file(script_path)
    except SystemExit as exc:
        if exc.code not in (None, 0):
            status = "ERROR"
            err_msg = f"exit={exc.code}"
            exit_code = exc.code if isinstance(exc.code, int) else 1
        raise
    except Exception as exc:
        status = "ERROR"
        err_msg = str(exc)
        exit_code = 1
        raise
    finally:
        if compact_enabled:
            sys.stdout = orig_stdout
            sys.stderr = orig_stderr
            out_text = out_buf.getvalue() if out_buf is not None else ""
            err_text = err_buf.getvalue() if err_buf is not None else ""
            combined = out_text
            if err_text:
                if combined and not combined.endswith("\n"):
                    combined += "\n"
                combined += err_text
            if combined:
                try:
                    from run_compact import compact_text_output
                    label = os.path.splitext(os.path.basename(script_path))[0]
                    compacted, was_compacted, _ = compact_text_output(
                        combined,
                        project_root=project_root,
                        label=label,
                        exit_code=exit_code,
                    )
                    if was_compacted:
                        orig_stdout.write(compacted + ("\n" if not compacted.endswith("\n") else ""))
                    else:
                        if out_text:
                            orig_stdout.write(out_text)
                        if err_text:
                            orig_stderr.write(err_text)
                except Exception:
                    if out_text:
                        orig_stdout.write(out_text)
                    if err_text:
                        orig_stderr.write(err_text)
        telemetry_disabled = str(os.environ.get("NGPOWERS_DISABLE_TELEMETRY") or "").strip().lower() in ("1", "true", "yes")
        if not is_help_call and not telemetry_disabled:
            try:
                if os.path.isdir(os.path.join(project_root, ".ngpowers")):
                    from agent_telemetry import AgentTelemetry
                    duration_ms = round((time.perf_counter() - t0) * 1000)
                    AgentTelemetry(project_root).record_span(
                        name=f"cli.{os.path.basename(script_path)}",
                        duration_ms=duration_ms,
                        status=status,
                        attributes={"args": [str(a) for a in forwarded_args[:5]]},
                        error_message=err_msg or None,
                    )
            except Exception:
                pass


def _run_script_help(script_path: str, display_cmd: str) -> int:
    """Invoke a resolved script with --help and normalize clean exit codes."""
    try:
        execute_script(script_path, ["--help"], display_cmd=display_cmd)
    except SystemExit as exc:
        if exc.code in (None, 0):
            return 0
        return exc.code if isinstance(exc.code, int) else 1
    return 0


def handle_help_command(rest: list) -> int:
    """Handle `ngpowers help [command | group | --all | --search <keyword>]`."""
    if not rest:
        print_help(all_commands=False)
        return 0

    first = rest[0]
    if first in ("-h", "--help"):
        spec = get_command_spec("help")
        if spec:
            print(render_command_header(spec))
        return 0

    if first in ("--all", "-a"):
        print_help(all_commands=True)
        return 0

    if first in ("--search", "-s", "search"):
        query = " ".join(rest[1:]).strip()
        if not query:
            print("[Error] 'ngpowers help --search' requires a keyword.", file=sys.stderr)
            return 1
        print(render_search_results(query, search_commands(query)))
        return 0

    if first in ("--group", "-g"):
        if len(rest) < 2:
            print("[Error] 'ngpowers help --group' requires a group name.", file=sys.stderr)
            return 1
        grp_name = rest[1]
        grp = get_group_spec(grp_name, allow_aliases=True)
        if not grp:
            suggestions = suggest_names(grp_name, include_groups=True)
            print(f"[Error] Unknown NGPowers command group: '{grp_name}'.", file=sys.stderr)
            if suggestions:
                print(f"Did you mean: {', '.join(suggestions)}?", file=sys.stderr)
            print("Run 'ngpowers --help' to list available groups.", file=sys.stderr)
            return 1
        print(render_group_help(grp))
        return 0

    target = first
    # 1. Exact group ID (no group aliases override command names)
    grp_exact = get_group_spec(target, allow_aliases=False)
    if grp_exact:
        print(render_group_help(grp_exact))
        return 0

    # 2. Catalog command (canonical or alias)
    spec = get_command_spec(target)
    if spec:
        print(render_command_header(spec, invoked_as=target))
        if spec.script:
            script_path = resolve_script_target(spec.script)
            if script_path:
                print("\nOptions & Script Reference:")
                return _run_script_help(script_path, display_cmd=target)
        return 0

    # 3. Group alias fallback
    grp_alias = get_group_spec(target, allow_aliases=True)
    if grp_alias:
        print(render_group_help(grp_alias))
        return 0

    # 4. Unaliased script fallback
    script_path = resolve_script_target(target)
    if script_path:
        return _run_script_help(script_path, display_cmd=target)

    suggestions = suggest_names(target, include_groups=True)
    print(f"[Error] Unknown NGPowers command or group: '{target}'.", file=sys.stderr)
    if suggestions:
        print(f"Did you mean: {', '.join(suggestions)}?", file=sys.stderr)
    print("Run 'ngpowers --help' or 'ngpowers help --search <keyword>'.", file=sys.stderr)
    return 1


def main() -> None:
    args = sys.argv[1:]
    if not args:
        print_help(all_commands=False)
        sys.exit(0)
    if args[0] in ("-h", "--help"):
        show_all = "--all" in args[1:] or "-a" in args[1:]
        print_help(all_commands=show_all)
        sys.exit(0)
    if args[0] == "--help-all":
        print_help(all_commands=True)
        sys.exit(0)
    if args[0] in ("-V", "--version"):
        print(f"ngpowers {get_framework_version()}")
        sys.exit(0)

    cmd = args[0]
    rest = args[1:]

    if cmd == "help":
        sys.exit(handle_help_command(rest))

    if cmd == "version":
        import argparse
        vp = argparse.ArgumentParser(prog="ngpowers version", description="Show or bump NGPowers SSOT version")
        vp.add_argument("--bump", default="", help="New SemVer version (e.g. 2.2.0) to update VERSION, plugin.json, README.md")
        vp.add_argument("--json", action="store_true", help="Output JSON")
        v_args = vp.parse_args(rest)
        if v_args.bump:
            res = bump_framework_version(v_args.bump, framework_root=get_framework_root())
            if v_args.json:
                print(json.dumps(res, indent=2, ensure_ascii=False))
            else:
                print(f"Bumped NGPowers version: {res['old_version']} -> {res['new_version']} ({', '.join(res['updated_files'])})")
        else:
            ver = get_framework_version()
            if v_args.json:
                print(json.dumps({"version": ver, "framework_root": get_framework_root()}, indent=2, ensure_ascii=False))
            else:
                print(f"ngpowers {ver}")
        sys.exit(0)

    # Built-in environment lifecycle commands
    if cmd in ("init", "reconfigure", "install", "update", "uninstall"):
        install_script = os.path.join(get_framework_root(), "scripts", "install_agent_env.py")
        if "-h" in rest or "--help" in rest:
            spec = get_command_spec(cmd)
            if spec:
                print(render_command_header(spec, invoked_as=cmd))
                print("\nOptions:")
            sys.exit(_run_script_help(install_script, display_cmd=cmd))
        forwarded = list(rest)
        if cmd == "update" and "--update" not in forwarded:
            forwarded.insert(0, "--update")
        elif cmd == "uninstall" and "--uninstall" not in forwarded:
            forwarded.insert(0, "--uninstall")
        elif cmd == "init" and "--init" not in forwarded:
            forwarded.insert(0, "--init")
        elif cmd == "reconfigure" and "--reconfigure" not in forwarded:
            forwarded.insert(0, "--reconfigure")
        execute_script(install_script, forwarded, display_cmd=cmd)
        return

    if cmd in ("pslc-onboard", "pslc-doctor"):
        pslc_script = os.path.join(get_framework_root(), "scripts", "pslc_onboard.py")
        subcmd = "onboard" if cmd == "pslc-onboard" else "doctor"
        forwarded = list(rest)
        if "-h" not in forwarded and "--help" not in forwarded:
            if not forwarded or forwarded[0] not in ("onboard", "doctor", "seed-knowledge", "detect-runtime"):
                forwarded.insert(0, subcmd)
        execute_script(pslc_script, forwarded, display_cmd=cmd)
        return

    if cmd == "prune-context":
        audit_script = os.path.join(get_framework_root(), "scripts", "context_audit.py")
        forwarded = list(rest)
        if "-h" not in forwarded and "--help" not in forwarded:
            if not forwarded or forwarded[0] not in ("audit", "prune"):
                forwarded.insert(0, "prune")
        execute_script(audit_script, forwarded, display_cmd=cmd)
        return

    if cmd == "code-map":
        skel_script = os.path.join(get_framework_root(), "scripts", "repo_skeletonizer.py")
        forwarded = list(rest)
        if "-h" not in forwarded and "--help" not in forwarded:
            if "--code-map" not in forwarded:
                forwarded.insert(0, "--code-map")
        execute_script(skel_script, forwarded, display_cmd=cmd)
        return

    if cmd == "doctor":
        if "-h" in rest or "--help" in rest:
            spec = get_command_spec("doctor")
            if spec:
                print(render_command_header(spec))
            sys.exit(0)
        as_json = "--json" in rest
        do_fix = "--fix" in rest or "--migrate-config" in rest
        qa_only = "--qa" in rest
        target_dir = None
        for i, arg in enumerate(rest):
            if arg in ("--target", "--dir") and i + 1 < len(rest):
                target_dir = rest[i + 1]
        rc = run_doctor(target_dir=target_dir, as_json=as_json, fix=do_fix, qa_only=qa_only)
        sys.exit(rc)

    if cmd == "list":
        if "-h" in rest or "--help" in rest:
            spec = get_command_spec("list")
            if spec:
                print(render_command_header(spec))
            sys.exit(0)
        search_q = ""
        for i, arg in enumerate(rest):
            if arg in ("--search", "-s") and i + 1 < len(rest):
                search_q = rest[i + 1].strip().lower()
            elif arg.startswith("--search="):
                search_q = arg.split("=", 1)[1].strip().lower()
        registry = discover_all_scripts()
        seen_paths = sorted(set(registry.values()))
        fw_root = get_framework_root()
        items = []
        for p in seen_paths:
            rel = os.path.relpath(p, fw_root).replace("\\", "/")
            base = os.path.basename(p)
            if search_q and search_q not in base.lower() and search_q not in rel.lower():
                continue
            items.append((base, rel))
        header = f"Available NGPowers Scripts matching '{search_q}' ({len(items)}):" if search_q else f"Available NGPowers Scripts ({len(items)}):"
        print(header)
        for base, rel in items:
            print(f"  - {base:32s} ({rel})")
        sys.exit(0)

    if cmd == "run":
        if not rest:
            print("[Error] 'ngpowers run' requires a script name or path.", file=sys.stderr)
            sys.exit(1)
        if rest[0] in ("-h", "--help"):
            spec = get_command_spec("run")
            if spec:
                print(render_command_header(spec))
            sys.exit(0)
        target_spec = rest[0]
        script_args = rest[1:]
        display_cmd = f"run {os.path.basename(target_spec)}"
    else:
        target_spec = cmd
        script_args = rest
        display_cmd = cmd

    script_path = resolve_script_target(target_spec)
    if not script_path:
        suggestions = suggest_names(target_spec, include_groups=False)
        print(f"[Error] Unknown NGPowers command or script: '{target_spec}'.", file=sys.stderr)
        if suggestions:
            print(f"Did you mean: {', '.join(suggestions)}?", file=sys.stderr)
        print("Run 'ngpowers --help' or 'ngpowers help --search <keyword>'.", file=sys.stderr)
        sys.exit(1)

    execute_script(script_path, script_args, display_cmd=display_cmd)


if __name__ == "__main__":
    main()

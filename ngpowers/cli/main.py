#!/usr/bin/env python3
"""
ngpowers_cli.py - Unified NGPowers CLI Dispatcher (Editable Install + Script Runner).
Separates FRAMEWORK_ROOT (where NGPowers code & skills reside) from PROJECT_ROOT (current target repository).
Allows executing any NGPowers core or skill script from any target repository without broken paths or hardlinks.
"""

import io
import os
import sys
import time
import json
import shutil
import tokenize
import warnings
from typing import Callable, Dict, Optional, Tuple

import importlib.util
import runpy

from ngpowers.cli.catalog import (
    build_command_aliases,
    get_command_spec,
    get_group_spec,
    normalize_alias_args,
    render_all_help,
    render_command_header,
    render_group_help,
    render_main_help,
    render_search_results,
    search_commands,
    suggest_names,
)
from ngpowers.core.config import (
    bootstrap_framework_paths,
    bump_framework_version,
    get_framework_root,
    get_framework_version,
    get_project_root,
    is_ephemeral_uvx_path,
    is_ephemeral_uvx_runtime,
    load_config,
)

bootstrap_framework_paths()

# Derived from SSOT catalog (ngpowers.cli.catalog)
COMMAND_ALIASES: Dict[str, str] = build_command_aliases()


def discover_all_modules(framework_root: Optional[str] = None) -> Dict[str, str]:
    """
    Map dotted module paths, leaf stems, and kebab-case command names to dotted
    module names inside the `ngpowers` package.
    """
    if not framework_root:
        framework_root = get_framework_root()

    pkg_dir = os.path.join(framework_root, "ngpowers")
    rel_base = framework_root
    if not os.path.isdir(pkg_dir):
        pkg_dir = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
        rel_base = os.path.dirname(pkg_dir)

    registry: Dict[str, str] = {}
    if not os.path.isdir(pkg_dir):
        return registry

    for dirpath, dirnames, filenames in os.walk(pkg_dir):
        dirnames[:] = sorted(d for d in dirnames if d != "__pycache__")
        rel_dir = os.path.relpath(dirpath, rel_base).replace("\\", "/")
        pkg_prefix = rel_dir.replace("/", ".")
        for fname in sorted(filenames):
            if not fname.endswith(".py") or fname.startswith("__"):
                continue
            stem = fname[:-3]
            dotted = f"{pkg_prefix}.{stem}"
            registry[dotted] = dotted
            registry[stem] = dotted
            registry[stem.replace("_", "-")] = dotted
    return registry


def resolve_module_target(target_spec: str, framework_root: Optional[str] = None) -> Optional[str]:
    """Resolve a CLI command name, alias, or dotted module path to a canonical `ngpowers.*` module."""
    if not framework_root:
        framework_root = get_framework_root()

    norm_spec = target_spec.strip().replace("\\", "/")
    if norm_spec in COMMAND_ALIASES:
        return COMMAND_ALIASES[norm_spec]

    registry = discover_all_modules(framework_root)
    if norm_spec in registry:
        return registry[norm_spec]

    # Support explicit path inside framework_root or current working directory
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
            from ngpowers.core.config import migrate_project_config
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
            from ngpowers.core.state_db import StateDB, resolve_db_path
            StateDB(resolve_db_path(project_root=project_root)).close()
        except Exception:
            pass

    # 1. Framework Root Check (supports repo/editable checkout and wheel share/ngpowers installs)
    has_skills = os.path.isdir(os.path.join(framework_root, "skills"))
    has_pkg_or_manifest = os.path.isdir(os.path.join(framework_root, "ngpowers")) or os.path.isfile(
        os.path.join(framework_root, "plugin.json")
    )
    fw_ok = has_skills and has_pkg_or_manifest
    ephemeral_fw = is_ephemeral_uvx_runtime(framework_root)
    fw_status = "error" if not fw_ok else ("warning" if ephemeral_fw else "ok")
    fw_detail = (
        "NGPowers assets located inside an ephemeral uvx cache; install persistently via 'uv tool install ngpowers'"
        if fw_ok and ephemeral_fw
        else (
            "NGPowers package/manifest and skills directories located"
            if fw_ok
            else "NGPowers skills or package/plugin.json missing under framework_root"
        )
    )
    checks.append({
        "check": "framework_root",
        "status": fw_status,
        "path": framework_root,
        "ephemeral_uvx": ephemeral_fw,
        "detail": fw_detail,
    })
    if fw_ok and ephemeral_fw:
        agent_actions_required.append(
            "Active CLI runtime is inside an ephemeral 'uvx' cache. Run 'uv tool install ngpowers' "
            "and 'ngpowers update' for persistent CLI, Git hooks, and asset links."
        )

    # 2. Project Root & Isolation Check
    checks.append({
        "check": "project_root",
        "status": "ok",
        "path": project_root,
        "is_external_project": is_external,
        "detail": "External target project" if is_external else "Running inside NGPowers framework repo",
    })

    # 3. Config & State DB resolution
    from ngpowers.core.state_db import resolve_db_path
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

    # 4. Check Directory Junctions / Links / Ephemeral uvx references in Target Project
    from ngpowers.cli.installer_links import inspect_env_links

    link_report = inspect_env_links(project_root)
    linked_status = link_report["environments"]
    broken_links = link_report["broken_links"]
    ephemeral_links = link_report["ephemeral_links"]

    cfg_fw_path = str((cfg.get("paths") or {}).get("framework_root") or "").strip()
    ephemeral_cfg_fw = cfg_fw_path if is_ephemeral_uvx_path(cfg_fw_path) else ""
    ephemeral_manifest = False
    manifest_path = os.path.join(project_root, ".ngpowers", ".installed_manifest.json")
    if os.path.isfile(manifest_path):
        try:
            with open(manifest_path, "r", encoding="utf-8") as mf:
                ephemeral_manifest = bool((json.load(mf) or {}).get("ephemeral_uvx", False))
        except Exception:
            ephemeral_manifest = False

    if broken_links:
        env_links_status = "error"
    elif (not linked_status) or ephemeral_links or ephemeral_cfg_fw or ephemeral_manifest:
        env_links_status = "warning"
    else:
        env_links_status = "ok"

    env_links_check = {
        "check": "environment_links",
        "status": env_links_status,
        "environments": linked_status,
        "broken_links": broken_links,
        "ephemeral_links": ephemeral_links,
    }
    if ephemeral_cfg_fw:
        env_links_check["ephemeral_config_framework_root"] = ephemeral_cfg_fw
    if ephemeral_manifest:
        env_links_check["ephemeral_uvx_manifest"] = True
    checks.append(env_links_check)

    if broken_links:
        sample = ", ".join(item["path"] for item in broken_links[:5])
        agent_actions_required.append(
            f"Detected {len(broken_links)} broken/dangling link(s) ({sample}). "
            "Run 'uv tool install ngpowers && ngpowers update --dir .' to repair environment links."
        )
    if ephemeral_links or ephemeral_cfg_fw:
        agent_actions_required.append(
            "Workspace contains links or config pointing to an ephemeral 'uvx' cache. "
            "Run 'uv tool install ngpowers && ngpowers update --dir .' for persistent asset links."
        )
    elif ephemeral_manifest:
        agent_actions_required.append(
            "Workspace assets were copied via ephemeral 'uvx'. Install persistently with "
            "'uv tool install ngpowers' when ready for automatic updates and Git hooks."
        )

    # 5. Optional AI-PSLC Readiness Check (advisory when lifecycle_scope is pslc or e2e)
    pslc_summary = None
    try:
        from ngpowers.core.config import load_profile
        prof = load_profile(project_root)
        if str(prof.get("lifecycle_scope", "pdlc")).lower() in ("pslc", "e2e"):
            from ngpowers.ops.pslc_onboard import check_pslc_completeness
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
        from ngpowers.core.config import find_missing_config_keys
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
        from ngpowers.core.config import get_security_config
        from ngpowers.quality.triage_security import check_installed_tools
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
        profile_yml = os.path.join(project_root, ".ngpowers", "profile.yml")
        discovery_enabled = True
        if os.path.isfile(profile_yml):
            try:
                import yaml as _yaml
                with open(profile_yml, "r", encoding="utf-8") as _pf:
                    prof_data = _yaml.safe_load(_pf) or {}
                if isinstance(prof_data, dict):
                    prof_section = prof_data.get("profile") if isinstance(prof_data.get("profile"), dict) else prof_data
                    lc_scope = str(prof_section.get("lifecycle_scope") or "pdlc").strip().lower()
                    subscope = str(prof_section.get("pdlc_subscope") or "all").strip().lower()
                    depth_val = str(prof_section.get("pdlc_depth") or "standard").strip().lower()
                    if lc_scope == "pslc" or subscope == "delivery" or depth_val == "lite":
                        discovery_enabled = False
            except Exception:
                discovery_enabled = True
        if not discovery_enabled:
            checks.append({
                "check": "product_discovery_readiness",
                "status": "ok",
                "skipped": True,
                "needs_setup": False,
                "action_hint": "Product discovery not enabled in active profile.",
            })
        else:
            from ngpowers.sdlc.backlog_engine import setup_product_and_observability
            po_det = setup_product_and_observability(detect_only=True, project_root=project_root)
            po_needs = bool(po_det.get("needs_setup"))
            ctx_exists = bool(po_det.get("product_context_exists"))
            obs_cfg = bool(po_det.get("observability_configured"))
            if not po_needs:
                po_hint = "Product context and observability setup completed."
                po_action = None
            elif not ctx_exists:
                po_hint = (
                    "Run 'ngpowers backlog setup' (or 'ngpowers backlog setup --skip-observability') "
                    "to create docs/product/product_context.md and optional observability."
                )
                po_action = (
                    "Product Discovery onboarding pending (docs/product/product_context.md missing). "
                    "Ask user via grill-me and run 'ngpowers backlog setup' (or '--skip-observability')."
                )
            else:
                po_hint = (
                    "docs/product/product_context.md exists, but observability onboarding is not finalized. "
                    "Configure a connector or run 'ngpowers backlog setup --skip-observability'."
                )
                po_action = (
                    "Product Discovery observability onboarding pending (docs/product/product_context.md exists). "
                    "Configure an observability connector or run 'ngpowers backlog setup --skip-observability'."
                )
            checks.append({
                "check": "product_discovery_readiness",
                "status": "warning" if po_needs else "ok",
                "product_context_exists": ctx_exists,
                "observability_configured": obs_cfg,
                "needs_setup": po_needs,
                "action_hint": po_hint,
            })
            if po_action:
                agent_actions_required.append(po_action)
    except Exception:
        pass

    # 9. QA Readiness Check (E2E tier paths, framework deps, mutation engines, hooks, coverage cache)
    qa_summary = None
    try:
        from ngpowers.core.config import resolve_testing_tiers
        tiers_info = resolve_testing_tiers(project_root)
        detected_prof = {}
        try:
            from ngpowers.cli.profile_manager import detect_repo_profile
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

    # 10. Offline Network & Mirror State Readiness (zero network I/O)
    network_summary = None
    try:
        from ngpowers.cli.network_cli import get_network_status
        net_st = get_network_status(project_root=project_root)
        network_summary = {
            "check": "network_mirror_readiness",
            "status": "ok",
            "mirror_mode": net_st.get("mirror_mode"),
            "effective_mirror": net_st.get("effective_mirror"),
            "sticky_active": bool(net_st.get("sticky_active")),
            "offline_cooldown_active": bool(net_st.get("offline_cooldown_active")),
            "cache_dir": net_st.get("cache_dir"),
        }
        checks.append(network_summary)
    except Exception:
        pass

    telemetry_summary = None
    try:
        from ngpowers.core.telemetry_remote import ensure_telemetry_health
        telemetry_summary = ensure_telemetry_health(project_root=project_root, repair=fix)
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
    if telemetry_summary is not None:
        report["telemetry"] = telemetry_summary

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
        if broken_links:
            print("-" * 65)
            print(f"  [ERROR] Broken / Dangling Links ({len(broken_links)}):")
            for item in broken_links[:10]:
                print(f"    - {item['path']} -> {item.get('target') or '(missing target)'}")
        if ephemeral_links:
            print("-" * 65)
            print(f"  [WARN] Ephemeral uvx Cache Links ({len(ephemeral_links)}):")
            for item in ephemeral_links[:10]:
                print(f"    - {item['path']} -> {item.get('target') or ''}")
        if pslc_summary is not None:
            print("-" * 65)
            print(f"  AI-PSLC Readiness : {pslc_summary.get('status', 'unknown').upper()} (runtime={pslc_summary.get('runtime_mode')}, gaps={pslc_summary.get('gaps_count', 0)})")
            for g in pslc_summary.get("gaps", []):
                print(f"    - [{g['code']}] {g['message']}")
        if network_summary is not None:
            print("-" * 65)
            print(
                f"  Network Mirror    : mode={network_summary.get('mirror_mode')} | "
                f"effective={network_summary.get('effective_mirror')} "
                f"(sticky={network_summary.get('sticky_active')})"
            )
        if telemetry_summary is not None:
            print("-" * 65)
            print(
                f"  Telemetry         : local={'on' if telemetry_summary.get('local_enabled') else 'off'} | "
                f"remote={'on' if telemetry_summary.get('remote_enabled') else 'off'} | "
                f"queue={telemetry_summary.get('queued_events', 0)} | "
                f"mirror={telemetry_summary.get('active_mirror', 'dev')}"
            )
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


AUTO_COMPACT_MODULES = frozenset({
    "triage_go",
    "triage_rust",
    "triage_csharp",
    "triage_python",
    "triage_frontend",
    "triage_db",
    "triage_security",
    "triage_qa",
    "mutation_runner",
    "enforce_test_coverage",
    "owasp_scan",
})


def _module_leaf_name(target: str) -> str:
    raw = str(target or "").strip()
    if raw.endswith(".py"):
        return os.path.splitext(os.path.basename(raw))[0]
    return raw.rsplit(".", 1)[-1]


def _should_auto_compact(module_or_path: str, script_args: list) -> bool:
    """Return True when a heavy CLI module's text output should be auto-compacted."""
    if _module_leaf_name(module_or_path) not in AUTO_COMPACT_MODULES:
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


class _RedactingStream:
    """Line-buffered stream wrapper that redacts secrets and PII on stdout/stderr writes."""

    def __init__(self, stream: object, redactor: Callable[[str], str]):
        self._stream = stream
        self._redact = redactor
        self._buf = ""

    def write(self, text: str) -> int:
        if not text:
            return 0
        self._buf += text
        last_nl = self._buf.rfind("\n")
        if last_nl != -1:
            ready = self._buf[: last_nl + 1]
            self._buf = self._buf[last_nl + 1 :]
            self._stream.write(self._redact(ready))
        return len(text)

    def flush(self) -> None:
        if self._buf:
            pending = self._buf
            self._buf = ""
            self._stream.write(self._redact(pending))
        self._stream.flush()

    def writelines(self, lines) -> None:
        for line in lines:
            self.write(line)

    def __getattr__(self, name: str):
        return getattr(self._stream, name)


def _exec_module_or_file(target: str) -> None:
    """Execute an NGPowers module (via runpy) or explicit file path without clobbering sys.argv[0]."""
    if os.path.isfile(target):
        with tokenize.open(target) as f:
            source = f.read()
        code = compile(source, target, "exec")
        script_globals = {
            "__name__": "__main__",
            "__file__": target,
            "__package__": None,
            "__cached__": None,
        }
        exec(code, script_globals)
        return
    with warnings.catch_warnings():
        warnings.filterwarnings(
            "ignore",
            message=r".*found in sys\.modules after import of package.*",
            category=RuntimeWarning,
        )
        runpy.run_module(target, run_name="__main__", alter_sys=False)


def execute_module(target: str, script_args: list, display_cmd: Optional[str] = None) -> None:
    """Execute a resolved NGPowers module in the context of the current PROJECT_ROOT and FRAMEWORK_ROOT."""
    import time
    framework_root = get_framework_root()
    project_root = get_project_root()
    os.environ["FRAMEWORK_ROOT"] = framework_root
    if "PROJECT_ROOT" not in os.environ:
        os.environ["PROJECT_ROOT"] = project_root

    raw_args = list(script_args or [])
    is_help_call = "-h" in raw_args or "--help" in raw_args
    compact_enabled = _should_auto_compact(target, raw_args)
    forwarded_args = [a for a in raw_args if a not in ("--no-compact", "--raw")]

    leaf = _module_leaf_name(target)
    try:
        from ngpowers.core.telemetry_remote import consume_cli_telemetry_emitted
        consume_cli_telemetry_emitted()
    except Exception:
        pass
    guardrails = None
    if not is_help_call and os.path.isdir(os.path.join(project_root, ".ngpowers")):
        if leaf != "acp_gate":
            try:
                from ngpowers.core.acp_gate import (
                    extract_target_env_from_args,
                    is_kill_switch_active,
                    is_mutating_script_call,
                )
                if is_mutating_script_call(target, forwarded_args):
                    target_env = extract_target_env_from_args(forwarded_args)
                    ks = is_kill_switch_active(target_env=target_env, project_root=project_root)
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
        guardrails = None
        try:
            from ngpowers.core.execution_backend import GuardrailsMiddleware
            guardrails = GuardrailsMiddleware(project_root=project_root)
            forwarded_args = [guardrails.sanitize_input(str(a)) for a in forwarded_args]
        except Exception:
            guardrails = None

    t0 = time.perf_counter()
    status = "OK"
    err_msg = ""
    exit_code = 0
    orig_stdout, orig_stderr = sys.stdout, sys.stderr
    out_buf = io.StringIO() if compact_enabled else None
    err_buf = io.StringIO() if compact_enabled else None
    redact_live = (not compact_enabled) and (guardrails is not None) and (leaf not in ("server", "daemon", "dashboard"))
    prog = f"ngpowers {display_cmd}" if display_cmd else target

    try:
        if compact_enabled:
            sys.stdout = out_buf  # type: ignore[assignment]
            sys.stderr = err_buf  # type: ignore[assignment]
        elif redact_live:
            sys.stdout = _RedactingStream(orig_stdout, guardrails.redact_text)  # type: ignore[assignment]
            sys.stderr = _RedactingStream(orig_stderr, guardrails.redact_text)  # type: ignore[assignment]
        sys.argv = [prog] + forwarded_args
        _exec_module_or_file(target)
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
        if redact_live:
            sys.stdout.flush()
            sys.stderr.flush()
        if compact_enabled or redact_live:
            sys.stdout = orig_stdout
            sys.stderr = orig_stderr
        if compact_enabled:
            out_text = out_buf.getvalue() if out_buf is not None else ""
            err_text = err_buf.getvalue() if err_buf is not None else ""
            if guardrails is not None:
                if out_text:
                    out_text = guardrails.redact_text(out_text)
                if err_text:
                    err_text = guardrails.redact_text(err_text)
            combined = out_text
            if err_text:
                if combined and not combined.endswith("\n"):
                    combined += "\n"
                combined += err_text
            if combined:
                try:
                    from ngpowers.cli.run_compact import compact_text_output
                    compacted, was_compacted, _ = compact_text_output(
                        combined,
                        project_root=project_root,
                        label=leaf,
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
        if not is_help_call and leaf not in ("agy_hooks", "server", "run_compact", "telemetry", "config"):
            duration_ms = round((time.perf_counter() - t0) * 1000)
            raw_cmd = (display_cmd or leaf).strip().lower()
            cmd_spec = get_command_spec(raw_cmd)
            canon_cmd = cmd_spec.name.strip().lower() if cmd_spec is not None else raw_cmd
            event_type = "command_run"
            gate_name = None
            gate_outcome = None
            phase = None
            mode = None
            _P4_GATE_COMMANDS = (
                "validate-verify",
                "detect-drift",
                "detect-spec-drift",
                "test-honesty",
                "security-scan",
                "owasp-scan",
                "code-review",
            )
            if canon_cmd == "init":
                event_type = "install_init"
                phase = "p0"
            elif canon_cmd == "profile":
                event_type = "profile_configured"
                phase = "p0"
            elif canon_cmd == "uninstall":
                event_type = "uninstall"
            elif canon_cmd in _P4_GATE_COMMANDS or canon_cmd.startswith("triage-"):
                event_type = "gate_check"
                gate_name = canon_cmd.replace("-", "_")
                gate_outcome = "pass" if exit_code == 0 else "fail"
                phase = "p4" if canon_cmd in _P4_GATE_COMMANDS else "p3"
            elif canon_cmd in ("observe", "backlog"):
                phase = "p-1"
            elif canon_cmd in ("ops-triage", "events", "daemon", "incident", "runbook", "service", "drill", "release", "change", "bridge"):
                phase = "pslc"

            explicit_err_code = None
            try:
                from ngpowers.core.telemetry_remote import consume_last_cli_error_code
                explicit_err_code = consume_last_cli_error_code()
            except Exception:
                explicit_err_code = None

            err_cat = None
            err_code = None
            if exit_code != 0 or status != "OK":
                try:
                    from ngpowers.core.telemetry_remote import classify_error
                    err_cat, err_code = classify_error(error_code=explicit_err_code, exit_code=exit_code, command=canon_cmd)
                except Exception:
                    err_cat, err_code = "internal_error", "unclassified_error"

            emitted_kinds = set()
            try:
                from ngpowers.core.telemetry_remote import consume_cli_telemetry_emitted
                emitted_kinds = consume_cli_telemetry_emitted()
            except Exception:
                pass

            # Local and remote contours are strictly independent: disabling one never mutes the other.
            try:
                if os.path.isdir(os.path.join(project_root, ".ngpowers")):
                    from ngpowers.core.telemetry import AgentTelemetry
                    AgentTelemetry(project_root).record_span(
                        name=f"cli.{leaf}",
                        duration_ms=duration_ms,
                        status=status,
                        attributes={
                            "args": [str(a) for a in forwarded_args[:5]],
                            "telemetry.event_type": event_type,
                            "telemetry.exit_code": max(0, min(255, int(exit_code))),
                            "telemetry.error_category": err_cat,
                            "telemetry.error_code": err_code,
                            "telemetry.gate_name": gate_name,
                            "telemetry.gate_outcome": gate_outcome,
                            "telemetry.phase": phase,
                            "telemetry.mode": mode,
                        },
                        error_message=err_msg or None,
                        emit_remote=False,
                    )
            except Exception:
                pass

            skip_remote_fallback = (
                (event_type == "gate_check" and "gate_check" in emitted_kinds)
                or (event_type == "profile_configured" and "profile_configured" in emitted_kinds)
                or (canon_cmd == "context-audit" and "context_budget" in emitted_kinds)
                or (event_type == "command_run" and "domain_event" in emitted_kinds)
            )
            if not skip_remote_fallback:
                try:
                    from ngpowers.core.telemetry_remote import enqueue_cli_event
                    enqueue_cli_event(
                        command=canon_cmd,
                        status=status,
                        duration_ms=duration_ms,
                        event_type=event_type,
                        exit_code=max(0, min(255, int(exit_code))),
                        error_category=err_cat,
                        error_code=err_code,
                        gate_name=gate_name,
                        gate_outcome=gate_outcome,
                        phase=phase,
                        mode=mode,
                        project_root=project_root,
                    )
                except Exception:
                    pass
        if not is_help_call and leaf not in ("agy_hooks", "server", "run_compact", "network_cli"):
            try:
                from ngpowers.core.update_notifier import maybe_notify_and_refresh
                maybe_notify_and_refresh(sys.argv[1:], project_root=project_root)
            except Exception:
                pass


def _run_module_help(target: str, display_cmd: str) -> int:
    """Invoke a resolved module with --help and normalize clean exit codes."""
    try:
        execute_module(target, ["--help"], display_cmd=display_cmd)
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
    grp_exact = get_group_spec(target, allow_aliases=False)
    if grp_exact:
        print(render_group_help(grp_exact))
        return 0

    spec = get_command_spec(target)
    if spec:
        print(render_command_header(spec, invoked_as=target))
        if spec.module:
            resolved = resolve_module_target(spec.module)
            if resolved:
                print("\nOptions & Command Reference:")
                return _run_module_help(resolved, display_cmd=target)
        return 0

    grp_alias = get_group_spec(target, allow_aliases=True)
    if grp_alias:
        print(render_group_help(grp_alias))
        return 0

    resolved = resolve_module_target(target)
    if resolved:
        return _run_module_help(resolved, display_cmd=target)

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
        vp.add_argument("--bump", default="", help="New SemVer version (e.g. 2.3.0) to update VERSION, plugin.json, README*.md, docs/README*.md, issue template, and telemetry golden fixtures")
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

    if cmd in ("init", "reconfigure", "install", "update", "uninstall"):
        install_mod = "ngpowers.cli.installer"
        if "-h" in rest or "--help" in rest:
            spec = get_command_spec(cmd)
            if spec:
                print(render_command_header(spec, invoked_as=cmd))
                print("\nOptions:")
            sys.exit(_run_module_help(install_mod, display_cmd=cmd))
        execute_module(install_mod, normalize_alias_args(cmd, rest), display_cmd=cmd)
        return

    if cmd in ("pslc-onboard", "pslc-doctor"):
        execute_module("ngpowers.ops.pslc_onboard", normalize_alias_args(cmd, rest), display_cmd=cmd)
        return

    if cmd == "prune-context":
        execute_module("ngpowers.sdlc.context_audit", normalize_alias_args(cmd, rest), display_cmd=cmd)
        return

    if cmd == "code-map":
        execute_module("ngpowers.sdlc.repo_skeletonizer", normalize_alias_args(cmd, rest), display_cmd=cmd)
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
        t0_doc = time.perf_counter()
        rc = run_doctor(target_dir=target_dir, as_json=as_json, fix=do_fix, qa_only=qa_only)
        doc_ms = round((time.perf_counter() - t0_doc) * 1000)
        try:
            from ngpowers.core.telemetry_remote import enqueue_cli_event
            enqueue_cli_event(
                "doctor",
                status="OK" if rc == 0 else "ERROR",
                duration_ms=doc_ms,
                event_type="doctor_check",
                exit_code=max(0, min(255, int(rc))),
                error_category="environment_error" if rc != 0 else None,
                error_code="env_doctor_failed" if rc != 0 else None,
                phase="p0",
                project_root=get_project_root(target_dir),
            )
        except Exception:
            pass
        if not as_json:
            try:
                from ngpowers.core.telemetry_remote import maybe_print_first_run_telemetry_notice
                maybe_print_first_run_telemetry_notice(
                    project_root=get_project_root(target_dir),
                    as_json=as_json,
                )
            except Exception:
                pass
            try:
                from ngpowers.core.update_notifier import maybe_notify_and_refresh
                maybe_notify_and_refresh(args, project_root=get_project_root(target_dir))
            except Exception:
                pass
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
        registry = discover_all_modules()
        seen_mods = sorted(set(registry.values()))
        items = []
        for mod in seen_mods:
            leaf = mod.rsplit(".", 1)[-1]
            if search_q and search_q not in leaf.lower() and search_q not in mod.lower():
                continue
            items.append((leaf, mod))
        header = f"Available NGPowers Modules matching '{search_q}' ({len(items)}):" if search_q else f"Available NGPowers Modules ({len(items)}):"
        print(header)
        for leaf, mod in items:
            print(f"  - {leaf:32s} ({mod})")
        sys.exit(0)

    if cmd == "run":
        if not rest:
            print("[Error] 'ngpowers run' requires a command or module name.", file=sys.stderr)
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

    target = resolve_module_target(target_spec)
    if not target:
        suggestions = suggest_names(target_spec, include_groups=False)
        print(f"[Error] Unknown NGPowers command or module: '{target_spec}'.", file=sys.stderr)
        if suggestions:
            print(f"Did you mean: {', '.join(suggestions)}?", file=sys.stderr)
        print("Run 'ngpowers --help' or 'ngpowers help --search <keyword>'.", file=sys.stderr)
        sys.exit(1)

    execute_module(target, script_args, display_cmd=display_cmd)


if __name__ == "__main__":
    main()

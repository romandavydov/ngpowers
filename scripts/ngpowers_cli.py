#!/usr/bin/env python3
"""
ngpowers_cli.py - Unified NGPowers CLI Dispatcher (Editable Install + Script Runner).
Separates FRAMEWORK_ROOT (where NGPowers code & skills reside) from PROJECT_ROOT (current target repository).
Allows executing any NGPowers core or skill script from any target repository without broken paths or hardlinks.
"""

import os
import sys
import json
import runpy
from typing import Dict, Optional

# Ensure core scripts and all skill scripts are in sys.path via realpath
_cli_dir = os.path.dirname(os.path.realpath(__file__))
if _cli_dir not in sys.path:
    sys.path.insert(0, _cli_dir)

from load_config import (
    get_framework_root,
    get_project_root,
    bootstrap_framework_paths,
    load_config,
)

bootstrap_framework_paths()


# Canonical command aliases mapping to script filenames
COMMAND_ALIASES: Dict[str, str] = {
    "state-db": "state_db.py",
    "db": "state_db.py",
    "worktree": "manage_worktree.py",
    "manage-worktree": "manage_worktree.py",
    "worktree-dashboard": "worktree_dashboard.py",
    "config": "load_config.py",
    "load-config": "load_config.py",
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
    "validate-purpose": "validate_purpose.py",
    "validate-prd": "validate_prd.py",
    "validate-plan": "validate_plan.py",
    "validate-coder": "validate_coder.py",
    "validate-delta": "validate_delta_compliance.py",
    "validate-delta-compliance": "validate_delta_compliance.py",
    "validate-verify": "validate_verify.py",
    "validate-api": "validate_api_contract.py",
    "archive-task": "archive_task.py",
    "archive": "archive_task.py",
    "detect-drift": "detect_spec_drift.py",
    "detect-spec-drift": "detect_spec_drift.py",
    "coverage": "enforce_test_coverage.py",
    "enforce-test-coverage": "enforce_test_coverage.py",
    "self-heal": "self_heal_loop.py",
    "code-review": "run_code_review.py",
    "run-code-review": "run_code_review.py",
    "security-scan": "security_owasp_scan.py",
    "security-owasp-scan": "security_owasp_scan.py",
    "reverse-spec": "reverse_spec_gen.py",
    "sync-spec": "sync_service_spec.py",
    "fast-track": "fast_track_change.py",
    "hotfix": "hotfix_gate.py",
    "refactor-impact": "check_refactor_impact.py",
    "e2e-gen": "e2e_generator.py",
    "triage-go": "triage_go.py",
    "triage-frontend": "triage_frontend.py",
    "triage-db": "triage_db.py",
    "triage-security": "triage_security.py",
    "triage-qa": "triage_qa.py",
    "activate-subtask": "activate_subtask.py",
    "activate-task": "activate_subtask.py",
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
    "with-server": "with_server.py",
}


def discover_all_scripts(framework_root: Optional[str] = None) -> Dict[str, str]:
    """
    Returns a dictionary mapping script basename (e.g. 'context_slice.py')
    and normalized stem (e.g. 'context-slice', 'context_slice') to its absolute path
    in the NGPowers framework.
    Priority: skills/*/scripts/*.py first, then scripts/*.py (so canonical implementations win
    unless explicitly requested).
    """
    if not framework_root:
        framework_root = get_framework_root()

    registry: Dict[str, str] = {}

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


def run_doctor(target_dir: Optional[str] = None, as_json: bool = False) -> int:
    """Verifies NGPowers framework linkage, path isolation, and target project state."""
    framework_root = get_framework_root()
    project_root = get_project_root(target_dir)
    is_external = os.path.normcase(framework_root) != os.path.normcase(project_root)

    checks = []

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
    linked_Status = {}
    for folder in (".ngpowers", ".agents", ".cursor", ".claude", ".windsurf", ".kilocode"):
        f_path = os.path.join(project_root, folder)
        if os.path.exists(f_path):
            sub_info = {}
            for sub in ("skills", "workflows", "templates", "rules", "scripts"):
                s_path = os.path.join(f_path, sub)
                if os.path.exists(s_path):
                    sub_info[sub] = "junction/symlink" if _is_junction_or_symlink(s_path) else "directory"
            linked_Status[folder] = sub_info

    checks.append({
        "check": "environment_links",
        "status": "ok" if linked_Status else "warning",
        "environments": linked_Status,
    })

    all_ok = all(c["status"] != "error" for c in checks)
    report = {
        "status": "healthy" if all_ok else "unhealthy",
        "framework_root": framework_root,
        "project_root": project_root,
        "checks": checks,
    }

    if as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print("=" * 65)
        print(" NGPowers Environment Doctor")
        print("=" * 65)
        print(f"  Framework Root : {framework_root}")
        print(f"  Project Root   : {project_root} ({'External Project' if is_external else 'Framework Repo'})")
        print(f"  State DB Path  : {resolved_db} ({'Isolated OK' if db_inside_project else 'LEAK DETECTED!'})")
        print("-" * 65)
        if linked_Status:
            print("  Detected Agent Environments:")
            for env_name, subs in linked_Status.items():
                subs_str = ", ".join(f"{k}:{v}" for k, v in subs.items()) or "base only"
                print(f"    - {env_name:12s} -> {subs_str}")
        else:
            print("  [!] No agent environment folders (.ngpowers / .agents) found in project root.")
        print("=" * 65)
        print(f"  Result: {'HEALTHY' if all_ok else 'ISSUES DETECTED'}")

    return 0 if all_ok else 1


def print_help() -> None:
    framework_root = get_framework_root()
    project_root = get_project_root()
    print("NGPowers Unified CLI (ngpowers / ngp)")
    print(f"  Framework Root : {framework_root}")
    print(f"  Project Root   : {project_root}")
    print("\nUsage:")
    print("  ngpowers <command> [args...]")
    print("  ngpowers run <script_name_or_path> [args...]")
    print("\nEnvironment Commands:")
    print("  install   [--target <dir>] [--agent <ide>]   Install NGPowers into a project (Junctions + Editable CLI)")
    print("  update    [--target <dir>] [--agent <ide>]   Refresh NGPowers directory junctions & hooks")
    print("  uninstall [--target <dir>] [--agent <ide>]   Remove NGPowers junctions & hooks from a project")
    print("  doctor    [--target <dir>] [--json]          Verify path isolation, DB location, and junctions")
    print("  list                                         List all available core and skill scripts")
    print("\nCore SDLC & Tool Commands:")
    for alias, script in sorted(COMMAND_ALIASES.items()):
        print(f"  {alias:26s} -> {script}")


def execute_script(script_path: str, script_args: list) -> None:
    """Executes a resolved NGPowers Python script in the context of the current PROJECT_ROOT and FRAMEWORK_ROOT."""
    framework_root = get_framework_root()
    project_root = get_project_root()
    os.environ["FRAMEWORK_ROOT"] = framework_root
    if "PROJECT_ROOT" not in os.environ:
        os.environ["PROJECT_ROOT"] = project_root

    script_dir = os.path.dirname(os.path.realpath(script_path))
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)

    sys.argv = [script_path] + script_args
    runpy.run_path(script_path, run_name="__main__")


def main() -> None:
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help", "help"):
        print_help()
        sys.exit(0)

    cmd = args[0]
    rest = args[1:]

    # Built-in environment lifecycle commands
    if cmd in ("install", "update", "uninstall"):
        install_script = os.path.join(get_framework_root(), "scripts", "install_agent_env.py")
        forwarded = list(rest)
        if cmd == "update" and "--update" not in forwarded:
            forwarded.insert(0, "--update")
        elif cmd == "uninstall" and "--uninstall" not in forwarded:
            forwarded.insert(0, "--uninstall")
        execute_script(install_script, forwarded)
        return

    if cmd == "doctor":
        as_json = "--json" in rest
        target_dir = None
        for i, arg in enumerate(rest):
            if arg == "--target" and i + 1 < len(rest):
                target_dir = rest[i + 1]
        rc = run_doctor(target_dir=target_dir, as_json=as_json)
        sys.exit(rc)

    if cmd == "list":
        registry = discover_all_scripts()
        seen_paths = sorted(set(registry.values()))
        fw_root = get_framework_root()
        print(f"Available NGPowers Scripts ({len(seen_paths)}):")
        for p in seen_paths:
            rel = os.path.relpath(p, fw_root).replace("\\", "/")
            print(f"  - {os.path.basename(p):32s} ({rel})")
        sys.exit(0)

    if cmd == "run":
        if not rest:
            print("[Error] 'ngpowers run' requires a script name or path.", file=sys.stderr)
            sys.exit(1)
        target_spec = rest[0]
        script_args = rest[1:]
    else:
        target_spec = cmd
        script_args = rest

    script_path = resolve_script_target(target_spec)
    if not script_path:
        print(
            f"[Error] Unknown NGPowers command or script: '{target_spec}'. Run 'ngpowers --help' or 'ngpowers list'.",
            file=sys.stderr,
        )
        sys.exit(1)

    execute_script(script_path, script_args)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
import inspect
import json as _json
import os
import sys
import time
import subprocess
from typing import Any, Dict, Literal, Optional

try:
    from agent_telemetry import get_telemetry
    _telemetry = get_telemetry()
except Exception:
    _telemetry = None

_MCP_AVAILABLE = True
try:
    from mcp.server.fastmcp import FastMCP
except ImportError:
    try:
        from mcp.server.mcpserver import MCPServer as FastMCP
    except ImportError:
        _MCP_AVAILABLE = False

        class FastMCP:  # pragma: no cover - lightweight stub when optional 'mcp' package is not installed
            def __init__(self, name: str):
                self.name = name
                self._registered_tools = {}

            def tool(self):
                def decorator(fn):
                    self._registered_tools[fn.__name__] = fn
                    return fn
                return decorator

            def run(self):
                print("\n[NGPowers MCP] ERROR: The 'mcp' SDK is not installed.", file=sys.stderr)
                print('[NGPowers MCP] To run this server, please install it: pip install "mcp>=1.0.0,<2.0.0"\n', file=sys.stderr)
                sys.exit(1)

# Initialize FastMCP Server
mcp = FastMCP("ngpowers-triage")

# Profile scopes: 'pdlc' gets core + pdlc; 'pslc' gets core + pslc; 'e2e' gets all
TOOL_SCOPES = {
    "ngpowers_triage_go": "pdlc",
    "ngpowers_triage_rust": "pdlc",
    "ngpowers_triage_csharp": "pdlc",
    "ngpowers_triage_frontend": "pdlc",
    "ngpowers_triage_security": "pdlc",
    "ngpowers_triage_qa": "pdlc",
    "ngpowers_manage_worktree": "pdlc",
    "ngpowers_worktree_dashboard": "pdlc",
    "ngpowers_check_worktree_conflicts": "pdlc",
    "ngpowers_spawn_worktree": "pdlc",
    "ngpowers_merge_worktree": "pdlc",
    "ngpowers_reverse_spec": "pdlc",
    "ngpowers_check_refactor_impact": "pdlc",
    "ngpowers_get_phase_context": "pdlc",
    "ngpowers_compact_code": "core",
    "ngpowers_memory_bank": "core",
    "ngpowers_detect_spec_drift": "pdlc",
    "ngpowers_fast_track": "pdlc",
    "ngpowers_validate_api_contract": "pdlc",
    "ngpowers_hotfix": "core",
    "ngpowers_enforce_test_coverage": "pdlc",
    "ngpowers_security_owasp_scan": "pdlc",
    "ngpowers_self_heal_loop": "pdlc",
    "ngpowers_diagnose_system": "core",
    "ngpowers_test_matrix": "pdlc",
    "ngpowers_e2e_gen": "pdlc",
    "ngpowers_sync_delta_spec": "pdlc",
    "ngpowers_code_skeleton": "core",
    "ngpowers_get_unified_context": "core",
    "ngpowers_task_transition": "core",
    "ngpowers_record_adr": "pdlc",
    "ngpowers_verify_red_test": "pdlc",
    "ngpowers_fast_lint": "core",
    "ngpowers_update_scratchpad": "core",
    "ngpowers_get_scratchpad": "core",
    "ngpowers_code_review": "pdlc",
    "ngpowers_impact_analysis": "pdlc",
    "ngpowers_begin_task": "pdlc",
    "ngpowers_checkpoint": "core",
    "ngpowers_telemetry_report": "core",
    "ngpowers_activate_subtask": "pdlc",
    # Wave 2 & 3 scoped tools
    "ngpowers_get_policies": "core",
    "ngpowers_guardian_check": "pdlc",
    "ngpowers_acp_check": "core",
    "ngpowers_flow_status": "core",
    "ngpowers_ops_triage": "pslc",
    "ngpowers_runbook_exec": "pslc",
    "ngpowers_service_orr": "pslc",
    "ngpowers_service_graph": "pslc",
    "ngpowers_service_slo_status": "pslc",
    "ngpowers_change_assess": "pslc",
    "ngpowers_change_verify_deploy": "pslc",
    "ngpowers_incident_lifecycle": "pslc",
    "ngpowers_problem_detect": "pslc",
    "ngpowers_knowledge_query": "pslc",
    "ngpowers_knowledge_stale": "pslc",
    "ngpowers_pslc_publish_readiness": "bridge",
    "ngpowers_pslc_emit_feedback": "bridge",
    "ngpowers_bridge_warnings": "bridge",
    "ngpowers_drill_status": "pslc",
    "ngpowers_pslc_doctor": "pslc",
    "ngpowers_pslc_onboard": "pslc",
    "ngpowers_learn_context": "core",
    # Product Owner / Continuous Discovery & Observability tools
    "ngpowers_observe_signals": "core",
    "ngpowers_backlog_sync_signals": "pdlc",
    "ngpowers_backlog_manage": "pdlc",
    "ngpowers_backlog_promote": "pdlc",
    "ngpowers_outcome_review": "pdlc",
    # CISO v3.0 Adversarial Security Audit tools
    "ngpowers_security_surface_map": "pdlc",
    "ngpowers_validate_security_audit": "pdlc",
    # Event-Driven Automation addon (`ngpowers-events`)
    "ngpowers_events_inbox": "events",
    "ngpowers_events_proposals": "events",
    "ngpowers_events_decide_proposal": "events",
    "ngpowers_events_pick_for_ide": "events",
    "ngpowers_events_doctor": "events",
    "ngpowers_events_status": "events",
}

script_dir = os.path.dirname(os.path.realpath(__file__))
if script_dir not in sys.path:
    sys.path.insert(0, script_dir)

from load_config import get_project_root, bootstrap_framework_paths
ngpowers_root = bootstrap_framework_paths()

def resolve_script_path(rel_path):
    normalized = os.path.normpath(rel_path)
    filename = os.path.basename(normalized)
    parts = normalized.split(os.sep)

    # Strip leading .ngpowers or .agents if present for fallback lookup
    if parts and parts[0] in (".ngpowers", ".agents"):
        stripped_rel = os.path.join(*parts[1:])
    else:
        stripped_rel = normalized

    candidates = [
        os.path.abspath(os.path.join(ngpowers_root, normalized)),
        os.path.abspath(os.path.join(ngpowers_root, stripped_rel)),
        os.path.abspath(os.path.join(os.getcwd(), normalized)),
        os.path.abspath(os.path.join(os.getcwd(), ".ngpowers", stripped_rel)),
        os.path.abspath(os.path.join(os.getcwd(), ".agents", stripped_rel)),
    ]

    # Search in skills/*/scripts/<filename>
    skills_dir = os.path.join(ngpowers_root, "skills")
    if os.path.isdir(skills_dir):
        for sk in os.listdir(skills_dir):
            sk_script = os.path.join(skills_dir, sk, "scripts", filename)
            candidates.append(sk_script)

    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate

    return candidates[0]

def resolve_execution_cwd(task_id: str = "", branch: str = "") -> str:
    """Resolves the working directory for tool execution, routing to an isolated worktree if active."""
    root = get_project_root()
    if branch:
        wt_dir = os.path.join(root, ".ngpowers", "workspaces", branch)
        if os.path.isdir(wt_dir):
            return wt_dir
    if task_id:
        try:
            from state_db import StateDB, resolve_db_path
            db_p = resolve_db_path(project_root=root)
            if os.path.isfile(db_p):
                db = StateDB(db_p)
                row = db.run_query(
                    "SELECT branch_name FROM tasks WHERE task_id = ?;",
                    (task_id,),
                    fetch_all=False
                )
                if row and row[0]:
                    wt_dir = os.path.join(root, ".ngpowers", "workspaces", row[0])
                    if os.path.isdir(wt_dir):
                        return wt_dir
        except Exception:
            pass
    return root

def _check_kill_switch_guard(root):
    """Return block message if ACP Kill-Switch is active for the project root."""
    try:
        from acp_gate import is_kill_switch_active
        ks = is_kill_switch_active(project_root=root)
        if ks:
            return f"ACP BLOCKED (Kill-Switch active for scope '{ks['scope']}'): {ks['reason']}"
    except Exception:
        pass
    return None


def _sanitize_mcp_inputs(root, *values):
    """Apply GuardrailsMiddleware.sanitize_input to direct Python MCP string inputs."""
    try:
        from execution_backend import GuardrailsMiddleware
        guardrails = GuardrailsMiddleware(project_root=root)
    except Exception:
        return tuple(values)
    return tuple(guardrails.sanitize_input(v) if isinstance(v, str) and v else v for v in values)


def _is_mutating_script_call(script_path, args):
    """Classify whether a script invocation mutates workspace files, git state, or DB."""
    name = os.path.basename(script_path)
    arg_list = [str(a) for a in (args or [])]
    first = arg_list[0] if arg_list else ""
    if name == "manage_worktree.py":
        return first not in ("list", "dashboard", "overlaps")
    if name in (
        "fast_track_change.py",
        "hotfix_gate.py",
        "runbook_engine.py",
        "archive_task.py",
        "activate_subtask.py",
        "e2e_generator.py",
        "reverse_spec_gen.py",
    ):
        return True
    if name == "pslc_bridge.py":
        return first in ("publish-readiness", "emit-feedback", "ingest")
    if name == "service_lifecycle.py":
        return first in ("init", "sync", "orr", "transition", "deprecate", "decommission")
    if name == "change_risk.py":
        return first in ("assess", "verify-deploy")
    if name == "incident_manager.py":
        return first in ("open", "triage", "mitigate", "postmortem", "close", "detect", "problem-detect", "problem-update", "resolve")
    if name == "knowledge_mesh.py":
        return first in ("add", "review", "sync")
    if name == "pslc_onboard.py":
        return (first == "onboard" and "--apply" in arg_list) or (first == "seed-knowledge" and "--dry-run" not in arg_list)
    if name == "task_lifecycle.py":
        return first in ("init", "transition", "record-adr", "archive-adrs")
    if name == "sync_delta_spec.py":
        return "--dry-run" not in arg_list
    if name == "scratchpad_manager.py":
        return any(flag in arg_list for flag in ("--objective", "--add-fact", "--add-hypo", "--next-action", "--compact"))
    if name == "memory_bank.py":
        return first in ("init", "update")
    if name == "diagnose_sdlc.py":
        return "--fix-all" in arg_list or "--fix-task" in arg_list
    if name == "observability_connectors.py":
        return "--persist" in arg_list
    if name == "backlog_engine.py":
        if first == "setup":
            return "--detect-only" not in arg_list
        return first in ("ingest-signals", "opp-add", "add", "prioritize", "approve", "promote", "prune", "outcome-review", "export-md")
    if name == "handoff_dispatcher.py":
        return first in ("prepare", "complete")
    if name == "flow_engine.py":
        return first in ("start", "advance", "rework", "takeover", "resume")
    if name == "validate_security_audit.py":
        return True
    return False


def run_script(script_path, args=[], task_id="", branch=""):
    full_path = resolve_script_path(script_path)
    if not os.path.exists(full_path):
        return f"Error: Script not found at {script_path} (resolved: {full_path})"

    # Auto-extract --task from args if task_id not explicitly passed
    if not task_id and "--task" in args:
        idx = args.index("--task")
        if idx + 1 < len(args):
            task_id = str(args[idx + 1])

    root = get_project_root()
    if _is_mutating_script_call(script_path, args):
        blocked = _check_kill_switch_guard(root)
        if blocked:
            return blocked

    guardrails = None
    try:
        from execution_backend import GuardrailsMiddleware
        guardrails = GuardrailsMiddleware(project_root=root)
    except Exception:
        guardrails = None

    exec_cwd = root if "manage_worktree.py" in script_path else resolve_execution_cwd(task_id=task_id, branch=branch)

    start_time = time.time()
    cmd = [sys.executable, full_path] + [guardrails.sanitize_input(str(a)) if guardrails else str(a) for a in args]
    child_env = os.environ.copy()
    child_env["FRAMEWORK_ROOT"] = ngpowers_root
    child_env.setdefault("PROJECT_ROOT", root)
    res = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=exec_cwd,
        env=child_env,
    )
    duration_ms = round((time.time() - start_time) * 1000)

    status = "OK" if res.returncode == 0 else "ERROR"
    if _telemetry:
        try:
            _telemetry.record_span(
                name=f"mcp.{os.path.basename(script_path)}",
                duration_ms=duration_ms,
                status=status,
                task_id=task_id or None,
                attributes={
                    "script_path": script_path,
                    "cwd": exec_cwd,
                    "exit_code": res.returncode,
                    "args": [str(a) for a in args[:5]]
                },
                error_message=res.stderr[:200] if res.returncode != 0 else None
            )
        except Exception:
            pass

    if res.returncode != 0:
        out_txt = f"Execution Error:\nStdout: {res.stdout}\nStderr: {res.stderr}"
    else:
        out_txt = res.stdout
    return guardrails.redact_text(out_txt) if guardrails else out_txt

@mcp.tool()
def ngpowers_triage_go(command: str, package: str = "./...") -> str:
    """
    Triage Go compilation, linting, or tests.
    :param command: Either 'build', 'lint', or 'test'.
    :param package: Go package target.
    """
    return run_script("skills/ngpowers-go/scripts/triage_go.py", [command, package])

@mcp.tool()
def ngpowers_triage_rust(command: str = "check", package: str = "") -> str:
    """
    Triage Rust/Cargo type-checking, compilation, clippy linting, or tests.
    :param command: Either 'check', 'build', 'lint', or 'test'.
    :param package: Optional Cargo crate name (-p <package>).
    """
    extra = ["-p", package] if package else []
    return run_script("skills/ngpowers-rust/scripts/triage_rust.py", [command] + extra)

@mcp.tool()
def ngpowers_triage_csharp(command: str = "check", target: str = "") -> str:
    """
    Triage C# / .NET / Roslyn compilation, analyzer linting, or tests.
    :param command: Either 'check', 'build', 'lint', or 'test'.
    :param target: Optional path to .csproj, .sln, or project directory.
    """
    extra = [target] if target else []
    return run_script("skills/ngpowers-csharp/scripts/triage_csharp.py", [command] + extra)

@mcp.tool()
def ngpowers_triage_frontend(command: str) -> str:
    """
    Triage Next.js/React frontend compilation or linting.
    :param command: Either 'build' or 'lint'.
    """
    return run_script("skills/ngpowers-frontend/scripts/triage_frontend.py", [command])

@mcp.tool()
def ngpowers_triage_security(command: str) -> str:
    """
    Triage security audits (gosec, govulncheck, cargo-audit, cargo-deny, dotnet-vuln, npm-audit, trivy, bandit, pip-audit, checkov, hadolint, owasp-scan).
    :param command: Either 'gosec', 'govulncheck', 'cargo-audit', 'cargo-deny', 'dotnet-vuln', 'npm-audit', 'trivy', 'bandit', 'pip-audit', 'checkov', 'hadolint', or 'owasp-scan'.
    """
    return run_script("skills/ngpowers-go-security-scanner/scripts/triage_security.py", [command])

@mcp.tool()
def ngpowers_triage_qa(command: str) -> str:
    """
    Triage QA test runner (playwright, go-test).
    :param command: Either 'playwright' or 'go-test'.
    """
    return run_script("skills/ngpowers-webapp-testing/scripts/triage_qa.py", [command])

@mcp.tool()
def ngpowers_manage_worktree(command: str, branch: str = "") -> str:
    """
    Manage isolated workspaces using Git Worktree.
    :param command: Either 'add', 'remove', 'list', 'prune', 'spawn', 'dashboard', or 'overlaps'.
    :param branch: Branch name for workspace.
    """
    args = [command]
    if branch:
        args.append(branch)
    return run_script("scripts/manage_worktree.py", args)

@mcp.tool()
def ngpowers_worktree_dashboard(as_json: bool = False) -> str:
    """
    Render visual status matrix of all active NGPowers Git Worktrees and SDLC phases.
    :param as_json: Set to true for JSON output format.
    """
    args = ["dashboard"]
    if as_json:
        args.append("--json")
    return run_script("scripts/manage_worktree.py", args)

@mcp.tool()
def ngpowers_check_worktree_conflicts(as_json: bool = False) -> str:
    """
    Check for overlapping file modifications across active parallel Git Worktrees.
    :param as_json: Set to true for JSON output format.
    """
    args = ["overlaps"]
    if as_json:
        args.append("--json")
    return run_script("scripts/manage_worktree.py", args)

@mcp.tool()
def ngpowers_spawn_worktree(branch: str, task_id: str = "", title: str = "", service: str = "", sparse: bool = False) -> str:
    """
    Programmatically spawn an isolated Git Worktree workspace and initialize SDLC task state.
    Supports sparse checkout for microservices in monorepos.
    :param branch: Target branch name to create.
    :param task_id: Optional task ID (e.g., TASK-105).
    :param title: Optional task title.
    :param service: Optional target service name to scope sparse-checkout.
    :param sparse: Set to true to enable git sparse-checkout.
    """
    args = ["spawn", branch]
    if task_id:
        args.extend(["--task-id", task_id])
    if title:
        args.extend(["--title", title])
    if service:
        args.extend(["--service", service])
    if sparse:
        args.append("--sparse")
    return run_script("scripts/manage_worktree.py", args)

@mcp.tool()
def ngpowers_merge_worktree(branch: str, force: bool = False) -> str:
    """
    Full lifecycle merge: Validate Phase 4 -> Git Merge into target branch -> Archive Task -> Teardown Worktree.
    :param branch: Branch name to merge.
    :param force: Set to true to bypass verification quality gate.
    """
    args = ["merge", branch]
    if force:
        args.append("--force")
    return run_script("scripts/manage_worktree.py", args)

@mcp.tool()
def ngpowers_reverse_spec(target_dir: str = ".", spec_type: str = "service") -> str:
    """
    Reverse engineer brownfield codebase and generate baseline service_spec.md or frontend_spec.md.
    :param target_dir: Directory path to scan (default '.').
    :param spec_type: Either 'service' or 'frontend'.
    """
    return run_script("scripts/reverse_spec_gen.py", ["--dir", target_dir, "--type", spec_type, "--json"])

@mcp.tool()
def ngpowers_check_refactor_impact(symbol: str) -> str:
    """
    Analyze blast radius and occurrences of a symbol/struct/function across codebase before refactoring.
    :param symbol: Symbol name to analyze.
    """
    return run_script("scripts/check_refactor_impact.py", ["--symbol", symbol, "--json"])

@mcp.tool()
def ngpowers_get_phase_context(task_id: str, phase: int, service: str = "") -> str:
    """
    Get wave-based minimal context payload tailored for a specific SDLC phase (0..4) for token efficiency.
    Supports component/service scoping.
    :param task_id: Task ID.
    :param phase: Phase number (0 through 4).
    :param service: Optional target component or service name.
    """
    args = ["--task", task_id, "--phase", str(phase), "--json"]
    if service:
        args.extend(["--service", service])
    return run_script("skills/ngpowers-coder/scripts/context_slice.py", args)

@mcp.tool()
def ngpowers_compact_code(file_path: str) -> str:
    """
    AST code summarizer: strips internal function bodies, retaining exported structs, interfaces, and signatures.
    :param file_path: Source code file path.
    """
    return run_script("scripts/repo_skeletonizer.py", ["--json", file_path])

@mcp.tool()
def ngpowers_memory_bank(action: str = "read", target: str = "activeContext", task_id: str = "", focus: str = "", files: str = "", phase: int = 0) -> str:
    """
    Persistent Memory Bank subsystem: resume subagent context instantly with ~150 tokens instead of reading chat history.
    :param action: Either 'read', 'update', or 'init'.
    :param target: Memory file: 'activeContext', 'progress', or 'systemPatterns'.
    :param task_id: Required for 'update' action.
    :param focus: Required for 'update' action.
    :param files: Target files string for 'update'.
    :param phase: Current SDLC phase number.
    """
    if action == "init":
        return run_script("scripts/memory_bank.py", ["init"])
    elif action == "update":
        args = ["update", "--task", task_id, "--focus", focus, "--phase", str(phase), "--json"]
        if files:
            args.extend(["--files", files])
        return run_script("scripts/memory_bank.py", args)
    else:
        return run_script("scripts/memory_bank.py", ["read", target, "--json"])

@mcp.tool()
def ngpowers_detect_spec_drift(service: str = "") -> str:
    """
    Architectural Spec Drift Detector (GRACE / MoAI-ADK standard): detects code modifications outpacing service_spec.md updates.
    :param service: Optional component/service name or path to scope drift detection.
    """
    args = ["--json"]
    if service:
        args.extend(["--service", service])
    return run_script("scripts/detect_spec_drift.py", args)

@mcp.tool()
def ngpowers_fast_track(
    desc: str,
    file: str = "",
    task_id: str = "",
    action: str = "start",
    branch: str = "",
    repo_dir: str = "",
) -> str:
    """
    Fast Track Micro-Change Protocol (two-phase): 'start' spawns worktree; 'close' verifies diff/syntax and merges.
    :param desc: Short description of micro-change.
    :param file: Optional target file path.
    :param task_id: Optional task ID.
    :param action: Phase ('start' or 'close').
    :param branch: Existing branch name (for 'close').
    :param repo_dir: Optional target Git repository directory (for polyrepo workspaces).
    """
    args = ["--action", action, "--desc", desc, "--json"]
    if file:
        args.extend(["--file", file])
    if task_id:
        args.extend(["--task", task_id])
    if branch:
        args.extend(["--branch", branch])
    if repo_dir:
        args.extend(["--repo-dir", repo_dir])
    return run_script("scripts/fast_track_change.py", args)

@mcp.tool()
def ngpowers_validate_api_contract() -> str:
    """
    OpenAPI & Protobuf Contract Validator (Add REST API Endpoint 5⭐ Standard): checks Swagger/Proto contracts against code routes.
    """
    return run_script("scripts/validate_api_contract.py", ["--json"])

@mcp.tool()
def ngpowers_hotfix(
    desc: str,
    root_cause: str = "",
    resolution: str = "",
    task_id: str = "",
    action: str = "start",
    branch: str = "",
) -> str:
    """
    Config-Driven Emergency Bugfix Protocol & Auto-Postmortem (two-phase 'start'/'close').
    :param desc: Description of emergency bugfix.
    :param root_cause: Root cause explanation.
    :param resolution: Resolution description.
    :param task_id: Optional task ID.
    :param action: Phase ('start' or 'close').
    :param branch: Existing branch name (for 'close').
    """
    args = ["--action", action, "--desc", desc, "--json"]
    if root_cause:
        args.extend(["--root-cause", root_cause])
    if resolution:
        args.extend(["--resolution", resolution])
    if task_id:
        args.extend(["--task", task_id])
    if branch:
        args.extend(["--branch", branch])
    return run_script("scripts/hotfix_gate.py", args)

@mcp.tool()
def ngpowers_enforce_test_coverage() -> str:
    """
    TDD & Code Coverage Enforcement Gate: measures unit test coverage and flags untested code files.
    """
    return run_script("skills/ngpowers-verify/scripts/enforce_test_coverage.py", ["--json"])

@mcp.tool()
def ngpowers_security_owasp_scan(
    task_id: str = "",
    include_tests: bool = False,
    target_dir: str = "",
    service: str = "",
    diff_only: bool = True,
    files: list[str] = [],
) -> str:
    """
    CISO 2026 OWASP Security & Secret Leak Scanner: scans for AI/Cloud secrets, NHI tokens, SQLi/LDAPi, XSS, SSRF, supply chain & Agentic/MCP risks.
    Supports component/directory scoping and diff-only scanning so polyrepo tasks only scan relevant changed files.
    :param task_id: Optional active task ID to scope diff scanning and record CRITICAL/HIGH vulnerabilities in state.db.
    :param include_tests: If true, includes test files in the scan.
    :param target_dir: Optional subdirectory path to scope the scan.
    :param service: Optional component/service name from .ngpowers/config.yml to scope the scan.
    :param diff_only: If true (default), scans only git-changed files in the target branch/component when inside Git.
    :param files: Optional explicit list of file paths to scan.
    """
    args = ["--json"]
    if task_id:
        args.extend(["--task", task_id])
    if include_tests:
        args.append("--include-tests")
    if target_dir:
        args.extend(["--target-dir", target_dir])
    if service:
        args.extend(["--service", service])
    if files:
        args.extend(["--files", *files])
    elif diff_only:
        args.append("--diff-only")
    else:
        args.append("--no-diff-only")
    return run_script("skills/ngpowers-security-ciso/scripts/security_owasp_scan.py", args, task_id=task_id)

@mcp.tool()
def ngpowers_self_heal_loop(target: str = ".", scenario: str = "", framework: str = "", timeout: int = 30, max_lines: int = 30) -> str:
    """
    Compact Self-Healing Diagnostic Runner: runs test suite, strips ANSI/third-party noise,
    and returns concise (<30 lines default) actionable diagnostic for AI agent self-repair.
    :param target: Test file or directory path.
    :param scenario: Optional scenario ID filter (e.g. SCN-AUTH-001).
    :param framework: Optional framework: 'playwright', 'pytest', 'gotest'.
    :param timeout: Maximum execution timeout in seconds.
    :param max_lines: Maximum diagnostic lines to return.
    """
    args = ["--json", "--timeout", str(timeout), "--max-lines", str(max_lines)]
    if scenario:
        args.extend(["--scenario", scenario])
    if framework:
        args.extend(["--framework", framework])
    args.append(target)
    return run_script("scripts/self_heal_runner.py", args)

@mcp.tool()
def ngpowers_diagnose_system(task_id: str = "", fix: bool = False) -> str:
    """
    SDLC Diagnostic & Troubleshooting Engine: inspects Git worktrees, state.db, and artifact folders to find, classify, and fix anomalies.
    :param task_id: Optional task ID to inspect or fix specifically.
    :param fix: If true, automatically fixes safe orphaned DB records and worktrees.
    """
    args = ["--json"]
    if task_id:
        args.extend(["--task", task_id])
    if fix:
        if task_id:
            args.extend(["--fix-task", task_id])
        else:
            args.append("--fix-all")
    return run_script("scripts/diagnose_sdlc.py", args)

@mcp.tool()
def ngpowers_test_matrix(specs_dir: str = "", tests_dir: str = "", output: str = "", strict: bool = False) -> str:
    """
    Traceability Matrix & Spec Drift Verification Gate.
    Parses Delta SDD Given/When/Then scenarios, scans polyglot test suites (Playwright, PyTest, Go),
    and validates test coverage, drift, and orphan tests.
    :param specs_dir: Optional custom directory or file for specs.
    :param tests_dir: Optional custom directory or file for tests.
    :param output: Optional output path to write Markdown matrix (e.g. TRACEABILITY_MATRIX.md).
    :param strict: If true, fails when uncovered scenarios or drift warnings exist.
    """
    args = ["--json"]
    if specs_dir:
        args.extend(["--specs-dir", specs_dir])
    if tests_dir:
        args.extend(["--tests-dir", tests_dir])
    if output:
        args.extend(["--output", output])
    if strict:
        args.append("--strict")
    return run_script("scripts/traceability_engine.py", args)

@mcp.tool()
def ngpowers_e2e_gen(spec: str, output: str = "", scenario: str = "", force: bool = False) -> str:
    """
    Automated Playwright E2E & Integration Test Stub Generator.
    Reads Given/When/Then scenarios from Delta SDD specifications and generates robust,
    type-safe Playwright test suites adhering to ngpowers-playwright-e2e standards.
    :param spec: Path to Delta SDD specification file (.md).
    :param output: Optional custom target test file path (*.spec.ts).
    :param scenario: Optional specific scenario ID to generate (e.g. SCN-AUTH-001).
    :param force: Overwrite existing test file instead of non-destructive append.
    """
    args = ["--spec", spec, "--json"]
    if output:
        args.extend(["--output", output])
    if scenario:
        args.extend(["--scenario", scenario])
    if force:
        args.append("--force")
    return run_script("skills/ngpowers-playwright-e2e/scripts/e2e_generator.py", args)

@mcp.tool()
def ngpowers_sync_delta_spec(delta: str, baseline: str = "", dry_run: bool = False) -> str:
    """
    Automated Delta SDD to Living Baseline Spec Consolidator.
    Applies incremental scenario directives ([ADDED], [MODIFIED], [REMOVED], [DEPRECATED])
    from a delta spec into the baseline specification (service_spec.md / *.spec.md).
    [REMOVED] deletes obsolete scenarios in-place without keeping an in-spec changelog.
    :param delta: Path to Delta SDD specification file.
    :param baseline: Optional path to baseline specification file.
    :param dry_run: If true, performs merge in memory without writing to disk.
    """
    args = ["--delta", delta, "--json"]
    if baseline:
        args.extend(["--baseline", baseline])
    if dry_run:
        args.append("--dry-run")
    return run_script("scripts/sync_delta_spec.py", args)

@mcp.tool()
def ngpowers_code_skeleton(paths: list[str] = [], service: str = "", max_lines: int = 800) -> str:
    """
    AST Repomap & Symbol Skeletonizer.
    Extracts high-level signatures, interfaces, types, and DTOs from Go, TypeScript,
    and Python files without implementation bodies. Drastically reduces token usage and prevents hallucinations.
    :param paths: List of files or directories to skeletonize.
    :param service: Optional target component or service name to automatically scope AST skeletonization.
    :param max_lines: Maximum total line budget (default: 800).
    """
    args = ["--json", "--max-lines", str(max_lines)]
    if service:
        args.extend(["--service", service])
    if paths:
        args.extend(paths)
    return run_script("scripts/repo_skeletonizer.py", args)

@mcp.tool()
def ngpowers_get_unified_context(task_id: str) -> str:
    """
    Unified Memory Engine SSOT Context Snapshot (<250 tokens).
    Delivers a consolidated single-shot context snapshot combining active task status,
    current SDLC phase, objective, verified facts, active hypotheses, and next concrete action.
    :param task_id: Active task ID (e.g. TASK-101).
    """
    import json
    try:
        from state_db import StateDB, resolve_db_path
        root = get_project_root()
        (task_id,) = _sanitize_mcp_inputs(root, task_id)
        db_p = resolve_db_path(project_root=root)
        db = StateDB(db_p)
        res = db.get_unified_context_summary(task_id)
        return json.dumps(res, indent=2, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"status": "error", "message": str(e)})

@mcp.tool()
def ngpowers_task_transition(task_id: str, state: str, actor: str = "agent", note: str = "") -> str:
    """
    Deterministic Task Lifecycle FSM State Transition.
    Enforces transitions across: DISCOVERY -> SPEC_DRAFTED -> DEV_TESTING -> GATE_PASSED -> CONSOLIDATED.
    :param task_id: Active task ID (e.g. TASK-101).
    :param state: Target state.
    :param actor: Actor initiating transition.
    :param note: Context or reason for transition.
    """
    args = ["transition", task_id, state, "--actor", actor]
    if note:
        args.extend(["--note", note])
    return run_script("scripts/task_lifecycle.py", args)

@mcp.tool()
def ngpowers_record_adr(task_id: str, title: str, context: str, decision: str, consequences: str, service: str = "", capability: str = "") -> str:
    """
    Record an Architecture Decision Record (Micro-ADR) on the fly.
    Appends to docs/active/<task_id>/decisions.md and archives into docs/adr/ upon merge.
    :param task_id: Active task ID.
    :param title: Decision title.
    :param context: Problem context and technical requirements.
    :param decision: Chosen architecture decision.
    :param consequences: Pros, cons, and trade-offs.
    :param service: Target service name.
    :param capability: Target capability name.
    """
    args = [
        "record-adr", task_id,
        "--title", title,
        "--context", context,
        "--decision", decision,
        "--consequences", consequences,
    ]
    if service:
        args.extend(["--service", service])
    if capability:
        args.extend(["--capability", capability])
    return run_script("scripts/task_lifecycle.py", args)

@mcp.tool()
def ngpowers_verify_red_test(target: str, scenario: str = "", task_id: str = "", framework: str = "", timeout: int = 30) -> str:
    """
    Red-Green TDD Verification Gate: asserts that a test fails on an assertion prior to code implementation.
    Guarantees the test reproduces the missing requirement and catches tautological tests.
    :param target: Test file or directory path.
    :param scenario: Optional scenario ID filter (e.g. SCN-AUTH-001).
    :param task_id: Optional active task ID to log red phase verification in state.db.
    :param framework: Optional framework: 'playwright', 'pytest', 'gotest'.
    :param timeout: Maximum execution timeout in seconds.
    """
    args = ["--json", "--assert-red", "--timeout", str(timeout)]
    if scenario:
        args.extend(["--scenario", scenario])
    if task_id:
        args.extend(["--task", task_id])
    if framework:
        args.extend(["--framework", framework])
    args.append(target)
    return run_script("scripts/self_heal_runner.py", args)

@mcp.tool()
def ngpowers_fast_lint(file_path: str) -> str:
    """
    Zero-Token-Waste Fast-Lint on Edit.
    Validates syntax, types, and delimiters on a modified file (Go, TS, JS, Python, JSON) in <500ms,
    preventing wasteful test runs caused by simple syntax mistakes.
    :param file_path: Path to the modified source file.
    """
    return run_script("scripts/fast_lint.py", ["--json", file_path])

@mcp.tool()
def ngpowers_update_scratchpad(task_id: str, objective: str = "", add_fact: str = "", add_hypo: str = "", next_action: str = "", compact: bool = False) -> str:
    """
    Episodic Scratchpad Manager: updates living task memory in docs/active/<task_id>/scratchpad.md.
    Maintains compact (<300 tokens) operational memory preventing 'Lost in the Middle' hallucinations.
    :param task_id: Active task ID.
    :param objective: Optional updated current objective.
    :param add_fact: Optional verified fact or green test to append.
    :param add_hypo: Optional working hypothesis or discarded path.
    :param next_action: Optional next concrete action.
    :param compact: If true, summarizes older facts and prunes older hypotheses.
    """
    args = ["--json", "--task", task_id]
    if objective:
        args.extend(["--objective", objective])
    if add_fact:
        args.extend(["--add-fact", add_fact])
    if add_hypo:
        args.extend(["--add-hypo", add_hypo])
    if next_action:
        args.extend(["--next-action", next_action])
    if compact:
        args.append("--compact")
    return run_script("scripts/scratchpad_manager.py", args)

@mcp.tool()
def ngpowers_get_scratchpad(task_id: str) -> str:
    """
    Retrieve the current episodic scratchpad for an active task.
    :param task_id: Active task ID.
    """
    return run_script("scripts/scratchpad_manager.py", ["--json", "--task", task_id])

@mcp.tool()
def ngpowers_code_review(diff_target: str = "HEAD", task_id: str = "", staged: bool = False, strict: bool = False) -> str:
    """
    Canonical Adversarial 'Devil's Advocate' Code Review & SAST Gate.
    Scans git diff for security vulnerabilities, suppressed errors, missing timeouts, and concurrency leaks.
    :param diff_target: Git diff target (default: 'HEAD', e.g. 'main...HEAD').
    :param task_id: Optional task ID to log findings into state.db.
    :param staged: If true, reviews staged changes (--cached).
    :param strict: If true, fails on medium severity warnings.
    """
    args = ["--json", "--diff-target", diff_target]
    if staged:
        args.append("--staged")
    if task_id:
        args.extend(["--task", task_id])
    if strict:
        args.append("--strict")
    return run_script("scripts/run_code_review.py", args)

@mcp.tool()
def ngpowers_impact_analysis(diff_target: str = "HEAD", staged: bool = False) -> str:
    """
    Monorepo Blast Radius & Impact Analysis.
    Identifies affected downstream services and capability specs across shared modules, computing targeted test plans and risk levels.
    :param diff_target: Git diff target (default: 'HEAD').
    :param staged: If true, analyzes staged changes.
    """
    args = ["--json", "--diff-target", diff_target]
    if staged:
        args.append("--staged")
    return run_script("scripts/impact_analyzer.py", args)

@mcp.tool()
def ngpowers_begin_task(task_id: str, title: str = "", service: str = "", max_skeleton_lines: int = 400) -> str:
    """
    Composite Macro Tool: Initializes or resumes an SDLC task in a single round-trip.
    Combines TaskLifecycleFSM initialization/status, Unified Context Snapshot (<250 tokens),
    and optional Service AST Skeletonization.
    :param task_id: Task ID (e.g. TASK-101).
    :param title: Optional task title.
    :param service: Optional service/component name to include AST skeleton.
    :param max_skeleton_lines: Line budget for service skeleton (default: 400).
    """
    import json
    root = get_project_root()
    blocked = _check_kill_switch_guard(root)
    if blocked:
        return blocked
    task_id, title, service = _sanitize_mcp_inputs(root, task_id, title, service)
    payload = {"status": "ok", "task_id": task_id}

    try:
        from task_lifecycle import TaskLifecycleFSM
        fsm = TaskLifecycleFSM(project_root=root)
        payload["lifecycle"] = fsm.init_task(task_id, title=title, preserve_existing=True)
    except Exception as e:
        payload["lifecycle_error"] = str(e)

    try:
        from state_db import StateDB, resolve_db_path
        db = StateDB(resolve_db_path(project_root=root))
        payload["unified_context"] = db.get_unified_context_summary(task_id)
    except Exception as e:
        payload["unified_context_error"] = str(e)

    if service:
        try:
            from repo_skeletonizer import RepoSkeletonizer
            from load_config import get_component_scope
            skel_engine = RepoSkeletonizer(project_root=resolve_execution_cwd(task_id=task_id))
            scope_paths = get_component_scope(service, root) or [service]
            skel_res = skel_engine.skeletonize_paths(scope_paths, max_total_lines=max_skeleton_lines)
            payload["service_skeleton"] = {
                "files_count": skel_res.get("files_count", 0),
                "total_lines": skel_res.get("total_lines", 0),
                "tokens_saved": skel_res.get("tokens_saved", 0),
                "markdown": skel_res.get("markdown", "")
            }
        except Exception as e:
            payload["service_skeleton_error"] = str(e)

    return json.dumps(payload, indent=2, ensure_ascii=False)

@mcp.tool()
def ngpowers_checkpoint(
    task_id: str,
    file_path: str = "",
    objective: str = "",
    add_fact: str = "",
    add_hypo: str = "",
    next_action: str = "",
    target_state: str = ""
) -> str:
    """
    Composite Macro Tool: Performs an atomic development checkpoint in a single round-trip.
    Combines Fast-Lint on edited file, Episodic Scratchpad update, and optional FSM state transition.
    :param task_id: Active task ID.
    :param file_path: Optional modified file path to run Fast-Lint on.
    :param objective: Optional updated scratchpad objective.
    :param add_fact: Optional verified fact to record in scratchpad.
    :param add_hypo: Optional working hypothesis to record in scratchpad.
    :param next_action: Optional next action to record in scratchpad.
    :param target_state: Optional FSM state to transition into (e.g. SPEC_DRAFTED, DEV_TESTING, GATE_PASSED).
    """
    import json
    root = get_project_root()
    blocked = _check_kill_switch_guard(root)
    if blocked:
        return blocked
    task_id, file_path, objective, add_fact, add_hypo, next_action, target_state = _sanitize_mcp_inputs(
        root, task_id, file_path, objective, add_fact, add_hypo, next_action, target_state
    )
    exec_cwd = resolve_execution_cwd(task_id=task_id)
    result = {"status": "ok", "task_id": task_id}

    if file_path:
        try:
            from fast_lint import FastLinter
            linter = FastLinter(project_root=exec_cwd)
            target_f = file_path if os.path.isabs(file_path) else os.path.join(exec_cwd, file_path)
            lint_res = linter.lint_file(target_f)
            result["fast_lint"] = lint_res
            if lint_res.get("status") not in ("ok", "passed"):
                result["status"] = "lint_failed"
        except Exception as e:
            result["fast_lint_error"] = str(e)

    if any([objective, add_fact, add_hypo, next_action]):
        try:
            from scratchpad_manager import ScratchpadManager
            mgr = ScratchpadManager(project_root=root)
            result["scratchpad"] = mgr.update_scratchpad(
                task_id=task_id,
                objective=objective or None,
                add_verified_fact=add_fact or None,
                add_hypothesis=add_hypo or None,
                next_action=next_action or None
            )
        except Exception as e:
            result["scratchpad_error"] = str(e)

    if target_state:
        try:
            from task_lifecycle import TaskLifecycleFSM
            fsm = TaskLifecycleFSM(project_root=root)
            result["lifecycle"] = fsm.transition(task_id, target_state, actor="agent", note="Checkpoint transition")
        except Exception as e:
            result["lifecycle_error"] = str(e)

    return json.dumps(result, indent=2, ensure_ascii=False)

@mcp.tool()
def ngpowers_telemetry_report(task_id: str = "", limit: int = 500) -> str:
    """
    Agent Telemetry & Token Efficiency Analytics Report.
    Returns aggregated tool latencies, error rates, and estimated context tokens saved.
    :param task_id: Optional task ID filter.
    :param limit: Maximum recent spans to aggregate (default: 500).
    """
    args = ["--summary", "--json", "--limit", str(limit)]
    if task_id:
        args.extend(["--task", task_id])
    return run_script("scripts/agent_telemetry.py", args, task_id=task_id)

@mcp.tool()
def ngpowers_activate_subtask(
    spec: str = "",
    epic: str = "",
    task: str = "",
    wave: str = "",
    activate_all: bool = False,
    overwrite: bool = False
) -> str:
    """
    Optional On-Demand Subtask Activator: initializes active SDLC task(s) in docs/active/
    and state.db directly from a decomposed Epic subtask specification without manual Phase 0-2 boilerplate.
    :param spec: Direct path to a subtask spec file (e.g. docs/epics/EPIC-1/tasks/TASK-101_slug.md).
    :param epic: Epic ID or folder name inside docs/epics/.
    :param task: Specific Task ID to activate inside the epic (e.g. TASK-101).
    :param wave: Specific Wave number to activate inside the epic (e.g. '0' or '1').
    :param activate_all: If true, activates all subtasks inside the epic.
    :param overwrite: If true, overwrites existing files in docs/active/<task>/.
    """
    args = ["--json"]
    if spec:
        args.extend(["--spec", spec])
    if epic:
        args.extend(["--epic", epic])
    if task:
        args.extend(["--task", task])
    if wave != "":
        args.extend(["--wave", str(wave)])
    if activate_all:
        args.append("--all")
    if overwrite:
        args.append("--overwrite")
    return run_script("skills/ngpowers-decompose/scripts/activate_subtask.py", args, task_id=task)

@mcp.tool()
def ngpowers_get_policies(stage: str = "design", component: str = "", env: str = "local") -> str:
    """
    PREVENT stage: returns active declarative governance policies applicable to stage/component/env.
    """
    args = ["prevent", "--stage", stage, "--env", env, "--json"]
    if component:
        args.extend(["--component", component])
    return run_script("scripts/policy_engine.py", args)


@mcp.tool()
def ngpowers_guardian_check(task_id: str = "") -> str:
    """
    DETECT stage: independent artifact & governance check without author reasoning bias.
    """
    args = ["guardian", "--json"]
    if task_id:
        args.extend(["--task", task_id])
    return run_script("scripts/policy_engine.py", args, task_id=task_id)


@mcp.tool()
def ngpowers_acp_check(
    op: str,
    target_resource: str,
    target_env: str = "local",
    actor_role: str = "agent",
    reversibility: str = "reversible",
    rollback_plan: str = "",
) -> str:
    """
    ENFORCE stage: Agent Control Plane (ACP) R0-R5 check, HITL token issuer, and Kill-Switch gate.
    """
    args = [
        "check",
        "--actor", actor_role,
        "--op", op,
        "--resource", target_resource,
        "--env", target_env,
        "--reversibility", reversibility,
        "--json",
    ]
    if rollback_plan:
        args.extend(["--rollback-plan", rollback_plan])
    return run_script("scripts/acp_gate.py", args)


@mcp.tool()
def ngpowers_flow_status(run_id: str = "", task_id: str = "") -> str:
    """
    Returns declarative YAML Flow Engine status and Run Console history.
    """
    args = ["status", "--json"]
    if run_id:
        args.extend(["--run", run_id])
    if task_id:
        args.extend(["--task", task_id])
    return run_script("scripts/flow_engine.py", args, task_id=task_id)


def _mcp_flow_start(flow: str = "full-sdd", task_id: str = "", actor: str = "agent") -> str:
    if not task_id:
        return "Error: Missing required param 'task_id'."
    args = ["start", "--flow", str(flow or "full-sdd"), "--task", task_id, "--actor", str(actor or "agent"), "--json"]
    return run_script("scripts/flow_engine.py", args, task_id=task_id)


def _mcp_flow_next(task_id: str = "", run_id: str = "") -> str:
    args = ["next", "--json"]
    if run_id:
        args.extend(["--run", run_id])
    if task_id:
        args.extend(["--task", task_id])
    return run_script("scripts/flow_engine.py", args, task_id=task_id)


def _mcp_flow_advance(
    run_id: str = "",
    task_id: str = "",
    summary: str = "",
    actor: str = "agent",
    inline_override: bool = False,
    reason: str = "",
) -> str:
    args = ["advance", "--actor", str(actor or "agent"), "--json"]
    if run_id:
        args.extend(["--run", run_id])
    if task_id:
        args.extend(["--task", task_id])
    if summary:
        args.extend(["--summary", summary])
    if inline_override:
        args.append("--inline-override")
    if reason:
        args.extend(["--reason", reason])
    return run_script("scripts/flow_engine.py", args, task_id=task_id)


def _mcp_dispatch_prepare(
    task_id: str,
    role: str,
    stream: str = "",
    run_id: str = "",
    node_id: str = "",
    worktree_path: str = "",
    branch: str = "",
    files: str = "",
    model_tier: str = "auto",
) -> str:
    args = ["prepare", "--task", task_id, "--role", role, "--model-tier", str(model_tier or "auto"), "--json"]
    if stream:
        args.extend(["--stream", stream])
    if run_id:
        args.extend(["--run", run_id])
    if node_id:
        args.extend(["--node", node_id])
    if worktree_path:
        args.extend(["--worktree", worktree_path])
    if branch:
        args.extend(["--branch", branch])
    if files:
        args.extend(["--files", files])
    return run_script("scripts/handoff_dispatcher.py", args, task_id=task_id)


def _mcp_dispatch_complete(
    handoff_id: str,
    status: str,
    summary: str,
    commit_sha: str = "",
    changed_files: str = "",
    checks_json: str = "{}",
    contract_diff: str = "",
    task_id: str = "",
) -> str:
    args = [
        "complete",
        "--handoff-id",
        handoff_id,
        "--status",
        status,
        "--summary",
        summary,
        "--json",
    ]
    if commit_sha:
        args.extend(["--commit", commit_sha])
    if changed_files:
        args.extend(["--changed-files", changed_files])
    if checks_json and checks_json != "{}":
        args.extend(["--checks-json", checks_json])
    if contract_diff:
        args.extend(["--contract-diff", contract_diff])
    return run_script("scripts/handoff_dispatcher.py", args, task_id=task_id)


def _mcp_dispatch_status(task_id: str, run_id: str = "", node_id: str = "") -> str:
    args = ["status", "--task", task_id, "--json"]
    if run_id:
        args.extend(["--run", run_id])
    if node_id:
        args.extend(["--node", node_id])
    return run_script("scripts/handoff_dispatcher.py", args, task_id=task_id)


@mcp.tool()
def ngpowers_ops_triage(service_id: str = "", raw_log_text: str = "", log_file: str = "", connector: str = "") -> str:
    """
    PSLC Multi-Source Ops Context Compressor: compresses JSON/text logs & stacktraces with ChangePassports,
    runbook/knowledge ranking, and mandatory ai_generated_disclaimer (<40 lines).
    """
    args = ["--json"]
    if service_id:
        args.extend(["--service", service_id])
    if log_file:
        args.extend(["--log-file", log_file])
    if raw_log_text:
        args.extend(["--text", raw_log_text])
    if connector:
        args.extend(["--connector", connector])
    return run_script("scripts/ops_triage.py", args)


@mcp.tool()
def ngpowers_runbook_exec(
    runbook_id: str,
    service: str = "generic-service",
    target_process: str = "",
    env: str = "local",
    dry_run: bool = True,
    hitl_token: str = "",
) -> str:
    """
    Executes or simulates (dry-run) an AI-PSLC YAML Runbook with protected-process, ACP R0-R5,
    single-use HITL token verification, and post-verify auto-rollback.
    """
    args = ["exec", "--id", runbook_id, "--service", service, "--env", env, "--json"]
    if target_process:
        args.extend(["--process", target_process])
    if dry_run:
        args.append("--dry-run")
    if hitl_token:
        args.extend(["--hitl-token", hitl_token])
    return run_script("scripts/runbook_engine.py", args)


@mcp.tool()
def ngpowers_service_orr(service_id: str, strict: bool = False) -> str:
    """
    Day 0 Operational Readiness Review (ORR): evaluates 7 readiness criteria (owner/bus-factor,
    SLO/error budget, rollback/DR, dependencies, approved runbooks, observability, ops debt).
    """
    args = ["orr", "--service", service_id, "--json"]
    if strict:
        args.append("--strict")
    return run_script("scripts/service_lifecycle.py", args)


@mcp.tool()
def ngpowers_service_graph(service_id: str = "") -> str:
    """
    Computes service dependency topology and transitive downstream blast radius from service_catalog.
    """
    args = ["graph", "--json"]
    if service_id:
        args.extend(["--service", service_id])
    return run_script("scripts/service_lifecycle.py", args)


@mcp.tool()
def ngpowers_change_assess(
    service_id: str,
    base_ref: str = "",
    changed_files: str = "",
    env: str = "prod",
    rollback_plan_ref: str = "",
) -> str:
    """
    Day 1 Change Risk Assessment: computes 6-factor risk score (tier, blast radius, incident hotspots,
    migrations/IaC, error budget, safety net) and post-deploy verification checklist.
    """
    args = ["assess", "--service", service_id, "--env", env, "--json"]
    if base_ref:
        args.extend(["--base", base_ref])
    if changed_files:
        files_list = [f.strip() for f in changed_files.split(",") if f.strip()]
        if files_list:
            args.append("--files")
            args.extend(files_list)
    if rollback_plan_ref:
        args.extend(["--rollback", rollback_plan_ref])
    return run_script("scripts/change_risk.py", args)


@mcp.tool()
def ngpowers_incident_lifecycle(
    action: str,
    incident_id: str = "",
    service_id: str = "",
    title: str = "",
    severity: str = "sev2",
    env: str = "prod",
    runbook_id: str = "",
    hitl_token: str = "",
    root_cause: str = "",
) -> str:
    """
    Day 2 Incident Lifecycle FSM (open|triage|mitigate|postmortem|close|list|show).
    """
    args = [action, "--json"]
    if incident_id:
        args.extend(["--id", incident_id])
    if service_id:
        args.extend(["--service", service_id])
    if title:
        args.extend(["--title", title])
    if severity and action == "open":
        args.extend(["--severity", severity])
    if env and action in ("open", "mitigate"):
        args.extend(["--env", env])
    if runbook_id and action == "mitigate":
        args.extend(["--runbook", runbook_id])
    if hitl_token and action == "mitigate":
        args.extend(["--hitl-token", hitl_token])
    if root_cause and action in ("triage", "postmortem"):
        args.extend(["--root-cause", root_cause])
    return run_script("scripts/incident_manager.py", args)


@mcp.tool()
def ngpowers_problem_detect(service_id: str = "") -> str:
    """
    Day 2 Problem Management: clusters recurring incidents into chronic problems by signature/hotspot.
    """
    args = ["detect", "--json"]
    if service_id:
        args.extend(["--service", service_id])
    return run_script("scripts/incident_manager.py", args)


@mcp.tool()
def ngpowers_knowledge_query(service_id: str = "", query: str = "", node_type: str = "", limit: int = 5) -> str:
    """
    Searches operational Knowledge Mesh nodes (runbooks, postmortems, known errors, feedback) by relevance.
    """
    args = ["query", "--limit", str(limit), "--json"]
    if service_id:
        args.extend(["--service", service_id])
    if query:
        args.extend(["--query", query])
    if node_type:
        args.extend(["--filter-type", node_type])
    return run_script("scripts/knowledge_mesh.py", args)


@mcp.tool()
def ngpowers_knowledge_stale(service_id: str = "") -> str:
    """
    Lists Knowledge Mesh nodes that exceeded their configured review_sla_days.
    """
    args = ["stale", "--json"]
    if service_id:
        args.extend(["--service", service_id])
    return run_script("scripts/knowledge_mesh.py", args)


@mcp.tool()
def ngpowers_pslc_publish_readiness(task_id: str, service_id: str, rollback_plan_ref: str = "") -> str:
    """
    Forward Bridge Contract: publishes OpsReadinessPackage & ChangePassport from PDLC to AI-PSLC.
    """
    args = ["publish-readiness", "--task", task_id, "--service", service_id, "--json"]
    if rollback_plan_ref:
        args.extend(["--rollback", rollback_plan_ref])
    return run_script("scripts/pslc_bridge.py", args, task_id=task_id)


@mcp.tool()
def ngpowers_pslc_emit_feedback(incident_id: str, service_id: str, summary: str, category: str = "reliability_risk") -> str:
    """
    Backward Bridge Contract: emits OpsFeedbackEvent -> Knowledge Mesh node + [ADDED] SCN-OPS-* Delta SDD.
    """
    args = ["emit-feedback", "--incident", incident_id, "--service", service_id, "--category", category, "--summary", summary, "--json"]
    return run_script("scripts/pslc_bridge.py", args)


@mcp.tool()
def ngpowers_service_slo_status(service_id: str) -> str:
    """
    Day 0/2 SLO Error Budget status: returns remaining budget, burn percentage, and delivery freeze recommendation.
    """
    return run_script("scripts/service_lifecycle.py", ["slo-status", "--service", service_id, "--json"])


@mcp.tool()
def ngpowers_change_verify_deploy(
    service_id: str,
    deployment_id: str = "",
    observed_error_rate: float = 0.0,
    observed_p99_ms: float = 0.0,
    log_file: str = "",
) -> str:
    """
    Day 1 Post-Deploy Verification: evaluates observed error rate, p99 latency, and optional logs against service SLOs.
    """
    args = [
        "verify-deploy",
        "--service", service_id,
        "--observed-error-rate", str(observed_error_rate),
        "--observed-p99-ms", str(observed_p99_ms),
        "--json",
    ]
    if deployment_id:
        args.extend(["--deployment-id", deployment_id])
    if log_file:
        args.extend(["--log-file", log_file])
    return run_script("scripts/change_risk.py", args)


@mcp.tool()
def ngpowers_bridge_warnings(service: str = "") -> str:
    """
    Read-only PDLC <-> PSLC Bridge warnings: surfaces open operational feedback scenarios (SCN-OPS-*) for a service.
    """
    args = ["warnings", "--json"]
    if service:
        args.extend(["--service", service])
    return run_script("scripts/pslc_bridge.py", args)


@mcp.tool()
def ngpowers_drill_status() -> str:
    """
    Returns Anti-Degradation Skill Retention status (manual task quota & No-AI emergency drill freshness).
    """
    return run_script("scripts/drill_tracker.py", ["status", "--json"])


@mcp.tool()
def ngpowers_pslc_doctor(strict: bool = False) -> str:
    """
    AI-PSLC Completeness Doctor: audits local_commands connectors, Knowledge Mesh population,
    high-tier custom runbooks, rollback docs, and Day 1 deploy/CI hook integration.
    """
    args = ["doctor", "--json"]
    if strict:
        args.append("--strict")
    return run_script("scripts/pslc_onboard.py", args)


@mcp.tool()
def ngpowers_pslc_onboard(
    apply: bool = False,
    runtime: str = "",
    namespace: str = "",
    owner: str = "",
) -> str:
    """
    AI-PSLC Operational Onboarding: detects runtime (kubernetes|docker_compose|docker_swarm|systemd|release_artifact|local_dev),
    populates read-only connectors, custom runbooks, service passports, and Knowledge Mesh seed.
    """
    args = ["onboard", "--json"]
    if apply:
        args.append("--apply")
    else:
        args.append("--dry-run")
    if runtime:
        args.extend(["--runtime", runtime])
    if namespace:
        args.extend(["--namespace", namespace])
    if owner:
        args.extend(["--owner", owner])
    return run_script("scripts/pslc_onboard.py", args)


@mcp.tool()
def ngpowers_learn_context(task_id: str = "", limit: int = 10) -> str:
    """
    Extracts retrospective learning signals (phase retries, defects, vulnerabilities, policy violations,
    scratchpad hypotheses, and instruction file line budgets) for /ngpowers-learn.
    """
    args = ["--limit", str(limit), "--json"]
    if task_id:
        args.extend(["--task", task_id])
    return run_script("scripts/learn_context.py", args, task_id=task_id or None)


@mcp.tool()
def ngpowers_observe_signals(service: str = "", source: str = "all", log_file: str = "") -> str:
    """
    Read-only Observability & Signal Collector: queries configured Prometheus, Grafana, Loki, local signal files
    (docs/signals/), read-only CLI connectors, and internal NGPowers DB/PSLC/PDLC state.
    """
    args = ["--source", source or "all", "--json"]
    if service:
        args.extend(["--service", service])
    if log_file:
        args.extend(["--log-file", log_file])
    return run_script("scripts/observability_connectors.py", args)


@mcp.tool()
def ngpowers_backlog_sync_signals(service: str = "", source: str = "all", log_file: str = "") -> str:
    """
    Ingests and persists normalized system, product, PDLC quality, and AI-PSLC reliability signals into state.db
    for Continuous Product Discovery (Phase -1).
    """
    args = ["ingest-signals", "--source", source or "all", "--json"]
    if service:
        args.extend(["--service", service])
    if log_file:
        args.extend(["--log-file", log_file])
    return run_script("scripts/backlog_engine.py", args)


@mcp.tool()
def ngpowers_backlog_manage(
    action: str = "prioritize",
    title: str = "",
    service: str = "",
    category: str = "value",
    opportunity_id: str = "",
    outcome_metric: str = "",
    hypothesis: str = "",
    appetite: str = "S",
    evidence: str = "",
    reach: float = 100.0,
    impact: float = 1.0,
    confidence: float = 0.7,
    effort: float = 0.0,
    value_lift: float = 6.0,
    engagement_lift: float = 5.0,
    quality_lift: float = 5.0,
    rationale: str = "",
    target_kpi: str = "",
    item_id: str = "",
) -> str:
    """
    Manages Product Owner Opportunity Solution Trees (opp-add/opp-list) and evidence-based backlog items
    (add/prioritize/prune/export-md) with deterministic RICE/WSJF scoring.
    Pass comma-separated evidence refs in `evidence`.
    """
    act = (action or "prioritize").strip().lower()
    if act == "opp-add":
        args = ["opp-add", "--outcome", outcome_metric or "North Star Metric", "--title", title or "Untitled Opportunity", "--json"]
        if service:
            args.extend(["--service", service])
        if hypothesis:
            args.extend(["--problem", hypothesis])
        if evidence:
            args.append("--signals")
            args.extend([e.strip() for e in evidence.split(",") if e.strip()])
        return run_script("scripts/backlog_engine.py", args)
    if act == "opp-list":
        args = ["opp-list", "--json"]
        if service:
            args.extend(["--service", service])
        return run_script("scripts/backlog_engine.py", args)
    if act == "add":
        args = [
            "add",
            "--title", title or "Untitled Backlog Item",
            "--category", category or "value",
            "--appetite", appetite or "S",
            "--reach", str(reach),
            "--impact", str(impact),
            "--confidence", str(confidence),
            "--value-lift", str(value_lift),
            "--engagement-lift", str(engagement_lift),
            "--quality-lift", str(quality_lift),
            "--json",
        ]
        if service:
            args.extend(["--service", service])
        if opportunity_id:
            args.extend(["--opp", opportunity_id])
        if hypothesis:
            args.extend(["--hypothesis", hypothesis])
        if effort and effort > 0:
            args.extend(["--effort", str(effort)])
        if rationale:
            args.extend(["--rationale", rationale])
        if target_kpi:
            args.extend(["--target-kpi", target_kpi])
        if item_id:
            args.extend(["--id", item_id])
        if evidence:
            args.append("--evidence")
            args.extend([e.strip() for e in evidence.split(",") if e.strip()])
        return run_script("scripts/backlog_engine.py", args)
    if act == "prune":
        args = ["prune", "--id", item_id, "--reason", rationale or "Low ROI / pruned by PO", "--json"]
        return run_script("scripts/backlog_engine.py", args)
    if act == "export-md":
        return run_script("scripts/backlog_engine.py", ["export-md", "--json"])
    if act == "detect-setup":
        return run_script("scripts/backlog_engine.py", ["setup", "--detect-only", "--json"])
    if act == "setup":
        args = ["setup", "--json"]
        if title:
            args.extend(["--product-name", title])
        if outcome_metric:
            args.extend(["--north-star", outcome_metric])
        if hypothesis:
            args.extend(["--segment", hypothesis])
        if rationale:
            args.extend(["--owner", rationale])
        if evidence == "skip_observability":
            args.append("--skip-observability")
        return run_script("scripts/backlog_engine.py", args)
    args = ["prioritize", "--json"]
    if service:
        args.extend(["--service", service])
    return run_script("scripts/backlog_engine.py", args)


@mcp.tool()
def ngpowers_backlog_promote(
    item_id: str,
    approver: str,
    action: str = "promote",
    task_id: str = "",
    allow_experiment: bool = False,
) -> str:
    """
    HITL Approval & Promotion Gate: approves (`action='approve'`) or promotes (`action='promote'`) a backlog item
    into active PDLC Phase 0 (purpose.md + state.db) enforcing POL-PROD-001 Evidence Gate.
    """
    if (action or "promote").strip().lower() == "approve":
        return run_script("scripts/backlog_engine.py", ["approve", "--id", item_id, "--approver", approver, "--json"])
    args = ["promote", "--id", item_id, "--approver", approver, "--json"]
    if task_id:
        args.extend(["--task-id", task_id])
    if allow_experiment:
        args.append("--allow-experiment")
    return run_script("scripts/backlog_engine.py", args, task_id=task_id)


@mcp.tool()
def ngpowers_outcome_review(
    action: str = "due",
    task_id: str = "",
    verdict: str = "outcome_verified",
    reviewer: str = "",
    observed_json: str = "{}",
    notes: str = "",
    create_followup: bool = False,
    include_recent: bool = False,
) -> str:
    """
    Post-Release Outcome Review: lists released tasks due for KPI verification (`action='due'`) or records a
    verdict (`action='record'`: outcome_verified | iterate | sunset | inconclusive) with optional follow-up item.
    """
    if (action or "due").strip().lower() == "record":
        args = [
            "outcome-review",
            "--task", task_id,
            "--verdict", verdict,
            "--reviewer", reviewer,
            "--observed-json", observed_json or "{}",
            "--notes", notes or "",
            "--json",
        ]
        if create_followup:
            args.append("--create-followup")
        return run_script("scripts/backlog_engine.py", args, task_id=task_id)
    args = ["outcome-due", "--json"]
    if include_recent:
        args.append("--include-recent")
    return run_script("scripts/backlog_engine.py", args)


@mcp.tool()
def ngpowers_security_surface_map(base_ref: str = "", full_repo: bool = False, output_dir: str = "") -> str:
    """
    Phase 1 CISO Attack Surface & Coverage Ledger Mapper: maps entrypoints, auth boundaries, dangerous sinks,
    removed security controls in git diff, and generates deterministic coverage_ledger.json.
    """
    args = ["--json"]
    if base_ref:
        args.extend(["--base", base_ref])
    if full_repo:
        args.append("--full")
    if output_dir:
        args.extend(["--output-dir", output_dir])
    return run_script("scripts/security_surface_mapper.py", args)


@mcp.tool()
def ngpowers_validate_security_audit(
    report_path: str,
    ledger_path: str = "",
    task_id: str = "",
    strictness: str = "",
) -> str:
    """
    Phase 6 Anti-Rubber-Stamp CISO Security Audit Gate: validates 100% coverage_ledger closure, mandatory
    Attack Paths & Variant Analysis, Zero-Theater scanner completeness, logs CRITICAL/HIGH to state.db,
    and feeds MEDIUM/LOW/needs_validation/missing_scanners into Product Owner product_signals.
    """
    args = ["--report", report_path, "--json"]
    if ledger_path:
        args.extend(["--ledger", ledger_path])
    if task_id:
        args.extend(["--task", task_id])
    if strictness:
        args.extend(["--strictness", strictness])
    return run_script("scripts/validate_security_audit.py", args, task_id=task_id)


@mcp.tool()
def ngpowers_events_inbox(status: str = "", service_id: str = "", limit: int = 30) -> str:
    """
    Event-Driven Backlog (Read-Only): returns priority-sorted deduplicated error_groups
    with occurrence compression counts and statuses.
    """
    root = get_project_root()
    status, service_id = _sanitize_mcp_inputs(root, status, service_id)
    args = ["inbox", "--limit", str(max(1, int(limit))), "--json"]
    if status:
        args.extend(["--status", status])
    if service_id:
        args.extend(["--service", service_id])
    return run_script("scripts/event_cli.py", args)


@mcp.tool()
def ngpowers_events_proposals(status: str = "PENDING", limit: int = 30) -> str:
    """
    Agent Proposals (Read-Only): lists pending Recommendation Cards (status changes, SHADOW dedup rules,
    release-visibility PDLC tasks) along with historical P5 acceptance precision metrics.
    """
    root = get_project_root()
    (status,) = _sanitize_mcp_inputs(root, status)
    return run_script("scripts/event_cli.py", ["proposals", "--status", status or "PENDING", "--limit", str(max(1, int(limit))), "--json"])


@mcp.tool()
def ngpowers_events_decide_proposal(
    proposal_id: str,
    decision: str,
    override_value: str = "",
    reason: str = "",
) -> str:
    """
    Decide Agent Proposal (HITL): approves, overrides, or rejects an agent recommendation
    (activating/rejecting companion dedup_rules and recording P5 human feedback). Blocked when Kill-Switch is active.
    """
    root = get_project_root()
    blocked = _check_kill_switch_guard(root)
    if blocked:
        return blocked
    proposal_id, decision, override_value, reason = _sanitize_mcp_inputs(root, proposal_id, decision, override_value, reason)
    dec = (decision or "").strip().lower()
    if dec in ("approve", "approved"):
        args = ["approve", proposal_id, "--reason", reason, "--json"]
    elif dec in ("override", "overridden"):
        args = ["override", proposal_id, "--value", override_value, "--reason", reason, "--json"]
    elif dec in ("reject", "rejected"):
        args = ["reject", proposal_id, "--reason", reason, "--json"]
    else:
        return f"Invalid decision '{decision}'. Expected approve, override, or reject."
    return run_script("scripts/event_cli.py", args)


@mcp.tool()
def ngpowers_events_pick_for_ide(target_id: str) -> str:
    """
    IDE Backlog Handoff (Read-Only): fetches a compact, deduplicated brief, samples, worktree hint,
    and P5 human feedback for a specific error group or inbox item so the IDE agent can start solving immediately.
    """
    root = get_project_root()
    (target_id,) = _sanitize_mcp_inputs(root, target_id)
    return run_script("scripts/event_cli.py", ["pick", target_id, "--json"])


@mcp.tool()
def ngpowers_events_doctor(skip_release_audit: bool = False) -> str:
    """
    Episodic Event & Deduplication Doctor (Read-Only): runs all 6 anti-over-dedup & anti-blindness checks
    (Post-Deploy Zombie, Stale Pending Deploy, Bucket Entropy, Volume Spikes, Flapping, Connector Dead-Man's Switch)
    plus Release-Visibility Auto-Audit.
    """
    args = ["doctor", "--json"]
    if skip_release_audit:
        args.append("--skip-release-audit")
    return run_script("scripts/event_cli.py", args)


@mcp.tool()
def ngpowers_events_status() -> str:
    """
    Events Daemon Status (Read-Only): reports daemon liveness, desired vs actual state, shadow_mode,
    daily budget + P0 reserve, and wake_policy health.
    """
    return run_script("scripts/event_cli.py", ["status", "--json"])


STACK_SPECIFIC_TOOLS = {
    "ngpowers_triage_go": {"go", "golang"},
    "ngpowers_triage_rust": {"rust", "cargo"},
    "ngpowers_triage_csharp": {"csharp", "c#", "dotnet", ".net"},
    "ngpowers_triage_frontend": {"frontend", "typescript", "javascript", "react", "nextjs", "ts", "js"},
}

COMPACT_TOOL_SCOPES = {
    "ngpowers_task": "core",
    "ngpowers_worktree": "pdlc",
    "ngpowers_context": "core",
    "ngpowers_verify": "pdlc",
    "ngpowers_security": "core",
    "ngpowers_review": "pdlc",
    "ngpowers_triage": "pdlc",
    "ngpowers_spec": "pdlc",
    "ngpowers_memory": "core",
    "ngpowers_diagnose": "core",
    "ngpowers_backlog": "core",
    "ngpowers_ops": "pslc",
    "ngpowers_events": "events",
}

_FULL_TOOL_FUNCS = {name: globals()[name] for name in TOOL_SCOPES if name in globals()}


def _normalize_stack_tokens(raw_items) -> set[str]:
    """Normalize stack and language names into canonical matching tokens."""
    tokens: set[str] = set()
    if isinstance(raw_items, str):
        items = [x.strip() for x in raw_items.split(",") if x.strip()]
    elif isinstance(raw_items, (list, tuple, set)):
        items = [str(x).strip() for x in raw_items if str(x).strip()]
    else:
        items = []
    for item in items:
        low = item.lower()
        tokens.add(low)
        if low in ("golang",):
            tokens.add("go")
        elif low in ("c#", "dotnet", ".net"):
            tokens.add("csharp")
        elif low in ("typescript", "javascript", "react", "nextjs", "ts", "js"):
            tokens.add("frontend")
    return tokens


def resolve_project_stacks(project_root: str | None = None) -> set[str]:
    """Resolve active language/stack tokens from config.yml and profile.yml."""
    try:
        from load_config import load_config, load_profile
        root = project_root or get_project_root()
        cfg = load_config(root) or {}
        prof = load_profile(root) or {}
    except Exception:
        return set()

    collected: list[str] = []
    proj = cfg.get("project") if isinstance(cfg.get("project"), dict) else {}
    if proj.get("languages"):
        if isinstance(proj["languages"], list):
            collected.extend(str(x) for x in proj["languages"])
        else:
            collected.append(str(proj["languages"]))
    if proj.get("primary_language"):
        collected.append(str(proj["primary_language"]))

    comps = cfg.get("components") if isinstance(cfg.get("components"), dict) else {}
    for meta in comps.values():
        if isinstance(meta, dict) and meta.get("language"):
            collected.append(str(meta["language"]))

    if isinstance(prof.get("stacks"), list):
        collected.extend(str(x) for x in prof["stacks"])
    return _normalize_stack_tokens(collected)


def _extract_params(params: Optional[Any]) -> Dict[str, Any]:
    """Normalize optional dict or JSON-string params into a plain dict."""
    if isinstance(params, dict):
        return {str(k): v for k, v in params.items() if v is not None}
    if isinstance(params, str) and params.strip():
        try:
            parsed = _json.loads(params)
            if isinstance(parsed, dict):
                return {str(k): v for k, v in parsed.items() if v is not None}
        except Exception:
            pass
    return {}


def _coerce_param(val: Any, annotation: Any) -> Any:
    if annotation is bool:
        if isinstance(val, bool):
            return val
        if isinstance(val, str):
            return val.strip().lower() in ("1", "true", "yes", "on")
        return bool(val)
    if annotation is int:
        return int(val)
    if annotation is float:
        return float(val)
    if annotation == list[str]:
        if isinstance(val, str):
            return [x.strip() for x in val.split(",") if x.strip()]
        if isinstance(val, (list, tuple, set)):
            return [str(x) for x in val]
    return val


def _dispatch_facade(
    facade_name: str,
    action: str,
    action_map: Dict[str, Any],
    params: Optional[Any],
    aliases: Optional[Dict[str, tuple[str, ...]]] = None,
    fixed: Optional[Dict[str, Any]] = None,
) -> str:
    """Validate action against action_map, coerce params by target signature, and invoke target tool."""
    act = str(action or "").strip().lower()
    target_fn = action_map.get(act)
    if target_fn is None:
        valid = ", ".join(action_map.keys())
        return f"Unknown {facade_name} action '{act}'. Valid actions: {valid}."

    raw_p = _extract_params(params)
    if fixed:
        raw_p.update(fixed)

    sig = inspect.signature(target_fn)
    kwargs: Dict[str, Any] = {}
    for pname, param in sig.parameters.items():
        found = pname in raw_p
        val = raw_p.get(pname)
        if not found and aliases and pname in aliases:
            for alt in aliases[pname]:
                if alt in raw_p:
                    found = True
                    val = raw_p[alt]
                    break
        if found:
            try:
                kwargs[pname] = _coerce_param(val, param.annotation)
            except (TypeError, ValueError) as exc:
                return f"Invalid param '{pname}' for {facade_name} action '{act}': {exc}"
        elif param.default is inspect.Parameter.empty:
            return f"Missing required param '{pname}' for {facade_name} action '{act}'."

    return target_fn(**kwargs)


def _mcp_task_create_item(
    item_type: str = "task",
    title: str = "",
    parent_id: str = "",
    prefix: str = "",
    service_id: str = "",
    status: str = "planned",
    external_key: str = "",
    wave: Optional[int] = None,
    spec_path: str = "",
) -> str:
    args = ["create-item", "--type", item_type, "--status", status]
    if title:
        args.extend(["--title", title])
    if parent_id:
        args.extend(["--parent", parent_id])
    if prefix:
        args.extend(["--prefix", prefix])
    if service_id:
        args.extend(["--service", service_id])
    if external_key:
        args.extend(["--external-key", external_key])
    if wave is not None:
        args.extend(["--wave", str(wave)])
    if spec_path:
        args.extend(["--spec-path", spec_path])
    return run_script("scripts/state_db.py", args)


def _mcp_task_create_children(
    parent_id: str,
    items: Any,
    default_status: str = "planned",
    default_prefix: str = "",
    default_service_id: str = "",
) -> str:
    items_str = items if isinstance(items, str) else _json.dumps(items, ensure_ascii=False)
    args = ["create-children", "--parent", parent_id, "--items-json", items_str, "--status", default_status]
    if default_prefix:
        args.extend(["--prefix", default_prefix])
    if default_service_id:
        args.extend(["--service", default_service_id])
    return run_script("scripts/state_db.py", args)


def _mcp_task_link_relation(source_id: str, target_id: str, relation_type: str = "depends_on") -> str:
    return run_script(
        "scripts/state_db.py",
        ["link-relation", "--source", source_id, "--target", target_id, "--type", relation_type],
    )


def _mcp_task_tree(task_id: str) -> str:
    return run_script("scripts/state_db.py", ["tree", "--task", task_id])


def _mcp_task_detect_tracker(limit: int = 200) -> str:
    return run_script("scripts/tracker_detector.py", ["--json", "--limit", str(limit)])


def ngpowers_task(
    action: Literal[
        "begin",
        "transition",
        "activate_subtask",
        "create_item",
        "create_children",
        "link_relation",
        "tree",
        "detect_tracker",
        "checkpoint",
        "record_adr",
        "fast_track",
        "hotfix",
        "flow_status",
        "flow_start",
        "flow_next",
        "flow_advance",
        "dispatch_prepare",
        "dispatch_complete",
        "dispatch_status",
    ] = "transition",
    params: Optional[Dict[str, Any]] = None,
) -> str:
    """Task lifecycle, flow & handoff facade. Actions: begin, transition, activate_subtask, create_item, create_children, link_relation, tree, detect_tracker, checkpoint, record_adr, fast_track, hotfix, flow_status, flow_start, flow_next, flow_advance, dispatch_prepare, dispatch_complete, dispatch_status."""
    act = str(action or "transition").strip().lower()
    raw_p = _extract_params(params)
    fixed = {"action": str(raw_p.get("subaction", "start"))} if act in ("fast_track", "hotfix") else None
    return _dispatch_facade(
        "ngpowers_task",
        act,
        {
            "begin": ngpowers_begin_task,
            "transition": ngpowers_task_transition,
            "activate_subtask": ngpowers_activate_subtask,
            "create_item": _mcp_task_create_item,
            "create_children": _mcp_task_create_children,
            "link_relation": _mcp_task_link_relation,
            "tree": _mcp_task_tree,
            "detect_tracker": _mcp_task_detect_tracker,
            "checkpoint": ngpowers_checkpoint,
            "record_adr": ngpowers_record_adr,
            "fast_track": ngpowers_fast_track,
            "hotfix": ngpowers_hotfix,
            "flow_status": ngpowers_flow_status,
            "flow_start": _mcp_flow_start,
            "flow_next": _mcp_flow_next,
            "flow_advance": _mcp_flow_advance,
            "dispatch_prepare": _mcp_dispatch_prepare,
            "dispatch_complete": _mcp_dispatch_complete,
            "dispatch_status": _mcp_dispatch_status,
        },
        raw_p,
        aliases={"file": ("file_path",)},
        fixed=fixed,
    )


def _mcp_merge_streams(task_id: str, branch: str = "", force: bool = False) -> str:
    args = ["merge-streams", "--task", task_id, "--json"]
    if branch:
        args.extend(["--branch", branch])
    if force:
        args.append("--force")
    return run_script("scripts/manage_worktree.py", args, task_id=task_id)


def ngpowers_worktree(
    action: Literal["spawn", "dashboard", "conflicts", "merge", "merge_streams", "manage"] = "dashboard",
    params: Optional[Dict[str, Any]] = None,
) -> str:
    """Git worktree facade. Actions: spawn, dashboard, conflicts, merge, merge_streams, manage."""
    return _dispatch_facade(
        "ngpowers_worktree",
        action,
        {
            "spawn": ngpowers_spawn_worktree,
            "dashboard": ngpowers_worktree_dashboard,
            "conflicts": ngpowers_check_worktree_conflicts,
            "merge": ngpowers_merge_worktree,
            "merge_streams": _mcp_merge_streams,
            "manage": ngpowers_manage_worktree,
        },
        params,
    )


def ngpowers_context(
    action: Literal["phase", "unified", "skeleton", "compact", "telemetry"] = "phase",
    params: Optional[Dict[str, Any]] = None,
) -> str:
    """Context slicing and AST skeleton facade. Actions: phase(task_id, phase, service?), unified(task_id), skeleton(paths?, service?, max_lines?), compact(file_path), telemetry(task_id?, limit?)."""
    return _dispatch_facade(
        "ngpowers_context",
        action,
        {
            "phase": ngpowers_get_phase_context,
            "unified": ngpowers_get_unified_context,
            "skeleton": ngpowers_code_skeleton,
            "compact": ngpowers_compact_code,
            "telemetry": ngpowers_telemetry_report,
        },
        params,
    )


def ngpowers_verify(
    action: Literal["coverage", "red_test", "self_heal", "test_matrix", "e2e_gen", "fast_lint", "triage_qa"] = "coverage",
    params: Optional[Dict[str, Any]] = None,
) -> str:
    """Verification & test gates facade. Actions: coverage(), red_test(target,scenario?,task_id?), self_heal(target?,scenario?,max_lines?), test_matrix(specs_dir?,tests_dir?,strict?), e2e_gen(spec,scenario?,force?), fast_lint(file_path), triage_qa(command)."""
    return _dispatch_facade(
        "ngpowers_verify",
        action,
        {
            "coverage": ngpowers_enforce_test_coverage,
            "red_test": ngpowers_verify_red_test,
            "self_heal": ngpowers_self_heal_loop,
            "test_matrix": ngpowers_test_matrix,
            "e2e_gen": ngpowers_e2e_gen,
            "fast_lint": ngpowers_fast_lint,
            "triage_qa": ngpowers_triage_qa,
        },
        params,
    )


def ngpowers_security(
    action: Literal[
        "owasp_scan",
        "triage_security",
        "surface_map",
        "validate_audit",
        "get_policies",
        "acp_check",
        "guardian_check",
    ] = "owasp_scan",
    params: Optional[Dict[str, Any]] = None,
) -> str:
    """Security & policy facade. Actions: owasp_scan(task_id?,target_dir?,diff_only?,files?), triage_security(command), surface_map(base_ref?,full_repo?), validate_audit(report_path,ledger_path?,task_id?), get_policies(stage?,component?,env?), acp_check(op,target_resource,target_env?,rollback_plan?), guardian_check(task_id?)."""
    return _dispatch_facade(
        "ngpowers_security",
        action,
        {
            "owasp_scan": ngpowers_security_owasp_scan,
            "triage_security": ngpowers_triage_security,
            "surface_map": ngpowers_security_surface_map,
            "validate_audit": ngpowers_validate_security_audit,
            "get_policies": ngpowers_get_policies,
            "acp_check": ngpowers_acp_check,
            "guardian_check": ngpowers_guardian_check,
        },
        params,
    )


def ngpowers_review(
    action: Literal["code_review", "impact_analysis", "refactor_impact"] = "code_review",
    params: Optional[Dict[str, Any]] = None,
) -> str:
    """Code review and impact facade. Actions: code_review(diff_target?, task_id?, staged?, strict?), impact_analysis(diff_target?, staged?), refactor_impact(symbol)."""
    return _dispatch_facade(
        "ngpowers_review",
        action,
        {
            "code_review": ngpowers_code_review,
            "impact_analysis": ngpowers_impact_analysis,
            "refactor_impact": ngpowers_check_refactor_impact,
        },
        params,
    )


def ngpowers_triage(
    action: Literal["auto", "go", "rust", "csharp", "frontend", "qa", "security"] = "auto",
    params: Optional[Dict[str, Any]] = None,
) -> str:
    """Stack-filtered build/lint/test triage facade. Actions: auto|go|rust|csharp|frontend|qa|security with params={command?, package?, target?}."""
    act = str(action or "auto").strip().lower()
    active_stacks = resolve_project_stacks()
    if act == "auto":
        for stack_key in ("go", "rust", "csharp", "frontend"):
            if stack_key in active_stacks:
                act = stack_key
                break
        else:
            act = "qa"
    if act in ("go", "rust", "csharp", "frontend") and active_stacks:
        tool_name = f"ngpowers_triage_{act}"
        if not (STACK_SPECIFIC_TOOLS.get(tool_name, set()) & active_stacks):
            return f"Stack '{act}' is not enabled for this project (active stacks: {sorted(active_stacks)})."
    raw_p = _extract_params(params)
    if act in ("go", "frontend", "qa", "security") and "command" not in raw_p:
        raw_p["command"] = "test" if act in ("go", "qa") else ("lint" if act == "frontend" else "auto")
    return _dispatch_facade(
        "ngpowers_triage",
        act,
        {
            "go": ngpowers_triage_go,
            "rust": ngpowers_triage_rust,
            "csharp": ngpowers_triage_csharp,
            "frontend": ngpowers_triage_frontend,
            "qa": ngpowers_triage_qa,
            "security": ngpowers_triage_security,
        },
        raw_p,
    )


def _run_check_doc_slop(
    file_path: str,
    lang: str = "auto",
    profile: str = "auto",
    mode: str = "advisory",
    max_score: int = 25,
) -> str:
    """Run deterministic anti-slop & documentation quality linter via ngpowers_spec compact facade."""
    args = [
        "--file", file_path,
        "--lang", lang,
        "--profile", profile,
        "--mode", mode,
        "--max-score", str(max_score),
        "--json",
    ]
    return run_script("skills/ngpowers-doc-craft/scripts/check_doc_slop.py", args)


def ngpowers_spec(
    action: Literal["reverse_spec", "detect_drift", "validate_api", "sync_delta", "check_slop"] = "detect_drift",
    params: Optional[Dict[str, Any]] = None,
) -> str:
    """Living specifications facade. Actions: reverse_spec(target_dir?, spec_type?), detect_drift(service?), validate_api(), sync_delta(delta, baseline?, dry_run?), check_slop(file_path, lang?, profile?, mode?, max_score?)."""
    return _dispatch_facade(
        "ngpowers_spec",
        action,
        {
            "reverse_spec": ngpowers_reverse_spec,
            "detect_drift": ngpowers_detect_spec_drift,
            "validate_api": ngpowers_validate_api_contract,
            "sync_delta": ngpowers_sync_delta_spec,
            "check_slop": _run_check_doc_slop,
        },
        params,
    )


def ngpowers_memory(
    action: Literal["init", "read", "update", "update_scratchpad", "get_scratchpad", "learn_context"] = "read",
    params: Optional[Dict[str, Any]] = None,
) -> str:
    """Project memory and scratchpad facade. Actions: init|read|update(target?, task_id?, focus?, files?, phase?), update_scratchpad(task_id, objective?, add_fact?, add_hypo?, next_action?, compact?), get_scratchpad(task_id), learn_context(task_id?, limit?)."""
    act = str(action or "read").strip().lower()
    fixed = {"action": act} if act in ("init", "read", "update") else None
    return _dispatch_facade(
        "ngpowers_memory",
        act,
        {
            "init": ngpowers_memory_bank,
            "read": ngpowers_memory_bank,
            "update": ngpowers_memory_bank,
            "update_scratchpad": ngpowers_update_scratchpad,
            "get_scratchpad": ngpowers_get_scratchpad,
            "learn_context": ngpowers_learn_context,
        },
        params,
        fixed=fixed,
    )


def ngpowers_diagnose(
    action: Literal["diagnose", "repair"] = "diagnose",
    params: Optional[Dict[str, Any]] = None,
) -> str:
    """SDLC diagnostics facade. Actions: diagnose(task_id?, fix?), repair(task_id?)."""
    act = str(action or "diagnose").strip().lower()
    fixed = {"fix": True} if act == "repair" else None
    return _dispatch_facade(
        "ngpowers_diagnose",
        act,
        {"diagnose": ngpowers_diagnose_system, "repair": ngpowers_diagnose_system},
        params,
        fixed=fixed,
    )


def ngpowers_backlog(
    action: Literal[
        "observe_signals",
        "sync_signals",
        "detect_setup",
        "setup",
        "list",
        "create",
        "prioritize",
        "approve",
        "promote",
        "outcome_review",
    ] = "list",
    params: Optional[Dict[str, Any]] = None,
) -> str:
    """Product discovery & backlog facade. Actions: observe_signals(service?,source?,log_file?), sync_signals(service?,source?), detect_setup(), setup(title?,outcome_metric?,hypothesis?), list|create|prioritize|approve(title?,service?,evidence?,item_id?,...), promote(item_id,approver,subaction?,task_id?), outcome_review(subaction?,task_id?,verdict?,observed_json?)."""
    act = str(action or "list").strip().lower()
    raw_p = _extract_params(params)
    fixed = None
    if act in ("list", "create", "prioritize", "approve", "setup"):
        fixed = {"action": act}
    elif act == "detect_setup":
        fixed = {"action": "detect-setup"}
    elif act == "promote":
        fixed = {"action": str(raw_p.get("subaction", "promote"))}
    elif act == "outcome_review":
        fixed = {"action": str(raw_p.get("subaction", "due"))}
    return _dispatch_facade(
        "ngpowers_backlog",
        act,
        {
            "observe_signals": ngpowers_observe_signals,
            "sync_signals": ngpowers_backlog_sync_signals,
            "detect_setup": ngpowers_backlog_manage,
            "setup": ngpowers_backlog_manage,
            "list": ngpowers_backlog_manage,
            "create": ngpowers_backlog_manage,
            "prioritize": ngpowers_backlog_manage,
            "approve": ngpowers_backlog_manage,
            "promote": ngpowers_backlog_promote,
            "outcome_review": ngpowers_outcome_review,
        },
        raw_p,
        fixed=fixed,
    )


def ngpowers_ops(
    action: Literal[
        "triage",
        "runbook",
        "orr",
        "graph",
        "slo",
        "change_assess",
        "verify_deploy",
        "incident",
        "problem",
        "knowledge_query",
        "knowledge_stale",
        "publish_readiness",
        "emit_feedback",
        "bridge_warnings",
        "drill_status",
        "doctor",
        "onboard",
    ] = "triage",
    params: Optional[Dict[str, Any]] = None,
) -> str:
    """AI-PSLC operations and bridge facade. Actions: triage, runbook, orr, graph, slo, change_assess, verify_deploy, incident(subaction?), problem, knowledge_query, knowledge_stale, publish_readiness, emit_feedback, bridge_warnings, drill_status, doctor, onboard."""
    act = str(action or "triage").strip().lower()
    raw_p = _extract_params(params)
    fixed = {"action": str(raw_p.get("subaction", "open"))} if act == "incident" else None
    return _dispatch_facade(
        "ngpowers_ops",
        act,
        {
            "triage": ngpowers_ops_triage,
            "runbook": ngpowers_runbook_exec,
            "orr": ngpowers_service_orr,
            "graph": ngpowers_service_graph,
            "slo": ngpowers_service_slo_status,
            "change_assess": ngpowers_change_assess,
            "verify_deploy": ngpowers_change_verify_deploy,
            "incident": ngpowers_incident_lifecycle,
            "problem": ngpowers_problem_detect,
            "knowledge_query": ngpowers_knowledge_query,
            "knowledge_stale": ngpowers_knowledge_stale,
            "publish_readiness": ngpowers_pslc_publish_readiness,
            "emit_feedback": ngpowers_pslc_emit_feedback,
            "bridge_warnings": ngpowers_bridge_warnings,
            "drill_status": ngpowers_drill_status,
            "doctor": ngpowers_pslc_doctor,
            "onboard": ngpowers_pslc_onboard,
        },
        raw_p,
        aliases={"service": ("service_id",), "service_id": ("service",)},
        fixed=fixed,
    )


def ngpowers_events(
    action: Literal["inbox", "proposals", "decide", "pick", "doctor", "status"] = "inbox",
    params: Optional[Dict[str, Any]] = None,
) -> str:
    """Event-driven ops addon facade. Actions: inbox(status?, service_id?, limit?), proposals(status?, limit?), decide(proposal_id, decision, override_value?, reason?), pick(target_id), doctor(skip_release_audit?), status()."""
    return _dispatch_facade(
        "ngpowers_events",
        action,
        {
            "inbox": ngpowers_events_inbox,
            "proposals": ngpowers_events_proposals,
            "decide": ngpowers_events_decide_proposal,
            "pick": ngpowers_events_pick_for_ide,
            "doctor": ngpowers_events_doctor,
            "status": ngpowers_events_status,
        },
        params,
        aliases={"service_id": ("service",)},
    )


_COMPACT_TOOL_FUNCS = {name: globals()[name] for name in COMPACT_TOOL_SCOPES}


def get_registered_tool_names(server=None) -> list[str]:
    """Return sorted registered MCP tool names for real FastMCP or the offline stub."""
    target = mcp if server is None else server
    tool_mgr = getattr(target, "_tool_manager", None)
    if tool_mgr is not None and isinstance(getattr(tool_mgr, "_tools", None), dict):
        return sorted(tool_mgr._tools.keys())
    reg_tools = getattr(target, "_registered_tools", None)
    if isinstance(reg_tools, dict):
        return sorted(reg_tools.keys())
    return []


def get_tools_for_profile(
    profile: str = "e2e",
    addons=None,
    mode: str = "full",
    stacks=None,
    filter_stacks: bool = False,
    project_root: str | None = None,
):
    """
    Returns tool names allowed under the requested MCP profile ('pdlc' | 'pslc' | 'e2e'),
    mode ('compact' | 'full'), optional addons (e.g. ['events']), and stack filtering.
    """
    prof = (profile or "e2e").lower()
    if prof == "pdlc":
        allowed = {"core", "pdlc"}
    elif prof == "pslc":
        allowed = {"core", "pslc", "bridge"}
    else:
        allowed = {"core", "pdlc", "pslc", "bridge", "events"}

    if addons is not None:
        norm_addons = {str(a).strip().lower() for a in addons if str(a).strip()}
        if "events" in norm_addons:
            allowed.add("events")
        else:
            allowed.discard("events")

    eff_mode = (mode or "full").strip().lower()
    if eff_mode == "compact":
        return sorted(
            name
            for name, scope in COMPACT_TOOL_SCOPES.items()
            if scope in allowed and (name != "ngpowers_ops" or prof in ("pslc", "e2e"))
        )

    names = [name for name, scope in TOOL_SCOPES.items() if scope in allowed]
    if stacks is not None or filter_stacks:
        active_stacks = _normalize_stack_tokens(stacks) if stacks is not None else resolve_project_stacks(project_root)
        names = [
            name
            for name in names
            if name not in STACK_SPECIFIC_TOOLS or bool(STACK_SPECIFIC_TOOLS[name] & active_stacks)
        ]
    return sorted(names)


def apply_mcp_profile(
    profile: str = "e2e",
    addons=None,
    mode: str = "full",
    stacks=None,
    filter_stacks: bool = False,
    project_root: str | None = None,
):
    """Filters or re-registers MCP server tools in-place according to profile, mode, addons, and stacks."""
    eff_mode = (mode or "full").strip().lower()
    allowed = set(
        get_tools_for_profile(
            profile,
            addons=addons,
            mode=eff_mode,
            stacks=stacks,
            filter_stacks=filter_stacks,
            project_root=project_root,
        )
    )
    src_map = _COMPACT_TOOL_FUNCS if eff_mode == "compact" else _FULL_TOOL_FUNCS

    tool_mgr = getattr(mcp, "_tool_manager", None)
    if tool_mgr is not None and hasattr(tool_mgr, "_tools") and isinstance(tool_mgr._tools, dict):
        tool_mgr._tools.clear()
    reg_tools = getattr(mcp, "_registered_tools", None)
    if isinstance(reg_tools, dict):
        reg_tools.clear()

    for name in sorted(allowed):
        fn = src_map.get(name)
        if fn is not None:
            mcp.tool()(fn)
    return sorted(allowed)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="NGPowers Profile-Scoped FastMCP Server")
    parser.add_argument("--profile", choices=["pdlc", "pslc", "e2e"], default=None, help="Scoped tool profile")
    parser.add_argument("--mode", choices=["compact", "full"], default=None, help="Tool surface mode (default: compact)")
    parser.add_argument("--addons", default=None, help="Comma-separated optional addons (e.g. events)")
    args, _ = parser.parse_known_args()
    active_profile = args.profile or os.environ.get("NGPOWERS_MCP_PROFILE")
    active_mode = (args.mode or os.environ.get("NGPOWERS_MCP_MODE") or "").strip().lower()
    active_addons = None
    prof_obj = {}
    try:
        from load_config import load_profile
        prof_obj = load_profile() or {}
    except Exception:
        prof_obj = {}

    if not active_mode:
        active_mode = str(prof_obj.get("mcp_mode") or "compact").strip().lower()
    if active_mode not in ("compact", "full"):
        active_mode = "compact"

    if args.addons is not None:
        active_addons = [a.strip() for a in args.addons.split(",") if a.strip()]
    elif isinstance(prof_obj, dict) and "addons" in prof_obj:
        active_addons = list(prof_obj.get("addons") or [])

    if not active_profile:
        try:
            from profile_manager import resolve_mcp_profile
            active_profile = resolve_mcp_profile()
        except Exception:
            active_profile = "e2e"

    # Zero-Autostart Opportunistic Wakeup when IDE opens a project with events enabled
    if active_addons and "events" in {str(a).lower() for a in active_addons}:
        try:
            from event_daemon import check_and_apply_wake_policy
            check_and_apply_wake_policy(trigger="ide")
        except Exception:
            pass

    active_stacks = resolve_project_stacks()
    apply_mcp_profile(
        active_profile,
        addons=active_addons,
        mode=active_mode,
        stacks=active_stacks,
        filter_stacks=True,
    )
    mcp.run()






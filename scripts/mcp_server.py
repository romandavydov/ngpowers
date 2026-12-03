#!/usr/bin/env python3
import os
import sys
import time
import subprocess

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
def ngpowers_fast_track(desc: str, file: str = "", task_id: str = "", action: str = "start", branch: str = "") -> str:
    """
    Fast Track Micro-Change Protocol (two-phase): 'start' spawns worktree; 'close' verifies diff/syntax and merges.
    :param desc: Short description of micro-change.
    :param file: Optional target file path.
    :param task_id: Optional task ID.
    :param action: Phase ('start' or 'close').
    :param branch: Existing branch name (for 'close').
    """
    args = ["--action", action, "--desc", desc, "--json"]
    if file:
        args.extend(["--file", file])
    if task_id:
        args.extend(["--task", task_id])
    if branch:
        args.extend(["--branch", branch])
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
    Applies incremental scenario changes ([ADDED], [MODIFIED], [DEPRECATED]) from a delta spec
    into the baseline specification (service_spec.md / spec.md).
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


import json as _json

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


def _merge_payload(payload: str | dict | None, defaults: dict) -> dict:
    """Merge optional JSON string or dict payload over explicit keyword defaults."""
    merged = dict(defaults)
    if isinstance(payload, dict):
        for k, v in payload.items():
            if v is not None and v != "":
                merged[k] = v
    elif isinstance(payload, str) and payload.strip():
        try:
            parsed = _json.loads(payload)
            if isinstance(parsed, dict):
                for k, v in parsed.items():
                    if v is not None and v != "":
                        merged[k] = v
        except Exception:
            pass
    return merged


def ngpowers_task(
    action: str = "transition",
    task_id: str = "",
    state: str = "",
    title: str = "",
    service: str = "",
    actor: str = "agent",
    note: str = "",
    file_path: str = "",
    objective: str = "",
    add_fact: str = "",
    add_hypo: str = "",
    next_action: str = "",
    target_state: str = "",
    desc: str = "",
    branch: str = "",
    root_cause: str = "",
    resolution: str = "",
    context: str = "",
    decision: str = "",
    consequences: str = "",
    capability: str = "",
    spec: str = "",
    epic: str = "",
    task: str = "",
    wave: str = "",
    activate_all: bool = False,
    overwrite: bool = False,
    run_id: str = "",
    max_skeleton_lines: int = 400,
    payload: str = "",
) -> str:
    """Compact domain facade for task lifecycle, checkpoints, ADRs, fast-track, hotfix, and flows."""
    p = _merge_payload(payload, locals())
    act = str(p.get("action", "transition")).strip().lower()
    if act == "begin":
        return ngpowers_begin_task(
            task_id=p["task_id"],
            title=p["title"],
            service=p["service"],
            max_skeleton_lines=int(p["max_skeleton_lines"]),
        )
    if act == "transition":
        return ngpowers_task_transition(p["task_id"], p["state"], actor=p["actor"], note=p["note"])
    if act == "activate_subtask":
        return ngpowers_activate_subtask(
            spec=p["spec"],
            epic=p["epic"],
            task=p["task"],
            wave=p["wave"],
            activate_all=bool(p["activate_all"]),
            overwrite=bool(p["overwrite"]),
        )
    if act == "checkpoint":
        return ngpowers_checkpoint(
            task_id=p["task_id"],
            file_path=p["file_path"],
            objective=p["objective"],
            add_fact=p["add_fact"],
            add_hypo=p["add_hypo"],
            next_action=p["next_action"],
            target_state=p["target_state"],
        )
    if act == "record_adr":
        return ngpowers_record_adr(
            task_id=p["task_id"],
            title=p["title"],
            context=p["context"],
            decision=p["decision"],
            consequences=p["consequences"],
            service=p["service"],
            capability=p["capability"],
        )
    if act == "fast_track":
        return ngpowers_fast_track(
            desc=p["desc"],
            file=p["file_path"],
            task_id=p["task_id"],
            action=str(p.get("subaction", "auto")),
            branch=p["branch"],
        )
    if act == "hotfix":
        return ngpowers_hotfix(
            desc=p["desc"],
            root_cause=p["root_cause"],
            resolution=p["resolution"],
            task_id=p["task_id"],
            action=str(p.get("subaction", "auto")),
            branch=p["branch"],
        )
    if act == "flow_status":
        return ngpowers_flow_status(run_id=p["run_id"], task_id=p["task_id"])
    return f"Unknown ngpowers_task action '{act}'."


def ngpowers_worktree(
    action: str = "dashboard",
    command: str = "list",
    branch: str = "",
    task_id: str = "",
    title: str = "",
    service: str = "",
    sparse: str = "",
    force: bool = False,
    as_json: bool = True,
    payload: str = "",
) -> str:
    """Compact domain facade for Git worktree isolation, spawning, dashboard, conflicts, and merging."""
    p = _merge_payload(payload, locals())
    act = str(p.get("action", "dashboard")).strip().lower()
    if act == "manage":
        return ngpowers_manage_worktree(p["command"], branch=p["branch"])
    if act == "dashboard":
        return ngpowers_worktree_dashboard(as_json=bool(p["as_json"]))
    if act == "conflicts":
        return ngpowers_check_worktree_conflicts(as_json=bool(p["as_json"]))
    if act == "spawn":
        return ngpowers_spawn_worktree(
            branch=p["branch"],
            task_id=p["task_id"],
            title=p["title"],
            service=p["service"],
            sparse=p["sparse"],
        )
    if act == "merge":
        return ngpowers_merge_worktree(branch=p["branch"], force=bool(p["force"]))
    return f"Unknown ngpowers_worktree action '{act}'."


def ngpowers_context(
    action: str = "phase",
    task_id: str = "",
    phase: int = 3,
    service: str = "",
    file_path: str = "",
    paths: str = "",
    max_lines: int = 400,
    limit: int = 30,
    payload: str = "",
) -> str:
    """Compact domain facade for phase context slicing, unified context, skeletons, and telemetry."""
    p = _merge_payload(payload, locals())
    act = str(p.get("action", "phase")).strip().lower()
    if act == "phase":
        return ngpowers_get_phase_context(p["task_id"], int(p["phase"]), service=p["service"])
    if act == "unified":
        return ngpowers_get_unified_context(p["task_id"])
    if act == "skeleton":
        return ngpowers_code_skeleton(paths=p["paths"], service=p["service"], max_lines=int(p["max_lines"]))
    if act == "compact":
        return ngpowers_compact_code(p["file_path"])
    if act == "telemetry":
        return ngpowers_telemetry_report(task_id=p["task_id"], limit=int(p["limit"]))
    return f"Unknown ngpowers_context action '{act}'."


def ngpowers_verify(
    action: str = "coverage",
    target: str = "",
    scenario: str = "",
    task_id: str = "",
    framework: str = "auto",
    timeout: int = 120,
    max_lines: int = 50,
    specs_dir: str = "",
    tests_dir: str = "",
    output: str = "",
    strict: bool = False,
    spec: str = "",
    force: bool = False,
    file_path: str = "",
    command: str = "run",
    payload: str = "",
) -> str:
    """Compact domain facade for test verification, coverage, self-heal, E2E gen, and fast lint."""
    p = _merge_payload(payload, locals())
    act = str(p.get("action", "coverage")).strip().lower()
    if act == "coverage":
        return ngpowers_enforce_test_coverage()
    if act == "red_test":
        return ngpowers_verify_red_test(
            target=p["target"],
            scenario=p["scenario"],
            task_id=p["task_id"],
            framework=p["framework"],
            timeout=int(p["timeout"]),
        )
    if act == "self_heal":
        return ngpowers_self_heal_loop(
            target=p["target"],
            scenario=p["scenario"],
            framework=p["framework"],
            timeout=int(p["timeout"]),
            max_lines=int(p["max_lines"]),
        )
    if act == "test_matrix":
        return ngpowers_test_matrix(
            specs_dir=p["specs_dir"],
            tests_dir=p["tests_dir"],
            output=p["output"],
            strict=bool(p["strict"]),
        )
    if act == "e2e_gen":
        return ngpowers_e2e_gen(
            spec=p["spec"],
            output=p["output"],
            scenario=p["scenario"],
            force=bool(p["force"]),
        )
    if act == "fast_lint":
        return ngpowers_fast_lint(p["file_path"])
    if act == "triage_qa":
        return ngpowers_triage_qa(p["command"])
    return f"Unknown ngpowers_verify action '{act}'."


def ngpowers_security(
    action: str = "owasp_scan",
    task_id: str = "",
    include_tests: bool = False,
    target_dir: str = "",
    service: str = "",
    diff_only: bool = False,
    files: str = "",
    command: str = "full",
    base_ref: str = "",
    full_repo: bool = False,
    output_dir: str = "",
    report_path: str = "",
    ledger_path: str = "",
    strictness: str = "",
    stage: str = "merge",
    component: str = "",
    env: str = "local",
    op: str = "",
    target_resource: str = "",
    target_env: str = "local",
    actor_role: str = "agent",
    reversibility: str = "reversible",
    rollback_plan: str = "",
    payload: str = "",
) -> str:
    """Compact domain facade for OWASP/CISO scanning, attack surface mapping, policies, and ACP."""
    p = _merge_payload(payload, locals())
    act = str(p.get("action", "owasp_scan")).strip().lower()
    if act == "owasp_scan":
        return ngpowers_security_owasp_scan(
            task_id=p["task_id"],
            include_tests=bool(p["include_tests"]),
            target_dir=p["target_dir"],
            service=p["service"],
            diff_only=bool(p["diff_only"]),
            files=p["files"],
        )
    if act == "triage_security":
        return ngpowers_triage_security(p["command"])
    if act == "surface_map":
        return ngpowers_security_surface_map(
            base_ref=p["base_ref"],
            full_repo=bool(p["full_repo"]),
            output_dir=p["output_dir"],
        )
    if act == "validate_audit":
        return ngpowers_validate_security_audit(
            report_path=p["report_path"],
            ledger_path=p["ledger_path"],
            task_id=p["task_id"],
            strictness=p["strictness"],
        )
    if act == "get_policies":
        return ngpowers_get_policies(stage=p["stage"], component=p["component"], env=p["env"])
    if act == "acp_check":
        return ngpowers_acp_check(
            op=p["op"],
            target_resource=p["target_resource"],
            target_env=p["target_env"],
            actor_role=p["actor_role"],
            reversibility=p["reversibility"],
            rollback_plan=p["rollback_plan"],
        )
    if act == "guardian_check":
        return ngpowers_guardian_check(task_id=p["task_id"])
    return f"Unknown ngpowers_security action '{act}'."


def ngpowers_review(
    action: str = "code_review",
    diff_target: str = "",
    task_id: str = "",
    staged: bool = False,
    strict: bool = False,
    symbol: str = "",
    payload: str = "",
) -> str:
    """Compact domain facade for code review, change impact analysis, and refactor impact checks."""
    p = _merge_payload(payload, locals())
    act = str(p.get("action", "code_review")).strip().lower()
    if act == "code_review":
        return ngpowers_code_review(
            diff_target=p["diff_target"],
            task_id=p["task_id"],
            staged=bool(p["staged"]),
            strict=bool(p["strict"]),
        )
    if act == "impact_analysis":
        return ngpowers_impact_analysis(diff_target=p["diff_target"], staged=bool(p["staged"]))
    if act == "refactor_impact":
        return ngpowers_check_refactor_impact(p["symbol"])
    return f"Unknown ngpowers_review action '{act}'."


def ngpowers_triage(
    action: str = "auto",
    command: str = "test",
    package: str = ".",
    target: str = ".",
    payload: str = "",
) -> str:
    """Compact domain facade for stack-filtered build/lint/test triage across active project stacks."""
    p = _merge_payload(payload, locals())
    act = str(p.get("action", "auto")).strip().lower()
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
    if act == "go":
        return ngpowers_triage_go(p["command"], package=p["package"])
    if act == "rust":
        return ngpowers_triage_rust(p["command"], package=p["package"])
    if act == "csharp":
        return ngpowers_triage_csharp(p["command"], target=p["target"])
    if act == "frontend":
        return ngpowers_triage_frontend(p["command"])
    if act == "qa":
        return ngpowers_triage_qa(p["command"])
    if act == "security":
        return ngpowers_triage_security(p["command"])
    return f"Unknown ngpowers_triage action '{act}'."


def ngpowers_spec(
    action: str = "detect_drift",
    target_dir: str = "",
    spec_type: str = "all",
    service: str = "",
    delta: str = "",
    baseline: str = "",
    dry_run: bool = True,
    payload: str = "",
) -> str:
    """Compact domain facade for SDD reverse generation, spec drift detection, API contracts, and delta sync."""
    p = _merge_payload(payload, locals())
    act = str(p.get("action", "detect_drift")).strip().lower()
    if act == "reverse_spec":
        return ngpowers_reverse_spec(target_dir=p["target_dir"], spec_type=p["spec_type"])
    if act == "detect_drift":
        return ngpowers_detect_spec_drift(service=p["service"])
    if act == "validate_api":
        return ngpowers_validate_api_contract()
    if act == "sync_delta":
        return ngpowers_sync_delta_spec(p["delta"], p["baseline"], dry_run=bool(p["dry_run"]))
    return f"Unknown ngpowers_spec action '{act}'."


def ngpowers_memory(
    action: str = "read",
    target: str = "activeContext",
    task_id: str = "",
    focus: str = "",
    files: str = "",
    phase: int = 0,
    objective: str = "",
    add_fact: str = "",
    add_hypo: str = "",
    next_action: str = "",
    compact: bool = False,
    limit: int = 10,
    payload: str = "",
) -> str:
    """Compact domain facade for Memory Bank, episodic scratchpad, and retrospective learning context."""
    p = _merge_payload(payload, locals())
    act = str(p.get("action", "read")).strip().lower()
    if act in ("init", "read", "update"):
        return ngpowers_memory_bank(
            action=act,
            target=p["target"],
            task_id=p["task_id"],
            focus=p["focus"],
            files=p["files"],
            phase=int(p["phase"]),
        )
    if act == "update_scratchpad":
        return ngpowers_update_scratchpad(
            task_id=p["task_id"],
            objective=p["objective"],
            add_fact=p["add_fact"],
            add_hypo=p["add_hypo"],
            next_action=p["next_action"],
            compact=bool(p["compact"]),
        )
    if act == "get_scratchpad":
        return ngpowers_get_scratchpad(p["task_id"])
    if act == "learn_context":
        return ngpowers_learn_context(task_id=p["task_id"], limit=int(p["limit"]))
    return f"Unknown ngpowers_memory action '{act}'."


def ngpowers_diagnose(
    action: str = "diagnose",
    task_id: str = "",
    fix: bool = False,
    payload: str = "",
) -> str:
    """Compact domain facade for SDLC self-diagnostics and state.db / worktree repair."""
    p = _merge_payload(payload, locals())
    return ngpowers_diagnose_system(task_id=p["task_id"], fix=bool(p["fix"]))


def ngpowers_backlog(
    action: str = "manage_list",
    service: str = "",
    source: str = "all",
    log_file: str = "",
    title: str = "",
    category: str = "feature",
    opportunity_id: str = "",
    outcome_metric: str = "",
    hypothesis: str = "",
    appetite: str = "medium",
    evidence: str = "",
    reach: float = 1.0,
    impact: float = 1.0,
    confidence: float = 0.8,
    effort: float = 1.0,
    value_lift: float = 0.0,
    engagement_lift: float = 0.0,
    quality_lift: float = 0.0,
    rationale: str = "",
    target_kpi: str = "",
    item_id: str = "",
    approver: str = "",
    task_id: str = "",
    allow_experiment: bool = False,
    verdict: str = "",
    reviewer: str = "",
    observed_json: str = "",
    notes: str = "",
    create_followup: bool = False,
    include_recent: bool = False,
    status: str = "",
    service_id: str = "",
    limit: int = 30,
    proposal_id: str = "",
    decision: str = "",
    override_value: str = "",
    reason: str = "",
    target_id: str = "",
    skip_release_audit: bool = False,
    payload: str = "",
) -> str:
    """Compact domain facade for product discovery signals, backlog, outcome review, and events addon."""
    p = _merge_payload(payload, locals())
    act = str(p.get("action", "manage_list")).strip().lower()
    if act == "observe_signals":
        return ngpowers_observe_signals(service=p["service"], source=p["source"], log_file=p["log_file"])
    if act == "sync_signals":
        return ngpowers_backlog_sync_signals(service=p["service"], source=p["source"], log_file=p["log_file"])
    if act in ("manage", "manage_list", "manage_create", "manage_prioritize", "manage_approve", "list", "create", "prioritize", "approve"):
        sub_act = act.replace("manage_", "") if act.startswith("manage_") else ("list" if act == "manage" else act)
        return ngpowers_backlog_manage(
            action=sub_act,
            title=p["title"],
            service=p["service"],
            category=p["category"],
            opportunity_id=p["opportunity_id"],
            outcome_metric=p["outcome_metric"],
            hypothesis=p["hypothesis"],
            appetite=p["appetite"],
            evidence=p["evidence"],
            reach=float(p["reach"]),
            impact=float(p["impact"]),
            confidence=float(p["confidence"]),
            effort=float(p["effort"]),
            value_lift=float(p["value_lift"]),
            engagement_lift=float(p["engagement_lift"]),
            quality_lift=float(p["quality_lift"]),
            rationale=p["rationale"],
            target_kpi=p["target_kpi"],
            item_id=p["item_id"],
        )
    if act == "promote":
        return ngpowers_backlog_promote(
            item_id=p["item_id"],
            approver=p["approver"],
            action=str(p.get("subaction", "promote")),
            task_id=p["task_id"],
            allow_experiment=bool(p["allow_experiment"]),
        )
    if act == "outcome_review":
        return ngpowers_outcome_review(
            action=str(p.get("subaction", "record")),
            task_id=p["task_id"],
            verdict=p["verdict"],
            reviewer=p["reviewer"],
            observed_json=p["observed_json"],
            notes=p["notes"],
            create_followup=bool(p["create_followup"]),
            include_recent=bool(p["include_recent"]),
        )
    if act == "events_inbox":
        return ngpowers_events_inbox(status=p["status"], service_id=p["service_id"], limit=int(p["limit"]))
    if act == "events_proposals":
        return ngpowers_events_proposals(status=p["status"] or "PENDING", limit=int(p["limit"]))
    if act == "events_decide":
        return ngpowers_events_decide_proposal(
            proposal_id=p["proposal_id"],
            decision=p["decision"],
            override_value=p["override_value"],
            reason=p["reason"],
        )
    if act == "events_pick":
        return ngpowers_events_pick_for_ide(target_id=p["target_id"])
    if act == "events_doctor":
        return ngpowers_events_doctor(skip_release_audit=bool(p["skip_release_audit"]))
    if act == "events_status":
        return ngpowers_events_status()
    return f"Unknown ngpowers_backlog action '{act}'."


def ngpowers_ops(
    action: str = "triage",
    service_id: str = "",
    service: str = "",
    raw_log_text: str = "",
    log_file: str = "",
    connector: str = "",
    runbook_id: str = "",
    target_process: str = "",
    env: str = "local",
    dry_run: bool = True,
    hitl_token: str = "",
    strict: bool = False,
    base_ref: str = "HEAD~1",
    changed_files: str = "",
    rollback_plan_ref: str = "",
    incident_id: str = "",
    title: str = "",
    severity: str = "sev2",
    root_cause: str = "",
    query: str = "",
    node_type: str = "",
    limit: int = 10,
    task_id: str = "",
    deployment_id: str = "",
    observed_error_rate: float = -1.0,
    observed_p99_ms: float = -1.0,
    summary: str = "",
    category: str = "incident",
    apply: bool = False,
    runtime: str = "",
    namespace: str = "",
    owner: str = "",
    payload: str = "",
) -> str:
    """Compact domain facade for AI-PSLC operations, runbooks, incidents, SLOs, knowledge, and bridge."""
    p = _merge_payload(payload, locals())
    act = str(p.get("action", "triage")).strip().lower()
    if act == "triage":
        return ngpowers_ops_triage(
            service_id=p["service_id"],
            raw_log_text=p["raw_log_text"],
            log_file=p["log_file"],
            connector=p["connector"],
        )
    if act == "runbook":
        return ngpowers_runbook_exec(
            runbook_id=p["runbook_id"],
            service=p["service"] or p["service_id"],
            target_process=p["target_process"],
            env=p["env"],
            dry_run=bool(p["dry_run"]),
            hitl_token=p["hitl_token"],
        )
    if act == "orr":
        return ngpowers_service_orr(service_id=p["service_id"], strict=bool(p["strict"]))
    if act == "graph":
        return ngpowers_service_graph(service_id=p["service_id"])
    if act == "slo":
        return ngpowers_service_slo_status(service_id=p["service_id"])
    if act == "change_assess":
        return ngpowers_change_assess(
            service_id=p["service_id"],
            base_ref=p["base_ref"],
            changed_files=p["changed_files"],
            env=p["env"],
            rollback_plan_ref=p["rollback_plan_ref"],
        )
    if act == "verify_deploy":
        return ngpowers_change_verify_deploy(
            service_id=p["service_id"],
            deployment_id=p["deployment_id"],
            observed_error_rate=float(p["observed_error_rate"]),
            observed_p99_ms=float(p["observed_p99_ms"]),
            log_file=p["log_file"],
        )
    if act == "incident":
        return ngpowers_incident_lifecycle(
            action=str(p.get("subaction", "open")),
            incident_id=p["incident_id"],
            service_id=p["service_id"],
            title=p["title"],
            severity=p["severity"],
            env=p["env"],
            runbook_id=p["runbook_id"],
            hitl_token=p["hitl_token"],
            root_cause=p["root_cause"],
        )
    if act == "problem":
        return ngpowers_problem_detect(service_id=p["service_id"])
    if act == "knowledge_query":
        return ngpowers_knowledge_query(
            service_id=p["service_id"],
            query=p["query"],
            node_type=p["node_type"],
            limit=int(p["limit"]),
        )
    if act == "knowledge_stale":
        return ngpowers_knowledge_stale(service_id=p["service_id"])
    if act == "publish_readiness":
        return ngpowers_pslc_publish_readiness(
            task_id=p["task_id"],
            service_id=p["service_id"],
            rollback_plan_ref=p["rollback_plan_ref"],
        )
    if act == "emit_feedback":
        return ngpowers_pslc_emit_feedback(
            incident_id=p["incident_id"],
            service_id=p["service_id"],
            summary=p["summary"],
            category=p["category"],
        )
    if act == "bridge_warnings":
        return ngpowers_bridge_warnings(service=p["service"] or p["service_id"])
    if act == "drill_status":
        return ngpowers_drill_status()
    if act == "doctor":
        return ngpowers_pslc_doctor(strict=bool(p["strict"]))
    if act == "onboard":
        return ngpowers_pslc_onboard(
            apply=bool(p["apply"]),
            runtime=p["runtime"],
            namespace=p["namespace"],
            owner=p["owner"],
        )
    return f"Unknown ngpowers_ops action '{act}'."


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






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

try:
    from mcp.server.fastmcp import FastMCP
except ImportError:
    print("\n[NGPowers MCP] ERROR: The 'mcp' SDK is not installed.", file=sys.stderr)
    print("[NGPowers MCP] To run this server, please install it: pip install mcp\n", file=sys.stderr)
    sys.exit(1)

# Initialize FastMCP Server
mcp = FastMCP("ngpowers-triage")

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

def run_script(script_path, args=[], task_id="", branch=""):
    full_path = resolve_script_path(script_path)
    if not os.path.exists(full_path):
        return f"Error: Script not found at {script_path} (resolved: {full_path})"

    # Auto-extract --task from args if task_id not explicitly passed
    if not task_id and "--task" in args:
        idx = args.index("--task")
        if idx + 1 < len(args):
            task_id = str(args[idx + 1])

    exec_cwd = get_project_root() if "manage_worktree.py" in script_path else resolve_execution_cwd(task_id=task_id, branch=branch)

    start_time = time.time()
    cmd = [sys.executable, full_path] + args
    child_env = os.environ.copy()
    child_env["FRAMEWORK_ROOT"] = ngpowers_root
    child_env.setdefault("PROJECT_ROOT", get_project_root())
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
        return f"Execution Error:\nStdout: {res.stdout}\nStderr: {res.stderr}"
    return res.stdout

@mcp.tool()
def triage_go(command: str, package: str = "./...") -> str:
    """
    Triage Go compilation, linting, or tests.
    :param command: Either 'build', 'lint', or 'test'.
    :param package: Go package target.
    """
    return run_script("skills/ngpowers-go/scripts/triage_go.py", [command, package])

@mcp.tool()
def triage_frontend(command: str) -> str:
    """
    Triage Next.js/React frontend compilation or linting.
    :param command: Either 'build' or 'lint'.
    """
    return run_script("skills/ngpowers-frontend/scripts/triage_frontend.py", [command])

@mcp.tool()
def triage_security(command: str) -> str:
    """
    Triage security audits (gosec, govulncheck, npm-audit, trivy, owasp-scan).
    :param command: Either 'gosec', 'govulncheck', 'npm-audit', 'trivy', or 'owasp-scan'.
    """
    return run_script("skills/ngpowers-go-security-scanner/scripts/triage_security.py", [command])

@mcp.tool()
def triage_qa(command: str) -> str:
    """
    Triage QA test runner (playwright, go-test).
    :param command: Either 'playwright' or 'go-test'.
    """
    return run_script("skills/ngpowers-webapp-testing/scripts/triage_qa.py", [command])

@mcp.tool()
def manage_worktree(command: str, branch: str = "") -> str:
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
def ngpowers_detect_spec_drift() -> str:
    """
    Architectural Spec Drift Detector (GRACE / MoAI-ADK standard): detects code modifications outpacing service_spec.md updates.
    """
    return run_script("scripts/detect_spec_drift.py", ["--json"])

@mcp.tool()
def ngpowers_fast_track(desc: str, file: str = "", task_id: str = "") -> str:
    """
    Fast Track Micro-Change Protocol: executes small single-line/config modifications atomically without 5-phase PRD overhead.
    :param desc: Short description of micro-change.
    :param file: Optional target file path.
    :param task_id: Optional task ID.
    """
    args = ["--desc", desc, "--json"]
    if file:
        args.extend(["--file", file])
    if task_id:
        args.extend(["--task", task_id])
    return run_script("scripts/fast_track_change.py", args)

@mcp.tool()
def ngpowers_validate_api_contract() -> str:
    """
    OpenAPI & Protobuf Contract Validator (Add REST API Endpoint 5⭐ Standard): checks Swagger/Proto contracts against code routes.
    """
    return run_script("scripts/validate_api_contract.py", ["--json"])

@mcp.tool()
def ngpowers_hotfix(desc: str, root_cause: str = "", resolution: str = "", task_id: str = "") -> str:
    """
    Config-Driven Emergency Bugfix Protocol & Auto-Postmortem (Fix Production Bug 5⭐ Standard).
    :param desc: Description of emergency bugfix.
    :param root_cause: Root cause explanation.
    :param resolution: Resolution description.
    :param task_id: Optional task ID.
    """
    args = ["--desc", desc, "--json"]
    if root_cause:
        args.extend(["--root-cause", root_cause])
    if resolution:
        args.extend(["--resolution", resolution])
    if task_id:
        args.extend(["--task", task_id])
    return run_script("scripts/hotfix_gate.py", args)

@mcp.tool()
def ngpowers_enforce_test_coverage() -> str:
    """
    TDD & Code Coverage Enforcement Gate: measures unit test coverage and flags untested code files.
    """
    return run_script("skills/ngpowers-verify/scripts/enforce_test_coverage.py", ["--json"])

@mcp.tool()
def ngpowers_security_owasp_scan(task_id: str = "", include_tests: bool = False) -> str:
    """
    CISO 2026 OWASP Security & Secret Leak Scanner: scans for AI/Cloud secrets, NHI tokens, SQLi/LDAPi, XSS, SSRF, supply chain & Agentic/MCP risks.
    :param task_id: Optional active task ID to record CRITICAL/HIGH vulnerabilities in state.db.
    :param include_tests: If true, includes test files in the scan.
    """
    args = ["--json"]
    if task_id:
        args.extend(["--task", task_id])
    if include_tests:
        args.append("--include-tests")
    return run_script("skills/ngpowers-security-ciso/scripts/security_owasp_scan.py", args, task_id=task_id)

@mcp.tool()
def ngpowers_self_heal_loop(target: str = ".", scenario: str = "", framework: str = "", timeout: int = 30) -> str:
    """
    Self-Healing Diagnostic Runner: runs test suite, isolates failures,
    and returns concise (<30 lines) actionable diagnostic for AI agent self-repair.
    :param target: Test file or directory path.
    :param scenario: Optional scenario ID filter (e.g. SCN-AUTH-001).
    :param framework: Optional framework: 'playwright', 'pytest', 'gotest'.
    :param timeout: Maximum execution timeout in seconds.
    """
    args = ["--json", "--timeout", str(timeout)]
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
        db_p = resolve_db_path(project_root=get_project_root())
        db = StateDB(db_p)
        res = db.get_unified_context_summary(task_id)
        return json.dumps(res, indent=2, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"status": "error", "message": str(e)})

@mcp.tool()
def ngpowers_self_heal_test(target: str, scenario: str = "", framework: str = "", timeout: int = 30, max_lines: int = 30) -> str:
    """
    Compact Self-Healing Test Runner & Diagnostic Extractor.
    Executes a test file or scenario (Playwright, PyTest, Go test), strips ANSI codes and third-party stack frames,
    and returns a concise (<30 lines) actionable diagnostic for AI agent self-healing.
    :param target: Path to test file or package directory.
    :param scenario: Optional scenario ID filter (e.g. SCN-AUTH-001).
    :param framework: Optional explicit framework: 'playwright', 'pytest', 'gotest'.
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
    exec_cwd = resolve_execution_cwd(task_id=task_id)
    result = {"status": "ok", "task_id": task_id}

    if file_path:
        try:
            from fast_lint import FastLinter
            linter = FastLinter(project_root=exec_cwd)
            target_f = file_path if os.path.isabs(file_path) else os.path.join(exec_cwd, file_path)
            lint_res = linter.lint_file(target_f)
            result["fast_lint"] = lint_res
            if lint_res.get("status") != "passed":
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
                add_fact=add_fact or None,
                add_hypo=add_hypo or None,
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

if __name__ == "__main__":
    # Start FastMCP server (stdin/stdout transport by default)
    mcp.run()






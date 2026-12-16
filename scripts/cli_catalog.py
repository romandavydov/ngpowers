#!/usr/bin/env python3
"""
cli_catalog.py - Single Source of Truth (SSOT) for NGPowers CLI groups, commands,
descriptions, examples, search, typo suggestions, and progressive-disclosure help rendering.
"""

from dataclasses import dataclass
from difflib import get_close_matches
from typing import Dict, List, Optional, Tuple


@dataclass(frozen=True)
class GroupSpec:
    id: str
    title: str
    summary: str
    aliases: Tuple[str, ...] = ()


@dataclass(frozen=True)
class CommandSpec:
    name: str
    group: str
    summary: str
    script: Optional[str] = None
    aliases: Tuple[str, ...] = ()
    usage: str = ""
    details: str = ""
    examples: Tuple[str, ...] = ()
    common: bool = False


GROUPS: Tuple[GroupSpec, ...] = (
    GroupSpec(
        id="setup",
        title="Setup & Environment",
        summary="Project installation, IDE links, profiles, git hooks, and diagnostics",
        aliases=("env", "environment"),
    ),
    GroupSpec(
        id="sdlc",
        title="SDLC & Delivery",
        summary="Tasks, backlog, Golden Flows, worktrees, state DB, and delivery",
        aliases=("delivery", "workflow", "tasks"),
    ),
    GroupSpec(
        id="specs",
        title="Living Specifications (SDD)",
        summary="Living specifications (SDD 2.0), spec store, drift, and contracts",
        aliases=("spec", "sdd"),
    ),
    GroupSpec(
        id="quality",
        title="Quality, Testing & Triage",
        summary="Linting, code review, tests, coverage, mutation, triage, and docs",
        aliases=("qa", "tests", "linting"),
    ),
    GroupSpec(
        id="security",
        title="Security & CISO",
        summary="OWASP scanning, attack surface mapping, CISO gates, and skill audits",
        aliases=("sec", "ciso"),
    ),
    GroupSpec(
        id="ops",
        title="Operations & AI-PSLC",
        summary="AI-PSLC incidents, runbooks, change risk, services, and drills",
        aliases=("pslc-ops", "operations", "sre"),
    ),
    GroupSpec(
        id="observability",
        title="Observability & Events",
        summary="Event daemon, connectors, web cockpit, telemetry, and metrics",
        aliases=("obs", "event", "monitoring"),
    ),
    GroupSpec(
        id="context",
        title="Context & Knowledge",
        summary="Token budgets, context slicing, code maps, memory bank, and ontology",
        aliases=("ctx", "tokens"),
    ),
    GroupSpec(
        id="internal",
        title="Internal & Agent Plumbing",
        summary="Agent hooks, phase validators, self-heal runners, and skill tooling",
        aliases=("plumbing", "agent", "framework"),
    ),
)


COMMANDS: Tuple[CommandSpec, ...] = (
    # ------------------------------------------------------------------
    # setup
    # ------------------------------------------------------------------
    CommandSpec(
        name="init",
        group="setup",
        summary="Launch interactive setup wizard for a project",
        script="install_agent_env.py",
        usage="ngpowers init [--dir DIR] [--env IDE...] [--preset PRESET]",
        examples=(
            "ngpowers init",
            "ngpowers init --dir ./my-app --env cursor antigravity",
        ),
        common=True,
    ),
    CommandSpec(
        name="install",
        group="setup",
        summary="Install NGPowers links, skills, rules, and CLI into a project",
        script="install_agent_env.py",
        usage="ngpowers install [--dir DIR] [--env IDE...] [--preset PRESET] [--mcp-mode core|compact|off]",
        examples=(
            "ngpowers install --dir . --env antigravity --mcp-mode core",
            "ngpowers install --dir . --env cursor claude gigacode --non-interactive",
            "ngpowers install --preset pdlc-standard --non-interactive",
        ),
        common=True,
    ),
    CommandSpec(
        name="update",
        group="setup",
        summary="Refresh NGPowers directory links, hooks, and config schema",
        script="install_agent_env.py",
        usage="ngpowers update [--dir DIR] [--env IDE...] [--quiet]",
        examples=(
            "ngpowers update",
            "ngpowers update --dir ./my-app --quiet",
        ),
        common=True,
    ),
    CommandSpec(
        name="uninstall",
        group="setup",
        summary="Remove NGPowers links and managed hooks from a project",
        script="install_agent_env.py",
        usage="ngpowers uninstall [--dir DIR] [--env IDE...]",
        examples=("ngpowers uninstall --dir .",),
    ),
    CommandSpec(
        name="reconfigure",
        group="setup",
        summary="Reconfigure IDE integrations, preset, and governance options",
        script="install_agent_env.py",
        usage="ngpowers reconfigure [--dir DIR] [--preset PRESET]",
        examples=("ngpowers reconfigure --preset e2e-strict",),
    ),
    CommandSpec(
        name="doctor",
        group="setup",
        summary="Verify environment health, DB isolation, and readiness",
        usage="ngpowers doctor [--dir DIR] [--target DIR] [--fix] [--json]",
        details=(
            "Options:\n"
            "  --dir, --target DIR   Target project directory (defaults to detected root)\n"
            "  --fix                 Auto-migrate missing config schema sections and initialize DB\n"
            "  --json                Output structured diagnostic report as JSON\n"
            "  -h, --help            Show this help message"
        ),
        examples=(
            "ngpowers doctor",
            "ngpowers doctor --fix",
            "ngpowers doctor --dir ./my-app --json",
        ),
        common=True,
    ),
    CommandSpec(
        name="profile",
        group="setup",
        summary="Manage modular capability profiles, presets, and stack detection",
        script="profile_manager.py",
        examples=("ngpowers profile --help",),
    ),
    CommandSpec(
        name="config",
        group="setup",
        summary="Inspect resolved project configuration and framework paths",
        script="load_config.py",
        aliases=("load-config",),
        examples=("ngpowers config --help",),
    ),
    CommandSpec(
        name="hooks",
        group="setup",
        summary="Install or update managed Git hooks in a repository",
        script="setup_hooks.py",
        aliases=("setup-hooks",),
        examples=("ngpowers hooks --help",),
    ),
    CommandSpec(
        name="mcp",
        group="setup",
        summary="Start the NGPowers MCP server for IDE and agent integrations",
        script="mcp_server.py",
        aliases=("mcp-server",),
        examples=("ngpowers mcp --help",),
    ),
    CommandSpec(
        name="version",
        group="setup",
        summary="Show or bump the NGPowers framework SSOT version",
        usage="ngpowers version [--bump X.Y.Z] [--json]",
        details=(
            "Options:\n"
            "  --bump X.Y.Z          Bump SemVer version across VERSION, plugin.json, and README.md\n"
            "  --json                Output version metadata as JSON\n"
            "  -h, --help            Show this help message"
        ),
        examples=(
            "ngpowers version",
            "ngpowers version --json",
        ),
    ),
    CommandSpec(
        name="list",
        group="setup",
        summary="List all discoverable core and skill scripts",
        usage="ngpowers list [--search KEYWORD]",
        details=(
            "Options:\n"
            "  -s, --search KEYWORD  Filter scripts by filename or relative path\n"
            "  -h, --help            Show this help message"
        ),
        examples=(
            "ngpowers list",
            "ngpowers list --search triage",
        ),
    ),
    CommandSpec(
        name="run",
        group="setup",
        summary="Run any NGPowers script by alias, name, or relative path",
        usage="ngpowers run <script_name_or_path> [args...]",
        details=(
            "Options:\n"
            "  <script_name_or_path> Command alias, script filename, or path under framework/cwd\n"
            "  [args...]             Arguments forwarded directly to the target script\n"
            "  -h, --help            Show this help message"
        ),
        examples=(
            "ngpowers run state_db --help",
            "ngpowers run scripts/diagnose_sdlc.py --json",
        ),
    ),
    CommandSpec(
        name="help",
        group="setup",
        summary="Show CLI help for a group, command, or search keyword",
        usage="ngpowers help [command | group | --all | --search KEYWORD]",
        details=(
            "Options:\n"
            "  <command>             Show detailed help and script options for a command\n"
            "  <group>               List all commands in a functional group\n"
            "  -a, --all             Show all commands grouped by category\n"
            "  -s, --search KEYWORD  Search commands by name, alias, or description\n"
            "  -g, --group GROUP     Explicitly request help for a command group"
        ),
        examples=(
            "ngpowers help",
            "ngpowers help security",
            "ngpowers help doctor",
            "ngpowers help --search drift",
        ),
    ),

    # ------------------------------------------------------------------
    # sdlc
    # ------------------------------------------------------------------
    CommandSpec(
        name="backlog",
        group="sdlc",
        summary="Manage AI Product Owner backlog, OST trees, and outcomes",
        script="backlog_engine.py",
        examples=(
            "ngpowers backlog --help",
            "ngpowers backlog list",
        ),
        common=True,
    ),
    CommandSpec(
        name="flow",
        group="sdlc",
        summary="Run and inspect declarative YAML Golden Flows",
        script="flow_engine.py",
        examples=("ngpowers flow --help",),
        common=True,
    ),
    CommandSpec(
        name="dispatch",
        group="sdlc",
        summary="Prepare, complete, audit scope, and measure subagent handoffs",
        script="handoff_dispatcher.py",
        usage="ngpowers dispatch <prepare|complete|status|metrics> [options]",
        examples=(
            "ngpowers dispatch prepare --task TASK-101 --role backend --files src/api/ --out-of-scope contracts/ --json",
            "ngpowers dispatch prepare --task TASK-101 --role architect --mode conflict-resolver --json",
            "ngpowers dispatch complete --handoff-id HND-01 --status done --summary \"Implemented API\"",
            "ngpowers dispatch status --task TASK-101 --json",
            "ngpowers dispatch metrics --json",
        ),
    ),
    CommandSpec(
        name="task-lifecycle",
        group="sdlc",
        summary="Drive deterministic task state transitions (FSM) and micro-ADRs",
        script="task_lifecycle.py",
        examples=(
            "ngpowers task-lifecycle status TASK-101 --json",
            "ngpowers task-lifecycle --help",
        ),
    ),
    CommandSpec(
        name="db",
        group="sdlc",
        summary="Query and manage project SQLite state DB, transitions, and event outbox",
        script="state_db.py",
        aliases=("state", "state-db"),
        examples=(
            "ngpowers db --help",
            "ngpowers db get-status TASK-101 --json",
            "ngpowers db board-transition --task TASK-101 --to in_review --source cli --expected-version 1",
            "ngpowers db task-events --task TASK-101 --after-id 0",
            "ngpowers db consume-events --consumer kanban_ui --exclude-source board_ui --ack",
        ),
    ),
    CommandSpec(
        name="worktree",
        group="sdlc",
        summary="Create, inspect, and clean up isolated Git task worktrees",
        script="manage_worktree.py",
        aliases=("manage-worktree",),
        examples=("ngpowers worktree --help",),
    ),
    CommandSpec(
        name="worktree-dashboard",
        group="sdlc",
        summary="Render progress matrix and status across active Git worktrees",
        script="worktree_dashboard.py",
        examples=("ngpowers worktree-dashboard --help",),
    ),
    CommandSpec(
        name="archive",
        group="sdlc",
        summary="Archive completed task artifacts and finalize task state",
        script="archive_task.py",
        aliases=("archive-task",),
        examples=("ngpowers archive TASK-101 --json",),
    ),
    CommandSpec(
        name="fast-track",
        group="sdlc",
        summary="Execute the fast-track micro-change protocol for trivial edits",
        script="fast_track_change.py",
        examples=("ngpowers fast-track --help",),
    ),
    CommandSpec(
        name="hotfix",
        group="sdlc",
        summary="Run emergency bugfix gate with automatic postmortem scaffolding",
        script="hotfix_gate.py",
        examples=("ngpowers hotfix --help",),
    ),
    CommandSpec(
        name="epic-plan",
        group="sdlc",
        summary="Plan parallel wave batches and run pre-flight readiness checks",
        script="preflight_run.py",
        aliases=("run-preflight",),
        examples=("ngpowers epic-plan --help",),
    ),
    CommandSpec(
        name="portfolio",
        group="sdlc",
        summary="Aggregate multi-repo portfolio status, blockers, and delivery radar",
        script="portfolio_radar.py",
        examples=("ngpowers portfolio --help",),
    ),
    CommandSpec(
        name="detect-tracker",
        group="sdlc",
        summary="Auto-detect issue tracker prefixes from Git history and workspace",
        script="tracker_detector.py",
        examples=("ngpowers detect-tracker --help",),
    ),
    CommandSpec(
        name="diagnose",
        group="sdlc",
        summary="Diagnose stuck SDLC phases, gates, and workflow blockers",
        script="diagnose_sdlc.py",
        aliases=("diagnose-sdlc",),
        examples=("ngpowers diagnose --help",),
    ),
    CommandSpec(
        name="policy",
        group="sdlc",
        summary="Evaluate declarative governance policies and execution gates",
        script="policy_engine.py",
        examples=("ngpowers policy --help",),
    ),
    CommandSpec(
        name="acp",
        group="sdlc",
        summary="Manage Agent Control Plane (R0-R5) autonomy gates and approvals",
        script="acp_gate.py",
        examples=("ngpowers acp --help",),
    ),
    CommandSpec(
        name="activate-subtask",
        group="sdlc",
        summary="Activate an epic subtask on demand with isolated tracking",
        script="activate_subtask.py",
        aliases=("activate-task",),
        examples=("ngpowers activate-subtask --help",),
    ),

    # ------------------------------------------------------------------
    # specs
    # ------------------------------------------------------------------
    CommandSpec(
        name="status",
        group="specs",
        summary="Show pre-merge spec diff preview and cross-task batch status",
        script="spec_diff.py",
        aliases=("spec-diff",),
        examples=("ngpowers status --help",),
        common=True,
    ),
    CommandSpec(
        name="validate-spec",
        group="specs",
        summary="Validate Living Specifications against strict SDD 2.0 rules",
        script="validate_spec.py",
        examples=("ngpowers validate-spec --help",),
    ),
    CommandSpec(
        name="spec-store",
        group="specs",
        summary="Query the spec store registry and check capability conflicts",
        script="spec_store.py",
        aliases=("store",),
        examples=("ngpowers spec-store --help",),
    ),
    CommandSpec(
        name="detect-drift",
        group="specs",
        summary="Detect architectural drift between code changes and living specs",
        script="detect_spec_drift.py",
        aliases=("detect-spec-drift",),
        examples=("ngpowers detect-drift --dir . --json",),
    ),
    CommandSpec(
        name="traceability",
        group="specs",
        summary="Verify requirement-to-code-to-test traceability matrix and spec drift",
        script="traceability_engine.py",
        aliases=("traceability-engine",),
        examples=("ngpowers traceability --help",),
    ),
    CommandSpec(
        name="sync-spec",
        group="specs",
        summary="Synchronize service living specifications with current repository state",
        script="sync_service_spec.py",
        examples=("ngpowers sync-spec --help",),
    ),
    CommandSpec(
        name="sync-delta-spec",
        group="specs",
        summary="Consolidate task delta specs into the living baseline specification",
        script="sync_delta_spec.py",
        examples=("ngpowers sync-delta-spec --help",),
    ),
    CommandSpec(
        name="reverse-spec",
        group="specs",
        summary="Reverse-engineer living specifications for brownfield codebases",
        script="reverse_spec_gen.py",
        examples=("ngpowers reverse-spec --help",),
    ),
    CommandSpec(
        name="validate-api",
        group="specs",
        summary="Validate OpenAPI and Protobuf contracts against specs and mocks",
        script="validate_api_contract.py",
        aliases=("api-contract", "validate-api-contract"),
        examples=("ngpowers validate-api --help",),
    ),
    CommandSpec(
        name="validate-delta",
        group="specs",
        summary="Check task implementation for scope creep and delta compliance",
        script="validate_delta_compliance.py",
        aliases=("validate-delta-compliance",),
        examples=("ngpowers validate-delta --help",),
    ),

    # ------------------------------------------------------------------
    # quality
    # ------------------------------------------------------------------
    CommandSpec(
        name="audit",
        group="quality",
        summary="Run polyglot 7-pillar codebase and architecture audit",
        script="codebase_audit.py",
        aliases=("codebase-audit",),
        examples=("ngpowers audit --help",),
        common=True,
    ),
    CommandSpec(
        name="fast-lint",
        group="quality",
        summary="Run low-overhead in-process linter on edited files",
        script="fast_lint.py",
        aliases=("lint",),
        examples=("ngpowers lint --help",),
    ),
    CommandSpec(
        name="code-review",
        group="quality",
        summary="Run adversarial pre-merge code review checks",
        script="run_code_review.py",
        aliases=("run-code-review",),
        examples=("ngpowers code-review --help",),
    ),
    CommandSpec(
        name="coverage",
        group="quality",
        summary="Enforce TDD and minimum test coverage gates",
        script="enforce_test_coverage.py",
        aliases=("enforce-coverage", "enforce-test-coverage"),
        examples=("ngpowers coverage --help",),
    ),
    CommandSpec(
        name="mutate",
        group="quality",
        summary="Run Python AST mutation testing to verify test suite strength",
        script="mutation_runner.py",
        aliases=("mutation-test",),
        examples=("ngpowers mutate --help",),
    ),
    CommandSpec(
        name="test-honesty",
        group="quality",
        summary="Detect fake assertions, mocked-out tests, and coverage theater",
        script="validate_test_honesty.py",
        examples=("ngpowers test-honesty --dir . --json",),
    ),
    CommandSpec(
        name="qa-verdict",
        group="quality",
        summary="Aggregate QA gates into a compact handoff verdict and walkthrough metrics",
        script="qa_verdict.py",
        examples=("ngpowers qa-verdict --task TASK-1 --write --json",),
    ),
    CommandSpec(
        name="e2e-gen",
        group="quality",
        summary="Generate Playwright E2E and integration test stubs",
        script="e2e_generator.py",
        examples=("ngpowers e2e-gen --help",),
    ),
    CommandSpec(
        name="pre-commit-gate",
        group="quality",
        summary="Run deterministic pre-commit quality and policy gates",
        script="pre_commit_gate.py",
        examples=("ngpowers pre-commit-gate --help",),
    ),
    CommandSpec(
        name="impact-analyzer",
        group="quality",
        summary="Analyze monorepo blast radius and cross-service impact",
        script="impact_analyzer.py",
        examples=("ngpowers impact-analyzer --help",),
    ),
    CommandSpec(
        name="refactor-impact",
        group="quality",
        summary="Analyze symbol blast radius before refactoring",
        script="check_refactor_impact.py",
        aliases=("check-refactor-impact",),
        examples=("ngpowers refactor-impact --help",),
    ),
    CommandSpec(
        name="check-doc-slop",
        group="quality",
        summary="Detect documentation fluff, broken claims, and technical slop",
        script="check_doc_slop.py",
        aliases=("deslop", "doc-craft"),
        examples=("ngpowers deslop docs/ --json",),
    ),
    CommandSpec(
        name="triage-go",
        group="quality",
        summary="Run token-efficient Go build, vet, and test triage",
        script="triage_go.py",
        examples=("ngpowers triage-go --help",),
    ),
    CommandSpec(
        name="triage-rust",
        group="quality",
        summary="Run token-efficient Rust / Cargo build, clippy, and test triage",
        script="triage_rust.py",
        examples=("ngpowers triage-rust --help",),
    ),
    CommandSpec(
        name="triage-csharp",
        group="quality",
        summary="Run token-efficient C# / .NET / Roslyn build and test triage",
        script="triage_csharp.py",
        aliases=("triage-dotnet",),
        examples=("ngpowers triage-csharp --help",),
    ),
    CommandSpec(
        name="triage-frontend",
        group="quality",
        summary="Run token-efficient frontend TypeScript, lint, and test triage",
        script="triage_frontend.py",
        examples=("ngpowers triage-frontend --help",),
    ),
    CommandSpec(
        name="triage-db",
        group="quality",
        summary="Run database migration, schema, and SQL hygiene triage",
        script="triage_db.py",
        examples=("ngpowers triage-db --help",),
    ),
    CommandSpec(
        name="triage-qa",
        group="quality",
        summary="Run QA suite triage and compact test failure diagnostics",
        script="triage_qa.py",
        examples=("ngpowers triage-qa --help",),
    ),
    CommandSpec(
        name="test",
        group="quality",
        summary="Run fast unit or parallel integration test suites with clean buffered output",
        script="run_tests.py",
        usage="ngpowers test [--fast | --integration | --all] [--parallel [N]] [--list] [--json]",
        examples=(
            "ngpowers test --fast",
            "ngpowers test --all --parallel 4",
        ),
    ),

    # ------------------------------------------------------------------
    # security
    # ------------------------------------------------------------------
    CommandSpec(
        name="security-scan",
        group="security",
        summary="Run CISO OWASP Top 10:2026 static and dependency security scan",
        script="security_owasp_scan.py",
        aliases=("owasp-scan", "security-owasp-scan"),
        examples=(
            "ngpowers security-scan --dir . --json",
            "ngpowers security-scan --help",
        ),
        common=True,
    ),
    CommandSpec(
        name="triage-security",
        group="security",
        summary="Orchestrate multi-scanner security triage and tool checks",
        script="triage_security.py",
        examples=(
            "ngpowers triage-security check-tools",
            "ngpowers triage-security --help",
        ),
    ),
    CommandSpec(
        name="security-surface",
        group="security",
        summary="Map application attack surface, entry points, and risk diff",
        script="security_surface_mapper.py",
        examples=("ngpowers security-surface --dir . --json",),
    ),
    CommandSpec(
        name="validate-security-audit",
        group="security",
        summary="Verify security audit reports against anti-rubber-stamp CISO gates",
        script="validate_security_audit.py",
        examples=("ngpowers validate-security-audit --help",),
    ),
    CommandSpec(
        name="skill-audit",
        group="security",
        summary="Audit NGPowers skills for prompt injection, security, and quality",
        script="skill_audit.py",
        aliases=("audit-skills",),
        examples=("ngpowers skill-audit --root . --scanners native --json",),
    ),

    # ------------------------------------------------------------------
    # ops
    # ------------------------------------------------------------------
    CommandSpec(
        name="pslc",
        group="ops",
        summary="Run AI-PSLC Day-0 onboarding, completeness checks, and doctor",
        script="pslc_onboard.py",
        aliases=("pslc-onboard", "pslc-doctor"),
        examples=(
            "ngpowers pslc doctor",
            "ngpowers pslc onboard --apply",
        ),
    ),
    CommandSpec(
        name="incident",
        group="ops",
        summary="Manage Day-2 incident lifecycle FSM and problem records",
        script="incident_manager.py",
        aliases=("problem",),
        examples=("ngpowers incident --help",),
    ),
    CommandSpec(
        name="runbook",
        group="ops",
        summary="Execute and verify declarative YAML operational runbooks",
        script="runbook_engine.py",
        examples=("ngpowers runbook --help",),
    ),
    CommandSpec(
        name="change",
        group="ops",
        summary="Assess Day-1 pre-deploy change risk and post-deploy verification",
        script="change_risk.py",
        examples=("ngpowers change --help",),
    ),
    CommandSpec(
        name="service",
        group="ops",
        summary="Manage Day-0 and Day-N service catalog and lifecycle metadata",
        script="service_lifecycle.py",
        examples=("ngpowers service --help",),
    ),
    CommandSpec(
        name="ops-triage",
        group="ops",
        summary="Compress multi-source operational signals for fast incident triage",
        script="ops_triage.py",
        examples=("ngpowers ops-triage --help",),
    ),
    CommandSpec(
        name="drill",
        group="ops",
        summary="Track game-day resilience drills and skill retention checks",
        script="drill_tracker.py",
        examples=("ngpowers drill --help",),
    ),
    CommandSpec(
        name="knowledge",
        group="ops",
        summary="Query and update the operational knowledge mesh",
        script="knowledge_mesh.py",
        examples=("ngpowers knowledge --help",),
    ),
    CommandSpec(
        name="bridge",
        group="ops",
        summary="Bridge findings and tasks bidirectionally between PDLC and AI-PSLC",
        script="pslc_bridge.py",
        aliases=("pslc-bridge",),
        examples=("ngpowers bridge --help",),
    ),

    # ------------------------------------------------------------------
    # observability
    # ------------------------------------------------------------------
    CommandSpec(
        name="events",
        group="observability",
        summary="Inspect, query, and manage episodic operational events",
        script="event_cli.py",
        examples=("ngpowers events --help",),
        common=True,
    ),
    CommandSpec(
        name="daemon",
        group="observability",
        summary="Run the local or team event reconciliation daemon",
        script="event_daemon.py",
        examples=("ngpowers daemon --help",),
    ),
    CommandSpec(
        name="event-dashboard",
        group="observability",
        summary="Launch the local web cockpit for events and operational state",
        script="event_dashboard.py",
        examples=("ngpowers event-dashboard --help",),
    ),
    CommandSpec(
        name="event-doctor",
        group="observability",
        summary="Audit episodic event store health and deduplication status",
        script="event_doctor.py",
        examples=("ngpowers event-doctor --help",),
    ),
    CommandSpec(
        name="observe",
        group="observability",
        summary="Fetch read-only signals from configured observability connectors",
        script="observability_connectors.py",
        aliases=("signals",),
        examples=("ngpowers observe --help",),
    ),
    CommandSpec(
        name="metrics",
        group="observability",
        summary="Export DORA, SDD coverage, delegation ROI, and CLI friction metrics",
        script="metrics_exporter.py",
        examples=(
            "ngpowers metrics export --json",
            "ngpowers metrics export --format html --output metrics.html",
            "ngpowers metrics export --format otel --json",
        ),
    ),
    CommandSpec(
        name="telemetry",
        group="observability",
        summary="Inspect OpenTelemetry-compatible agent execution spans",
        script="agent_telemetry.py",
        aliases=("agent-telemetry",),
        examples=("ngpowers telemetry --help",),
    ),

    # ------------------------------------------------------------------
    # context
    # ------------------------------------------------------------------
    CommandSpec(
        name="code-map",
        group="context",
        summary="Generate compact AST symbol maps and repository skeletons",
        script="repo_skeletonizer.py",
        aliases=("skeleton", "compact-code", "repo-skeletonizer"),
        examples=("ngpowers code-map --help",),
    ),
    CommandSpec(
        name="context-slice",
        group="context",
        summary="Slice wave-relevant codebase context for token efficiency",
        script="context_slice.py",
        examples=("ngpowers context-slice --help",),
    ),
    CommandSpec(
        name="compact-context",
        group="context",
        summary="Summarize source files via AST to minimize prompt tokens",
        script="compact_code_context.py",
        examples=("ngpowers compact-context --help",),
    ),
    CommandSpec(
        name="context-audit",
        group="context",
        summary="Audit Turn-0 context budget and prune bloated instruction files",
        script="context_audit.py",
        aliases=("prune-context",),
        examples=("ngpowers context-audit --dir . --json",),
    ),
    CommandSpec(
        name="token-budget",
        group="context",
        summary="Track phase token budgets and circuit-breaker thresholds",
        script="track_token_budget.py",
        aliases=("track-token-budget",),
        examples=("ngpowers token-budget --help",),
    ),
    CommandSpec(
        name="memory-bank",
        group="context",
        summary="Manage persistent cross-session project memory bank entries",
        script="memory_bank.py",
        examples=("ngpowers memory-bank --help",),
    ),
    CommandSpec(
        name="ontology",
        group="context",
        summary="Validate and query the local domain ontology graph",
        script="semantic_context.py",
        examples=("ngpowers ontology --help",),
    ),
    CommandSpec(
        name="learn-context",
        group="context",
        summary="Extract compact retrospective learning signals from completed work",
        script="learn_context.py",
        examples=("ngpowers learn-context --help",),
    ),
    CommandSpec(
        name="scratchpad",
        group="context",
        summary="Manage episodic agent scratchpad notes and context compaction",
        script="scratchpad_manager.py",
        aliases=("scratchpad-manager",),
        examples=("ngpowers scratchpad --help",),
    ),

    # ------------------------------------------------------------------
    # internal
    # ------------------------------------------------------------------
    CommandSpec(
        name="validate-purpose",
        group="internal",
        summary="Validate Phase 0 purpose artifact structure and completeness",
        script="validate_purpose.py",
    ),
    CommandSpec(
        name="validate-prd",
        group="internal",
        summary="Validate Phase 1 PRD artifact requirements and acceptance criteria",
        script="validate_prd.py",
    ),
    CommandSpec(
        name="validate-plan",
        group="internal",
        summary="Validate Phase 2 implementation plan and task breakdown",
        script="validate_plan.py",
    ),
    CommandSpec(
        name="validate-coder",
        group="internal",
        summary="Validate Phase 3 implementation deliverables and git state",
        script="validate_coder.py",
    ),
    CommandSpec(
        name="validate-verify",
        group="internal",
        summary="Validate Phase 4 verification report and walkthrough gate",
        script="validate_verify.py",
    ),
    CommandSpec(
        name="hydrate",
        group="internal",
        summary="Hydrate deterministic task and session context for agent turns",
        script="hydrate_state.py",
        aliases=("hydrate-state",),
    ),
    CommandSpec(
        name="agy-hooks",
        group="internal",
        summary="Execute deterministic lifecycle hook handlers for Antigravity, Claude Code, and Cursor",
        script="agy_hooks.py",
        usage="ngpowers agy-hooks --format <antigravity|claude|cursor> --event <SessionStart|PreToolUse|PostToolUse|Stop>",
        examples=(
            "ngpowers agy-hooks --format antigravity --event SessionStart",
            "ngpowers agy-hooks --format claude --event PreToolUse",
            "ngpowers agy-hooks --format cursor --event PreToolUse",
        ),
    ),
    CommandSpec(
        name="hygiene",
        group="internal",
        summary="Rotate framework logs and clean stale workspace artifacts",
        script="hygiene.py",
    ),
    CommandSpec(
        name="self-heal",
        group="internal",
        summary="Run bounded self-healing auto-fix loop for failing checks",
        script="self_heal_loop.py",
    ),
    CommandSpec(
        name="self-heal-runner",
        group="internal",
        summary="Run compact self-healing test runner with failure extraction",
        script="self_heal_runner.py",
    ),
    CommandSpec(
        name="run-compact",
        group="internal",
        summary="Wrap subprocess commands with token-efficient output compaction",
        script="run_compact.py",
    ),
    CommandSpec(
        name="with-server",
        group="internal",
        summary="Manage background server lifecycles during QA and E2E runs",
        script="with_server.py",
    ),
    CommandSpec(
        name="harness-eval",
        group="internal",
        summary="Run NGPowers harness self-tests and project evaluation suite",
        script="harness_eval.py",
        aliases=("harness-selftest",),
    ),
    CommandSpec(
        name="init-skill",
        group="internal",
        summary="Scaffold a new NGPowers skill directory and metadata template",
        script="init_skill.py",
    ),
    CommandSpec(
        name="package-skill",
        group="internal",
        summary="Package a validated NGPowers skill for distribution",
        script="package_skill.py",
    ),
    CommandSpec(
        name="quick-validate",
        group="internal",
        summary="Run quick structural validation on a skill directory",
        script="quick_validate.py",
    ),
)


_GROUP_BY_ID: Dict[str, GroupSpec] = {g.id: g for g in GROUPS}
_GROUP_BY_ALIAS: Dict[str, GroupSpec] = {}
for _g in GROUPS:
    _GROUP_BY_ALIAS[_g.id] = _g
    for _alias in _g.aliases:
        _GROUP_BY_ALIAS[_alias] = _g

_CMD_BY_NAME: Dict[str, CommandSpec] = {}
for _cmd in COMMANDS:
    _CMD_BY_NAME[_cmd.name] = _cmd
    for _alias in _cmd.aliases:
        _CMD_BY_NAME[_alias] = _cmd


def get_command_spec(name: str) -> Optional[CommandSpec]:
    """Return the CommandSpec for a canonical command name or alias."""
    return _CMD_BY_NAME.get((name or "").strip().lower())


def get_group_spec(name: str, allow_aliases: bool = True) -> Optional[GroupSpec]:
    """Return the GroupSpec for a group id or optional group alias."""
    key = (name or "").strip().lower()
    if allow_aliases:
        return _GROUP_BY_ALIAS.get(key)
    return _GROUP_BY_ID.get(key)


def commands_in_group(group_id: str) -> List[CommandSpec]:
    """Return all canonical CommandSpecs belonging to a group in catalog order."""
    return [c for c in COMMANDS if c.group == group_id]


def common_commands() -> List[CommandSpec]:
    """Return the curated list of high-frequency daily commands."""
    return [c for c in COMMANDS if c.common]


def search_commands(query: str) -> List[CommandSpec]:
    """Search canonical commands by substring across name, aliases, group, and descriptions."""
    q = (query or "").strip().lower()
    if not q:
        return []
    matches: List[CommandSpec] = []
    for cmd in COMMANDS:
        haystack = " ".join((
            cmd.name,
            " ".join(cmd.aliases),
            cmd.group,
            cmd.summary,
            cmd.details,
        )).lower()
        if q in haystack:
            matches.append(cmd)
    return matches


def suggest_names(query: str, include_groups: bool = False, limit: int = 5) -> List[str]:
    """Return close command (and optionally group) matches for typo recovery."""
    q = (query or "").strip().lower()
    if not q:
        return []
    pool = set(_CMD_BY_NAME.keys())
    if include_groups:
        pool.update(_GROUP_BY_ALIAS.keys())
    return get_close_matches(q, sorted(pool), n=limit, cutoff=0.5)


def render_main_help(
    version: str,
    project_root: str,
    is_configured: bool,
    project_name: str = "",
) -> str:
    """Render concise progressive top-level CLI help that fits within a single terminal screen."""
    lines: List[str] = [
        f"NGPowers CLI v{version} — Modular PDLC, AI-PSLC & Multi-Agent SDLC Orchestration",
    ]
    if is_configured:
        label = project_name or project_root
        lines.append(f"Project: {label} ({project_root}) | Run 'ngpowers doctor' to verify health")
    else:
        lines.append(f"Directory: {project_root} (not initialized) | Run 'ngpowers init' to get started")

    lines.extend([
        "",
        "Usage:",
        "  ngpowers <command> [args...]",
        "  ngpowers help <command | group>",
        "",
        "Common Commands:",
    ])
    for cmd in common_commands():
        lines.append(f"  {cmd.name:<15s}{cmd.summary}")

    lines.extend(["", "Command Groups:"])
    for grp in GROUPS:
        count = len(commands_in_group(grp.id))
        lines.append(f"  {grp.id:<15s}{grp.summary} ({count})")

    lines.extend([
        "",
        "Global Options:",
        "  -h, --help         Show this summary",
        "      --help-all     Show all commands grouped by category",
        "  -V, --version      Show CLI version",
        "",
        "Run 'ngpowers help <group>' to browse a category, or 'ngpowers help <command>' for details.",
        "Run 'ngpowers help --search <keyword>' to find commands by topic.",
    ])
    return "\n".join(lines)


def _format_command_line(cmd: CommandSpec, width: int = 24) -> str:
    alias_note = f" (aliases: {', '.join(cmd.aliases)})" if cmd.aliases else ""
    return f"  {cmd.name:<{width}s}{cmd.summary}{alias_note}"


def render_group_help(group: GroupSpec) -> str:
    """Render detailed help for a single command group."""
    cmds = commands_in_group(group.id)
    alias_str = f" (aliases: {', '.join(group.aliases)})" if group.aliases else ""
    lines: List[str] = [
        f"{group.title} [{group.id}]{alias_str}",
        f"  {group.summary}",
        "",
        f"Commands ({len(cmds)}):",
    ]
    for cmd in cmds:
        lines.append(_format_command_line(cmd))

    examples: List[str] = []
    for cmd in cmds:
        for ex in cmd.examples:
            if ex not in examples:
                examples.append(ex)
            if len(examples) >= 4:
                break
        if len(examples) >= 4:
            break

    if examples:
        lines.extend(["", "Examples:"])
        for ex in examples:
            lines.append(f"  {ex}")

    lines.extend([
        "",
        "Run 'ngpowers help <command>' or 'ngpowers <command> --help' for command options.",
    ])
    return "\n".join(lines)


def render_all_help(version: str) -> str:
    """Render the complete command reference grouped by category without duplicates."""
    lines: List[str] = [
        f"NGPowers CLI v{version} — All Commands ({len(COMMANDS)} canonical commands)",
        "",
        "Usage:",
        "  ngpowers <command> [args...]",
        "  ngpowers help <command | group>",
    ]
    for grp in GROUPS:
        cmds = commands_in_group(grp.id)
        lines.extend(["", f"{grp.title} ({grp.id}):"])
        for cmd in cmds:
            lines.append(_format_command_line(cmd))
    lines.extend([
        "",
        "Run 'ngpowers help <command>' or 'ngpowers <command> --help' for full flags and examples.",
    ])
    return "\n".join(lines)


def render_command_header(spec: CommandSpec, invoked_as: Optional[str] = None) -> str:
    """Render structured header metadata (summary, group, aliases, usage, examples) for one command."""
    grp = _GROUP_BY_ID.get(spec.group)
    grp_label = f"{grp.id} ({grp.title})" if grp else spec.group
    lines: List[str] = [
        f"ngpowers {spec.name} — {spec.summary}",
        f"Group: {grp_label}",
    ]
    if spec.aliases:
        lines.append(f"Aliases: {', '.join(spec.aliases)}")
    if invoked_as and invoked_as != spec.name:
        lines.append(f"Invoked via alias: {invoked_as}")
    if spec.usage:
        lines.extend(["", "Usage:", f"  {spec.usage}"])
    if spec.details:
        lines.extend(["", spec.details])
    if spec.examples:
        lines.extend(["", "Examples:"])
        for ex in spec.examples:
            lines.append(f"  {ex}")
    return "\n".join(lines)


def render_search_results(query: str, matches: List[CommandSpec]) -> str:
    """Render formatted results for `ngpowers help --search <keyword>`."""
    if not matches:
        lines = [f"No commands matched '{query}'."]
        close = suggest_names(query, include_groups=True)
        if close:
            lines.append(f"Did you mean: {', '.join(close)}?")
        lines.append("Run 'ngpowers --help-all' to browse all commands.")
        return "\n".join(lines)

    lines = [f"Commands matching '{query}' ({len(matches)}):"]
    for cmd in matches:
        alias_note = f" (aliases: {', '.join(cmd.aliases)})" if cmd.aliases else ""
        lines.append(f"  [{cmd.group}] {cmd.name:<22s}{cmd.summary}{alias_note}")
    lines.extend(["", "Run 'ngpowers help <command>' for options and examples."])
    return "\n".join(lines)

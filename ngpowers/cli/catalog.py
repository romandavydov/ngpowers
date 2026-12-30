#!/usr/bin/env python3
"""
cli_catalog.py - Single Source of Truth (SSOT) for NGPowers CLI groups, commands,
descriptions, examples, search, typo suggestions, and progressive-disclosure help rendering.
"""

from dataclasses import dataclass
from difflib import get_close_matches
from typing import Dict, List, Optional, Sequence, Tuple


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
    module: Optional[str] = None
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
        module="ngpowers.cli.installer",
        usage="ngpowers init [--dir DIR] [--env IDE...] [--preset PRESET] [--scope project|global] [--lang en|ru] [--template-pack NAME] [--non-interactive]",
        examples=(
            "ngpowers init",
            "ngpowers init --lang ru --dir ./my-app --env cursor antigravity",
            "ngpowers init --template-pack team-pack --non-interactive",
        ),
        common=True,
    ),
    CommandSpec(
        name="install",
        group="setup",
        summary="Install NGPowers links, skills, rules, and CLI into a project",
        module="ngpowers.cli.installer",
        usage="ngpowers install [--dir DIR] [--env IDE...] [--preset PRESET] [--scope project|global] [--mcp-mode off|resources|bridge] [--lang en|ru] [--template-pack NAME] [--non-interactive]",
        examples=(
            "ngpowers install --dir . --env antigravity --mcp-mode off",
            "ngpowers install --dir . --env antigravity --mcp-mode resources",
            "ngpowers install --dir . --env cursor claude gigacode --non-interactive",
            "ngpowers install --preset pdlc-standard --non-interactive",
        ),
        common=True,
    ),
    CommandSpec(
        name="update",
        group="setup",
        summary="Refresh NGPowers directory links, hooks, and config schema",
        module="ngpowers.cli.installer",
        usage="ngpowers update [--dir DIR] [--env IDE...] [--preset PRESET] [--check-update] [--quiet] [--json]",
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
        module="ngpowers.cli.installer",
        usage="ngpowers uninstall [--dir DIR] [--json]",
        examples=("ngpowers uninstall --dir .",),
    ),
    CommandSpec(
        name="reconfigure",
        group="setup",
        summary="Reconfigure IDE integrations, preset, and governance options",
        module="ngpowers.cli.installer",
        usage="ngpowers reconfigure [--dir DIR] [--preset PRESET] [--env IDE...] [--scope project|global] [--mcp-mode off|resources|bridge] [--events on|off] [--board on|off] [--lang en|ru] [--template-pack NAME]",
        examples=(
            "ngpowers reconfigure --preset e2e-strict",
            "ngpowers reconfigure --dir . --env cursor antigravity --mcp-mode resources --non-interactive",
        ),
    ),
    CommandSpec(
        name="templates",
        group="setup",
        summary="List, fork, switch, and validate EN/RU or custom template packs",
        module="ngpowers.cli.templates_cli",
        aliases=("tpl", "template-packs"),
        usage="ngpowers templates <list|show|fork|use|validate> [OPTIONS]",
        examples=(
            "ngpowers templates list",
            "ngpowers templates fork en team-pack --scope global",
            "ngpowers templates use team-pack",
            "ngpowers templates validate",
        ),
    ),
    CommandSpec(
        name="doctor",
        group="setup",
        summary="Verify environment health, DB isolation, and readiness",
        usage="ngpowers doctor [--dir DIR] [--target DIR] [--fix] [--qa] [--json]",
        details=(
            "Options:\n"
            "  --dir, --target DIR      Target project directory (defaults to detected root)\n"
            "  --fix, --migrate-config  Auto-migrate missing config schema sections and initialize DB\n"
            "  --qa                     Check QA E2E testing tiers, mutation engines, and pre-commit readiness only\n"
            "  --json                   Output structured diagnostic report as JSON\n"
            "  -h, --help               Show this help message"
        ),
        examples=(
            "ngpowers doctor",
            "ngpowers doctor --fix",
            "ngpowers doctor --qa --json",
            "ngpowers doctor --dir ./my-app --json",
        ),
        common=True,
    ),
    CommandSpec(
        name="profile",
        group="setup",
        summary="Manage modular capability profiles, presets, and stack detection",
        module="ngpowers.cli.profile_manager",
        examples=(
            "ngpowers profile detect --json",
            "ngpowers profile show --json",
            "ngpowers profile apply-preset pdlc-standard",
        ),
    ),
    CommandSpec(
        name="config",
        group="setup",
        summary="Inspect or update project and global configuration values",
        module="ngpowers.core.config",
        aliases=("load-config",),
        usage="ngpowers config [show|get|set] [KEY] [VALUE] [--global] [--dir DIR] [--json]",
        examples=(
            "ngpowers config show --json",
            "ngpowers config set telemetry.remote_enabled false",
            "ngpowers config set telemetry.enabled false --global",
            "ngpowers config set network.mirror ru --global",
        ),
    ),
    CommandSpec(
        name="network",
        group="setup",
        summary="Inspect mirror failover state, resolve endpoints, and probe health",
        module="ngpowers.cli.network_cli",
        aliases=("mirror",),
        usage="ngpowers network <status|resolve|probe|reset|flush> [--json]",
        examples=(
            "ngpowers network status --json",
            "ngpowers network resolve --service telemetry --json",
            "ngpowers network probe --json",
        ),
        common=False,
    ),
    CommandSpec(
        name="hooks",
        group="setup",
        summary="Install or update managed Git hooks in a repository",
        module="ngpowers.cli.hooks",
        aliases=("setup-hooks",),
        examples=(
            "ngpowers hooks",
            "ngpowers hooks --with-pre-push",
        ),
    ),
    CommandSpec(
        name="mcp",
        group="setup",
        summary="Run optional NGPowers MCP 2.0 server (off, read-only resources, or CLI bridge)",
        module="ngpowers.mcp.server",
        aliases=("mcp-server",),
        usage="ngpowers mcp [--mode off|resources|bridge]",
        examples=(
            "ngpowers mcp --help",
            "ngpowers mcp --mode resources",
            "ngpowers mcp --mode bridge",
        ),
    ),
    CommandSpec(
        name="version",
        group="setup",
        summary="Show or bump the NGPowers framework SSOT version",
        usage="ngpowers version [--bump X.Y.Z] [--json]",
        details=(
            "Options:\n"
            "  --bump X.Y.Z          Bump SemVer across VERSION, plugin.json, README/docs EN+RU, bug_report.yml, and golden fixtures\n"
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
            "ngpowers run diagnose_sdlc --json",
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
        module="ngpowers.sdlc.backlog_engine",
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
        module="ngpowers.sdlc.flow_engine",
        examples=(
            "ngpowers flow start --flow lite --task TASK-101 --json",
            "ngpowers flow next --task TASK-101 --json",
            "ngpowers flow advance --task TASK-101 --summary \"Step done\" --json",
        ),
        common=True,
    ),
    CommandSpec(
        name="dispatch",
        group="sdlc",
        summary="Prepare, complete, audit scope, and measure subagent handoffs",
        module="ngpowers.sdlc.handoff_dispatcher",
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
        module="ngpowers.core.task_lifecycle",
        examples=(
            "ngpowers task-lifecycle status TASK-101 --json",
            "ngpowers task-lifecycle --help",
        ),
    ),
    CommandSpec(
        name="begin-task",
        group="sdlc",
        summary="Initialize or resume an SDLC task with unified context and AST skeleton",
        module="ngpowers.sdlc.begin_task",
        examples=(
            "ngpowers begin-task --task TASK-101 --service backend --json",
        ),
    ),
    CommandSpec(
        name="checkpoint",
        group="sdlc",
        summary="Run atomic dev checkpoint (fast-lint, scratchpad update, FSM transition)",
        module="ngpowers.sdlc.checkpoint",
        examples=(
            "ngpowers checkpoint --task TASK-101 --file src/app.py --add-fact \"Tests green\" --json",
        ),
    ),
    CommandSpec(
        name="db",
        group="sdlc",
        summary="Query and manage project SQLite state DB, transitions, and event outbox",
        module="ngpowers.core.state_db",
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
        summary="Create, inspect, stop services, and clean up isolated Git task worktrees",
        module="ngpowers.sdlc.worktree",
        aliases=("manage-worktree",),
        examples=(
            "ngpowers worktree --help",
            "ngpowers worktree spawn feat/TASK-101 --task-id TASK-101 --base-ref main",
            "ngpowers worktree merge-streams --task TASK-101 --json",
            "ngpowers worktree merge-wave --tasks TASK-101,TASK-102 --local-merge --json",
            "ngpowers worktree stop feat/TASK-101 --json",
        ),
    ),
    CommandSpec(
        name="worktree-dashboard",
        group="sdlc",
        summary="Render progress matrix and status across active Git worktrees",
        module="ngpowers.sdlc.worktree_dashboard",
        examples=(
            "ngpowers worktree-dashboard --json",
            "ngpowers worktree-dashboard --watch --interval 3",
        ),
    ),
    CommandSpec(
        name="archive",
        group="sdlc",
        summary="Archive completed task artifacts and finalize task state",
        module="ngpowers.sdlc.archive_task",
        aliases=("archive-task",),
        examples=(
            "ngpowers archive TASK-101 --json",
            "ngpowers archive TASK-101 --local-merge --json",
        ),
    ),
    CommandSpec(
        name="fast-track",
        group="sdlc",
        summary="Execute the fast-track micro-change protocol for trivial edits",
        module="ngpowers.sdlc.fast_track_change",
        examples=(
            "ngpowers fast-track --action start --desc \"Fix typo\" --file src/app.py --task FAST-101 --json",
            "ngpowers fast-track --action close --task FAST-101 [--repo-dir web-ui] --json",
        ),
    ),
    CommandSpec(
        name="hotfix",
        group="sdlc",
        summary="Run emergency bugfix gate with automatic postmortem scaffolding",
        module="ngpowers.sdlc.hotfix_gate",
        examples=(
            "ngpowers hotfix --action start --desc \"Fix null guard\" --task HOTFIX-101 [--repo-dir web-ui] --json",
            "ngpowers hotfix --action close --task HOTFIX-101 --test-cmd \"pytest\" --root-cause \"...\" --resolution \"...\" --json",
        ),
    ),
    CommandSpec(
        name="epic-plan",
        group="sdlc",
        summary="Plan parallel wave batches and run pre-flight readiness checks",
        module="ngpowers.sdlc.preflight_run",
        aliases=("run-preflight",),
        examples=(
            "ngpowers epic-plan --epic EPIC-1 --json",
            "ngpowers epic-plan --task TASK-101 --json",
        ),
    ),
    CommandSpec(
        name="portfolio",
        group="sdlc",
        summary="Aggregate multi-repo portfolio status, blockers, and delivery radar",
        module="ngpowers.ops.portfolio_radar",
        examples=(
            "ngpowers portfolio status --json",
            "ngpowers portfolio export --output portfolio.json",
        ),
    ),
    CommandSpec(
        name="detect-tracker",
        group="sdlc",
        summary="Auto-detect issue tracker prefixes from Git history and workspace",
        module="ngpowers.core.tracker_detector",
        examples=("ngpowers detect-tracker --help",),
    ),
    CommandSpec(
        name="diagnose",
        group="sdlc",
        summary="Diagnose stuck SDLC phases, gates, and workflow blockers",
        module="ngpowers.sdlc.diagnose_sdlc",
        aliases=("diagnose-sdlc",),
        usage="ngpowers diagnose [--dir DIR] [--task ID] [--stale-days N] [--db PATH] [--json] [--fix-all | --fix-task ID] [--force]",
        examples=(
            "ngpowers diagnose --json",
            "ngpowers diagnose --task TASK-105 --json",
            "ngpowers diagnose --fix-task TASK-105",
            "ngpowers diagnose --fix-all --force",
        ),
    ),
    CommandSpec(
        name="policy",
        group="sdlc",
        summary="Evaluate declarative governance policies and execution gates",
        module="ngpowers.core.policy_engine",
        examples=("ngpowers policy --stage verify --task TASK-101 --json",),
    ),
    CommandSpec(
        name="activate-subtask",
        group="sdlc",
        summary="Activate an epic subtask on demand with isolated tracking",
        module="ngpowers.sdlc.activate_subtask",
        aliases=("activate-task",),
        examples=(
            "ngpowers activate-subtask --task TASK-101 --json",
            "ngpowers activate-subtask --epic EPIC-1 --wave 1 --json",
        ),
    ),
    CommandSpec(
        name="board",
        group="sdlc",
        summary="Configure and manage the local Kanban board addon (beta)",
        module="ngpowers.board.cli",
        examples=(
            "ngpowers board init --port 27420 --mcp-app on",
            "ngpowers board up --background",
            "ngpowers board down",
            "ngpowers board status --json",
            "ngpowers board url",
            "ngpowers board url --no-token",
            "ngpowers board pickup CMD-12345678",
            "ngpowers board pickup CMD-12345678 --complete --task-status waiting_human",
        ),
    ),
    CommandSpec(
        name="prompt",
        group="sdlc",
        summary="Create, list, answer, cancel, or preview structured HITL and Context Brief prompts",
        module="ngpowers.board.cli",
        examples=(
            'ngpowers prompt create --task NGP-1 --kind gate_approval --payload-json \'{"title":"Approve plan"}\' --json',
            "ngpowers prompt list --status PENDING --json",
            "ngpowers prompt answer --id PRM-12345678 --decision approve --via cli",
            "ngpowers prompt cancel --id PRM-12345678 --json",
            "ngpowers prompt preview --task TASK-101 --json",
        ),
    ),

    # ------------------------------------------------------------------
    # specs
    # ------------------------------------------------------------------
    CommandSpec(
        name="status",
        group="specs",
        summary="Show pre-merge spec diff preview and cross-task batch status",
        module="ngpowers.specs.spec_diff",
        aliases=("spec-diff",),
        examples=("ngpowers status --help",),
        common=True,
    ),
    CommandSpec(
        name="validate-spec",
        group="specs",
        summary="Validate Living Specifications against strict SDD 2.0 rules",
        module="ngpowers.specs.validate_spec",
        examples=("ngpowers validate-spec --help",),
    ),
    CommandSpec(
        name="spec-store",
        group="specs",
        summary="Query the spec store registry and check capability conflicts",
        module="ngpowers.specs.spec_store",
        aliases=("store",),
        examples=("ngpowers spec-store --help",),
    ),
    CommandSpec(
        name="detect-drift",
        group="specs",
        summary="Detect architectural drift between code changes and living specs",
        module="ngpowers.specs.detect_spec_drift",
        aliases=("detect-spec-drift",),
        usage="ngpowers detect-drift [--dir DIR] [--task TASK_ID] [--component NAME] [--diff|--full] [--base REF] [--timeout SEC] [--db PATH] [--json]",
        examples=(
            "ngpowers detect-drift --dir . --json",
            "ngpowers detect-drift --task TASK-101 --diff --json",
        ),
    ),
    CommandSpec(
        name="traceability",
        group="specs",
        summary="Verify requirement-to-code-to-test traceability matrix and spec drift",
        module="ngpowers.specs.traceability_engine",
        aliases=("traceability-engine",),
        examples=("ngpowers traceability --help",),
    ),
    CommandSpec(
        name="sync-spec",
        group="specs",
        summary="Synchronize service living specifications with current repository state",
        module="ngpowers.specs.sync_service_spec",
        usage="ngpowers sync-spec (--task TASK_ID | --prd PATH) [--service DIR] [--strict] [--json]",
        examples=(
            "ngpowers sync-spec --task TASK-101 --service services/payments",
            "ngpowers sync-spec --prd docs/active/TASK-101_payments/prd.md --service services/payments",
        ),
    ),
    CommandSpec(
        name="sync-delta-spec",
        group="specs",
        summary="Consolidate task delta specs into the living baseline specification",
        module="ngpowers.specs.sync_delta_spec",
        examples=("ngpowers sync-delta-spec --help",),
    ),
    CommandSpec(
        name="reverse-spec",
        group="specs",
        summary="Reverse-engineer living specifications for brownfield codebases",
        module="ngpowers.specs.reverse_spec_gen",
        usage="ngpowers reverse-spec --dir DIR [--type service|frontend] [--lang en|ru] [--force] [--json]",
        examples=(
            "ngpowers reverse-spec --dir services/payments --type service --json",
            "ngpowers reverse-spec --dir apps/web --type frontend --force --json",
        ),
    ),
    CommandSpec(
        name="validate-api",
        group="specs",
        summary="Validate OpenAPI, Protobuf, and GraphQL contract diffs, lint, and route coverage",
        module="ngpowers.specs.validate_api_contract",
        aliases=("api-contract", "validate-api-contract"),
        examples=(
            "ngpowers validate-api --diff --strict --json",
            "ngpowers validate-api --diff --base main --json",
            "ngpowers validate-api --json",
        ),
    ),
    CommandSpec(
        name="validate-delta",
        group="specs",
        summary="Check task implementation for scope creep and delta compliance",
        module="ngpowers.specs.validate_delta_compliance",
        aliases=("validate-delta-compliance",),
        usage="ngpowers validate-delta --task TASK [--strict-files] [--json]",
        examples=(
            "ngpowers validate-delta --task TASK-101 --json",
            "ngpowers validate-delta --task TASK-101 --strict-files --json",
        ),
    ),

    # ------------------------------------------------------------------
    # quality
    # ------------------------------------------------------------------
    CommandSpec(
        name="audit",
        group="quality",
        summary="Run polyglot 7-pillar codebase and architecture audit",
        module="ngpowers.quality.codebase_audit",
        aliases=("codebase-audit",),
        usage="ngpowers audit [PATH] [--project-root DIR] [--stacks STACKS] [--output PATH] [--json]",
        examples=(
            "ngpowers audit --project-root . --json",
            "ngpowers audit --project-root . --output audit.md --json",
            "ngpowers audit --help",
        ),
        common=True,
    ),
    CommandSpec(
        name="fast-lint",
        group="quality",
        summary="Run low-overhead in-process linter on edited files",
        module="ngpowers.quality.fast_lint",
        aliases=("lint",),
        examples=("ngpowers lint --help",),
    ),
    CommandSpec(
        name="code-review",
        group="quality",
        summary="Run adversarial pre-merge code review checks",
        module="ngpowers.quality.run_code_review",
        aliases=("run-code-review",),
        usage="ngpowers code-review [--dir DIR | --repo-dir DIR] [--diff-target REF] [--staged] [--task TASK_ID] [--db PATH] [--strict] [--fail-on-empty] [--json]",
        examples=(
            "ngpowers code-review --diff-target main...HEAD --task TASK-101 --json",
            "ngpowers code-review --dir services/orders --diff-target main...HEAD --json",
            "ngpowers code-review --staged --strict",
            "ngpowers code-review --diff-target main...HEAD --fail-on-empty",
        ),
    ),
    CommandSpec(
        name="coverage",
        group="quality",
        summary="Enforce TDD and minimum test coverage gates",
        module="ngpowers.quality.enforce_test_coverage",
        aliases=("enforce-coverage", "enforce-test-coverage"),
        examples=(
            "ngpowers coverage --task TASK-101 --no-run --json",
            "ngpowers coverage --help",
        ),
    ),
    CommandSpec(
        name="mutate",
        group="quality",
        summary="Run diff/baseline mutation testing (Python AST + Rust/Go/TS/C#)",
        module="ngpowers.quality.mutation_runner",
        aliases=("mutation-test",),
        examples=("ngpowers mutate --help",),
    ),
    CommandSpec(
        name="test-honesty",
        group="quality",
        summary="Detect fake assertions, mocked-out tests, and coverage theater",
        module="ngpowers.quality.validate_test_honesty",
        usage="ngpowers test-honesty [--dir DIR] [--task TASK_ID] [--diff|--full] [--base REF] [--db PATH] [--exclude PAT] [--report-only] [--json]",
        examples=(
            "ngpowers test-honesty --dir . --json",
            "ngpowers test-honesty --task TASK-101 --json",
        ),
    ),
    CommandSpec(
        name="qa-verdict",
        group="quality",
        summary="Aggregate QA gates into a compact handoff verdict and walkthrough metrics",
        module="ngpowers.quality.qa_verdict",
        examples=("ngpowers qa-verdict --task TASK-1 --write --json",),
    ),
    CommandSpec(
        name="e2e-gen",
        group="quality",
        summary="Generate Playwright E2E and integration test stubs",
        module="ngpowers.quality.e2e_generator",
        examples=("ngpowers e2e-gen --help",),
    ),
    CommandSpec(
        name="pre-commit-gate",
        group="quality",
        summary="Run deterministic pre-commit quality and policy gates",
        module="ngpowers.quality.pre_commit_gate",
        examples=("ngpowers pre-commit-gate --help",),
    ),
    CommandSpec(
        name="pre-push-gate",
        group="quality",
        summary="Run deterministic component DoD checks (build, lint, test) before git push",
        module="ngpowers.quality.pre_push_gate",
        aliases=("dod-gate",),
        usage="ngpowers pre-push-gate [--dir DIR] [--project-root DIR] [--component NAME] [--stages LIST] [--dry-run] [--json]",
        examples=(
            "ngpowers pre-push-gate",
            "ngpowers pre-push-gate --dir services/orders --dry-run",
            "ngpowers dod-gate --json",
        ),
    ),
    CommandSpec(
        name="impact-analyzer",
        group="quality",
        summary="Analyze monorepo blast radius and cross-service impact",
        module="ngpowers.sdlc.impact_analyzer",
        examples=("ngpowers impact-analyzer --help",),
    ),
    CommandSpec(
        name="refactor-impact",
        group="quality",
        summary="Analyze symbol blast radius before refactoring",
        module="ngpowers.sdlc.check_refactor_impact",
        aliases=("check-refactor-impact",),
        examples=("ngpowers refactor-impact --help",),
    ),
    CommandSpec(
        name="check-doc-slop",
        group="quality",
        summary="Detect documentation fluff, broken claims, and EN/RU parity drift",
        module="ngpowers.specs.check_doc_slop",
        aliases=("deslop", "doc-craft"),
        usage="ngpowers check-doc-slop [--file PATH | --dir DIR | --parity | --fact-lock BEFORE AFTER] [--mode off|advisory|strict] [--json]",
        examples=(
            "ngpowers deslop docs/ --json",
            "ngpowers check-doc-slop --parity --json",
            "ngpowers check-doc-slop --fact-lock before.md after.md --json",
        ),
    ),
    CommandSpec(
        name="triage-go",
        group="quality",
        summary="Run token-efficient Go build, vet, and test triage",
        module="ngpowers.quality.triage_go",
        usage="ngpowers triage-go <build|lint|test> [--dir DIR] [--with-coverage] [-- extra_args...]",
        examples=(
            "ngpowers triage-go build --dir services/orders",
            "ngpowers triage-go test --with-coverage -- -race -shuffle=on ./...",
            "ngpowers triage-go --help",
        ),
    ),
    CommandSpec(
        name="triage-rust",
        group="quality",
        summary="Run token-efficient Rust / Cargo build, clippy, and test triage",
        module="ngpowers.quality.triage_rust",
        usage="ngpowers triage-rust <check|build|lint|test> [--dir DIR] [--with-coverage] [extra_args...]",
        examples=(
            "ngpowers triage-rust check --dir crates/orders",
            "ngpowers triage-rust lint",
            "ngpowers triage-rust test --with-coverage",
            "ngpowers triage-rust test -- -p domain-core",
        ),
    ),
    CommandSpec(
        name="triage-csharp",
        group="quality",
        summary="Run token-efficient C# / .NET / Roslyn build and test triage",
        module="ngpowers.quality.triage_csharp",
        aliases=("triage-dotnet",),
        usage="ngpowers triage-csharp <check|build|lint|test> [--dir DIR] [--with-coverage] [extra_args...]",
        examples=(
            "ngpowers triage-csharp build --dir services/billing",
            "ngpowers triage-csharp test --with-coverage",
            "ngpowers triage-csharp --help",
        ),
    ),
    CommandSpec(
        name="triage-python",
        group="quality",
        summary="Run token-efficient Python lint, typecheck, and test triage",
        module="ngpowers.quality.triage_python",
        aliases=("triage-py",),
        usage="ngpowers triage-python <check|lint|format|test> [--dir DIR] [--with-coverage] [--runner auto|pytest|unittest] [extra_args...]",
        examples=(
            "ngpowers triage-python lint --dir services/api",
            "ngpowers triage-python format",
            "ngpowers triage-python check",
            "ngpowers triage-python test --with-coverage",
        ),
    ),
    CommandSpec(
        name="triage-frontend",
        group="quality",
        summary="Run token-efficient frontend build, typecheck, lint, and test triage",
        module="ngpowers.quality.triage_frontend",
        usage="ngpowers triage-frontend <build|typecheck|lint|test> [--dir DIR] [--cwd DIR] [--pm auto|npm|pnpm|yarn|bun] [-- extra_args...]",
        examples=(
            "ngpowers triage-frontend build",
            "ngpowers triage-frontend typecheck --cwd apps/web",
            "ngpowers triage-frontend lint --dir apps/web",
            "ngpowers triage-frontend test -- --run",
        ),
    ),
    CommandSpec(
        name="triage-db",
        group="quality",
        summary="Run database migration, schema, and SQL hygiene triage",
        module="ngpowers.quality.triage_db",
        usage="ngpowers triage-db [target_dir] [--dir DIR] [--dialect auto|postgres|mysql|sqlite|clickhouse] [--fail-on-empty] [--json]",
        examples=(
            "ngpowers triage-db .",
            "ngpowers triage-db db/migrations --dialect postgres --fail-on-empty",
            "ngpowers triage-db --help",
        ),
    ),
    CommandSpec(
        name="triage-qa",
        group="quality",
        summary="Run QA suite triage and compact test failure diagnostics",
        module="ngpowers.quality.triage_qa",
        examples=("ngpowers triage-qa --help",),
    ),
    CommandSpec(
        name="test",
        group="quality",
        summary="Run the framework test suite from an NGPowers source checkout",
        module="ngpowers.cli.run_tests",
        usage="ngpowers test [--fast | --integration | --all] [--parallel [N]] [-v | --verbose] [--list] [--json]",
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
        summary="Run CISO OWASP Top 10:2025 static and dependency security scan",
        module="ngpowers.security.owasp_scan",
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
        module="ngpowers.quality.triage_security",
        usage="ngpowers triage-security [auto|check-tools|owasp-scan|semgrep|gitleaks|gitleaks-git|osv-scanner|trivy|gosec|govulncheck|npm-audit|pnpm-audit|yarn-audit|...] [--dir DIR] [--task TASK_ID] [--diff-only] [--strictness maximum|balanced|minimal] [--semgrep-config CONFIG] [--timeout SEC] [--total-timeout SEC] [--offline] [--db PATH] [--json]",
        examples=(
            "ngpowers triage-security auto --dir . --json",
            "ngpowers triage-security auto --task TASK-101 --diff-only --json",
            "ngpowers triage-security check-tools --dir . --json",
            "ngpowers triage-security pnpm-audit --json",
            "ngpowers triage-security --help",
        ),
    ),
    CommandSpec(
        name="security-surface",
        group="security",
        summary="Map application attack surface, entry points, and risk diff",
        module="ngpowers.security.surface_mapper",
        examples=("ngpowers security-surface --dir . --json",),
    ),
    CommandSpec(
        name="validate-security-audit",
        group="security",
        summary="Verify security audit reports against anti-rubber-stamp CISO gates",
        module="ngpowers.security.validate_audit",
        examples=("ngpowers validate-security-audit --help",),
    ),
    CommandSpec(
        name="skill-audit",
        group="security",
        summary="Audit NGPowers skills for prompt injection, security, and quality",
        module="ngpowers.security.skill_audit",
        aliases=("audit-skills",),
        examples=(
            "ngpowers skill-audit --root . --scanners native --json",
            "ngpowers skill-audit --fail-on low --fail-on-stale-baseline",
        ),
    ),

    # ------------------------------------------------------------------
    # ops
    # ------------------------------------------------------------------
    CommandSpec(
        name="pslc",
        group="ops",
        summary="Run AI-PSLC Day-0 onboarding, completeness checks, and doctor",
        module="ngpowers.ops.pslc_onboard",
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
        module="ngpowers.ops.incident_manager",
        aliases=("problem",),
        usage="ngpowers incident <open|triage|mitigate|postmortem|close|list|show|detect|problem-list|problem-update|resolve> [options]",
        examples=(
            "ngpowers incident open --service orders-api --severity sev2 --env prod --title \"502 spike\" --json",
            "ngpowers incident triage --id INC-123456 --log-file app.log --since 1h --json",
            "ngpowers incident mitigate --id INC-123456 --runbook base-release-rollback --env prod --dry-run --json",
            "ngpowers incident postmortem --id INC-123456 --root-cause \"Pool exhaustion\" --approve --approver oncall-lead --json",
            "ngpowers incident close --id INC-123456 --category reliability_risk --json",
            "ngpowers incident problem-list --service orders-api --json",
        ),
    ),
    CommandSpec(
        name="runbook",
        group="ops",
        summary="Execute and verify declarative YAML operational runbooks",
        module="ngpowers.ops.runbook_engine",
        usage="ngpowers runbook <list|exec|propose|approve> [options]",
        examples=(
            "ngpowers runbook list --service orders-api --json",
            "ngpowers runbook exec --id orders-api-restart --service orders-api --env prod --dry-run --json",
            "ngpowers runbook exec --id orders-api-restart --service orders-api --env prod --hitl-token HITL-XXXX --json",
            "ngpowers runbook propose --id dyn-cache-flush --service orders-api --cmd \"echo flushed\" --rollback \"echo restored\" --verify-cmd \"echo ok\" --json",
        ),
    ),
    CommandSpec(
        name="acp",
        group="ops",
        summary="Manage Agent Control Plane (R0-R5) autonomy gates and approvals",
        module="ngpowers.core.acp_gate",
        usage="ngpowers acp <check|approve|verify|revoke|restore|status> [options]",
        examples=(
            "ngpowers acp check --actor agent --op restart_service --resource orders-api --env prod --rollback-plan \"kubectl rollout undo\" --json",
            "ngpowers acp status --json",
            "ngpowers acp approve --token HITL-XXXX --approver sre-lead --rollback-plan \"kubectl rollout undo\" --json",
            "ngpowers acp revoke --scope all --reason \"Anomaly detected\" --json",
        ),
    ),
    CommandSpec(
        name="change",
        group="ops",
        summary="Assess Day-1 pre-deploy change risk and post-deploy verification",
        module="ngpowers.ops.change_risk",
        usage="ngpowers change <assess|pre-deploy|post-deploy|verify-deploy> --service ID [options]",
        examples=(
            "ngpowers change assess --service orders-api --base main --env prod --rollback docs/rollback.md --json",
            "ngpowers change pre-deploy --service orders-api --env prod --base main --json",
            'ngpowers change post-deploy --service orders-api --task TASK-101 --env prod --verify-cmd "curl -sf http://localhost:8080/healthz" --json',
            "ngpowers change verify-deploy --service orders-api --deployment-id DEP-1 --env prod --observed-error-rate 0.05 --json",
        ),
    ),
    CommandSpec(
        name="service",
        group="ops",
        summary="Manage Day-0 and Day-N service catalog and lifecycle metadata",
        module="ngpowers.ops.service_lifecycle",
        examples=("ngpowers service --help",),
    ),
    CommandSpec(
        name="ops-triage",
        group="ops",
        summary="Compress multi-source operational signals for fast incident triage",
        module="ngpowers.ops.ops_triage",
        usage="ngpowers ops-triage [--service ID] [--log-file PATH] [--text TEXT] [--connector NAME|all] [--since WINDOW] [--json]",
        examples=(
            "ngpowers ops-triage --help",
            "ngpowers ops-triage --service orders-api --log-file logs/app.log --json",
            "ngpowers ops-triage --service orders-api --connector all --since 2h --json",
        ),
    ),
    CommandSpec(
        name="drill",
        group="ops",
        summary="Track game-day resilience drills and skill retention checks",
        module="ngpowers.ops.drill_tracker",
        usage="ngpowers drill <record|status|list> [--type no_ai_drill|manual_task|ai_assisted_task] [--engineer NAME] [--service ID] [--scenario TEXT] [--outcome passed|partial|failed] [--window-days N] [--json]",
        examples=(
            "ngpowers drill status --json",
            "ngpowers drill status --service orders-api --window-days 30 --json",
            "ngpowers drill record --type no_ai_drill --engineer alice --service orders-api --scenario DRILL-REDIS-FAILOVER --outcome passed --json",
            "ngpowers drill list --service orders-api --limit 10 --json",
        ),
    ),
    CommandSpec(
        name="knowledge",
        group="ops",
        summary="Query and update the operational knowledge mesh",
        module="ngpowers.ops.knowledge_mesh",
        examples=("ngpowers knowledge --help",),
    ),
    CommandSpec(
        name="bridge",
        group="ops",
        summary="Bridge findings and tasks bidirectionally between PDLC and AI-PSLC",
        module="ngpowers.ops.pslc_bridge",
        aliases=("pslc-bridge",),
        examples=("ngpowers bridge --help",),
    ),
    CommandSpec(
        name="release",
        group="ops",
        summary="Trigger, watch, verify, and roll back CI/CD release pipelines",
        module="ngpowers.ops.release_bridge",
        usage="ngpowers release <status|promote|watch|rollback|ingest|doctor> [options]",
        examples=(
            "ngpowers release doctor --check-remote --json",
            "ngpowers release status --service orders-api --env prod --json",
            "ngpowers release promote --service orders-api --env prod --base main --digest sha256:... --hitl-token HITL-... --wait --json",
            "ngpowers release promote --services orders-api web-ui --orchestrator cicd --env prod --hitl-token HITL-... --wait --json",
            "ngpowers release watch --service orders-api --run 12345 --json",
            "ngpowers release rollback --service orders-api --env prod --to sha256:... --ref master --hitl-token HITL-... --wait --json",
            "ngpowers release ingest --file release-verdict.json --json",
        ),
        common=False,
    ),

    # ------------------------------------------------------------------
    # observability
    # ------------------------------------------------------------------
    CommandSpec(
        name="events",
        group="observability",
        summary="Inspect, query, and manage episodic operational events",
        module="ngpowers.events.cli",
        usage="ngpowers events <status|validate|inbox|proposals|approve|reject|override|review|pick|link|doctor|dashboard|ingest|simulate|compile-ci|init> [options]",
        examples=(
            "ngpowers events status --json",
            "ngpowers events inbox --limit 30 --json",
            "ngpowers events proposals --status PENDING --json",
            "ngpowers events override PROP-12345678 --value IN_PROGRESS --reason \"Triage update\"",
            "ngpowers events pick GRP-12345678 --json",
            "ngpowers events link GRP-12345678 --commit abc1234 --task TASK-101 --json",
            "ngpowers events doctor --dry-run --json",
            "ngpowers events dashboard --static",
        ),
        common=True,
    ),
    CommandSpec(
        name="daemon",
        group="observability",
        summary="Run the local or team event reconciliation daemon",
        module="ngpowers.events.daemon",
        examples=("ngpowers daemon --help",),
    ),
    CommandSpec(
        name="event-dashboard",
        group="observability",
        summary="Launch the local web cockpit for events and operational state",
        module="ngpowers.events.dashboard",
        examples=("ngpowers event-dashboard --help",),
    ),
    CommandSpec(
        name="event-doctor",
        group="observability",
        summary="Audit episodic event store health and deduplication status",
        module="ngpowers.events.doctor",
        usage="ngpowers event-doctor [--dir DIR] [--dry-run] [--skip-release-audit] [--json]",
        examples=(
            "ngpowers event-doctor --dry-run --json",
            "ngpowers event-doctor --json",
        ),
    ),
    CommandSpec(
        name="observe",
        group="observability",
        summary="Collect read-only signals across 14 external/universal and 3 local connectors",
        module="ngpowers.ops.observability_connectors",
        aliases=("signals",),
        usage="ngpowers observe [--service ID] [--source SRC] [--since WINDOW] [--list-connectors] [--persist] [--json]",
        examples=(
            "ngpowers observe --list-connectors",
            "ngpowers observe --service checkout --since 2h --json",
            "ngpowers observe --source opensearch --source sentry --persist --json",
        ),
    ),
    CommandSpec(
        name="metrics",
        group="observability",
        summary="Export 5-metric DORA, SDD, SPOF, delegation ROI, and CLI friction metrics",
        module="ngpowers.ops.metrics_exporter",
        usage="ngpowers metrics [export|record-deploy|add-competency] [--format json|html|otel] [--output PATH] [--project-root DIR] [--db PATH] [--json]",
        examples=(
            "ngpowers metrics export --json",
            "ngpowers metrics export --format html --output .ngpowers/reports/metrics.html",
            "ngpowers metrics export --format otel --project-root . --json",
        ),
    ),
    CommandSpec(
        name="telemetry",
        group="observability",
        summary="Inspect local spans, preview payloads, and toggle telemetry contours",
        module="ngpowers.core.telemetry",
        aliases=("agent-telemetry",),
        usage="ngpowers telemetry [status|preview|disable|enable] [--scope local|remote|all] [--global] [--json]",
        examples=(
            "ngpowers telemetry status --json",
            "ngpowers telemetry preview --json",
            "ngpowers telemetry disable --scope remote",
            "ngpowers telemetry disable --scope all --global",
            "ngpowers telemetry --summary --json",
        ),
    ),

    # ------------------------------------------------------------------
    # context
    # ------------------------------------------------------------------
    CommandSpec(
        name="code-map",
        group="context",
        summary="Generate compact AST symbol maps and repository skeletons",
        module="ngpowers.sdlc.repo_skeletonizer",
        aliases=("skeleton", "compact-code", "repo-skeletonizer"),
        examples=("ngpowers code-map --help",),
    ),
    CommandSpec(
        name="context-slice",
        group="context",
        summary="Slice wave-relevant codebase context for token efficiency",
        module="ngpowers.sdlc.context_slice",
        examples=("ngpowers context-slice --help",),
    ),
    CommandSpec(
        name="compact-context",
        group="context",
        summary="Summarize source files via AST to minimize prompt tokens",
        module="ngpowers.sdlc.compact_code_context",
        examples=("ngpowers compact-context --help",),
    ),
    CommandSpec(
        name="context-audit",
        group="context",
        summary="Audit Turn-0 context budget and prune bloated instruction files",
        module="ngpowers.sdlc.context_audit",
        aliases=("prune-context",),
        examples=("ngpowers context-audit --dir . --json",),
    ),
    CommandSpec(
        name="token-budget",
        group="context",
        summary="Track phase token budgets and circuit-breaker thresholds",
        module="ngpowers.sdlc.track_token_budget",
        aliases=("track-token-budget",),
        usage="ngpowers token-budget --task TASK --phase {0,1,2,3,4} [--status | --reset | --error MSG] [--json]",
        examples=(
            "ngpowers token-budget --task TASK-101 --phase 3 --status --json",
            'ngpowers token-budget --task TASK-101 --phase 3 --error "build failed" --json',
            "ngpowers token-budget --task TASK-101 --phase 3 --reset --json",
        ),
    ),
    CommandSpec(
        name="memory-bank",
        group="context",
        summary="Manage persistent cross-session project memory bank entries",
        module="ngpowers.sdlc.memory_bank",
        examples=("ngpowers memory-bank --help",),
    ),
    CommandSpec(
        name="ontology",
        group="context",
        summary="Validate and query the local domain ontology graph",
        module="ngpowers.ops.semantic_context",
        examples=("ngpowers ontology --help",),
    ),
    CommandSpec(
        name="learn-context",
        group="context",
        summary="Extract compact retrospective learning signals from completed work",
        module="ngpowers.sdlc.learn_context",
        usage="ngpowers learn-context [--task TASK_ID] [--dir DIR] [--stale-days DAYS] [--record-title TITLE --record-body BODY --scope repo|skill|global] [--json]",
        examples=(
            "ngpowers learn-context --json",
            "ngpowers learn-context --task TASK-101 --json",
            'ngpowers learn-context --record-title "UTC timestamps" --record-body "Use timezone-aware UTC datetimes" --scope repo',
        ),
    ),
    CommandSpec(
        name="scratchpad",
        group="context",
        summary="Manage episodic agent scratchpad notes and context compaction",
        module="ngpowers.sdlc.scratchpad_manager",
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
        module="ngpowers.specs.validate_purpose",
    ),
    CommandSpec(
        name="validate-prd",
        group="internal",
        summary="Validate Phase 1 PRD artifact requirements and acceptance criteria",
        module="ngpowers.specs.validate_prd",
    ),
    CommandSpec(
        name="validate-plan",
        group="internal",
        summary="Validate Phase 2 implementation plan and task breakdown",
        module="ngpowers.specs.validate_plan",
    ),
    CommandSpec(
        name="validate-coder",
        group="internal",
        summary="Validate Phase 3 implementation deliverables and git state",
        module="ngpowers.specs.validate_coder",
    ),
    CommandSpec(
        name="validate-verify",
        group="internal",
        summary="Validate Phase 4 verification report and walkthrough gate",
        module="ngpowers.specs.validate_verify",
    ),
    CommandSpec(
        name="hydrate",
        group="internal",
        summary="Hydrate deterministic task and session context for agent turns",
        module="ngpowers.sdlc.hydrate_state",
        aliases=("hydrate-state",),
    ),
    CommandSpec(
        name="agy-hooks",
        group="internal",
        summary="Execute deterministic lifecycle hook handlers for Antigravity, Claude Code, and Cursor",
        module="ngpowers.cli.agy_hooks",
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
        module="ngpowers.sdlc.hygiene",
    ),
    CommandSpec(
        name="self-heal",
        group="internal",
        summary="Run bounded self-healing auto-fix loop for failing checks",
        module="ngpowers.quality.self_heal_loop",
    ),
    CommandSpec(
        name="self-heal-runner",
        group="internal",
        summary="Run compact self-healing test runner with failure extraction",
        module="ngpowers.quality.self_heal_runner",
    ),
    CommandSpec(
        name="run-compact",
        group="internal",
        summary="Wrap subprocess commands with token-efficient output compaction",
        module="ngpowers.cli.run_compact",
    ),
    CommandSpec(
        name="with-server",
        group="internal",
        summary="Manage background server lifecycles during QA and E2E runs",
        module="ngpowers.quality.with_server",
        usage="ngpowers with-server --server CMD --port PORT [--server CMD --port PORT ...] [--timeout SEC] -- COMMAND [ARGS...]",
        examples=(
            'ngpowers with-server --server "npm run dev" --port 5173 -- ngpowers triage-qa playwright',
            'ngpowers with-server --server "cd backend && python server.py" --port 3000 --server "cd frontend && npm run dev" --port 5173 -- ngpowers triage-qa playwright',
        ),
    ),
    CommandSpec(
        name="harness-eval",
        group="internal",
        summary="Run NGPowers harness self-tests and project evaluation suite",
        module="ngpowers.quality.harness_eval",
        aliases=("harness-selftest",),
    ),
    CommandSpec(
        name="init-skill",
        group="internal",
        summary="Scaffold a new NGPowers skill directory and metadata template",
        module="ngpowers.skills_tools.init_skill",
        usage="ngpowers init-skill <skill-name> --path DIR [--author AUTHOR]",
        examples=(
            "ngpowers init-skill my-new-skill --path skills",
            "ngpowers init-skill my-api-helper --path ./custom-skills --author 'Platform Team'",
        ),
    ),
    CommandSpec(
        name="package-skill",
        group="internal",
        summary="Package a validated NGPowers skill for distribution",
        module="ngpowers.skills_tools.package_skill",
        usage="ngpowers package-skill <skill-dir> [output-dir] [--no-strict]",
        examples=(
            "ngpowers package-skill skills/my-skill ./dist",
            "ngpowers package-skill skills/my-skill ./dist --no-strict",
        ),
    ),
    CommandSpec(
        name="quick-validate",
        group="internal",
        summary="Run quick structural validation on a skill directory",
        module="ngpowers.skills_tools.quick_validate",
        usage="ngpowers quick-validate <skill-dir> [--strict]",
        examples=(
            "ngpowers quick-validate skills/my-skill --strict",
        ),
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


BUILTIN_ONLY_COMMANDS = frozenset({
    "init",
    "reconfigure",
    "install",
    "update",
    "uninstall",
    "doctor",
    "list",
    "help",
    "version",
    "run",
})


def build_command_aliases(include_builtins: bool = False) -> Dict[str, str]:
    """Derive command/alias -> dotted module mapping from the SSOT catalog."""
    mapping: Dict[str, str] = {}
    for cmd in COMMANDS:
        if not cmd.module:
            continue
        if not include_builtins and cmd.name in BUILTIN_ONLY_COMMANDS:
            continue
        mapping[cmd.name] = cmd.module
        for alias in cmd.aliases:
            if include_builtins or alias not in BUILTIN_ONLY_COMMANDS:
                mapping[alias] = cmd.module
    return mapping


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


def normalize_alias_args(cmd: str, args: Sequence[str]) -> List[str]:
    """Normalize implicit flags/subcommands for wrapper CLI aliases (shared by CLI main & MCP bridge)."""
    forwarded = [str(a) for a in (args or [])]
    if "-h" in forwarded or "--help" in forwarded:
        return forwarded
    key = str(cmd or "").strip().lower()
    if key == "update" and "--update" not in forwarded:
        forwarded.insert(0, "--update")
    elif key == "uninstall" and "--uninstall" not in forwarded:
        forwarded.insert(0, "--uninstall")
    elif key == "init" and "--init" not in forwarded:
        forwarded.insert(0, "--init")
    elif key == "reconfigure" and "--reconfigure" not in forwarded:
        forwarded.insert(0, "--reconfigure")
    elif key in ("pslc-onboard", "pslc-doctor"):
        subcmd = "onboard" if key == "pslc-onboard" else "doctor"
        if not forwarded or forwarded[0] not in ("onboard", "doctor", "seed-knowledge", "detect-runtime"):
            forwarded.insert(0, subcmd)
    elif key == "prune-context":
        if not forwarded or forwarded[0] not in ("audit", "prune"):
            forwarded.insert(0, "prune")
    elif key == "code-map":
        if "--code-map" not in forwarded:
            forwarded.insert(0, "--code-map")
    return forwarded

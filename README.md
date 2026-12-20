[English](README.md) | [Русский](README.ru.md)

# NGPowers (`v2.3.0`)

[![GitHub](https://img.shields.io/badge/GitHub-romandavydov%2Fngpowers-181717?logo=github)](https://github.com/romandavydov/ngpowers)
[![PyPI](https://img.shields.io/badge/PyPI-ngpowers-3775A9?logo=pypi&logoColor=white)](https://pypi.org/project/ngpowers/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python >= 3.9](https://img.shields.io/badge/Python-%3E%3D3.9-blue.svg)](pyproject.toml)
[![MCP 2.0: off](https://img.shields.io/badge/MCP%202.0-off%20(CLI--first)-0EA5E9)](#6-mcp-20-server-off-by-default-non-duplicating-layer)
[![ngpowers.dev](https://img.shields.io/badge/Docs-ngpowers.dev-0F172A)](https://docs.ngpowers.dev)
[![llms.txt](https://img.shields.io/badge/Agents-llms.txt-10B981)](https://ngpowers.dev/llms.txt)

**CLI-first, zero-MCP-by-default engineering harness for spec-driven AI PDLC + AI-PSLC — turns coding agents into deterministic delivery and operations pipelines via Git Worktrees, Living Specs, CISO audits, and SRE runbooks.**

Works across **Cursor**, **Claude Code**, **Google Antigravity (Gemini)**, **Windsurf**, **OpenCode / Codex CLI**, **Qwen**, **VS Code**, and **GigaCode**, scaling from solo services (`pdlc-lite`) to multi-repo platforms (`e2e-strict` + `Spec Store` + `Portfolio Radar`).

---

## 25-Second CLI Demo (`init` -> `worktree` -> `context-slice` -> `triage`)

![NGPowers 25s CLI Demo](docs/demo/quickstart.svg)

```bash
# 1. Install CLI-first harness (0 Turn-0 MCP tools, selective skills & Git hooks)
ngpowers init --preset pdlc-lite --env cursor --non-interactive

# 2. Spawn isolated Git Worktree + SQLite WAL task state (keeps master clean)
ngpowers worktree spawn feat/NGP-1_rate-limit --task-id NGP-1 --title "Rate limiter"

# 3. Slice only Phase 3 implementation checklist and Delta Spec targets
ngpowers context-slice --task NGP-1 --phase 3

# 4. Run tests in background and emit only top-3 errors as compact JSON
ngpowers triage-go test
```

> Reproducible recordings: [`docs/demo/quickstart.tape`](docs/demo/quickstart.tape) (`vhs docs/demo/quickstart.tape`) · [`docs/demo/quickstart.cast`](docs/demo/quickstart.cast) (`asciinema play docs/demo/quickstart.cast`).

---

## 2-Line Install

```bash
uv tool install ngpowers
ngpowers init --preset pdlc-lite
```

<details>
<summary>Optional extras (<code>[mcp]</code>, <code>[audit]</code>) and source install from GitHub (<code>master</code>)</summary>

```bash
# Optional FastMCP stdio transport (`resources` / `bridge`) and external skill scanners
uv tool install "ngpowers[mcp,audit]"

# Or editable install from GitHub (`master` branch)
git clone -b master https://github.com/romandavydov/ngpowers.git
cd ngpowers && pip install -e ".[mcp]"

# Verify CLI installation (`ngpowers` or short alias `ngp`)
ngpowers --version
```

</details>

---

## Ask Your AI Agent to Install & Configure NGPowers

Read **[`https://ngpowers.dev/llms.txt`](https://ngpowers.dev/llms.txt)** or paste this prompt into your AI coding assistant:

```text
Read https://ngpowers.dev/llms.txt (or inspect `ngpowers --help` after installation).
1. Install NGPowers CLI via `uv tool install ngpowers` (or `pip install ngpowers`).
2. Run `ngpowers profile detect --dir . --json` to inspect stacks, Git branches, and IDEs.
3. Recommend the best-fit preset (`pdlc-lite`, `pdlc-standard`, `pslc-supervised`, or `e2e-standard`) and confirm with me.
4. Run `ngpowers init --dir . --preset <chosen> --env <ide> --non-interactive` and verify with `ngpowers doctor --json`.
```

---

## Before vs. After NGPowers

| Dimension | Without Harness (Baseline) | With NGPowers (`v2.3.0`) |
| :--- | :--- | :--- |
| **Turn-0 MCP Overhead** | `53–76` raw MCP tool schemas loaded into every prompt | **`0` MCP tools** (`mcp_mode: off` default); optional `resources` (`5` URIs) or `bridge` (`1` dynamic `ngpowers_cli` tool `<= 1500 B`) |
| **Large Files & Logs** | `>300`-line source files & `3,000`-line build logs flood context | **`-70–85%` tokens** via AST `ngpowers repo-skeletonizer`, `code-map`, `context-slice`, and `triage-*` top-3 JSON digests |
| **Agent Instruction Layer** | Verbose non-English prompts & bloated agent rosters | **`-41%` tokens (~56.7k saved)** via EN Agent Layer (`54` `SKILL.md` + `RULES.md`) and `agent_roster: lean` (`<= 5` subagents) |
| **Spec Synchronization** | Static `docs/` silently drift behind code commits | **Zero Spec Drift** — `.delta.md` Current-State-Only merges (`sync-delta-spec`), verified `file:///` links (`validate-prd`/`validate-spec`), `detect-spec-drift`, and `check-doc-slop` |
| **Tests & Security** | Skipped assertions, swallowed errors, rubber-stamp reviews | **Test Honesty (`<0.5s` scan)**, `traceability` matrix, AST diff-`mutate`, Risk-Adaptive CISO v3.0, and `Circuit Breaker` (`5` attempts) |

> [!TIP]
> **Full Documentation & Sites ([`docs.ngpowers.dev`](https://docs.ngpowers.dev) · [`ngpowers.dev/llms.txt`](https://ngpowers.dev/llms.txt) · [`ngpowers.ru`](https://ngpowers.ru) mirror):**
> * [docs/README.md](docs/README.md) — documentation hub and scenario map
> * [docs/benefits-and-architecture.md](docs/benefits-and-architecture.md) — 9 engineering mechanisms and measured token savings
> * [docs/adoption-modes.md](docs/adoption-modes.md) — partial (`PDLC` / `PSLC`) vs. full (`E2E`) adoption across all 10 presets
> * [docs/README.md#real-world-use-cases](docs/README.md#real-world-use-cases) — 10 step-by-step workflows (from Solo Lite and AI PO to CISO v3.0, Events, and Lean Harness)

---

## Modular Packs & 10 Presets (`Profile Manager`)

When connecting a project (`ngpowers init` / `ngpowers install --preset <name>`), you select a lifecycle contour, strictness depth, install scope (`project` vs. `global`), and language stacks:

| Pack / Layer | Purpose | Core Implementation |
| :--- | :--- | :--- |
| **`core` (Micro-Kernel)** | `v2.0` config, adaptive installer, `Flow Engine`, `Policy/ACP Engine`, `Guardrails`, `State DB` (`WAL`) & `Audit Chain`, Lean Harness (`Hooks`, `Context Audit`, `Hygiene`, `Harness Eval`) | `ngpowers/core/` (`config`, `state_db`, `policy_engine`, `acp_gate`, `telemetry`, `utils`), `ngpowers/cli/` (`main`, `catalog`, `installer`, `agy_hooks`, `run_compact`) |
| **`pdlc` (Delivery)** | SDD 2.0 living & delta specs (`validate-spec`, `spec-diff`, `Spec Store`), `Intent-lite`, `Worktrees`, `Context Slice`, `Traceability`, `Test Honesty` | `ngpowers/sdlc/` (`worktree`, `flow_engine`, `handoff_dispatcher`, `activate_subtask`, `preflight_run`), `ngpowers/specs/` (`validate_spec`, `spec_diff`, `spec_store`, `traceability_engine`) |
| **`pslc` (Operations)** | `<40`-line ops triage, executable YAML Runbooks, canary demotion, `Knowledge Mesh`, No-AI drills | `ngpowers/ops/` (`ops_triage`, `runbook_engine`, `drill_tracker`, `service_lifecycle`, `incident_manager`), `7` skills `ngpowers-pslc-*` |
| **`bridge` (Closed Loop)** | Bidirectional contract: `OpsReadinessPackage` (`PDLC -> PSLC`) and `OpsFeedbackEvent -> [ADDED] SCN-OPS-*` (`PSLC -> PDLC`) | `ngpowers/ops/pslc_bridge.py` (`local_db`, `file_exchange`, `spec_store` transports) |
| **`stacks/*` & `org`** | Pure language packs (`go`, `rust`, `csharp`, `frontend`, `python`, `sql`, `playwright-e2e`), opt-in addons, `ONTOLOGY.yml`, DORA/Bus-Factor & `Portfolio Radar` | `ngpowers/quality/triage_*`, `ngpowers/ops/` (`metrics_exporter`, `semantic_context`, `portfolio_radar`) |
| **`addons: events`** | Orthogonal event addon (`--events on\|off`): Tier 2 Pull-First daemon with zero OS autostart, `builtin_analyzer`, backlog cockpit (`P4`), dedup, `Event Doctor`, `NO SYNTHETIC IN PROD` | `ngpowers/events/` (`config`, `store`, `dedup`, `doctor`, `connectors`, `daemon`, `analyzer`, `dashboard`, `cli`), `2` skills `ngpowers-events-*` |

### 10 Ready-Made Presets (`54` skills, CLI-First + MCP 2.0 `off` default / `5` resources / `1` bridge)

| Preset | Contour | Depth / ACP | Skills | MCP 2.0 (`off` \| `resources` \| `bridge`) | Best For |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `pdlc-lite` | `pdlc` | `lite` | **10** | `off` (0) / `resources` (5 URI) / `bridge` (1 tool) | Startups, solo dev, `Intent-Lite`, `Fast Track`, `Hotfix`, `ngpowers-run` + Risk-Adaptive CISO |
| `pdlc-discovery` | `pdlc` | `standard` (`discovery`) | **14** | `off` (0) / `resources` (5 URI) / `bridge` (1 tool) | AI Product Owner (`Phase -1`), decomposition, `Purpose`, `Design`, CISO Threat Model, `ngpowers-audit` |
| `pdlc-delivery` | `pdlc` | `standard` (`delivery`) | **18** | `off` (0) / `resources` (5 URI) / `bridge` (1 tool) | Implementation & verification from existing specs (`ngpowers-run`) + CISO v3.0 + `ngpowers-audit` |
| `pdlc-standard` | `pdlc` | `standard` | **24** | `off` (0) / `resources` (5 URI) / `bridge` (1 tool) | Balanced full PDLC (`Phases -1..4`) + CISO Maximum by Default + `ngpowers-audit` |
| `pdlc-strict` | `pdlc` | `strict` | **25** | `off` (0) / `resources` (5 URI) / `bridge` (1 tool) | Strict SDD gates, RFC-2119, Evidence Gate, mandatory `accountable_human` |
| `pslc-advisory` | `pslc` | `R1` | **10** | `off` (0) / `resources` (5 URI) / `bridge` (1 tool) | Read-only incident triage and runbook inspection with zero mutations |
| `pslc-supervised` | `pslc` | `R2` | **11** | `off` (0) / `resources` (5 URI) / `bridge` (1 tool) | Executable YAML runbooks and operations with mandatory HITL approval |
| `pslc-autonomous` | `pslc` | `R4` | **11** | `off` (0) / `resources` (5 URI) / `bridge` (1 tool) | Trusted Ops autonomy with canary demotion and Kill-Switch |
| `e2e-standard` | `e2e` | `standard` / `R2` | **31** | `off` (0) / `resources` (5 URI) / `bridge` (1 tool) | Full Product Discovery + PDLC + CISO v3.0 + AI-PSLC + `bridge` (+ optional `events`) |
| `e2e-strict` | `e2e` | `strict` / `R3` | **32** | `off` (0) / `resources` (5 URI) / `bridge` (1 tool) | Enterprise E2E with strict Policy Engine, `Spec Store`, and OTel (+ optional `events`) |

> By default `include_admin_skills: false` hides `5` rare meta-skills (`pack: admin`: `bootstrap`, `update`, `agent-installer`, `diagnostics`, `skill-creator`), `agent_roster: lean` mounts `<= 5` operational subagents across all IDEs (`full` mounts all `9`), and **`mcp_mode: off`** keeps `0` MCP tools in Turn-0 prompts (guardrails and ACP Kill-Switch live directly in the `ngpowers` CLI). Use `--mode resources` (`5` `ngpowers://` URIs, `0` tools) for read-only IDE visibility or `--mode bridge` (`5` URIs + `1` dynamic `ngpowers_cli` bridge) for shell-less clients. See [docs/adoption-modes.md](docs/adoption-modes.md).

---

## Contents

1. [Path Architecture (`FRAMEWORK_ROOT` & `PROJECT_ROOT`)](#1-path-architecture-framework_root--project_root)
2. [Installation & Project Setup](#2-installation--project-setup)
3. [SDLC Development Lifecycle](#3-sdlc-development-lifecycle)
4. [Key Capabilities & Engineering Mechanisms](#4-key-capabilities--engineering-mechanisms)
5. [CLI Reference (`ngpowers` / `ngp`)](#5-cli-reference-ngpowers--ngp)
6. [MCP 2.0 Server (`off` by default, non-duplicating layer)](#6-mcp-20-server-off-by-default-non-duplicating-layer)
7. [Repository & Target Project Layout](#7-repository--target-project-layout)
8. [Privacy, Telemetry & License](#8-privacy-telemetry--license)

---

## 1. Path Architecture (`FRAMEWORK_ROOT` & `PROJECT_ROOT`)

NGPowers separates framework installation from target repositories so it runs across any folder nesting depth without import collisions or broken relative paths:

* **`FRAMEWORK_ROOT`:** Directory containing NGPowers (`ngpowers/`, `skills/`, `rules/`, `templates/`). Resolved automatically via `FRAMEWORK_ROOT` / `NGPOWERS_ROOT`, editable Git clones, or `share/ngpowers` inside `sys.prefix` / `sys.base_prefix` / `site.getuserbase()` for wheel installs (`uv tool install ngpowers`, `pip install .`).
* **`PROJECT_ROOT`:** Root of the target repository holding `.ngpowers/config.yml` and `.ngpowers/state.db`. Resolved by walking upward from `cwd` (or `--dir` / `PROJECT_ROOT`), while skipping `$HOME/.ngpowers` and `$NGPOWERS_HOME` so `--scope global` never hijacks nested Git repositories. Commands run inside subdirectories or Git Worktrees always resolve the shared project `state.db`.
* **Path & Identifier Safety (`validate_safe_identifier`, `ensure_within_root`):** All `task_id`, `runbook_id`, artifact paths, and Git branch names undergo path-traversal and shell-injection validation before disk or Git operations.
* **Namespace Isolation:** Framework skills share the `ngpowers-*` prefix and MCP surfaces share `ngpowers_*` / `ngpowers://`, avoiding collisions with global IDE plugins or custom team rules.

```mermaid
flowchart LR
    subgraph FW["FRAMEWORK_ROOT (NGPowers Package / Repo)"]
        CLI["CLI: ngpowers / ngp"]
        MCP["FastMCP Server"]
        CORE["ngpowers/ (cli, core, sdlc, specs, quality, security, ops, events)"]
        ASSETS["skills/ • rules/ • templates/"]
    end

    subgraph PRJ["PROJECT_ROOT (Target Project at Any Depth)"]
        CFG[".ngpowers/config.yml"]
        DB[".ngpowers/state.db"]
        MEM[".ngpowers/memory_bank/"]
        WT[".ngpowers/workspaces/<branch>/"]
        SPECS["service_spec.md • specs/*.spec.md"]
        DOCS["docs/epics/ • docs/active/ • docs/archive/"]
    end

    CLI -->|FRAMEWORK_ROOT + PROJECT_ROOT| CORE
    MCP -->|FRAMEWORK_ROOT + PROJECT_ROOT| CORE
    ASSETS -.->|Symlinks / Junctions| PRJ
    CORE -->|Read / Write| DB
    CORE -->|Manage| WT
```

---

## 2. Installation & Project Setup

### Step 1. Install the CLI Globally (Once)

```bash
# Recommended isolated CLI install from PyPI
uv tool install ngpowers

# Or with optional FastMCP transport & external skill scanners
uv tool install "ngpowers[mcp,audit]"

# Or editable clone from GitHub (master branch)
git clone -b master https://github.com/romandavydov/ngpowers.git
cd ngpowers && pip install -e ".[mcp]"

# Verify CLI
ngpowers --version
```

Both `ngpowers` and the short alias `ngp` become available on your `PATH`.

> [!NOTE]
> **Persistent `uv tool install` vs. ephemeral `uvx`:** Use `uv tool install ngpowers` as the primary path (upgrade anytime via `uv tool upgrade ngpowers && ngpowers update`). If you run one-off `uvx ngpowers init`, the installer detects the ephemeral `uv` cache, warns you, and copies skills, templates, and rules locally instead of creating junctions/symlinks so `uv cache clean` cannot break your workspace.

### Step 2. Connect NGPowers to a Target Repository

```bash
# 7-step interactive wizard (contour, depth, scope/language/template pack, stacks/addons, IDEs, testing, PO/observability)
ngpowers init --dir /path/to/your/project

# Non-interactive preset install (default language: en; switch to Russian with --lang ru)
ngpowers install --dir /path/to/your/project --preset e2e-standard --scope global --env cursor antigravity --lang en --non-interactive

# Fork and customize a reusable template pack (copy/rename folder in .ngpowers/template-packs/ or ~/.ngpowers/template-packs/)
ngpowers templates fork en acme-team --scope global
ngpowers init --dir /path/to/your/project --template-pack acme-team --non-interactive

# Switch presets or IDEs cleanly while keeping config.yml and state.db intact
ngpowers reconfigure --dir /path/to/your/project --preset pdlc-standard --env cursor vscode
```

During installation, the installer:
1. Initializes `.ngpowers/` (`config.yml`, `profile.yml`, `state.db` in `WAL` mode, `memory_bank`, `workspaces`, `reports`).
2. Mounts **selective Directory Junctions / symlinks per enabled skill** from `skills/catalog.yml` (under `$NGPOWERS_HOME/skills` and `~/.agents/skills` for `--scope global`), prunes deselected links on `update`/`reconfigure`, and mounts `agent_roster: lean` (`<= 5` stack-matched subagents across all IDEs). For `--env antigravity`, subagent profiles in `.agents/agents/ngpowers-*.md` include explicit frontmatter (`subagent: true`, `mainAgent: false`, and least-privilege `tools:` — write/run access for `backend-dev`, `frontend-dev`, `dba`, `qa`; read-only for audit and analysis roles).
3. Updates the managed `Requirement -> Implementation -> Verify` routing block in the target IDE entry document (`AGENTS.md`, `GEMINI.md`, `CLAUDE.md`, etc.) and `# >>> NGPowers managed ignores` in `.gitignore`.
4. Configures Antigravity (`.agents/plugins/ngpowers-mcp/plugin.json` + `hooks.json`), Claude Code (`.claude/settings.json`), and Cursor (`.cursor/hooks.json`) hooks (`SessionStart` + `PreToolUse`, controlled by `hooks.enabled`), preserves user MCP servers, and installs Git hooks (`pre-commit`, `post-checkout`, `post-merge`). With `--mcp-mode resources|bridge`, it also generates `.vscode/mcp.json` and `.agents/plugins/ngpowers-mcp/mcp_config.json`.

For persistent installations, Git hooks try `ngpowers`, the active virtual environment, the Python interpreter used to install the hooks, then Python on `PATH`. To refresh existing hooks after moving the environment, run `ngpowers setup-hooks` from the new environment.

### Step 3. Bootstrap Project Specs (`/ngpowers-bootstrap`)

Invoke `/ngpowers-bootstrap` in your AI chat (or run `ngpowers reverse-spec --dir .`). The agent scans the repository layout, detects build/test commands and Git branches, generates baseline living specs (`service_spec.md`), and installs Git hooks (`ngpowers setup-hooks`).

### Maintenance Commands

```bash
# Check installation paths, SQLite WAL isolation, config schema, scanners, and links
ngpowers doctor --dir /path/to/your/project

# Refresh skill links, IDE hooks, and MCP config without overwriting user config.yml
ngpowers update --dir /path/to/your/project

# Cleanly remove NGPowers links and hooks while preserving code, state.db, and custom configs
ngpowers uninstall --dir /path/to/your/project
```

---

## 3. SDLC Development Lifecycle

NGPowers matches workflow rigor to task scale so micro-fixes avoid heavy specs while complex epics get strict decomposition and verification.

```mermaid
flowchart TD
    REQ["Incoming Task / Spec"] --> TRIAGE{"Assess Scale"}

    TRIAGE -->|"<= 50 LOC, 1-2 files"| FT["Fast Track (ngpowers fast-track)"]
    TRIAGE -->|"Production outage"| HF["Hotfix + Postmortem (ngpowers hotfix)"]
    TRIAGE -->|"Epic / large spec"| DEC["Decompose (/ngpowers-decompose)"]
    TRIAGE -->|"Single feature (Lite / Standard)"| RUN["Unified Runner (/ngpowers-run) or Phase 0"]

    DEC -->|"Vertical slices + wave DAG"| SUB["Autonomous Subtask Specs (docs/epics/...)"]
    SUB -->|"run-preflight + activate-subtask (track=epic_slice)"| P3

    RUN -->|"Lite: purpose.md + task.md / Standard: Phases 0-2"| P0["Phase 0: Purpose (/ngpowers-purpose)"]
    P0 -->|"purpose.md + Grill-Me Q&A"| P1["Phase 1: Design (/ngpowers-design)"]
    P1 -->|"prd.md + API/DB contracts + Delta Spec"| P2["Phase 2: Plan (/ngpowers-plan)"]
    P2 -->|"task.md + Impact Analysis + Worktree Spawn"| P3["Phase 3: Coder (/ngpowers-coder)"]
    P3 -->|"Code in Worktree + Fast-Lint + Scratchpad/ADR"| P4["Phase 4: Verify (/ngpowers-verify)"]
    P4 -->|"Diff-First Verify + Traceability + Review + Security + Spec Sync"| ARCH["Merge Wave/Branch & Archive (docs/archive/)"]
```

### Epic Decomposition, Parallel Waves & Unified Runner (`/ngpowers-decompose`, `/ngpowers-run`)
* **Multi-Role Analysis:** Specifications and current code (`As-Is vs To-Be`) are reviewed from 5 perspectives: Product Owner, Business Analyst, Systems Architect, Backend/Frontend Lead, and Team Lead.
* **Ambiguity Resolution (`/ngpowers-grill-me`):** Before writing files, the agent asks 3–6 concrete questions with options to resolve spec contradictions, skipping facts already visible in source files.
* **Zero-Duplication `epic_slice` Structure:** Generates one master `epic_decomposition.md` wave graph (`Wave 0 -> Wave 1 -> Wave N`) plus self-contained `tasks/<TASK-ID>_<slug>.md` specs. Running `ngpowers activate-subtask --epic <EPIC-ID> --task <TASK-ID>` creates a compact `task.md` referencing `source_spec` without rewriting `purpose.md` or `prd.md`, bounded by `documentation.size_budgets` (`purpose <= 8 KB`, `prd <= 18 KB`, `task <= 8 KB`, `walkthrough <= 8 KB`).
* **Wave Scheduler & Pre-Flight Reality Check (`/ngpowers-run`):** `ngpowers run-preflight` (`--epic <E> [--wave <N>]` or `--task <T>`) checks `missing_files`, post-spec commits (`touched_spec_files_commits`), and `--link-task` dependencies, scheduling conflict-free parallel batches within `circuit_breaker.max_parallel_dev_subagents` (default `5`).

### Standard Cycle (Phases 0–4)
1. **Phase 0 — Purpose & Boundaries (`/ngpowers-purpose`):** Writes `purpose.md` (problem statement, user stories, `Out-of-Scope`, `Definition of Done`) validated by `ngpowers validate-purpose`.
2. **Phase 1 — Architecture & Delta Spec (`/ngpowers-design`):** Produces `prd.md` with C4 Mermaid diagrams, REST/gRPC/Event contracts, DB schema updates, FSM states, STRIDE threats, and `[ADDED] / [MODIFIED] / [REMOVED]` delta links verified on disk (`ngpowers validate-prd`).
3. **Phase 2 — Planning & Impact Analysis (`/ngpowers-plan`):** Runs `ngpowers check-refactor-impact --symbol <Name>` before editing shared symbols and builds `task.md` with `[Parallel Subagent]` markers (`ngpowers validate-plan`).
4. **Phase 3 — Isolated Development (`/ngpowers-coder`):** Spawns `.ngpowers/workspaces/<branch>` (`ngpowers worktree spawn`), loads role slices (`ngpowers context-slice --task <ID> --phase 3`), reads `>300`-line files via AST skeletons (`ngpowers repo-skeletonizer`), runs `ngpowers fast-lint`, logs notes in `ngpowers scratchpad` and `Micro-ADR`s (`ngpowers task-lifecycle record-adr`), and enforces delta boundaries via `ngpowers validate-coder`.
5. **Phase 4 — Verification, Spec Sync & Archive (`/ngpowers-verify`):** Checks TDD coverage (`ngpowers enforce-coverage`), requirement traceability (`ngpowers traceability`), adversarial diff review (`ngpowers code-review`), OWASP scanning (`ngpowers owasp-scan`), merges `.delta.md` into `service_spec.md` (`ngpowers sync-delta-spec`), verifies `walkthrough.md` (`ngpowers validate-verify`), merges the branch (`ngpowers worktree merge`), and archives artifacts to `docs/archive/YYYY/QX/` (`ngpowers archive`).

### Fast Protocols (`Fast Track` & `Hotfix`)
* **Fast Track (`--action start | close`):** For micro-edits `<= 50` LOC (1–2 files, no `purpose.md`/`prd.md`), supporting polyrepo auto-detection from `--file` or explicit `--repo-dir`:
  `ngpowers fast-track --action start --desc "..." --file <path> [--repo-dir <comp>] --task FAST-1` -> edit -> `ngpowers fast-track --action close --task FAST-1`.
* **Hotfix (`--action start | close`):** Emergency production patch with automatic postmortem generation and `OpsFeedbackEvent` emission:
  `ngpowers hotfix --action start --desc "..." --task HOTFIX-1` -> patch -> `ngpowers hotfix --action close --task HOTFIX-1 --root-cause "..." --resolution "..."`.

See all 10 step-by-step workflows in [docs/README.md#real-world-use-cases](docs/README.md#real-world-use-cases).

---

## 4. Key Capabilities & Engineering Mechanisms

### 4.1. Token Efficiency & Context Budget Protection
* **Phase & Role Slicing (`ngpowers context-slice`):** Delivers only the `purpose.md`, `prd.md`, and `task.md` sections needed by the current phase and role (frontend subagents skip SQL DDL migrations).
* **AST Skeletonization (`ngpowers repo-skeletonizer`, `ngpowers code-map`):** Strips method bodies from `>300`-line files (Python `ast` + structural parsers for Go, Rust, TypeScript/JS), keeping imports, types, interfaces, and signatures with docstrings for a **70–85% size reduction**.
* **Subprocess Triage Runners (`ngpowers triage-go`, `triage-rust`, `triage-csharp`, `triage-frontend`, `triage-qa`, `triage-db`, `triage-security`):** Execute builds, linters, and tests off-prompt and return compact JSON with only the top 3 critical errors (`file -> line -> message`).
* **SQLite State Bus (`WAL` in `.ngpowers/state.db`):** Subagents exchange handoffs, defects, vulnerabilities, and `phase_attempts` via SQLite (`busy_timeout=30000`) instead of passing long chat transcripts.

> Detailed breakdown of all 9 engineering mechanisms and token measurements: [docs/benefits-and-architecture.md](docs/benefits-and-architecture.md).

### 4.2. Living Specs (`SDD 2.0`) & Zero Spec Drift
* **Single-File or Capability Topology:** Supports one `service_spec.md` per service or modular `<service>/specs/<capability>.spec.md` files with a root master index and Mermaid diagram.
* **Delta Specs (`ngpowers sync-delta-spec`) & Current State Only:** Tasks author `[ADDED]`, `[MODIFIED]`, `[REMOVED]`, or sunset-only `[DEPRECATED]` mutation directives in `docs/active/<task_id>/`. On close, `ngpowers sync-delta-spec` adds, updates in place, and physically deletes `[REMOVED]` scenarios while `ngpowers sync-spec` updates `service_spec.md` without storing an in-spec changelog.
* **Ground Truth, Drift & Anti-Slop (`ngpowers detect-spec-drift`, `validate-prd`, `check-doc-slop`):** Verifies every `file:///` link exists on disk, catches undocumented modules or endpoints, and audits RU/EN docs with `ngpowers check-doc-slop` (including `--parity` for bilingual repos).
* **Reverse Documentation (`ngpowers reverse-spec`):** Generates baseline `service_spec.md` drafts directly from legacy codebases or `git diff`.

### 4.3. Isolated Parallel Work in Git Worktrees
* **Branch Isolation & Polyrepo Guards (`ngpowers worktree`):** Spawns `.ngpowers/workspaces/<branch>` linked to the shared `state.db`, prevents accidental root spawns across polyrepo components (`--repo-dir`), and tracks lockstep dependencies via `--link-task <comp>=<dep>`.
* **Automated Environment Setup & Shared Caches:** Isolates `node_modules` via `worktrees.node_modules_mode: "auto"` (CoW / multi-threaded hardlinks with copy fallback), junctions Python `.venv`/`venv` and Go `vendor`, shares Rust `CARGO_TARGET_DIR` / `sccache` caches, and assigns free `.env` TCP ports across Windows/macOS/Linux.
* **Monorepo Sparse-Checkout, Overlaps & Wave Merge:** `--service <name> --sparse` checks out only target subdirectories, `ngpowers worktree overlaps` warns before parallel edits collide, and `ngpowers worktree merge-wave --tasks <ID1,ID2>` merges parallel batches cleanly.

### 4.4. Dual-Layer Memory & Architectural Context
* **Long-Term Project Memory (`ngpowers memory-bank`, `ngpowers task-lifecycle`):** Stores active focus in `.ngpowers/memory_bank/activeContext.md` and `Micro-ADR` rationale in `decisions.md` / `docs/adr/`.
* **Ephemeral Task Scratchpad (`ngpowers scratchpad`):** Gives each task isolated hypotheses and debugging facts that are cleaned up on `ngpowers archive --task <ID>`.

### 4.5. Multi-Stage Quality Gates, TDD & Security
* **Traceability Matrix (`ngpowers traceability`):** Links `purpose.md` / `prd.md` requirements to implementation files and test functions (`test_*`, `Test*`, `it(...)`), catching untested specs and scope creep.
* **TDD & Test Honesty (`ngpowers enforce-coverage`, `ngpowers test-honesty`):** Enforces unit coverage floors and catches skipped tests, empty assertions, and mocked stubs in `<0.5s`; `ngpowers self-heal-runner --verify-red` records pre-implementation failing tests.
* **Policy Engine, ACP `R0–R5` & Guardrails (`ngpowers policy`, `ngpowers acp`):** Ships `6` declarative policies (`POL-SEC/ARCH/QUAL/GOV/OPS/PROD-001`), ISO `YYYY-MM-DD` `risk_acceptance` validation, SHA-256 hash-chained `.ngpowers/audit.jsonl`, line-buffered secret redaction (`GuardrailsMiddleware`), and `acp revoke --scope all`.
* **E2E Scaffolding (`ngpowers e2e-gen`):** Generates Playwright `.spec.ts` skeletons from `Given / When / Then` delta scenarios.
* **Adversarial Review & OWASP Scanner (`ngpowers code-review`, `ngpowers owasp-scan`):** Flags swallowed errors, missing context timeouts, deleted tests, secret/PAN leaks (Luhn-checked), SQL/command injection, weak TLS/JWT, and `:latest` Docker images (with Rust `#[cfg(test)]` masking and worktree-aware exclusions).
* **AST Diff-Mutation Testing (`ngpowers mutate`):** Mutates changed lines only with AST-narrowed test imports, `.ngpowers/mutation.yml`, `--baseline-timeout` / `--max-duration` caps, and ratchet baselines.
* **Diff-First Verify & Risk-Adaptive CISO (`security.risk_adaptive: true`):** Prioritizes changed files from `git diff` and scales CISO depth automatically from `balanced`/`minimal` on docs/UI to ASVS L3 6-phase `maximum` on high-risk diffs.
* **Hybrid Skill Audit (`ngpowers skill-audit`):** Combines `SPEC/ERR/HON/SEC` with external scanners (`SkillSpector`, `cisco-skill-scanner`), SHA-256 lockfile verification (`skills/skill-audit-lock.json`), stale baseline pruning (`--prune-baseline`, `--fail-on-stale-baseline`), and optional `.githooks/pre-push` integration.
* **Circuit Breaker (`ngpowers self-heal-runner`):** Tracks phase attempts in `state.db` and halts repetitive loops after `5` identical consecutive failures.

### 4.6. SDLC Diagnostics & Analytics
* **Sync Diagnostics (`ngpowers diagnose --fix-all`):** Detects orphaned worktrees, uncleaned archived tasks, `TASK_ID_COLLISION`, and `state.db` mismatches.
* **Standalone HTML Reports (`ngpowers db`, `ngpowers telemetry`):** Exports per-feature PR reports (`sdlc_report_<task_id>.html`) and project dashboards (`sdlc_dashboard.html`) with Hotspot File Radar.

### 4.7. Lean Harness & CLI-First (`v2.3.0`): Multi-IDE Hooks, Scope Guard & Harness Eval
* **Ultra-Lean Turn-0 Profile (`mcp_mode: off`, `agent_roster: lean`, `include_admin_skills: false`):** Leaves `0` MCP tools in Turn-0 prompts (`resources` and `bridge` opt-in), mounts `<= 5` stack-matched subagents, and hides `5` rare `admin` skills.
* **Multi-IDE Hooks & Two-Layer Scope Guard (`ngpowers agy-hooks`, `ngpowers dispatch`):** `ngpowers agy-hooks --format <antigravity|claude|cursor>` renders `<= 12`-line `SessionStart` summaries and enforces `.ngpowers_handoff.json` Scope Guard (`in_scope_files` / `out_of_scope_files`), worktree write protection, `run-compact` wrapping, and destructive command blocking in `PreToolUse`. Independently of IDE hooks (including GigaCode), `ngpowers dispatch complete` runs post-hoc `git diff` Scope Audit.
* **Concurrency & Hygiene (`code-map`, `run-compact`, `context-audit`, `hygiene`):** `circuit_breaker.max_parallel_dev_subagents` caps fan-out at `5`, `code-map` caches AST symbols in `.ngpowers/code_map/`, `run-compact` stores full logs and prints the last `30` error lines, and `context-audit` / `prune-context` / `hygiene` rotate `.jsonl` logs (`5.0 MB` default) and clean stale worktrees.
* **Automated Harness Self-Tests (`harness-selftest` / `harness-eval`, `ngpowers test`):** Verifies `8` built-in harness invariants plus custom `.ngpowers/evals/*.yml` cases, in a source checkout runs `ngpowers test --fast | --all --parallel 2`, and exports `context_health`, `cli_telemetry`, and `delegation` ROI via `ngpowers metrics export`. See [Case 10](docs/cases/10-lean-harness-context-budget-and-hooks.md).

---

## 5. CLI Reference (`ngpowers` / `ngp`)

All `110` canonical commands across `9` groups run via `ngpowers <command>` (or `ngp <command>`) with unified `--dir`/`--project-root`, `--json`, and typo recovery (`ngpowers help --search <keyword>` / `ngpowers --help-all`).

<details>
<summary>Browse CLI Commands by Group (Profiles, SDD 2.0, Flow/Policy/ACP, AI-PSLC, Environment, Worktrees, Context, Quality & Security)</summary>

### Profiles, SDD 2.0 Specs, Flow/Policy/ACP & AI-PSLC
| Command | Description |
| :--- | :--- |
| `ngpowers profile <detect\|show\|resolve-skills\|apply-preset>` | Auto-scan repository, inspect profile, and filter skills from `skills/catalog.yml` |
| `ngpowers validate-spec [<path>] [--strict] [--rfc2119]` | Strict native validation for `service_spec.md`, `*.spec.md`, `*.delta.md`, and YAML frontmatter |
| `ngpowers spec-diff [<task>] \| status --all` | Preview `.delta.md` changes pre-merge and show cross-task lock/batch status |
| `ngpowers store <register\|list\|doctor\|acquire-lock\|release-lock>` | Manage central `NGPowers Spec Store` registry and `change_capability_locks` |
| `ngpowers flow <start\|advance\|rework\|takeover\|resume\|status>` | Run declarative YAML Flow Engine graphs with rework loops and `.ngpowers/runs/` logs |
| `ngpowers policy <list\|prevent\|guardian\|evaluate\|resolve\|verify-audit>` | Evaluate `PREVENT/DETECT/ENFORCE` policies and verify SHA-256 `.ngpowers/audit.jsonl` |
| `ngpowers acp <check\|approve\|verify\|revoke\|restore>` | Enforce `R0–R5` autonomy gates, HITL approval tokens, post-verify, and global Kill-Switch |
| `ngpowers pslc <onboard\|doctor\|seed-knowledge\|detect-runtime>` | Detect runtime (`K8s/Compose/Swarm/systemd/local`), onboard Day 0/1/2, and audit PSLC readiness |
| `ngpowers change <assess\|pre-deploy\|post-deploy\|verify-deploy>` | 6-factor deployment risk assessment (including polyrepo) and Day 1 deployment gates |
| `ngpowers runbook <exec\|propose\|approve> --id <id>` | Executable YAML runbooks with `protected_processes` shield, dynamic promotion, and canary demotion |
| `ngpowers ops-triage --service <svc> [--log-file <path> \| --connector <name\|all>]` | Compress logs and `ChangePassport` into `<40`-line digest with AI disclaimer |
| `ngpowers bridge <publish-readiness\|emit-feedback\|warnings\|ingest>` | Bidirectional `PDLC <-> PSLC` contract and `[ADDED] SCN-OPS-*` delta generation |
| `ngpowers drill <record\|status>` | Track manual task quotas and periodic No-AI emergency resilience drills |
| `ngpowers metrics export --format <json\|html\|otel>` | Export DORA, SDD Coverage, Bus-Factor/SPOF, `delegation` ROI, and `cli_telemetry` |
| `ngpowers ontology <validate\|query>` / `ngpowers portfolio status` | Validate/query `ONTOLOGY.yml` and aggregate multi-repo blockers |
| `ngpowers events <init\|validate\|inbox\|proposals\|review\|doctor\|dashboard\|simulate\|compile-ci>` | Orthogonal event addon: `grill-me` wizard, backlog, HITL proposals, Event Doctor, Web Cockpit |
| `ngpowers daemon <start\|stop\|resume\|status\|run-once\|print-service-template>` | Tier 2 Pull-First daemon with Crash Recovery and Zero-Autostart Wakeup |
| `ngpowers test-honesty [--root <dir>]` | Static audit for skipped, assertionless, or stubbed tests |
| `ngpowers audit [--project-root <dir>] [--stacks <list>] [--json]` | Polyglot 7-pillar read-only codebase audit (God-files, coverage, architecture, CISO, E2E, hygiene) |

### Environment, Hooks, Hygiene & Diagnostics
| Command | Description |
| :--- | :--- |
| `ngpowers init [--dir <path>] [--lang <en\|ru>] [--template-pack <name>]` | 7-step interactive wizard (contour, preset, scope/language/template pack, stacks, IDEs, testing tiers, PO/observability) |
| `ngpowers install [--dir <path>] [--preset <name>] [--scope <project\|global>] [--lang <en\|ru>] [--template-pack <name>] [--env <ides...>] [--mcp-mode <off\|resources\|bridge>] [--org-mode <solo\|small_team\|platform_enabling>] [--agent-roster <lean\|full>] [--include-admin-skills\|--no-include-admin-skills]` | Install NGPowers into a project (selective skill junctions/symlinks, language template pack, IDE rules, `.gitignore`, `state.db`, optional `.vscode/mcp.json`) |
| `ngpowers reconfigure [--dir <path>] [--preset <name>] [--lang <en\|ru>] [--template-pack <name>] [--env <ides...>] [--mcp-mode ...] [--org-mode ...] [--agent-roster ...] [--include-admin-skills\|--no-include-admin-skills]` | Switch preset, language, template pack, IDE targets, or profile flags while cleaning deselected environments and preserving `config.yml`/`state.db` |
| `ngpowers templates <list\|show\|fork\|use\|validate> [OPTIONS]` | Manage built-in `en`/`ru` and custom project (`.ngpowers/template-packs/`) or global (`~/.ngpowers/template-packs/`) template packs (folder basename = pack ID; supports copy/rename reuse and `extends`) |
| `ngpowers update [--dir <path>] [--mcp-mode ...] [--org-mode ...] [--agent-roster ...] [--include-admin-skills\|--no-include-admin-skills]` | Non-destructively refresh links, hooks, stale `scripts` links, and MCP config without overwriting `.ngpowers/config.yml` |
| `ngpowers uninstall [--dir <path>]` | Remove NGPowers links and managed hooks cleanly while keeping user configs and `state.db` |
| `ngpowers doctor [--dir <path>] [--fix] [--json]` | Check `FRAMEWORK_ROOT`/`PROJECT_ROOT` isolation, `state.db`, config schema sync, scanners, and links |
| `ngpowers network <status\|resolve\|probe\|reset\|flush> [--json]` | Inspect `.dev` -> `.ru` mirror failover, sticky negative-cache (`~/.config/ngpowers/`), and endpoint overrides |
| `ngpowers diagnose [--fix-all]` | Detect and repair worktree/`state.db`/archive drift, `TASK_ID_COLLISION`, and polyrepo orphans |
| `ngpowers setup-hooks [--with-pre-push]` | Install Git `pre-commit`, `post-checkout`, `post-merge`, and optional `pre-push` (`skill-audit` + diff-mutation) |
| `ngpowers agy-hooks --format <antigravity\|claude\|cursor> --event <SessionStart\|PreToolUse\|PostToolUse\|Stop>` | Deterministic hook handler and hardware Scope Guard for Antigravity, Claude Code, and Cursor |
| `ngpowers context-audit [--strict] [--json]` | Audit Turn-0 budgets (`AGENTS.md`/`GEMINI.md`/`CLAUDE.md`), `.agents/rules/*.md`, `file:///` links, bloat, memory, and MCP tools |
| `ngpowers prune-context [--dry-run\|--apply] [--json]` | Inspect and prune bloated context, empty worktrees, and stale logs |
| `ngpowers hygiene [--rotate-logs] [--prune-empty-worktrees] [--max-mb 5.0] [--json]` | Compress `.jsonl` logs `> 5.0 MB` to `.gz`, audit oversized artifacts, and remove empty directories |
| `ngpowers skill-audit [--since <ref>\|--all] [--scanners auto\|native\|all] [--verify-lock\|--update-lock] [--fail-on low\|medium\|high] [--prune-baseline] [--fail-on-stale-baseline]` | Hybrid skill security/quality audit (`SPEC/ERR/HON/SEC` + external scanners + SHA-256 lockfile; alias `audit-skills`) |
| `ngpowers quick-validate <skill_dir> [--strict]` | Strict `SKILL.md` metadata, byte-budget, and guardrail validator |
| `ngpowers harness-selftest` / `ngpowers harness-eval [--json]` | Self-test `8` core harness contracts (`mcp_v2_contract`, Turn-0, hooks) and `.ngpowers/evals/*.yml` |
| `ngpowers test [--fast \| --integration \| --all] [--parallel N]` | Run tests from an NGPowers source checkout. An empty suite returns exit code `1` |
| `ngpowers --version` / `-V` / `ngpowers version --bump X.Y.Z` / `ngpowers mcp [--mode off\|resources\|bridge]` | CLI version (`2.3.0`), SSOT version bumps, and optional MCP 2.0 server |

### Tasks, Memory & Isolated Worktrees
| Command | Description |
| :--- | :--- |
| `ngpowers begin-task --task <ID> [--title ...] [--service <svc>] [--json]` | Composite start/resume: `TaskLifecycleFSM` + unified context + optional AST skeleton |
| `ngpowers checkpoint --task <ID> [--file <path>] [--add-fact ...] [--state <STATE>]` | Atomic dev checkpoint: `fast-lint` + `scratchpad` update + FSM transition |
| `ngpowers worktree spawn <branch> --task-id <ID> [--repo-dir <path>] [--link-task <comp>=<dep>] [--service <svc> --sparse]` | Spawn isolated Git Worktree with shared Rust/Python caches, lockstep links, `node_modules` isolation, and `state.db` entry |
| `ngpowers worktree dashboard [--watch]` | Live status table of active worktrees, SDLC phases, and tasks |
| `ngpowers worktree overlaps` | Detect overlapping modified files across parallel worktrees before merging |
| `ngpowers worktree merge <branch>` / `merge-wave --tasks <ID1,ID2>` / `stop <branch>` | Run Phase 4 gate, merge branch or wave into `target_branch`, stop services, archive, and remove worktree |
| `ngpowers dispatch <prepare\|complete\|status\|metrics> [args]` | Prepare typed subagent handoff envelopes, run post-hoc `git diff` Scope Audit on completion, and compute ROI |
| `ngpowers state <action> [args]` | Direct `state.db` CLI (`init-task`, `update-phase`, `board-transition`, `task-events`, `consume-events --ack`, `get-next-task-id`, `report`, `export-dashboard`) |
| `ngpowers task-lifecycle <init\|status\|transition\|record-adr\|archive-adrs>` | Drive deterministic task state transitions (FSM) and Micro-ADRs |
| `ngpowers run-preflight [--epic <E> [--wave <N>] \| --task <T>] [--json]` | Pre-Flight Reality Check (missing files, post-spec commits) and parallel wave planner (alias `epic-plan`) |
| `ngpowers activate-subtask --epic <E> [--task <T> \| --wave <N>]` | Generate compact `docs/active/<TASK>/task.md` (`track=epic_slice`) with `source_spec` link |
| `ngpowers memory-bank <init\|read\|update>` | Manage `.ngpowers/memory_bank/` (`activeContext.md`, `progress.md`, `systemPatterns.md`) |
| `ngpowers scratchpad --task <ID> [--objective "..."] [--add-fact "..."] [--add-hypo "..."] [--next-action "..."] [--compact]` | Manage per-task ephemeral scratchpad notes |
| `ngpowers archive --task <ID>` | Archive finished task artifacts into `docs/archive/YYYY/QX/` and clear scratchpad |

### Context, Living Specs & Fast Protocols
| Command | Description |
| :--- | :--- |
| `ngpowers context-slice --task <ID> --phase <0-4> [--max-tokens 8000]` | Extract phase- and role-tailored specification slices |
| `ngpowers code-map [--component <name>] [--max-lines <N>] [--json]` | Cache compact AST symbol maps in `.ngpowers/code_map/<component>.md` |
| `ngpowers run-compact [--max-error-lines 30] -- <cmd>` | Run noisy commands, archive full log to `.ngpowers/logs/`, and print last `30` error lines |
| `ngpowers repo-skeletonizer <path>` | Compress files or directories to public types, interfaces, and signatures via AST |
| `ngpowers compact-code <file>` | Strip private function bodies from a source file |
| `ngpowers check-refactor-impact --symbol <Name>` | Find all callers/usages of a type, interface, or function prior to refactoring |
| `ngpowers impact-analyzer` | Compute dependency graph and blast radius for the current `git diff` |
| `ngpowers reverse-spec --dir <path>` | Reverse-engineer existing source code into a draft `service_spec.md` |
| `ngpowers sync-spec --service <path>` | Synchronize package and file topology inside `service_spec.md` |
| `ngpowers sync-delta-spec --delta <file> [--baseline <file>]` | Apply `[ADDED]/[MODIFIED]/[REMOVED]/[DEPRECATED]` directives from `.delta.md` to baseline specs |
| `ngpowers detect-spec-drift` | Detect discrepancies between current code structure and `service_spec.md` |
| `ngpowers check-doc-slop --file <path> [--profile <kind>] [--mode advisory\|strict] [--parity]` | Deterministic RU/EN anti-slop linter and EN/RU parity checker (aliases `deslop`, `doc-craft`) |
| `ngpowers fast-track --action <start\|close> [--desc "..."] [--file <path>] [--repo-dir <comp>] [--task <ID>]` | Two-phase micro-edit protocol without full PRD overhead (with polyrepo `--repo-dir` inference) |
| `ngpowers hotfix --action <start\|close> [--desc "..."] [--task <ID>] [--root-cause "..."] [--resolution "..."]` | Two-phase emergency fix with automated postmortem and `OpsFeedbackEvent` |

### Quality Gates, Testing, Triage & Security
| Command | Description |
| :--- | :--- |
| `ngpowers validate-purpose --file <path>` | Validate `purpose.md` completeness (Phase 0) |
| `ngpowers validate-prd --file <path>` | Validate `prd.md` sections, Mermaid diagrams, and physical `file:///` links (Phase 1) |
| `ngpowers validate-plan --file <path>` | Validate step-by-step `task.md` breakdown (Phase 2) |
| `ngpowers validate-coder --task <ID>` | Validate Phase 3 completion and `prd.md` file scope compliance |
| `ngpowers validate-verify <ID>` | Final Phase 4 gate before branch merge and archival |
| `ngpowers fast-lint <file>` | Instant syntax, formatting, and compiler check after file save |
| `ngpowers traceability --specs-dir <dir> --tests-dir <dir>` | Build bidirectional `PRD <-> Code <-> Tests` traceability matrix |
| `ngpowers code-review [--diff-target <ref>]` | Automated 4-axis `git diff` audit (quality, security, resilience, tests) |
| `ngpowers owasp-scan [--task <ID>] [--strict]` | Static scan for OWASP risks, secret leaks, injections, and TLS/JWT misconfigurations |
| `ngpowers enforce-coverage` | Enforce unit test coverage thresholds and TDD Red-Green discipline |
| `ngpowers mutate [--diff\|--staged\|--since <ref>\|--config .ngpowers/mutation.yml] [--max-mutants N] [--max-duration SEC] [--baseline-timeout SEC] [--min-score PCT\|--advisory]` | Local AST diff-mutation runner with narrowed test imports and strict time caps (alias `mutation-test`) |
| `ngpowers validate-api-contract` | Verify OpenAPI / Protobuf schemas match implemented routes |
| `ngpowers e2e-gen --spec <delta.md> [--scenario <ID>]` | Generate Playwright `.spec.ts` test templates from `### [SCN-*]` delta scenarios |
| `ngpowers self-heal-runner <target>` | Run tests with compact error extraction for bounded auto-fix loops |
| `ngpowers triage-go <build\|lint\|test>` | Triage Go build, vet, and tests into top-3 compact JSON errors |
| `ngpowers triage-rust <check\|build\|lint\|test>` | Triage `cargo check`, build, `clippy`, and Rust tests into top-3 JSON errors |
| `ngpowers triage-csharp <check\|build\|lint\|test>` | Triage C# / .NET (`dotnet` / `csc.exe` / `MSBuild`) builds, Roslyn analyzers, and tests |
| `ngpowers triage-frontend <build\|lint\|typecheck>` | Triage frontend build, ESLint, and TypeScript errors into top-3 JSON errors |
| `ngpowers triage-qa <playwright\|go-test>` | Triage Playwright E2E and integration test suites |
| `ngpowers triage-db <dir>` | Static analysis of SQL migrations for blocking DDL and idempotency |
| `ngpowers triage-security <gosec\|govulncheck\|cargo-audit\|cargo-deny\|dotnet-vuln\|npm-audit\|trivy\|owasp-scan>` | Orchestrate security scanners and CVE reachability checks |
| `ngpowers telemetry status\|preview\|disable\|enable [--scope local\|remote\|all] [--global]` | Inspect telemetry status, preview local payload, or toggle contours |

</details>

---

## 6. MCP 2.0 Server (`off` by default, non-duplicating layer)

NGPowers enforces **CLI-First with zero duplicated MCP wrappers** (`ngpowers mcp [--mode off|resources|bridge]`, requiring `mcp>=1.0.0` via `pip install ".[mcp]"`):
- **`mcp_mode: off` (default):** **`0` tools, `0` resources** — no server spawns and Turn-0 MCP schema overhead is zero. All imperative operations run via the `ngpowers` CLI (`ngpowers begin-task`, `ngpowers checkpoint`, etc.), backed by `GuardrailsMiddleware` (input sanitization + output secret redaction) and ACP Kill-Switch (`acp revoke --scope all`).
- **`mcp_mode: resources` (`--mode resources`):** **`0` tools** and **`5` read-only MCP Resources** served in-process:
  - `ngpowers://status` — project root, framework version, active tasks, and worktrees;
  - `ngpowers://tasks` — non-archived tasks from SQLite `state.db`;
  - `ngpowers://task/{task_id}` — unified task context snapshot;
  - `ngpowers://worktrees` — active Git worktree summary;
  - `ngpowers://events/inbox` — incident and error-group queue from the `events` addon.
- **`mcp_mode: bridge` (`--mode bridge`):** the same **`5` resources** plus **`1` dynamic CLI bridge `ngpowers_cli(command, args)`** (resolves commands from [`ngpowers/cli/catalog.py`](ngpowers/cli/catalog.py) plus read-only `doctor`, `version`, `list`, `help`, blocking `run` and `mcp` for shell-less clients).

Both `ngpowers_cli` in `bridge` mode and the `ngpowers` CLI share `GuardrailsMiddleware` and ACP Kill-Switch (`acp revoke --scope all`). From an NGPowers source checkout, run `ngpowers test --fast` for quick inner-loop verification or `ngpowers test --all --parallel 2` for full parallel execution.

The wheel and sdist omit framework tests. In an installed project, use `ngpowers doctor` and `ngpowers harness-selftest`. If no tests are found, `ngpowers test --json` reports `passed: false` and exits with code `1`.

The Release workflow builds and tests packages on manual runs without publishing. Pushing a release tag such as `v2.3.0` on a commit from `master` publishes the tested wheel and sdist to TestPyPI. After checksum and installation checks, a required reviewer must approve the `pypi` deployment in GitHub Actions. The workflow publishes the same files to PyPI, verifies them again and creates the GitHub Release.

---

## 7. Repository & Target Project Layout

### Framework Repository (`FRAMEWORK_ROOT`)
```text
NGPowers/
├── README.md                    # English landing page & documentation hub
├── README.ru.md                 # Russian 1-to-1 mirror of README.md
├── pyproject.toml               # Package config, [mcp]/[audit] extras, CLI entrypoints (ngpowers, ngp)
├── setup.py                     # Declarative asset packaging (skills/rules/templates/agents/.githooks) into share/ngpowers
├── plugin.json                  # Plugin manifest listing all 54 skills
├── agents/                      # 9 declarative subagent role profiles (ngpowers-*.md, including PO)
├── ngpowers/                    # Pure Python CLI-first package (cli, core, sdlc, specs, quality, security, ops, events, skills_tools, mcp)
├── skills/                      # 54 declarative skills (catalog.yml + SKILL.md + references/)
├── rules/                       # Framework rules and Language Policy (RULES.md, ngpowers.mdc)
├── templates/                   # Built-in EN templates (default) + packs/ru/, product-context/OST/backlog, events_config.yml, security/, 9 YAML flows, policies, runbooks, ONTOLOGY.yml
├── .githooks/                   # Git hooks (pre-commit, post-checkout, post-merge, optional 2-stage pre-push: skill-audit + diff-mutation)
├── docs/                        # Bilingual EN/RU docs, adoption modes, benefits, skill-audit-report.md, 25s demo (demo/), 10 cases (cases/)
└── tests/                       # List framework test modules with ngpowers test --list
```

### `.ngpowers/` Inside Target Project (`PROJECT_ROOT`)
```text
<PROJECT_ROOT>/
├── .ngpowers/
│   ├── config.yml               # Project manifest (framework_root/project_root paths, stack, Git branches)
│   ├── profile.yml              # Active preset, scope (project|global), stack, and autonomy ceiling
│   ├── state.db                 # Local SQLite DB (WAL: tasks, phases, defects, vulnerabilities, locks, drills)
│   ├── audit.jsonl              # Tamper-evident SHA-256 hash chain for Policy Engine and Runbooks
│   ├── memory_bank/             # Long-term memory (activeContext.md, progress.md, systemPatterns.md)
│   ├── code_map/                # Cached AST symbol indexes (ngpowers code-map)
│   ├── evals/                   # Custom project harness evaluation scenarios (*.yml for harness-eval)
│   ├── logs/                    # Full command logs from run-compact
│   ├── runs/                    # Declarative Flow Engine node logs (Run Console)
│   ├── runbooks/                # Local and dynamic YAML Runbooks (dynamic/ | custom/)
│   ├── services/                # Git-as-Code service passports (.ngpowers/services/*.yml)
│   ├── knowledge/               # Git-as-Code Knowledge Mesh cards (.ngpowers/knowledge/seed.yml)
│   ├── workspaces/              # Isolated Git Worktrees (.ngpowers/workspaces/<branch>)
│   ├── reports/                 # Per-feature HTML reports and project dashboard
│   └── skills/ • rules/ ...     # Asset junctions under --scope project (stored in $NGPOWERS_HOME under --scope global)
├── service_spec.md              # Global master index of project living specifications
└── docs/
    ├── epics/                   # Decomposed epics and autonomous subtask specs
    ├── active/                  # In-flight tasks (purpose.md, prd.md, task.md, *.delta.md)
    └── archive/                 # Quarterly completed task archive (YYYY/QX/)
```

---

## 8. Privacy, Telemetry & License

NGPowers separates **local** execution spans (`.ngpowers/telemetry.jsonl`, never sent anywhere) from **anonymous remote** CLI telemetry (`telemetry.ngpowers.dev` with automatic `.ru` failover, bounded FIFO spool `500` events / `512 KB`, sticky TTL `12h`, `.dev` re-probe every `60m`). Both follow a privacy-first opt-out model collecting only strict allowlisted metadata (commands, presets, OS, IDE, canonical error codes) — **never** source code, file paths, repository/branch/task names, prompts, raw tracebacks, secrets, or IP addresses (full policy at [`https://ngpowers.dev/privacy`](https://ngpowers.dev/privacy)):

```bash
# Instant opt-out via environment variables (also auto-disabled in CI: CI, GITHUB_ACTIONS, GITLAB_CI, JENKINS_URL, BUILDKITE, TF_BUILD)
export NGPOWERS_TELEMETRY=0              # disables both contours (NGPOWERS_LOCAL_TELEMETRY=1 keeps local logs)
export NGPOWERS_DISABLE_TELEMETRY=1      # disables both contours
export NGPOWERS_REMOTE_TELEMETRY=0       # remote only (0|1)
export NGPOWERS_OFFLINE=1                # disables remote network traffic
export NGPOWERS_MIRROR=auto              # auto | dev | ru | off
export DO_NOT_TRACK=1                    # disables remote telemetry

# Inspect status, preview outgoing payload locally (0 network), and persist opt-out (project or --global)
ngpowers telemetry status --json
ngpowers telemetry preview --json
ngpowers telemetry disable --scope remote
ngpowers telemetry disable --scope all --global
ngpowers config set telemetry.local_enabled false
```

* **Telemetry transparency:** A single-line notice is printed once per machine on first `ngpowers init` (or `ngpowers doctor` when not yet shown); errors or unreachable mirrors never affect CLI exit codes.
* **License:** Released under the [MIT License](LICENSE).
* **Community & Security:** See [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md), and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).

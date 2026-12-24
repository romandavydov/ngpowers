[English](benefits-and-architecture.md) | [Русский](benefits-and-architecture.ru.md)

# NGPowers Benefits & Internal Architecture

Most failures in AI-assisted engineering trace back to six recurring bottlenecks: **context window overflow** ("Lost in the Middle"), **documentation drift** (Spec Drift), **parallel agent branch collisions**, **dishonest green tests** (stub assertions and skipped tests), **uncontrolled production mutations**, and **team skill atrophy**.

Below are the concrete deterministic mechanisms inside NGPowers that eliminate each failure mode.

---

## 1. 4-Layer Context Compression & Token Savings

Loading an entire `prd.md`, 800-line source files, and raw `go test` / `pytest` / `tsc` logs burns context limits and degrades model reasoning. NGPowers filters payloads through four layers before they enter the prompt.

| Tool / Module | Mechanism | Effect |
| :--- | :--- | :--- |
| [context_slice.py](../ngpowers/sdlc/context_slice.py) (`ngpowers context-slice`) | Extracts only the `purpose.md`, `prd.md`, and `task.md` sections needed for the active phase (`0–4`) and role (`--service` / frontend / backend) | Frontend agents see UI contracts and API routes without reading SQL DDL migrations |
| [repo_skeletonizer.py](../ngpowers/sdlc/repo_skeletonizer.py) (`ngpowers repo-skeletonizer`, `ngpowers code-map`), [compact_code_context.py](../ngpowers/sdlc/compact_code_context.py) | AST analysis keeps imports, types, interfaces, classes, and signatures with docstrings while stripping method bodies; `code-map` caches persistent indexes under `.ngpowers/code_map/` | Shrinks large files (`>300` lines) by **70–85%** |
| Triage runners (`triage-go`, `triage-rust`, `triage-csharp`, `triage-python`, `triage-frontend`, `triage-qa`, `triage-security`), [ops_triage.py](../ngpowers/ops/ops_triage.py), and [run_compact.py](../ngpowers/cli/run_compact.py) (`ngpowers run-compact`) | Execute builds/tests or parse logs in subprocesses and return compact JSON with only the **top 3 errors** (top 10 severity-sorted findings for `triage-security`; `<40` lines for Ops; `run-compact` stores full logs in `.ngpowers/logs/` and prints the last `30` error lines) | Keeps thousands of passing or repetitive log lines out of context |
| [state_db.py](../ngpowers/core/state_db.py) (`get_unified_context_summary`), [scratchpad_manager.py](../ngpowers/sdlc/scratchpad_manager.py), [memory_bank.py](../ngpowers/sdlc/memory_bank.py) | Maintain a unified task snapshot (`<250` tokens) and split memory into long-term (`activeContext.md` + Micro-ADR) and per-task ephemeral notes (`scratchpad.md`) | Next session restores task state in 1 call without re-reading chat history |
| **CLI-First + Lean MCP 2.0 + Lean Roster** ([ngpowers/mcp/server.py](../ngpowers/mcp/server.py), [profile_manager.py](../ngpowers/cli/profile_manager.py)) | Defaults to `mcp_mode: off` (`0` MCP tools, 100% via `ngpowers` CLI; `resources` offers `5` read-only URIs and `bridge` offers `1` `ngpowers_cli` bridge), `agent_roster: lean` (`<= 5` subagents), and `include_admin_skills: false` | Eliminates Turn-0 MCP schema bloat and dual maintenance |
| **Language Policy (`Agent Layer = EN` / `Public Docs = EN+RU`)** in [rules/ngpowers.mdc](../rules/ngpowers.mdc) and `57` `SKILL.md` files | Agent rules, skills, role profiles, handoffs, and security cards use concise English, while public repo docs stay 1-to-1 EN/RU (`README.md`/`README.ru.md`) and user task docs (`purpose.md`/`prd.md`) match the user's language | Cuts system/skill prompt overhead by **~41% (~56.7k tokens)** and improves gate adherence |

### How It Flows in Practice
```mermaid
flowchart LR
    RAW["Raw Code (>500 lines) + Build Logs (3000 lines) + Full PRD"]
    SLICE["context_slice + repo_skeletonizer + triage_*"]
    DB["state.db + scratchpad.md (<250 tokens)"]
    AGENT["Focused Agent Context (signatures, top-3 errors, active phase)"]

    RAW --> SLICE --> AGENT
    DB --> AGENT
```

---

## 2. SDD 2.0 Living Specs & Zero Spec Drift

Static `docs/` directories rot within days of a release. NGPowers enforces documentation as a verifiable contract:

* **Verified Ground Truth Links (`file:///`):** [validate_prd.py](../ngpowers/specs/validate_prd.py) and [validate_spec.py](../ngpowers/specs/validate_spec.py) verify that every `` `[component](file:///path/to/file)` `` reference physically exists in the repository.
* **Two Spec Topologies:** Single-file `service_spec.md` (or `frontend_spec.md`) for focused services, or modular `<service>/specs/<capability>.spec.md` capabilities with YAML frontmatter, `### [SCN-*]` (`Given / When / Then`) scenarios, and optional `--rfc2119` (`MUST` / `SHALL`) checks.
* **Delta Specs (`.delta.md`) & Current State Only (No In-Spec Changelogs):** Active tasks author mutation directives (`[ADDED]`, `[MODIFIED]`, `[REMOVED]`, or sunset-only `[DEPRECATED]`) under `docs/active/<task_id>/`. Living specs document current state only (Git tracks history, `Micro-ADR` records rationale, `CHANGELOG.md` tracks releases). Before merging:
  * `ngpowers spec-diff --task <ID>` previews post-merge spec changes (additions, in-place updates, and `[REMOVED]` deletions).
  * `ngpowers validate-delta --task <ID>` (`ngpowers validate-delta`) blocks undeclared edits (Scope Creep), and `ngpowers validate-spec` warns on in-spec changelog sections (`IN_SPEC_CHANGELOG_DETECTED`).
  * `ngpowers sync-delta-spec` / `ngpowers archive` merges directives into `service_spec.md` or `*.spec.md` (deleting `[REMOVED]` entries and updating topology lines via `ngpowers sync-spec`).
* **Drift, Anti-Slop & Bilingual Parity ([check_doc_slop.py](../ngpowers/specs/check_doc_slop.py), [doc_parity.py](../ngpowers/specs/doc_parity.py), [doc_fact_lock.py](../ngpowers/specs/doc_fact_lock.py)):** `ngpowers detect-spec-drift` flags code paths missing from `service_spec.md`, while `ngpowers check-doc-slop` audits RU/EN prose (`documentation.anti_slop: {mode, max_score}`), `--parity` checks 1-to-1 EN/RU doc alignment, and `--fact-lock` verifies zero dropped facts or Unicode homoglyphs after rewrites.
* **Zero-Duplication `epic_slice` & Byte Budgets (`documentation.size_budgets`):** `ngpowers activate-subtask` writes a slim `task.md` referencing `source_spec` in `docs/epics/` without copying `purpose.md`/`prd.md`, and `ngpowers run-preflight` verifies file drift before Phase 3 within configured caps (`purpose <= 8 KB`, `prd <= 18 KB`, `task <= 8 KB`, `walkthrough <= 8 KB`).
* **Aligned Templates, Packs & Validators:** [templates/prd.md](../templates/prd.md), [templates/service_spec.md](../templates/service_spec.md), [templates/frontend_spec.md](../templates/frontend_spec.md), [templates/intent_lite.md](../templates/intent_lite.md), and [templates/walkthrough.md](../templates/walkthrough.md) match validator schemas out of the box, with built-in `en`/`ru` packs and reusable project/global template packs (`ngpowers templates`).

---

## 3. Conflict-Free Parallel Delivery in Git Worktrees

Running multiple agents or background fixes in one working tree causes `git checkout` collisions and corrupted test runs:

* **Physical Branch Isolation ([ngpowers/sdlc/worktree.py](../ngpowers/sdlc/worktree.py)):** Each task spawns `.ngpowers/workspaces/<branch-name>` with a persistent `artifact_dir` and shared repository `state.db`.
* **Light Tracks & Polyrepo `fast-track`:** `ngpowers fast-track` and `ngpowers hotfix` tag `track="fast_track"` / `track="hotfix"` in `spawn_worktree`; in polyrepo layouts `fast-track` accepts `--repo-dir` (or infers the repo from `--file`), cleans caches before merge, and commits without false Phase 4 blocks.
* **Automated Environment Setup & Shared Caches:** Isolates `node_modules` via `worktrees.node_modules_mode: "auto"` (CoW / hardlinks with `.pnpm` relinking), junctions `.venv`/`venv`, shares Rust caches (`CARGO_TARGET_DIR` / `sccache`, including nested Cargo workspaces), binds free `.env` TCP ports (`PORT`, `SERVER_PORT`, `APP_PORT`, `SERVER_ADDRESS`) across Windows/macOS/Linux, exposes `ngpowers worktree stop`, links lockstep repos via `--link-task <comp>=<dep>`, and supports `--service <name> --sparse` checkouts.
* **Overlap Radar, Wave Merge & `Spec Store`:** `ngpowers worktree overlaps` detects shared edits before `merge`, `ngpowers worktree merge-wave --tasks ...` merges parallel waves cleanly, `ngpowers store acquire-lock` locks shared capabilities, and polyrepo guards reject misplaced root spawns.

---

## 4. Multi-Layer Honest Quality Gates (Anti-Slop Verification)

Coding agents often weaken assertions, skip failing tests, or commit stubs to report green status. NGPowers separates verification from code generation:

* **Test Honesty Scanner ([validate_test_honesty.py](../ngpowers/quality/validate_test_honesty.py)):** Scans test suites in `<0.5s` for `t.Skip()`/`pytest.mark.skip`, assertionless tests, stub mocks, and mid-test DB wipe hooks.
* **Traceability Matrix ([traceability_engine.py](../ngpowers/specs/traceability_engine.py)):** Connects spec scenarios to implementation files and test functions (`test_*`, `Test*`, `it(...)`), surfacing untested requirements.
* **Adversarial Code Review ([run_code_review.py](../ngpowers/quality/run_code_review.py)):** Audits `git diff` for swallowed errors (`except: pass`, `_ = err`), missing timeouts, and deleted tests.
* **CISO Security Scanner (OWASP Top 10:2025) ([ngpowers/security/owasp_scan.py](../ngpowers/security/owasp_scan.py)):** Statically catches secrets (including AI/Cloud tokens and Luhn-validated card PANs), SQL/LDAP/Command injections, disabled TLS checks (`InsecureSkipVerify`), weak JWT configs, and `:latest` `Dockerfile` tags, masking Rust `#[cfg(test)]` blocks inside `.ngpowers/workspaces/*` using [templates/security/INDEX.md](../templates/security/INDEX.md).
* **AST Diff-Mutation Testing ([mutation_runner.py](../ngpowers/quality/mutation_runner.py)):** Mutates changed lines only using AST-narrowed test imports, `.ngpowers/mutation.yml`, and `--baseline-timeout` / `--max-duration` limits.
* **Diff-First Verification & Risk-Adaptive CISO:** `ngpowers validate-verify`, `ngpowers test-honesty`, and `ngpowers detect-spec-drift` prioritize `git diff` targets, while [ngpowers/security/surface_mapper.py](../ngpowers/security/surface_mapper.py) and [ngpowers/security/validate_audit.py](../ngpowers/security/validate_audit.py) automatically escalate `security.risk_adaptive: true` to ASVS L3 on high-risk paths (`high_risk_path_patterns`) and run lighter checks on UI/doc diffs.
* **Hybrid Skill Audit ([skill_audit.py](../ngpowers/security/skill_audit.py)):** Combines `SPEC/ERR/HON/SEC` checks with external scanners (`SkillSpector`, `cisco-skill-scanner`), excludes local `data/` dirs, prunes stale baselines (`--prune-baseline`, `--fail-on-stale-baseline`), verifies SHA-256 lockfiles, and hooks into `.githooks/pre-push`.
* **Circuit Breaker ([track_token_budget.py](../ngpowers/sdlc/track_token_budget.py)) & Self-Heal ([self_heal_runner.py](../ngpowers/quality/self_heal_runner.py)):** Record phase attempts in `state.db` and halt loops after `>5` consecutive identical errors.

---

## 5. Flow Engine, Policy Engine & Agent Control Plane (ACP `R0–R5`)

Three dependency-free declarative engines govern strict delivery and production execution:

1. **Declarative YAML Flow Engine ([flow_engine.py](../ngpowers/sdlc/flow_engine.py)):** `9` built-in graphs (`product-discovery`, `full-sdd`, `epic-slice`, `lite`, `fast-track`, `hotfix`, `pslc-triage`, `pslc-change-release`, `pslc-service-onboarding`) with rework loops (`on_rework`), human takeover/resume, and `.ngpowers/runs/` Run Console logs.
2. **Policy Engine ([policy_engine.py](../ngpowers/core/policy_engine.py)):**
   * Checkpoints: `PREVENT` -> `DETECT` (`guardian_check`) -> `ENFORCE`.
   * 6 default policies in [default_policies.yml](../templates/policies/default_policies.yml): `POL-SEC-001` (secrets and HIGH/CRITICAL findings), `POL-ARCH-001` (spec validity), `POL-QUAL-001` (open QA defects and test honesty), `POL-GOV-001` (`accountable_human` in `strict`), `POL-OPS-001` (`rollback_plan_ref` in `strict`), and `POL-PROD-001` (evidence-backed backlog and Outcome Review).
   * 3 resolution paths (`fix`, `risk_acceptance` requiring valid ISO date `YYYY-MM-DD`, `policy_tech_debt`) written to a tamper-evident SHA-256 hash chain in `.ngpowers/audit.jsonl` (`ngpowers policy verify-audit`).
3. **Agent Control Plane ([acp_gate.py](../ngpowers/core/acp_gate.py)):**
   * Autonomy levels `R0–R5` scoped by environment (`local` / `stage` / `prod`), reversibility, and `rollback_plan`.
   * Issues non-empty HITL approval tokens (`acp approve`), runs post-action verification (`acp verify`), and enforces an instant global Kill-Switch (`acp revoke --scope all`) blocking all mutating CLI/MCP actions while keeping read-only diagnostics available.

---

## 6. Closed-Loop `PDLC <-> AI-PSLC` & Skill Atrophy Protection

Delivery and operations stay disconnected in most teams: midnight incidents get patched without updating specifications or regression suites.

```mermaid
flowchart LR
    REL["Feature Release (PDLC Phase 4)"] -->|"ngpowers bridge publish-readiness"| PKG["OpsReadinessPackage + ChangePassport"]
    PKG -->|"Guides triage & runbooks"| OPS["Operations (AI-PSLC)"]
    OPS -->|"Incident / Runbook Gap"| FDB["ngpowers bridge emit-feedback"]
    FDB -->|"Generates [ADDED] SCN-OPS-*"| DELTA["docs/active/OPS-.../*.delta.md + Knowledge Mesh"]
    DELTA -->|"Next PDLC Sprint"| REL
```

* **Safe Runbooks ([runbook_engine.py](../ngpowers/ops/runbook_engine.py)):** Agent-proposed runbooks start as `CANDIDATE`, require `--dry-run` and `--approver` before live execution, never touch `protected_processes` (`postgres`, `sshd`, etc.), and auto-demote back to HITL after 2 consecutive failures (canary demotion).
* **Anti-Atrophy Drills, Knowledge Mesh Dedup & Pragmatic PSLC Hooks:** [drill_tracker.py](../ngpowers/ops/drill_tracker.py) tracks manual work and `no_ai_drill` cadence, `knowledge_node_upserted` events deduplicate by content hash, and pragmatic PSLC hooks highlight gaps without alert fatigue.

---

## 7. Internal Framework Hardening & Runtime Safety

Since `v2.0.0`, NGPowers has enforced defense-in-depth across its own runtime surface:

* **Unified Kill-Switch & Guardrails across CLI and MCP 2.0 ([ngpowers/cli/main.py](../ngpowers/cli/main.py), [ngpowers/mcp/server.py](../ngpowers/mcp/server.py)):** Active `acp revoke --scope all` blocks mutating calls in both `ngpowers` CLI (including worktrees, runbooks, `begin-task`, `checkpoint`, `task-lifecycle`, `events`) and `ngpowers_cli` (where read-only `doctor`, `version`, `list`, `help` remain allowed), while `_RedactingStream` and `GuardrailsMiddleware` sanitize inputs and redact unquoted `KEY=VALUE` secrets and URI passwords in all outputs.
* **Path Traversal & Command Injection Protection:** `task_id` and `runbook_id` pass `validate_safe_identifier()` and `ensure_within_root()` ([ngpowers/core/config.py](../ngpowers/core/config.py)), branches pass `_validate_branch_name()`, and external tools execute via argument lists (`shell=False`).
* **Cross-Platform Runtime Reliability:**
  * SQLite in [state_db.py](../ngpowers/core/state_db.py) uses `WAL`, `timeout=30.0`, `PRAGMA busy_timeout=30000`, `PRAGMA user_version` schema caching in [state_db_schema.py](../ngpowers/core/state_db_schema.py), and re-entrant context management (`with StateDB(...) as db:`), with outbox/cursor primitives in [state_db_events.py](../ngpowers/core/state_db_events.py) (`task_events`, `event_cursors`, optimistic `tasks.version` locking, `idempotency_key`) and board/HITL tables in [state_db_board.py](../ngpowers/core/state_db_board.py) (`human_prompts`, `board_commands`, Context Brief v4 fields).
  * `subprocess.run(..., text=True)` sets `encoding="utf-8", errors="replace"` to prevent Windows CP1251/CP1252 crashes.
  * `get_project_root()` skips `$HOME/.ngpowers` and `$NGPOWERS_HOME` inside nested Git repositories.
  * Installs cleanly via editable mode (`pip install -e .`) or standalone wheel (`uv tool install ngpowers` / `pip install .` via [setup.py](../setup.py) assets in `share/ngpowers/`). Ephemeral `uvx` runs automatically copy assets locally instead of symlinking into `uv` cache, and `ngpowers doctor` flags dangling links or ephemeral paths.
  * [ngpowers/cli/installer.py](../ngpowers/cli/installer.py) writes dual-schema `.vscode/mcp.json` (`mcpServers` + `servers`) and manages isolated `.gitignore` blocks without touching user entries.
  * [network.py](../ngpowers/core/network.py) and [mirror_state.py](../ngpowers/core/mirror_state.py) provide bounded stdlib HTTP (`800ms` connect / `1200ms` read / `1500ms` deadline), DNS sinkhole and DPI block detection, `.dev` -> `.ru` sticky failover (`12h` TTL in `~/.config/ngpowers/`), non-blocking detached telemetry spooling ([telemetry_remote.py](../ngpowers/core/telemetry_remote.py)), and TTY-only `stderr` Update Notifier ([update_notifier.py](../ngpowers/core/update_notifier.py)) without affecting exit codes or `--json` stdout.

---

## 8. Observability, AI Product Owner, Ontology & Portfolio Radar

* **Read-Only Observability & AI Product Owner ([ngpowers/observability/](../ngpowers/observability/), [observability_connectors.py](../ngpowers/ops/observability_connectors.py), [backlog_engine.py](../ngpowers/sdlc/backlog_engine.py)):** Combine 14 external/universal read-only connectors (Prometheus/VictoriaMetrics, Grafana, Loki, OpenSearch/Elasticsearch/Kibana/PVS, Sentry/GlitchTip, ClickHouse read-only, Alertmanager, Datadog, PostHog, Zabbix, Tempo/Jaeger traces, GitHub/GitLab/Jira/YouTrack trackers, declarative `http_json`, and shell-free `custom_pipe`) plus `docs/signals/`, `state.db`, and AI-PSLC (`ops_feedback_events` / `problems` / SLO burn) into `Phase -1` (Opportunity Solution Tree -> deterministic RICE/WSJF -> Evidence Gate `POL-PROD-001` -> HITL promotion to `purpose.md` -> Post-Release Outcome Review). Local `AgentTelemetry` spans capture `raw_tokens_estimated`, `tokens_saved`, and `p50`/`p95` latencies, while `metrics_exporter.py` adds `evidence_backed_backlog_pct`, `outcome_review_coverage_pct`, and `configured_connectors_count`.
* **Metrics & OpenTelemetry ([metrics_exporter.py](../ngpowers/ops/metrics_exporter.py), [ngpowers/core/telemetry.py](../ngpowers/core/telemetry.py)):** Compute Lead Time, Deployment Frequency, Change Failure Rate, `sdd_ratio`, Bus-Factor/SPOF, `outcome_verified_pct`, **Subagent Delegation & ROI** (`delegation_rate_pct`, `scope_violations_total`), and **CLI Telemetry & Agent Friction Score** (`cli_error_rate_pct`, `cli_to_mcp_ratio`), exporting to JSON, HTML, and OTLP.
* **Semantic Ontology ([semantic_context.py](../ngpowers/ops/semantic_context.py) + [ONTOLOGY.yml](../templates/ONTOLOGY.yml)):** Machine-checkable graph of domain entities, services, and constraints.
* **Portfolio Radar ([portfolio_radar.py](../ngpowers/ops/portfolio_radar.py)):** Aggregates active tasks, expired policy exceptions, vulnerabilities, and blockers across repositories.

---

## 9. Lean Harness & CLI-First (`v2.3.0`): Multi-IDE Hooks, Scope Guard & Auto-Evals

To prevent long agent sessions from degrading through bloated instructions, raw test logs, or direct edits outside worktrees and subtask scope, NGPowers embeds a deterministic harness layer:

* **Multi-IDE Hooks ([agy_hooks.py](../ngpowers/cli/agy_hooks.py)), Scope Guard ([handoff_dispatcher.py](../ngpowers/sdlc/handoff_dispatcher.py)) & Least-Privilege Subagents ([ngpowers/cli/installer.py](../ngpowers/cli/installer.py)):** Supports `--env antigravity | claude | cursor | opencode | gigacode`. Antigravity, Claude Code (`.claude/settings.json`), and Cursor (`.cursor/hooks.json`) mount portable hooks via `ngpowers agy-hooks --format <ide> --event ...`: `SessionStart` emits a `<= 12`-line digest, and `PreToolUse` enforces `.ngpowers_handoff.json` **hardware Scope Guard** (`in_scope_files` / `out_of_scope_files`), blocks source edits outside worktrees when `worktrees.mandatory: true`, wraps noisy commands via `run-compact`, and blocks destructive commands. Across any IDE (including hookless GigaCode), `ngpowers dispatch complete` performs **post-hoc `git diff` Scope Audit**. Hook parse errors fail open without locking the IDE.
* **Turn-0 Budget Audit, CLI Telemetry & Pruning ([context_audit.py](../ngpowers/sdlc/context_audit.py)):** `ngpowers context-audit` enforces `context_budget:` caps in `config.yml` — `AGENTS.md`/`GEMINI.md`/`CLAUDE.md` bytes, `.agents/rules/*.md` triggers, skill description bytes, MCP 2.0 mode (`off` default / `resources` / `bridge`), static agent count, broken `file:///` links, stale memory, worktree/skill/artifact bloat, dead MCP tools, and **CLI Friction Rate** (`cli.*` spans in `telemetry.jsonl`). `ngpowers prune-context --dry-run | --apply` cleans flagged waste.
* **Log Rotation & Workspace Hygiene ([hygiene.py](../ngpowers/sdlc/hygiene.py)):** `ngpowers hygiene` gzips `.jsonl` logs above `5.0 MB` and prunes empty directories under `.ngpowers/workspaces/` without touching active Git worktrees or shared caches.
* **Harness Self-Tests, `ngpowers test` (from an NGPowers source checkout) & `context_health` ([harness_eval.py](../ngpowers/quality/harness_eval.py), [run_tests.py](../ngpowers/cli/run_tests.py), [metrics_exporter.py](../ngpowers/ops/metrics_exporter.py)):** Keeps `.ngpowers/code_map/` current; `ngpowers harness-selftest` / `ngpowers harness-eval` verifies `8` core contracts (Turn-0 budgets, `mcp_v2_contract`, `ngpowers agy-hooks`, anti-polling, and `circuit_breaker.max_parallel_dev_subagents` = `5`) plus `.ngpowers/evals/*.yml` (`file_budget`, `hook_decision`, `command`); `ngpowers test --fast | --all --parallel 2` (from an NGPowers source checkout) runs buffered framework suites; and `ngpowers metrics export` includes `context_health`, `cli_telemetry`, and `delegation`. See [Case 10](cases/10-lean-harness-context-budget-and-hooks.md).
* **Optional Offline Kanban Board Addon (Beta, `ngpowers board`):** Read/visual task status cockpit backed by a zero-Node loopback HTTP/SSE server (`127.0.0.1:27420`), structured HITL prompts (`ngpowers prompt`), preset-aware workflow FSM, agent feedback sync (`board pickup --start|--complete|--task-status`), and an opt-in triple-gated Antigravity MCP App without adding tools to other IDEs. See [Case 12](cases/12-local-kanban-board-and-hitl.md).

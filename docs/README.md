[English](README.md) | [Русский](README.ru.md)

# NGPowers Documentation (`v2.4.0`)

This hub brings together architecture details, measured engineering benefits, the adoption matrix (from minimal `PDLC Lite` to closed-loop `PDLC + AI-PSLC`), and 12 step-by-step workflows with exact CLI and MCP commands.

---

## Navigator: Choose What Fits Your Task

| Goal | Recommended Document | Suitable Preset |
| :--- | :--- | :--- |
| Understand **how NGPowers works internally**, why it saves tokens, enforces gates, and preserves code quality | [benefits-and-architecture.md](benefits-and-architecture.md) | — |
| Choose between **PDLC only**, **PSLC only**, or **full E2E**, and `--scope project` vs. `--scope global` | [adoption-modes.md](adoption-modes.md) | Any of the `10` presets |
| Startup / side project: minimal ceremony, atomic `Fast Track` and `Hotfix` flows | [01-solo-and-fast-pdlc-lite.md](cases/01-solo-and-fast-pdlc-lite.md) | `pdlc-lite` (`11` skills) |
| Build a feature through **Phases 0–4** with SDD 2.0 living & delta specs, TDD, and isolated worktrees | [02-full-pdlc-feature-lifecycle.md](cases/02-full-pdlc-feature-lifecycle.md) | `pdlc-standard` / `pdlc-strict` |
| Split a large epic into waves, check drift (`run-preflight`), and run **parallel subagents** | [03-epic-decomposition-and-parallel-agents.md](cases/03-epic-decomposition-and-parallel-agents.md) | `pdlc-standard` + `Spec Store` |
| Onboard a **legacy repo with zero docs**: Reverse-SDD, drift detection, and dishonest tests | [04-legacy-onboarding-and-reverse-sdd.md](cases/04-legacy-onboarding-and-reverse-sdd.md) | `pdlc-standard` / `pdlc-delivery` |
| Run **AI-PSLC only** for SRE / ops: log triage, YAML Runbooks, ACP `R0–R5`, Kill-Switch, and No-AI drills | [05-pslc-only-ops-triage-and-runbooks.md](cases/05-pslc-only-ops-triage-and-runbooks.md) | `pslc-advisory` / `pslc-supervised` / `pslc-autonomous` |
| Deploy a **full E2E loop**: `PDLC <-> PSLC` bridge, Policy Engine, `ONTOLOGY.yml`, DORA/OTel, and `Portfolio Radar` | [06-full-e2e-pdlc-pslc-bridge.md](cases/06-full-e2e-pdlc-pslc-bridge.md) | `e2e-standard` / `e2e-strict` |
| Run **AI Product Owner (`Phase -1`)**: OpenSearch/Sentry/ClickHouse/Grafana/Prometheus/PSLC signals, OST, evidence backlog, and Outcome Review | [07-ai-product-owner-continuous-discovery.md](cases/07-ai-product-owner-continuous-discovery.md) | `pdlc-discovery` / `e2e-standard` |
| Execute **CISO Adversarial Security Audit** (Maximum by Default, Zero Theater, Coverage Ledger, 4 Hunters, FP-Check, Variant Analysis) | [08-ciso-adversarial-security-audit.md](cases/08-ciso-adversarial-security-audit.md) | Any preset (`security.strictness: maximum`) |
| Enable **Event-Driven Continuous AI (Pull-First Daemon, Dedup + Event Doctor, 3-channel backlog)** on top of PDLC/PSLC | [09-event-driven-daemon-and-dedup.md](cases/09-event-driven-daemon-and-dedup.md) | Any preset + `--events on` (`addon: events`) |
| Tune **Turn-0 context budget, CLI-First (`mcp_mode: off`), multi-IDE hooks, and Harness Eval** | [10-lean-harness-context-budget-and-hooks.md](cases/10-lean-harness-context-budget-and-hooks.md) | Any preset (`mcp_mode: off \| resources \| bridge`, `agent_roster: lean`) |
| Trigger, wait at **0 LLM tokens**, triage, and roll back **external CI/CD releases (`ReleaseVerdict v1`)** | [11-cicd-release-bridge-and-verdict.md](cases/11-cicd-release-bridge-and-verdict.md) | `pslc-supervised` / `e2e-standard` / `e2e-strict` |
| Run the **offline Local Kanban Board (Beta, `ngpowers board`)**, `ngpowers prompt` HITL sync, and opt-in Antigravity MCP App | [12-local-kanban-board-and-hitl.md](cases/12-local-kanban-board-and-hitl.md) | Any preset + `--board on` (`addon: board`) |
| Inspect **skill security, honesty, and SHA-256 integrity (`ngpowers skill-audit`)** | [skill-audit-report.md](skill-audit-report.md) | All `57` skills + SHA-256 lockfile |
| Run Security / Code Review aligned with **CWE / OWASP Top 10:2025 / AI AppSec 2026** | [../templates/security/INDEX.md](../templates/security/INDEX.md) | `triage-security auto` / `security-surface` |

---

## Architecture & Documentation Map

```mermaid
flowchart LR
    HUB["docs/README.md"] --> ARCH["benefits-and-architecture.md<br/>Mechanics & token savings"]
    HUB --> MODES["adoption-modes.md<br/>Partial vs. Full E2E adoption"]
    HUB --> SEC["../templates/security/INDEX.md<br/>Agent security cards (10 stacks)"]

    MODES -->|"Partial PDLC"| C1["01: Solo & PDLC Lite"]
    MODES -->|"Full PDLC"| C2["02: Feature (Phases 0-4)"]
    MODES -->|"Epics & Store"| C3["03: Parallel Subagents"]
    MODES -->|"Brownfield"| C4["04: Legacy & Reverse-SDD"]
    MODES -->|"AI-PSLC Only"| C5["05: Ops Triage, Runbooks, ACP"]
    MODES -->|"Full E2E"| C6["06: PDLC <-> PSLC Bridge & Policy"]
    MODES -->|"AI Product Owner"| C7["07: Continuous Discovery & Backlog"]
    MODES -->|"CISO"| C8["08: Adversarial Security Audit"]
    MODES -->|"Addon --events on"| C9["09: Event-Driven Daemon & Dedup"]
    MODES -->|"Lean Harness"| C10["10: Turn-0, Hooks & Harness Eval"]
    MODES -->|"CI/CD Bridge"| C11["11: Release Bridge & Verdict v1"]
    MODES -->|"Addon --board on"| C12["12: Local Kanban Board (Beta)"]
```

---

## Documentation Sections

### Core Guides
* **[benefits-and-architecture.md](benefits-and-architecture.md)** — detailed walkthrough of the 9 core engineering mechanisms:
  1. 4-layer context filtering (`70–85%` token reduction on large files and logs).
  2. Living specifications SDD 2.0, `.delta.md`, and anti-drift enforcement.
  3. Parallel task isolation in Git Worktrees with `--sparse` and overlap radar.
  4. Deterministic quality gates (`Test Honesty`, `Traceability`, `Code Review`, `OWASP`, Circuit Breaker).
  5. `Flow Engine` + declarative `Policy Engine` + `Agent Control Plane (ACP R0–R5)`.
  6. Closed-loop `PDLC <-> AI-PSLC` contract and skill atrophy prevention (`No-AI Drills`).
  7. Internal framework hardening (Guardrails, Kill-Switch, Path Traversal and Command Injection guards, SQLite `WAL`, bounded `.dev` -> `.ru` mirror failover via `ngpowers network`, non-editable wheel).
  8. Observability (`DORA`, `SDD Ratio`, `Bus-Factor/SPOF`, `Delegation ROI`, `CLI Friction`, OpenTelemetry, `ONTOLOGY.yml`, `Portfolio Radar`).
  9. Lean Harness & CLI-First: `mcp_mode: off` (`0` MCP tools by default, plus `resources` with `5` read-only URIs and `bridge` with `1` `ngpowers_cli` bridge), `agent_roster: lean`, multi-IDE hooks `ngpowers agy-hooks` (Antigravity, Claude Code, Cursor) + GigaCode support, hardware and post-hoc `git diff` Scope Guard (`in_scope_files` / `out_of_scope_files`), `max_parallel_dev_subagents`, self-evals, and `ngpowers test` (from an NGPowers source checkout).
* **[adoption-modes.md](adoption-modes.md)** — practical guide to choosing integration depth: matrix of all `10` presets (`10–32` base skills with `include_admin_skills: false`, up to `37` with `admin`, and `57` total with stacks/events/board), `--scope project` vs. `--scope global`, MCP 2.0 modes (`off`: `0`, `resources`: `0` tools / `5` read-only URIs, `bridge`: `1` tool `ngpowers_cli` / `5` URIs), `agent_roster: lean | full`, multi-IDE targets (`antigravity`, `claude`, `cursor`, `opencode`, `gigacode`), upgrade paths, and clean uninstall.
* **[skill-audit-report.md](skill-audit-report.md)** — hybrid audit scorecard across all `57` skills (`ngpowers skill-audit`: built-in `SPEC/ERR/HON/SEC` engine + `SkillSpector` + `cisco-ai-skill-scanner`, `--fail-on low` with `0` active findings, `--prune-baseline` / `--fail-on-stale-baseline`, local `data/` exclusions) and SHA-256 lockfile integrity check.

### Real-World Use Cases
1. **[01-solo-and-fast-pdlc-lite.md](cases/01-solo-and-fast-pdlc-lite.md)** — minimal overhead for small teams: `pdlc-lite`, `Intent-Lite`, two-phase `Fast Track` (with polyrepo `--repo-dir` and `--file` repo inference), and emergency `Hotfix` with automatic postmortem.
2. **[02-full-pdlc-feature-lifecycle.md](cases/02-full-pdlc-feature-lifecycle.md)** — end-to-end feature delivery across Phases `0 -> 4` under `pdlc-standard` with validators, `scratchpad`, `Micro-ADR`, and `.delta.md` spec sync.
3. **[03-epic-decomposition-and-parallel-agents.md](cases/03-epic-decomposition-and-parallel-agents.md)** — decomposing epics into waves (`Wave 0..N`), `/ngpowers-run` + `ngpowers run-preflight` (drift check and conflict-free batches), zero-duplication `epic_slice` via `activate-subtask`, shared Rust/Python caches, `--link-task`, `worktree merge-wave`, and `Spec Store`.
4. **[04-legacy-onboarding-and-reverse-sdd.md](cases/04-legacy-onboarding-and-reverse-sdd.md)** — fast legacy onboarding: stack detection, `reverse-spec`, documentation drift detection (`detect-spec-drift`), AST maps (`repo-skeletonizer`), and fake-test detection (`test-honesty`).
5. **[05-pslc-only-ops-triage-and-runbooks.md](cases/05-pslc-only-ops-triage-and-runbooks.md)** — standalone operations contour without PDLC: log compaction (`ops-triage`), dynamic runbook promotion (`CANDIDATE -> dry-run -> approve -> exec`), `protected_processes` shields, `ACP` matrix, and emergency Kill-Switch.
6. **[06-full-e2e-pdlc-pslc-bridge.md](cases/06-full-e2e-pdlc-pslc-bridge.md)** — closed-loop `e2e-strict`: cryptographically audited policies, `OpsReadinessPackage` release handover, incident feedback into `[ADDED] SCN-OPS-*` deltas, `ONTOLOGY.yml`, metrics export, and `Portfolio Radar`.
7. **[07-ai-product-owner-continuous-discovery.md](cases/07-ai-product-owner-continuous-discovery.md)** — AI Product Owner (`Phase -1`): read-only signals from 14 external/universal connectors (Prometheus, Grafana, Loki, OpenSearch/Kibana/PVS, Sentry, ClickHouse, Alertmanager, Datadog, PostHog, Zabbix, Tempo/Jaeger, trackers, `http_json`, `custom_pipe`), local logs, and AI-PSLC, Opportunity Solution Tree (OST), evidence-backed RICE/WSJF scoring with Evidence Gate (`POL-PROD-001`), HITL promotion to PDLC, and Post-Release Outcome Review.
8. **[08-ciso-adversarial-security-audit.md](cases/08-ciso-adversarial-security-audit.md)** — CISO (Maximum Security by Default, Zero Theater): honest multi-scanner `triage-security auto`, attack surface and removed-controls map `security-surface`, 4 Hunters + Skeptic FP-Check + Variant Analysis, Anti-Rubber-Stamp gate `validate-security-audit`, and PO backlog bridge.
9. **[09-event-driven-daemon-and-dedup.md](cases/09-event-driven-daemon-and-dedup.md)** — orthogonal Event-Driven Continuous AI (`--events on`): Pull-First daemon with zero OS autostart (`auto_respawn_on_ide`), 2-tier deduplication with `Event Doctor`, 3-channel recommendation backlog (`Cockpit`/`CLI`/`MCP`), L1–L5 policies, and strict `NO SYNTHETIC IN PROD` enforcement.
10. **[10-lean-harness-context-budget-and-hooks.md](cases/10-lean-harness-context-budget-and-hooks.md)** — tuning Lean Harness & CLI-First: `mcp_mode: off | resources | bridge`, `agent_roster: lean`, `include_admin_skills: false`, multi-IDE hooks (`ngpowers agy-hooks --format <antigravity|claude|cursor>` + `run-compact` guard), hardware Scope Guard, `max_parallel_dev_subagents` cap, auto-updated `code-map`, bloat audits (`context-audit`/`hygiene`), and `harness-eval`.
11. **[11-cicd-release-bridge-and-verdict.md](cases/11-cicd-release-bridge-and-verdict.md)** — end-to-end **CI/CD Release Bridge (`ngpowers release`)**: Steps `0 -> 5` from installation and scoped `token_env` setup across 6 providers (`github_actions`, `gitea_actions` / Gitea / Forgejo / GitVerse, `gitlab_ci` incl. `job_name:`, `jenkins`, `bitbucket_pipelines`, `custom_cli`), zero-install `ReleaseVerdict v1`, HITL `R2` approval, zero-token blocking wait, `<= 2 KB` CI log triage, auto-ingest into `state.db` / `EventDoctor`, and rollback.
12. **[12-local-kanban-board-and-hitl.md](cases/12-local-kanban-board-and-hitl.md)** — offline **Local Kanban Board (Beta, `ngpowers board`)**, read/visual task tracking, `ngpowers prompt` HITL sync (`409` first-writer-wins), preset-aware workflow Drag & Drop, `board pickup --start|--complete|--task-status` feedback loop, `4` execution drivers, and opt-in triple-gated Antigravity MCP App.

### Agent Security Invariants (2026 Standard)
* **[../templates/security/INDEX.md](../templates/security/INDEX.md)** — concise security invariant checklists for AI coding agents (**Go**, **JS/TS/React**, **Python**, **Rust**, **C#**, **SQL/DB**, **Messaging**, **Caching/KV**, **DevOps/CI/K8s**, and **QA/AppSec**).

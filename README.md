[English](README.md) | [Русский](README.ru.md)

# NGPowers (`v2.4.0`)

[![GitHub](https://img.shields.io/badge/GitHub-romandavydov%2Fngpowers-181717?logo=github)](https://github.com/romandavydov/ngpowers)
[![PyPI](https://img.shields.io/badge/PyPI-ngpowers-3775A9?logo=pypi&logoColor=white)](https://pypi.org/project/ngpowers/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python >= 3.9](https://img.shields.io/badge/Python-%3E%3D3.9-blue.svg)](pyproject.toml)
[![Website](https://img.shields.io/badge/Website-ngpowers.dev-0F172A)](https://ngpowers.dev)
[![Docs](https://img.shields.io/badge/Docs-ngpowers.dev%2Fdocs-0EA5E9)](https://ngpowers.dev/docs)
[![Changelog](https://img.shields.io/badge/Changelog-releases-6366F1)](https://ngpowers.dev/changelog)
[![llms.txt](https://img.shields.io/badge/Agents-llms.txt-10B981)](https://ngpowers.dev/llms.txt)
[![Telegram EN](https://img.shields.io/badge/Telegram-EN-26A5E4?logo=telegram&logoColor=white)](https://t.me/ngpowers)
[![Telegram RU](https://img.shields.io/badge/Telegram-RU-26A5E4?logo=telegram&logoColor=white)](https://t.me/ngpowers_ru)
[![MAX](https://img.shields.io/badge/MAX-NGPowers-7C3AED)](https://max.ru/channel_ngpowers)

**CLI-first, zero-MCP-by-default engineering harness for spec-driven AI PDLC and AI-PSLC.**

NGPowers turns AI coding agents into deterministic delivery and operations pipelines using isolated Git Worktrees, living delta specs, SQLite (`WAL`) task state, risk-adaptive CISO checks, and executable SRE runbooks. It works across **Cursor**, **Claude Code**, **Google Antigravity (Gemini)**, **Windsurf**, **OpenCode / Codex CLI**, **Qwen**, **VS Code**, and **GigaCode** — scaling from solo repositories (`pdlc-lite`) to multi-repo platforms (`e2e-strict`).

> **Portal:** [ngpowers.dev](https://ngpowers.dev) ([ngpowers.ru](https://ngpowers.ru) mirror) · **Docs:** [ngpowers.dev/docs](https://ngpowers.dev/docs) ([ngpowers.ru/docs](https://ngpowers.ru/docs)) · **Changelog:** [ngpowers.dev/changelog](https://ngpowers.dev/changelog) · **For AI agents:** [ngpowers.dev/llms.txt](https://ngpowers.dev/llms.txt) · **Community:** [Telegram (EN)](https://t.me/ngpowers) · [Telegram (RU)](https://t.me/ngpowers_ru) · [MAX](https://max.ru/channel_ngpowers)

---

## 25-Second CLI Demo

![NGPowers 25s CLI Demo](docs/demo/quickstart.svg)

```bash
# 1. Install CLI-first harness (0 Turn-0 MCP tools, selective skills & Git hooks)
ngpowers init --preset pdlc-lite --env cursor --non-interactive

# 2. Spawn isolated Git Worktree + SQLite WAL task state (keeps master clean)
ngpowers worktree spawn feat/NGP-1_rate-limit --task-id NGP-1 --title "Rate limiter"

# 3. Slice only Phase 3 implementation checklist and Delta Spec targets
ngpowers context-slice --task NGP-1 --phase 3

# 4. Run tests off-prompt and emit only top-3 errors as compact JSON
ngpowers triage-go test
```

> Reproducible recordings: [`docs/demo/quickstart.tape`](docs/demo/quickstart.tape) (`vhs docs/demo/quickstart.tape`) · [`docs/demo/quickstart.cast`](docs/demo/quickstart.cast) (`asciinema play docs/demo/quickstart.cast`).

---

## Quickstart & Installation

```bash
uv tool install ngpowers
ngpowers init --preset pdlc-lite
```

<details>
<summary>Optional extras (<code>[mcp]</code>, <code>[audit]</code>), source install, and maintenance commands</summary>

```bash
# Optional FastMCP stdio transport (`resources` / `bridge`) and external skill scanners
uv tool install "ngpowers[mcp,audit]"

# Editable clone from GitHub (`master` branch)
git clone -b master https://github.com/romandavydov/ngpowers.git
cd ngpowers && pip install -e ".[mcp]"

# Reusable template packs (built-in en|ru or custom folders)
ngpowers templates fork en acme-team --scope global
ngpowers init --dir /path/to/repo --template-pack acme-team --non-interactive

# Switch preset/IDE, verify setup, update links, or uninstall cleanly
ngpowers reconfigure --dir /path/to/repo --preset pdlc-standard --env cursor vscode
ngpowers doctor --dir /path/to/repo --json
ngpowers update --dir /path/to/repo
ngpowers uninstall --dir /path/to/repo
```

Use `uv tool install ngpowers` as the persistent primary path. One-off `uvx ngpowers init` automatically switches to copy mode so `uv cache clean` cannot break workspace links. Full guide: [ngpowers.dev/docs/guides/quickstart](https://ngpowers.dev/docs/guides/quickstart/).

</details>

**Ask your AI coding agent to install & configure NGPowers:**

```text
Read https://ngpowers.dev/llms.txt (or inspect `ngpowers --help` after installation).
1. Install NGPowers CLI via `uv tool install ngpowers` (or `pip install ngpowers`).
2. Run `ngpowers profile detect --dir . --json` to inspect stacks, Git branches, and IDEs.
3. Recommend the best-fit preset (`pdlc-lite`, `pdlc-standard`, `pslc-supervised`, or `e2e-standard`) and confirm with me.
4. Run `ngpowers init --dir . --preset <chosen> --env <ide> --non-interactive` and verify with `ngpowers doctor --json`.
```

---

## Why NGPowers (Before vs. After)

| Dimension | Without Harness (Baseline) | With NGPowers (`v2.4.0`) |
| :--- | :--- | :--- |
| **Turn-0 MCP Overhead** | Raw MCP tool schemas loaded into every prompt | **`0` MCP tools** (`mcp_mode: off` default); opt-in `resources` (`5` URIs) or `bridge` (`1` `ngpowers_cli` tool `<= 1500 B`) |
| **Large Files & Logs** | `>300`-line files and build logs flood context | **`-70–85%` tokens** via AST `ngpowers repo-skeletonizer`, `code-map`, `context-slice`, and `triage-*` digests |
| **Instruction Layer** | Verbose prompts and bloated agent rosters | **`-41%` tokens** via EN Agent Layer (`57` `SKILL.md` + `RULES.md`) and `agent_roster: lean` (`<= 5` subagents) |
| **Spec Sync** | Static `docs/` silently drift behind commits | **Zero Spec Drift** via `.delta.md` merges (`sync-delta-spec`), `detect-spec-drift`, and `check-doc-slop --parity` |
| **Tests & Security** | Skipped assertions, weak checks, silent errors | **Test Honesty (`<0.5s`)**, `traceability`, diff-`mutate`, Risk-Adaptive CISO (up to ASVS `L3`), and `Circuit Breaker` (`5` attempts) |
| **Runtime Operations** | Ad-hoc debugging and unsafe production edits | **AI-PSLC** (`R0–R5` ACP gates), `<40`-line `ops-triage`, executable YAML runbooks, and `Kill-Switch` |

> Deep dive into all 9 engineering mechanisms: **[ngpowers.dev/docs/guides/benefits-and-architecture](https://ngpowers.dev/docs/guides/benefits-and-architecture/)** · local [docs/benefits-and-architecture.md](docs/benefits-and-architecture.md).

---

## Adoption Tracks & 10 Presets

Start with the track matching your team today and grow smoothly without rewriting configs or history:

| Track | Preset | What You Get | Guide |
| :--- | :--- | :--- | :--- |
| **Solo in 10 min** | `pdlc-lite` | Isolated worktrees, fast-track edits, secret/lint checks, zero ceremony | [Web](https://ngpowers.dev/docs/tracks/solo-10-min/) · [Case 01](docs/cases/01-solo-and-fast-pdlc-lite.md) |
| **Team SDD 2.0** | `pdlc-standard` | Phases `0–4`, living `.delta.md` specs, parallel waves, full verify gates | [Web](https://ngpowers.dev/docs/tracks/team-sdd-2/) · [Case 02](docs/cases/02-full-pdlc-feature-lifecycle.md) |
| **Ops & CISO Guardrails** | `pslc-supervised` | `R2` HITL approvals, YAML runbooks, ops triage, CISO threat modeling | [Web](https://ngpowers.dev/docs/tracks/ops-ciso-guardrails/) · [Case 05](docs/cases/05-pslc-only-ops-triage-and-runbooks.md) |

### All 10 Presets (`57` skills, MCP 2.0 `off` by default)

| Preset | Contour | Depth / ACP | Skills | MCP 2.0 (`off` \| `resources` \| `bridge`) | Best For |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `pdlc-lite` | `pdlc` | `lite` | **11** | `off` (0) / `resources` (5 URI) / `bridge` (1 tool) | Solo dev, `Intent-Lite`, `Fast Track`, `Hotfix` |
| `pdlc-discovery` | `pdlc` | `standard` | **15** | `off` (0) / `resources` (5 URI) / `bridge` (1 tool) | AI Product Owner, decomposition, threat modeling |
| `pdlc-delivery` | `pdlc` | `standard` | **17** | `off` (0) / `resources` (5 URI) / `bridge` (1 tool) | Delivery & verify from existing specs |
| `pdlc-standard` | `pdlc` | `standard` | **24** | `off` (0) / `resources` (5 URI) / `bridge` (1 tool) | Full PDLC (`Phases -1..4`) + CISO + audit |
| `pdlc-strict` | `pdlc` | `strict` | **25** | `off` (0) / `resources` (5 URI) / `bridge` (1 tool) | Strict SDD gates, RFC-2119, Evidence Gate |
| `pslc-advisory` | `pslc` | `R1` | **10** | `off` (0) / `resources` (5 URI) / `bridge` (1 tool) | Read-only incident triage and inspection |
| `pslc-supervised` | `pslc` | `R2` | **11** | `off` (0) / `resources` (5 URI) / `bridge` (1 tool) | Executable YAML runbooks with HITL approval |
| `pslc-autonomous` | `pslc` | `R4` | **11** | `off` (0) / `resources` (5 URI) / `bridge` (1 tool) | Trusted Ops autonomy with canary demotion |
| `e2e-standard` | `e2e` | `standard` / `R2` | **31** | `off` (0) / `resources` (5 URI) / `bridge` (1 tool) | Full PDLC + AI-PSLC + closed-loop `bridge` |
| `e2e-strict` | `e2e` | `strict` / `R3` | **32** | `off` (0) / `resources` (5 URI) / `bridge` (1 tool) | Enterprise E2E, `Spec Store`, Policy Engine |

> Detailed matrix & partial adoption: **[ngpowers.dev/docs/guides/adoption-modes](https://ngpowers.dev/docs/guides/adoption-modes/)** · local [docs/adoption-modes.md](docs/adoption-modes.md).

---

## How It Works (Architecture & Core Capabilities)

```mermaid
flowchart LR
    REQ["Spec / Task / Incident"] --> WT["Git Worktree + state.db (WAL)"]
    WT --> SL["Context Slice + AST Skeleton + Triage"]
    SL --> CODE["Agent Execution + Multi-IDE Hooks"]
    CODE --> GATE["Verify • Traceability • Test Honesty • CISO"]
    GATE --> SYNC["Delta Spec Merge & Archive"]
    SYNC --> OPS["AI-PSLC Runbooks & Feedback Loop"]
```

* **Isolated Git Worktrees (`ngpowers worktree`):** Keeps `master` clean, supports polyrepo `--repo-dir` and `--sparse`, shares Rust/Python caches, detects overlaps before merge, and merges parallel waves via `merge-wave`.
* **Living Specs & Anti-Drift (`ngpowers validate-spec`, `sync-delta-spec`, `detect-spec-drift`):** Keeps `service_spec.md` current-state-only with verified `file:///` links and bilingual parity checks (`check-doc-slop --parity`).
* **Lean Harness & Multi-IDE Hooks (`ngpowers agy-hooks`, `dispatch`, `context-audit`):** Enforces Turn-0 budgets, `in_scope_files` Scope Guard, secret redaction, `run-compact` log truncation, and `harness-eval` self-tests.
* **Quality, TDD & Security Gates (`ngpowers test-honesty`, `enforce-coverage`, `owasp-scan`, `mutate`):** Diff-first verification, `6` declarative policies (`PREVENT/DETECT/ENFORCE`), SHA-256 hash-chained `audit.jsonl`, and `skill-audit` lockfile checks.
* **CI-Agnostic Release Bridge (`ngpowers release`):** Triggers, polls with zero LLM tokens, triages failing CI logs (`<= 2 KB`), and rolls back releases across GitHub Actions, Gitea/Forgejo/GitVerse, GitLab CI, Jenkins, Bitbucket Pipelines, and `custom_cli` using the `ReleaseVerdict v1` contract (`release-verdict.json` / `NGP_RELEASE_VERDICT_V1`).
* **CLI-First & Optional MCP 2.0 (`113` commands, `9` groups):** Run `ngpowers --help` or `ngpowers help --search <keyword>` (short alias `ngp`). MCP defaults to `off` (`0` tools); enable `--mcp-mode resources` (`5` read-only `ngpowers://` URIs) or `--mcp-mode bridge` (`1` dynamic `ngpowers_cli` tool) when needed.
* **Orthogonal Addons (`events`, `board`, `templates`):** Optional Pull-First event daemon (`--events on|off`) with dedup and cockpit dashboard, optional local Kanban board addon (**Beta**, read/visual status tracking, `--board on|off`, default port `27420`, `ngpowers board pickup --start|--complete|--task-status` agent sync, `ngpowers prompt` HITL sync, Context Brief prompt preview (`ngpowers prompt preview`), and opt-in Antigravity `board.mcp_app: true`), plus directory-based EN/RU/custom template packs (`ngpowers templates`).

---

## Documentation & Real-World Use Cases

| Guide / Case | Portal | Local File |
| :--- | :--- | :--- |
| Documentation Hub & Scenario Map | [ngpowers.dev/docs](https://ngpowers.dev/docs) | [docs/README.md](docs/README.md) |
| 9 Engineering Mechanisms & Token Savings | [benefits-and-architecture](https://ngpowers.dev/docs/guides/benefits-and-architecture/) | [docs/benefits-and-architecture.md](docs/benefits-and-architecture.md) |
| Adoption Modes & Preset Matrix | [adoption-modes](https://ngpowers.dev/docs/guides/adoption-modes/) | [docs/adoption-modes.md](docs/adoption-modes.md) |
| Case 01 — Solo & Fast PDLC Lite | [01-solo-and-fast-pdlc-lite](https://ngpowers.dev/docs/cases/01-solo-and-fast-pdlc-lite/) | [docs/cases/01-solo-and-fast-pdlc-lite.md](docs/cases/01-solo-and-fast-pdlc-lite.md) |
| Case 02 — Full PDLC Feature Lifecycle | [02-full-pdlc-feature-lifecycle](https://ngpowers.dev/docs/cases/02-full-pdlc-feature-lifecycle/) | [docs/cases/02-full-pdlc-feature-lifecycle.md](docs/cases/02-full-pdlc-feature-lifecycle.md) |
| Case 03 — Epic Decomposition & Parallel Agents | [03-epic-decomposition](https://ngpowers.dev/docs/cases/03-epic-decomposition-and-parallel-agents/) | [docs/cases/03-epic-decomposition-and-parallel-agents.md](docs/cases/03-epic-decomposition-and-parallel-agents.md) |
| Case 04 — Legacy Onboarding & Reverse SDD | [04-legacy-onboarding](https://ngpowers.dev/docs/cases/04-legacy-onboarding-and-reverse-sdd/) | [docs/cases/04-legacy-onboarding-and-reverse-sdd.md](docs/cases/04-legacy-onboarding-and-reverse-sdd.md) |
| Case 05 — PSLC Ops Triage & Runbooks | [05-pslc-only-ops-triage](https://ngpowers.dev/docs/cases/05-pslc-only-ops-triage-and-runbooks/) | [docs/cases/05-pslc-only-ops-triage-and-runbooks.md](docs/cases/05-pslc-only-ops-triage-and-runbooks.md) |
| Case 06 — Full E2E PDLC ↔ PSLC Bridge | [06-full-e2e-bridge](https://ngpowers.dev/docs/cases/06-full-e2e-pdlc-pslc-bridge/) | [docs/cases/06-full-e2e-pdlc-pslc-bridge.md](docs/cases/06-full-e2e-pdlc-pslc-bridge.md) |
| Case 07 — AI Product Owner Discovery | [07-ai-product-owner](https://ngpowers.dev/docs/cases/07-ai-product-owner-continuous-discovery/) | [docs/cases/07-ai-product-owner-continuous-discovery.md](docs/cases/07-ai-product-owner-continuous-discovery.md) |
| Case 08 — CISO Adversarial Security Audit | [08-ciso-security-audit](https://ngpowers.dev/docs/cases/08-ciso-adversarial-security-audit/) | [docs/cases/08-ciso-adversarial-security-audit.md](docs/cases/08-ciso-adversarial-security-audit.md) |
| Case 09 — Event-Driven Daemon & Dedup | [09-event-driven-daemon](https://ngpowers.dev/docs/cases/09-event-driven-daemon-and-dedup/) | [docs/cases/09-event-driven-daemon-and-dedup.md](docs/cases/09-event-driven-daemon-and-dedup.md) |
| Case 10 — Lean Harness, Context Budget & Hooks | [10-lean-harness](https://ngpowers.dev/docs/cases/10-lean-harness-context-budget-and-hooks/) | [docs/cases/10-lean-harness-context-budget-and-hooks.md](docs/cases/10-lean-harness-context-budget-and-hooks.md) |
| Case 11 — CI/CD Release Bridge & ReleaseVerdict v1 | [11-cicd-release-bridge](https://ngpowers.dev/docs/cases/11-cicd-release-bridge-and-verdict/) | [docs/cases/11-cicd-release-bridge-and-verdict.md](docs/cases/11-cicd-release-bridge-and-verdict.md) |
| Case 12 — Local Kanban Board, HITL & Antigravity MCP App (Beta) | [12-local-kanban-board](https://ngpowers.dev/docs/cases/12-local-kanban-board-and-hitl/) | [docs/cases/12-local-kanban-board-and-hitl.md](docs/cases/12-local-kanban-board-and-hitl.md) |

---

## Privacy, Telemetry & License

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

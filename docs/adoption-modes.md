[English](adoption-modes.md) | [Русский](adoption-modes.ru.md)

# NGPowers Adoption Modes: Partial vs. Full Closed-Loop

NGPowers does not force an all-or-nothing rollout. Its **Micro-Kernel + Composable Domain Packs** architecture lets you start with `10` skills (`pslc-advisory`) or `11` skills (`pdlc-lite`, `15` when `include_admin_skills: true`), run **PDLC only** or **AI-PSLC only**, and expand later with a single `ngpowers reconfigure` command.

---

## 1. Preset & Mode Decision Tree

```mermaid
flowchart TD
    Q1{"Which lifecycle do you need?"}
    Q1 -->|"Development only (PDLC)"| Q2{"Team size & rigor?"}
    Q1 -->|"Operations / SRE only (AI-PSLC)"| Q3{"Allowed agent autonomy?"}
    Q1 -->|"Closed-loop PDLC + AI-PSLC"| Q4{"Strict gates & Spec Store?"}

    Q2 -->|"1-3 devs / prototype / low ceremony"| PL["pdlc-lite (11 skills)"]
    Q2 -->|"Discovery, PO & design only (PO/BA/SA)"| PD["pdlc-discovery (15 skills)"]
    Q2 -->|"Specs ready, coding & verify only"| PV["pdlc-delivery (17 skills)"]
    Q2 -->|"Full feature & epic delivery"| PS["pdlc-standard (24 skills)"]
    Q2 -->|"High-load / fintech / regulated"| PST["pdlc-strict (25 skills)"]

    Q3 -->|"Log diagnostics & advice only (R1)"| PSA["pslc-advisory (10 skills)"]
    Q3 -->|"Runbooks + human HITL approval (R2)"| PSS["pslc-supervised (11 skills)"]
    Q3 -->|"Semi-autonomy with canary demotion (R4)"| PSAU["pslc-autonomous (11 skills)"]

    Q4 -->|"Balanced E2E + bridge"| ES["e2e-standard (31 skills)"]
    Q4 -->|"Full governance, OTel, Portfolio Radar"| EST["e2e-strict (32 skills)"]
```

---

## 2. Matrix of All 10 Presets

| Preset | `lifecycle_scope` | `pdlc_depth` / `pdlc_subscope` | `pslc_autonomy` | Skills (of 57) | MCP 2.0 Mode | Case Link |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **`pdlc-lite`** | `pdlc` | `lite` / `all` | — | **11** | `off` / `resources` / `bridge` | [Case 1: Solo / Lite](cases/01-solo-and-fast-pdlc-lite.md), [Case 8: CISO v3](cases/08-ciso-adversarial-security-audit.md) |
| **`pdlc-discovery`** | `pdlc` | `standard` / `discovery` | — | **15** | `off` / `resources` / `bridge` | [Case 7: AI Product Owner](cases/07-ai-product-owner-continuous-discovery.md) |
| **`pdlc-delivery`** | `pdlc` | `standard` / `delivery` | — | **17** | `off` / `resources` / `bridge` | [Case 4: Legacy](cases/04-legacy-onboarding-and-reverse-sdd.md) |
| **`pdlc-standard`** | `pdlc` | `standard` / `all` | — | **24** | `off` / `resources` / `bridge` | [Case 2: Feature](cases/02-full-pdlc-feature-lifecycle.md), [Case 3: Epic](cases/03-epic-decomposition-and-parallel-agents.md) |
| **`pdlc-strict`** | `pdlc` | `strict` / `all` | — | **25** | `off` / `resources` / `bridge` | [Case 2: Feature](cases/02-full-pdlc-feature-lifecycle.md), [Case 8: CISO v3](cases/08-ciso-adversarial-security-audit.md) |
| **`pslc-advisory`** | `pslc` | — | `R1` | **10** | `off` / `resources` / `bridge` | [Case 5: PSLC Only](cases/05-pslc-only-ops-triage-and-runbooks.md) |
| **`pslc-supervised`** | `pslc` | — | `R2` | **11** | `off` / `resources` / `bridge` | [Case 5: PSLC Only](cases/05-pslc-only-ops-triage-and-runbooks.md) |
| **`pslc-autonomous`** | `pslc` | — | `R4` | **11** | `off` / `resources` / `bridge` | [Case 5: PSLC Only](cases/05-pslc-only-ops-triage-and-runbooks.md) |
| **`e2e-standard`** | `e2e` | `standard` / `all` | `R2` | **31** | `off` / `resources` / `bridge` | [Case 6: Full E2E](cases/06-full-e2e-pdlc-pslc-bridge.md), [Case 7: AI PO](cases/07-ai-product-owner-continuous-discovery.md) |
| **`e2e-strict`** | `e2e` | `strict` / `all` | `R3` | **32** | `off` / `resources` / `bridge` | [Case 6: Full E2E](cases/06-full-e2e-pdlc-pslc-bridge.md), [Case 8: CISO v3](cases/08-ciso-adversarial-security-audit.md) |

> The remaining skills up to `57` belong to the `admin`/meta pack (`+5` skills when `include_admin_skills: true`, default `false` to preserve Turn-0 budget), language/domain packs (`ngpowers-go*`, `ngpowers-rust`, `ngpowers-csharp`, `ngpowers-python`, `ngpowers-frontend`, `ngpowers-sql`, `ngpowers-messaging`, `ngpowers-caching`, `ngpowers-playwright-e2e`), and orthogonal addons (`events`: `ngpowers-events-setup`, `ngpowers-events-ops`; `board`: `ngpowers-board`), activated via `.ngpowers/profile.yml` or repository auto-detection.

---

## 3. Partial Adoption Without Overhead

Four focused entry points work well without enabling the full suite:

1. **Fast branches, linting, and review gates only (no PRD):**
   Install `pdlc-lite` and use `Intent-Lite`, `ngpowers fast-track`, `ngpowers hotfix`, `ngpowers fast-lint`, and `ngpowers code-review`. You get worktree isolation, automated hotfix postmortems, and secret/error-swallowing checks without changing team planning habits.
2. **Discovery only (`pdlc-discovery`) for PO / Analysts / Architects:**
   When implementation is owned by another team or vendor, `pdlc-discovery` installs `15` core skills (`ngpowers-agent-team`, `ngpowers-audit`, `ngpowers-business-alignment`, `ngpowers-decompose`, `ngpowers-design`, `ngpowers-doc-craft`, `ngpowers-git`, `ngpowers-grill-me`, `ngpowers-learn`, `ngpowers-prd-generator`, `ngpowers-product-discovery`, `ngpowers-purpose`, `ngpowers-run`, `ngpowers-sdlc-analytics`, `ngpowers-security-ciso`; `20` with `include_admin_skills: true`, including `ngpowers-bootstrap`).
3. **Delivery only (`pdlc-delivery`) for Engineers:**
   Teams with pre-written `service_spec.md` / `tasks/*.md` specs mount only implementation and verification (`worktree`, `context-slice`, `validate-coder`, `enforce-coverage`, `test-honesty`, `owasp-scan`, `validate-verify`).
4. **Operations only (`pslc-advisory` / `pslc-supervised`):**
   SRE teams gain incident triage (`ops-triage`), YAML runbooks with `protected_processes`, and `ACP R0–R5` while zero PDLC skills enter the IDE and all commands execute via the `ngpowers` CLI (`mcp_mode: off` by default).

### 3.1. Tuning Lean Harness (`.ngpowers/config.yml`)

Turn-0 surface and hook behavior live in `.ngpowers/config.yml` (applied via `ngpowers update --dir .`):
* `profile.mcp_mode`: `"off"` (default: pure CLI-First, `0` MCP tools), `"resources"` (`0` tools + `5` read-only MCP Resources `ngpowers://...`), or `"bridge"` (`5` resources + `1` dynamic CLI bridge `ngpowers_cli` for shell-less clients).
* `profile.agent_roster`: `"lean"` (default across all IDEs: `<= 5` operational subagent profiles) or `"full"` (all `9` profiles from `agents/`). For `--env antigravity`, the installer automatically sets `subagent: true`, `mainAgent: false`, and role-scoped least-privilege `tools:` inside `.agents/agents/ngpowers-*.md` (write/exec for developers and QA; read-only without `edit_file`/`write_file` for architect, analyst, PO, reviewer, and CISO).
* `profile.include_admin_skills`: `false` (default hides `5` rare `admin` skills) or `true`.
* CLI profile overrides: `--org-mode <solo|small_team|platform_enabling>`, `--agent-roster <lean|full>`, and `--include-admin-skills` / `--no-include-admin-skills` in `install`, `reconfigure`, and `update` persist on top of `--preset`.
* `hooks:` controls multi-IDE hooks for Antigravity, Claude Code, and Cursor (`enabled`, `protect_kubernetes_resources`, `blocked_command_patterns`, `allow_non_worktree_prefixes`, `allow_non_worktree_exts`) plus the hardware Scope Guard (alongside post-hoc `git diff` Scope Audit in `ngpowers dispatch complete` and `--env gigacode` CLI contract support).
* Client CLI and event outbox: `ngpowers dispatch <prepare|complete|status|metrics>`, `ngpowers db <board-transition|task-events|consume-events --ack>`, and `ngpowers test --fast | --all` (from an NGPowers source checkout).
* `worktrees.node_modules_mode`: `"auto"` (default: CoW / hardlink isolation for ESM/Vite/Vitest/Jest/Next.js/Playwright/`.pnpm`; also supports `isolate`, `junction`, `copy`, `off`), shared Rust caches (`CARGO_TARGET_DIR` / `sccache`, including nested Cargo workspaces), and `.venv`/`venv` junctions.
* `documentation.anti_slop`: `{mode: "advisory", max_score: 25}` and `documentation.size_budgets` — prose hygiene and artifact byte caps (`purpose <= 8 KB`, `prd <= 18 KB`, `task <= 8 KB`, `walkthrough <= 8 KB`).
* `circuit_breaker.max_parallel_dev_subagents`: `5` (caps concurrent wave/stream fan-out in `/ngpowers-run` and `ngpowers run-preflight`).
* `security.risk_adaptive`: `true` — triggers full ASVS L3 CISO depth on high-risk diffs (`high_risk_path_patterns`) and lighter passes on UI/docs edits.
* `context_budget:` configures `ngpowers context-audit` thresholds (including `scoped_rule_warn_bytes: 12288` and worktree/skill/artifact bloat checks) and `ngpowers hygiene`.
* `board:` configures the local offline Kanban board addon (**Beta**, read/visual status tracking, default port `27420`, `host: "127.0.0.1"`, `execution_driver`, `dnd_execution_policy`, `ngpowers board url --no-token`, `ngpowers board pickup --start|--complete|--task-status` agent sync, `ngpowers prompt` HITL sync, Context Brief prompt preview via `ngpowers prompt preview` / `POST /api/prompt-preview`, and opt-in `board.mcp_app: false` for Antigravity).

See the hands-on walkthroughs in [Case 10: Lean Harness](cases/10-lean-harness-context-budget-and-hooks.md) and [Case 12: Local Kanban Board & HITL](cases/12-local-kanban-board-and-hitl.md).

---

## 4. Install Scope: `--scope project` vs. `--scope global`

| Option | `--scope project` (Default) | `--scope global` |
| :--- | :--- | :--- |
| **Where skills & assets live** | Linked via selective junctions/symlinks inside project IDE folders (`.cursor/skills/`, `.agents/skills/`, ...) and `.agents/agents/` | Stored in `$NGPOWERS_HOME/skills` and `$NGPOWERS_HOME/agents` (default `~/.ngpowers/`); `--env antigravity` also syncs `~/.agents/skills` and `~/.agents/agents` (with role-scoped `tools:` frontmatter) |
| **Project config & task state** | Local in `<PROJECT_ROOT>/.ngpowers/` (`config.yml`, `profile.yml`, `state.db`, plus gitignored runtime links) | Each repository keeps its own `config.yml`, `state.db`, and gitignored runtime links under `<PROJECT_ROOT>/.ngpowers/` (no project IDE skill folders) |
| **Root isolation guard** | Operates at current repository root | `ngpowers.core.config.get_project_root()` ignores `$HOME/.ngpowers` inside nested Git repositories |
| **Custom template packs** | Drop or fork packs in `<PROJECT_ROOT>/.ngpowers/template-packs/<name>/` (highest precedence) | Drop or fork packs in `$NGPOWERS_HOME/template-packs/<name>/` (default `~/.ngpowers/template-packs/`); copy and rename any folder to reuse it under a new ID |
| **When to pick** | Different repos pin different NGPowers versions/presets and version IDE integration per project | An organization shares one standard across many services without adding skill directories to every repo |

### Artifact Language & Reusable Template Packs
English (`en`) is the default for templates, validators, and CLI generators; Russian (`ru`) is built in (`ngpowers init --lang ru`). Any directory inside `.ngpowers/template-packs/` (project) or `~/.ngpowers/template-packs/` (global) is discovered automatically by its **folder basename** — copy and rename a pack folder (with an optional `pack.yml` setting `language`, `extends`, and `validation:` overrides) and activate it via `ngpowers templates use <name>` or `ngpowers init --template-pack <name>`. Unoverridden `.md` templates inherit automatically from `extends` (default `en`).

### Mirror Failover, Corporate Proxies & Offline Mode
NGPowers defaults to `ngpowers.dev` with automatic failover to `ngpowers.ru` (`network.mirror: auto` with `12h` sticky cache under `~/.config/ngpowers/`). Corporate, air-gapped, and self-hosted environments can override routing and telemetry controls via `.ngpowers/config.yml` or `~/.config/ngpowers/config.yml` (`network:`, `telemetry.enabled`, `telemetry.local_enabled`, `telemetry.remote_enabled`) or environment variables (`NGPOWERS_MIRROR=auto|dev|ru|off`, `NGPOWERS_OFFLINE=1`, `NGPOWERS_TELEMETRY=0`, `NGPOWERS_REMOTE_TELEMETRY=0`, `DO_NOT_TRACK=1`, `NGPOWERS_TELEMETRY_ENDPOINT`, `NGPOWERS_CA_BUNDLE`), inspect status or preview payloads with `ngpowers telemetry status|preview`, toggle contours via `ngpowers telemetry disable --scope local|remote|all [--global]`, and verify effective endpoints with `ngpowers network status --json`.

---

## 5. Switching Modes & Clean Uninstall

### Smooth Growth (`Lite` -> `Standard` -> `Strict` / `E2E`)
Start minimal and switch presets or target IDEs at any point:
```bash
# 1. Start minimal with Cursor
ngpowers install --dir . --preset pdlc-lite --env cursor

# 2. Team grows: enable full PDLC and add Antigravity
ngpowers reconfigure --dir . --preset pdlc-standard --env cursor antigravity

# 3. Enable AI-PSLC operations and production bridge
ngpowers reconfigure --dir . --preset e2e-standard --env cursor antigravity vscode

# 4. (Optional) Enable orthogonal event-driven addon on top of ANY preset
ngpowers reconfigure --dir . --events on --env cursor antigravity vscode
ngpowers events init --dir .

# Disable the events addon without losing state.db history:
ngpowers reconfigure --dir . --events off --env cursor antigravity vscode

# 5. (Optional) Enable orthogonal local Kanban board addon (Beta)
ngpowers reconfigure --dir . --board on --board-port 27420 --board-mcp-app on --env antigravity
ngpowers board up --background

# Disable the board addon without losing state.db history:
ngpowers reconfigure --dir . --board off --env antigravity
```
During `reconfigure`:
* new skills and `.vscode/mcp.json` update to match the new profile (`pdlc` -> `e2e`);
* `--events on` mounts `ngpowers-events-setup` and `ngpowers-events-ops` (managed via `ngpowers events ...` CLI, plus `ngpowers://events/inbox` when `mcp_mode: resources|bridge`); `--events off` removes them cleanly;
* `--board on` mounts `ngpowers-board` and enables `board:` settings (plus opt-in `board.mcp_app: true` only when Antigravity is selected); `--board off` removes it cleanly;
* links for IDEs dropped from `--env` are removed;
* user `.ngpowers/config.yml` overrides and `state.db` history remain intact.

Read more on the events addon, storm deduplication, Event Doctor, and Web Cockpit in [Case 9: Event-Driven Daemon and Dedup](cases/09-event-driven-daemon-and-dedup.md).

### Clean Removal (`ngpowers uninstall`)
```bash
ngpowers uninstall --dir .
```
Removes only NGPowers-managed links, NGPowers-marked Git hooks (`.git/hooks/pre-commit`, `post-checkout`, `post-merge`, `pre-push`, restoring any `*.ngpowers-user-backup` custom hooks across root and configured split repos), the managed `.gitignore` block (`# >>> NGPowers managed ignores`), managed entry-doc marker blocks, and the `ngpowers-triage` entry in `.vscode/mcp.json`. Custom servers in `.vscode/mcp.json`, unmarked user hooks, your own `AGENTS.md` rules, source code, and `state.db` history stay untouched.

# Artifact Profiles & Protect-List Contracts

Use the matching profile when auditing or polishing each NGPowers document. Lead with mechanism and evidence, keep verified links intact, and never duplicate source code.

## 1. Phase & Living Spec Artifacts (Configured `profile.language`, EN Default / RU)

| Profile | Files | Primary Focus | Hard Rules & Protect-List |
| :--- | :--- | :--- | :--- |
| `purpose` | `purpose.md`, `intent_lite.md` | Business problem, out-of-scope boundaries, measurable KPIs, DoD (`Given/When/Then`) | Zero SQL/API/code details; every KPI/NFR needs a number or `TODO(metric):`; keep sections 1–5 + `1.1 Out-of-Scope` required by `ngpowers validate-purpose` (or `validate_product_intent` for `intent_lite.md`) |
| `prd` | `prd.md` | Delta Specs, C4 Mermaid, API/DB contracts, FSM, STRIDE threats, QA invariants | Keep `1` file per `[ADDED]`/`[MODIFIED]`/`[REMOVED]` line with `file:///` links; zero raw DDL/code dumps; preserve `[SCN-SEC-*]` IDs and all 7 sections required by `ngpowers validate-prd` |
| `task` | `task.md` | Concrete file+symbol steps, `[Parallel Subagent]` tags, rollback plan, SDLC gates | Keep Phase 0–4 checkboxes (`- [ ]`, `- [x]`) and exact file paths required by `ngpowers validate-plan` |
| `walkthrough` | `walkthrough.md` | Actual diff summary, executed commands + exit codes/coverage, CISO verdict, spec sync | Report only observed test results and files; no hollow praise; preserve `file:///` links |
| `spec` | `service_spec.md`, `frontend_spec.md`, `workspace_master_spec.md`, `*.spec.md` | Domain invariants, recursive package/file topology, contracts, BDD baseline | Current state only (no in-spec changelog — Git tracks history); read code before describing; protect YAML frontmatter, `file:///` links, and `—` list descriptions |
| `epic` | `epic_decomposition.md` | As-Is/To-Be gap matrix, wave DAG, epic scope | Preserve `[ADDED]`/`[MODIFIED]`/`[REMOVED]`, Wave/Depends On metadata, and OUT-OF-SCOPE bans |
| `subtask_spec` | `subtask_spec.md`, `docs/epics/*/tasks/*.md` | Self-contained PR slice scope, acceptance criteria, affected paths | Preserve `[ADDED]`/`[MODIFIED]`/`[REMOVED]`, `source_spec` lineage, and OUT-OF-SCOPE bans (`12 KB` budget) |
| `adr` | `micro_adr.md`, `docs/adr/*.md` | Context, decision, rejected alternatives, concrete trade-offs | State trade-offs explicitly (Pros + Cons); never hide drawbacks behind buzzwords |

## 2. Agent & Repository Docs (English / Mixed)

| Profile | Files | Primary Focus | Hard Rules & Protect-List |
| :--- | :--- | :--- | :--- |
| `postmortem` | `postmortem.md` | Blameless root cause (5 Whys), UTC timeline, concrete prevention items | No blame, no vague promises; link exact runbooks, files, and `SCN-OPS-*` regression scenarios |
| `skill` | `SKILL.md` | Deterministic procedure (`MUST` / `MUST NOT`), edge cases, bounded output | Keep `<= 180` lines and `description <= 200 B` target (validator warns `> 250 B`); zero duplication of global `AGENTS.md`; use portable relative Markdown links (avoid repo-relative `file:///` URIs per `SPEC-011`) |
| `readme` | `README.md`, `README.ru.md`, `docs/*.md`, `docs/*.ru.md`, `docs/cases/*.md`, `docs/cases/*.ru.md` | User value first, architecture overview, runnable quickstart commands | Consolidate code snippets; cut marketing adjectives; keep Mermaid diagrams, CLI examples, top `[English](...) \| [Русский](...)` switchers, and 1-to-1 EN/RU parity exact (`ngpowers check-doc-slop --parity` hard gate: `slop_score <= 15`). Note: auto-detect maps only `README.md`/`README.ru.md` to `readme`; `docs/*.md` detects as `generic` (pass `--profile readme` to override). |

## 3. Global Protect-List (Never Rewrite)

1. YAML frontmatter (`--- ... ---`).
2. Fenced code blocks (```` ```...``` ````) and inline code spans (`` `...` ``).
3. Mermaid diagrams and Markdown table alignment rows (`| :--- |`).
4. Clickable `file:///` and `https://` URLs (relative links in `SKILL.md`), `[ADDED]`/`[MODIFIED]`/`[REMOVED]` prefixes, `[SCN-*]` tags, and RFC-2119 keywords (`MUST`, `MUST NOT`, `SHALL`).
5. Verified numbers, percentages, latency/coverage metrics, dates, and error codes.

## 4. Artifact Size Budgets (`documentation.size_budgets`)

Both `ngpowers check-doc-slop` and phase validators enforce byte budgets alongside anti-slop (`mode: "advisory"` default; `strict` blocks):

| Profile | Default Max Bytes |
| :--- | ---: |
| `purpose` | `8192` (`8 KB`) |
| `task` | `8192` (`8 KB`) |
| `walkthrough` | `8192` (`8 KB`) |
| `subtask_spec` | `12288` (`12 KB`) |
| `prd` | `18432` (`18 KB`) |
| `epic` | `24576` (`24 KB`) |

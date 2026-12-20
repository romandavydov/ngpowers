# Artifact Profiles & Protect-List Contracts

Use the matching profile when auditing or writing each NGPowers document. Lead with user/system value and mechanism (`kevinslin/llm`), keep Ground Truth `file:///` links intact, and never duplicate source code.

## 1. Phase & Living Spec Artifacts (Human Layer — Configured `profile.language`, EN Default / RU)

| Profile | Files | Primary Focus | Hard Rules & Protect-List |
| :--- | :--- | :--- | :--- |
| `purpose` | `purpose.md`, `intent_lite.md` | Business problem, out-of-scope boundaries, measurable KPIs, DoD (`Given/When/Then`) | Zero SQL/API/code details; every KPI/NFR needs a number or `TODO(metric):`; keep sections 1–5 required by `ngpowers validate-purpose` |
| `prd` | `prd.md` | Delta Specs, C4 Mermaid, API/DB contracts, FSM, STRIDE threats, QA invariants | Keep `1` file per `[ADDED]`/`[MODIFIED]`/`[REMOVED]` line with `file:///` links; zero raw DDL/code dumps; preserve `[SCN-SEC-*]` IDs |
| `task` | `task.md` | Concrete file+symbol steps, `[Parallel Subagent]` tags, rollback plan, SDLC gates | Keep Phase 0–4 checkboxes (`- [ ]`, `- [x]`) and exact file paths required by `ngpowers validate-plan` |
| `walkthrough` | `walkthrough.md` | Actual diff summary, executed commands + exit codes/coverage, CISO verdict, spec sync | Report only observed test results and files; no hollow praise ("everything works perfectly"); preserve `file:///` links |
| `spec` | `service_spec.md`, `frontend_spec.md`, `*.spec.md` | Domain invariants, recursive package/file topology, contracts, BDD baseline | Current state only (no in-spec changelog — Git tracks history); read code before describing; protect YAML frontmatter, `file:///` links, and `—` list descriptions |
| `epic` | `epic_decomposition.md`, `subtask_spec.md` | As-Is/To-Be gap matrix, wave DAG, self-contained PR slice scope | Preserve `[ADDED]`/`[MODIFIED]`/`[REMOVED]`, Wave/Depends On metadata, and OUT-OF-SCOPE bans |
| `adr` | `micro_adr.md`, `docs/adr/*.md` | Context, decision, rejected alternatives, concrete trade-offs | State trade-offs explicitly (Pros + Cons); never hide drawbacks behind buzzwords |

## 2. Agent & Repository Docs (English / Mixed)

| Profile | Files | Primary Focus | Hard Rules & Protect-List |
| :--- | :--- | :--- | :--- |
| `postmortem` | `postmortem.md` | Blameless root cause (5 Whys), UTC timeline, concrete prevention items | No blame, no vague promises; link exact runbooks, files, and `SCN-OPS-*` regression scenarios |
| `skill` | `SKILL.md` | Deterministic procedure (`MUST` / `MUST NOT`), edge cases, bounded output | Keep `<= 180` lines and `description <= 220 B`; zero duplication of global `RULES.md`; protect CLI commands |
| `readme` | `README.md`, `README.ru.md`, `docs/*.md`, `docs/*.ru.md`, `docs/cases/*.md`, `docs/cases/*.ru.md` | User value first, architecture overview, runnable quickstart commands | Consolidate code snippets; cut marketing adjectives; keep Mermaid diagrams, CLI examples, top `[English](...) \| [Русский](...)` switchers, and 1-to-1 EN/RU parity exact (`ngpowers check-doc-slop --parity`) |

## 3. Global Protect-List (Never Rewrite)

1. YAML frontmatter (`--- ... ---`).
2. Fenced code blocks (```` ```...``` ````) and inline code spans (`` `...` ``).
3. Mermaid diagrams and Markdown table alignment rows (`| :--- |`).
4. Clickable `file:///` and `https://` URLs, `[ADDED]`/`[MODIFIED]`/`[REMOVED]` prefixes, `[SCN-*]` tags, and RFC-2119 keywords (`MUST`, `MUST NOT`, `SHALL`).
5. Verified numbers, percentages, latency/coverage metrics, dates, and error codes.

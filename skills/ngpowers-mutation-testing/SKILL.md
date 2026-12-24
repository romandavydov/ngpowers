---
name: ngpowers-mutation-testing
description: 'Run diff-first mutation testing, baseline ratchets, pre-push hooks, and contract checks via ngpowers mutate. Triggers: mutation testing, survived mutants, мутационные тесты.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Mutation Testing

Verify real assertion strength, run diff-first and baseline-ratchet mutation checks via `ngpowers mutate`, and triage `SURVIVED` mutants across unit, API, UI, and contract layers.

## Core Principle: Diff-First, Risk-Targeted, Ratchet-Driven

MUST NOT run full-repo mutation testing on every commit. Apply:
1. **Diff-First:** Mutate only modified lines/functions (`--diff`, `--staged`, `--since <ref>`).
2. **Risk-Targeted:** Target **75–85%** on mature critical core logic (business rules, auth, parsers, state machines, billing, policy gates); allow **65–70%** ramp-up and `pre-push` defaults (matching `.ngpowers/mutation.yml` and `.githooks/pre-push`). Exclude adapters, DTOs, logging, telemetry, and generated code.
3. **Ratchet-Driven:** Persist per-file `baseline` JSON and fail on score regressions beyond `--tolerance` (default `0.5%`) rather than mandating 90% everywhere upfront.
4. **Right Layer, Right Mutation:**
   - **Unit:** AST source mutations (primary layer — highest signal per runtime).
   - **API E2E:** Fast in-process handlers plus **contract/payload mutations** (OpenAPI/Proto fuzzing, fault injection).
   - **UI E2E:** MUST NOT mutate the full frontend; use component tests plus **network-intercept response mutations** (`page.route`).

## Preconditions & Fail-Closed Handling

- **Green baseline required:** Baseline tests MUST pass before mutating. If `ngpowers mutate` prints `SKIPPED` due to failing baseline tests (exit `1`), STOP and report or fix the failing tests first.
- **Missing baseline or tool:** On missing `baseline` file (`--check-baseline`), missing native binary (`cargo`, `gremlins`, `npx`, `dotnet`), or missing JSON report output, STOP and report the exact error text (fail-closed; never fabricate scores).
- **Time budget exhausted:** If `--max-duration` expires (`Overall Score: N/A`, `time_budget_exhausted: true`), report partial results and narrow scope (`--max-mutants`, explicit `--target`, or `--tests`); MUST NOT claim the gate passed.
- **Empty diff:** When `ngpowers mutate` reports `No eligible ... targets/lines found` (exit `0`), state that zero mutants were generated/evaluated; MUST NOT report `100% mutation score`.

## Quick Scenario Lookup

| Task | Command / Action | Reference (Conditional Load) |
| :--- | :--- | :--- |
| Configure `.ngpowers/mutation.yml`, hooks, baseline, or CI | `ngpowers hooks --with-pre-push` / `--save-baseline` | Read [local-and-ci-workflows.md](references/local-and-ci-workflows.md) only when configuring workflows, hooks, config, or CI. |
| Triage `SURVIVED` mutants or write boundary / `page.route` tests | Classify: assertion gap / equivalent mutant / dead code | Read [patterns-and-antipatterns.md](references/patterns-and-antipatterns.md) only when triaging survivors, handling equivalents, or authoring assertions. |
| Run Rust/Go/TS/C#/Java engines or verify contract changes | `--engine auto\|python\|rust\|go\|ts\|csharp --dry-run` | Read [polyglot-engines-and-contracts.md](references/polyglot-engines-and-contracts.md) only when targeting non-Python stacks or API/schema contract changes. |

## Agent Workflow

### Step 1. Define Scope & Pre-Exclude Noise
- **Task / PR changes:** MUST run diff mode only (`--diff`, `--staged`, or `--since <ref>`).
- **Existing module audit:** Target critical core modules first (parsers, gates, policies, calculations).
- **Pre-exclude noise:** Generated code, migrations, logging, telemetry, plain DTOs/configs.
- **Config autoload note:** In `--diff` / `--staged` / `--since` runs, `.ngpowers/mutation.yml` auto-loads settings (`exclude_patterns`, `exclude_functions`, timeouts, `test_runner`, `baseline_file`, `go_schemata`), `tests` mappings, and per-target `min_score` for changed files. Targets still come from git diff, and passing CLI `--min-score` overrides per-target `min_score`.

### Step 2. Execute Run & Classify Outcomes
Run the built-in Python AST runner or native polyglot wrapper (`--engine auto|python|rust|go|ts|csharp`):
```bash
# Fast bounded local diff run
ngpowers mutate --diff --min-score 75 --max-mutants 30 --max-duration 90

# Config-driven run against saved baseline (default tolerance: 0.5%)
ngpowers mutate --config .ngpowers/mutation.yml --check-baseline

# Single-file audit with Markdown report (untracked scratch output)
ngpowers mutate --target ngpowers/sdlc/flow_engine.py --report-md scratch/mutation_report.md

# Preview native command for non-Python stack (bypass cache with --no-cache)
ngpowers mutate --engine rust --since origin/main --dry-run
```
*(Test runner defaults to `--runner auto|unittest|pytest` (`auto` detects `pytest` from project markers, else `unittest`). Pass `--go-schemata` for Go `gremlins v0.10+` schemata mode. Cache lives at `.ngpowers/cache/mutation-cache.json`; pass `--no-cache` to force re-execution. `--dry-run` prints the full native command for `rust`/`go`/`ts`/`csharp` and the target/scope/test plan for `python`.)*

Classify every mutant outcome strictly into 4 categories:
- **`KILLED`** — Test failed; assertion protects behavior.
- **`SURVIVED`** — Test stayed green despite broken logic. MUST triage. *(Polyglot `NoCoverage` from Stryker and `NOT_COVERED` from Gremlins map into `SURVIVED`.)*
- **`TIMEOUT`** — Mutation exceeded `max(min_timeout, baseline * timeout_factor)`; counted as `KILLED`.
- **`ERROR`** — Unviable or runtime error (in `cargo-mutants`/`gremlins`/`Stryker`, counted separately from score).

*(Inline exclusions and skips: `# mutate: disable`, `pragma: no mutate`, and `no-mutate` drop mutants at discovery and are checked across the AST node's full line span (`lineno..end_lineno`) for multi-line expressions. `SKIPPED` is emitted only when a target file fails its baseline test suite.)*

### Step 3. Triage Survived Mutants
For each `SURVIVED` mutant, apply exactly one action:
1. **Strengthen existing test:** Add assertions for boundary conditions (`<=` vs `<`), exact return values, side effects, or error codes.
2. **Add targeted negative/boundary test:** When a branch lacks behavioral assertions.
3. **Mark equivalent mutant explicitly:** Annotate explicitly (`# mutate: disable  # equivalent: <invariant>`). MUST NOT classify a mutant as `equivalent` from intuition alone — cite the exact invariant or guard proving identical observable behavior.
4. **Delete dead code:** When survival reveals an unreachable branch.

### Step 4. Verify Contracts (When API / Schema / DTO Changed)
AST mutators do not mutate `.yaml`/`.proto`/`.graphql`. When a contract changes:
1. Run diff mutation on **validators, mappers, and handlers** around the contract.
2. Verify **Contract/Schema Coverage** (all new fields, status codes, and error payloads asserted — not just `status == 200`).
3. Run **Contract Mutation** on critical endpoints (drop required field, break type/enum, tamper response via UI network intercept).

## Continuous Integration Options (No Mandatory CI/CD)

1. **Local opt-in `pre-push` hook:** Install via `ngpowers hooks --with-pre-push`; resolves `BASE_REF` with fallback `origin/main` → `origin/master` → `HEAD~1` and runs bounded diff-mutation (plus skill audit).
2. **Phase 4 verification (`ngpowers-verify` *(when enabled by profile)*):** Agent runs `ngpowers mutate --diff --min-score 75` before task closure and eliminates critical `SURVIVED` mutants.
3. **Committed baseline (`.ngpowers/mutation-baseline.json`):** Periodic `ngpowers mutate --config .ngpowers/mutation.yml --check-baseline` check before release.
4. **CI PR diff-gate + Nightly full scan:** Enable after local filters are calibrated.

## Output Contract

Report results concisely in this bounded format:
- **Summary table (`<= 25` rows):** `File | Total | Killed | Timeout | Survived | Score` (plus `N/A` if time budget exhausted or `0 evaluated` on empty diff).
- **Survived triage list:** One line per `SURVIVED` mutant (`file:line`, original → mutated, chosen action from Step 3).
- **Report artifacts:** Write `--report-md` / `--report-json` under `scratch/` (or a caller-requested path) and never leave scratch files committed.

## Scope Boundaries & Delegation

- **In-place safety:** The Python runner temporarily overwrites target source files in place (restored via `atexit`/`SIGINT`). MUST NOT run concurrent `ngpowers mutate` processes on the same workspace or edit target files mid-run; run `git status` and `git diff` after any abrupt termination (`SIGKILL`).
- **Anti-bypass:** MUST NOT pass `--advisory` to mask blocking gate failures or add unjustified `# mutate: disable` markers to inflate scores.
- **Delegation:**
  - Full Phase 4 closeout (spec sync, CISO, `walkthrough.md`, archive) → `ngpowers-verify` *(when enabled by profile)*.
  - Python architecture and 4-tier test pyramid (`hypothesis`, `ASGITransport`) → `ngpowers-python` *(when enabled by profile)*.
  - OpenAPI/Protobuf schema authoring and breaking-change linting → `ngpowers-api-specs-builder` *(when enabled by profile)*.
  - Playwright POM, locators, and flake reduction → `ngpowers-playwright-e2e` *(when enabled by profile)*.

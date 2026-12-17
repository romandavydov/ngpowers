---
name: ngpowers-mutation-testing
description: 'Run mutation testing, configure diff-first runs, local hooks, baseline ratchets, and contract verification. Triggers: mutation testing, survived mutants, ngpowers mutate.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Mutation Testing (2026 Practices)

Evaluate real assertion strength, detect decorative tests, and adopt mutation testing locally (without heavy CI/CD) and in pipelines.

## Core Principle: Diff-First, Risk-Targeted, Ratchet-Driven

MUST NOT run full-repo mutation testing on every commit. Apply:
1. **Diff-First:** Mutate only modified lines/functions (`--diff`, `--staged`, `--since origin/main`).
2. **Risk-Targeted:** Enforce **75–85%** threshold on critical core logic (business rules, auth, parsers, state machines, billing, core scripts); exclude adapters, DTOs, logging, and generated code.
3. **Ratchet-Driven:** Persist per-module `baseline` and prohibit score regressions on touched code rather than mandating 90% everywhere upfront.
4. **Right Layer, Right Mutation:**
   - **Unit:** AST source mutations (~90% ROI).
   - **API E2E:** Fast in-process handlers + **contract/payload mutations** (OpenAPI/Proto fuzzing, fault injection).
   - **UI E2E:** MUST NOT mutate the full frontend; use component tests + **network-intercept response mutations** (`page.route`).

## Quick Scenario Lookup

| Task | Command / Action | Reference |
| :--- | :--- | :--- |
| Check current local diff before commit/push | `ngpowers mutate --diff` or `ngpowers mutate --staged` | [local-and-ci-workflows.md](references/local-and-ci-workflows.md) |
| Audit a specific critical Python module | `ngpowers mutate --target ngpowers/core/policy_engine.py` | [local-and-ci-workflows.md](references/local-and-ci-workflows.md) |
| Save baseline and enable ratchet | `ngpowers mutate --config .ngpowers/mutation.yml --save-baseline` | [local-and-ci-workflows.md](references/local-and-ci-workflows.md) |
| Triage `SURVIVED` mutants (strengthen test vs ignore) | Classify: assertion gap / equivalent mutant / noise | [patterns-and-antipatterns.md](references/patterns-and-antipatterns.md) |
| Pick engine for TS/Go/Rust/C#/Java or verify contracts | StrykerJS / gremlins / cargo-mutants / Stryker.NET / PITest | [polyglot-engines-and-contracts.md](references/polyglot-engines-and-contracts.md) |

## Agent Workflow

### Step 1. Define Scope and Layer
- **Task / PR changes:** MUST run diff mode only (`--diff` / `--since main`).
- **Existing module audit:** Target critical core modules first (parsers, gates, policies, calculations).
- **Pre-exclude noise:** Generated code, migrations, logging, telemetry, plain DTOs/configs.

### Step 2. Execute Run and Classify Outcomes
Run the built-in Python runner (or stack-native engine via `--engine auto|python|rust|go|ts|csharp` and `--dry-run`):
```bash
# Fast local diff run
ngpowers mutate --diff --min-score 75

# Config-driven run against saved baseline
ngpowers mutate --config .ngpowers/mutation.yml --check-baseline

# Single-file audit with Markdown report
ngpowers mutate --target ngpowers/sdlc/flow_engine.py --report-md scratch/mutation_report.md
```

Classify every result strictly into 4 categories:
- **`KILLED`** — Test failed; assertion protects behavior.
- **`SURVIVED`** — Test stayed green despite broken logic. MUST triage.
- **`TIMEOUT`** — Mutation triggered an infinite loop/hang (counted as `KILLED`).
- **`NO_COVERAGE` / `SKIPPED`** — Line uncovered or explicitly excluded (`# mutate: disable`).

### Step 3. Triage Survived Mutants
For each `SURVIVED` mutant, apply exactly one action:
1. **Strengthen existing test:** Add assertions for boundary conditions (`<=` vs `<`), return values, side effects, or error codes.
2. **Add targeted negative/boundary test:** When a branch lacks behavioral assertions.
3. **Mark equivalent mutant explicitly:** Annotate with reason (`# mutate: disable  # equivalent: ...`); MUST NOT silently ignore.
4. **Delete dead code:** When survival reveals an unreachable branch.

### Step 4. Verify Contracts (When API / Schema / DTO Changed)
AST mutators do not mutate `.yaml`/`.proto`/`.graphql`. When a contract changes:
1. Run diff mutation on **validators, mappers, and handlers** around the contract.
2. Verify **Contract/Schema Coverage** (all new fields, status codes, and errors asserted—not just `status == 200`).
3. Run **Contract Mutation** on critical endpoints (drop required field, break type/enum, tamper response via UI network intercept).

## Continuous Integration Options (No Mandatory CI/CD)

1. **Local opt-in `pre-push` hook:** Runs `ngpowers mutate --since @{u}` on changed lines only (seconds; does not slow commits).
2. **Agent rule in `AGENTS.md` / Phase 4 (`ngpowers-verify`):** Agent runs `ngpowers mutate --diff` before task closure and eliminates critical `SURVIVED` mutants.
3. **Committed baseline (`.ngpowers/mutation-baseline.json`):** Periodic `ngpowers mutate --config .ngpowers/mutation.yml --check-baseline` check before release.
4. **CI PR diff-gate + Nightly full scan:** Enable after local filters are calibrated.

## References

- [references/patterns-and-antipatterns.md](references/patterns-and-antipatterns.md) — Bad / Good / Mature patterns, equivalent mutants, and antipatterns.
- [references/local-and-ci-workflows.md](references/local-and-ci-workflows.md) — Local workflows, git hooks, agent rules, baseline ratchet, and CI templates.
- [references/polyglot-engines-and-contracts.md](references/polyglot-engines-and-contracts.md) — 2026 stack engines (TS/Go/Rust/C#/Java/Python), Unit/API/UI layers, and contract mutation.

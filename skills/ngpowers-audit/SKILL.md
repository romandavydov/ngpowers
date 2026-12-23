---
name: ngpowers-audit
description: 'Polyglot 7-pillar Read-Only codebase audit (God-files, coverage, honesty, CISO, architecture, E2E/load gaps) across Go, Rust, TS/JS, Python, and C#. Triggers: audit, god-files, health check.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
optional_roles:
  - ngpowers-architect
  - ngpowers-qa
  - ngpowers-security
  - ngpowers-code-reviewer
---

# NGPowers Polyglot Codebase & Architecture Audit (`ngpowers-audit`)

Language-aware, multi-dimensional audit engine evaluating single-repo and polyrepo workspaces against production readiness gates. Detects active stacks (`go`, `rust`, `frontend`, `python`, `csharp`, `sql`) and loads **only** the matching stack cards.

> **STRICT READ-ONLY & APPROVAL INVARIANT:**
> Phases 1–3 are **strictly Read-Only**. You MUST NOT modify production code, tests, builds, or configs during the audit. Always deliver the Executive Scorecard and Prioritized Remediation Plan first, then **STOP and wait for explicit user approval** before Phase 4.

---

## The 7 Universal Audit Pillars

| # | Pillar | Pass Gate | Blocker (`FAIL`) |
| :--- | :--- | :--- | :--- |
| **1** | **Unit Coverage & Test Honesty** | Clean prod coverage `>= 80.0%`; `100%` assertion honesty; zero flaky sleeps or host side-effects | `< 75.0%` coverage, swallowed panics/errors, tautological assertions, wildcard port binds, data races |
| **2** | **Architecture, Shutdown & Contracts** | Unidirectional DAG (`domain -> usecase -> repo -> transport`); context propagation; ordered graceful teardown | Inverted layer imports, detached background tasks/tickers, closed DB before draining workers, schema drift |
| **3** | **No God-Files & Complexity** | Prod files within stack LOC limit (`350–400` optimal); cyclomatic complexity `<= 15` | Prod files above stack critical ceiling (`> 500–600` LOC) or complexity `> 15` |
| **4** | **CISO Security (`ngpowers-security-ciso`)** | Zero Critical/High SAST/SCA findings; fail-closed auth/RBAC; bounded inputs; parameterized SQL | Hardcoded secrets, SQLi/XSS/SSRF, IDOR, insecure TLS skip, auth bypass |
| **5** | **Integration (`INT-*`) & E2E Coverage** | Cross-service RPCs, async sagas, multi-store flows, and BFF routes covered by real integration/E2E tests | Core flows or auth/state transitions verified solely with mocks |
| **6** | **Hot-Path Perf & Load Traceability** | Zero blocking I/O or locks held on async executors; no N+1/TX-IO; hot paths mapped to load/bench tests | Lock held across `.await`, external IO inside DB locks, unbounded spawns, unindexed hot queries |
| **7** | **Git, Build & Repo Hygiene** | Clean worktree, valid manifests/lockfiles, `.down.sql` rollbacks, zero committed binaries/coverage dumps | Committed binaries/dumps, orphaned modules, missing migration rollbacks, broken `.gitignore` |

---

## Stack-Driven Audit Execution Workflow

### Phase 1: Polyglot Discovery & Static Scan (Read-Only)
Run the deterministic NGPowers scanners against `<target_path>` (single repo or polyrepo root):

```bash
ngpowers audit --project-root "<target_path>" --output "<artifact_dir>/audit_scan_report.md"
ngpowers audit --project-root "<target_path>" --json
ngpowers test-honesty --root "<target_path>" --full --report-only
ngpowers security-surface --full --output-dir .ngpowers/security --json
ngpowers triage-security auto --json
```

Inspect `detected_stacks` from `ngpowers audit --json`. Never run language checks or load reference cards for stacks absent from the repository.

### Phase 2: Stack-Filtered Parallel Deep-Dive (Read-Only)
1. Read [references/scoring-and-gates.md](references/scoring-and-gates.md) for universal `0–100` scoring rubrics and subagent prompt templates.
2. Load **ONLY** the stack cards matching `detected_stacks` (and matching security cards via [templates/security/INDEX.md](../../templates/security/INDEX.md)):
   - `go` -> [references/stacks/go.md](references/stacks/go.md)
   - `rust` -> [references/stacks/rust.md](references/stacks/rust.md)
   - `frontend` -> [references/stacks/ts-js-web.md](references/stacks/ts-js-web.md)
   - `python` -> [references/stacks/python.md](references/stacks/python.md)
   - `csharp` -> [references/stacks/csharp.md](references/stacks/csharp.md)
3. Launch up to **4 parallel read-only subagents** (`ngpowers-architect`, `ngpowers-qa`, `ngpowers-security`, `ngpowers-code-reviewer`) using `ngpowers-agent-team` Tier 1/Tier 2 resolution: use mounted `.ngpowers/agents/` or IDE `agents/` profiles when present; if the active preset/`lean` roster omits a role (e.g., `ngpowers-architect` in delivery or `ngpowers-qa`/`ngpowers-code-reviewer` in discovery), spawn dynamically with read-only permissions (e.g., `define_subagent` with `EnableWriteTools: false` in Antigravity) or execute that lens sequentially in `org_mode: solo`:
   - **Track A:** Clean Architecture, Shutdown, Contract Parity & God-File split plans.
   - **Track B:** Unit Coverage (`>= 80%`), Concurrency Hygiene & Test Honesty.
   - **Track C:** CISO Security (`ngpowers-security-ciso`), Auth Isolation & Supply Chain.
   - **Track D:** Integration Coverage (`INT-*` -> E2E) & Hot-Path / Load Bottlenecks (`HT-*`).

### Phase 3: Executive Scorecard & Remediation Plan (**STOP**)
Compile the read-only audit report:
1. **Executive Scorecard Table:** `detected_stacks`, Pillar scores (`0–100`), Status (`PASS`/`WARN`/`FAIL`), Release Gate verdict.
2. **Per-Component Breakdown Table:** Component, Stack, LOC, God-files count, Coverage / Safety grade, Architecture grade, CISO grade.
3. **Prioritized Findings (`P0 Blocker` .. `P3 Hygiene`):** exact `file:///` links + line numbers.
4. **Uncovered Integration, E2E & Load Backlog** + **Remediation Work Packages**.
5. **STOP:** Ask the user for explicit approval before making any edits.

### Phase 4: Approved Remediation (After User Approval Only)
Execute approved work packages in isolated Git Worktrees (`ngpowers-worktrees` when enabled by profile) and re-run `ngpowers audit`, `ngpowers test-honesty`, and stack-native `ngpowers triage-*` gates until all blockers turn `PASS`.

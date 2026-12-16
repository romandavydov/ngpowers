# Test Design & Placement Playbook

Standards for deciding where each check lives (`regression | extend | new | push_down`) and designing corner cases before writing code.

## 1. Test Placement Decision Matrix

Evaluate every requirement or `[SCN-*]` scenario in priority order (`regression -> extend -> push_down -> new`) across configured internal or external suites (`verify.testing_tiers.<tier>.path`):

| Decision | When to Use | Action Required |
| :--- | :--- | :--- |
| **`regression`** | Refactoring, performance optimization, or internal bugfix already guarded by an existing user journey | Add fast Unit/API regression for the changed rule; run targeted existing E2E only (`0` new E2E tests) |
| **`extend`** | Incremental field, filter, badge, validation message, or secondary state inside an existing flow | Add steps and assertions into the existing `*.spec.ts` journey (`0` new E2E test blocks) |
| **`push_down`** | Input combinatorics, business formulas, permission matrices, or isolated UI states without backend seams | Test at Unit, Component, or `APIRequestContext` layer instead of browser UI E2E |
| **`new`** | New Critical User Journey (CUJ), new cross-service boundary, `[SCN-SEC-*]` UI flow, or `SCN-OPS-*` incident | Author one focused E2E spec in the resolved tier path (`verify.testing_tiers.<tier>.path`) |

When `verify.testing_tiers.<tier>.repo_mode` resolves to `separate_repo`, isolate test edits in a dedicated branch/worktree inside that external repository.

## 2. Pre-Code Test Design Techniques

Apply the matching technique before writing implementation or test code:
- **Equivalence Partitioning (EP) & Boundary Value Analysis (BVA):** Test `min - 1`, `min`, `max`, `max + 1`, `0`, `-1`, empty string, whitespace-only, and Unicode inputs.
- **Decision Tables:** When business logic combines 2+ conditions, encode every rule combination as a parameterized/table-driven test (`t.Run`, `pytest.mark.parametrize`, `test.each`, `[Theory]`).
- **FSM State Transition Matrix:** Cover 100% of valid state transitions and all key forbidden transitions (`409` / domain error).
- **Pairwise (2-wise) Combinatorics:** When 3+ orthogonal axes interact (roles × entity states × feature flags × payment methods), generate a compact 2-wise matrix covering every pair without Cartesian test explosion.
- **Property-Based Testing (PBT):** For parsers, binary/JSON codecs, numeric rounding, and idempotency, assert invariants over generated inputs (`proptest`, `hypothesis`, `fast-check`, `rapid`).

## 3. UI States Matrix (4 Core + 5 Conditional)

Verify UI states primarily in fast Component tests (Vitest / Testing Library / Playwright CT); reserve full-stack UI E2E for live integration seams:
- **4 Core States (mandatory on every async screen/widget):** `Loading`, `Empty`, `Error` (with Retry), `Success`.
- **5 Conditional States (mandatory when applicable):**
  1. `Submitting / In-Flight` (forms & mutations: double-click guard, optimistic rollback on failure).
  2. `Partial / Degraded` (multi-source pages: one failing widget degrades locally without crashing healthy widgets).
  3. `Unauthorized / Forbidden` (`401`/`403`: redirect or explicit access-denied view, never infinite spinner or `Empty`).
  4. `Validation / Dirty Form` (inline schema errors, server `422` field mapping, unsaved-changes guard).
  5. `Offline / Reconnecting` (PWA and WebSocket/live streams).

## 4. Spec-First Anti-Misguidance Rule

- Derive test oracles from `purpose.md`, `prd.md`, or `subtask_spec.md` invariants **before** mirroring implementation branches so tests never validate buggy code.
- Validate assertion strength via diff mutation (`ngpowers mutate --diff`) for logic and network response mutation (`page.route`) for critical UI E2E flows.

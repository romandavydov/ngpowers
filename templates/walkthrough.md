# Verification Walkthrough: <Feature ID / Task Name>

* **Task:** `<Feature ID>`
* **Branch / Commit:** `<branch>` (`<commit_sha>`)
* **Accountable Human:** <Name / Role>
* **Date:** `<YYYY-MM-DD>`

## 1. Change Summary

Summarize implemented changes, affected modules, and measured impact (e.g., p95 latency reduction or closed vulnerability) in 2-4 sentences.

## 2. Modified Components & Files

- `[path/to/file.go](file:///path/to/file.go)` — short description of the module change.
- `[path/to/file_test.go](file:///path/to/file_test.go)` — added or updated test scenarios.

## 3. Checks & Test Results

| Check | Command | Coverage / Details | Result |
| :--- | :--- | :--- | :--- |
| Build & lint | `<build / lint command>` | Zero warnings | PASSED |
| Unit tests | `<unit test command>` | `<N>` tests, `<X>%` coverage | PASSED |
| E2E / Integration tests | `<e2e command or N/A>` | `<N>` scenarios | PASSED / N/A |
| Test honesty | `ngpowers test-honesty` | No anti-patterns detected | PASSED |
| Profile & E2E hygiene | `L1_PR` / `L3_RELEASE` | `E2E: +<N> new, <M> extended, <K> regression, <P> push_down` | PASSED / N/A |
| Mutation & diff coverage | `ngpowers mutate --diff` | Mutation `<X>%`, diff coverage `<Y>%` (`measured`) | PASSED / N/A |
| Service coverage | `ngpowers traceability` | `Direct: <services>` \| `Transitive-only: <services or none>` | PASSED |

## 4. Security & Architecture (CISO / STRIDE)

- **OWASP & secrets:** `ngpowers security-scan` — no critical or high findings.
- **Negative scenarios `[SCN-SEC-*]`:** verified by automated tests (list IDs or `N/A`).
- **Architecture drift:** `ngpowers detect-drift` — no drift against living specs.

## 5. Spec Sync & Residual Risks

- **Updated specs:** `specs/*.spec.md` or `<service>/service_spec.md` + root `service_spec.md`.
- **Strengths & deferred checks:** `<1-2 facts, e.g., boundary cases covered by unit tests; full UI regression deferred to L3 Release Gate>`.
- **Known limits / rollback:** list residual risks and rollback method (`git revert` / migration rollback).

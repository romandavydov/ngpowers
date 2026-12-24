# Frontend Testing Pyramid (`ngpowers-frontend`)

Reference for structuring fast, deterministic TypeScript, React, and Next.js tests without pushing UI logic or validation combinatorics into heavy Playwright E2E suites.

---

## 1. 4-Tier Frontend Testing Trophy

### Tier 1: Pure Logic, Stores & Schema Unit Tests (`Vitest` / `Jest`)
Test domain formatters, price/date math, Zustand/Redux reducers, and `zod` schemas in isolation (no DOM needed):
- Apply Boundary Value Analysis (`min - 1`, `min`, `max`, `max + 1`, empty, whitespace, Unicode) and Decision Tables (`test.each`).
- Assert exact error codes and edge cases, never snapshot whole objects blindly.

### Tier 2: Component & UI State Tests (`Vitest + Testing Library`, `Vitest Browser Mode`, or `@playwright/test` Gallery `mount()` + `MSW`)
Test every interactive component, hook, and async screen state in milliseconds using accessible queries (`getByRole`, `getByLabelText`):
- MUST NOT adopt deprecated/removed `@playwright/experimental-ct-*` packages (removed in Playwright 1.62); use `Vitest Browser Mode` (`@vitest/browser-playwright`) or `@playwright/test` built-in `mount()` with a local stories gallery when real-browser rendering is needed.
- **4 Core States (always):** `Loading` (skeleton/indicator), `Empty` (primary CTA), `Error` (with functional `Retry` button), `Success`.
- **5 Conditional States (when applicable):**
  1. `Submitting / In-Flight` (double-click disabled during mutation, rollback on failure);
  2. `Partial / Degraded` (isolated widget error boundary without crashing sibling widgets);
  3. `Unauthorized / Forbidden` (`401`/`403` explicit guard instead of infinite spinner);
  4. `Validation / Dirty Form` (client schema errors + server `422` field error mapping);
  5. `Offline / Reconnecting` (PWA / WebSocket).
- Verify keyboard navigation (`Tab`, `Enter`, `Escape`) and focus visibility.

### Tier 3: API Client & Contract Tests
Test typed HTTP clients (`src/shared/api/`) against `MSW` or schema validators (`zod` / OpenAPI):
- Assert request method, headers, query serialization, `AbortController` cancellation, and `401`/`403`/`422`/`5xx` error normalization.

### Tier 4: Selective Playwright UI E2E + Property & Mutation Checks
- **UI E2E (`ngpowers-playwright-e2e`, when enabled by profile):** Reserve full-stack browser specs strictly for Critical User Journeys and live integration seams (`Extend-Before-Add`, tagged with `@scenario:SCN-*`). Never duplicate form validation matrices in browser E2E.
- **Property-Based Testing (`fast-check`):** Assert round-trip parsing, sorting stability, and filter invariants on arbitrary inputs.
- **Mutation Testing:** Run `StrykerJS --incremental` on Component/Unit suites (`>= 75%` on critical client rules); never run AST mutation across full-stack Playwright E2E.

# TypeScript / JS / Web Stack Audit Card (`frontend`)

Apply when `frontend` is present in `detected_stacks`.

---

## 1. Pillar 1: Unit/Component Coverage, Test Honesty & E2E Rigor

- **Coverage (`>= 80.0%`):** Inspect Vitest/Jest `coverage/coverage-summary.json` or `coverage/lcov.info` (auto-discovered by `ngpowers audit`).
- **Test Honesty (`ngpowers test-honesty --root "<target_path>" --full --report-only --json`):**
  - Zero swallowed assertions (`try { ... expect(...) ... } catch {}`).
  - Zero tautological checks (`expect(true).toBe(true)`), skipped suites (`describe.skip`, `it.skip` without `@allow-skip`), or fake `page.route` `200 OK` mocks on business endpoints in E2E specs.
- **UI Testability:** Interactive controls (`<button>`, `<input>`, `<select>`, modals) carry stable `data-testid` or accessible ARIA roles; no `waitForTimeout` sleeps in Playwright specs.
- **Triage:** Run `ngpowers triage-frontend lint` / `typecheck` / `test` (supports `--cwd` and `--pm auto|npm|pnpm|yarn|bun`; `oxlint` is an optional fast type-aware / import-cycle alternative when configured) and `ngpowers triage-qa playwright`.

---

## 2. Pillar 2 & 3: Architecture, Module Boundaries & God-Files

- **Layering / FSD Boundaries:** Keep routing (`pages/` / `app/`), composite blocks (`widgets/`), user action state machines (`features/`), domain UI (`entities/`), and HTTP/UI primitives (`shared/`) separated.
- **No Monolithic Components (`LOC_THRESHOLDS`):** Flag `.tsx` `> 300` LOC (critical `> 500`), `.ts` `> 350` LOC (critical `> 550`), `.js`/`.css` `> 400` LOC (critical `> 600`). Extract custom hooks (`use*.ts`) and sub-components.
- **Bundle Sync (Vanilla JS/CSS builds):** When generated bundles exist (e.g., `build_bundle.py` / Vite/Next build), verify generated outputs match source modules without hand-edited drift.

---

## 3. Pillar 4–7: CISO Security, Integrations (`INT-BFF-PROXY`) & Hot-Path Performance

- **CISO (`templates/security/js-ts-react.md`):**
  - Zero `dangerouslySetInnerHTML` without strict sanitization, zero `eval()` / `new Function()`, zero secrets in `NEXT_PUBLIC_*` / `VITE_*` client bundles.
  - **BFF Proxies (`app/api/**/route.ts`):** Normalize paths, block `..`/`%2e` traversal, enforce upstream host allowlists (SSRF protection), and verify session/CSRF guards.
  - Run `ngpowers triage-security npm-audit --dir "<target_path>"` (or `pnpm-audit` / `yarn-audit`, or `triage-security auto --dir "<target_path>" --json`; inspect `missing_scanners` even on `exit 1`). For deep RSC/XSS/supply-chain checks, delegate to `ngpowers-js-security-scanner` *(when enabled by profile)*.
- **Effect & Memory Hygiene:** `useEffect` subscribing to `WebSocket`, `EventSource`, `addEventListener`, or `setInterval` MUST return a cleanup function.
- **State & Rendering Perf:** Avoid unnecessary top-level re-renders, unvirtualized huge lists, or un-debounced search fan-out; check `loading`/`empty`/`error`/`success` states and mobile viewport overflow (`<= 375px`).
- **E2E Coverage:** Cross-check `app/api/**/route.ts` and core user journeys against Playwright `*.spec.ts`.

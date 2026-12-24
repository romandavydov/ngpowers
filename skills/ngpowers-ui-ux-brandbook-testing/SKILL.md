---
name: ngpowers-ui-ux-brandbook-testing
description: 'Audit UI/UX: design tokens, responsive layout, WCAG 2.2 AA/AAA contrast, and themes via Playwright/axe. Triggers: brandbook, design tokens, wcag, a11y, брендбук, контраст.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# UI/UX & Design-System Compliance Testing

Verification procedures for `ngpowers-qa` and `ngpowers-frontend-dev` *(when enabled by profile)* covering design-token compliance, WCAG 2.2 contrast/accessibility, theme parity, and responsive overflow integrity.

## 1. Preconditions

- Identify target frontend paths and changed screens/components before auditing.
- Locate design-system documentation (`BRANDBOOK.md`, `DESIGN_SYSTEM.md`, `docs/design/`) and token source files.
- For runtime checks, confirm a reachable local dev server (use `ngpowers with-server` when starting local stacks) and available `@playwright/test` / `@axe-core/playwright`.

## 2. Design System Discovery (Read-Before-Check)

Read all existing token sources before evaluating components:
- Docs: `BRANDBOOK.md`, `DESIGN_SYSTEM.md`, `docs/design/`.
- Tailwind v4 CSS-first tokens: `@theme` and `@custom-variant dark` blocks in CSS entry points.
- Native CSS custom properties: `globals.css`, `variables.css`, `theme.css`, component tokens.
- Legacy Tailwind config: `tailwind.config.*`.
- W3C DTCG `2025.10` JSON: `tokens.json` (`$value`, `$type`, `{alias}` references).

### Design-Token Checklist
- **Tokenized colors:** Components MUST use semantic CSS variables or theme utility classes (e.g., `var(--bg-surface)`, `var(--text-primary)`, `bg-background`, `text-foreground`). Arbitrary hardcoded colors (`hex`, `rgb()`, `hsl()`, `oklch()`, `oklab()`, `lab()`, `lch()`, `color()`) and Tailwind arbitrary values (`bg-[#...]`, `text-[rgb(...)]`, `rounded-[...]`) bypassing tokens are PROHIBITED.
- **Explicit exemptions:** Raw color/size literals are allowed ONLY inside token source files (`:root`, `@theme`, `tokens.json`) and documented brand SVG or data-visualization palette exceptions.
- **Geometry, elevation, typography:** Card, modal, button, and input radii (`--radius-*`), shadow levels, border widths, and type scales (`font-family`, `font-size`, `line-height`) MUST follow the project scale without mixing incompatible styles on one screen.

## 3. Contrast, Themes & Accessibility (WCAG 2.2)

- **Baseline standard:** Target **WCAG 2.2 Level AA** (current baseline; WCAG 3.0 and APCA remain non-normative drafts).
- **Contrast thresholds:**
  - **AA (mandatory):** Normal text `>= 4.5:1`; large text (`>= 18pt` / `24px`, or `>= 14pt` / `18.67px` bold) and active UI boundaries/controls `>= 3:1`.
  - **AAA (optional enhanced tier when required by brandbook):** Normal text `>= 7:1`; large text `>= 4.5:1`.
- **Interactive states & focus:** `hover`, `focus-visible`, `active`, and `disabled` MUST be visually distinguishable. Enforce **WCAG 2.2 `2.4.11 Focus Not Obscured`** (sticky headers, footers, and banners MUST NOT cover focused controls).
- **Theme coverage & FOUC:**
  - Multi-theme apps: verify every changed screen in Dark and Light modes, confirm `color-scheme` matches the active theme, and verify reload persistence without Flash of Incorrect Theme (FOUC).
  - Single-theme apps (e.g., dark-first terminal): verify `color-scheme` prevents unstyled white native inputs, scrollbars, or modals.
- **System preferences & automated a11y:** Check `prefers-reduced-motion: reduce` and `forced-colors: active` (Windows High Contrast). Run `@axe-core/playwright` (`wcag2a`, `wcag2aa`, `wcag21a`, `wcag21aa`, `wcag22aa`) and scoped `toMatchAriaSnapshot()` for semantic regressions (dialogs, navigation, forms).

## 4. Responsive Layout, Touch Targets & Overflow Integrity

- **Target viewports:** `320x568` (WCAG 1.4.10 Reflow), `375x667` (mobile), `768x1024` (tablet), `1440x900` (desktop, plus `1920+` ultrawide).
- **Overflow & viewport units:** At `320px` and `375px`, `document.documentElement.scrollWidth` MUST NOT exceed `document.documentElement.clientWidth`. Prefer `100dvh` over brittle `100vh` on mobile and respect `safe-area-inset-*` for PWA.
- **Target size tiers (verify BOTH `width` and `height`):**
  - **WCAG 2.2 `2.5.8` (AA minimum):** `>= 24x24px` (or spacing exception) for dense desktop controls and toolbars.
  - **WCAG 2.2 `2.5.5` (AAA / mobile touch standard):** `>= 44x44px` for mobile/touch primary interactive controls.
- **Content resilience:** Long names, emails, and localized strings MUST NOT overflow containers (`text-overflow: ellipsis`, `overflow-wrap: break-word`, `min-w-0` on flex/grid children). Numeric table columns, timers, and live metrics MUST use `font-variant-numeric: tabular-nums`.

## 5. Execution, Security & Reference Templates

Read [references/playwright-ui-checks.md](references/playwright-ui-checks.md) only when authoring or debugging Playwright UI, axe-core, ARIA snapshot, or theme tests.

- Run UI suites through NGPowers wrappers: `ngpowers with-server` for local stacks, `ngpowers triage-qa playwright` for execution, and `ngpowers test-honesty` before handoff.
- Follow [QA security invariants](../../templates/security/qa.md): enforce `QA-SEC-08` (`trace: 'retain-on-failure'`, scrub secret headers/cookies from HAR/CI artifacts) and `QA-SEC-09` (MUST NOT stub business APIs with `route.fulfill({ status: 200 })` or `.skip()` tests to pass visual checks).

## 6. Failure Handling (Fail-Closed)

- **Missing brandbook/token sources:** MUST NOT invent tokens. Mark `Design Tokens` as `N/A (no design-system source found)` and run baseline WCAG 2.2 AA + static CSS/TSX checks.
- **Single-theme app:** Mark theme-toggle verification as `N/A (single-theme)` while still auditing `color-scheme` and native controls.
- **Missing Playwright / `@axe-core/playwright` or unreachable server:** Run static CSS/TSX audit (hardcoded colors, `outline-none` without `focus-visible`, `overflow-x` risks) and report runtime checks as `BLOCKED` with the exact reason.
- **Command failure:** If `ngpowers with-server` or `ngpowers triage-qa playwright` exits non-zero, stop and report the exact failure output; MUST NOT claim a visual pass by inspection alone.

## 7. Output Contract

- List findings in terse `file:line: <issue> -> <fix>` format.
- End with a compact 5-row status table using only `PASS | FAIL | N/A | BLOCKED`:

| Area | Status | Notes |
| :--- | :---: | :--- |
| Design Tokens | `PASS\|FAIL\|N/A\|BLOCKED` | Token source & arbitrary literal check |
| Contrast & Themes | `PASS\|FAIL\|N/A\|BLOCKED` | WCAG 2.2 AA/AAA, `color-scheme`, FOUC |
| WCAG 2.2 / axe | `PASS\|FAIL\|N/A\|BLOCKED` | Focus, motion, forced-colors, axe/ARIA |
| Responsive & Targets | `PASS\|FAIL\|N/A\|BLOCKED` | `320`–`1440px` overflow, `width` & `height` |
| Runtime Checks | `PASS\|FAIL\|N/A\|BLOCKED` | Playwright / triage wrapper outcome |

- Keep the handoff summary `<= 1500 B` (zero raw DOM dumps or raw Playwright logs). When an active task exists in `state.db`, log confirmed `FAIL` defects via `ngpowers state add-defect`.

## 8. Scope Boundaries

Delegate adjacent work to the matching skill *(when enabled by profile)*:
- React/Next.js architecture, RSC boundaries, hooks, state -> `ngpowers-frontend`.
- Local stack orchestration (`with-server`) & QA triage execution -> `ngpowers-webapp-testing`.
- Functional E2E journeys, POM architecture, fixtures, seeding -> `ngpowers-playwright-e2e`.
- System architecture & `prd.md` -> `ngpowers-design`.
- JS/CSS bundle size & code splitting -> `ngpowers-bundle-optimizer`.
- Client XSS, token storage, dependency vulnerabilities -> `ngpowers-js-security-scanner`.

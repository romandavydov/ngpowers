---
name: ngpowers-playwright-e2e
description: 'Playwright TS E2E standards: POM fixtures, ARIA locators, storageState, anti-flake, honest healing. Triggers: playwright e2e, page object, *.spec.ts, автотесты, е2е.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Playwright E2E Testing Standards

Standards and invariants for authoring, generating, and healing Playwright TypeScript End-to-End (E2E) tests.

## Preconditions & Scope Boundaries

- **Runtime prerequisites:** Node.js **22+** (Playwright v1.65+ dropped Node 20), `@playwright/test` with installed browsers, and configured `verify.testing_tiers.ui_e2e` (when enabled).
- **Delegate outside scope:**
  - Local server lifecycle (`ngpowers with-server`), Go/npm triage, and `triage-qa --workers <n>` -> `ngpowers-webapp-testing` *(when enabled by profile)*.
  - Design-system tokens, Dark/Light themes, WCAG contrast, and full responsive audits -> `ngpowers-ui-ux-brandbook-testing` *(when enabled by profile)*.
  - Pure logic, form validation matrices, and isolated UI states (`Action: push_down`) -> Vitest / Testing Library / MSW per `ngpowers-frontend` *(when enabled by profile)*.

## 1. Locator Strategy & ARIA Snapshots

Prefer locators in strict priority order:
1. **`page.getByRole(role, options)`** — Primary choice via ARIA roles.
2. **`page.getByLabel(label)`** — Form inputs with associated `<label>`.
3. **`page.getByPlaceholder(placeholder)`** — Inputs without a visible `<label>`.
4. **`page.getByText(text)`** — Static text and notifications.
5. **`page.getByTestId(id)`** — Fallback for complex components using the project test attribute (e.g., `testIdAttribute: 'data-qa'` in `playwright.config.ts`).

### Strict Locator Prohibitions & `.or()` Safety
- MUST NOT use brittle CSS chains or XPath selectors (`div.flex > button.btn-primary`).
- MUST NOT select bare tags (`page.locator('button')`) outside an isolated container.
- Use `.or()` **only** for mutually exclusive variants (A/B tests or incremental attribute migration). If both branches match simultaneously, Playwright throws a strict mode violation — narrow scope with `.filter()` or a parent container instead of bypassing strict mode with a blind `.first()`.
- For structural accessibility assertions, prefer scoped `await expect(container).toMatchAriaSnapshot(...)` with regexes for dynamic text; MUST NOT snapshot the full `body`.

## 2. Test Placement & Agentic Workflow (Seed -> Verify -> Heal)

- **Extend-Before-Add:** Inspect existing specs inside `verify.testing_tiers.ui_e2e.path` (internal or external repository) before creating new tests:
  - `Action: regression`: run targeted existing journeys (`ngpowers triage-qa playwright --tier pr --grep "@spec:..."`), add zero new E2E tests.
  - `Action: extend`: add steps and assertions into the existing journey `*.spec.ts` instead of creating a duplicate `test(...)`.
  - `Action: push_down`: move combinatorics, business math, and isolated UI states to Unit/Component/API tests.
  - `Action: new`: run `ngpowers e2e-gen --spec <delta.md>` only for new Critical User Journeys, cross-service seams, or `[SCN-SEC-*]` UI flows. After scaffolding, wire specs to `utils/fixtures.ts` and `pages/*Page.ts` when POM is used (the generator auto-imports `utils/fixtures.ts` if present).
- **Seed & Accessibility-Tree Verification:** Keep deterministic preconditions in `tests/seed.spec.ts` or fixtures; prefer disk-persisted accessibility snapshots (e.g., `@playwright/cli` or trace snapshots) over dumping raw DOM HTML into agent context.
- **Honest Healing:** When fixing a failing test, repair only drifted locators or waits; MUST NOT weaken or rewrite a failing business assertion. Log a defect via `ngpowers state add-defect --task <ID> --file <path> --line <N> --desc "<msg>"`, and mark `test.fixme` **only** with a tracked defect ID and `// @allow-skip`.

## 3. Auth, Data Seeding & Worker Isolation

- **Project Dependencies & `storageState`:** Prefer a `setup` project (`*.setup.ts` with `dependencies: ['setup']` and optional `teardown`) that authenticates once and saves `playwright/.auth/<role>.json` for test projects. `playwright/.auth/` MUST be in `.gitignore`; MUST NOT commit tokens or real PII (`QA-SEC-06`).
- **Single global DB init:** Clean and seed base state **once** in `global-setup.ts` or a setup project. MUST NOT run `TRUNCATE` inside `test.beforeAll` / `test.beforeEach` under parallel workers.
- **Fast state setup:** Create preconditions via Test Seeding APIs or local API fixtures before opening the UI instead of repeating registration/email flows.
- **Entity & order isolation:** Prefix emails, titles, and IDs with `TEST_WORKER_INDEX` and `randomUUID()`; scope all assertions to the current test's entities. Verify order independence with `--shuffle` (Playwright 1.64+).

## 4. Page Object Model (POM), Waits & Network

- Place pages under `pages/*Page.ts`, extend `BasePage`, declare locators as `readonly` (if `useDefineForClassFields` under Playwright v1.65+ breaks class-field `this.page` initializers, assign `readonly` locators inside `constructor(page)` after `super(page)`).
- MUST NOT place assertions (`expect(...)`) inside Page Objects — keep assertions strictly in `*.spec.ts`.
- Inject Page Objects via `utils/fixtures.ts` (`base.extend<PageFixtures>`). In layered `page.route` fixtures, call `await route.fallback()` (never `route.continue()`); block only explicit third-party analytics/trackers by hostname, and MUST NOT abort fonts (`.woff2`/`.woff`/`.ttf`) or CSS.
- **Strict wait prohibitions:** MUST NOT use `page.waitForTimeout(ms)`, manual `sleep`, or non-retrying checks (`expect(await locator.isVisible()).toBe(true)`). MUST use Web-First Assertions (`await expect(locator).toBeVisible()`, `await expect(page).toHaveURL(...)`).

Read [references/advanced-patterns.md](references/advanced-patterns.md) only when creating/updating POM fixtures, auth setup projects, network handlers, or debugging flakes.
For AppSec E2E/API scenarios, trace/HAR secret scrubbing, test data protection, and AI Security Evals, follow [QA security invariants](../../templates/security/qa.md).

## 5. Test Honesty Invariants

Enforce quality via `ngpowers test-honesty` (diff-first by default; pass `--full` for whole-suite audits) and run suites via `ngpowers triage-qa playwright`:

1. MUST NOT stub business APIs with happy-path mocks (`route.fulfill({ status: 200 })`) in specs, Page Objects, or fixtures (`page.route` / `context.route`). Negative fault-injection (`4xx`/`5xx`, `route.abort()`) is allowed **only** when annotated with `// @fault-injection`.
2. MUST NOT swallow assertion failures: prohibit empty `try { await expect.poll(...) } catch {}` or conditional `if (await locator.isVisible())` without an `else` branch.
3. MUST NOT leave `.skip()` / `.fixme()` without a tracked defect ID and `// @allow-skip` annotation.

## 6. Failure Handling & Output Contract

- **Fail-closed:** If `ngpowers triage-qa playwright` returns `status: "blocked"` (missing configured path), browsers are missing, or the target server is unreachable -> **STOP** and report the exact error without weakening checks or inventing alternate paths. If `ngpowers e2e-gen` returns `warning` (0 matching scenarios) -> inspect `### [SCN-*]` spec headers before authoring new files.
- **Output contract (`<= 150` words, zero raw log dumps):** Report modified/added `*.spec.ts` paths, confirmed `@spec:` / `@scenario:` / `@rev:` tags, `ngpowers test-honesty` verdict, and targeted `ngpowers triage-qa playwright` / `--repeat-each` outcome.

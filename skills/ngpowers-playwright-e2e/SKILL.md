---
name: ngpowers-playwright-e2e
description: 'Playwright TypeScript E2E testing standards: Page Object Model (POM) fixtures, accessibility locators, network optimization, and flake elimination. Triggers: playwright e2e, page object.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Playwright E2E Testing Standards

Standards and invariants for authoring, generating, and debugging Playwright End-to-End (E2E) tests.

## 1. Locator Strategy (Accessibility & User-Facing First)

Prefer locators in strict priority order:
1. **`page.getByRole(role, options)`** — Primary choice via ARIA roles.
2. **`page.getByLabel(label)`** — Form inputs with associated `<label>`.
3. **`page.getByPlaceholder(placeholder)`** — Inputs without a visible `<label>`.
4. **`page.getByText(text)`** — Static text and notifications.
5. **`page.getByTestId(id)`** — Complex components using the project test attribute (e.g., `testIdAttribute: 'data-qa'` in `playwright.config.ts`).

### Strict Locator Prohibitions
- MUST NOT use brittle CSS chains or XPath selectors (`div.flex > button.btn-primary`).
- MUST NOT select bare tags (`page.locator('button')`) outside an isolated container.
- During incremental refactors, use hybrid locators: `this.page.getByTestId('submit-button').or(this.page.getByRole('button', { name: 'Save' }))`.

## 2. Scaffolding, Data Seeding, and Fast Auth

- **Spec-to-E2E scaffolding:** Generate Playwright templates from `### [SCN-*]` spec scenarios:
  ```bash
  ngpowers e2e-gen --spec <delta.md>
  ```
- **Single global DB init:** Clean and seed base state **once** in `global-setup.ts`. MUST NOT run `TRUNCATE` inside `test.beforeAll` / `test.beforeEach` under parallel workers.
- **Fast state setup (Test Seeding API / Test Fixtures):** Create users and preconditions via test APIs or local API fixtures before opening the UI instead of repeating registration/email flows.
- **Fast Auth (session injection):** Inject auth tokens/cookies directly into the browser context via fixtures to jump straight to protected screens.
- **Entity isolation:** Prefix emails, titles, and IDs with `TEST_WORKER_INDEX` and a unique `UUID`; scope all assertions to the current test's entities.

## 3. Page Object Model (POM) and Waits

- Place pages under `pages/`, extend `BasePage`, declare locators as `readonly`.
- MUST NOT place assertions (`expect(...)`) inside Page Objects — keep assertions strictly in `*.spec.ts`.
- Inject Page Objects via `utils/fixtures.ts` (`base.extend<PageFixtures>`) and block heavy third-party scripts/fonts in `BasePage.optimizeNetwork()`.

### Strict Wait Prohibitions
- MUST NOT use `page.waitForTimeout(ms)` or manual `sleep`.
- MUST NOT use non-retrying checks (`expect(await locator.isVisible()).toBe(true)`).
- MUST use Web-First Assertions: `await expect(locator).toBeVisible()`, `await expect(page).toHaveURL(...)`.

For POM/fixture templates, mobile/PWA checks, and Trace Viewer / CPU Throttling debugging, see [references/advanced-patterns.md](file:///.ngpowers/skills/ngpowers-playwright-e2e/references/advanced-patterns.md).
For AppSec E2E/API scenarios, test data/CI artifact protection, and AI Security Evals, follow [QA security invariants](../../templates/security/qa.md).

## 4. Test Honesty Invariants (Zero Fake / Zero Business Mocks)

Enforce test quality locally via `ngpowers test-honesty` and run suites via `ngpowers triage-qa playwright`:

1. MUST NOT stub business APIs with happy-path mocks (`route.fulfill({ status: 200 })`): `page.route` mocking is allowed **only** for negative fault-injection scenarios (`500`, `502`, `route.abort()`) annotated with `// @fault-injection`.
2. MUST NOT swallow assertion failures: prohibit empty `try { await expect.poll(...) } catch {}` or conditional `if (await locator.isVisible())` without an `else` branch.
3. MUST NOT skip tests without justification: remove `.skip()` / `fixme()` before handoff and verify real UI/DB transitions.

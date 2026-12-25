# Playwright E2E Advanced Patterns (`ngpowers-playwright-e2e`)

Reference templates for POM fixtures, `storageState` setup projects, parallel worker isolation, layered network routing, trace-safe flake debugging, and mobile quick checks.

## 1. Page Object Model & Fixtures (`pages/` & `utils/fixtures.ts`)

```typescript
// pages/AuthPage.ts
import { BasePage } from './BasePage';

export class AuthPage extends BasePage {
  // Note: if TS `useDefineForClassFields` (Playwright v1.65+) breaks class-field `this.page`,
  // declare `readonly emailInput: Locator;` and assign inside `constructor(page)` after `super(page)`.
  readonly emailInput = this.page.getByLabel('Email');
  readonly passwordInput = this.page.getByLabel('Password');
  // Prefer semantic roles/labels; use getByTestId() only as a fallback without an accessible role.
  readonly submitButton = this.page.getByRole('button', { name: /sign in/i });

  async login(email: string, password: string) {
    await this.emailInput.fill(email);
    await this.passwordInput.fill(password);
    await this.submitButton.click();
  }
}
```

```typescript
// utils/fixtures.ts
import { test as base } from '@playwright/test';
import { AuthPage } from '../pages/AuthPage';

type PageFixtures = { authPage: AuthPage };

export const test = base.extend<PageFixtures>({
  authPage: async ({ page }, use) => {
    const auth = new AuthPage(page);
    await auth.optimizeNetwork();
    await use(auth);
  },
});

export { expect } from '@playwright/test';
```

## 2. Auth Setup Project & `storageState`

Keep `playwright/.auth/` in `.gitignore` and never persist real PII or production tokens (`QA-SEC-06`).

```typescript
// tests/auth.setup.ts
import { test as setup, expect } from '@playwright/test';

const authFile = 'playwright/.auth/user.json';

setup('authenticate standard user', async ({ page }) => {
  await page.goto('/login');
  await page.getByLabel('Email').fill(process.env.E2E_USER_EMAIL!);
  await page.getByLabel('Password').fill(process.env.E2E_USER_PASSWORD!);
  await page.getByRole('button', { name: /sign in/i }).click();
  await expect(page.getByRole('navigation')).toBeVisible();
  await page.context().storageState({ path: authFile });
});
```

```typescript
// playwright.config.ts (excerpt)
import { defineConfig, devices } from '@playwright/test';

export default defineConfig({
  use: { trace: 'retain-on-failure' },
  projects: [
    { name: 'setup', testMatch: /.*\.setup\.ts/ },
    {
      name: 'chromium',
      dependencies: ['setup'],
      use: { ...devices['Desktop Chrome'], storageState: 'playwright/.auth/user.json' },
    },
  ],
});
```

## 3. Parallel Worker Isolation & Safe Network Layering

```typescript
import { randomUUID } from 'node:crypto';
import { test, expect } from '../utils/fixtures';

test('isolated user creation', async ({ page }) => {
  const workerId = process.env.TEST_WORKER_INDEX ?? '0';
  const testUserEmail = ['user_w', workerId, '_', randomUUID().slice(0, 8), '@example.local'].join('');
  await page.goto('/users');
  await page.getByRole('button', { name: /create user/i }).click();
  await page.getByLabel('Email').fill(testUserEmail);
  await page.getByRole('button', { name: /save/i }).click();
  await expect(page.getByRole('cell', { name: testUserEmail })).toBeVisible();
});
```

```typescript
const BLOCKED_TRACKER_HOSTS = new Set([
  'www.google-analytics.com',
  'analytics.google.com',
  'www.googletagmanager.com',
]);

async optimizeNetwork() {
  await this.page.route('**/*', async (route) => {
    const hostname = new URL(route.request().url()).hostname;
    if (BLOCKED_TRACKER_HOSTS.has(hostname)) {
      await route.abort();
      return;
    }
    // Use fallback() in shared fixtures so test-level route handlers in the LIFO chain still run.
    // Do NOT abort fonts (.woff2/.woff/.ttf) or CSS — missing fonts cause layout shifts and flaky boundingBox() checks.
    await route.fallback();
  });
}
```

## 4. Flake Debugging, Trace Security & Mobile Quick Check

- **Trace & HAR security (`QA-SEC-08`):** Default to `trace: 'retain-on-failure'` (use `on-first-retry` only when `retries > 0` in CI to reduce overhead). Scrub `Authorization`, `Cookie`, and passwords from `trace.zip` / HAR (`urlFilter` excluding auth/payment endpoints) and enforce private, short-TTL CI artifacts.
- **Local debugging:**
  - Interactive UI mode: `npm exec --no -- playwright test --ui`
  - HTML report & Trace Viewer: `npm exec --no -- playwright show-report`
  - Detect order/state coupling (Playwright 1.64+): `npm exec --no -- playwright test --shuffle`
  - Anti-flake stress test: `npm exec --no -- playwright test tests/my-test.spec.ts --repeat-each 20`
  - Slow CI CPU simulation (**Chromium-only via CDP**): guard with `if (browserName === 'chromium')` before `cdpSession.send('Emulation.setCPUThrottlingRate', { rate: 4 })`.
  - Modern CI resilience (Playwright 1.62–1.66+): prefer `retryStrategy: 'isolated' | 'deferred'`, error-message-based conditional `retries`, and `onlyFailures: true` reporters instead of blanket retries. For full execution/sharding CLI flags (`--last-failed`, `--only-changed`, `--fail-on-flaky-tests`, `--pass-with-no-tests`, `--debug=cli`), see `ngpowers-webapp-testing` *(when enabled by profile)*.
- **Mobile quick check:** Under `devices['iPhone 13']`, verify `document.documentElement.scrollWidth <= document.documentElement.clientWidth` (not `innerWidth`, which includes scrollbar width) and interactive touch targets `>= 24x24px` (WCAG 2.2 AA SC 2.5.8; `>= 44x44px` recommended for primary mobile controls). Delegate full responsive, WCAG contrast, and design-token audits to `ngpowers-ui-ux-brandbook-testing` *(when enabled by profile)*.

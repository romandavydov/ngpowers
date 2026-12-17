# Playwright E2E Advanced Patterns (`ngpowers-playwright-e2e`)

Code templates for Page Object Model (POM), custom fixtures, parallel worker isolation, network optimization, mobile checks, and flake debugging.

## 1. Page Object Model and Fixtures (`pages/` & `utils/fixtures.ts`)

```typescript
// pages/AuthPage.ts
import { Page } from '@playwright/test';
import { BasePage } from './BasePage';

export class AuthPage extends BasePage {
  readonly emailInput = this.page.getByLabel('Email');
  readonly passwordInput = this.page.getByPlaceholder('••••••••');
  readonly submitButton = this.page.getByTestId('submit-button');

  async login(email: string, pass: string) {
    await this.emailInput.fill(email);
    await this.passwordInput.fill(pass);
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

## 2. Parallel Worker Isolation and Network Optimization

```typescript
import crypto from 'crypto';
import { test } from '../utils/fixtures';

test('isolated user creation', async () => {
  const workerId = process.env.TEST_WORKER_INDEX ?? '0';
  const uniqueId = crypto.randomUUID().slice(0, 8);
  const testUserEmail = `user_w${workerId}_${uniqueId}@example.local`;
  // Use testUserEmail and unique IDs for all DB/API filtering
});
```

```typescript
async optimizeNetwork() {
  await this.page.route('**/*', (route) => {
    const url = route.request().url();
    if (
      url.includes('google-analytics') ||
      url.endsWith('.woff2') ||
      url.endsWith('.woff') ||
      url.endsWith('.ttf') ||
      url.endsWith('.mp4')
    ) {
      route.abort();
    } else {
      route.continue();
    }
  });
}
```

## 3. Mobile / PWA Responsiveness and Flake Debugging

- **Device emulation (`devices['iPhone 13']`):** Assert zero horizontal scroll (`scrollWidth <= innerWidth`) and interactive touch targets `>= 44x44px` (`boundingBox()`).
- **Local debugging:**
  - Interactive UI mode: `npm exec --no -- playwright test --ui`
  - Trace Viewer (`trace: 'on-first-retry'`): `npm exec --no -- playwright show-report`
  - Simulate slow CI CPU: `cdpSession.send('Emulation.setCPUThrottlingRate', { rate: 4 })`
  - Anti-flake stress test: `npm exec --no -- playwright test tests/my-test.spec.ts --repeat-each 20`

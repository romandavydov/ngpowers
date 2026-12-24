# Playwright UI/UX, Accessibility & Theme Checks

Reference templates for `ngpowers-ui-ux-brandbook-testing`. Follow locator hygiene from `ngpowers-playwright-e2e` *(when enabled by profile)*: use accessible named locators (never bare `.first()` on untargeted roles), Web-First assertions, and zero conditional `isVisible()` skips.

## 1. Multi-Viewport Overflow & Target Size Check

Validates zero horizontal overflow across `320px`–`1440px` and checks **both** `width` and `height` of interactive controls.
- Mobile viewports (`width <= 375`): `>= 44x44px` (`WCAG 2.2 2.5.5` / touch standard).
- Dense desktop controls (`width > 375`): `>= 24x24px` (`WCAG 2.2 2.5.8` AA floor, unless spacing exception applies).

```typescript
import { test, expect } from "@playwright/test";

const VIEWPORTS = [
  { name: "reflow-320", width: 320, height: 568, minTarget: 44 },
  { name: "mobile-375", width: 375, height: 667, minTarget: 44 },
  { name: "tablet-768", width: 768, height: 1024, minTarget: 24 },
  { name: "desktop-1440", width: 1440, height: 900, minTarget: 24 },
] as const;

for (const vp of VIEWPORTS) {
  test(`no horizontal overflow and valid target size at ${vp.name}`, async ({ page }) => {
    await page.setViewportSize({ width: vp.width, height: vp.height });
    await page.goto("/");

    const hasOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth > document.documentElement.clientWidth
    );
    expect(hasOverflow, `Horizontal overflow detected at ${vp.width}px`).toBe(false);

    // Replace regex with the screen's real accessible action name.
    const primaryAction = page.getByRole("button", { name: /continue|save/i });
    await expect(primaryAction).toBeVisible();
    const box = await primaryAction.boundingBox();
    expect(box, "Primary action must have a rendered bounding box").not.toBeNull();
    expect(box!.width).toBeGreaterThanOrEqual(vp.minTarget);
    expect(box!.height).toBeGreaterThanOrEqual(vp.minTarget);
  });
}
```

## 2. Multi-Theme Background, Foreground & FOUC Check

*Use ONLY for apps that support theme switching. For single-theme apps, omit this test and assert `getComputedStyle(document.documentElement).colorScheme` matches the intended theme.*

```typescript
import { test, expect } from "@playwright/test";

test("theme toggle updates background, foreground, and root token without FOUC", async ({ page }) => {
  await page.goto("/");

  const readSurface = () =>
    page.evaluate(() => {
      const style = getComputedStyle(document.body);
      const rootStyle = getComputedStyle(document.documentElement);
      return {
        bg: style.backgroundColor,
        fg: style.color,
        token: rootStyle.getPropertyValue("--bg-surface").trim(),
        colorScheme: rootStyle.colorScheme,
      };
    });

  const before = await readSurface();
  // Replace with the project's accessible theme-toggle name or test-id.
  const toggle = page.getByRole("button", { name: /toggle theme|switch theme/i });
  await expect(toggle).toBeVisible();
  await toggle.click();

  await expect.poll(async () => (await readSurface()).bg).not.toBe(before.bg);
  await expect.poll(async () => (await readSurface()).fg).not.toBe(before.fg);

  const after = await readSurface();
  if (before.token) {
    expect(after.token).not.toBe(before.token);
  }

  // Confirm theme preference persists across reload (no reset/FOUC).
  await page.reload();
  const afterReload = await readSurface();
  expect(afterReload.bg).toBe(after.bg);
  expect(afterReload.fg).toBe(after.fg);
});
```

## 3. WCAG 2.2 AA Automated Scan (`@axe-core/playwright`)

Run scoped or full-view axe checks in a shared fixture or UI audit spec:

```typescript
import { test, expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

test("main view passes WCAG 2.2 Level AA axe checks", async ({ page }) => {
  await page.goto("/");

  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
    // .include("main") // Scope to avoid noise from unowned third-party widgets.
    .analyze();

  expect(results.violations).toEqual([]);
});
```

## 4. Scoped Semantic Contract (`toMatchAriaSnapshot`)

Snapshot focused landmarks (`dialog`, `nav`, `form`) rather than full pages so cosmetic CSS edits do not break semantic assertions. Recent Playwright versions include `[required]` on required controls and `<option label>` accessible names; use regex patterns for dynamic values (dates, prices, IDs).

```typescript
import { test, expect } from "@playwright/test";

test("confirmation dialog preserves accessible structure", async ({ page }) => {
  await page.goto("/settings");
  await page.getByRole("button", { name: /delete account/i }).click();

  await expect(page.getByRole("dialog")).toMatchAriaSnapshot(`
    - dialog:
      - heading "Confirm Deletion" [level=2]
      - button "Cancel"
      - button "Delete"
  `);
});
```

## 5. System Preferences (`prefers-reduced-motion` & `forced-colors`)

```typescript
import { test, expect } from "@playwright/test";

test("respects prefers-reduced-motion", async ({ browser }) => {
  const context = await browser.newContext({ reducedMotion: "reduce" });
  const page = await context.newPage();
  await page.goto("/");

  const duration = await page.getByRole("button", { name: /continue|save/i }).evaluate(
    (el) => getComputedStyle(el).transitionDuration
  );
  const seconds = parseFloat(duration) || 0;
  expect(seconds).toBeLessThanOrEqual(0.01);
  await context.close();
});

test("keeps interactive boundaries visible in forced-colors mode", async ({ browser }) => {
  const context = await browser.newContext({ forcedColors: "active" });
  const page = await context.newPage();
  await page.goto("/");

  const borderStyle = await page.getByRole("button", { name: /continue|save/i }).evaluate(
    (el) => getComputedStyle(el).borderStyle
  );
  expect(borderStyle).not.toBe("none");
  await context.close();
});
```

## 6. Visual Regression (`toHaveScreenshot`) & CI Hygiene

- Run pixel diffs only in standardized container environments (matching OS fonts and anti-aliasing) to avoid cross-platform flake.
- Always mask dynamic content (timestamps, avatars, live counters):
  ```typescript
  await expect(page).toHaveScreenshot("dashboard.png", {
    mask: [page.getByTestId("live-clock"), page.getByTestId("user-avatar")],
  });
  ```
- In CI, forbid silent baseline drift with `npm exec --no -- playwright test --update-snapshots=none`.
- Enforce `trace: "retain-on-failure"` in `playwright.config.ts` and scrub secret headers/cookies from HAR/CI artifacts (`QA-SEC-08`).

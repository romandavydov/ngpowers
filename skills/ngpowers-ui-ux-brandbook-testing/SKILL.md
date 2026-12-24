---
name: ngpowers-ui-ux-brandbook-testing
description: 'Validate UI/UX, responsive layouts, WCAG AA/AAA theme contrast, and design-system token/CSS compliance. Triggers: ui ux testing, brandbook, design tokens, wcag contrast.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# UI/UX & Design-System Compliance Testing

Verification procedures and checklist for `ngpowers-qa` and `ngpowers-frontend-dev` *(when enabled / via `define_subagent`)* covering visual rendering, responsive layout integrity, accessibility (a11y), and design-system adherence.

## 1. Design System Discovery (Read-Before-Check)

Before auditing UI/UX, the agent MUST locate and read the repository's design-token sources:
- Design-system docs (e.g., `BRANDBOOK.md`, `DESIGN_SYSTEM.md`, `docs/design/`).
- Theme and CSS variable files (`globals.css`, `variables.css`, `theme.css`, `tailwind.config.*`, component tokens).

### Design-Token Checklist
- **Tokenized colors:** Components MUST use semantic CSS variables or theme utility classes (e.g., `var(--bg-surface)`, `var(--text-primary)`, `var(--accent-primary)` / `bg-background`, `text-foreground`). Arbitrary hardcoded `hex`/`rgb` colors bypassing design tokens are PROHIBITED.
- **Geometry & radius consistency:** Card, modal, button, and input radii MUST follow the project scale (`--radius-*`) without mixing incompatible styles on a single screen.
- **Elevation, borders, typography:** Use only approved shadow levels, border widths, and type scales (`font-family`, `font-size`, `line-height`).

## 2. Contrast, Themes, and Accessibility (WCAG AA)

- **Theme coverage (Dark / Light Mode):**
  - If the app supports theme switching, verify every new screen in both modes.
  - For single-theme apps (e.g., dark-first terminal), verify no unstyled white native inputs, scrollbars, or modals leak through.
- **Contrast ratios (WCAG 2.1/2.2 AA):**
  - Normal text: `>= 4.5:1` against background.
  - Large text (`>= 18pt` or `>= 14pt bold`) and active UI boundaries: `>= 3:1`.
  - `hover`, `focus-visible`, `active`, and `disabled` states MUST be visually distinguishable.

## 3. Responsive Layout & Overflow Integrity

- **Target viewports:**
  - Mobile: `375px x 667px` (and narrow screens down to `320px`)
  - Tablet: `768px x 1024px`
  - Desktop: `1440px x 900px` (and ultrawide `1920px+`)
- **Zero horizontal scroll & touch targets:**
  - At `375px`, `document.documentElement.scrollWidth` MUST NOT exceed `document.documentElement.clientWidth`.
  - Touch controls MUST have tap areas `>= 44x44px` and respect `safe-area-inset-*` for PWA.
- **Content overflow protection:**
  - Long names, emails, and localized strings MUST NOT break cards or overflow containers (`text-overflow: ellipsis`, `overflow-wrap: break-word`, `min-w-0` on flex/grid children).
  - Numeric table columns, timers, and live metrics MUST use `font-variant-numeric: tabular-nums` to prevent layout jitter.

## 4. Playwright UI/UX Verification Templates

### Mobile Overflow & Touch Target Check
```typescript
import { test, expect } from "@playwright/test";

test.describe("Responsive Layout & Design Token Compliance", () => {
  test.use({ viewport: { width: 375, height: 667 } });

  test("mobile viewport has no horizontal overflow and keeps primary actions accessible", async ({ page }) => {
    await page.goto("/");

    const hasHorizontalOverflow = await page.evaluate(() => {
      return document.documentElement.scrollWidth > document.documentElement.clientWidth;
    });
    expect(hasHorizontalOverflow).toBe(false);

    const primaryBtn = page.getByRole("button").first();
    await expect(primaryBtn).toBeVisible();
    const box = await primaryBtn.boundingBox();
    expect(box?.height).toBeGreaterThanOrEqual(44);
  });
});
```

### Theme Toggle Token Verification
```typescript
test("theme toggle updates root computed background and foreground tokens", async ({ page }) => {
  await page.goto("/");

  const initialBg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
  const themeToggle = page.getByTestId("theme-toggle");

  await expect(themeToggle).toBeVisible();
  await themeToggle.click();
  await expect
    .poll(async () => page.evaluate(() => getComputedStyle(document.body).backgroundColor))
    .not.toBe(initialBg);
});
```

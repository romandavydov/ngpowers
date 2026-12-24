---
name: ngpowers-frontend
description: 'TypeScript React 19 & Next.js 15/16+ dev: state, RSC/use cache, a11y, mobile, triage (not bundle/E2E/XSS). Triggers: react, nextjs, frontend, фронтенд.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# React 19 & Next.js 15/16+ Frontend Development (`ngpowers-frontend`)

Engineering standard for TypeScript web applications on **pure React (Vite / Webpack / Rspack SPA)** and **Next.js 15/16+ (App Router)**.

> **Security (Progressive Disclosure):** For Server Actions, RSC props, CSP, auth (BFF/DPoP), cache isolation, and XSS defenses, MUST follow [JS/TS React security invariants](../../templates/security/js-ts-react.md).

---

## 1. Core React & TypeScript Principles (Read-Before-Assume)

- **Respect existing stack:** Inspect `package.json` before writing code (router, UI kit, form library, state manager, styling, linter: ESLint / Biome / Oxlint). MUST NOT install duplicate libraries without user approval.
- **Minimal state & memoization:** Keep local state minimal; lift state only when required. Compute derived values during render; MUST NOT sync derived state via `useEffect`. When **React Compiler** is enabled, omit redundant manual `useMemo`/`useCallback`; otherwise apply `useMemo` only for verified heavy computations.
- **Composition over boolean props:** Prefer compound components and slot props (`children`, render slots) over boolean-prop explosion (`isLarge`, `hasIcon`, `showFooter`) on reusable primitives.
- **Modern React 19.2/19.3 APIs (when on React 19.2+):** Prefer `useEffectEvent` for non-reactive effect callbacks, `<Activity>` to preserve hidden subtree state, `<ViewTransition>` for animated state transitions, direct `<Context>` in RSC, and native Trusted Types support under strict CSP.
- **4 mandatory async UI states:** Every async screen/widget MUST handle:
  1. `Loading` (structural skeleton or non-blocking indicator without CLS);
  2. `Empty` (clear empty state with primary action);
  3. `Error` (error message with `Retry` action);
  4. `Success` (validated data view).
- **Schema-validated forms:** Validate user input before sending network requests using the project's existing form/schema stack (`zod`, `zod/mini` ~1.9 KB gzip for tight bundles, or `valibot`). Use `react-hook-form` + schema for complex client forms and React 19 `useActionState` for native Server Action forms.

---

## 2. Pure React SPA Standards (Vite / Webpack / Rspack CSR)
*Applies inside React SPAs (`vite.config.*`, `webpack.config.*`, `rspack.config.*`).*

- **Routing & Code Splitting:** Use the project's router (`react-router-dom` / `@tanstack/react-router`). Lazy-load routes and heavy modals/charts via `React.lazy` + `<Suspense>` (delegate chunk audits and budgets to `ngpowers-bundle-optimizer` when enabled by profile).
- **Server state & caching:** Use `TanStack Query` / `SWR` / `RTK Query` or typed API clients with `AbortController`. Configure `staleTime` and avoid duplicate fetches on child mount.
- **Layer isolation:** Keep HTTP clients (`src/shared/api/` or `src/services/`), business hooks, and global stores outside view JSX. Decompose components exceeding 300-350 lines into subcomponents and custom hooks.

---

## 3. Next.js 15/16+ Standards (SSR / App Router)
*Applies strictly inside Next.js apps (`next.config.*`).*

Read [references/nextjs-16-patterns.md](references/nextjs-16-patterns.md) only when `next.config.*` is present and working on Cache Components, `proxy.ts`, or streaming/prefetch tuning.

### 3.1. RSC, `'use client'`, and Hydration Safety
- **RSC by default:** Build pages and layouts as Server Components to minimize client JS. Place `'use client'` strictly on leaf interactive components (handlers, forms, dropdowns, client hooks).
- **No blocking `<ClientOnly>` wrappers:** MUST NOT wrap entire layouts or pages in components returning `null` until `useEffect` (destroys SSR markup, triggers double remounts and flicker).
- **Hydration safety:** Isolate locale/timezone-dependent formatting or use `suppressHydrationWarning` strictly on intentional timestamp leaves.

### 3.2. Caching, Streaming & Instant Navigation
- **`React.cache()` vs `'use cache'`:** Use `React.cache()` for per-request deduplication (e.g., `generateMetadata()` and `Page`), and `'use cache'` + `cacheLife()` / `cacheTag()` for cross-request Cache Components (default in Next.js 16.4+). Note that `React.cache()` is isolated inside `'use cache'` boundaries.
- **Streaming & frame-0 feedback:** Provide lightweight structural `loading.tsx` / `<Suspense>` boundaries on dynamic route segments and immediate click feedback via `useLinkStatus` or `useTransition`. Turbopack is the default bundler in Next.js 16+ (Webpack deprecated toward Next.js 17).

### 3.3. Prefetch & Localized Routing (i18n)
- **Localized links:** In locale-prefixed i18n apps (`next-intl` or `[locale]` segment), use localized `Link` / `useRouter` to avoid `307` redirect hops on every click and prefetch.
- **Prefetch budget:** Keep prefetch enabled for primary header navigation; set `prefetch={false}` on secondary footer links (`/terms`, `/privacy`, `/faq`).

### 3.4. Zero Server-to-Client Waterfalls
- **Pass `initialData` from Server to Client:** Fetch in server `Page`, map to a minimal public DTO, pass `initialData` (`<DetailClient initialData={entity} />`), and parallelize independent reads via `Promise.all`.
- **Anti-Pattern (FORBIDDEN):** Fetching in server `generateMetadata()`, ignoring the result in `Page`, and re-fetching in client `useEffect`.

### 3.5. Hardened Server Actions, `proxy.ts` & Patch Hygiene
- Every `'use server'` Action MUST verify the user session, enforce object-level authorization (BOLA/IDOR), and validate payloads with a `.strict()` schema (`zod` or `next-safe-action`).
- MUST NOT rely solely on `proxy.ts` (Next.js 16 replacement for `middleware.ts`) for authorization.
- MUST NOT mix user-scoped/session data inside shared `'use cache'` or `unstable_cache` boundaries.
- On RSC/Next.js apps, verify patched framework versions via `ngpowers triage-security auto` (guards against RSC Flight, Server Action, and proxy bypass advisories).

---

## 4. Build, Test & Quality Verification

Read [references/testing-pyramid.md](references/testing-pyramid.md) only when authoring or reviewing frontend tests.

Run checks through NGPowers triage wrappers (auto-detects `npm` / `pnpm` / `yarn` / `bun`, supports `--cwd <app_dir>` for monorepos, and handles ESLint / Biome / Oxlint scripts):
- **Build:** `ngpowers triage-frontend build [--cwd <dir>]`
- **TypeScript typecheck:** `ngpowers triage-frontend typecheck [--cwd <dir>]`
- **Lint (ESLint / Biome / Oxlint):** `ngpowers triage-frontend lint [--cwd <dir>]`
- **Tests:** `ngpowers triage-frontend test [--cwd <dir>]`

Wrappers strip ANSI noise and emit compact JSON with the top 3 actionable errors on failure.

**Output Contract (`<= 200` words):** Report changed files, covered async UI states (4 core + applicable conditional), and actual verification status (`PASS` / `FAIL` / `SKIPPED: <reason>`) for `build`, `typecheck`, `lint`, and `test`. Never claim checks passed unless actually executed.

---

## 5. Mobile-First Responsiveness & Accessibility (a11y)

- **Mobile-First & zero horizontal overflow:** Layouts MUST adapt down to `320px-375px` with no `overflow-x` scroll (`min-w-0` on flex/grid children, `overflow-wrap: break-word`, `font-variant-numeric: tabular-nums` on live numeric columns).
- **Touch targets:** Default **`>= 44x44px`** for primary touch controls (buttons, nav, CTAs). Minimum **`24x24px`** with non-overlapping spacing is permitted only in dense data tables or inline controls (WCAG 2.2 SC 2.5.8 AA).
- **Semantics, keyboard & motion:** Use semantic HTML (`<button>`, `<nav>`, `<main>`, `<dialog>`), `aria-label` on icon buttons, visible `:focus-visible` outlines, and respect `prefers-reduced-motion`.
- **PWA** *(only when the project ships a web manifest or service worker)*: Respect `safe-area-inset-*` padding and provide an explicit offline fallback state.

---

## 6. Boundaries (Delegate When Enabled by Profile)

- Bundle/chunk audits & performance budgets -> `ngpowers-bundle-optimizer` *(when enabled by profile)*.
- Design-token, dark/light theme & WCAG contrast verification -> `ngpowers-ui-ux-brandbook-testing` *(when enabled by profile)*.
- Dependency CVEs, SAST & `state.db` vulnerability logging -> `ngpowers-js-security-scanner` *(when enabled by profile)*.
- Multi-server local QA orchestration (`with-server`) & release gates -> `ngpowers-webapp-testing` *(when enabled by profile)*.
- Full-stack Playwright CUJ specs & POM authoring -> `ngpowers-playwright-e2e` *(when enabled by profile)*.

---

## 7. Guardrails & Failure Handling (Fail-Closed)

- **Missing tooling or workspace:** If `package.json`, `node_modules`, package manager binary, or target monorepo `--cwd` directory is missing, STOP and report the exact blocker instead of guessing or running unscoped installs.
- **Missing script or repeated failure:** If `lint`, `typecheck`, or `test` script is missing or `triage-frontend` fails twice consecutively, STOP, report the exact top errors, and escalate rather than looping blindly.
- **Contract or scope conflict:** If a frozen API/UI contract is contradictory or backend edits are required, STOP and escalate (`needs_contract_change` when running as a subagent); MUST NOT invent undocumented payload fields or modify out-of-scope backend files.
- **No silent suppressions or unapproved deps:** MUST NOT silence compiler/linter errors (`@ts-ignore`, `@ts-expect-error` without reason, `as any`, `eslint-disable`, `biome-ignore`) or install new npm dependencies without explicit user approval.

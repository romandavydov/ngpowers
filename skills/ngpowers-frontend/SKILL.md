---
name: ngpowers-frontend
description: 'Frontend development standard for React 19 and Next.js 15/16+ (App Router SSR), instant navigation, state management, a11y, and responsiveness. Triggers: react, nextjs, frontend.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# React 19 & Next.js 15/16+ Frontend Development (`ngpowers-frontend`)

Engineering standard for TypeScript web applications on **pure React (Vite / Webpack SPA)** and **Next.js 15/16+ (App Router)**.

> **Security (Progressive Disclosure):** For Server Actions, RSC props, CSP, auth (BFF/DPoP), and XSS defenses, MUST follow [JS/TS React security invariants](../../templates/security/js-ts-react.md).

---

## 1. Core React & TypeScript Principles (Read-Before-Assume)

- **Respect existing stack:** Inspect `package.json` before writing components (router, UI kit, form library, state manager: Zustand / Redux Toolkit / Jotai / TanStack Query, Tailwind / CSS Modules / ShadCN / MUI). MUST NOT install duplicate libraries without user approval.
- **Minimal state:** Keep local state minimal; lift state only when required. Compute derived values during render (or `useMemo` for heavy collections); MUST NOT sync derived state via `useEffect`.
- **4 mandatory async UI states:** Every async screen/widget MUST handle:
  1. `Loading` (structural skeleton or non-blocking indicator without CLS);
  2. `Empty` (clear empty state with primary action);
  3. `Error` (error message with `Retry` action);
  4. `Success` (validated data view).
- **Typed form validation (`react-hook-form` + `zod`):** MUST validate user input against a schema before sending network requests.

---

## 2. Pure React SPA Standards (Vite / Webpack / CSR)
*Applies inside React SPAs (`vite.config.ts`, `webpack.config.js`, `rspack.config.js`).*

- **Routing & Code Splitting:** Use the project's router (`react-router-dom` / `@tanstack/react-router`). Lazy-load routes and heavy modals/charts via `React.lazy` + `<Suspense>` (see `ngpowers-bundle-optimizer` when enabled by profile).
- **Server state & caching:** Use `TanStack Query (React Query)` / `SWR` / `RTK Query` or typed API clients with `AbortController`. Configure `staleTime`, avoid duplicate fetches on child mount, and prefetch on `onMouseEnter`.
- **Layer isolation:** Keep HTTP clients (`src/shared/api/` or `src/services/`), business hooks, and global stores outside view JSX. Decompose components exceeding 300–350 lines into subcomponents and custom hooks.

---

## 3. Next.js 15/16+ Standards (SSR / App Router — 2026 Best Practices)
*Applies strictly inside Next.js apps (`next.config.ts` / `next.config.mjs`).*

### 3.1. React Server Components (RSC) & `'use client'` Boundaries
- **RSC by default:** Build pages and layouts as Server Components to minimize client JS. Place `'use client'` strictly on leaf interactive components (handlers, forms, dropdowns, client hooks).
- **No blocking `<ClientOnly>` wrappers on Layout/Page:** MUST NOT wrap entire layouts or pages in components returning `null` until `useEffect` (destroys SSR markup, triggers double remounts and flicker).

### 3.2. Instant Navigation & App Shell (< 50ms)
- **Mandatory `loading.tsx` in dynamic route segments:**
  - When a parent `layout.tsx` calls dynamic APIs (`headers()`, `cookies()`), child routes switch to **Dynamic Rendering (SSR)**.
  - Next.js 15/16 `<Link>` prefetches dynamic routes only up to the nearest `loading.tsx`. Every major dynamic route directory (`orders/`, `orders/[id]/`, `users/[id]/`, `dashboard/`) MUST provide a lightweight structural `loading.tsx` skeleton.
- **0ms click feedback:** Every route transition MUST provide immediate frame-0 feedback via a navigation indicator, `useLinkStatus`, or `useTransition`.

### 3.3. Prefetch & Localized Routing (i18n) Hygiene
- **Localized links:** In locale-prefixed i18n apps (`next-intl` or `[locale]` segment), all internal links MUST use the localized `Link` / `useRouter` to avoid `307 Temporary Redirect` middleware hops on every click and prefetch.
- **Prefetch budget:** Keep prefetch enabled for primary `Header` navigation; set `prefetch={false}` on secondary `Footer` links (`/terms`, `/privacy`, `/faq`) to prevent background RSC request storms.

### 3.4. Zero Server-to-Client Waterfalls
- **Deduplicate server fetches with `React.cache()`:** Wrap data loaders shared between `generateMetadata()` and `Page` in `React.cache()`.
- **Pass `initialData` from Server to Client:**
  - **Anti-Pattern (FORBIDDEN):** Fetching in server `generateMetadata()`, ignoring the result in `Page` (`return <DetailClient />`), and re-fetching in client `useEffect`.
  - **Standard:** Fetch in server `Page`, pass `initialData` (`<DetailClient initialData={entity} />`), and run independent fetches in parallel via `Promise.all`.

### 3.5. Hardened Server Actions
- Every `'use server'` Action MUST verify the user session, enforce object-level authorization (BOLA/IDOR), and validate input payloads with a schema (`zod` or `next-safe-action`).

---

## 4. Build & Quality Verification

For unit, component, contract, and E2E layer placement, see [references/testing-pyramid.md](references/testing-pyramid.md).
Run checks through NGPowers triage wrappers to avoid raw build/lint log noise:
- **Build:** `ngpowers triage-frontend build` (or MCP `ngpowers_triage(action="frontend", params={"command": "build"})`).
- **TypeScript typecheck:** `ngpowers triage-frontend typecheck`.
- **ESLint & TS lint:** `ngpowers triage-frontend lint` (or MCP `ngpowers_triage(action="frontend", params={"command": "lint"})`).

Wrappers filter noise and emit compact JSON with the top 3 errors on failure.

---

## 5. Mobile-First Responsiveness, Accessibility (a11y) & PWA

Every frontend change MUST preserve responsiveness and accessibility:
- **Mobile-First & zero horizontal overflow:** Layouts MUST adapt down to `320px–375px` with no `overflow-x` scroll.
- **Touch targets:** Mobile interactive elements (buttons, links, inputs) MUST have a minimum **44x44px** hit area.
- **Semantics & keyboard navigation:** Use semantic HTML (`<button>`, `<nav>`, `<main>`, `<dialog>`), `aria-label` on icon buttons, and visible `:focus-visible` outlines.

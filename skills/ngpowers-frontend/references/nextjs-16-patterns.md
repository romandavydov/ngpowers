# Next.js 16+ & React 19.2/19.3 App Router Patterns (`ngpowers-frontend`)

Load this reference strictly when `next.config.*` is present and the task touches Cache Components, `proxy.ts`, streaming/prefetch tuning, or React 19.2/19.3 App Router primitives.

---

## 1. Cache Components (`cacheComponents: true`) & `'use cache'`

Next.js 16 moves from implicit caching to explicit opt-in **Cache Components** (default in `create-next-app` starting in Next.js 16.4+):

```ts
// next.config.ts
import type { NextConfig } from 'next';

const nextConfig: NextConfig = {
  cacheComponents: true,
};

export default nextConfig;
```

- **Apply `'use cache'` explicitly** at file, async component, or async function level alongside `cacheLife()` and `cacheTag()`.
- **Invalidation:** Pair `cacheTag('catalog')` with `revalidateTag()` (stale-while-revalidate) or `updateTag()` (read-your-writes inside Server Actions).
- **`React.cache()` vs `'use cache'`:**
  - `React.cache()` deduplicates calls within a **single request** (e.g., `generateMetadata()` and `Page`).
  - `'use cache'` persists results **across requests**.
  - **Isolation rule:** Values memoized by `React.cache()` *outside* a `'use cache'` boundary are NOT visible *inside* it.
- **Security rule (cross-tenant isolation):** NEVER read `cookies()`, `headers()`, user sessions, or tenant-private records inside shared unkeyed `'use cache'` or `unstable_cache`. Keep dynamic user-scoped subtrees behind `<Suspense>` / `loading.tsx`.

---

## 2. Network Boundary: `proxy.ts` vs Legacy `middleware.ts`

Next.js 16 renames `middleware.ts` to **`proxy.ts`** to clarify the isolated request-interception boundary on the Node.js runtime:

```ts
import { NextResponse, type NextRequest } from 'next/server';

export function proxy(request: NextRequest) {
  return NextResponse.next();
}

export const config = {
  matcher: ['/((?!api|_next/static|_next/image|favicon.ico).*)'],
};
```

- Use `proxy.ts` strictly for lightweight redirects, rewrites, security headers, and locale routing.
- `'use cache'` and cached data fetching do NOT run inside `proxy.ts`.
- **Defense-in-depth:** MUST NOT treat `proxy.ts` (or legacy `middleware.ts`) as the sole authorization gate. Always re-verify session and object-level permissions (BOLA/IDOR) inside Server Components, Route Handlers, and Server Actions.

---

## 3. Instant Navigations, Streaming & Turbopack

- **Hybrid shell + streaming:** Render static and `'use cache'` shells immediately; stream dynamic/personalized blocks through granular `<Suspense>` boundaries and segment `loading.tsx` skeletons.
- **Partial prefetching:** Keep primary navigation `<Link>` prefetch enabled and set `prefetch={false}` on low-priority footer/legal routes to avoid RSC request storms.
- **Turbopack default:** Turbopack is the default bundler for `next dev` and `next build` in Next.js 16+ (Webpack support deprecated toward Next.js 17). Avoid introducing new Webpack-only custom loaders unless constrained to legacy Next.js 15 builds.

---

## 4. React 19.2/19.3 Primitives in App Router

- **`<Activity mode="visible" | "hidden">`:** Preserve state/DOM for hidden tabs, drawers, or background routes without paying active effect cost.
- **`useEffectEvent`:** Extract non-reactive callbacks from `useEffect` without polluting dependency arrays or triggering redundant effect re-runs.
- **`<ViewTransition>`:** Animate enters, exits, and layout moves triggered by `startTransition`, `<Suspense>` reveals, or `useDeferredValue`.
- **Direct `<Context>` in RSC & Trusted Types:** Render `<Context>` providers cleanly where supported by React 19.3 and leverage built-in React DOM Trusted Types compatibility when enforcing strict nonce-based CSP.

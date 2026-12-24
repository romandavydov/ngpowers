# JS / TS / React / Next.js Deep Security Checks

Load on demand from `ngpowers-js-security-scanner` when auditing Next.js App Router/RSC/Cache, CSP/Trusted Types, OAuth BFF/DPoP, or JS supply chain. Every check is read-only.

## 1. RSC, Server Actions & Next.js Cache

- **Server Actions (`'use server'`):** Every exported action and Route Handler MUST verify authentication, object/function-level authorization (BOLA/BFLA), and runtime schema validation (`.strict()` `zod` / `valibot`). MUST NOT trust client-supplied `userId`, `tenantId`, or `role`, or rely solely on `middleware.ts`. TypeScript types vanish at runtime.
- **RSC Flight & deserialization (`CVE-2026-126187`, `CVE-2026-23869`):** Verify `react`, `react-dom`, `next`, and `react-server-dom-{webpack,parcel,turbopack}` are patched against Flight typed-array deserialization RCE and Server Function DoS via SCA (`osv-scanner` / `npm-audit` / `pnpm-audit` / `yarn-audit`).
- **Server-to-Client data isolation:** Keep DB/ORM access inside a Data Access Layer marked with `import 'server-only'`. Map entities to minimal public DTOs before crossing `'use client'` boundaries and protect sensitive values with `experimental_taintUniqueValue`.
- **Cache isolation (`GHSA-mfr8-8qww-v76h`):** Audit any combination of `'use cache'` and `unstable_cache()` for cross-tenant or root-parameter leaks under concurrent cold fills. Wrap per-request server loaders in `React.cache()`, never module-level mutable singletons.
- **Platform & media paths (`CVE-2026-75604`, `GHSA-2xp9-vwfh-vxw4`, `CVE-2026-94545`):** Check deployment OS (Windows Next.js hosts require patched path-traversal builds). Restrict `images.remotePatterns` to exact hostnames (forbid `**`), verify `sharp`/`libheif` AVIF patches, and avoid unsanitized user input in `next/og` `ImageResponse` SVG pipelines.

## 2. Client-Side DOM, XSS, CSP & Trusted Types

- **HTML & URL sinks:** MUST NOT pass untrusted strings to `dangerouslySetInnerHTML`, `innerHTML`, `outerHTML`, `document.write`, or dynamic `href`/`src`. When rich HTML is required, sanitize with `DOMPurify.sanitize(...)` / `isomorphic-dompurify` and validate URL schemes via `new URL()` (`http:` / `https:` only).
- **SSR hydration escaping:** Escape `<` as `\u003c` whenever embedding `JSON.stringify(data)` inside `<script>` tags.
- **Strict CSP & Trusted Types:** Enforce nonce-based CSP with `'strict-dynamic'` (forbid `'unsafe-inline'` and `'unsafe-eval'`), restrict `connect-src` to approved origins, and enable `require-trusted-types-for 'script'` with explicit sanitization policies (`trusted-types dompurify`).

## 3. Auth, Tokens, Cookies & Cross-Origin Boundaries

- **Token storage:** MUST NOT store JWTs, refresh tokens, or API keys in `localStorage` or `sessionStorage`. Prefer the **BFF pattern** with `HttpOnly; Secure; SameSite=Strict/Lax` cookies plus `Origin`/`Sec-Fetch-Site` checks. Pure SPAs without a BFF MUST use OAuth 2.1 `PKCE + DPoP` (sender-constrained tokens).
- **Open redirects:** Reject URLs starting with `//` or containing `\`. Resolve against a fixed origin via `new URL(target, fixedOrigin)` and verify `parsed.origin === fixedOrigin` (or strict allow-listed origins) before `router.push` / `redirect()`.
- **`postMessage` & CORS:** Assert exact `event.origin` equality before processing `message` events (never substring/regex prefix checks). Enforce static CORS origin allow-lists with `Vary: Origin` (forbid reflecting `Origin` with `Access-Control-Allow-Credentials: true`). Forbid `serverActions.allowedOrigins: ['*']`.

## 4. BFF / Route Handlers, SSRF, Prototype Pollution & ReDoS

- **SSRF:** Never pass user input directly into server-side `fetch()` or `axios`. Enforce an explicit hostname/port allow-list, disable or re-validate HTTP redirects, and block private, loopback, link-local, and cloud metadata (IMDS) IP ranges **after DNS resolution**.
- **Prototype pollution:** Guard `deepMerge`, `Object.assign`, and dynamic `obj[userKey]` writes on untrusted JSON against `__proto__`, `constructor`, and `prototype`. Prefer `Map`, `Object.create(null)`, and `Object.hasOwn`.
- **Client env & crypto:** Flag secrets/service-role keys in `NEXT_PUBLIC_*` or `VITE_*` variables. Require CSPRNG (`crypto.getRandomValues` / `node:crypto.randomBytes`) instead of `Math.random()` for tokens/nonces/IDs.
- **ReDoS:** Flag nested quantifiers (e.g., `(a+)+`) on user input; require linear patterns and explicit input length caps before RegExp execution.

## 5. JS / TS Supply Chain & CI Hardening

- **Install lifecycle scripts:** Verify `ignore-scripts=true` is enforced in project `npm` configuration (`npm config`) for `npm` projects. For `pnpm` v10+, confirm default build-script blocking is preserved with minimal explicit `allowBuilds` / `strictDepBuilds`. Audit newly added `preinstall`/`install`/`postinstall` scripts in `package.json`.
- **Release cooldown & trust policy:** Check for `minimumReleaseAge` (in `pnpm-workspace.yaml`, Renovate, or Dependabot) and `trustPolicy: no-downgrade` to reduce zero-day compromise exposure and silent provenance downgrades.
- **Deterministic CI & integrity:** Require frozen installs in CI (`npm ci`, `pnpm install --frozen-lockfile`, `yarn install --immutable`), Subresource Integrity (`integrity="sha384-..."`) on external CDN scripts, and dedicated, isolated OIDC **Trusted Publishing** workflows (avoid long-lived static registry publish tokens; restrict publish triggers and permissions).

## 6. AI / LLM Output & Fail-Closed Error Boundaries

- **LLM / Markdown rendering (`OWASP ASI01`):** Disable `rehype-raw`, block untrusted external image URLs in LLM Markdown (data exfiltration prevention), and rasterize or isolate untrusted same-origin SVGs. Validate LLM tool-call arguments with strict runtime schemas (`zod`/`valibot`).
- **Fail-closed error handling (`A10:2025`):** Forbid empty `catch {}` blocks around auth/authZ/payment logic. Ensure `error.tsx` / Error Boundaries return generic messages without leaking `error.stack`, internal paths, or tokens.

# Security Invariants: JS / TS / React / Next.js (Agent Rules 2026)

**Auto-Triage:** `ngpowers triage-security npm-audit`, `ngpowers triage-security owasp-scan`

| ID | Anti-Pattern / Sink (Flag in Diff) | Required Secure Pattern | Sev |
| :--- | :--- | :--- | :--- |
| `JS-SEC-01` | `dangerouslySetInnerHTML`, `innerHTML`, `href={url}` without scheme check (`CWE-79`) | `DOMPurify.sanitize(...)` + `new URL()` allow-list (`http:`/`https:`) + Trusted Types API | HIGH |
| `JS-SEC-02` | `JSON.stringify(data)` inside SSR `<script>` without escaping (`CWE-79`) | Escape `<` as `\u003c` during hydration and enforce strict nonce-based `CSP` (`strict-dynamic`) | HIGH |
| `JS-SEC-03` | `'use server'` Action trusts `userId` arg or relies solely on `middleware.ts` (`A01`) | Verify session, BOLA/BFLA permissions, and `.strict()` Zod schema **inside every Server Action** | CRIT |
| `JS-SEC-04` | Passing full ORM entity from Server Component to `'use client'` (`CWE-200`) | DAL layer with `import 'server-only'`, map to minimal public DTO, use `experimental_taintUniqueValue` | HIGH |
| `JS-SEC-05` | Secrets/tokens in `NEXT_PUBLIC_*` or `VITE_*` env vars (`CWE-798`) | Only public config in client-prefixed vars; keep secrets strictly server-side / BFF | CRIT |
| `JS-SEC-06` | `deepMerge` or `obj[userKey]` on raw JSON without `__proto__` filter (`CWE-1321`) | Block `__proto__`, `constructor`, `prototype`; use `Map`, `Object.create(null)`, or `Object.hasOwn` | HIGH |
| `JS-SEC-07` | Storing JWT / refresh token in `localStorage` or `sessionStorage` (`CWE-922`) | BFF pattern with `HttpOnly; Secure; SameSite=Strict/Lax` cookie + `Origin`/`Sec-Fetch-Site` or `PKCE + DPoP` | HIGH |
| `JS-SEC-08` | Redirect via `url.startsWith('/')` or `postMessage` without `origin` check (`CWE-601`) | Reject `//` and `\`, parse `new URL(u, fixedOrigin)`; assert exact `event.origin` equality | HIGH |
| `JS-SEC-09` | Reflecting `req.headers.origin` in CORS with `Allow-Credentials: true` (`CWE-942`) | Static domain allow-list + `Vary: Origin`; forbid `serverActions.allowedOrigins: ['*']` | HIGH |
| `JS-SEC-10` | `images.remotePatterns: [{ hostname: '**' }]` or BFF `fetch(userUrl)` (`CWE-918`) | Exact hostnames in `next/image`; in BFF enforce host allow-list, disable redirects, validate resolved IP | HIGH |
| `JS-SEC-11` | Nested RegExp quantifiers `(a+)+` in server/client validation (`CWE-1333`) | Linear non-backtracking patterns; cap input string length before running RegExp | MED |
| `JS-SEC-12` | `npm install` without lockfile/disabled scripts or external CDN without SRI (`A03:2025`) | `ignore-scripts=true` in `.npmrc`, `npm ci` / `--frozen-lockfile`, `integrity="sha384-..."`, provenance | HIGH |
| `JS-SEC-13` | Rendering raw HTML/external images in AI chat output or same-origin SVG `<img>` (`ASI01`) | Disable `rehype-raw`, block external image URLs in LLM Markdown (anti-exfiltration), rasterize untrusted SVG | HIGH |
| `JS-SEC-14` | Empty `catch {}`, `error.stack` in `error.tsx`, or module-singleton SSR cache (`A10:2025`) | `fail-closed` auth, generic Error Boundary UI, `React.cache()` for per-request SSR isolation | HIGH |

## PR / Verify Gate
- **BLOCKED if** a `'use server'` Action or `Route Handler` lacks `session` + ownership (BOLA) + `zod` validation.
- **BLOCKED if** secrets appear in `NEXT_PUBLIC_*`/`VITE_*`, tokens in `localStorage`, or unsanitized `dangerouslySetInnerHTML`.
- **BLOCKED if** `ngpowers triage-security npm-audit` or `owasp-scan` reports CRITICAL/HIGH vulnerabilities.

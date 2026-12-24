# Frontend & BFF Resilience Audit Reference (`frontend-bff`)

Load this reference **only** when `package.json` (`next.config.*`, `vite.config.*`, `*.ts`, `*.tsx`) is in the audit scope *(React 19 / Next.js 15–16+ / TypeScript BFF)*.

## 1. Request Cancellation & Timeouts
- Require `AbortController` / `AbortSignal.timeout(ms)` (or `AbortSignal.any([userSignal, AbortSignal.timeout(ms)])`) on all client and BFF `fetch` calls.
- Cancel superseded/unmounted queries (`TanStack Query` / `SWR` signal forwarding or `useEffect` cleanup).

## 2. Retries, `429` & Mutation Idempotency
- Respect `Retry-After` headers and enforce bounded exponential backoff + jitter.
- **MUST NOT** retry 4xx responses (except `408` / `429`) or auto-retry non-idempotent `POST` / `PATCH` mutations without an `Idempotency-Key` and UI double-submit guard.

## 3. Graceful Degradation & Blast Radius
- Isolate independent widgets and routes with React `ErrorBoundary` / Next.js `error.tsx` so a single failing dependency does not crash the entire page.
- Verify all 4 async UI states (`Loading`, `Empty`, `Error` with explicit `Retry`, `Success`) and stale-while-revalidate fallback for non-critical reads.
- Keep auth, session, RBAC, and payment flows strictly **fail-closed**.

## 4. BFF / Node Server Resilience & Shutdown
- Configure Node/HTTP server timeouts (`headersTimeout`, `requestTimeout`, `keepAliveTimeout`) to prevent hanging sockets and Slowloris attacks.
- Bound concurrent upstream fan-out (flag unbounded `Promise.all` over large dynamic lists; use concurrency limits and partial-failure handling via `Promise.allSettled` where appropriate).
- Handle `SIGTERM` once: flip readiness probe to `503` + Kubernetes native `preStop: { sleep: { seconds: N } }` -> `server.close()` (drain in-flight SSR/API requests) -> flush OpenTelemetry exporters -> close DB/cache clients last.

## 5. Verification
- Run `ngpowers triage-frontend test` when verifying fixes or active test suites.

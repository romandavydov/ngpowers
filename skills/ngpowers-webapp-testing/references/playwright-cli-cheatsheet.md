# Playwright CLI & Local Server Cheatsheet (`ngpowers-webapp-testing`)

Reference loaded only when choosing `webServer` vs `with-server`, debugging flakes/sharding, or using Playwright 1.62–1.66 CLI flags.

## 1. `playwright.config.ts` `webServer` vs `ngpowers with-server`

| Scenario | Recommended Tool | Why |
| :--- | :--- | :--- |
| App servers already configured in `playwright.config.ts` | `webServer: [...]` / `testProject.webServer` (v1.66+) | Starts only required project servers, native `reuseExistingServer: !process.env.CI`. |
| Ad-hoc multi-service stack (e.g., Python/Go API + Vite UI) without Playwright config | `ngpowers with-server` | Enforces `shell=False`, free-port pre-check, captured startup log tail, and process-tree teardown. |
| Single non-Playwright suite (`api-e2e`, `go-test`, `npm`) needing a live backend | `ngpowers with-server` | Wraps any CLI runner uniformly with readiness polling and cleanup. |

## 2. Playwright 1.62–1.66 Diagnostic & Execution Flags

- **Runtime baseline:** Node.js **22+** (Node.js 20 support dropped in Playwright v1.65).
- **Parallelism:** `--workers=<n>` (or `--workers=50%`, `--workers=1` for serial debugging). Prefer isolated worker entities over serializing the whole suite.
- **Targeted reruns:**
  - `--last-failed` — re-execute only failures from the previous run.
  - `--only-changed` — run specs affected by local Git changes.
  - `--fail-on-flaky-tests` — fail CI/release gates when a test passes only on retry.
- **Ordering & shard safety:**
  - `--shuffle` — randomize test order to expose shared-state leakage between tests.
  - `--pass-with-no-tests` — prevent empty filtered shards from failing with `"No tests found"` (v1.65+).
- **Terminal debugging:** `--debug=cli` for stepping inside agent/terminal sessions without opening a GUI; use `retryStrategy: 'deferred'` or `'isolated'` in config when tuning infrastructure retries.
- **TypeScript class fields note (v1.65+):** If page objects break under `useDefineForClassFields`, initialize locators inside the constructor body (see `ngpowers-playwright-e2e` *(when enabled by profile)*).

## 3. Trace & HAR Secret Hygiene Checklist

Playwright does **not** natively redact passwords, tokens, cookies, or `Authorization` headers inside `trace.zip`, DOM snapshots, or HAR files.

- Use `trace: 'retain-on-failure'` or `'on-first-retry'`; avoid `trace: 'on'` in CI.
- Use strictly synthetic accounts and ephemeral test tokens (zero production PII/PAN).
- Keep short CI artifact retention TTLs and avoid uploading traces from production targets.
- Scrub or omit `Authorization` / `Cookie` values before sharing logs, HAR archives, or failure summaries.

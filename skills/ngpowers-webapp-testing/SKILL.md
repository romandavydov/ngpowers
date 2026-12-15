---
name: ngpowers-webapp-testing
description: 'Local web application QA execution: multi-server lifecycle helper, Playwright/Go triage wrappers, parallelism, mobile checks, and release quality gates. Triggers: webapp testing, qa triage, with-server.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Web Application QA & Local Stack Execution (`ngpowers-webapp-testing`)

Execute end-to-end, integration, and UI verification suites against local application stacks with compact triage output and strict release quality gates.

## 1. Local Stack Lifecycle (`ngpowers with-server`)

Use `ngpowers with-server` (`skills/ngpowers-webapp-testing/scripts/with_server.py`) whenever tests need one or more local servers started, port-checked, and cleanly torn down afterwards:

```bash
# Single service
ngpowers with-server --server "npm run dev" --port 5173 -- ngpowers triage-qa playwright

# Multi-service stack (backend + frontend)
ngpowers with-server \
  --server "cd backend && python server.py" --port 3000 \
  --server "cd frontend && npm run dev" --port 5173 \
  -- ngpowers triage-qa playwright
```

- Run `ngpowers with-server --help` before first use; treat `scripts/` helpers as black boxes.
- Author Playwright specs in TypeScript using POM, ARIA/test-id locators, and Web-First assertions per `ngpowers-playwright-e2e` *(when enabled by profile)* (avoid brittle tag selectors or manual sleeps).

## 2. Compact Triage & Linter Wrappers

MUST run tests and linters through NGPowers triage wrappers instead of dumping raw logs:

- **Playwright E2E:** `ngpowers triage-qa playwright`
- **Go integration / unit tests:** `ngpowers triage-qa go-test`
- **Go / Frontend linters:** `ngpowers triage-go lint`, `ngpowers triage-frontend lint`

Wrappers return compact JSON (`{"status": "success"}` with exit code `0`, or the top 3 actionable failures).

## 3. Parallelism & Environment Isolation

1. **Rate limit bypass:** Disable local rate limits (`BYPASS_RATE_LIMIT=true` or `APP_ENV=local`) before automated runs to avoid `429 Too Many Requests`.
2. **Parallel Playwright workers:** Defaults to **4 workers** locally; override via `PLAYWRIGHT_WORKERS`:
   ```bash
   $env:PLAYWRIGHT_WORKERS=4
   ngpowers triage-qa playwright
   ```
   Isolate per-worker test entities (e.g., `user_w${workerIndex}_${uuid}@test.local`) to prevent DB/state collisions.

## 4. Quality, Mobile & Security Gates

- **Zero deleted/skipped tests:** MUST NOT delete, comment out, or skip (`t.Skip()`, `describe.skip`, `it.skip`) existing tests.
- **No silent lint suppressions:** MUST NOT add `nolint` or `eslint-disable` without technical justification and explicit user approval.
- **Mobile/PWA viewport (`<= 375px`):** Verify zero horizontal overflow and touch targets `>= 44px`.
- **AppSec & QA security invariants:** Follow [QA security invariants](../../templates/security/qa.md).

## 5. Guardrails & Failure Handling

- **Port readiness failure:** If `with-server` reports a port timeout or unsafe command syntax, stop, inspect server startup logs, and fix the command before running QA suites.
- **Release gate:** Produce a concise test results summary; MUST NOT merge into the target branch until user approval.

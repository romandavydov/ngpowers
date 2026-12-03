---
name: ngpowers-webapp-testing
description: 'Test local web applications with Python Playwright scripts, server lifecycle helpers, DOM reconnaissance, screenshots, and QA triage. Triggers: webapp testing, playwright python.'
license: Complete terms in LICENSE.txt
---

# Web Application Testing

Write Python Playwright scripts to verify local web applications.

**Helper script:**
- `scripts/with_server.py` — Manages one or multiple backend/frontend server lifecycles.

MUST run helper scripts with `--help` before invoking. MUST NOT read helper script source code into context unless strictly required; treat scripts as black boxes.

## Decision Tree

```
User task -> Static HTML file?
    |- Yes -> Read HTML directly to locate selectors
    |         |- Success -> Write Playwright script with discovered selectors
    |         +- Dynamic/Failed -> Follow dynamic app branch below
    |
    +- No (dynamic app) -> Server already running?
        |- No -> Run: ngpowers with-server --help
        |        Launch servers via helper + run Playwright script
        |
        +- Yes -> Reconnaissance-Then-Action:
            1. Navigate and wait for networkidle
            2. Capture screenshot or inspect rendered DOM
            3. Derive selectors from rendered state
            4. Execute actions using discovered selectors
```

## Using `with_server.py`

**Single server:**
```bash
ngpowers with-server --server "npm run dev" --port 5173 -- python your_automation.py
```

**Multiple servers (backend + frontend):**
```bash
ngpowers with-server \
  --server "cd backend && python server.py" --port 3000 \
  --server "cd frontend && npm run dev" --port 5173 \
  -- python your_automation.py
```

Keep automation scripts focused purely on test logic (the helper manages servers):
```python
from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)  # Always run Chromium headless
    page = browser.new_page()
    page.goto('http://localhost:5173')          # Server is already ready
    page.wait_for_load_state('networkidle')     # CRITICAL: wait for JS hydration
    # ... automation logic
    browser.close()
```

## Reconnaissance-Then-Action

1. **Inspect rendered DOM:**
   ```python
   page.screenshot(path='/tmp/inspect.png', full_page=True)
   content = page.content()
   page.locator('button').all()
   ```
2. **Identify selectors** from the rendered snapshot.
3. **Execute actions** using discovered selectors.

- MUST NOT inspect dynamic JS DOM before `networkidle`.
- MUST wait for `page.wait_for_load_state('networkidle')` prior to DOM queries.

## Best Practices

- Treat `scripts/` helpers as black boxes to conserve context.
- Use `sync_playwright()` for synchronous automation scripts.
- Always close the browser on exit.
- Prefer descriptive locators: `text=`, `role=`, semantic CSS classes, or IDs.

## Test Quality, Triage Wrappers, and Linters

To conserve tokens and avoid raw log dumps, MUST use triage wrappers:

- **Playwright E2E tests:** Run `ngpowers triage-qa playwright` instead of `npx playwright test`.
- **Go integration tests:** Run `ngpowers triage-qa go-test` instead of `go test`.

Wrappers suppress passing noise and emit compact JSON with the top 3 failures (or `{"status": "success"}` with exit code `0`).

### Local Acceleration & Parallelism

1. **Rate limit bypass:** MUST disable local rate limits (`BYPASS_RATE_LIMIT=true` or `APP_ENV=local`) before running automated tests to prevent `429 Too Many Requests`.
2. **Parallel Playwright workers:** Defaults to **4 workers** locally; override via `PLAYWRIGHT_WORKERS`:
   ```bash
   $env:PLAYWRIGHT_WORKERS=4
   ngpowers triage-qa playwright
   ```
   MUST isolate per-worker test data (e.g., `user_w${workerIndex}_${uuid}@test.local`) to avoid DB locks.

- **Linters:** MUST run and pass all project linters (`ngpowers triage-go lint` for Go `golangci-lint`, `ngpowers triage-frontend lint` for Next.js `npm run lint`).
- **No deleted/skipped tests:** MUST NOT delete, comment out, or skip (`t.Skip()`, `describe.skip`, `it.skip`) existing tests.
- **No silent lint suppressions:** MUST NOT add `nolint` / `eslint-disable` without technical justification and explicit user approval.
- **Mobile/PWA responsiveness:** Validate all UI changes at mobile width (`<= 375px`): zero horizontal scroll and touch targets `>= 44px`.
- **Test report gate:** Produce a test results report; MUST NOT merge into the main branch until user approval.

## Reference Files

- **`examples/`** — Common automation patterns:
  - `element_discovery.py` — Discover buttons, links, and inputs on a page.
  - `static_html_automation.py` — Automate static HTML pages.
  - `console_logging.py` — Capture browser console logs.
- **QA Security & AppSec Testing (2026 standard):** [`templates/security/qa.md`](../../templates/security/qa.md).

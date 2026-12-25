---
name: ngpowers-webapp-testing
description: 'Run local web app QA stacks: with-server lifecycle, triage-qa wrappers, worker isolation, and QA gates. Triggers: webapp testing, with-server, локальный стенд, e2e прогон.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Web Application QA & Local Stack Execution (`ngpowers-webapp-testing`)

Execute E2E, integration, and QA suites against local web stacks with compact triage output and fail-closed gates.

## Scope & Boundaries

- **Owns:** local server lifecycle (`ngpowers with-server`), config-aware `ngpowers triage-qa` runs, worker isolation, and QA gate reporting.
- Delegate POM/locators/fixtures/healing to `ngpowers-playwright-e2e` *(when enabled by profile)*.
- Delegate token/contrast/full layout audits to `ngpowers-ui-ux-brandbook-testing` *(when enabled by profile)*.
- Delegate Phase 4 closeout, spec sync, archiving, and merge to `ngpowers-verify`.

## Preconditions

- Check `.ngpowers/config.yml` (`verify.testing_tiers.ui_e2e` / `api_e2e`); MUST NOT run or invent disabled tiers.
- Verify Node.js 22+ (Playwright v1.65+), installed browsers, and free localhost ports before starting servers.

## 1. Local Stack Lifecycle (`ngpowers with-server` vs `webServer`)

- Prefer Playwright `webServer: [...]` / `testProject.webServer` (v1.66+) when `playwright.config.ts` manages servers.
- Use `ngpowers with-server` for ad-hoc single/multi-service stacks needing port checks, startup log tails, and process-tree teardown:

```text
ngpowers with-server --server "npm run dev" --port 5173 -- ngpowers triage-qa playwright

ngpowers with-server --server "cd backend && python server.py" --port 3000 --server "cd frontend && npm run dev" --port 5173 -- ngpowers triage-qa playwright
```

- Run `ngpowers with-server --help` first; call CLI subcommands, not internal package modules.

## 2. Compact Triage & Linter Wrappers

MUST run suites/linters via wrappers instead of dumping raw logs:

- **UI E2E:** `ngpowers triage-qa playwright [--tier pr|release] [--grep "<tags>"] [--workers N] [--path DIR]`
- **API E2E:** `ngpowers triage-qa api-e2e [--tier pr|release] [--path DIR]`
- **npm suite:** `ngpowers triage-qa npm [--path DIR]`
- **Frontend:** `ngpowers triage-frontend build|typecheck|lint|test`
- **Go backend *(when present)*:** `ngpowers triage-qa go-test`, `ngpowers triage-go build|lint|test [--with-coverage]`

Exit `0` returns compact `{"status": "success", ...}`. Exit `1` returns compact JSON with `failed_count` (when parsed) and top 3 errors (`top_failures` / `errors` / `top_errors`). Outputs `> 4096 B` (`context_budget.max_cli_output_bytes`) auto-compact into `.ngpowers/logs/`.

## 3. Parallelism, Isolation & Safe Overrides

- Set workers via `ngpowers triage-qa playwright --workers <n>` (or `workers` in `playwright.config.ts`); isolate entities per worker (`user_w${workerIndex}_${uuid}@test.local`).
- **Rate-limit overrides (`QA-SEC-07`):** Pass only as ephemeral env vars under an explicit `development`/`test` allowlist (never `APP_ENV != "prod"`). MUST NOT hardcode `BYPASS_RATE_LIMIT=true` in code, fixtures, YAML, or `.env`.

Read [references/playwright-cli-cheatsheet.md](references/playwright-cli-cheatsheet.md) only when choosing `webServer` vs `with-server`, debugging flakes/sharding, or using Playwright 1.62–1.66 CLI flags.

## 4. Quality, Mobile & Security Gates

- **Honesty & suppressions:** Run `ngpowers test-honesty`. MUST NOT delete, comment out, or add unjustified skips (`test.skip`, `test.fixme`, `describe.skip`, `it.skip`, `t.Skip` without defect ID + `// @allow-skip`) or unapproved `eslint-disable` / `nolint`.
- **Mobile smoke (`<= 375px`):** Zero horizontal overflow; targets `>= 24x24px` AA min (dense toolbars/tables/inline) and `>= 44x44px` standard for primary mobile controls. Full audit: `ngpowers-ui-ux-brandbook-testing` *(when enabled by profile)*.
- **AppSec & traces:** Follow [QA security invariants](../../templates/security/qa.md). Use `trace: 'retain-on-failure'` (or `'on-first-retry'`), synthetic data only, and never paste unredacted tokens/cookies/`Authorization` from logs, `trace.zip`, or HAR (Playwright does not redact them).

## 5. Failure Handling & Output Contract

- **Fail-Closed:** On `with-server` error (busy port, unsafe metacharacters, early exit, timeout) or `triage-qa` `status: "blocked"`/`"error"`, STOP, check the log tail, and report `BLOCKED`/`FAIL`. MUST NOT fake passes or bypass gates.
- **Output Contract:** Summary `<= 200` words, zero raw logs (tiers/commands, pass/fail counts, top 3 failures, `test-honesty`). In Phase 4, run `ngpowers qa-verdict --task <ID> [--mutation-json .ngpowers/cache/mutation-diff.json] --write --strict` (inspect `verdict` even without `--strict`); MUST NOT merge with failing/blocked QA gates (defer merge/archive to `ngpowers-verify`).

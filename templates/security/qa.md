# Security Invariants: QA / E2E / API Testing (Agent Rules 2026)

**Auto-Triage:** `ngpowers triage-qa playwright`, `ngpowers test-honesty`, `ngpowers triage-security owasp-scan`

| ID | Anti-Pattern / Sink (Flag in Diff) | Required Secure Pattern | Sev |
| :--- | :--- | :--- | :--- |
| `QA-SEC-01` | Checking permissions only via `expect(btn).toBeHidden()` in UI (`OWASP A01:2025`) | Direct negative API tests via `APIRequestContext` for BOLA (foreign ID), BFLA, and cross-tenant (`403`/`404`) | HIGH |
| `QA-SEC-02` | Submitting only happy-path form fields without Mass Assignment test (`CWE-915`) | Inject privileged fields (`role`, `isAdmin`, `balance`) in API tests and assert rejection or ignore | HIGH |
| `QA-SEC-03` | Sequential-only requests for coupons/balances/quotas (`CWE-362`) | Barrier concurrent requests (`Promise.all`) + `Idempotency-Key` verification against double-spend | HIGH |
| `QA-SEC-04` | Verifying logout only by UI redirect without token revocation test (`A07:2025`) | Assert via API that revoked JWT/refresh token returns `401` after logout and password change | HIGH |
| `QA-SEC-05` | Shallow upload/export tests without magic-byte or formula checks (`CWE-1236`) | Test polyglot/SVG/Zip Slip uploads and CSV Formula Injection (`=`, `+`, `-`, `@` neutralized on export) | MED |
| `QA-SEC-06` | Using production DB dumps with real PII/PAN in QA/staging (`A04:2025`) | Use strictly synthetic per-worker fixtures (`user_w${idx}_${uuid}`) or irreversible masking | CRIT |
| `QA-SEC-07` | Hardcoded `BYPASS_RATE_LIMIT=true` or `/api/test/*` exposed to prod (`A02`) | Guard test handlers with dev/test build flags and assert `/api/test/*` returns `404` in staging smoke | HIGH |
| `QA-SEC-08` | `trace: 'on'` and unredacted `Authorization`/`Cookie` in CI artifacts (`CWE-200`) | `trace: 'retain-on-failure'`, scrub secret headers/cookies from HAR, enforce short CI artifact TTL | HIGH |
| `QA-SEC-09` | Mocking auth/business APIs (`route.fulfill({ status: 200 })`) or `.skip()` (`A10:2025`) | Allow `page.route`/`context.route` ONLY with `// @fault-injection` (`4xx`/`5xx` or `abort`) to verify `fail-closed` UI | CRIT |
| `QA-SEC-10` | Ignoring `500 Internal Server Error` or stack traces in negative/fuzz tests (`A10:2025`) | Assert via Schemathesis/negative tests that invalid input returns `400`/`422`, never `500` with stack trace | MED |
| `QA-SEC-11` | Missing AI Security Evals for LLM/RAG/MCP features (`OWASP ASI01/ASI06`) | Automated tests for Indirect Prompt Injection, RAG `tenant_id` isolation, and MCP file/network bounds | HIGH |
| `QA-SEC-12` | Skipping session cookie flags and security headers in E2E smoke (`A02:2025`) | Assert `HttpOnly`, `Secure`, `SameSite`, `CSP`, `HSTS`, and `X-Content-Type-Options: nosniff` over HTTPS | MED |

## PR / Verify Gate
- **BLOCKED if** `ngpowers test-honesty` detects mocked business/auth APIs without `@fault-injection`, silent `.skip()`, or empty `catch {}`.
- **BLOCKED if** new protected API endpoints lack negative authorization tests (`401`/`403`) via `APIRequestContext`.
- **BLOCKED if** fixtures/configs include real PII/PAN or unconditional `BYPASS_RATE_LIMIT=true`.

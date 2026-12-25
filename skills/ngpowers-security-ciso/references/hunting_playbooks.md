# 4-Hunter Semantic Auditing Playbooks

---

## Hunter A: AuthN / AuthZ / BOLA (IDOR) / BFLA / Multi-Tenant Isolation

1. **Build the Access Matrix** for every entrypoint in `attack_surface.json`:
   `Endpoint / Action | Required Auth | Expected Role/Scope | Resource Owner / Tenant Key | Exact Enforcement File:Line`
2. **BOLA / IDOR Check (Most Missed by SAST):**
   - Trace every object ID (`id`, `order_id`, `file_id`, `account_id`, `uuid`) from route/body/query down to repository SQL/ORM calls.
   - Verify the query filters by authenticated subject (`WHERE id = $1 AND tenant_id = $2` / `owner_id = $2`) OR verifies ownership in the UseCase **before** returning or mutating data.
   - Flag **numeric/UUID lookup without ownership check**, **bulk/batch endpoints** that check only the first item, and **indirect references** (download/export/webhook endpoints).
3. **BFLA & Mass Assignment:**
   - Verify admin/staff actions enforce role/permission in the business layer (not just hidden UI buttons or URL prefixes).
   - Check DTO binding for unguarded fields (`is_admin`, `role`, `plan`, `balance`, `status`, `tenant_id`).
4. **JWT / OAuth 2.1 / Session Checks:**
   - Reject `alg: none` and RS256->HS256 confusion (`WithValidMethods` / explicit allowlist).
   - Validate `iss`, `aud`, `exp`, `nbf`; verify token revocation/rotation on password/role change; check `HttpOnly`, `Secure`, `SameSite` on cookies.
   - Enforce OAuth 2.1 / RFC 9700 BCP: mandatory PKCE, exact `redirect_uri` matching, no Implicit/ROPC grants, and no bearer tokens in URL query strings.

---

## Hunter B: Multi-Step Source-to-Sink Taint & Injection

Trace untrusted data across **all intermediate variables, DTOs, helpers, and storage** (including Second-Order Injection):

1. **SQL / NoSQL / LDAP Injection:**
   - Parameterized queries everywhere? Check dynamic `ORDER BY`, `GROUP BY`, `IN (...)`, table/column names (must use strict allowlist map).
   - Check MongoDB/NoSQL `$where` / operator injection (`req.body` passed raw into filter objects).
   - Check LDAP filters (`ldap.EscapeFilter` + `SizeLimit` / `TimeLimit`).
2. **SSRF (`CWE-918`):**
   - Any outbound HTTP/webhook/image-fetch/PDF-render call accepting a user-influenced URL, host, or path segment?
   - String checks like `!strings.Contains(url, "127.0.0.1")` are **BYPASSABLE** (DNS rebinding, IPv6 `[::ffff:127.0.0.1]`, octal/decimal IP, `302` redirect to the cloud IMDS link-local endpoint (`RFC 3927`)).
   - Require IP validation **post-DNS resolution** (`net.Dialer.Control` / custom transport) + redirect validation + scheme allowlist (`https`/`http`).
3. **Command Injection & Path Traversal (`CWE-78`, `CWE-22`):**
   - No `shell=True` / `sh -c`; pass argument arrays and `--` before user values (argument injection).
   - Verify resolved `realpath` stays inside sandbox root (`os.OpenRoot` in Go 1.24+, `ensure_within_root` in Python, `path.resolve` + prefix check in Node); check symlink and zip-slip attacks.
4. **XSS, SSTI & Deserialization:**
   - Check `dangerouslySetInnerHTML`, `innerHTML`, `v-html`, `href="javascript:..."`, open redirects (`router.push(next)`), server-side template rendering, `pickle`/`yaml.load`/`gob`.

---

## Hunter C: Business Logic, FSM, Concurrency & Fail-Closed (`A10:2025`)

1. **Race Conditions / TOCTOU (`CWE-362`):**
   - Look for **Read-Check-Act** outside atomic locks/transactions: balance withdrawals, coupon/promo redemption, quota enforcement, one-time token consumption, invite limits.
   - Ask: *"What happens if an attacker sends 20 identical requests in parallel at the exact same millisecond?"*
   - Require DB transactions with `SELECT ... FOR UPDATE`, unique constraints, atomic `UPDATE ... WHERE balance >= $1`, or idempotency keys.
2. **FSM & Workflow Bypass:**
   - Can a user jump directly from `draft` to `completed` / `paid` by calling a later endpoint out of order?
   - Check negative/zero quantities, float rounding in money calculations (must use integer minor units or decimal), and replay of webhooks (verify HMAC signature + timestamp + nonce).
3. **Fail-Closed & Resource Exhaustion (`OWASP A10:2025`):**
   - Check `catch` / `except` / `if err != nil` in auth, payment, rate-limit, and permission paths: on error or DB/Redis outage, does it **deny** (`fail-closed`) or silently allow (`fail-open`)?
   - Verify body size caps (`MaxBytesReader`), HTTP/DB timeouts (`context.WithTimeout`), pagination caps, and bounded caches/rate-limiters.

---

## Hunter D: Differential Regressions, Supply Chain, IaC, Crypto & AI/MCP

1. **Differential Review (`removed_security_controls`):**
   - Inspect every deleted security/auth/validation/timeout line in `git diff`. Confirm the protection was moved to an equivalent or stronger layer, not silently dropped.
2. **Supply Chain & IaC:**
   - Check lockfiles, `Dockerfile` (no `:latest`, non-root `USER`, no secrets in `ARG`/`ENV`), K8s (`runAsNonRoot`, `allowPrivilegeEscalation: false`, `readOnlyRootFilesystem`), GitHub Actions (no `pull_request_target` + untrusted checkout, no `${{ github.event.*.body }}` inside `run:`, pinned action SHAs).
   - Verify scanner/action version safety: `trivy-action >= v0.35.0` pinned by commit SHA, avoid compromised `trivy` `v0.69.4`–`v0.69.6` (`CVE-2026-33634`), and require `gitleaks >= 8.30.1` (`CVE-2026-63728`).
3. **Crypto & Secrets:**
   - Argon2id for passwords (or bcrypt with <=72-byte cap), AES-256-GCM / ChaCha20-Poly1305, CSPRNG (`crypto/rand`, `secrets`, `crypto.randomBytes`), constant-time secret comparison, TLS 1.2+/1.3 (`RFC 10024` `X25519MLKEM768` ready), zero hardcoded NHI keys.
4. **AI / LLM / MCP / Skill Security:**
   - See `asvs_and_agentic_security.md` (prompt boundaries, tool least privilege, MCP tool poisoning, AWI).

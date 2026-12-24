# Security Invariants: Caching / Hot-Data KV (Agent Rules 2026)

**Auto-Triage:** `ngpowers triage-security owasp-scan`, `ngpowers code-review`

| ID | Anti-Pattern / Sink (Flag in Diff) | Required Secure Pattern | Sev |
| :--- | :--- | :--- | :--- |
| `CACHE-SEC-01` | Shared cache key missing `tenant_id` / `user_id` scope (`OWASP A01:2025`) | Prefix keys with tenant/user scope (`<svc>:<tenant>:<domain>:<id>:v1`) to stop cross-tenant leaks | CRIT |
| `CACHE-SEC-02` | `fail-open` on cache/KV outage in auth, revocation, RBAC, or rate-limit paths (`OWASP A10:2025`) | Enforce `fail-closed` on security/quota checks; reserve `fail-open` for non-critical read caches | CRIT |
| `CACHE-SEC-03` | Unauthenticated Redis/Valkey/NATS KV, default `@all` ACL, or plaintext transport (`CWE-306/319`) | Enable TLS, named least-privilege ACL users, and scoped `$KV.<bucket>.>` subjects | CRIT |
| `CACHE-SEC-04` | Hardcoded Redis/NATS passwords or connection URLs with inline secrets (`CWE-798`) | Load DSNs and credentials strictly via `*_env` / secret mounts | CRIT |
| `CACHE-SEC-05` | Unsafe deserialization (`pickle`, `gob`, dynamic class loading) of cached data (`CWE-502`) | Use strict typed JSON/Protobuf deserialization with schema and payload-size checks | CRIT |
| `CACHE-SEC-06` | Bare `SET NX` lock without owner token, TTL, Lua unlock, or fencing token (`CWE-362`) | Use unique token + TTL + atomic Lua compare-and-delete + fencing token on authoritative writes | CRIT |
| `CACHE-SEC-07` | Blocking `KEYS *`, `FLUSHALL`/`FLUSHDB`, or unbounded `SMEMBERS`/`HGETALL` in prod (`CWE-400`) | Use `SCAN`/`HSCAN` with bounded `COUNT`, pagination, and size caps | HIGH |
| `CACHE-SEC-08` | Cache entries missing TTL or jitter (OOM / synchronized expiry storm) (`CWE-400`) | Set explicit TTL with randomized jitter (`+/-10-20%`) on every cache write | HIGH |
| `CACHE-SEC-09` | Mixing evictable cache (`allkeys-lru`) and sessions/locks/quotas on one pool (`A10:2025`) | Isolate critical state on a dedicated `noeviction` instance/tier | HIGH |
| `CACHE-SEC-10` | Plaintext passwords, raw bearer tokens, or unencrypted PII in shared cache/KV (`CWE-312`) | Store hashes/opaque refs only, encrypt sensitive values, or keep PII out of shared caches | HIGH |
| `CACHE-SEC-11` | Hot-key miss stampede (no `singleflight`) or unbounded in-process L1 map (`CWE-400`) | Coalesce concurrent misses and cap L1 LRU caches by entry count and byte size | HIGH |
| `CACHE-SEC-12` | Blind NATS KV `Put()` overwriting concurrent state without CAS (`CWE-362`) | Use `Create()` or `Update(key, val, lastRevision)` optimistic CAS on concurrent keys | HIGH |
| `CACHE-SEC-13` | Missing dial/read/write timeouts or unbounded Redis/NATS client pools (`CWE-400`) | Configure explicit timeouts, max pool size, and close pools strictly last on shutdown | MED |
| `CACHE-SEC-14` | Unbounded NATS KV `History`/`MaxBytes` or BigKeys (> 100 KB) (`CWE-400`) | Cap `History` (`1-5`), `MaxValueSize`, `MaxBytes`, and offload large blobs to object storage | MED |

## PR / Verify Gate
- **BLOCKED if** `ngpowers owasp-scan` or review finds hardcoded cache credentials, unauthenticated/plaintext Redis/KV, or unsafe deserializers.
- **BLOCKED if** auth/RBAC/rate-limit paths `fail-open` on outage or shared keys omit tenant scoping.
- **BLOCKED if** production code uses `KEYS *`/`FLUSHALL`, bare `SET NX` locks for money, or missing TTLs.

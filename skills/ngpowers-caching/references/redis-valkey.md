# Redis & Valkey Reference (7.4 - 8.x)

Load this reference ONLY when targeting Redis or Valkey for hot-data caching, rate limiting, sessions, or short-lived coordination.

## 1. Key Design, TTL & Stampede Protection

- **Namespaced versioned keys:** Format keys consistently as `<service>:<tenant_id>:<domain>:<entity_id>:v1` (matching `templates/security/caching.md`; omit `tenant_id` only for explicitly global public data). Bumping `:v1` -> `:v2` enables safe payload migrations without global flushes.
- **Mandatory TTL + jitter:** Every cache entry MUST set an explicit expiration (`EX` / `PX`) with randomized jitter (e.g., `+/-10-20%`) to prevent synchronized expiration waves.
- **Cache stampede defense:** Protect hot keys against thundering-herd DB spikes using request coalescing (`singleflight`), soft-TTL background refresh, or probabilistic early expiration.
- **Negative caching:** Cache "not found" results only with a short bounded TTL (e.g., `15-60s`) to shield databases from repeated miss storms while limiting staleness.

## 2. Production Command Bans & Key Hygiene

- **Forbidden commands:** MUST NOT run `KEYS *`, `FLUSHALL`, or `FLUSHDB` in production code or operational scripts (single-threaded blocking stalls all clients). Use `SCAN` / `HSCAN` with bounded `COUNT` when iteration is genuinely required.
- **Avoid unbounded collections:** Do not run `SMEMBERS`, `HGETALL`, or `LRANGE 0 -1` on unbounded sets/hashes/lists. Cap collection sizes or paginate with `SSCAN` / `HSCAN` / `ZRANGE`.
- **BigKeys & HotKeys:** Keep values compact (typically < 100 KB; offload large blobs to object storage and cache metadata/URLs). Batch round-trips with pipelines / `MGET` while capping batch sizes.

## 3. Eviction Policies & Tier Isolation

- **Pure caches:** Configure `maxmemory-policy allkeys-lru` (or `allkeys-lfu`).
- **Critical state:** Sessions, rate-limit counters, queues, idempotency keys, and distributed locks MUST run on a separate instance/tier configured with `noeviction`. Never mix evictable caches and authoritative state on the same `maxmemory` pool.

## 4. Atomicity, Distributed Locks & Degradation

- **Atomic read-modify-write:** Use **Lua scripts** / Redis Functions (preferred) or `WATCH`/`MULTI` instead of non-atomic `GET` -> compute -> `SET` sequences.
- **Safe distributed locks:** MUST include a unique random owner token, bounded TTL, and an atomic Lua compare-and-delete on release. Do NOT rely on bare `SET NX EX` alone for financial invariants or split-brain-sensitive writes - enforce **fencing tokens** (monotonic sequence checked by the authoritative DB/storage).
- **Failure policy:**
  - Non-critical read caches may **fail-open** to DB (guarded by DB rate/concurrency limits).
  - Auth checks, token revocation, RBAC, rate limits, and idempotency guards MUST **fail-closed** on Redis/Valkey outage.

## 5. Security, Timeouts & Pooling

- Enforce TLS and named ACL users (least-privilege command/key prefix rules; disable default `@all` user in production).
- Configure bounded connection pools and explicit `dial`, `read`, and `write` timeouts. Never store unencrypted raw passwords, bearer tokens, or sensitive PII in shared caches.

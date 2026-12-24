---
name: ngpowers-caching
description: 'Hot-data caching and KV standard for Redis/Valkey, NATS KV, TTL jitter, cache stampede, and distributed locks. Triggers: redis, valkey, nats kv, cache, кэш.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Hot-Data Caching & KV (`ngpowers-caching`)

Engineering standard for hot-data caching, ephemeral state, distributed coordination, and KV buckets across **Redis / Valkey** and **NATS JetStream KV**.

## Preconditions (Read-Before-Assume)

Before implementing cache/KV access, **MUST** inspect:
1. Target engine **and major version** (`Redis`, `Valkey`, `NATS KV`, or in-process L1), eviction policy (`allkeys-lru`/`lfu` vs `noeviction`), and client library.
2. Workload class: non-critical read cache vs critical state (auth, token revocation, rate limits, sessions, distributed locks, feature flags).

## Engine Routing (Progressive Disclosure)

Read **ONLY** the reference file matching the target engine before writing engine-specific code or configs:

| Target Engine | Reference Guide | Load When |
|---|---|---|
| **Redis / Valkey** (`7.4-8.x`) | [references/redis-valkey.md](references/redis-valkey.md) | TTL jitter, `singleflight`, Lua scripts, fencing tokens, `SCAN`, eviction isolation |
| **NATS JetStream KV** | [references/nats-kv.md](references/nats-kv.md) | Config/flags, `Watch()`, `Create`/`Update` CAS, `History`/`MaxBytes`, `Delete` vs `Purge` |

## 1. Universal Hot-Data & Caching Rules

- **Versioned namespaced keys:** Always prefix keys with service, tenant (when multi-tenant), domain, and schema version (`<service>:<tenant_id>:<domain>:<id>:v1` or dot-separated for NATS KV). Never share unscoped keys across tenants.
- **Mandatory TTL + jitter:** Set explicit expiration with randomized jitter (e.g., `+/-10-20%`) on every cache entry to prevent synchronized expiry spikes.
- **Stampede protection:** Coalesce concurrent misses for hot keys (`singleflight` / lock-with-fallback / probabilistic early refresh) and cap any in-process L1 LRU cache by entry count and byte size.
- **Safe invalidation & CAS:** Prefer short TTLs + versioned keys or event-driven invalidation over brittle multi-key manual deletes. For concurrent shared mutations, use atomic operations (Lua scripts or NATS KV `Create`/`Update(revision)` CAS).
- **Explicit degradation policy:**
  - Non-critical read caches may **fail-open** to DB (protected by DB timeouts/rate limits).
  - Auth, session revocation, RBAC, rate limiting, and idempotency guards MUST **fail-closed**.

## 2. Security & Execution Guardrails

- **Security card:** MUST follow [Caching & KV security invariants](../../templates/security/caching.md).
- **TLS & least privilege:** Require TLS and scoped ACL users/credentials (loaded via `*_env`, never hardcoded). Disable default wildcard users in production.
- **Sensitive data hygiene:** Never store plaintext passwords, raw bearer tokens, or unencrypted PII in shared caches/KV. Use safe serialization (JSON/Protobuf; never unsafe `pickle`/arbitrary deserializers).
- **Timeouts & pooling:** Set explicit dial/read/write timeouts and bounded connection pools; close pools strictly after HTTP/worker shutdown.

## 3. Verification, Boundaries & Failure Handling (Fail-Closed)

- **Scope Boundaries:**
  - For event streams, Kafka, and JetStream pub/sub queues, delegate to `ngpowers-messaging` *(when enabled by profile)*.
  - For persistent relational/analytical schemas and queries, follow `ngpowers-sql` *(when enabled by profile)*.
  - For backend microservice timeout/retry/shutdown audits, run `ngpowers-architecture-resilience-audit` *(when enabled by profile)*.
- **Failure Handling (Fail-Closed):**
  - If cache engine choice (`Redis/Valkey` vs `NATS KV` vs L1) or degradation policy (`fail-open` vs `fail-closed`) is ambiguous on a security-sensitive path, **STOP** and ask before writing code.
  - Never claim latency/hit-rate improvements without benchmarks or metrics.
- **Output Contract:** State (1) target engine and tier (`cache` vs `noeviction` state), (2) key schema, TTL/jitter, and size limits, (3) invalidation/stampede/degradation strategy, and (4) verification output or exact blocker.

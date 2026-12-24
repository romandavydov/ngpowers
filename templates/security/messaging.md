# Security Invariants: Messaging / Event-Driven (Agent Rules 2026)

**Auto-Triage:** `ngpowers triage-security owasp-scan`, `ngpowers code-review`

| ID | Anti-Pattern / Sink (Flag in Diff) | Required Secure Pattern | Sev |
| :--- | :--- | :--- | :--- |
| `MSG-SEC-01` | Dual-write DB + broker publish without Outbox/CDC (`CWE-362`) | Write domain state + outbox row in one DB transaction; publish asynchronously via relay/CDC | CRIT |
| `MSG-SEC-02` | Non-idempotent consumer or offset commit / `Ack()` before side-effect (`CWE-841`) | Commit/ack strictly after durable write; dedup by unique `event_id` (`processed_events`) | CRIT |
| `MSG-SEC-03` | Unencrypted broker transport or disabled TLS/SASL/mTLS/NKey auth (`CWE-319/295`) | Enforce verified TLS + SCRAM/mTLS/NKeys/JWT; forbid plaintext credentials or skip-verify | CRIT |
| `MSG-SEC-04` | Wildcard broker ACLs (`*` / `>`) granting cross-tenant publish/subscribe (`OWASP A01:2025`) | Scope ACLs per service and exact topic/subject prefix (least privilege) | CRIT |
| `MSG-SEC-05` | Unsafe deserialization (`pickle`, Java, `eval`) or unvalidated event payload (`CWE-502`) | Use Protobuf/Avro/typed JSON with strict schema validation and size caps | CRIT |
| `MSG-SEC-06` | Hardcoded broker passwords, SASL secrets, or `.creds`/NKeys in repo (`CWE-798`) | Load secrets strictly via `*_env` or secret mounts; rotate exposed credentials | CRIT |
| `MSG-SEC-07` | Infinite retry loop on poison-pill message without DLQ (`CWE-400`) | Bounded retries with exponential backoff + jitter; route exhausted/bad payloads to DLQ | HIGH |
| `MSG-SEC-08` | Core NATS (`at-most-once`) used for billing, orders, or audit events (`A10:2025`) | Use durable JetStream streams or Kafka with `acks=all` for authoritative state transitions | HIGH |
| `MSG-SEC-09` | Consumer trusting `tenant_id` / actor claims blindly from untrusted subject/payload (`OWASP A01:2025`) | Verify producer auth/subject binding and enforce tenant isolation on writes | HIGH |
| `MSG-SEC-10` | Secrets, raw tokens, or unmasked PII in event headers, DLQ dumps, or logs (`CWE-532`) | Redact sensitive fields before emitting headers/logs; minimize payload PII | HIGH |
| `MSG-SEC-11` | Missing Kafka `acks=all`/`enable.idempotence` or unbounded JetStream `MaxAckPending` (`A10:2025`) | Explicitly bound in-flight acks (`MaxAckPending`, `max.poll.records`) and delivery durability | HIGH |
| `MSG-SEC-12` | Ungraceful shutdown dropping in-flight messages (`nc.Close()` instead of drain) (`A10:2025`) | Call `nc.Drain()` / pause-commit-flush Kafka clients strictly before closing DB pools | HIGH |
| `MSG-SEC-13` | Breaking unversioned event schema edits without compatibility checks (`A08:2025`) | Version subjects/topics (`v1`/`v2`) and enforce `BACKWARD`/`FULL` Schema Registry checks | MED |
| `MSG-SEC-14` | Unbounded topic/stream retention (`MaxBytes`/`MaxAge` unset) (`CWE-400`) | Configure explicit retention caps, `replicas >= 3`, and disk/lag alerting | MED |

## PR / Verify Gate
- **BLOCKED if** `ngpowers owasp-scan` or review finds hardcoded broker creds, plaintext/unverified TLS, or unsafe deserializers.
- **BLOCKED if** consumer auto-commits/acks before durable side-effect or lacks idempotency + DLQ for poison pills.
- **BLOCKED if** DB + broker dual-writes lack Transactional Outbox or shutdown drops in-flight messages.

---
name: ngpowers-pslc-triage
description: 'Day 2 multi-source ops triage and RCA: Golden Signals/RED/USE, log compression, deploy correlation. Triggers: ops triage, rca, триаж инцидента, разбор логов.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Day 2 Multi-Source Operational Triage & RCA (`ngpowers-pslc-triage`)

Structured SRE diagnostic protocol for isolating signal from noisy telemetry, correlating failures against recent releases and dependencies, and assembling evidence-backed hypotheses before any mutation.

## 1. Multi-Source Context Compression (< 40 Lines)

Always compress raw telemetry before pulling it into reasoning context:
```bash
ngpowers ops-triage --service <service_id> --log-file <path> --json
```
Or pull directly via configured read-only local connectors (`.ngpowers/config.yml -> pslc.context_connectors.local_commands`, auto-populated by `ngpowers pslc onboard --apply`):
```bash
ngpowers ops-triage --service <service_id> --connector <name> --json
ngpowers ops-triage --service <service_id> --connector all --json
```
*(Safe shell-free allowlist supports `kubectl logs|get|describe|events|top` [secrets blocked], `helm status|list|history`, `docker compose logs|ps|events`, `docker logs|ps|inspect|events|stats`, `docker service|stack|node`, `systemctl status|show|is-active|list-units`, `journalctl`, `git`, and project-confined `tail|cat|grep|rg`.)*

What the compressor automatically produces:
- **Structured JSON & Stacktrace Folding:** parses OTel/Zap/Zerolog/Structlog JSON and collapses multi-line Go/Python/C#/JS stacktraces into normalized `top_signatures`.
- **Time-Window Release Correlation:** matches `first_seen` against recent `change_passports` and calculates `minutes_since_deploy`.
- **Safety Context:** surfaces `protected_processes` and `downstream_blast_radius`.
- **Actionable Retrieval:** ranks matching `recommended_runbooks` and `related_knowledge` from Knowledge Mesh.
- **Live Observability Signals:** automatically fuses all enabled external connectors from `.ngpowers/config.yml -> observability` (`sources=["external"]`, `since="2h"`): Prometheus, Grafana, Loki, OpenSearch/Elasticsearch/Kibana/PVS, Sentry, ClickHouse, Alertmanager, Datadog, PostHog, Zabbix, Tempo/Jaeger, Tracker, `http_json`, and `custom_pipe`.
- **External MCP Hints:** exposes configured `logs_mcp`, `metrics_mcp`, `traces_mcp`, `cmdb_mcp`, `itsm_mcp` connectors when present.

## 2. Structured Diagnostic Methodology (Anti-Tunnel-Vision)

Evaluate symptoms systematically using **Golden Signals**, **RED**, and **USE** before locking onto a root cause:

1. **Four Golden Signals:** Latency, Traffic, Errors, Saturation.
2. **RED (Request-driven microservices):**
   - **Rate:** sudden traffic spike, retry storm, or bot flood?
   - **Errors:** 4xx (client/contract mismatch) vs 5xx (internal crash/upstream timeout)?
   - **Duration:** tail latency (`p99`) shift pointing to lock contention, GC pause, or slow dependency?
3. **USE (Infrastructure, DB, queues, containers):**
   - **Utilization / Saturation / Errors:** CPU throttling, OOMKill, connection pool exhaustion, disk full, deadlocks.
4. **Change Correlation Check:**
   - If `minutes_since_deploy` is small (`< 60 min`), prioritize rollback/diff inspection first.
   - Check upstream dependencies via `ngpowers service graph --service <service_id>` to distinguish local bugs from cascading upstream failures.

## 3. Hypothesis Tree Discipline

Maintain 2–3 competing hypotheses ranked by evidence (never jump straight from one log line to a restart):
- **H1 (Change Regression):** linked to `suspected_release` diff/migration.
- **H2 (Dependency / Resource Saturation):** DB locks, cache timeout, downstream stall.
- **H3 (Traffic / Data Anomaly):** poison pill message, burst load, expired cert/secret.

Record concrete disconfirming checks for each hypothesis using read-only (`R0`/`R1`) diagnostics (`base-db-lock-diagnostics`, `base-container-diagnostics`).

## 4. Guardrails & Disclaimer Rule

- **Never** plan mutations against any process listed in `protected_processes`.
- **Always** preserve `ai_generated_disclaimer: true` and instruct the human operator to cross-verify raw telemetry before executing `R2+` production actions.

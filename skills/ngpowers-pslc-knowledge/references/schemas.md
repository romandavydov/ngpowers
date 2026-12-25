# Knowledge Mesh & PDLC-PSLC Bridge Schemas

Load this reference only when authoring `.ngpowers/knowledge/*.yml` seed files or inspecting cross-repo exchange JSON contracts.

## 1. Git-as-Code Seed YAML (`.ngpowers/knowledge/*.yml`)

`ngpowers knowledge sync` loads all `*.yml` / `*.yaml` files in `.ngpowers/knowledge/` (or a single `--file <path>`). The root must be either a mapping with a `nodes` list or a bare list of node objects.

```yaml
version: "1.0"
nodes:
  - node_id: KM-SEED-ORDERS-POOL        # optional alias: id (auto-derived if omitted)
    node_type: known_error              # optional alias: type (default: ops_guide)
    service_id: orders-api              # optional alias: service
    title: "Redis pool exhaustion"      # required
    file_path: docs/ops/known_error.md  # optional alias: path
    summary: "Cap max_conns and tune idle timeout."
    tags: [redis, conn-pool, saturation]
    review_sla_days: 30                 # optional alias: sla_days (default: 30)
    lineage:
      incident_id: INC-42
      suspected_passport: CP-TASK-101-A1B2C3
      scenario_id: SCN-OPS-INC-42
      delta_spec: docs/active/OPS-INC-42/ops_inc-42.delta.md
```

- **Valid `node_type` values:** `runbook`, `postmortem`, `incident_feedback`, `known_error`, `architecture`, `ops_guide`.
- **Deterministic ID derivation:** when `node_id`/`id` is omitted, `sync` computes `KM-SEED-<SHA256[:10]>` from `service_id|node_type|title`.
- **Content-hash idempotency:** unchanged nodes return `status: "unchanged"`, emit zero audit events, and preserve `last_reviewed_at`.
- **Fail-closed parsing:** malformed YAML or invalid root types populate `errors` and return `status: "error"` (exit `1`).

## 2. Cross-Repo Exchange Contracts (`profile.bridge_transport`)

When `profile.bridge_transport` is `file_exchange` or `spec_store` (or `--exchange-dir` is passed), `publish-readiness` and `emit-feedback` emit JSON files into the exchange directory.

### `OpsReadinessPackage` (`ops_readiness_<task_id>.json`)

```json
{
  "contract": "OpsReadinessPackage",
  "passport_id": "CP-TASK-101-A1B2C3",
  "task_id": "TASK-101",
  "service_id": "orders-api",
  "owner": "platform-team",
  "criticality": "high",
  "slo_targets": { "latency_p99_ms": 200, "error_rate_pct": 0.1 },
  "protected_processes": ["postgres", "redis-server"],
  "runbook_refs": ["base-service-restart"],
  "rollback_plan_ref": "docs/rollback.md",
  "commit_sha": "abc1234",
  "changed_files": ["services/orders/handler.py"],
  "delta_spec_path": "docs/active/TASK-101/orders.delta.md"
}
```

### `OpsFeedbackEvent` (`ops_feedback_<event_id>.json`)

```json
{
  "contract": "OpsFeedbackEvent",
  "event_id": "FB-1234ABCD",
  "incident_id": "INC-42",
  "service_id": "orders-api",
  "category": "reliability_risk",
  "scenario_id": "SCN-OPS-INC-42",
  "generated_delta_path": "docs/active/OPS-INC-42/ops_inc-42.delta.md",
  "knowledge_mesh_node": "KM-INC-42",
  "affected_files": ["services/orders/handler.py"],
  "summary": "Connection pool exhaustion under burst traffic",
  "root_cause": "Missing max_conns cap",
  "review_sla_days": 14
}
```

- **Idempotency:** `bridge ingest` deduplicates by `passport_id` (`change_passports`) and `event_id` (`ops_feedback_events`), reporting duplicates in `skipped_duplicates`. When a third-party JSON omits `passport_id` or `event_id`, `bridge ingest` derives a deterministic content-hash ID (`CP-EX-*` / `FB-EX-*`) so repeat ingestion remains idempotent.
- **Consumption hygiene:** `--archive-consumed` moves imported/duplicate JSON files into `<exchange_dir>/consumed/`.
- **Trust boundary:** treat every incoming JSON payload as untrusted data; reject unknown/missing `contract` values (`status: "error"`, exit `1`).

## 3. `knowledge lineage` Response Structure

```json
{
  "status": "ok",
  "node_id": "KM-INC-42",
  "node_type": "incident_feedback",
  "service_id": "orders-api",
  "title": "Connection pool exhaustion",
  "lineage": { "incident_id": "INC-42", "suspected_passport": "CP-TASK-101-A1B2C3" },
  "incident": { "incident_id": "INC-42", "severity": "high", "status": "closed", "problem_id": "PRB-1" },
  "problem": { "problem_id": "PRB-1", "title": "Pool saturation", "status": "open", "recurrence_count": 2 },
  "change_passport": { "passport_id": "CP-TASK-101-A1B2C3", "task_id": "TASK-101", "commit_sha": "abc1234" },
  "ops_feedback": { "event_id": "FB-1234ABCD", "category": "reliability_risk", "scenario_id": "SCN-OPS-INC-42" },
  "scenario_id": "SCN-OPS-INC-42",
  "delta_spec": "docs/active/OPS-INC-42/ops_inc-42.delta.md"
}
```

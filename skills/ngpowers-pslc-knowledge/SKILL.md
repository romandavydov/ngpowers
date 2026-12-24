---
name: ngpowers-pslc-knowledge
description: 'Operational Knowledge Mesh and PDLC-PSLC bridge: curate runbooks/postmortems, review SLAs, and readiness contracts. Triggers: knowledge mesh, pslc bridge, база знаний.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Knowledge Mesh & Bidirectional PDLC-PSLC Bridge (`ngpowers-pslc-knowledge`)

Operational knowledge curation protocol ensuring agents and engineers always retrieve verified, fresh instructions and maintain traceable lineage between production incidents and development specifications.

## 1. Curating the Knowledge Mesh (`ngpowers knowledge`)

Every operational artifact (`runbook`, `postmortem`, `incident_feedback`, `known_error`, `architecture`, `ops_guide`) is indexed in `.ngpowers/state.db -> knowledge_mesh_nodes` with tags, lineage, and a mandatory `review_sla_days`.

- **Register or update an operational guide / known error:**
  ```bash
  ngpowers knowledge add --type known_error --service <svc> --title "<title>" \
    --path docs/ops/known_error.md --summary "<root cause & workaround>" \
    --tags timeout redis pool --sla-days 30 --json
  ```
- **Seed and sync Git-as-Code knowledge files (`.ngpowers/knowledge/*.yml`):**
  ```bash
  ngpowers pslc seed-knowledge --apply --json   # generate starter .ngpowers/knowledge/seed.yml
  ngpowers knowledge sync --json                # idempotently sync YAML seeds into state.db
  ```
- **Query relevant operational instructions during triage or change review (supports Unicode / Cyrillic & Latin):**
  ```bash
  ngpowers knowledge query --service <svc> --query "<error signature or symptom>" --json
  ```
- **Audit staleness against review SLAs:**
  ```bash
  ngpowers knowledge stale --service <svc> --json
  ```
- **Confirm freshness after review:**
  ```bash
  ngpowers knowledge review --id <KM-ID> --reviewer <engineer> --notes "Verified against v2.4 deploy" --json
  ```
- **Inspect end-to-end lineage (`Incident -> Problem -> ChangePassport -> Delta SDD`):**
  ```bash
  ngpowers knowledge lineage --id <KM-ID> --json
  ```

## 2. Bidirectional PDLC <-> PSLC Bridge (`ngpowers bridge`)

1. **Forward Contract (`PDLC -> PSLC` on release/archival):**
   Publishes `OpsReadinessPackage` and `ChangePassport` (commit SHA, changed files, protected processes, rollback ref, SLOs):
   ```bash
   ngpowers bridge publish-readiness --task <TASK-ID> --service <svc> \
     --files <changed_files...> --protected postgres redis-server --rollback <ref> --json
   ```
2. **Backward Contract (`PSLC -> PDLC` after incident/hotfix):**
   Converts production lessons into `[ADDED] SCN-OPS-*` BDD regression drafts, hotspot file weights, and Knowledge Mesh nodes:
   ```bash
   ngpowers bridge emit-feedback --incident <INC-ID> --service <svc> \
     --category reliability_risk --summary "<failure mode>" --files <affected_files...> --json
   ```
3. **Pre-Task Ops Warnings (PDLC entry check):**
   ```bash
   ngpowers bridge warnings --service <svc> --json
   ```
4. **Cross-Repo Transport Sync (`file_exchange` / `spec_store`):**
   ```bash
   ngpowers bridge ingest --json
   ```

## 3. Guardrails, Failure Handling & Scope Boundaries

- **Freshness & Indexing:** Keep `knowledge_freshness_pct >= 90%` (`ngpowers metrics export --format json`). `MUST NOT` leave a resolved postmortem or newly promoted dynamic runbook unindexed in Knowledge Mesh.
- **Sunset Hygiene:** Archive all service knowledge nodes automatically during Day N `ngpowers service decommission`.
- **Fail-Closed Handling:** If `ngpowers knowledge query` or `ngpowers bridge warnings` returns empty, or any CLI command exits non-zero, stop and report the exact gap or error rather than fabricating lineage, runbook steps, or readiness status.
- **Scope Boundaries:**
  - Active incident command, mitigation, or postmortem creation -> delegate to `ngpowers-pslc-incident` (when enabled).
  - Live multi-source telemetry RCA (Golden Signals / RED / USE) -> delegate to `ngpowers-pslc-triage` (when enabled).
  - Executing YAML operational runbooks with ACP gates -> delegate to `ngpowers-pslc-runbooks` (when enabled).

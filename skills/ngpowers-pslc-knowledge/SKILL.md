---
name: ngpowers-pslc-knowledge
description: 'Queryable Operational Knowledge Mesh and PDLC-PSLC bridge: curate runbooks/postmortems with lineage, enforce review SLAs, and sync readiness contracts.'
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
  *(Or MCP tool `ngpowers_ops(action="knowledge_query")`.)*
- **Audit staleness against review SLAs:**
  ```bash
  ngpowers knowledge stale --service <svc> --json
  ```
  *(Or MCP tool `ngpowers_ops(action="knowledge_stale")`.)*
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
   *(Or MCP tool `ngpowers_ops(action="publish_readiness")`.)*
2. **Backward Contract (`PSLC -> PDLC` after incident/hotfix):**
   Converts production lessons into `[ADDED] SCN-OPS-*` BDD regression drafts, hotspot file weights, and Knowledge Mesh nodes:
   ```bash
   ngpowers bridge emit-feedback --incident <INC-ID> --service <svc> \
     --category reliability_risk --summary "<failure mode>" --files <affected_files...> --json
   ```
   *(Or MCP tool `ngpowers_ops(action="emit_feedback")`.)*
3. **Pre-Task Ops Warnings (PDLC entry check):**
   ```bash
   ngpowers bridge warnings --service <svc> --json
   ```
   *(Or MCP tool `ngpowers_ops(action="bridge_warnings")`.)*
4. **Cross-Repo Transport Sync (`file_exchange` / `spec_store`):**
   ```bash
   ngpowers bridge ingest --json
   ```

## 3. Knowledge Hygiene Rules
- Keep `knowledge_freshness_pct >= 90%` (`ngpowers metrics export --format json`).
- Never leave a resolved postmortem or newly promoted dynamic runbook unindexed in Knowledge Mesh.
- Archive all service knowledge nodes automatically during Day N `ngpowers service decommission`.

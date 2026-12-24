---
name: ngpowers-design
description: '[Phase 1] Design technical architecture, data models, FSM, and prd.md with Ground Truth file links. Triggers: design, architecture, "спроектируй", "архитектура".'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Phase 1: Technical Architecture & PRD Design

Designs technical architecture, data models, FSM, and API contracts in `prd.md` (language follows `profile.language` — English by default).

## Phase 1 Pipeline

1. **Phase 0 Prerequisite Check (and `epic_slice` / `lite` Shortcut):**
   - If the task already has `track=epic_slice` (or `docs/epics/*/tasks/<feature_id>*.md` exists) or `track=lite` (`XS`/`S` scope), **SKIP `prd.md`** — `source_spec` or `task.md` is the SSOT.
   - Retrieve `artifact_dir` from `state.db`:
     ```bash
     ngpowers state get-artifact-dir --task <feature_id>
     ```
   - Verify `<project_root>/<artifact_dir>/purpose.md` exists and is complete.
   - If missing, run [ngpowers-purpose](../ngpowers-purpose/SKILL.md) first.

2. **Advance Phase to 1 in `state.db`:**
   ```bash
   ngpowers state update-phase --task <feature_id> --phase 1
   ```

3. **CISO Security & Resilience Integration (Shift-Left):**
   - Build the threat model (Trust Boundaries + STRIDE) per [ngpowers-security-ciso](../ngpowers-security-ciso/SKILL.md).
   - **Mandatory Negative Security Scenarios (`[SCN-SEC-*]`):** For every `CRITICAL`/`HIGH` STRIDE threat (IDOR/BOLA, auth bypass, SSRF, race condition, injection), define an explicit verifiable negative BDD scenario `[SCN-SEC-*]` in `prd.md` so Coder and QA implement automated proof tests.
   - Design resilience controls (Circuit Breaker, Retries, Rate Limiting) per `ngpowers-architecture-resilience-audit` (when enabled by profile).

4. **Generate `prd.md` (Zero Spec Drift — in `profile.language`, English by default):**
   - Use [templates/prd.md](../../templates/prd.md).
   - **MUST NOT** duplicate raw source code, DDL, or Protobuf definitions inside `prd.md`.
   - MUST include **Ground Truth Markdown links** using `file:///<abs-path-to-file>` pointing to real codebase files.
   - In `Delta Specs` (`[ADDED]`, `[MODIFIED]`, `[REMOVED]`), follow **strictly one file path per bullet line** (so `ngpowers validate-delta` and PR reviews stay unambiguous).
   - Include a valid **Mermaid C4 Container Diagram**:
     ```mermaid
     graph TD
         Client[Web Client / Mobile] -->|REST / HTTP| API[API Gateway]
         API -->|gRPC| Svc[Catalog Service]
         Svc -->|SQL| DB[(PostgreSQL)]
         Svc -->|Events| Queue[Message Broker / Events]
     ```
   - Specify API schemas, DB tables/indexes, FSM, Threat Model, and QA invariants. For machine-readable OpenAPI/Protobuf schemas and breaking-change gates, delegate to `ngpowers-api-specs-builder` *(when enabled)*.
   - Save to `<project_root>/<artifact_dir>/prd.md`.

5. **Quality Gate:**
   - Follow [ngpowers-doc-craft](../ngpowers-doc-craft/SKILL.md) (no AI slop or unmeasured claims; check via `ngpowers check-doc-slop --file <artifact_dir>/prd.md`).
   - Validate PRD structure and all Ground Truth links:
     ```bash
     ngpowers validate-prd --file <artifact_dir>/prd.md
     ```
   - Resolve all errors and broken links before closing Phase 1.

---

## Scope Boundaries *(profile-scoped)*

- Owns Phase 1 technical architecture, resilience, threat model, and delivery-track `prd.md` (`subscope: delivery`).
- For discovery-only or analyst-led PRD drafting when `ngpowers-design` is not active (or initial requirements synthesis), defer to `ngpowers-prd-generator` *(when enabled by profile)*.
- For reverse-documenting existing code, Git diffs, or tracker tickets into `prd.md`, delegate to `ngpowers-artifact-reverse-generator` *(when enabled by profile)*.
- Keep `graph`, `flowchart`, or `C4Context` as the primary Mermaid diagram required by `ngpowers validate-prd`; `sequenceDiagram` is secondary only.

---

## Resources

- Template: [templates/prd.md](../../templates/prd.md)
- Treat `service_spec.md` and the actual codebase as the sole Ground Truth.

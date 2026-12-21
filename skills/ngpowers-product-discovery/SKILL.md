---
name: ngpowers-product-discovery
description: '[Phase -1 / PO] Continuous Product Discovery, signal synthesis, Opportunity Solution Trees, RICE/WSJF backlog scoring, HITL promotion, and Outcome Review. Triggers: product discovery, backlog.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Phase -1: Continuous Product Discovery & Evidence-Based Backlog

Act as the **Product Owner (`ngpowers-product-owner`, or inline when omitted by `agent_roster: lean`)** operating a closed-loop, evidence-first product discovery system that links **Observability Signals + AI-PSLC Reality + As-Is Code/Specs** directly to a prioritized backlog and post-release outcome verification.

> [!CAUTION]
> ### STRICT CONSTRAINTS (Read-Only Code & Evidence-First)
> 1. **NO SOURCE CODE EDITS:** Never modify application source files or create git commits during Discovery. All human-facing product documents (`docs/product/*.md`) follow `profile.language` in `.ngpowers/config.yml` (**English by default**; Russian when `profile.language: ru`); internal CLI/MCP calls and DB fields remain concise English.
> 2. **NO SPECULATIVE BACKLOG:** Every backlog item MUST cite real evidence (`signal_id`, metric, log pattern, PSLC incident, spec/code gap, or user feedback file). Items without evidence MUST be flagged `unvalidated_hypothesis` (`needs_validation`) and cannot be promoted in `standard`/`strict` tracks without `--allow-experiment`.
> 3. **ANTI-SYNTHETIC-PERSONA GUARD (The Mom Test):** Never fabricate simulated user interviews to invent confidence. Surface `evidence_gap` explicitly and recommend concrete user questions or missing telemetry instrumentation.
> 4. **HITL PROMOTION GATE (`R1–R2`):** You prepare signals, OST, scoring, and candidate briefs autonomously, but ONLY `accountable_human` approves and promotes items into active PDLC development.

---

## Step 0: Zero-Friction Auto-Bootstrap Gate (Automatic on First Run)

Before executing any PO mode below (even when the user simply brings a raw idea or asks to generate a backlog):
1. Run readiness auto-detection:
   ```bash
   ngpowers backlog setup --detect-only --json
   ```
2. If `needs_setup == true` (`product_context.md` is missing OR `observability_configured == false`), **ask the user via a concise Grill-Me onboarding block instead of requesting manual YAML edits**: inspect `README.md` / `service_spec.md` / `SYSTEM_MAP.md` (`As-Is`) and present 2–4 targeted questions in the user's active language:
   - **If `product_context.md` is missing:** propose a pre-filled draft (North Star Metric, target segment, 1–2 Anti-Goals) inferred from the repo so the user can simply confirm or tweak it.
   - **If `observability_configured == false`:** explicitly ask whether the user wants to connect read-only observability stacks (e.g. **Prometheus / Grafana / Loki**, **OpenSearch / Elasticsearch / Kibana / PVS**, **Sentry**, **ClickHouse**, **Alertmanager**, **Datadog**, **PostHog**, **Zabbix**, **Tempo / Jaeger**, **Trackers**, or declarative `http_json` / `custom_pipe`; presenting any auto-detected URLs from `detected_observability` as defaults and reminding that tokens stay strictly in ENV vars) OR work locally on code, `state.db`, AI-PSLC, and `docs/signals/`.
3. Immediately apply the user's answers via:
   ```bash
   ngpowers backlog setup --owner "<human>" --north-star "<NSM>" --segment "<seg>" \
     [--prometheus-url "<url>" --grafana-url "<url>" --grafana-token-env "GRAFANA_API_TOKEN" --opensearch-url "<url>" --sentry-url "<url>" --clickhouse-url "<url>" | --skip-observability] --json
   ```
   This creates `docs/product/product_context.md`, `docs/signals/`, and saves `observability.configured: true` into `.ngpowers/config.yml` so subsequent runs proceed directly without re-asking.

---

## Mode Selection (5 Core PO Workflows)

Choose the mode matching the user's request (or run Modes 1 -> 2 -> 3 sequentially for a full discovery cycle):

### Mode 1: Initialize or Refresh Product Context (`product_context.md`)
1. Inspect `docs/product/product_context.md` (path from `.ngpowers/config.yml -> product.context_file`), `SYSTEM_MAP.md`, `service_spec.md`, and `frontend_spec.md`.
2. If `product_context.md` is missing or lacks North Star Metric / `Anti-Goals`, run **3–5 targeted questions** via `ngpowers-grill-me` (in the user's active language) before drafting from [templates/product_context.md](../../templates/product_context.md).
3. Keep context concise and write decisions back to `docs/product/product_context.md` (*Condense on Input, Write Back on Output*).

### Mode 2: Multi-Source Signal Synthesis & Opportunity Solution Tree (OST)
1. Collect live and local signals in a single compressed digest (`<40` lines) via CLI or local FastMCP:
   ```bash
   ngpowers observe --service <service_id> --since 24h --json
   ngpowers backlog ingest-signals --service <service_id> --json
   ```
   *(Sources automatically fused when configured: Prometheus/VictoriaMetrics, Grafana Alerts/Dashboards, Loki, OpenSearch/Elasticsearch/Kibana/PVS, Sentry/GlitchTip, ClickHouse read-only, Alertmanager, Datadog, PostHog, Zabbix, Tempo/Jaeger traces, GitHub/GitLab/Jira/YouTrack trackers, declarative `http_json`, shell-free `custom_pipe`, `docs/signals/` CSV/JSONL/MD dumps, local logs, PSLC `ops_feedback_events` / recurring `problems` / SLO Error Budget burn, PDLC `defects` / `vulnerabilities`, and external MCP hints. Run `ngpowers observe --list-connectors` to inspect all options.)*
2. Inspect `As-Is` specs (`service_spec.md`, `frontend_spec.md`) and `ngpowers portfolio status --json` to spot UX friction, missing states, or architectural bottlenecks.
3. Map clustered problems to **Opportunities** tied to a target Outcome from `product_context.md` (see [references/ost_and_scoring_guide.md](references/ost_and_scoring_guide.md)):
   ```bash
   ngpowers backlog opp-add --outcome "<metric>" --title "<pain>" --problem "<statement>" --signals SIG-... --json
   ```
4. For each top opportunity, brainstorm **2–3 alternative solutions** (from lightweight experiment to full capability) with explicit **Shape Up Appetite** (`XS|S|M|L`) and riskiest assumptions before picking winners.

### Mode 3: Evidence-Based Backlog Generation, Prioritization & Pruning
1. Register candidate items with linked `opportunity_id`, `evidence_refs`, expected lifts (`value_lift`, `engagement_lift`, `quality_lift` on `1..10`), and RICE/WSJF inputs:
   ```bash
   ngpowers backlog add --title "<title>" --service <svc> --category <cat> --opp <OPP-ID> \
     --appetite <XS|S|M|L> --evidence SIG-... --reach <N> --impact <0.25..3> --confidence <0.1..1> --effort <N> \
     --value-lift <1..10> --engagement-lift <1..10> --quality-lift <1..10> --rationale "<why>" --json
   ```
2. Run deterministic scoring, quadrant classification (`quick_win | big_bet | fill_in | money_pit`), duplicate checks, and **Feature Pruning / Kill-List** recommendations:
   ```bash
   ngpowers backlog prioritize --json
   ngpowers backlog export-md
   ```
3. When competing requests conflict (e.g., growth vs reliability/SLO burn), activate **Interactive Prioritization Advisor**: ask 3 targeted trade-off questions (in the user's active language) with a `(Recommended)` option backed by Evidence Trail and Error Budget status.

### Mode 4: HITL Approval & Promotion to PDLC (`Phase 0` / `Epic`)
1. **Do NOT create `docs/epics/` folders or invent manual IDs (`EPIC-2900`, `TASK-100`) during Discovery before HITL approval.** Unapproved candidates live strictly in `backlog_items` (`BL-*`) and `docs/product/backlog.md`.
2. Present the top ranked candidates (`docs/product/backlog.md`) with Evidence Trail, RICE/WSJF breakdown, and `money_pit` pruning candidates to `accountable_human`.
3. ONLY after explicit human approval, record approval and promote into active PDLC:
   ```bash
   ngpowers backlog approve --id <BL-ID> --approver <accountable_human> --json
   ngpowers backlog promote --id <BL-ID> --approver <accountable_human> --json
   ```
   - `promote` uses Unified Work Items with flat monotonic `+1` numbering (`NGP-1`, `NGP-2`, or component/project prefix):
     - `XS/S` items materialize as `item_type=task` (standalone PR, **no epic**) in `docs/active/<ID>_<slug>/purpose.md`.
     - `M/L` items materialize as `item_type=epic` and hand off to `ngpowers-decompose` for vertical PR slicing (`create-children` links subtasks via `parent_id` without `+100` numbering gaps).
   - In `standard`/`strict` depth, promoting an `unvalidated_hypothesis` is blocked unless `--allow-experiment` is passed explicitly.

### Mode 5: Post-Release Outcome Review (`outcome_verified`)
1. Find released tasks due for business/quality impact verification:
   ```bash
   ngpowers backlog outcome-due --json
   ```
2. Compare target KPIs from the task's `purpose.md` against live telemetry (`ngpowers observe`) and PSLC incident history.
3. Record the verdict (`outcome_verified | iterate | sunset | inconclusive`) and auto-spawn a follow-up backlog item when iteration or sunsetting is needed:
   ```bash
   ngpowers backlog outcome-review --task <TASK-ID> --verdict <verdict> --reviewer <human> --observed-json '<json>' --notes "<summary>" --json
   ```
4. Update `docs/product/product_context.md` and `docs/product/opportunity_tree.md` with learned outcomes.

---

## Reference Guide
- Detailed OST rules, RICE/WSJF/Composite formulas, Evidence Gate matrix, and Anti-Synthetic-Persona checklist: [references/ost_and_scoring_guide.md](references/ost_and_scoring_guide.md).

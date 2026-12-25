[English](07-ai-product-owner-continuous-discovery.md) | [Русский](07-ai-product-owner-continuous-discovery.ru.md)

# Case 7 (AI Product Owner / Phase -1): Continuous Discovery, Evidence-Based Backlog & Outcome Review

**Team context:** A product team (`checkout-svc`) that wants to prioritize its backlog **from live system evidence** rather than guesswork: **14 external/universal read-only connectors** (**Prometheus / Grafana / Loki**, **OpenSearch / Elasticsearch / Kibana / PVS**, **Sentry / GlitchTip**, **ClickHouse**, **Alertmanager**, **Datadog**, **PostHog**, **Zabbix**, **Tempo / Jaeger**, **GitHub / GitLab / Jira / YouTrack**, declarative `http_json`, shell-free `custom_pipe`), local feedback exports (`docs/signals/`), **AI-PSLC** operational signals (`ops_feedback_events`, chronic problems, SLO Error Budget), and `As-Is` specs (`service_spec.md`).

**Selected preset:** `pdlc-discovery` (`15` default skills / `20` with `include_admin_skills: true`) for PO/analysts, or `e2e-standard` (`31` / `36`) / `e2e-strict` (`32` / `37`) for the closed `Product Discovery <-> PDLC <-> AI-PSLC` loop (MCP 2.0 `off` by default / `resources` `5` URIs / `bridge` `1` tool; `+2` skills and `+1` inbox URI with `--events on`).

---

## Step 1. Zero Manual Setup Onboarding

Manual YAML editing is unnecessary — PO and `observability` onboarding runs automatically across three entry points:
1. **First PO prompt** (*"I have an idea..."* or *"Prioritize the backlog"*): `ngpowers-product-discovery` runs `ngpowers backlog setup --detect-only --json`, scans the repo for observability hints (Prometheus, Grafana, Loki, OpenSearch/Kibana, Sentry, ClickHouse, Alertmanager, Datadog, PostHog, Zabbix, Tempo/Jaeger), asks 2–4 `grill-me` questions, drafts `docs/product/product_context.md`, and wires connectors if confirmed.
2. **Interactive wizard:** `ngpowers init` / `ngpowers reconfigure` (**Step 7**).
3. **Bootstrap skill:** `/ngpowers-bootstrap` (**Step 2.7**).

Settings can also be applied directly via CLI or edited in `.ngpowers/config.yml` (API tokens always read from ENV):

```bash
# Auto-detect readiness and observability stack hints
ngpowers backlog setup --detect-only --json

# Apply configuration (creates docs/product/product_context.md, docs/signals/, and updates config.yml)
ngpowers backlog setup --owner alice-po --north-star "Checkout Conversion >= 62%" \
  --prometheus-url http://prometheus.internal:9090 \
  --grafana-url http://grafana.internal:3000 --grafana-token-env GRAFANA_API_TOKEN \
  --opensearch-url http://opensearch.internal:9200 \
  --sentry-url https://sentry.io --clickhouse-url http://clickhouse.internal:8123 --json
```

*(Pass `--skip-observability` if no external telemetry exists — PO runs locally against source files, `state.db`, AI-PSLC, and `docs/signals/*.csv|jsonl|md|log`.)*

---

## Step 2. Multi-Source Signal Ingestion (`Phase -1`)

```bash
# List all 14 external/universal and 3 local connectors
ngpowers observe --list-connectors

# Read-only <40-line signal digest without writing to DB
ngpowers observe --service checkout-svc --since 24h --json

# Persist normalized signals in state.db -> product_signals (deduplicated by raw_hash)
ngpowers backlog ingest-signals --service checkout-svc --json
```

This merges:
1. Live **Prometheus / Grafana / Loki / OpenSearch (incl. Kibana/PVS) / Sentry / ClickHouse / Alertmanager / Datadog / PostHog / Zabbix / Tempo / Jaeger / Trackers / `http_json` / `custom_pipe`** signals (graceful degradation if unreachable, ENV-only auth, CA/mTLS/proxy aware);
2. Local feedback/analytics dumps under `docs/signals/`;
3. **AI-PSLC** incidents, chronic problems, and SLO burn (`pslc_bridge`);
4. Open QA defects, CISO findings, and `As-Is` living specs (`service_spec.md`).

---

## Step 3. Opportunity Solution Tree (OST) & Evidence Backlog

[`ngpowers-product-owner`](../../agents/ngpowers-product-owner.md) ([`ngpowers-product-discovery`](../../skills/ngpowers-product-discovery/SKILL.md)) anchors signals to target outcomes in `docs/product/product_context.md` before proposing solutions:

```bash
# 1. Record a validated Opportunity linked to concrete evidence signals
ngpowers backlog opp-add \
  --outcome "Checkout Conversion Rate +8%" \
  --title "Eliminate confirmation timeouts and address friction" \
  --service checkout-svc \
  --signals SIG-A1B2C3D4E5 SIG-F6E5D4C3B2 --json

# 2. Add an evidence-backed candidate inheriting Opportunity signals + Shape Up Appetite
ngpowers backlog add \
  --title "Address autocomplete and idempotent payment retry" \
  --service checkout-svc --category value --opp OPP-XXXXXX --appetite S \
  --reach 500 --impact 2.0 --confidence 0.85 --effort 1.0 \
  --value-lift 9 --engagement-lift 8 --quality-lift 8 \
  --target-kpi "Conversion >= 62%, p99 < 250ms" \
  --rationale "Fixes 42% address drop-off and INC-77" --json

# 3. Deterministic scoring (RICE + WSJF + Composite), quadrants, duplicates, and Money Pits
ngpowers backlog prioritize --service checkout-svc --json
ngpowers backlog export-md
```

This generates `docs/product/backlog.md` and `docs/product/opportunity_tree.md`, while signal-less ideas receive `unvalidated_hypothesis` (`status: needs_validation`, capped at `confidence <= 0.5`).

---

## Step 4. HITL Approval & Promotion into Active PDLC (`Phase 0`)

In `standard` and `strict` modes, **Evidence Gate (`POL-PROD-001`)** blocks promoting `unvalidated_hypothesis` items without explicit `--allow-experiment` (advisory warning in `lite`):

```bash
# 1. Explicit HITL approval by accountable human (recorded in SHA-256 audit.jsonl)
ngpowers backlog approve --id BL-XXXXXX --approver alice-po --json

# 2. Promote into active PDLC task: creates TASK-<N>, branch, and valid docs/active/<TASK-ID>_.../purpose.md
ngpowers backlog promote --id BL-XXXXXX --json
```

* `Appetite: XS/S` automatically assigns `track=lite` (ready for `/ngpowers-run` -> `ngpowers-purpose` / `task.md` without heavy `prd.md`).
* `Appetite: M/L` enters full SDD and triggers vertical slicing via `/ngpowers-decompose`.

---

## Step 5. Post-Release Outcome Review (`outcome_verified`)

After `outcome_review_after_days` (default 14 days) post-release, the PO agent verifies actual business and reliability impact:

```bash
# List released tasks awaiting business outcome verification
ngpowers backlog outcome-due --json

# Record verdict (outcome_verified | iterate | sunset | inconclusive)
# With verdict=iterate or sunset, --create-followup queues the next backlog iteration automatically
ngpowers backlog outcome-review \
  --task TASK-201 --verdict iterate --reviewer alice-po \
  --observed-json '{"conversion_pct": 58.2, "p99_ms": 195}' \
  --notes "Latency within target, but mobile keyboard overlaps address suggestions" \
  --create-followup --json
```

`open_signals_count`, `evidence_backed_backlog_pct`, `outcome_review_coverage_pct`, `configured_connectors_count`, and `outcome_verified_pct` flow directly into `ngpowers metrics export` and `ngpowers portfolio status`.

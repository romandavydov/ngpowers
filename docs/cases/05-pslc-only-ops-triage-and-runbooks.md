[English](05-pslc-only-ops-triage-and-runbooks.md) | [Русский](05-pslc-only-ops-triage-and-runbooks.ru.md)

# Case 5 (AI-PSLC Only): Full Service Operations Lifecycle Day 0 – Day N

**Team context:** An SRE / On-Call Operations team (`checkout-svc`) responsible for operational readiness, safe deployments, incidents, chronic problems, Knowledge Mesh, and service decommissioning. Feature delivery teams can keep their own workflow with zero PDLC skills installed.

**Selected preset:** AI-PSLC only: `pslc-advisory` (`R1`, `10` skills) -> `pslc-supervised` (`R2`, `11` skills) -> `pslc-autonomous` (`R4`, `11` skills); MCP 2.0 `off` (`0` tools, CLI-First default), or optional `resources` (`5` read-only URIs) / `bridge` (`1` dynamic `ngpowers_cli` bridge).

---

## Step 1. Install Operations-Only Profile (`--preset pslc-*`)

```bash
cd checkout-ops-repo

# Start with supervised mode (0 PDLC skills, CLI-First default mcp_mode=off)
ngpowers install --dir . --preset pslc-supervised --env cursor --non-interactive
```

`.ngpowers/config.yml -> pslc.orr_enforcement` configures ORR gate strictness (`strict_only | always | advisory | off`, also prompted in `ngpowers init`).

---

## Step 2. Day 0 — Service Passport, Blast Radius Graph & ORR Gate

```bash
# Sync Git-as-Code service passport (templates/service_passport.yml)
ngpowers service sync --file service_passport.yml --json

# Deterministic Operational Readiness Review (7 criteria)
ngpowers service orr --service checkout-svc --strict --json

# Inspect transitive dependency graph and Blast Radius
ngpowers service graph --service checkout-svc --json

# Check remaining SLO Error Budget
ngpowers service slo-status --service checkout-svc --json
```

---

## Step 3. Day 1 — Pre-Deploy Change Risk Assessment & Post-Deploy Verify

```bash
# 6-factor pre-deploy change risk assessment (tier, blast radius, hotspots, migrations/IaC, error budget, rollback/ORR)
ngpowers change assess --service checkout-svc --base main --env prod --rollback docs/rollback.md --json

# Post-deploy health, SLO threshold, and fresh log verification
ngpowers change verify-deploy --service checkout-svc --deployment-id DEP-1234 \
  --verify-cmd "curl -sf http://localhost:8080/healthz" --observed-error-rate 0.04 --observed-p99-ms 190 --json
```

---

## Step 4. Day 2 — Incident FSM, Multi-Source Triage, HITL Runbooks & Problem Management

```bash
# 1. Open incident and run multi-source triage (JSON logs, stack traces, deploy correlation, Runbook/KM matching, and all enabled external observability connectors via `sources=["external"]`, `since="2h"`)
ngpowers incident open --service checkout-svc --severity sev2 --env prod --title "502 burst on Redis timeout" --commander alice --json
ngpowers incident triage --id INC-100 --log-file ./logs/incident_502.log --files services/checkout/retry.py --json

# 2. Simulate and execute Runbook with single-use TTL HITL approval token
ngpowers runbook list --service checkout-svc --json
ngpowers runbook exec --id base-release-rollback --service checkout-svc --env prod --dry-run --json
ngpowers runbook exec --id base-release-rollback --service checkout-svc --env prod --json   # returns WAITING_HITL + HITL-...
ngpowers acp approve --token HITL-XXXX --approver sre-lead --rollback-plan "kubectl rollout undo deploy/checkout" --json
ngpowers incident mitigate --id INC-100 --runbook base-release-rollback --env prod --hitl-token HITL-XXXX --json

# 3. Blameless Postmortem, close with SCN-OPS-* feedback, and cluster chronic problems
ngpowers incident postmortem --id INC-100 --root-cause "Missing Redis retry budget" --approve --approver sre-lead --json
ngpowers incident close --id INC-100 --category reliability_risk --json
ngpowers problem detect --service checkout-svc --json
```

**Emergency Kill-Switch & ACP status:**
```bash
ngpowers acp status --json
ngpowers acp revoke --scope all --reason "Latency anomaly on checkout-svc" --json
ngpowers acp restore --scope all --json
```

---

## Step 5. Day 2/N — Living Knowledge Mesh, No-AI Drills, PSLC Metrics & Sunset

```bash
# Query runbooks/guides, flag stale SLA knowledge, and review cards
ngpowers knowledge query --service checkout-svc --query "redis timeout" --json
ngpowers knowledge stale --service checkout-svc --json
ngpowers knowledge review --id KM-INC-100 --reviewer alice --json

# Skill-atrophy prevention (No-AI Drills) and PSLC + DORA metrics export
ngpowers drill record --type no_ai_drill --engineer alice --service checkout-svc --scenario DRILL-REDIS-FAILOVER --outcome passed --json
ngpowers drill status --json
ngpowers drill list --service checkout-svc --limit 10 --json
ngpowers metrics export --format html --output .ngpowers/reports/pslc_dora.html

# Day N: safe service sunset (blocked if active consumers or open incidents exist)
ngpowers service deprecate --service checkout-svc --sunset-plan docs/sunset.md --json
ngpowers service decommission --service checkout-svc --json
```

Skill guide: `ngpowers-pslc-drills` — No-AI GameDays, steady-state/abort contracts, and manual task quotas.

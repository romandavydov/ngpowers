[English](06-full-e2e-pdlc-pslc-bridge.md) | [Русский](06-full-e2e-pdlc-pslc-bridge.ru.md)

# Case 6 (Full E2E `e2e-strict`): `PDLC <-> AI-PSLC` Bridge, Policy Engine & Portfolio Radar

**Team context:** A multi-service engineering organization (`checkout-svc`, `payments-svc`) with strict compliance (`strict` governance), a shared `Spec Store`, frequent deployments, and a goal to turn production incidents directly into regression specs and tests.

**Selected preset:** `e2e-strict` (`32` default skills / `37` with `include_admin_skills: true`; MCP 2.0 `off` by default / `resources` with `5` URIs / `bridge` with `1` `ngpowers_cli` tool; `--events on` adds `2` event skills and `ngpowers://events/inbox`; `--scope global` keeps target repos clean).

---

## Step 1. Global Install of `e2e-strict`

```bash
ngpowers install --dir . --preset e2e-strict --scope global --env cursor vscode --non-interactive
```

Skills mount inside `$NGPOWERS_HOME/skills`, while `.ngpowers/config.yml`, `profile.yml`, `state.db`, and `audit.jsonl` remain isolated inside the repository. When `--mcp-mode resources|bridge` is enabled, `.vscode/mcp.json` writes both `"mcpServers"` and `"servers"`.

---

## Step 2. Declarative YAML Flow Engine & Governance Policy Engine

```bash
# 1. Start the full-sdd flow graph (Run Console logs stored in .ngpowers/runs/)
ngpowers flow start --flow full-sdd --task TASK-200 --json

# 2. PREVENT: inspect active policies at the design stage on the strict track
ngpowers policy prevent --stage design --component checkout-svc --track strict --json

# 3. DETECT (unbiased Guardian Check):
#    blocks (POL-GOV-001 / POL-QUAL-001 / POL-SEC-001 / POL-OPS-001) if accountable_human,
#    rollback_plan_ref, or open QA defects/vulnerabilities remain unresolved
ngpowers policy guardian --task TASK-200 --json
```

Approved temporary risk exceptions require a strict `YYYY-MM-DD` expiration date (strings like `"never"` are rejected) and append to the tamper-evident hash chain:

```bash
ngpowers policy resolve --policy POL-QUAL-001 --task TASK-200 --fork risk_acceptance --owner delivery-lead --justification "Non-blocking UI cosmetic fix scheduled for next sprint" --expires 2027-01-31 --json

# Cryptographically verify the entire SHA-256 chain in .ngpowers/audit.jsonl
ngpowers policy verify-audit --json
```

---

## Step 3. Forward Bridge Contract (`PDLC -> AI-PSLC`) at Release

At release time, PDLC publishes an `OpsReadinessPackage` + `ChangePassport` containing changed files, `protected_processes`, and the rollback plan:

```bash
ngpowers bridge publish-readiness --task TASK-200 --service checkout-svc --protected postgres redis-server --rollback "kubectl rollout undo deploy/checkout" --json
```

If a failure occurs post-deploy, `ops-triage` and `runbook_engine` immediately know the recent change context and which processes must never be restarted automatically.

---

## Step 4. Reverse Bridge Contract (`AI-PSLC -> PDLC`) After an Incident

Production hits a Redis timeout retry storm (`INC-77`). Operations emits structured feedback:

```bash
ngpowers bridge emit-feedback --incident INC-77 --service checkout-svc --category reliability_risk --summary "Checkout retry storm on Redis timeout" --files services/checkout/retry.py --json
```

**Automated result without manual ticket copy-paste:**
1. Creates `docs/active/OPS-INC-77/ops_inc-77.delta.md` with a ready `### [ADDED] [SCN-OPS-INC-77]` (`Given / When / Then`) section passing `ngpowers validate-spec --strict`.
2. Upserts a node in `knowledge_mesh_nodes` with a review SLA (`knowledge_node_upserted` deduplicates by content hash, while pragmatic PSLC hooks surface open gaps without noise).
3. When an engineer starts the next task on `checkout-svc`, bridge warnings highlight the open incident scenario up front:
   ```bash
   ngpowers bridge warnings --service checkout-svc --json
   ```

---

## Step 5. Ontology, DORA/OTel Metrics & Portfolio Radar

```bash
# 1. Domain service ontology and operational constraints
ngpowers ontology validate --file templates/ONTOLOGY.yml --json
ngpowers ontology query --file templates/ONTOLOGY.yml --entity Service --json

# 2. Record deployment or promote via CI Release Bridge (GitHub/Gitea/GitVerse/GitLab/Jenkins/Bitbucket/custom_cli)
ngpowers release promote --service checkout-svc --env prod --digest sha256:0123456789abcdef --hitl-token HITL-A1B2C3 --wait --json
ngpowers metrics record-deploy --service checkout-svc --task TASK-200 --env prod --status succeeded --json
ngpowers metrics export --format otel --json
ngpowers metrics export --format html --output .ngpowers/reports/dora.html

# 3. Cross-repository Portfolio Radar
ngpowers portfolio status --repos . ../payments-svc --json
```

---

## Full E2E Outcome

* **Closed feedback loop:** Every production outage converts into a verifiable BDD scenario and regression test in the next sprint.
* **Verifiable compliance:** Every policy decision, risk acceptance, and autonomous action is SHA-256 hash-chained and exported to DORA / OTel.
* **Org-wide scale:** `--scope global`, `Spec Store`, and `Portfolio Radar` extend the same controls from one service across the entire portfolio.

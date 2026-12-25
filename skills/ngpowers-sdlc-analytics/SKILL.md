---
name: ngpowers-sdlc-analytics
description: 'Export SDLC feature reports, HTML dashboard, and DORA/SDD/SPOF metrics (JSON/HTML/OTLP). Triggers: sdlc analytics, dora metrics, feature report, аналитика, sdlc дашборд.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# SDLC Analytics & Delivery Metrics (`ngpowers-sdlc-analytics`)

Generate read-only SDLC delivery analytics, 5-metric DORA metrics, SDD coverage, bus-factor/SPOF warnings, CISO/QA summaries, and offline self-contained HTML / JSON / OTLP exports from project state and metrics collectors.

## 1. Preconditions

- Confirm `<project_root>/.ngpowers/state.db` exists before running queries. **MUST NOT** initialize an empty database solely to produce analytics.
- For single-feature reports (Mode 1), confirm the exact `<feature_id>` exists in `state.db`.

## 2. Export Modes

### Mode 1: Single-Feature Report (`sdlc_report_<feature_id>.html`)
Use for PR/MR attachments, CISO/QA status checks, or Phase 4 reporting (`ngpowers-verify` *when enabled by profile*):

```bash
# Retrieve JSON gate verdict and lifecycle readiness
ngpowers db report --task <feature_id> --json

# Export standalone offline HTML feature report (alias: state)
ngpowers db export-feature-report --task <feature_id> [--output PATH]
```

- Shared flags for `ngpowers db`: `--db PATH`, `--project-root DIR`, `--json`.
- **Output:** `<project_root>/.ngpowers/reports/sdlc_report_<feature_id>.html` (unsafe filename characters sanitized).
- **Contents:** `gate_verdict` (`PASSED` / `BLOCKED`), `lifecycle_readiness` (`VERIFIED` / `INCOMPLETE_PHASE`), CISO counts (`open` / `mitigated` / `false_positive`), QA defects, handoff timeline, and artifact directory.

### Mode 2: Interactive HTML SDLC Dashboard & State Stats
Use for engineering leads reviewing task registry, hotspots, and flaky tests:

```bash
ngpowers db export-dashboard [--output PATH]
ngpowers db stats --json
ngpowers db flaky-tests [--task <feature_id>] --json
```

- **Output:** `<project_root>/.ngpowers/reports/sdlc_dashboard.html` (fully self-contained offline HTML with zero external CDN scripts).
- **Contents:** Task search, phase/status filters (`active` / `completed` / `planned`), **Hotspot File Radar**, 5-metric DORA/SDD/SPOF cards, and a 4-tab detail modal.

### Mode 3: DORA (5-Metric), SDD, SPOF & OTLP Export
Use for delivery metrics across `state.db`, Git history, config, telemetry, and event stores:

```bash
ngpowers metrics export --format json [--project-root DIR] [--db PATH]
ngpowers metrics export --format html --output .ngpowers/reports/metrics.html
ngpowers metrics export --format otel --json
ngpowers portfolio status --json
```

- **DORA 5-metric fields:** `lead_time_hours`, `deployment_frequency_per_week`, `change_failure_rate_pct`, `deployment_rework_rate_pct` (rollback/hotfix/remediation share), and `failed_deployment_recovery_time_hours` (narrowed to deployment-linked incidents and failed-to-recovered deploys; general incident `mttr_hours` is reported separately).
- **Anti-`tokenmaxxing` rule:** **MUST NOT** treat raw token counts or lines of code as delivery productivity KPIs.

## 3. Output Contract

Return a concise summary (`<= 200 words`) with clickable `file:///` links (forward slashes) and explicit data-sufficiency status:

```markdown
### NGPowers SDLC Analytics Summary

* **Scope**: `[TASK-1003 | Project]`
* **Gate Status**: `[PASSED | BLOCKED]` (`lifecycle_readiness`: `[VERIFIED | INCOMPLETE_PHASE]`)
* **Data Sufficiency**: `[OK | N/A — insufficient data for: ...]`

**Generated Reports**:
- **Feature Report**: [sdlc_report_TASK-1003.html](file:///<abs_path>/.ngpowers/reports/sdlc_report_TASK-1003.html)
- **SDLC Dashboard**: [sdlc_dashboard.html](file:///<abs_path>/.ngpowers/reports/sdlc_dashboard.html)
```

## 4. Edge Cases & Failure Handling

- **Non-zero exit or error JSON:** If any `ngpowers db` or `ngpowers metrics` command exits non-zero or returns `"status": "error"`, **MUST** stop immediately and report the exact error without fabricating a summary.
- **Empty or partial data:** Check `has_task_data`, `has_lead_time_data`, `has_deployment_data`, `has_incident_data`, and `has_failed_deploy_recovery_data` (and `completion_rate_percent: null`). When `false` or `null`, **MUST** report `N/A (insufficient data)` rather than `100%` completion or `0%` failures.
- **False-green gate warning:** `gate_verdict: PASSED` from `ngpowers db report` evaluates open defects and open vulnerabilities in `state.db` only (`gate_scope: defects_and_vulns_only`). When `lifecycle_readiness == "INCOMPLETE_PHASE"`, **MUST** warn that the task has not completed Phase 4 and **MUST NOT** present it as release-ready or a substitute for `ngpowers validate-verify`.

## 5. Scope Boundaries

- **Strictly read-only:** **MUST NOT** invoke mutating commands (`init-task`, `update-phase`, `record-deploy`, `add-competency`, `mitigate-vulnerability`) or edit `state.db` during an analytics request.
- **Delegate out-of-scope requests:**
  - Running tests, linters, CISO scan, `validate-verify`, or archiving → `ngpowers-verify` *(when enabled by profile)*.
  - Repairing stalled tasks, orphan worktrees, or `state.db` desync → `ngpowers-diagnostics` *(when enabled by profile)*.
  - Git worktree status matrix (`ngpowers worktree-dashboard`) → `ngpowers-worktrees` *(when enabled by profile)*.
  - OST, evidence backlog, or Outcome Reviews → `ngpowers-product-discovery` *(when enabled by profile)*.
  - Remediating stale runbooks / knowledge freshness → `ngpowers-pslc-knowledge` *(when enabled by profile)*.

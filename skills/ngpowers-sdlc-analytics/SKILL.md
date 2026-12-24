---
name: ngpowers-sdlc-analytics
description: 'Generate SDLC analytics, DORA metrics, per-feature HTML reports, and Enterprise UI dashboard from state.db. Triggers: sdlc analytics, dora metrics, feature report.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# SDLC Analytics & Engineering Dashboard

Generate development efficiency metrics, DORA metrics, CISO security summaries, and HTML reports from `.ngpowers/state.db`.

## 1. Two-Tier Report Export Modes

### A. Mode 1: Single-Feature Pipeline Report (`sdlc_report_<task_id>.html`)
Use for Phase 4 (`ngpowers-verify` when enabled by profile), CI/CD gates, or Pull/Merge Request attachments:

```bash
# Retrieve JSON gate verdict
ngpowers state report --task <feature_id>

# Export focused per-feature HTML report
ngpowers state export-feature-report --task <feature_id>
```

- **Output:** `<project_root>/.ngpowers/reports/sdlc_report_<feature_id>.html`
- **Contents:** Verdict card (`PASSED` / `BLOCKED`), CISO security status (`open` / `mitigated`), QA defects, Handoff timeline, and linked artifacts.

### B. Mode 2: Enterprise UI Explorer Dashboard (`sdlc_dashboard.html`)
Use for engineering leads and management auditing all project tasks:

```bash
ngpowers state export-dashboard
```

- **Output:** `<project_root>/.ngpowers/reports/sdlc_dashboard.html`
- **Contents:** Full interactive dashboard with instant task search, phase/status filters, **Hotspot File Radar**, and a 4-tab task detail modal (Handoff Timeline, CISO Security, QA Defects, Artifacts).

## 2. User Summary Output Format

```markdown
### NGPowers SDLC Analytics Summary

* **Feature**: `[TASK-1003]`
* **Gate Status**: `[BLOCKED / PASSED]`

**Generated HTML Reports**:
- **Feature Report**: [sdlc_report_TASK-1003.html](file://<project_root>/.ngpowers/reports/sdlc_report_TASK-1003.html)
- **Enterprise Project Dashboard**: [sdlc_dashboard.html](file://<project_root>/.ngpowers/reports/sdlc_dashboard.html)
```

## 3. Guardrails & Failure Handling

- **Read-only reporting:** **MUST NOT** mutate task statuses in `.ngpowers/state.db` or fabricate DORA/gate verdicts when records are absent.
- **Missing or failed inputs:** If `.ngpowers/state.db` or `<feature_id>` is missing, or any `ngpowers state` command exits non-zero, stop and report the exact error without emitting a report summary.

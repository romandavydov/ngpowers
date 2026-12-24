---
name: ngpowers-code-review
description: 'Run comprehensive code review and audit on a Git diff or Pull Request covering quality, CISO security, resilience, and test coverage. Triggers: code review, review diff, check PR.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Comprehensive Code Review

Standard procedure for independent code review of a `git diff`, modified files, or Pull/Merge Request.

## 1. Review Workflow

1. **Automated 1-click diff audit:**
   Audit `git diff` against `target_branch` (from `.ngpowers/config.yml`, e.g., `main`, `master`, or `develop`) and persist findings to `state.db`:
   ```bash
   ngpowers code-review --diff-target <target_branch>...HEAD --task <feature_id>
   ```
2. **Audit across 4 dimensions:**
   - **A. Code Quality & Best Practices:**
     - Enforce SOLID, KISS, and DRY.
     - MUST flag swallowed errors (silent `try/catch`, ignored error returns, commented-out tests).
     - Enforce stack conventions when enabled by profile (Go: `ngpowers-go`, TS/Next.js: `ngpowers-frontend`, SQL: `ngpowers-sql`, Messaging: `ngpowers-messaging`, Caching: `ngpowers-caching`).
     - When the diff contains SQL or ORM database migrations, apply `ngpowers-db-migration-verifier` *(when enabled by profile)* and run `ngpowers triage-db`.
   - **B. CISO Security Audit:**
     - Apply [ngpowers-security-ciso](../ngpowers-security-ciso/SKILL.md) and load the stack-specific security card from [security index](../../templates/security/INDEX.md).
     - Verify zero hardcoded secrets, tokens, or keys.
     - Verify protection against SQLi, LDAP injection (LDAPi), and XSS.
     - Prohibit TLS verification bypass flags (e.g., `InsecureSkipVerify: true`).
     - Verify PII protection and RBAC authorization checks.
   - **C. Resilience & Performance:**
     - Apply `ngpowers-architecture-resilience-audit` (when enabled by profile).
     - Verify `context.Context` propagation and explicit network/DB timeouts.
     - Verify absence of memory/resource leaks and compliant Graceful Shutdown.
   - **D. QA Coverage:**
     - Verify unit/integration tests cover modified logic.
     - Prohibit skipped tests (`t.Skip()`, `describe.skip`).
3. **Emit the final Code Review Report.**

## 2. Code Review Report Template

```markdown
# Code Review Report

* **Change Source:** [Branch / Git Diff / PR]
* **Review Status:** [APPROVED / CHANGES_REQUESTED]

---

### Blocking Issues (Critical & Security)
* *[List CISO vulnerabilities, SQLi/LDAPi, secret leaks, or critical bugs; write "None" if clear]*

### Warnings & Recommendations (Code Style & Resilience)
* *[List SOLID/KISS issues, readability concerns, or missing timeouts]*

### Highlights
* *[Call out strong design or test quality]*

---

### Final Verdict
- **[ ] APPROVED** — Ready to merge.
- **[ ] CHANGES_REQUESTED** — Resolve all blocking issues before merging.
```

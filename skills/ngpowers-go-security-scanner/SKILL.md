---
name: ngpowers-go-security-scanner
description: 'Runs gosec, govulncheck, and OWASP/CISO triage wrappers to audit Go services for vulnerabilities, data races, and unsafe code. Triggers: gosec, govulncheck, безопасность go, аудит go.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Go Security Scanner (`ngpowers-go-security-scanner`)

Coordinates `ngpowers-security` (`.ngpowers/agents/ngpowers-security.md`, or inline when omitted by `agent_roster: lean`) audits of Go microservices for security vulnerabilities, memory/concurrency flaws, and insecure configurations under **Maximum Security by Default (Zero Theater)**.

## Deep-Dive References (Progressive Disclosure)
- **Go agent security invariants (2026 standard):** [`templates/security/go.md`](../../templates/security/go.md)
- **6-Phase Adversarial CISO Pipeline:** [`skills/ngpowers-security-ciso/SKILL.md`](../ngpowers-security-ciso/SKILL.md)

---

## 1. Honest Automated SAST & Reachability Audit (Zero Theater)

- **Scanner invocation:** MUST use NGPowers triage wrappers:
  - **All applicable scanners at once (recommended):** `ngpowers triage-security auto --json` *(never masks missing binaries; returns `exit 2 / INCOMPLETE_COVERAGE` if `semgrep`, `gitleaks`, `osv-scanner`, `gosec`, or `govulncheck` are missing)*
  - **Check installed tools:** `ngpowers triage-security check-tools --json`
  - **Go SAST / Reachability:** `ngpowers triage-security gosec`, `ngpowers triage-security govulncheck`
  - **Tier-0 Regex Pre-Filter only:** `ngpowers triage-security owasp-scan` *(does NOT certify security alone; MUST follow with `ngpowers security-surface` + 4-Hunter semantic review + `ngpowers validate-security-audit`)*

Wrappers output compact JSON with the top 3 High/Critical findings, or `{"status": "success"}` (exit code 0).

- **Key rule checks:**
  - **G104:** Unhandled errors. Verify every error return is checked or explicitly discarded with `_`.
  - **G204:** Subprocess execution. Audit `exec.Command` calls against command injection; MUST NOT pass unvalidated user input.
  - **G304:** Path traversal. Enforce root confinement via `os.OpenRoot` (`os.Root`, Go 1.24+; avoid relying on `filepath.Join`/`filepath.Clean` alone).
- **Record vulnerabilities in `state.db`:**
  - MUST log High/Critical findings in SQLite to enforce the release gate:
    ```bash
    ngpowers state add-vulnerability --task <feature_id> --severity high --file <file_path> --line <line_num> --desc "<vulnerability_desc>"
    ```

---

## 2. Manual Code Audit

Verify Go changes do NOT introduce:
- **Goroutine leaks:** Unbounded goroutines spawned in loops without channel closure or context timeouts.
- **SQL injection:** Direct string interpolation in raw SQL queries.
- **Data races:** Concurrent read/write access to shared maps without mutex synchronization.

---

## 3. Security Audit Report Template

Output findings in this format:

```markdown
### Security Report (SAST Scan)

* **Service**: [Service name]
* **Gosec Status**: [Passed / Vulnerabilities Found]

#### Vulnerability Details
* *[ID / Description / Severity / Remediation]*

#### Decision
- **[ ] APPROVED**
- **[ ] REJECTED** (Critical security vulnerabilities found)
```

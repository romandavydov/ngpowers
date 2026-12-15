---
name: ngpowers-js-security-scanner
description: 'Audits JavaScript/TypeScript dependencies (npm audit, OWASP) and React/Next.js client code for XSS, token storage, and open redirects. Triggers: npm audit, xss, безопасность js, аудит фронтенда.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# JS / Frontend Security Scanner (`ngpowers-js-security-scanner`)

Coordinates `ngpowers-security` (`.ngpowers/agents/ngpowers-security.md`, or inline when omitted by `agent_roster: lean`) audits of React/Next.js web clients for client-side vulnerabilities, SSRF/Server Actions authZ bypasses, vulnerable dependencies, and XSS risks under **Maximum Security by Default (Zero Theater)**.

## Deep-Dive References (Progressive Disclosure)
- **JS/TS & React agent security invariants (2026 standard):** [`templates/security/js-ts-react.md`](../../templates/security/js-ts-react.md)
- **6-Phase Adversarial CISO Pipeline:** [`skills/ngpowers-security-ciso/SKILL.md`](../ngpowers-security-ciso/SKILL.md)

---

## 1. Honest Dependency & SAST Audit (Zero Theater)

- **Scanner invocation:** MUST audit packages and source via NGPowers triage wrappers (never treat `owasp-scan` alone as a complete audit):
  ```bash
  ngpowers triage-security auto --json
  ngpowers security-surface --output-dir .ngpowers/security --json
  ```
- **Record vulnerabilities in `state.db`:**
  - MUST log High/Critical dependency or XSS findings in SQLite to enforce the release gate:
    ```bash
    ngpowers state add-vulnerability --task <feature_id> --severity high --file <file_path> --line <line_num> --desc "<vulnerability_desc>"
    ```

---

## 2. Client-Side Code Audit

Inspect React and Next.js components for common frontend vulnerabilities:

### A. Cross-Site Scripting (XSS)
- **Rule:** MUST NOT pass raw user-controlled strings to `dangerouslySetInnerHTML`.
- **Audit check:** When HTML/Markdown rendering is required, verify sanitization via a vetted library (`dompurify` or `isomorphic-dompurify`).

### B. Insecure Token Storage
- **Rule:** MUST NOT store XSS-sensitive JWTs or API keys in `localStorage` or `sessionStorage`.
- **Audit check:** Prefer `HttpOnly`, `Secure`, `SameSite=Strict` cookies for auth session state.

### C. Open Redirects
- **Rule:** Prevent open redirect vulnerabilities.
- **Audit check:** Verify router navigations (`router.push`) validate target URLs, allowing only local relative paths or allow-listed domains.

---

## 3. JS / Frontend Security Report Template

```markdown
### JS Security Report

* **Application**: [<app_path>]
* **NPM Audit Status**: [Clean / Action Required]

#### Package Vulnerability Details
* *[Package / Severity / Path / Remediation]*

#### Client Code Issues
* *[File / Line / Issue Description / Remediation]*

#### Decision
- **[ ] APPROVED**
- **[ ] REJECTED**
```

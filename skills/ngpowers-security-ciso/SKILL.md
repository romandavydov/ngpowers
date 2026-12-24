---
name: ngpowers-security-ciso
description: 'Adversarial CISO Security Auditor (ASVS L3, OWASP Top 10/Agentic, 4-Hunter semantic audit, variant analysis, Anti-Rubber-Stamp gate). Triggers: security audit, CISO, OWASP, STRIDE.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Adversarial CISO Security Audit (Maximum by Default)

Directs **`ngpowers-security`** (`.ngpowers/agents/ngpowers-security.md`, or executed inline when omitted by `agent_roster: lean`) through a rigorous, evidence-based 6-phase audit. Security strictness is **orthogonal to `pdlc_depth`** and defaults to **`security.strictness: maximum`** (`ASVS L3`) across all presets (`pdlc-lite` through `e2e-strict`) unless manually lowered in `.ngpowers/config.yml` (which is logged to SHA-256 `audit.jsonl`).

> [!CAUTION]
> ### ZERO-THEATER HARD RULES
> 1. **NEVER treat `owasp-scan` (`PREFILTER_CLEAN`) as a completed audit.** Regex pre-filtering is completely blind to IDOR/BOLA, business logic, race conditions, multi-step taint, and removed auth checks.
> 2. **NEVER hide missing scanners.** `triage-security auto` returns `exit 2` (`INCOMPLETE_COVERAGE`) when applicable binaries (`semgrep`, `gitleaks`, `osv-scanner`, `gosec`, `trivy`, etc.) are absent; under `maximum`, this blocks the gate unless installed or explicitly risk-accepted under `POL-SEC-001`.
> 3. **ZERO TRUST TO COMMENTS & DOCS.** Never accept `// auth checked in gateway` or `// sanitized` without reading and verifying the exact guard implementation.
> 4. **NO RUBBER-STAMPING.** `ngpowers validate-security-audit` blocks reports with unreviewed ledger units, generic `"ok / looks fine"` notes, missing `attack_path`, or skipped `variant_search_done`.

---

## Mandatory 6-Phase Adversarial Audit Pipeline

### Tier 0: Honest Multi-Scanner Triage (All Applicable Scanners)
```bash
# Inspect installed vs missing scanners for this repository's real tech stack
ngpowers triage-security check-tools --json

# Run owasp-scan (Tier-0 pre-filter) + ALL installed applicable scanners (semgrep, gitleaks, osv-scanner, trivy, stack SAST/SCA)
ngpowers triage-security auto --json
```
- Record `executed_scanners`, `missing_scanners`, and every raw finding to verify against real source code (never blindly copy scanner noise without verification).

### Phase 1: Attack Surface Mapping, Differential Regressions & Coverage Ledger
```bash
ngpowers security-surface --diff --output-dir .ngpowers/security --json
# For full-repository audits (not just PR diff):
ngpowers security-surface --full --output-dir .ngpowers/security --json
```
- **Risk-Adaptive CISO (`security.risk_adaptive: true`):** Inspect `summary.risk_profile` and `summary.recommended_strictness` in `coverage_ledger.json`. High-risk diffs (touching `auth`/`crypto`/`iam`/`sql`/`k8s`/`trading`/`execution`/`payment` paths, `high_risk` attack surface units, or `removed_security_controls`) require full **`maximum` (ASVS L3 6-phase)**; routine UI/CSS/refactor/docs diffs may use `recommended_strictness` (`balanced`/`minimal`) with `--strictness adaptive` (fail-closed back to `maximum` whenever high-risk paths or removed controls exist).
- Inspect `.ngpowers/security/attack_surface.json` and `.ngpowers/security/coverage_ledger.json`.
- **Mandatory Differential Check:** Review every entry in `removed_security_controls` (deleted auth, role, owner, tenant, validation, timeout, or `if err != nil` lines in `git diff`).
- Load the matching stack invariant cards from [`templates/security/INDEX.md`](../../templates/security/INDEX.md) (`go.md`, `js-ts-react.md`, `python.md`, `rust.md`, `csharp.md`, `sql.md`, `messaging.md`, `caching.md`, `devops.md`, `qa.md`).

### Phase 2: Coverage-Led Semantic Hunting (4 Adversarial Hunters)
Audit **100% of `high_risk` and `medium_risk` units** in `coverage_ledger.json` (in `maximum`; `100% high_risk` in `balanced`) across all 4 attack classes — spawn parallel subagents when supported, or execute all 4 lenses sequentially in `org_mode=solo`. Detailed playbooks: [`references/hunting_playbooks.md`](references/hunting_playbooks.md).

1. **`hunter_a_authz_idor` (Access Control, Identity & Multi-Tenant Isolation):**
   - Build `Endpoint × Actor × Resource Owner × SQL Filter` matrix for every route/action.
   - Hunt BOLA/IDOR, BFLA, mass assignment, missing `tenant_id` predicates, JWT `alg`/key confusion, OAuth 2.1 / DPoP / NHI leaks.
2. **`hunter_b_taint_injection` (Multi-Step Source-to-Sink Taint):**
   - Trace untrusted inputs across DTOs, services, repositories, and helpers to SQL/LDAP/Command/SSRF/Path (`os.OpenRoot`)/XSS/Deserialization sinks.
   - Verify SSRF defenses block private/loopback/IMDS IPs **after DNS resolution and redirects**.
3. **`hunter_c_business_logic_race` (Business Logic, FSM & Fail-Closed `A10:2026`):**
   - Hunt TOCTOU / double-spend / missing `SELECT ... FOR UPDATE` / idempotency bypass, skipped FSM transitions, negative quantities/overflow, and `fail-open` error/timeout handling (`_ = err`, empty `catch`, unbounded `context.Background()`).
4. **`hunter_d_supply_iac_ai` (Supply Chain, IaC, Crypto & Agentic/MCP Security):**
   - Audit `Dockerfile`, K8s, Terraform, GitHub Actions (`pull_request_target`, unpinned actions), TLS 1.3 / PQC (`X25519MLKEM768`), Argon2id/CSPRNG, and **OWASP ASI01–ASI10** (indirect prompt injection, MCP Tool Poisoning, Agentic Workflow Injection). See [`references/asvs_and_agentic_security.md`](references/asvs_and_agentic_security.md).

### Phase 3: Independent Adversarial Skeptic (`FP-Check`)
Follow [`references/fp_check_and_variants.md`](references/fp_check_and_variants.md):
- Challenge every candidate finding as a fresh skeptic trying to **disprove** exploitability.
- Assign exactly one status: `confirmed`, `needs_validation`, or `rejected`.
- Every `confirmed` finding MUST include a complete `attack_path` (`Source -> Transform -> Missing Guard -> Sink`) with exact `file:line`, `CWE`, `OWASP`, and concrete `remediation`.

### Phase 4: Mandatory Variant Analysis
- For **every** `confirmed` vulnerability, search the entire codebase for structurally similar patterns (sibling handlers, other services, similar SQL/HTTP/auth wrappers) and set `variant_search_done: true` only after checking all matches.

### Phase 5: Negative Security Tests (`[SCN-SEC-*]`)
- For every `CRITICAL`/`HIGH` STRIDE threat or `confirmed` bug, require a reproducible negative security test (e.g., User B attempting to access User A's resource asserts `403`/`404`; SSRF to `169.254.169.254` asserts rejection).

### Phase 6: Anti-Rubber-Stamp Deterministic Gate & PO Backlog Sync
Write `.ngpowers/security/security_audit.json` (schema in [`references/fp_check_and_variants.md`](references/fp_check_and_variants.md)) and validate:
```bash
ngpowers validate-security-audit \
  --report .ngpowers/security/security_audit.json \
  --ledger .ngpowers/security/coverage_ledger.json \
  --task <TASK_ID> --strictness adaptive --strict --json
```
- **`CRITICAL`/`HIGH` confirmed:** recorded in `state.db -> vulnerabilities`, verdict **`BLOCKED`** (`POL-SEC-001`).
- **`MEDIUM`/`LOW`, `needs_validation`, and `missing_scanners`:** automatically persisted to `state.db -> product_signals` (`source_type: ciso_audit`, `category: quality`) for Product Owner prioritization (`ngpowers backlog prioritize`).

---

## Progressive Disclosure References
- 4-Hunter Playbooks (IDOR, Multi-Step Taint, Business Logic/Race, Differential): [`references/hunting_playbooks.md`](references/hunting_playbooks.md)
- Skeptic FP-Check, Variant Analysis & `security_audit.json` Schema: [`references/fp_check_and_variants.md`](references/fp_check_and_variants.md)
- OWASP ASVS 5.0 (L3 Default) & Agentic/MCP/Skill Supply-Chain Security: [`references/asvs_and_agentic_security.md`](references/asvs_and_agentic_security.md)
- Stack-Specific Invariants (10 stacks, 135+ rules): [`templates/security/INDEX.md`](../../templates/security/INDEX.md)

[English](08-ciso-adversarial-security-audit.md) | [Русский](08-ciso-adversarial-security-audit.ru.md)

# Case 8 (Adversarial CISO: Maximum Security by Default): Adversarial 6-Phase Audit, Zero Theater & PO Bridge

**Team context:** A product or platform team that needs high confidence against hidden vulnerabilities (IDOR/BOLA, authZ bypasses, multi-hop SSRF/SQLi, TOCTOU races, secret leaks, MCP Tool Poisoning) instead of formal green regex checks.

**Maximum-by-Default Security Principle:** `security.strictness: maximum` (`ASVS 5.0 L3`) is **enabled by default across all presets** (even `pdlc-lite`), orthogonal to `pdlc_depth`. When `security.risk_adaptive: true` is active, NGPowers runs full `maximum` (ASVS L3 6-phase audit) on high-risk diffs (`high_risk_path_patterns`: auth/iam/crypto/sql/k8s/trading/removed controls) and scales to `balanced`/`minimal` on low-risk UI/doc changes. `ngpowers-security-ciso` mounts everywhere, diff-first gates (`validate-verify`, `test-honesty`) prioritize task diffs, and any manual downgrade is logged to `.ngpowers/audit.jsonl`.

---

## Step 1. Readiness Check & Config Migration After Framework Updates

```bash
# Global doctor: checks config_schema_sync, security scanners, PO, and AI-PSLC
ngpowers doctor --json

# Backfill missing sections (security/observability/product) after framework updates
ngpowers doctor --fix --json

# Inventory installed vs. missing security scanners for this repository stack
ngpowers triage-security check-tools --json
```

---

## Step 2. Tier 0: Honest Multi-Scanner (`Zero Theater`)

```bash
# Runs owasp-scan (Pre-Filter) + ALL applicable scanners (semgrep, gitleaks, osv-scanner, trivy + stack tools)
ngpowers triage-security auto --json
```

* `exit 0` (`VERIFIED_PREFILTER_CLEAN`): every applicable scanner executed cleanly, yet `semantic_audit_required: true` still mandates semantic review.
* `exit 1` (`VULNERABILITIES_FOUND`): findings detected.
* `exit 2` (`INCOMPLETE_COVERAGE`): one or more applicable scanners are absent (`missing_scanners` lists install commands and blind spots). Under `maximum` strictness this **blocks the gate** (no silent `exit 0`).
* `owasp-scan` resolves exclusions relative to the scanned root (so it checks `.ngpowers/workspaces/*` worktrees cleanly), recognizes Rust `tests.rs` / `*_test.rs`, and masks inline `#[cfg(test)]` blocks safely.
* Optional flags and supply-chain checks: `--semgrep-config <path>`, `--offline` (fails closed on `semgrep --config auto`, passes `--offline` to `osv-scanner`), explicit history scan `ngpowers triage-security gitleaks-git --json`, and `scanner_warnings` advisories (`trivy` `CVE-2026-33634`, `gitleaks` `CVE-2026-63728`).

---

## Step 3. Phase 1: Attack Surface, `git diff` Regressions & `coverage_ledger.json`

```bash
# Across PR diff (or --full for full repository audit)
ngpowers security-surface --output-dir .ngpowers/security --json
```

Outputs:
* `.ngpowers/security/attack_surface.json`: entrypoints/routes, auth boundaries, SQL/HTTP/exec/FS/AI sinks, and **`removed_security_controls`** (deleted `auth`, `tenant_id`, `if err != nil`, or `timeout` checks inside `git diff`).
* `.ngpowers/security/coverage_ledger.json`: ledger of every `high_risk` and `medium_risk` unit that `ngpowers-security` **must** close 100%.

---

## Step 4. Phases 2–5: 4 Adversarial Hunters -> Skeptic FP-Check -> Variant Analysis -> `[SCN-SEC-*]`

[`ngpowers-security`](../../agents/ngpowers-security.md) (following [`ngpowers-security-ciso/SKILL.md`](../../skills/ngpowers-security-ciso/SKILL.md) and its 3 playbooks in `references/`):
1. Audits every `coverage_ledger.json` unit through 4 attack lenses (parallel subagents or 4 sequential lenses in `solo`):
   * `hunter_a_authz_idor`: `Endpoint x Actor x Owner x SQL WHERE` matrix, BOLA/IDOR, BFLA, JWT/DPoP;
   * `hunter_b_taint_injection`: multi-hop `Source -> Transform -> Sink` (SQLi, SSRF with post-DNS IP check, Path Traversal `os.OpenRoot`, CMDi, XSS);
   * `hunter_c_business_logic_race`: TOCTOU/double-spend, FSM bypass, fail-open `A10:2025`;
   * `hunter_d_supply_iac_ai`: CI/CD poisoning, K8s/Docker, TLS 1.3/PQC, Prompt Injection, MCP Tool Poisoning, AWI.
2. Fresh **Adversarial Skeptic (`FP-Check`)** attempts to refute each candidate, classifying `confirmed` (with full `attack_path`), `needs_validation`, or `rejected`.
3. Every `confirmed` issue triggers **Variant Analysis** across the entire codebase (`variant_search_done: true`), and `CRITICAL`/`HIGH` findings require negative security tests `[SCN-SEC-*]`.

---

## Step 5. Phase 6: Anti-Rubber-Stamp Gate & Automatic PO Backlog Bridge

```bash
ngpowers validate-security-audit \
  --report .ngpowers/security/security_audit.json \
  --ledger .ngpowers/security/coverage_ledger.json \
  --task TASK-201 --strict --json
```

* **Anti-rubber-stamp defense:** blocks any report skipping a `high_risk`/`medium_risk` unit, writing hollow `checked_controls` like `"ok / looks fine"`, omitting any of the 4 Hunter lenses, or missing `attack_path` / `skeptic_verdict: "confirmed"` / `variant_search_done` / `negative_test_ref` (for blocking `CRITICAL`/`HIGH` findings when `require_negative_security_tests: true`); time-bound `POL-SEC-001` risk acceptance uses `ngpowers policy resolve --policy POL-SEC-001 --fork risk_acceptance`.
* **`CRITICAL`/`HIGH`:** written to `state.db -> vulnerabilities` and block merge via `POL-SEC-001`.
* **`MEDIUM`/`LOW`, `needs_validation` & `missing_scanners`:** routed automatically into `state.db -> product_signals` (`source_type: ciso_audit`, `category: quality`) for Product Owner prioritization (`ngpowers backlog prioritize`).

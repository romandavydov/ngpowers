# Skeptic FP-Check, Variant Analysis & Audit JSON Schema

---

## 1. Independent Adversarial Skeptic Protocol (`FP-Check`)

Never report raw guesses or unverified scanner alerts. Challenge every candidate finding with 5 hostile questions:

1. **Attacker Control:** Is the source actually attacker-controlled (or is it hardcoded config/trusted internal constant)?
2. **Real Path:** Does data truly flow from source to sink without type-coercion, parameterization, strict allowlist validation, or framework auto-escaping neutralizing it?
3. **Missing Guard:** Did we check middleware, router wrappers, ORM hooks, and DB RLS policies — is the guard genuinely absent or bypassable?
4. **Exploitability:** Can we write down a concrete step-by-step `attack_path` (and ideally a failing negative test / PoC)?
5. **Impact Classification:** Assign exact `verification_status`:
   - **`confirmed`** — concrete `attack_path` verified directly in source code; all guards checked and proven absent/bypassable.
   - **`needs_validation`** — strong structural indicator, but exploitability depends on runtime config, external gateway, or unobserved deployment state (automatically synced to Product Owner `product_signals` for follow-up!).
   - **`rejected`** — false positive disproven by verified guard (keep briefly in audit trail so future audits do not re-flag it).

---

## 2. Mandatory Variant Analysis Protocol

Whenever a finding reaches `confirmed`:
1. Extract the **root anti-pattern** (e.g., *"Repository method `GetOrderByID` takes `orderID` without `tenantID`"* or *"Webhook handler calls `http.Get(payload.CallbackURL)` without IP dialer guard"*).
2. Grep / scan the **entire repository** (not just the PR diff) for every sibling handler, service, or helper sharing that pattern.
3. Record all discovered variants as separate findings (or list them explicitly in `variant_locations`) and set `"variant_search_done": true`.

---

## 3. Required `.ngpowers/security/security_audit.json` Schema

Validated deterministically by `ngpowers validate-security-audit`:
- **Enforced by CLI gate:** `reviewed_units` (`file`, non-hollow `checked_controls`, `hunters_applied` for `high_risk` in `maximum`), `hunters_executed` (all 4 in `maximum`), `missing_scanners` (blocked in `maximum` unless active `POL-SEC-001` `risk_acceptance`), and for each `confirmed` finding: `file`, `line > 0`, `cwe`, `owasp`, `attack_path`, `remediation`, `skeptic_verdict == "confirmed"`, `variant_search_done: true` (in `maximum`/`balanced`), and `negative_test_ref` for blocking (`CRITICAL`/`HIGH`) findings when `security.require_negative_security_tests: true`.
- **Audit-trail metadata (reporting/manual review):** `task_id`, `service_id`, `strictness`, `asvs_level`, `executed_scanners`, `variant_locations`.

```json
{
  "task_id": "TASK-201",
  "service_id": "checkout-svc",
  "strictness": "maximum",
  "asvs_level": "L3",
  "executed_scanners": ["owasp-scan", "semgrep", "gitleaks", "osv-scanner", "gosec", "govulncheck"],
  "missing_scanners": [],
  "hunters_executed": [
    "hunter_a_authz_idor",
    "hunter_b_taint_injection",
    "hunter_c_business_logic_race",
    "hunter_d_supply_iac_ai"
  ],
  "reviewed_units": [
    {
      "file": "services/checkout/handler.go",
      "risk_tier": "high_risk",
      "hunters_applied": ["hunter_a_authz_idor", "hunter_b_taint_injection", "hunter_c_business_logic_race"],
      "checked_controls": [
        "Verified RequireAuth middleware attaches Claims.TenantID on router.go:L42",
        "Traced orderID into repo.GetByIDAndTenant(ctx, id, tenantID) at repo.go:L88 (parameterized $1/$2)",
        "Confirmed SELECT ... FOR UPDATE transaction wraps balance deduction at service.go:L114"
      ],
      "notes": "No BOLA or race condition found; missing idempotency key logged as MEDIUM."
    }
  ],
  "findings": [
    {
      "id": "SEC-001",
      "title": "BOLA / IDOR on invoice download endpoint",
      "severity": "CRITICAL",
      "verification_status": "confirmed",
      "cwe": "CWE-639",
      "owasp": "A01:2025",
      "file": "services/checkout/invoice_handler.go",
      "line": 74,
      "attack_path": "GET /api/invoices/{id} -> handler.go:L74 parses id from path -> repo.GetInvoice(id) at repo.go:L120 queries WHERE id=$1 without Claims.TenantID -> any authenticated user downloads other tenants' invoices.",
      "skeptic_verdict": "confirmed",
      "variant_search_done": true,
      "variant_locations": ["services/checkout/receipt_handler.go:L51"],
      "negative_test_ref": "services/checkout/invoice_handler_test.go::TestGetInvoice_CrossTenantForbidden",
      "remediation": "Pass auth.TenantID(ctx) into repo.GetInvoiceByTenant(ctx, id, tenantID) and return 404 on mismatch."
    }
  ]
}
```

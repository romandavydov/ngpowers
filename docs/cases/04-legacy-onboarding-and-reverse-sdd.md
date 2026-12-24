[English](04-legacy-onboarding-and-reverse-sdd.md) | [Русский](04-legacy-onboarding-and-reverse-sdd.ru.md)

# Case 4 (Brownfield / Legacy Onboarding): Reverse-SDD, Spec Drift & Test Auditing

**Team context:** Inherited a working monorepo (`services/payments` in Go + `apps/admin` in TypeScript + SQL migrations) with almost no documentation and flaky tests. The team needs an accurate architecture map without burning context tokens, baseline living specs, and hidden-debt visibility.

**Selected preset:** `pdlc-standard` (or `pdlc-delivery` when specs/tickets come from an external issue tracker).

---

## Step 1. Stack Auto-Detection & Framework Setup

```bash
cd legacy-monorepo
ngpowers profile detect --dir . --json
ngpowers install --dir . --preset pdlc-standard --env cursor --non-interactive
ngpowers setup-hooks
```

---

## Step 2. Draft Baseline Specs Automatically (`Reverse-SDD`)

Generate initial living specs from existing code and sync package trees automatically:

```bash
# Generate baseline service_spec.md (or frontend_spec.md) from code
ngpowers reverse-spec --dir services/payments --type service --json

# Apply Delta Specs from a task PRD into Section 2 of service_spec.md
ngpowers sync-spec --task TASK-101 --service services/payments --json
```

After reviewing and adding domain invariants (living specs track Current State Only without internal `Delta Log` / changelogs — Git holds history), validate against SDD 2.0 (YAML frontmatter + `file:///` links):

```bash
ngpowers validate-spec services/payments/service_spec.md --strict --json
```

---

## Step 3. Inspect Large Legacy Code Safely Without Token Bloat

Before changing a critical payment processor (`>500` lines):

```bash
# 1. Extract public interfaces, structs, and signatures only (70–85% token reduction)
ngpowers repo-skeletonizer services/payments --max-lines 250

# 1a. Cache a permanent compact symbol index under .ngpowers/code_map/payments.md
ngpowers code-map --component payments

# 2. List every call site before refactoring a critical symbol
ngpowers check-refactor-impact --symbol ProcessPayment --dir . --json

# 3. Compute blast radius for current Git diff edits
ngpowers impact-analyzer --json
```

---

## Step 4. Expose Spec Drift, Fake Tests & Security Gaps

Legacy repositories often hide two illusions: "docs look complete" and "CI is green". NGPowers surfaces both statically:

```bash
# 1. Compare git commit timestamps between code and service_spec.md + detect broken links
ngpowers detect-spec-drift --json

# 2. Anti-fake test scanner in <0.5s (t.Skip, tests missing assert/expect, DB wipe hooks)
ngpowers test-honesty --root . --json

# 3. Static CISO scanner for secrets, SQLi/XSS, InsecureSkipVerify, weak JWT
ngpowers owasp-scan --dir . --strict --json

# 4. Inspect SQL migrations for blocking DDL and missing FK indexes (--fail-on-empty prevents false-green)
ngpowers triage-db db/migrations --fail-on-empty
```

Language-specific security remediation checklists (Go/TS/Python/Rust/C#/SQL/Messaging/Caching) live in [Agent Security Invariants Index](../../templates/security/INDEX.md).

---

## Team Takeaway

* Initial service architecture and contract maps appear in minutes rather than weeks.
* Engineers receive a concrete list of dishonest tests and drifted specs before touching legacy code.
* The installed `pre-commit` hook stops future commits from breaking documentation-to-code alignment silently.

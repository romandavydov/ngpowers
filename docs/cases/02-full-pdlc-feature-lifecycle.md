[English](02-full-pdlc-feature-lifecycle.md) | [Русский](02-full-pdlc-feature-lifecycle.ru.md)

# Case 2 (Full PDLC Standard / Strict): Feature Delivery Across Phases `0 -> 4`

**Team context:** A product team (`orders-svc` in Go/Python) is adding promo codes with usage caps. They require aligned architecture, strict TDD, zero scope creep, and automatic updates to living specifications after release.

**Selected preset:** `pdlc-standard` (`24` default skills / `29` with `include_admin_skills: true`) or `pdlc-strict` (`25` default skills / `30` with `admin` and mandatory `accountable_human`).

---

## Step 0. Initialization & Baseline Task State

```bash
ngpowers install --dir . --preset pdlc-standard --env cursor antigravity
ngpowers task-lifecycle init TASK-42 --title "Promo code discount engine" --json
ngpowers state init-task --task TASK-42 --branch feat/TASK-42 --track standard --artifact-dir docs/active/TASK-42_promo_codes
```

---

## Phase 0 (`/ngpowers-purpose`): Business Value & Boundaries

The agent (optionally running `/ngpowers-grill-me`) writes `docs/active/TASK-42_promo_codes/purpose.md` with user stories, target metrics, and `Out-of-Scope`:

```bash
ngpowers validate-purpose --task TASK-42
```

---

## Phase 1 (`/ngpowers-design`): Architecture, Contracts & Delta Spec

The agent creates:
1. `docs/active/TASK-42_promo_codes/prd.md` — Mermaid diagrams (`flowchart`/`C4Context`), API contracts, DB schema updates, promo code FSM, threat model, and Section `1.1 Delta Specs` with `file:///...` links.
2. `docs/active/TASK-42_promo_codes/promo.delta.md` with YAML frontmatter (`target_spec: services/orders/service_spec.md`) and `### [SCN-ORD-PROMO-01]` (`Given / When / Then`) scenarios.

Validate before writing implementation code:

```bash
# Validate PRD (sections, Mermaid diagrams, physical existence of all file:/// links)
ngpowers validate-prd --task TASK-42

# Strict SDD 2.0 delta validation and preview of resulting living spec diff
ngpowers validate-spec docs/active/TASK-42_promo_codes/promo.delta.md --strict --rfc2119 --json
ngpowers spec-diff --task TASK-42 --json
```

---

## Phase 2 (`/ngpowers-plan`): Refactor Impact & Step-by-Step Plan

Before modifying `ApplyDiscount`, measure its call-site blast radius and lock in `task.md`:

```bash
ngpowers check-refactor-impact --symbol ApplyDiscount --dir services/orders --json
ngpowers validate-plan --task TASK-42
```

---

## Phase 3 (`/ngpowers-coder`): Isolated Worktree, Context Slices & Fast-Lint

```bash
# 1. Spawn isolated worktree (artifact_dir docs/active/TASK-42_promo_codes stays synced)
ngpowers worktree spawn feat/TASK-42 --task-id TASK-42 --title "Promo code engine"

# 2. Load only the Phase 3 implementation slice (skipping Phase 0 noise)
ngpowers context-slice --task TASK-42 --phase 3 --json

# 3. For large files >300 lines, inspect AST skeleton or persistent code-map first
ngpowers repo-skeletonizer services/orders/internal/usecase/order.py --max-lines 150
ngpowers code-map --component orders

# 4. TDD Red: record failing test BEFORE implementation
# (via `ngpowers self-heal-runner --verify-red` or `ngpowers begin-task --task TASK-42`)
# Implement code inside .ngpowers/workspaces/feat/TASK-42/ ...

# 5. Fast syntax check, compacted test run, scratchpad notes, and Micro-ADR
ngpowers fast-lint .ngpowers/workspaces/feat/TASK-42/services/orders/internal/usecase/promo.py
ngpowers run-compact -- pytest tests/
ngpowers scratchpad --task TASK-42 --add-fact "Discount capped at 90% in PromoValidator" --next-action "Run phase 4 verify"
ngpowers task-lifecycle record-adr TASK-42 --title "Idempotent promo redemption" --context "Concurrent checkouts" --decision "Use UNIQUE(order_id, promo_id)" --consequences "Requires migration index"

# 6. Validate Phase 3: enforce delta compliance (only files declared in prd.md modified)
ngpowers validate-coder --task TASK-42
```

---

## Phase 4 (`/ngpowers-verify`): Quality, Security, Merge & Archive

```bash
# 1. Scaffold Playwright E2E test from delta scenarios (when UI E2E applies)
ngpowers e2e-gen --spec docs/active/TASK-42_promo_codes/promo.delta.md --output tests/e2e/promo.spec.ts

# 2. Enforce coverage, run anti-fake test honesty scanner, and check traceability
ngpowers enforce-coverage --json
ngpowers test-honesty --root . --json
ngpowers traceability --specs-dir docs/active/TASK-42_promo_codes --tests-dir tests --json

# 3. Independent diff review, OWASP/secret scan, anti-slop, and diff-mutation testing
ngpowers code-review --task TASK-42 --fail-on-empty --json
ngpowers owasp-scan --task TASK-42 --strict --json
ngpowers check-doc-slop --file docs/active/TASK-42_promo_codes/walkthrough.md --mode advisory
ngpowers mutate --diff --advisory

# 4. Validate Phase 4 (checks walkthrough.md against templates/walkthrough.md and zero open defects/vulns)
ngpowers validate-verify --task TASK-42

# 5. Merge branch, apply promo.delta.md into service_spec.md, and archive under docs/archive/
ngpowers worktree merge feat/TASK-42 --local-merge

# 6. Export standalone HTML feature report for PR attachment
ngpowers state export-feature-report --task TASK-42 --output .ngpowers/reports/TASK-42.html
```

**Measured benefits across this lifecycle:**
* Agents apply `.delta.md` mutation directives (`[ADDED]`/`[MODIFIED]`/`[REMOVED]`) at task close instead of rewriting all of `service_spec.md`, keeping living specs Current-State-Only with zero in-spec changelog bloat.
* Scope creep or deleted tests are caught prior to commit and `merge`.
* `scratchpad.md`, `.lifecycle.json`, `decisions.md`, and `state.db` files never trigger false positives in `validate-coder`.

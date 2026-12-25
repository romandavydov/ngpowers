# Mutation Testing Patterns and Antipatterns

Concrete examples comparing **Bad**, **Correct (baseline)**, and **Best (mature practice)**.

## 1. Assertion Strength: Smoke Test vs Mutant Killer

### Source Under Test
```python
def calculate_discount(amount: int, is_vip: bool) -> int:
    if amount <= 0:
        raise ValueError("amount must be positive")
    if is_vip and amount >= 1000:
        return int(amount * 0.20)
    if amount >= 500:
        return int(amount * 0.10)
    return 0
```

### Bad (100% line coverage, ~35% mutation score)
```python
def test_discount_smoke():
    # Only verifies non-crash; 5+ mutants survive
    assert calculate_discount(1500, True) > 0
    assert calculate_discount(600, False) > 0
    assert calculate_discount(100, False) == 0
```
Surviving mutants:
- `amount >= 1000` -> `amount > 1000` (boundary `1000` untested)
- `0.20` -> `0.10` (`> 0` remains True)
- `is_vip and amount >= 1000` -> `is_vip or amount >= 1000` (`is_vip=True, amount=200` untested)
- `amount <= 0` -> `amount < 0` (boundary `0` untested)

### Correct (Exact Values + Boundaries)
```python
def test_discount_exact_and_boundaries():
    assert calculate_discount(1000, True) == 200   # kills >= vs > and 0.20
    assert calculate_discount(999, True) == 99     # kills and vs or, checks 10% tier
    assert calculate_discount(500, False) == 50    # kills >= vs > at 500
    assert calculate_discount(499, False) == 0     # kills >= vs <=
    assert calculate_discount(200, True) == 0      # kills or instead of and
    with pytest.raises(ValueError):  # (or self.assertRaises(ValueError) in unittest)
        calculate_discount(0, False)               # kills <= vs <
```

### Best (Table-Driven Boundaries + Property Invariants)
- Parameterize explicit boundaries (`0`, `499`, `500`, `999`, `1000`) with business rule IDs.
- Assert domain invariants: discount never exceeds `amount` and is monotonic with `amount`.
- Achieves **100% mutation score** while remaining readable and refactor-resilient.

## 2. Scope: Full-Repo Gate vs Diff-First + Ratchet

### Bad
- Run full-monolith mutation testing (50k LOC) in `pre-commit` or every PR with a day-one `90%` gate.
- Result: 40-minute runs, thousands of noisy log/DTO mutants, developers bypass via `--no-verify`.

### Correct
- Exclude noise in config: logs, metrics, generated code, migrations, test fixtures.
- Restrict mutation to critical modules (`domain/`, `core/`, `validators/`, `security/`, `ngpowers/core/policy_engine.py`).
- Run diff-only (`--diff` / `--since main`) locally before push and on PRs.

### Best
- **Two-tier model:**
  1. **Fast local/PR diff run (10–60s):** Mutate changed lines only, threshold >= 75% on critical files.
  2. **Periodic baseline run (nightly / pre-release):** Ratchet critical core against committed `baseline.json` (fail only on regression).
- Use **test-to-file mapping / per-test coverage** so each mutant runs linked tests first (fail-fast in milliseconds).

## 3. Handling Equivalent Mutants

An equivalent mutant is a syntactic change that preserves all observable behavior:
```python
# Original:
if len(items) == 0:
    return []
# Equivalent mutant: len(items) <= 0 (length is never < 0)
```

### Bad
- Mock `len()` or add brittle hacks just to hit 100%.
- Silently ignore `SURVIVED` results, hiding real assertion gaps in noise.

### Correct
- Rewrite idiomatically: `if not items: return []` (eliminates the `<=` mutant).
- When unavoidable (cache hints, buffer preallocation, log formatting), annotate explicitly:
  ```python
  cap = max(len(items), 16)  # mutate: disable  # equivalent: preallocation hint only
  ```

### Best
- Every `# mutate: disable` (aliases: `pragma: no mutate`, `no-mutate`) MUST include a concise reason (`equivalent`, `logging`, `perf-hint`).
- In `ngpowers mutate`, inline disable markers are checked across the AST expression's full line span (`lineno..end_lineno`), so multi-line expressions can be annotated on the opening, middle, or closing line.
- Do NOT classify a mutant as `equivalent` from intuition alone; cite the concrete invariant or guard proving identical observable behavior.
- Treat `# mutate: disable` in business logic as a code-review red flag (same as `nolint` or `@ts-ignore`).

## 4. UI E2E and API E2E: Whole-App Mutation vs Boundary Mutation

### Bad
- Drive backend AST mutations through Playwright UI E2E tests.
- 3 min x 300 mutants = 15 hours, and flaky timeouts/network lags falsely mark mutants as `KILLED`.

### Correct
- **API E2E:** Run AST mutations only on fast in-process tests (`httptest`, `TestServer`, `unittest`); validate external APIs via OpenAPI/JSON Schema + specific payload assertions.
- **UI:** Run AST mutations only in fast **component tests** (Vitest/Jest/Testing Library).

### Best
- Verify UI E2E (Playwright) sensitivity via a **temporary local network contract mutation** (`page.route`):
  > [!WARNING]
  > **Local experiment only — MUST NOT commit to `*.spec.ts`.** Modifying a business API response via `route.fulfill({ response: resp, json: body })` violates `QA-SEC-09` and fails `ngpowers test-honesty` (`E2E_BUSINESS_API_MOCK_200`, even with `// @fault-injection`). Revert immediately after confirming the E2E test fails.
  ```ts
  // Verify the E2E test catches broken price/status from the API
  await page.route('**/api/v1/checkout/summary', async (route) => {
    const resp = await route.fetch();
    const body = await resp.json();
    body.totalAmount = 0; // Contract mutation: E2E test MUST fail
    await route.fulfill({ response: resp, json: body });
  });
  ```
- If the E2E test stays green when `totalAmount = 0` or `currency` is removed, it only tests clicks, not business outcomes.

## 5. Redundant Test Detection (Kill Matrix & Subsumption)

### Bad
- Accumulate duplicate happy-path tests and optimize for raw test count.

### Best
- Track **unique kills**: if a slow test kills zero mutants not already killed by faster unit tests, strengthen its assertions for a unique scenario or delete the duplicate.
- Combine `ngpowers test-honesty` (static detection of zero-assert/tautology tests) with `ngpowers mutate` (dynamic assertion strength).

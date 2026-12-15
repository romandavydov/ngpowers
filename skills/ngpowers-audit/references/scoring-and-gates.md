# Audit Scoring Rubric, LOC Matrix & Subagent Templates

Shared scoring rules, God-file thresholds across stacks, and parameterized read-only subagent dispatch templates for `ngpowers-audit`.

---

## 1. Language-Specific God-File & Complexity Matrix

| Language / Layer | Optimal | Warning Zone (Refactor Soon) | God-File Blocker (Must Split) | Max Cyclomatic Complexity |
| :--- | :--- | :--- | :--- | :--- |
| **Go Production (`.go`)** | `< 350` LOC | `400 – 600` LOC | **`> 600` LOC** | `<= 15` (`> 20` Blocker) |
| **Go Unit Tests (`_test.go`)** | `< 500` LOC | `600 – 900` LOC | **`> 900` LOC** | Split by feature |
| **Rust Production (`.rs`)** | `< 400` LOC | `400 – 600` LOC | **`> 600` LOC** | `<= 15` |
| **Rust Tests (`tests/*.rs`)** | `< 500` LOC | `600 – 900` LOC | **`> 900` LOC** | Split by module |
| **C# / .NET Production (`.cs`)** | `< 350` LOC | `350 – 550` LOC | **`> 550` LOC** | `<= 15` |
| **TS / React Component (`.tsx`)** | `< 200` LOC | `300 – 500` LOC | **`> 500` LOC** | Extract `use*.ts` hooks |
| **TS Business / API (`.ts`)** | `< 300` LOC | `350 – 550` LOC | **`> 550` LOC** | `<= 15` |
| **Browser JS / CSS (`.js`, `.css`)** | `< 350` LOC | `400 – 600` LOC | **`> 600` LOC** | Split by feature |
| **Python (`.py`)** | `< 300` LOC | `400 – 600` LOC | **`> 600` LOC** | `<= 15` |

---

## 2. Pillar Scoring (`0–100`) & Release Gate Rules

Compute each Pillar score starting at `100` and subtracting penalties:
- **`P0 / CRITICAL` finding:** `-25` pts (automatic Pillar `FAIL`, Release Gate `BLOCKED`).
- **`HIGH` finding or coverage `< 75.0%`:** `-15` pts (Pillar `FAIL`).
- **`MEDIUM` finding, God-file `> ceiling`, or coverage `75.0–79.9%`:** `-7` pts (`WARN` if score `70–84`, `FAIL` if `< 70`).
- **`LOW` / Hygiene issue or Warning-zone file:** `-2` pts (`PASS` if `>= 85`).

**Release Gate Verdict:**
- **`PASS`:** All applicable pillars `>= 80` and zero `P0`/`CRITICAL`/`HIGH` blockers.
- **`CONDITIONAL PASS (WARN)`:** Zero `CRITICAL`/`HIGH` blockers, at least one pillar in `70–79`.
- **`BLOCKED (FAIL)`:** Any pillar `< 70` or any `CRITICAL`/`HIGH` blocker (`< 75%` clean coverage, security flaw, inverted dependency, missing core E2E).

---

## 3. Parameterized Parallel Subagent Dispatch Templates (Read-Only)

Replace `<target_path>`, `<detected_stacks>`, and `<audit_json>` before dispatching. Never invent non-existent service names or cross-stack checks.

```markdown
### Track A: Architecture, Shutdown, Contract Parity & God-Files (Read-Only)
Target: `<target_path>` | Active stacks: `<detected_stacks>`.
Use `ngpowers audit` output and loaded stack card(s) from `references/stacks/*.md`.
Verify unidirectional dependency DAG, request context propagation, ordered graceful shutdown,
cross-service/API contract parity, and design file-splitting plans for every God-file.
Do NOT modify any files. Return top findings with `file:///path#L10` links (<= 200 words).

### Track B: Unit Coverage (>= 80% Clean), Concurrency & Test Honesty (Read-Only)
Target: `<target_path>` | Active stacks: `<detected_stacks>`.
Inspect coverage reports (`coverage.out` / `lcov.info` / `coverage.xml`) and `ngpowers test-honesty --full` output.
Flag uncovered critical modules, dishonest assertions, `sleep` waits, host side-effects, and race/socket hazards.
Do NOT modify any files. Return exact coverage gaps and dishonest test locations (<= 200 words).

### Track C: CISO Security, Auth Isolation & Supply Chain (Read-Only)
Target: `<target_path>` | Active stacks: `<detected_stacks>`.
Inspect `ngpowers triage-security auto` and `.ngpowers/security/coverage_ledger.json` (`security-surface --full`).
Apply `ngpowers-security-ciso` across auth/RBAC, IDOR, input bounds, injection/SSRF, secrets, logging, and container/CI hygiene.
Do NOT modify any files. Return verified `P0–P2` findings with attack paths (<= 200 words).

### Track D: Complex Integrations (INT-* -> E2E) & Hot-Path / Load Gaps (HT-*) (Read-Only)
Target: `<target_path>` | Active stacks: `<detected_stacks>`.
Trace cross-service RPCs, async sagas, multi-store writes, and BFF proxies against real E2E/integration specs.
Audit hot paths for lock contention, N+1/loop IO, unbounded concurrency, cache stampede, and missing indexes/load tests.
Do NOT modify any files. Return prioritized E2E and load-testing backlog (<= 200 words).
```

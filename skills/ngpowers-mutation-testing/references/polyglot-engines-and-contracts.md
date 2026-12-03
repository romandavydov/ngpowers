# Polyglot Engines (2026), Test Layers, and Contract Verification

## 1. Recommended Mutation Engines (2026)

MUST NOT build custom AST mutators for languages with mature engines; wrap native tools in shared local/CI scripts.

| Stack | Recommended Engine | Diff / Incremental Mode | Notes |
| :--- | :--- | :--- | :--- |
| **Python (Windows/POSIX, zero-deps)** | `ngpowers mutate` (built-in) | `--diff`, `--staged`, `--since`, `--check-baseline` | Cross-platform (no `os.fork()`), automatic file-to-test mapping |
| **Python (Linux/macOS, pytest)** | `mutmut` (v3+) / `cosmic-ray` | Incremental cache | `mutmut` is unstable on Windows due to POSIX dependencies |
| **TypeScript / JavaScript** | `StrykerJS` | `--incremental`, `--since main` | Ecosystem standard; supports Vitest, Jest, Playwright CT |
| **C# / .NET** | `Stryker.NET` (`dotnet stryker`) | `--since:main`, `--baseline` | Supports per-test coverage and git diff |
| **Rust** | `cargo-mutants` | `--in-diff <patch>` | Fast, clean JSON output, low false-positive rate |
| **Go** | `gremlins` | `--diff` / per-package | Modern replacement for `go-mutesting`, supports coverage filtering |
| **Java / Kotlin** | `PITest` (+ Arcmutate) | Git-diff plugin, history cache | Bytecode-level mutation (very fast) |

## 2. Applicability Matrix by Test Layer

### Unit Tests (Primary Layer — ~90% ROI)
- **Mutate:** Business rules, state machines, parsers, validators, access policies, algorithms, core utilities.
- **Exclude:** DI wiring/configs, migrations, logs, metrics, generated clients/DTOs.
- **Target Mutation Score:** `75–85%` on critical core.

### API E2E / Integration Tests
- **AST mutations:** Only when tests run **in-process** (`httptest`, `TestServer`, `supertest` with transactional rollback) and execute in `< 2s` per test file.
- **Primary API technique — Contract & Payload Mutation:**
  1. **Schema Fuzzing / Property-Based API Testing** (`Schemathesis` for OpenAPI/GraphQL): automatically mutates inputs, boundaries, and types and validates responses against schemas.
  2. **Response / Contract Mutation:** Verify tests fail when the server:
     - returns `200` with a missing required field;
     - changes field type (`"100"` vs `100`) or date format;
     - returns an empty list instead of expected items;
     - violates an enum or error status code (`400` vs `403` vs `404`).
  3. **Fault Injection:** Inject timeouts and `5xx` responses from downstream dependencies to verify resiliency tests (retries, circuit breaker, fallback).

### UI E2E Tests (Playwright / Cypress)
- **Full-frontend AST mutation via UI E2E is an antipattern** (too slow; flaky failures falsely report `KILLED`).
- **Two-layer approach:**
  1. **Component Tests** (Vitest + Testing Library / Playwright Component Testing) -> attach `StrykerJS --incremental`.
  2. **UI E2E (Playwright)** -> validate via **network response mutation** (`page.route`) and periodic targeted fault seeding on critical paths (login, checkout, form persistence).

## 3. Verifying Contract Changes

Source AST mutators do not touch spec files (`.yaml`, `.proto`, `.graphql`, JSON Schema). Enforce a 4-step pipeline on every contract change:

### Step 1. Static Contract Diff (Breaking Changes)
- OpenAPI: `oasdiff breaking base.yaml head.yaml`
- Protobuf: `buf breaking --against '.git#branch=main'`
- GraphQL: `graphql-inspector diff`

### Step 2. Contract / Schema Coverage
Track specification coverage in API tests alongside code coverage:
- Which endpoints (`METHOD + path`) are invoked.
- Which status codes (`200`, `201`, `400`, `401`, `403`, `404`, `409`, `422`) are asserted.
- Which request/response fields (especially newly added ones) are validated by schema and business assertions.

### Step 3. Diff Mutation Around the Contract
When adding a field (e.g., `discount_reason`) or status (`409 Conflict`):
- Diff mutation targets modified **validators, mappers, serializers, and handlers**.
- If an API test only asserts `resp.status_code == 200`, mutating the `discount_reason` mapper **survives** (`SURVIVED`), exposing the untested contract field.

### Step 4. Traceability + Baseline Ratchet
- Link spec scenarios (`service_spec.md` / `*.delta.md`) to tests via `ngpowers traceability` (catches `UNCOVERED` and zero-assert `TAUTOLOGY_WARNING`).
- Pair with `ngpowers mutate --diff` (catches weak assertions such as `assert resp is not None`).
- Key baselines by **module and AST hash**, never line numbers, so spec regeneration does not break history.

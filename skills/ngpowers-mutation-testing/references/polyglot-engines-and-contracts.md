# Polyglot Engines, Test Layers, and Contract Verification

## 1. Recommended Mutation Engines

`ngpowers mutate` natively wraps `python`, `rust`, `go`, `ts`, and `csharp` via `--engine auto|python|rust|go|ts|csharp` and `--dry-run` (using fail-closed `npx --no-install` for TS/JS). MUST NOT build custom AST mutators for languages with mature engines; use external scripts/CI steps only for engines outside the built-in wrapper (e.g., Java/Kotlin `PITest`, POSIX `mutmut`).

| Stack | Recommended Engine | Diff / Incremental Mode | Notes |
| :--- | :--- | :--- | :--- |
| **Python (Windows/POSIX, zero-deps)** | `ngpowers mutate` (built-in) | `--diff`, `--staged`, `--since`, `--check-baseline`, `--no-cache` | Cross-platform (no `os.fork()`), AST test narrowing, built-in polyglot wrapper |
| **Python (POSIX/WSL, pytest)** | `mutmut` (3.8–3.10+) / `cosmic-ray` | Incremental cache | Use `process_isolation = "forkserver"` and `on_dependency_change = "rerun"`; requires POSIX/WSL (no native Windows fork) |
| **TypeScript / JavaScript** | `StrykerJS` (10.x) | Combine `--since <ref>` + `--incremental` (`stryker-incremental.json`) | Supports Vitest 5+ (incl. Browser Mode), Jest (`@playwright/experimental-ct-*` removed in Playwright 1.62); wrapped by `ngpowers mutate --engine ts` via `npx --no-install` |
| **C# / .NET** | `Stryker.NET` (5.x, `dotnet stryker`) | `--since:main`, `--baseline` | Supports Microsoft Testing Platform (MTP) and per-test coverage; wrapped by `ngpowers mutate --engine csharp` |
| **Rust** | `cargo-mutants` (v27.x) | `--in-diff <patch>` | CLI filters (`--file`, `--exclude`) merge with config; supports `#[mutants::exclude_re("...")]`, `--sharding`, `--cargo-test-arg`, auto-skips `#[tokio::test]`/`#[sqlx::test]`; wrapped by `ngpowers mutate --engine rust` (auto-enables `nextest` and `--profile=mutants`) |
| **Go** | `gremlins` (v0.10+) | `--diff <ref>` / `.gremlins.yaml` (`unleash.diff`) | `v0.10.0+` adds `--schemata` (build tests once per run instead of per mutant); opt-in in `ngpowers mutate --engine go` via `--go-schemata`, `go_schemata: true`, or `NGPOWERS_GO_SCHEMATA=1` |
| **Java / Kotlin** | `PITest` (1.30+ / Arcmutate) | Git-diff plugin, history cache | Bytecode-level mutation; requires **Java 17+** runtime (still analyzes older bytecode) with Unix Domain Socket runner plumbing |

## 2. Applicability Matrix by Test Layer

### Unit Tests (Primary Layer — Highest Signal per Runtime)
- **Mutate:** Business rules, state machines, parsers, validators, access policies, algorithms, core utilities.
- **Exclude:** DI wiring/configs, migrations, logs, metrics, generated clients/DTOs.
- **Target Mutation Score:** `75–85%` on mature critical core (`65–70%` ramp-up / `pre-push` default).

### API E2E / Integration Tests
- **AST mutations:** Only when tests run **in-process** (`httptest`, `TestServer`, `supertest` with transactional rollback) and execute in `< 2s` per test file.
- **Primary API technique — Contract & Payload Mutation:**
  1. **Schema Fuzzing / Property-Based API Testing** (`Schemathesis` v4 for OpenAPI/GraphQL): automatically mutates inputs, boundaries, and types and validates responses against schemas. *(v4 notes: timeouts are in **seconds** instead of ms; supports `--baseline` regression gating and automatic sign-up/login flows; legacy cloud `auth`/`upload` commands were removed.)*
  2. **Response / Contract Mutation:** Verify tests fail when the server:
     - returns `200` with a missing required field;
     - changes field type (`"100"` vs `100`) or date format;
     - returns an empty list instead of expected items;
     - violates an enum or error status code (`400` vs `403` vs `404`).
  3. **Fault Injection:** Inject timeouts and `5xx` responses from downstream dependencies to verify resiliency tests (retries, circuit breaker, fallback).

### UI E2E Tests (Playwright / Cypress)
- **Full-frontend AST mutation via UI E2E is an antipattern** (too slow; flaky failures falsely report `KILLED`).
- **Two-layer approach:**
  1. **Component Tests** (Vitest + Testing Library / Vitest Browser Mode; `@playwright/experimental-ct-*` was removed in Playwright 1.62) -> attach `StrykerJS --incremental`.
  2. **UI E2E (Playwright)** -> validate via **network response mutation** (`page.route`) and periodic targeted fault seeding on critical paths (login, checkout, form persistence).

## 3. Verifying Contract Changes

Source AST mutators do not touch spec files (`.yaml`, `.proto`, `.graphql`, JSON Schema). Enforce a 4-step pipeline on every contract change:

### Step 1. Static Contract Diff (Breaking Changes)
- OpenAPI: `oasdiff breaking base.yaml head.yaml` *(v1.46+ normalizes webhook breaking checks with path operations — update legacy webhook ignore-file entries)*
- Protobuf: `buf breaking --against '.git#branch=main'` *(v1.76+ supports Protobuf Edition 2026)*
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
- `ngpowers mutate` keys `.ngpowers/mutation-baseline.json` by **relative file path** (storing SHA-256 `file_hash` as metadata), never by line numbers. Avoid line-number-keyed baselines in external tooling as well.

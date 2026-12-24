# Go Testing Pyramid (`ngpowers-go`)

Reference for structuring deterministic, race-free tests across Go services and libraries.

---

## 1. 4-Tier Go Testing Strategy

### Tier 1: Pure Domain & UseCase Unit Tests (`*_test.go`)
Test domain invariants, FSM transitions, parsers, and usecase orchestration with zero real network or DB dependencies:
- Write deterministic table-driven tests using `t.Run(tc.name, func(t *testing.T) { ... })` and `t.Parallel()` where state is isolated.
- When using `testify`, prefer `require` for preconditions/errors (halts immediately) and `assert` for result field verification.
- Define compact test stubs in `*_test.go` implementing consumer-side interfaces (or `mockery` expecters: enabled by default in v3; `with-expecter: true` only in v2).
- Use `testing/synctest` (Go 1.25+, `synctest.Test` / `synctest.Wait`) to test timers, retries, and concurrent goroutines deterministically instead of `time.Sleep` (flagged by `ngpowers test-honesty` as `GO_HARDCODED_SLEEP`).
- Apply EP/BVA (`0`, `-1`, max limits, empty strings) and cover every valid and forbidden FSM transition.

### Tier 2: In-Process Transport & Contract Tests (`httptest` / `bufconn`)
Test HTTP routers (`chi`, `gin`, `net/http`) and gRPC servers in memory without binding TCP ports:
- Use `httptest.NewRecorder()` / `httptest.NewServer()` or `google.golang.org/grpc/test/bufconn`.
- Assert exact status codes (`200/201`, `400`, `401`, `403`, `404`, `409`, `422`), `Content-Type`, and JSON/Protobuf payload fields.
- Verify context cancellation propagation, request timeouts, and tenant/owner authorization (`BOLA`/`IDOR`).

### Tier 3: Real DB/Broker Integration & Schema Contracts
- Prefer isolated `testcontainers-go` or per-test transactional rollbacks for PostgreSQL/Redis/Kafka queries (`WHERE` clauses, `UNIQUE` conflicts, optimistic locking, `Idempotency-Key` races under `errgroup` / `sync.WaitGroup`).
- When using `sqlmock`, MUST call `require.NoError(t, mock.ExpectationsWereMet())` (enforced by `ngpowers test-honesty`).
- Verify OpenAPI/Protobuf compatibility via `ngpowers validate-api --diff` (`oasdiff` / `buf breaking` / `buf lint`).

### Tier 4: Fuzzing, Property-Based, Concurrency & Mutation Checks
- **Fuzzing & Property Invariants:** Add native `Fuzz*(f *testing.F)` tests (`go test -fuzz=...`) or `rapid` property tests for codecs, parsers, and financial rounding.
- **Race & Order Independence:** Every suite MUST pass `ngpowers triage-go test -race -shuffle=on ./...`.
- **Mutation & Traceability:** Link spec scenarios via `// @scenario: SCN-...` and `// @rev: X.Y.Z`; audit critical logic with `gremlins unleash --diff origin/<base>` (or `ngpowers mutate --engine go --diff`).

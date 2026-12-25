---
name: ngpowers-go
description: 'Go standard for *.go/go.mod services & libraries (layout, consumer interfaces, tests, triage-go). Triggers: golang, go.mod, разработка go, тесты go.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Go Development (`ngpowers-go`)

Engineering standard for server applications, services, modules, and libraries in **Go**.

## Core Resources & Security

- Follow [Effective Go](https://go.dev/doc/effective_go), [Code Review Comments](https://go.dev/wiki/CodeReviewComments), and repo style (`CODESTYLE.md`, `.golangci.yml`).
- For defensive invariants and security reviews, MUST follow [Go security invariants](../../templates/security/go.md).

## Preconditions & Scope Boundaries

Before editing or reviewing Go code, MUST read `go.mod` (Go version and existing dependencies), `.golangci.yml`, and `CODESTYLE.md` if present.

**Delegate specialized work instead of duplicating it here:**
- **`ngpowers-go-optimization`** *(when enabled by profile)*: allocations, `sync.Pool`, escape analysis, hot-path I/O.
- **`ngpowers-pgo-performance`** *(when enabled by profile)*: CPU Profile-Guided Optimization (`-pgo`) builds.
- **`ngpowers-go-security-scanner`** *(when enabled by profile)*: `gosec`, `govulncheck`, and OWASP/CISO SAST scans.
- **`ngpowers-architecture-resilience-audit`** *(when enabled by profile)*: timeouts, jittered retries, circuit breakers, 5-phase graceful shutdown.

**Load references conditionally:**
- Read [references/debugging-and-profiling.md](references/debugging-and-profiling.md) **only when** investigating bugs, data races, or CPU/memory/goroutine leaks.
- Read [references/testing-pyramid.md](references/testing-pyramid.md) **only when** designing integration, contract, fuzz, `synctest`, or mutation test tiers.

## Stack Selection (Read-Before-Assume)

Reuse libraries already declared in `go.mod`. Prefer the standard library before adding new external dependencies:
- **HTTP / RPC:** stdlib `net/http` (Go 1.22+ `ServeMux` routing), or existing `chi`/`gin`/`echo`/`fiber`/`google.golang.org/grpc`.
- **Database:** match `go.mod` (`database/sql`, `pgx`, `sqlc`, `sqlx`, or `gorm`).
- **Logging:** stdlib `log/slog`, or existing `zap`/`zerolog`/internal logger.
- **Config & validation:** existing env loaders (`caarlos0/env`, `cleanenv`, `viper`) and `validator/v10` or explicit `Validate()`.
- **Utilities:** stdlib `slices`, `maps`, `cmp`, and `uuid` (Go 1.27+) over heavy utility deps.
- **Testing:** stdlib `testing`, `testing/synctest` (Go 1.25+), and existing `testify`, `mockery`, or `gomock`.

## Clean Architecture & Package Layout

- `cmd/<app>/main.go`: entrypoint (config, DI wiring, server startup, graceful shutdown).
- `internal/domain` (or `internal/model`): pure models, invariants, domain errors (zero HTTP/gRPC/DB driver deps).
- `internal/usecase` (or `internal/service`): business logic and workflow orchestration.
- `internal/repository` (or `internal/storage`): data access (SQL, Redis, S3).
- `internal/transport` (or `internal/handlers`, `internal/api`): HTTP/gRPC handlers and queue consumers.

## Dependency Injection (Consumer-Side Interfaces)

Define narrow unexported interfaces on the **consumer** side (calling package), not in the implementation package:

```go
type userGetter interface {
	GetUser(ctx context.Context, id string) (User, error)
}

type UserHandler struct{ users userGetter }

func NewUserHandler(users userGetter) *UserHandler { return &UserHandler{users: users} }

func writeJSON(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	if err := json.NewEncoder(w).Encode(v); err != nil {
		slog.Error("encode json response", "err", err)
	}
}

func (h *UserHandler) GetUser(w http.ResponseWriter, r *http.Request) {
	id := strings.TrimSpace(r.PathValue("id"))
	if id == "" {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": "missing user id"})
		return
	}
	user, err := h.users.GetUser(r.Context(), id)
	if err != nil {
		writeJSON(w, http.StatusInternalServerError, map[string]string{"error": "failed to fetch user"})
		return
	}
	writeJSON(w, http.StatusOK, user)
}
```

## Testing (Table-Driven Tests & Mocks)

- Write deterministic table-driven tests (`*_test.go`) using `t.Run(...)`; test helpers MUST call `t.Helper()`.
- All tests MUST be order-independent and pass under `-race -shuffle=on`.
- **`mockery` v3 vs v2:** In `mockery` v3, expecters (`mock.EXPECT()`) are enabled by default and `with-expecter` is removed (keep `with-expecter: true` only in legacy v2 configs, or run `mockery migrate`). Without a generator, define a compact stub struct in `*_test.go`.
- See [references/testing-pyramid.md](references/testing-pyramid.md) for the 4-tier pyramid, `require`/`assert`, `testing/synctest`, `sqlmock`, and `gremlins unleash`.

## Architectural Guardrails & Modern Go Gotchas

- **Context & errors:** Pass `ctx context.Context` as the first parameter and never store it in structs. Keep error strings lowercase without trailing punctuation; wrap with `fmt.Errorf("fetch user %s: %w", id, err)` and inspect via `errors.Is` / `errors.As`.
- **Idioms & size:** Use `any` instead of `interface{}` and prefer `var s []T` over `[]T{}` for empty slices. Keep production files within **300–400 lines** (excluding `*_test.go`). Keep handler packages flat, split God handlers by domain, and wire routes in `routes.go`/`server.go`/`main.go`.
- **Go 1.27 `encoding/json/v2` default:** `nil` slices/maps marshal as `[]`/`{}` (not `null`), field matching is strictly case-sensitive, and duplicate keys or invalid UTF-8 fail unmarshaling (temporary rollback: `GOEXPERIMENT=nojsonv2` or `DefaultOptionsV1`).
- **Filesystem & supply chain:** Use `os.OpenRoot` (`os.Root`, Go 1.24+) for untrusted paths. Audit untrusted `#cgo`/`.syso` build directives and check compiled stdlib toolchain versions (`go version -m`) alongside `govulncheck`.
- **`golangci-lint` v2 & `go fix`:** v2 configs require `version: "2"` with a dedicated `formatters` section (`golangci-lint fmt`; migrate v1 via `golangci-lint migrate`). Use `go fix` modernizers when upgrading Go versions.

## Verification, Fail-Closed & Output Contract

Run checks via NGPowers triage wrappers:
- **Build:** `ngpowers triage-go build`
- **Lint:** `ngpowers triage-go lint`
- **Tests:** `ngpowers triage-go test`
- **Tests with coverage:** `ngpowers triage-go test --with-coverage`
- **Race & shuffle:** `ngpowers triage-go test -- -race -shuffle=on ./...` *(canonical form matching CLI help; wrapper also accepts flags without `--`)*

**Actual `triage-go` output:**
- Exit `0`: `{"status": "success"}`.
- Exit `1`: JSON `{"status": "failed", "error_count": N, "errors": [...]}` with up to the first 3 `{file, line, message}` entries (data races are surfaced first), followed by a `--- ERROR SUMMARY ---` text block.

**Lint suppression (`//nolint`):**
- MUST NOT write bare `//nolint`; always specify linter and reason: `//nolint:gosec // reason`.

**Fail-Closed & Verify-Before-Claim:**
- If `go.mod` is missing or a required tool (`go`, `golangci-lint`, `dlv`, `gremlins`) is absent or exits non-zero, **STOP** and report the exact command and error. MUST NOT claim build/lint/race passed without executing them.

**Output Contract:**
- Summarize modified files, exact verification commands executed (`build`, `lint`, `test -race`) with pass/fail status, and any skipped checks or blockers.

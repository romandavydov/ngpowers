---
name: ngpowers-go
description: 'Go development standard for services, modules, and libraries (Clean Architecture, consumer interfaces, table-driven tests, triage). Triggers: go, golang, microservice.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Go Development (`ngpowers-go`)

Engineering standard for server applications, microservices, and libraries in **Go**.

## Core Resources

Follow [Effective Go](https://go.dev/doc/effective_go) and the repository's existing style (`CODESTYLE.md`, `.golangci.yml`).
For security audits and defensive invariants, consult [Go security invariants](../../templates/security/go.md).

## Performance, Debugging & Optimization

For latency-critical paths, leaks, or bottleneck investigations:
- **Debugging & Profiling:** See [references/debugging-and-profiling.md](references/debugging-and-profiling.md) (`pprof`, `-race`, `dlv`, goroutine leaks, memory delta).
- **`ngpowers-go-optimization`** *(when enabled by profile)*: Memory management, concurrency, and efficient I/O patterns.
- **`ngpowers-pgo-performance`** *(when enabled by profile)*: Profile-Guided Optimization (PGO) to cut CPU and memory usage.

MUST benchmark and profile (`pprof`) before introducing complex optimizations.

## Stack Selection (Read-Before-Assume)

Before writing code, MUST inspect `go.mod` and reuse existing repository libraries:
- **HTTP / RPC transport:** stdlib `net/http` (Go 1.22+ ServeMux), `chi`, `gin`, `echo`, `fiber`, or `google.golang.org/grpc`.
- **Database access:** `database/sql`, `pgx`, `sqlc`, `sqlx`, or `gorm` — match the existing project.
- **Logging:** stdlib `log/slog`, `uber-go/zap`, `rs/zerolog`, or the project's internal logger.
- **Config & validation:** env loaders (`caarlos0/env`, `cleanenv`, `viper`) and struct validation (`go-playground/validator/v10` or explicit `Validate()`).
- **Utilities:** Avoid heavy utility libraries when stdlib `slices`, `maps`, and `cmp` suffice.
- **Testing:** stdlib `testing`, `stretchr/testify/require` (if present in `go.mod`), mock generators (`mockery`, `gomock`), or compact functional stubs.

## Clean Architecture & Package Layout

Standard microservice/application layout:
- `cmd/<app>/main.go`: Entrypoint (config init, DI wiring, server startup, graceful shutdown).
- `internal/domain` (or `internal/model`): Pure domain models, invariants, and domain errors (zero HTTP/gRPC/DB driver dependencies).
- `internal/usecase` (or `internal/service`): Business logic and workflow orchestration.
- `internal/repository` (or `internal/storage`): Data access layer (SQL, Redis, S3).
- `internal/transport` (or `internal/handlers`, `internal/api`): HTTP/gRPC handlers and queue consumers.

## Coding Standards & Best Practices

### Dependency Injection (Consumer-Side Interfaces)
Define narrow unexported interfaces on the **consumer** side (the calling package), not the implementation package:

```go
package api

import (
	"context"
	"encoding/json"
	"net/http"
)

type User struct {
	ID   string `json:"id"`
	Name string `json:"name"`
}

type userGetter interface {
	GetUser(ctx context.Context, id string) (User, error)
}

type UserHandler struct {
	users userGetter
}

func NewUserHandler(users userGetter) *UserHandler {
	return &UserHandler{users: users}
}

func (h *UserHandler) GetUser(w http.ResponseWriter, r *http.Request) {
	id := r.URL.Query().Get("id")
	user, err := h.users.GetUser(r.Context(), id)
	if err != nil {
		http.Error(w, `{"error":"failed to fetch user"}`, http.StatusInternalServerError)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(user)
}
```

### Testing (Table-Driven Tests & Mocks)
- See [references/testing-pyramid.md](references/testing-pyramid.md) for the 4-tier Go testing pyramid (`unit`, `httptest`/`bufconn`, `testcontainers`, `fuzz`/`gremlins`).
- Write deterministic table-driven tests (`*_test.go`) using `t.Run(...)`.
- When using `testify`, prefer `require` for preconditions (halts immediately, preventing `nil` dereference panics) and `assert` for result field checks.
- When `mockery` (`with-expecter: true`) is configured, use typed `mock.EXPECT()`. Without a generator, define a compact stub struct directly in `*_test.go` implementing the consumer interface.
- All tests MUST be order-independent and pass under `-race -shuffle=on`. Test helpers MUST call `t.Helper()`.

### Architectural Guardrails & Code Hygiene
- Naming: `req` for requests, `res`/`resp` for responses, `ctx context.Context` as the first function parameter.
- Use `any` instead of `interface{}`.
- MUST wrap errors with context via `fmt.Errorf("fetch user %s: %w", id, err)` and inspect via `errors.Is` / `errors.As`.
- **File size limit:** Keep production files within **300–400 lines**. Decompose large files by domain responsibility.
- **Handler design:**
  - Keep the handler package flat to prevent circular imports.
  - Split God handlers into focused domain handlers accepting only required constructor dependencies.
  - Place route wiring at router initialization (`routes.go` / `server.go` / `main.go`).

---

## Verification, Testing & Linting

Run checks via NGPowers triage wrappers to keep context concise:

- **Build:** `ngpowers triage-go build` *(replaces raw `go build`)*
- **Lint:** `ngpowers triage-go lint` *(replaces `golangci-lint run`)*
- **Tests:** `ngpowers triage-go test` *(replaces `go test`)*

Wrappers filter noise and emit compact JSON with the top 3 critical errors (`file -> line -> description`), or `{"status": "success"}` (exit code 0).

Pass extra flags after `--`:
`ngpowers triage-go test -- -race -shuffle=on ./...`

**Lint suppression (`//nolint`):**
- Use `//nolint` only as a last resort; fix root causes first.
- MUST NOT write bare `//nolint` — always specify the linter and reason: `//nolint:gosec // reason`.

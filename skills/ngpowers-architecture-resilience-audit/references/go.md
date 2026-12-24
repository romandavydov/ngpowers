# Go Resilience Audit Reference (`go`)

Load this reference **only** when `go.mod` or `.go` files are in the audit scope.

## 1. Context Propagation, DB Drivers & `singleflight`
- **Database context APIs:**
  - GORM: `db.WithContext(ctx)`
  - `database/sql` / `sqlx`: `QueryContext`, `ExecContext`, `GetContext`, `SelectContext`
  - `pgx`: `Query(ctx, ...)`, `Exec(ctx, ...)`, `QueryRow(ctx, ...)`
  - Flag `context.Background()` / `context.TODO()` inside handlers or usecases (`ARCH-CTX-BG`).
- **HTTP clients:** Verify `http.NewRequestWithContext(ctx, ...)` and bounded `http.Client.Timeout` or transport timeouts; reject unbounded `http.Get`, `http.Post`, and `http.DefaultClient` calls.
- **`golang.org/x/sync/singleflight`** *(exposes `Do`, `DoChan`, `Forget` only — no `singleflight.WithoutCancel` method)*:
  - When detaching caller cancellation to avoid aborting shared work, **MUST** re-attach a bounded deadline:
    ```go
    execCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 3*time.Second)
    defer cancel()
    ```
  - When calling `DoChan` with `select { case <-ctx.Done(): ... case res := <-ch: ... }`, place `context.WithTimeout` + `defer cancel()` **inside** the `fn` closure so the caller returning early does not cancel the shared execution or leak the timer.

## 2. Server Timeouts & Go 1.26+ Error Classification
- Verify `http.Server` sets explicit `ReadHeaderTimeout`, `ReadTimeout`, `WriteTimeout`, and `IdleTimeout`, and request handlers guard bodies with `http.MaxBytesReader`.
- On **Go 1.26+**, prefer generic `errors.AsType[E](err)` over pointer-based `errors.As` when classifying transient network/timeout errors for retry and circuit-breaker predicates.

## 3. Circuit Breakers, Retry Budgets & Adaptive Limiting
- Respect existing `go.mod` dependencies (`github.com/sony/gobreaker/v2`, `github.com/failsafe-go/failsafe-go`, gRPC service config `retryThrottling`); do **not** mandate a new vendor library solely for style.
- Check `gobreaker/v2` configuration: `IsSuccessful` excludes expected 4xx/domain errors, `MaxRequests` bounds `Half-Open` probes, and `Timeout` / `ReadyToTrip` thresholds are non-zero and bounded.
- On high fan-out clients, verify retry budgets (`retryThrottling` in gRPC or `failsafe-go` budget policy) and adaptive concurrency / load shedding.

## 4. Producer-Safe NATS / JetStream & Outbox Teardown
- Use a single signal trap: `ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM); defer stop()` (`ARCH-DUPLICATE-SIGNAL-TRAP`).
- Create a **fresh bounded** shutdown context: `shutdownCtx, cancel := context.WithTimeout(context.Background(), budget); defer cancel()` (never pass the already-cancelled signal `ctx`).
- Verify exact sequence:
  1. `isReady.Store(false)` (`SetReady(false)`) plus Kubernetes native `preStop: { sleep: { seconds: N } }` (distroless-safe; avoid `exec: ["sh", "-c", "sleep ..."]`).
  2. `srv.Shutdown(shutdownCtx)` / `grpcServer.GracefulStop()` to stop ingress and finish in-flight requests.
  3. JetStream `consumeCtx.Drain()` (prefer over abrupt `Stop()` to process locally buffered messages), then cancel background workers, `time.NewTicker` loops (`ARCH-DETACHED-TICKER`), Outbox relays, and batch flushers (`workerCancel(); wg.Wait()`).
  4. Core NATS `nc.Drain()` **strictly after** Outbox/producer workers exit (never abrupt `nc.Close()` — `ARCH-NATS-NO-DRAIN`), then OpenTelemetry `TracerProvider` / `MeterProvider` `Shutdown(shutdownCtx)`.
  5. Close `sqlDB.Close()`, `pgxpool.Close()`, and Redis pools **strictly last**.

## 5. Deterministic Concurrency Testing & Leak Diagnostics (Go 1.27+)
- Run `ngpowers triage-go test -- -race -shuffle=on ./...` when verifying fixes or active test suites.
- On **Go 1.25+ / 1.27+**, prefer `testing/synctest` (and Go 1.27 `httptest.NewTestServer` fake network inside `synctest.Test`) to test timeouts, retries, and graceful shutdown deterministically without `time.Sleep`.
- On **Go 1.27+**, use the GA `goroutineleak` profile in `runtime/pprof` to verify background workers and tickers exit cleanly on shutdown.

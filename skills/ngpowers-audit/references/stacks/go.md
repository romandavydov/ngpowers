# Go Stack Audit Card (`go`)

Apply when `go` is present in `detected_stacks`.

---

## 1. Pillar 1: Three-Tier Coverage (`>= 80%`), `t.Parallel()` & Zero Firewall Popups

### 1.1 Three-Tier Coverage Calculation (`coverage.out`)
1. **Raw Total:** Unfiltered `go tool cover -func=coverage.out`.
2. **Internal Coverage:** Statements under `internal/...` excluding mocks.
3. **Clean Production Coverage (Primary Gate `>= 80.0%`, Target `82–85%+`):**
   - Excludes `cmd/`, `main.go`, `mocks/`, `*_mock*.go`, `*.pb.go`, `*_gen.go`, `testutil/`.
   - Computed over blocks where `count > 0` divided by total `numStmt` in clean prod files.

### 1.2 Concurrency & Test Honesty
- Independent `Test*` functions and table-driven `t.Run` subtests MUST call `t.Parallel()` (except `t.Setenv` or process-global mutation) and pass `ngpowers triage-go test --with-coverage -- -race -shuffle=on ./...` (writes `.ngpowers/cache/coverage/coverage.out`, auto-discovered by `ngpowers audit`).
- Zero `time.Sleep` in `*_test.go` (use channels, `WaitGroup`, `require.Eventually`, or mock clocks).
- Zero `defer func() { _ = recover() }()` panic swallowing.
- Every `t.Run` MUST assert real outcomes (`require`/`assert`) and check mock expectations (`ExpectationsWereMet()`, `AssertExpectations(t)`).

### 1.3 Zero Firewall Popups (`TEST-FIREWALL-BIND`)
- Prefer zero OS sockets (`httptest.NewRecorder()`, custom `http.RoundTripper`, or framework in-process helpers such as Fiber `app.Test(req)` / `nats.InProcessServer` *when using Fiber/NATS*).
- When a real listener is needed, bind strictly to `127.0.0.1:0` — never `:8080`, `:0`, `0.0.0.0:0`, or `[::]:0`.
- Service `Run()`/`ListenAndServe()` called in unit tests MUST prefix `127.0.0.1` when `flag.Lookup("test.v") != nil`.

---

## 2. Pillar 2: Clean Architecture, 5-Stage Shutdown & Contract Parity

### 2.1 Dependency Rule
`cmd/<app>` -> `internal/transport|handlers|delivery` -> `internal/usecase|service` -> `internal/repository|storage` -> `internal/domain|model` (pure entities & interfaces, zero ORM/HTTP imports).

### 2.2 Honest 5-Stage Graceful Shutdown
1. `SetReady(false)` (readiness probe unhealthy).
2. Stop ingress (`httpServer.Shutdown(ctx)` / `grpcServer.GracefulStop()`).
3. Drain message broker subscriptions (`nc.Drain()`, never abrupt `nc.Close()`, *when using NATS*).
4. Cancel `workerCtx` for tickers/relays/flushers and await `wg.Wait()` with bounded timeout.
5. Close DB pools (`sqlDB.Close()`, Redis/cache) and telemetry exporters strictly last.
- Flag: `ARCH-DETACHED-TICKER`, `ARCH-SHUTDOWN-ORDER-INVERSION`, `ARCH-NATS-NO-DRAIN`, `ARCH-DUPLICATE-SIGNAL-TRAP`, and `context.Background()` inside handlers/usecases (`context.WithoutCancel` allowed inside `singleflight.Do`).

### 2.3 Contract Parity & Idempotency
- Verify producer vs consumer payload keys and subjects match.
- Mutating broker consumers MUST enforce idempotency (`processed_events`, `ON CONFLICT DO NOTHING`, or state-transition `WHERE` predicates).

---

## 3. Pillar 3–6: God-Files, CISO & Hot-Path (`HT-*`) Checks

- **God-file ceiling:** `.go` prod files `<= 400` LOC optimal, `> 600` LOC blocker; `_test.go` `<= 600` optimal, `> 900` blocker. Split monolithic handlers/repositories by domain aggregate (`handlers_orders.go`, `repo_users.go`).
- **CISO (`templates/security/go.md`):**
  - Run `ngpowers triage-security gosec --dir "<target_path>"` (taint engine `v2.23+`: `G124` cookies, `G708` SSTI, `G709` deser, `G101` AWS temp keys, `G404` `math/rand`) and `ngpowers triage-security govulncheck --dir "<target_path>"`.
  - Check compiled Go toolchain version (`go version -m`) because newly patched stdlib CVEs can lag briefly in `vulndb`.
  - Strict JWT `alg` allowlist (no `HS256` fallback on asymmetric keys); fail-closed RBAC; `slices.Clone()` on cached permission slices; explicit dev allowlist (`APP_ENV == "development" || APP_ENV == "test"`, never `!= "production"`).
  - `http.MaxBytesReader` on request bodies; SQL `LIMIT` caps; parameterized SQL; `crypto/rand` for tokens; structured `slog`/`zap` logging. *(Conditional: `\x00` sanitization before PostgreSQL batch inserts; `gormlogger.Warn`, never `Silent`, when using GORM.)*
- **Hot-path (`HT-*`) & Integrations (`INT-*`):**
  - Flag external HTTP/RPC calls while holding `SELECT ... FOR UPDATE`, DB/RPC calls inside `for` loops (N+1), unbounded `go func()` per request, missing `singleflight` / negative caching, and missing composite SQL indexes or `.down.sql` rollbacks.
  - Cross-check `INT-SYNC-FANOUT`, `INT-ASYNC-SAGA`, `INT-POLYGLOT-STORAGE`, and `HT-*` paths against integration/E2E and load (`k6`) suites.

# Go Debugging, Profiling & Race Diagnostics

Practical workflow for isolating bugs, goroutine/memory leaks, and concurrency races in Go services and libraries.

---

## 1. Triage & Minimal Reproducible Test (MRE)

1. Capture service runtime signals before editing code (when running under Docker; otherwise use `kubectl logs`, `journalctl`, or the service's observability stack):
   ```bash
   docker logs --tail=500 <service-name>
   docker stats --no-stream <service-name>
   ```
2. Write an isolated deterministic regression test (`TestReproduceIssue`) with `context.WithTimeout` (or `testing/synctest` for timers) that reliably fails before applying any fix.
3. Run the race detector against the failing package:
   ```bash
   ngpowers triage-go test -race -v -run TestReproduceIssue ./...
   ```

---

## 2. `pprof` Profiling (CPU, Heap, Goroutines, Leaks, Mutex)

Expose `net/http/pprof` strictly on loopback or an internal admin port using a dedicated `http.NewServeMux()` with explicit timeouts per `GO-SEC-10` (never `http.DefaultServeMux` or public ingress):

```bash
curl -fsS --max-time 15 http://127.0.0.1:6060/debug/pprof/heap > heap.prof
go tool pprof -top heap.prof
curl -fsS --max-time 45 "http://127.0.0.1:6060/debug/pprof/profile?seconds=30" > cpu.prof
go tool pprof -top cpu.prof
curl -fsS --max-time 15 "http://127.0.0.1:6060/debug/pprof/goroutine?debug=2" > goroutines.txt
```

**Goroutine Leak Profile (Go 1.27+ GA):**
```bash
curl -fsS --max-time 15 http://127.0.0.1:6060/debug/pprof/goroutineleak > leak.prof
go tool pprof -top leak.prof
```
- Detects goroutines permanently blocked on unreachable channels, `sync.Mutex`, or `sync.Cond` (not raw network/syscall I/O). Programmatically: `pprof.Lookup("goroutineleak")` (returns `nil` on Go < 1.27).
- Compare `inuse_space` vs `alloc_space` to distinguish true leaks from short-lived GC pressure.
- Inspect `goroutines.txt` for blocked channels (`chan receive`, `chan send`, `select`) missing `ctx.Done()` exits.
- **Redaction guardrail:** MUST NOT paste raw `heap.prof`, `goroutines.txt`, or unredacted logs containing tokens, secrets, or PII into chat, tickets, or commits.

---

## 3. Diagnostic Code Snippets

### Memory Delta Wrapper (`runtime.ReadMemStats`)
*Local debug/test only — MUST NOT run on production hot paths (`runtime.GC()` and `ReadMemStats` trigger stop-the-world pauses).*
```go
func measureAllocDelta(log *slog.Logger, fn func() error) error {
	var before, after runtime.MemStats
	runtime.GC()
	runtime.ReadMemStats(&before)

	if err := fn(); err != nil {
		return err
	}

	runtime.GC()
	runtime.ReadMemStats(&after)
	log.Debug("memory delta",
		"alloc_before_mb", before.Alloc/1024/1024,
		"alloc_after_mb", after.Alloc/1024/1024,
		"total_alloc_delta_kb", (after.TotalAlloc-before.TotalAlloc)/1024,
	)
	return nil
}
```

### Panic & Goroutine Dump Guard (Internal Workers)
```go
defer func() {
	if r := recover(); r != nil {
		slog.Error("worker panic recovered",
			"panic", r,
			"goroutines", runtime.NumGoroutine(),
		)
		if p := pprof.Lookup("goroutine"); p != nil {
			if err := p.WriteTo(os.Stderr, 1); err != nil {
				slog.Error("write goroutine dump failed", "err", err)
			}
		}
	}
}()
```

### Headless Delve (`dlv`) & In-Memory Integration Diagnostics
- **Delve:** `dlv debug ./cmd/<app> --headless --listen=127.0.0.1:2345 --api-version=2` *(if `dlv` is not installed, stop and report the missing binary).*
- **In-memory transport tests:** Prefer `httptest.NewRecorder()` / `bufconn` or in-process pipes (`127.0.0.1:0` only when a TCP socket is unavoidable; never bind `0.0.0.0` or `:0` in unit tests). When using NATS, start `server.NewServer(&server.Options{DontListen: true})` and connect via `nats.Connect("", nats.InProcessServer(srv))`.
- **Trace correlation:** Propagate `trace_id` from OpenTelemetry spans (`span.SpanContext().TraceID().String()`) into structured `slog` attributes on error returns.

---

## 4. Pre-Close Bug Verification Checklist

1. Regression test reproduces the issue and passes via `ngpowers triage-go test -race -shuffle=on ./...`.
2. Zero leaked goroutines (`goroutineleak` profile empty on Go 1.27+, or `runtime.NumGoroutine()` returns to baseline after shutdown).
3. Temporary `.prof` / `goroutines.txt` dumps are deleted and no unredacted secrets/PII are staged or posted.
4. Structured error logs include operation context and correlation `trace_id`.

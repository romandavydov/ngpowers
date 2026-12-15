# Go Debugging, Profiling & Race Diagnostics

Practical workflow for isolating bugs, goroutine/memory leaks, and concurrency races in Go services and libraries.

---

## 1. Triage & Minimal Reproducible Test (MRE)

1. Capture service runtime signals before editing code:
   ```bash
   docker logs --tail=500 <service-name>
   docker stats --no-stream <service-name>
   ```
2. Write an isolated deterministic regression test (`TestReproduceIssue`) with `context.WithTimeout` that reliably fails on the bug before applying any fix.
3. Run the race detector against the failing package:
   ```bash
   ngpowers triage-go test -- -race -v -run TestReproduceIssue ./...
   ```

---

## 2. `pprof` Profiling (CPU, Heap, Goroutines, Mutex)

Expose `net/http/pprof` strictly on loopback or an internal observability port (never on public ingress):

```bash
curl -s http://127.0.0.1:6060/debug/pprof/heap > heap.prof
go tool pprof -top heap.prof
go tool pprof http://127.0.0.1:6060/debug/pprof/profile?seconds=30
curl -s "http://127.0.0.1:6060/debug/pprof/goroutine?debug=2" > goroutines.txt
```

- Compare `inuse_space` vs `alloc_space` to distinguish true leaks from short-lived GC pressure.
- Inspect `goroutines.txt` for blocked channels (`chan receive`, `chan send`, `select`) missing `ctx.Done()` exits.

---

## 3. Diagnostic Code Snippets

### Memory Delta Wrapper (`runtime.ReadMemStats`)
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
		_ = pprof.Lookup("goroutine").WriteTo(os.Stderr, 1)
	}
}()
```

### Headless Delve (`dlv`) & In-Memory Integration Diagnostics
- **Delve:** `dlv debug ./cmd/app --headless --listen=127.0.0.1:2345 --api-version=2`
- **In-memory HTTP / NATS tests:** Use `httptest.NewRecorder()` or `nats.InProcessServer(ns)` with `DontListen: true` (`127.0.0.1:0` strictly when a TCP socket is unavoidable; never bind `0.0.0.0` or `:0` in unit tests).
- **Trace correlation:** Propagate `trace_id` from OpenTelemetry spans (`span.SpanContext().TraceID().String()`) into structured `slog` attributes on every error return.

---

## 4. Pre-Close Bug Verification Checklist

1. Regression test reproduces the issue and passes under `go test -race -shuffle=on`.
2. Zero leaked goroutines (`runtime.NumGoroutine()` returns to baseline after shutdown).
3. Temporary `.prof` / `goroutines.txt` dumps are removed before commit.
4. Structured error logs include operation context and correlation `trace_id`.

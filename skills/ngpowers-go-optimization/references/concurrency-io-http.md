# Concurrency, I/O & `net/http` Optimization

Load this reference when profiling confirms lock contention, unbounded goroutines, syscall overhead, or HTTP connection churn.

## 1. Bounded Concurrency

NEVER spawn unbounded goroutines per request or slice item under load.

### Preferred: `errgroup.Group.SetLimit`
```go
g, ctx := errgroup.WithContext(parentCtx)
g.SetLimit(maxWorkers)

for _, item := range items {
	g.Go(func() error {
		return processItem(ctx, item)
	})
}
if err := g.Wait(); err != nil {
	return err
}
```
*(Go 1.22+ gives each loop iteration its own `item` variable; capture explicitly on Go <= 1.21.)*

### Alternative: Bounded Semaphore
Use a buffered channel (`sem := make(chan struct{}, limit)`) with `select` on `ctx.Done()` when you need non-`errgroup` error aggregation.

### When a Fixed Worker Pool Is Justified
Choose a persistent channel-backed worker pool **only** when `benchstat` confirms measurable gains from reusing expensive per-worker state (e.g., dedicated parser/scratch buffers or pinned connections). Idle worker goroutines retain stack memory and add scheduler/queue overhead.

## 2. Synchronization & Lock Contention

- **Typed atomics (`sync/atomic`):** Prefer `atomic.Int64`, `atomic.Bool`, and `atomic.Pointer[T]` for counters, flags, and hot read-only config snapshots instead of `sync.Mutex`.
- **Lazy init (`sync.Once` / `sync.OnceValue`):** Defer expensive one-time setup until first use.
- **Shrink critical sections:** Prepare data and perform I/O outside locks; hold mutexes only for the state transition itself.
- **Sharded maps & `sync.Map`:** When `-mutexprofile` confirms contention on a single `map` + `sync.RWMutex`, benchmark either sharding by key hash across `N` buckets or Go 1.24+'s rewritten `sync.Map` (for read-mostly / disjoint-key workloads).

## 3. Buffered I/O & Batching

- **Buffered reads/writes:** Wrap `io.Reader` / `io.Writer` in `bufio.NewReaderSize` / `bufio.NewWriterSize` on syscall-heavy loops to amortize kernel transitions.
- **Always check `Flush()`:** Never ignore the error returned by `bw.Flush()`.
- **Batching:** Coalesce frequent small DB/network calls into batched queries or pipelined writes to cut round-trip latency and lock pressure.

## 4. Safe, High-Throughput `net/http` Templates

### Server (`http.Server`) — `GO-SEC-10`
NEVER use bare `http.ListenAndServe` without timeouts. Always set `ReadHeaderTimeout` to mitigate Slowloris (`CWE-400`).

```go
srv := &http.Server{
	Addr:              ":8080",
	Handler:           mux,
	ReadHeaderTimeout: 5 * time.Second,  // required against Slowloris (GO-SEC-10)
	ReadTimeout:       15 * time.Second,
	WriteTimeout:      15 * time.Second,
	IdleTimeout:       60 * time.Second,
}
```

### Client & Transport Pooling — `GO-SEC-07`
Go's `http.DefaultTransport` sets **`MaxIdleConnsPerHost: 2`**, causing severe TCP/TLS handshake churn and `TIME_WAIT` buildup against a single high-QPS upstream. Create and reuse a singleton `http.Client` (both `Client` and `Transport` are safe for concurrent use):

```go
dialer := &net.Dialer{
	Timeout:   5 * time.Second,
	KeepAlive: 30 * time.Second,
	// For user-supplied URLs (GO-SEC-07): set Control to block private/loopback/IMDS IPs.
}

transport := &http.Transport{
	DialContext:         dialer.DialContext,
	TLSHandshakeTimeout: 5 * time.Second,
	MaxIdleConns:        200,
	MaxIdleConnsPerHost: 100, // overrides Go default of 2
	MaxConnsPerHost:     200,
	IdleConnTimeout:     90 * time.Second,
}

client := &http.Client{
	Transport: transport,
	Timeout:   10 * time.Second,
}
```

### Keep-Alive Reuse Hygiene
To return an HTTP/1.1 connection to the idle pool, drain and close `resp.Body` on every response:

```go
defer func() {
	_, _ = io.Copy(io.Discard, io.LimitReader(resp.Body, 64*1024))
	_ = resp.Body.Close()
}()
```

- For unbounded or untrusted responses, cap drain size (as above with `io.LimitReader`) to avoid turning a malicious upstream body into a CPU/bandwidth sink.
- NEVER instantiate `http.Client` inside per-request handlers, and NEVER use `http.DefaultClient` for user-supplied URLs (`GO-SEC-07`).
- For retries with exponential backoff/jitter, circuit breakers, idempotency, and 5-phase graceful shutdown, delegate to `ngpowers-architecture-resilience-audit` *(when enabled by profile)*.

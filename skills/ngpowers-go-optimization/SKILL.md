---
name: ngpowers-go-optimization
description: 'Practical Go performance optimization patterns (memory, allocations, concurrency, I/O, networking, compiler flags) based on goperf.dev. Triggers: go perf, go allocations, оптимизация go, аллокации.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Go Performance Optimization (`ngpowers-go-optimization`)

Production optimization patterns for memory, concurrency, and latency bottlenecks in Go, grounded in [goperf.dev](https://goperf.dev/). Target simple, predictable code that stays fast under traffic spikes — never clever hacks.

## 1. Memory Management & Allocation Efficiency
Reducing allocation frequency improves CPU cache locality and lowers GC pressure.

- **Object pooling (`sync.Pool`):** Reuse buffers and byte slices across calls:
  ```go
  var bufPool = sync.Pool{
      New: func() any {
          return new(bytes.Buffer)
      },
  }

  func process(data []byte) {
      buf := bufPool.Get().(*bytes.Buffer)
      buf.Reset()
      defer bufPool.Put(buf)
      buf.Write(data)
  }
  ```
- **Preallocation:** Always size slices and maps when capacity is known (`make([]T, 0, capacity)`) to prevent repeated growth and copying.
- **Struct field alignment:** Order fields from largest to smallest (or group by size) to minimize padding bytes and improve cache-line utilization.
- **Avoid interface boxing:** Eliminate hidden heap allocations from converting concrete types to `interface{}` / `any` on hot paths.
- **Zero-copy slicing:** Reuse backing buffers via sub-slices (`buf[x:y]`) and streaming readers/writers instead of copying payloads.
- **Escape analysis (`-gcflags="-m"`):** Inspect heap escapes. Keep short-lived values on the stack by passing by value when pointers force heap allocation.

## 2. Concurrency & Synchronization
Start simple; optimize synchronization only when profiling confirms contention.

- **Worker pools:** MUST NOT spawn unbounded goroutines under load. Cap concurrency with fixed-size channel-backed worker pools.
- **Atomics (`sync/atomic`):** Use atomic operations for simple counters and status flags instead of `sync.Mutex`.
- **Lazy init (`sync.Once`):** Defer expensive initialization (connections, heavy structs) until first use.
- **Context propagation:** Pass `context.Context` for deadlines and cancellation to prevent goroutine leaks on client disconnect.
- **Reduce lock contention:** Shard hot mutex-protected maps into an array of buckets, each with its own mutex.

## 3. I/O Optimization
Minimize syscall overhead and increase throughput.

- **Buffered I/O:** Use `bufio.Reader` and `bufio.Writer`. MUST NOT perform unbuffered I/O on hot paths (each syscall switches to kernel mode).
- **Batching:** Coalesce small network/DB operations into batched calls to amortize round-trip latency.

## 4. High-Performance Networking
- **Connection pooling:** Reuse connections by tuning `MaxIdleConns` and `MaxIdleConnsPerHost` on `net/http.Transport`.
- **Explicit timeouts:** MUST NOT use default HTTP clients or servers without setting `ReadTimeout`, `WriteTimeout`, and `IdleTimeout`.

## 5. Compiler-Level Optimization
- **Build flags:** Use `-m` for escape analysis and `-l` to inspect/tune inlining.
- **Profile-Guided Optimization (PGO):** Collect production CPU profiles and compile with `-pgo=auto` (see `ngpowers-pgo-performance` when enabled by profile).

## When to Optimize
> "No folklore. No 'best practices' without concrete numbers."

Write clear code first, then measure with `pprof` (CPU, heap, block, mutex profiles) and benchmarks (`go test -bench . -benchmem`). Apply optimizations only where measured gains justify the added complexity.

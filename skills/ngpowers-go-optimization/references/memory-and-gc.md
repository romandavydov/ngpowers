# Memory Management, Pooling & GC Tuning

Load this reference when profiling points to heap allocations, GC pressure, slice retention, or struct padding.

## 1. Safe `sync.Pool` Patterns

### `*bytes.Buffer` with `maxCap` Drop-Guard
Without a capacity cap, one oversized payload permanently expands pooled backing arrays and drives OOM crashes.

```go
const maxPooledBufCap = 64 * 1024 // 64 KiB

var bufPool = sync.Pool{
	New: func() any {
		return new(bytes.Buffer)
	},
}

func acquireBuffer() *bytes.Buffer {
	buf := bufPool.Get().(*bytes.Buffer)
	buf.Reset()
	return buf
}

func releaseBuffer(buf *bytes.Buffer) {
	if buf.Cap() > maxPooledBufCap {
		return // drop oversized buffer so GC can reclaim it
	}
	buf.Reset()
	bufPool.Put(buf)
}
```

### `*[]byte` Pointer Pooling (`SA6002`)
`sync.Pool.Put(any)` boxes non-pointer values. A slice header is 24 bytes (on 64-bit), so storing raw `[]byte` allocates on every `Put` (`staticcheck SA6002`). Always pool `*[]byte`:

```go
const maxPooledSliceCap = 64 * 1024

var slicePool = sync.Pool{
	New: func() any {
		b := make([]byte, 0, 4096)
		return &b
	},
}

func withScratchSlice(fn func(buf []byte) []byte) {
	ptr := slicePool.Get().(*[]byte)
	buf := (*ptr)[:0]
	defer func() {
		if cap(buf) <= maxPooledSliceCap {
			*ptr = buf[:0]
			slicePool.Put(ptr)
		}
	}()
	buf = fn(buf)
}
```

## 2. Zero-Copy Aliasing & Slice Retention Leaks

- **Lifetime boundary:** Sub-slices (`buf[x:y]`) are safe only while the caller owns the backing buffer. Never return sub-slices of pooled buffers across request boundaries — `Reset()` + `Put()` causes data races and cross-request data leaks.
- **Releasing oversized backing arrays:** A small sub-slice keeps its entire underlying array live in GC.
  - Use `bytes.Clone(sub)` or `strings.Clone(sub)` (or `make` + `copy`) to detach retained data into a compact allocation.
  - **Trap:** `slices.Clip(s)` only evaluates `s[:len(s):len(s)]`. It prevents subsequent `append` calls from overwriting shared tail elements, **but it does NOT allocate a new array or free the original backing array**.

## 3. Allocation Reduction & Escape Analysis

- **Preallocation on hot paths:** Size slices and maps when cardinality is known or estimable (`make([]T, 0, n)`, `make(map[K]V, n)`). Reuse maps with `clear(m)` where retaining capacity helps.
- **Struct field alignment:** Order struct fields from largest alignment to smallest to cut padding bytes and fit more hot fields per cache line (verify with `fieldalignment` when structs are allocated in bulk).
- **Avoid `any` boxing:** Keep hot-path APIs concrete or generic rather than passing values through `interface{}` / `any` (e.g., avoid `fmt.Sprintf` in tight loops; prefer `strconv` or `bytes.Buffer`).
- **Escape analysis:** Inspect heap escapes directly:
  ```bash
  go build -gcflags="-m" ./internal/...
  go build -gcflags="-m=2" ./internal/hotspot/...
  ```
  Pass short-lived structs by value when returning or storing pointers forces heap escape; check whether `inlined` calls eliminate the escape.

## 4. Modern GC & Runtime Memory Model (Go 1.24–1.26+)

- **Swiss Tables maps (Go 1.24+):** Built-in `map` uses a Swiss Tables layout with lower memory overhead and faster lookups/growth. Re-measure custom map shims or pooling before keeping extra complexity.
- **Green Tea GC (Go 1.26+ default):** Span-based marking became the default GC in Go 1.26, cutting GC CPU overhead by ~10–40% on allocation-heavy small-object workloads, paired with size-specialized small allocations and expanded stack allocation for slice backing stores. Re-benchmark `sync.Pool` for tiny, short-lived objects — pooling may no longer pay off.
- **`GOGC` & `GOMEMLIMIT`:** In containerized services, set `GOMEMLIMIT` (typically ~80–90% of the container memory limit) as a soft OOM safety net while keeping `GOGC` tuned so GC does not thrash CPU when live heap approaches the limit. Inspect GC pause/CPU fraction in `godebug`/metrics before raising `GOGC`.
- **`unsafe` boundary:** MUST NOT introduce `unsafe.String` / `unsafe.Slice` unless `benchstat` shows >10% improvement on a confirmed hotspot and ownership/immutability invariants are documented and tested under `-race`.

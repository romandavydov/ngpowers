---
name: ngpowers-go-optimization
description: 'Go performance optimization: allocations, sync.Pool, concurrency, I/O, HTTP pooling, GC. Use on measured bottlenecks. Triggers: go perf, go allocs, оптимизация go, аллокации.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Go Performance Optimization (`ngpowers-go-optimization`)

Benchmark-driven optimization workflow for memory, CPU, concurrency, I/O, and latency bottlenecks in Go, grounded in [goperf.dev](https://goperf.dev/) and Go 1.24–1.27 runtime behavior. Keep optimizations minimal, measured, and reversible.

## Preconditions (Fail-Closed)

- **Check Go version:** MUST inspect `go.mod` first before selecting version-specific APIs (`b.Loop()` requires Go 1.24+, `runtime/trace` FlightRecorder requires Go 1.25+, `encoding/json/v2` requires Go 1.27+).
- **Verify toolchain & workload:** MUST confirm the `go` toolchain is available and a reproducible benchmark or representative workload exists before editing production code.
- **Security baseline:** MUST uphold [Go security invariants](../../templates/security/go.md) (`GO-SEC-06`, `GO-SEC-07`, `GO-SEC-10`). Optimizations MUST NOT strip timeouts, SSRF dial checks, or race safety.

## Optimization Procedure

1. **Establish Baseline:** Run `go test -run=^$ -bench=<Target> -benchmem -count=10 ./... > old.txt`. On Go 1.24+, write loops with `for b.Loop()`. If no benchmark exists, write a minimal deterministic `Benchmark*` first.
2. **Profile & Locate Bottleneck:** Capture targeted profiles (`-cpuprofile`, `-memprofile`, `-blockprofile`, `-mutexprofile`) or inspect escape/inlining via `go build -gcflags="-m" ./...`. MUST NOT optimize without measured evidence pointing to a concrete hotspot.
3. **Apply Single-Hypothesis Edit:** Make the smallest clear change targeting the top measured bottleneck. Load only the matching reference file below.
4. **Compare Statistically (`benchstat`):** Re-run `go test -run=^$ -bench=<Target> -benchmem -count=10 ./... > new.txt` and compare with `benchstat old.txt new.txt`. If `benchstat` is unavailable, report min/median/max across all 10 runs and explicitly note that `benchstat` is missing.
5. **Verify Correctness & Clean Up:** Run `ngpowers triage-go test -- -race -shuffle=on ./...` and `ngpowers triage-go lint`. Delete temporary `.prof`, `old.txt`, and `new.txt` files before finishing.

## Core Invariants & Guardrails

- **`sync.Pool`:** MUST enforce a `maxCap` check before `Put` to prevent OOM retention from oversized payloads; MUST pool `*[]byte` (`SA6002`), never raw `[]byte`; MUST clone data (`bytes.Clone` / `strings.Clone`) if it outlives the pooled buffer scope.
- **Zero-copy slicing:** MUST NOT keep small sub-slices of large backing arrays past request lifetime (`slices.Clip` shrinks `cap` only and does NOT release the backing array — copy or clone instead).
- **Concurrency:** MUST NOT spawn unbounded goroutines under load. Prefer `errgroup.Group.SetLimit(n)` or a bounded semaphore over manual channel worker pools unless worker state reuse proves faster in `benchstat`.
- **I/O & `net/http`:** MUST buffer hot-path I/O (`bufio.Reader` / `bufio.Writer` with checked `Flush()`), reuse singleton `http.Client`, override Go's default `MaxIdleConnsPerHost` (`2`), drain with bounded read (`io.Copy(io.Discard, io.LimitReader(resp.Body, 64*1024))` for untrusted upstreams) and close `resp.Body`, and set explicit `http.Server` timeouts including `ReadHeaderTimeout` (`GO-SEC-10`), `ReadTimeout`, `WriteTimeout`, and `IdleTimeout`.
- **Modern Runtime & `unsafe`:** Account for Go 1.24+ Swiss Tables, Go 1.25+ container-aware `GOMAXPROCS`, and Go 1.26+ default Green Tea GC before adding micro-optimizations. MUST NOT introduce `unsafe.String` / `unsafe.Slice` without >10% measured `benchstat` improvement and explicit safety review.

## Load References Conditionally

- Read [`references/memory-and-gc.md`](references/memory-and-gc.md) **only when** tuning allocations, `sync.Pool`, escape analysis, struct layout, `GOGC`/`GOMEMLIMIT`, or Green Tea GC.
- Read [`references/benchmarking-and-runtime.md`](references/benchmarking-and-runtime.md) **only when** writing `b.Loop()` benchmarks, interpreting `benchstat`, capturing `pprof`/FlightRecorder traces, or assessing Go 1.24–1.27 runtime and JSON changes.
- Read [`references/concurrency-io-http.md`](references/concurrency-io-http.md) **only when** fixing lock contention, concurrency caps, buffered I/O, or `net/http` pooling and timeouts.

## Failure Handling (Fail-Closed) & Scope Boundaries

- **Missing prerequisites:** If the `go` toolchain is missing or no benchmark/profile exists, STOP, report the missing prerequisite, and propose a minimal `Benchmark*` instead of guessing optimizations.
- **Mandatory revert:** MUST revert the change if `benchstat` shows no statistically significant gain, if complexity outweighs the win, or if `ngpowers triage-go test -- -race ./...` fails.
- **Delegate *(when enabled by profile)*:**
  - `ngpowers-pgo-performance` *(when enabled by profile)* — production 6-minute CPU profile capture, `default.pgo`, and Docker `-pgo` builds.
  - `ngpowers-go` *(when enabled by profile)* — general Go coding standards and bug/leak triage (`debugging-and-profiling.md` reference).
  - `ngpowers-architecture-resilience-audit` *(when enabled by profile)* — retries with jitter, circuit breakers, idempotency, and 5-phase graceful shutdown.
  - `ngpowers-go-security-scanner` *(when enabled by profile)* — `gosec`, `govulncheck`, and OWASP/CISO scans.

## Output Contract

Report the result concisely (`<= 180` words of prose outside tables):
1. Go version read from `go.mod`.
2. Bottleneck evidence (`pprof` top entry or `-gcflags="-m"` escape site).
3. `benchstat` table (`Benchmark | ns/op | B/op | allocs/op | Delta`).
4. `ngpowers triage-go test -- -race -shuffle=on ./...` verdict.
5. `GO-SEC-*` compliance check and explicit **KEEP** / **REVERT** decision.

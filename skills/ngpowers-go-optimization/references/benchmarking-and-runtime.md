# Benchmarking, Profiling & Go 1.24–1.27 Runtime Notes

Load this reference when authoring benchmarks, comparing `benchstat` runs, capturing profiles/traces, or choosing Go version-specific optimizations.

## 1. Authoring Reliable Benchmarks

Check the module's Go version in `go.mod` first.

### Go 1.24+ (`b.Loop()`)
Prefer `for b.Loop()` over manual `b.N` loops: setup/teardown outside the loop is excluded automatically, and the compiler prevents dead-code elimination of loop arguments and results.

```go
func BenchmarkParseOrder(b *testing.B) {
	payload := loadFixture(b)
	for b.Loop() {
		if _, err := parseOrder(payload); err != nil {
			b.Fatal(err)
		}
	}
}
```

### Go 1.23 and Earlier (`b.N`)
Use `b.ResetTimer()` after setup and assign results to a package-level sink so the compiler does not optimize away the call:

```go
var benchSink Order

func BenchmarkParseOrder(b *testing.B) {
	payload := loadFixture(b)
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		order, err := parseOrder(payload)
		if err != nil {
			b.Fatal(err)
		}
		benchSink = order
	}
}
```

## 2. Reproducible Runs & `benchstat`

1. Run baseline on an idle machine with fixed inputs (`-count=10` gives statistical power):
   ```bash
   go test -run=^$ -bench='^BenchmarkParseOrder$' -benchmem -count=10 ./internal/orders > old.txt
   ```
2. Apply one hypothesis edit.
3. Re-run identically:
   ```bash
   go test -run=^$ -bench='^BenchmarkParseOrder$' -benchmem -count=10 ./internal/orders > new.txt
   ```
4. Compare:
   ```bash
   benchstat old.txt new.txt
   ```
   - **If `benchstat` is missing:** Report min/median/max for `ns/op`, `B/op`, and `allocs/op` across all 10 samples and explicitly state that significance testing via `benchstat` was not run. Do not fabricate p-values.
   - **Keep rule:** Keep the change only when `Delta` is statistically significant (no `~` tie) or cuts allocations meaningfully without regressing latency or readability.

## 3. Profiling & Execution Tracing

```bash
go test -run=^$ -bench='^BenchmarkParseOrder$' -cpuprofile=cpu.prof -memprofile=mem.prof ./internal/orders
go tool pprof -top -nodecount=20 cpu.prof
go tool pprof -top -alloc_space -nodecount=20 mem.prof
go tool pprof -top -diff_base=old_mem.prof new_mem.prof
```

- Use `-blockprofile` and `-mutexprofile` when investigating lock or channel contention.
- **FlightRecorder (Go 1.25+):** For rare production latency spikes, `runtime/trace` provides a rolling in-memory flight recorder so you can snapshot recent execution traces after a spike occurs without keeping continuous trace files.
- **Cleanup:** Remove all `.prof`, `old.txt`, `new.txt`, and trace files before completing the task.

## 4. Compiler Flags & Go 1.24–1.27 Runtime Checkpoints

- **Inlining & escape inspection:**
  - `go build -gcflags="-m" ./...` — basic escape and inlining decisions.
  - `go build -gcflags="-m -l" ./...` — inspect escape behavior with inlining disabled or adjust troubleshooting scope (never ship debug `-gcflags` in production builds).
- **PGO default:** `-pgo=auto` has been enabled by default since Go 1.21+ when `default.pgo` sits in the `main` package directory. For 6-minute production CPU profile collection, `default.pgo` wiring, and Docker builds, delegate to `ngpowers-pgo-performance` *(when enabled by profile)*.
- **Container-aware `GOMAXPROCS` (Go 1.25+):** The runtime automatically detects cgroup CPU bandwidth limits and updates `GOMAXPROCS` dynamically; avoid hardcoding `GOMAXPROCS` or relying on third-party quota shims unless benchmarks justify overriding it.
- **JSON workloads (Go 1.27+):** Go 1.27 (`2026-08`) stabilized `encoding/json/v2` and `encoding/json/jsontext`. When profiling confirms JSON serialization/deserialization as the top bottleneck on Go 1.27+, evaluate migrating that hot path after verifying semantic compatibility and `benchstat` gains.

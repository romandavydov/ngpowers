---
name: ngpowers-pgo-performance
description: 'Go PGO builds: collect/merge representative pprof CPU profiles, configure default.pgo and Docker, verify gains. Triggers: pgo, default.pgo, go pgo, профиль pgo.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Go Profile-Guided Optimization (`ngpowers-pgo-performance`)

## Prerequisites
- **Go toolchain:** MUST be **Go 1.21+** (`-pgo=auto` is default). **Go 1.23+** is recommended (single-digit compile-time overhead and `386`/`amd64` loop hot-block alignment).
- **Tools:** `go` and `curl` (or an aggregated export from a continuous profiler such as Pyroscope/Parca).

## Step-by-Step Procedure

### 1. Expose `pprof` Securely (if absent)
MUST NOT use `import _ "net/http/pprof"` with bare `http.ListenAndServe(..., nil)`: that attaches debug routes to the global `http.DefaultServeMux` and violates `GO-SEC-10` (`gosec G114`, missing timeouts). Register handlers explicitly on a dedicated `http.NewServeMux()` bound strictly to `127.0.0.1`:

```go
import (
	"errors"
	"log/slog"
	"net/http"
	"net/http/pprof"
	"time"
)

func startPprofServer(logger *slog.Logger) *http.Server {
	mux := http.NewServeMux()
	mux.HandleFunc("/debug/pprof/", pprof.Index)
	mux.HandleFunc("/debug/pprof/cmdline", pprof.Cmdline)
	mux.HandleFunc("/debug/pprof/profile", pprof.Profile)
	mux.HandleFunc("/debug/pprof/symbol", pprof.Symbol)
	mux.HandleFunc("/debug/pprof/trace", pprof.Trace)

	srv := &http.Server{
		Addr:              "127.0.0.1:6060",
		Handler:           mux,
		ReadHeaderTimeout: 3 * time.Second,
		ReadTimeout:       10 * time.Second,
		WriteTimeout:      370 * time.Second, // MUST exceed requested ?seconds= value
		IdleTimeout:       60 * time.Second,
	}
	go func() {
		if err := srv.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
			logger.Error("pprof server stopped", "err", err)
		}
	}()
	return srv
}
```

Verify the listener change with `ngpowers triage-security gosec`.

### 2. Collect & Validate a Representative CPU Profile
Capture from a live production-like workload into a temp file using fail-closed `curl` flags. Recommended duration is **360s (6 minutes)** — short captures (e.g., 59s) produce noisy samples that mislead inlining/devirtualization and can regress CPU:

```bash
curl -fsS --max-time 390 'http://127.0.0.1:6060/debug/pprof/profile?seconds=360' -o default.pgo.tmp
go tool pprof -top -nodecount=10 default.pgo.tmp
```

Confirm exit code `0` and non-zero CPU samples before atomically moving `default.pgo.tmp` into place.
*Read [references/docker-and-ci.md](./references/docker-and-ci.md) only when merging multi-pod profiles (`go tool pprof -proto`) or updating Docker/CI builds.*

### 3. Place `default.pgo` & Build
Place `default.pgo` inside the target `main` package directory (e.g., `cmd/<app>/default.pgo`) and commit it to Git for reproducible builds. Build with default `-pgo=auto`:

```bash
mv default.pgo.tmp cmd/<app>/default.pgo
ngpowers triage-go build   # or: go build -o bin/<app> ./cmd/<app>
```

- **Multi-binary repos:** An explicit `-pgo=/path/to/file` applies that single profile to **all** `main` packages in the build invocation; MUST NOT pass it across unrelated binaries (`./...`). Prefer per-package `cmd/<app>/default.pgo` with `-pgo=auto`.
- *Read [references/docker-and-ci.md](./references/docker-and-ci.md) only when updating Docker/CI builds or `.dockerignore`.*

### 4. Verify Gains (Verify-Before-Claim)
Compare `-pgo=off` vs `-pgo=auto` before claiming improvements:
- **Benchmarks:** `go test -pgo=off -bench=. -count=5 -benchmem ./... > off.txt` and `-pgo=auto` -> `auto.txt`, then compare with `benchstat off.txt auto.txt` (or compare staging/canary CPU & memory telemetry).
- **Differential profile:** `go tool pprof -diff_base=before.pprof after.pprof` to confirm hot-path reductions.
- **Grounded expectations:** Per `go.dev/doc/pgo`, typical gain is **2–14%**. Case studies such as Grab TalariaDB reported ~10% CPU and ~30% memory usage reduction using 360s profiles; evaluate ROI for low-load services (~5% gain) before automating CI refreshes.

## Output Contract
Report results concisely (`<= 200` words) with:
- **Go version** and toolchain check status.
- **Profile source / duration** and `go tool pprof -top` sample sanity result.
- **Placement & build mode:** exact `default.pgo` path and `-pgo` mode (`auto` / `off` / explicit).
- **Measured delta:** `benchstat` or staging/canary CPU/memory delta, or `UNVERIFIED — staging/canary pending`.
- **Fallback status:** `none` or exact error and `-pgo=off` fallback reason.

## Guardrails & Failure Handling (Fail-Closed)
- **Loopback only:** MUST NOT expose `pprof` on `0.0.0.0` or public ingress; `/debug/pprof/cmdline` and symbol tables can leak runtime flags and internal paths.
- **No overlapping captures:** Concurrent CPU profile requests return HTTP 500 (`CPU profiling already in use`); serialize captures per pod.
- **Fail-closed fallback:** If Go `< 1.21`, `go`/`curl` is missing, HTTP capture fails or times out, `default.pgo.tmp` is empty/corrupt/0-sample, or the PGO build fails: MUST NOT overwrite an existing `default.pgo`, remove `default.pgo.tmp`, fall back to `-pgo=off`, and report the exact error.
- **Regression escape hatch (Go 1.23+):** If loop hot-block alignment on `386`/`amd64` causes an unexpected regression, test `-gcflags=-d=alignhot=0` before disabling PGO entirely.

## Scope Boundaries
- Strictly covers Go compiler PGO (`default.pgo` / `-pgo`).
- Delegate memory/goroutine leak triage and `heap`/`goroutine`/`mutex` profiling to `ngpowers-go` *(when enabled by profile; debugging and profiling reference)*.
- Delegate code-level Go performance patterns (`sync.Pool`, allocations, concurrency, I/O, networking) to `ngpowers-go-optimization` *(when enabled by profile)*.

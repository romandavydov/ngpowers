---
name: ngpowers-pgo-performance
description: "Profile-Guided Optimization (PGO) workflow for Go applications using production pprof CPU profiles. Triggers: pgo, pprof, профилирование go, производительность."
---

# Profile-Guided Optimization (`ngpowers-pgo-performance`)

Workflow for applying Go compiler Profile-Guided Optimization (PGO) using production CPU profiles.

## Prerequisites
- **Go version:** MUST be Go 1.20 or newer.
- **pprof:** Service MUST expose `net/http/pprof` for CPU profile collection.

## Step-by-Step Procedure

### 1. Enable `pprof` in the Service
Import `net/http/pprof` and start a debug HTTP server (typically on `localhost:6060`):

```go
import _ "net/http/pprof"

func main() {
    go func() {
        log.Println(http.ListenAndServe("localhost:6060", nil))
    }()
    // ... rest of service
}
```

### 2. Collect CPU Profile
Capture a CPU profile from a live instance under representative load. Recommended duration: **6 minutes (360 seconds)**:

```bash
curl 'http://localhost:6060/debug/pprof/profile?seconds=360' -o default.pgo
```

*Note: Naming the file `default.pgo` inside the `main` package directory enables automatic PGO detection on Go 1.21+.*

### 3. Build with PGO
Pass the profile explicitly via `-pgo=./default.pgo`:

```bash
go build -pgo=./default.pgo -o my-service
```

### 4. Update Dockerfile
Copy the `.pgo` file into the Docker build context and pass `-pgo` to `go build`.

*Reference implementation: `.ngpowers/skills/ngpowers-pgo-performance/examples/Dockerfile`.*

## Operational Guidance
- **Expected impact:** ~10% CPU reduction and up to 30% allocation reduction on high-load services.
- **Cost-benefit trade-off:** For simple low-load microservices (~5% gain), recurring profile collection and CI/CD plumbing may not pay off; evaluate per service.
- **Profile duration:** Short captures (e.g., 59s) yield noisy profiles and can paradoxically increase CPU usage. Use 6-minute captures for stable results.

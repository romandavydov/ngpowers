# PGO Docker, `.dockerignore` & Multi-Pod Profile Merging

Read this reference only when updating Docker/CI builds or merging CPU profiles across multiple instances.

## 1. Multi-Stage PGO Dockerfile

Pin the builder image to the Go toolchain version declared in `go.mod`, and pin image digests (`@sha256:...`) in production CI for reproducible builds:

```dockerfile
FROM golang:1.27-trixie AS builder
WORKDIR /app

COPY go.mod go.sum ./
RUN go mod download

COPY . .

# Expects cmd/orders-api/default.pgo committed in the main package directory (-pgo=auto is default on Go 1.21+).
# MUST NOT pass a single -pgo=file across unrelated binaries in a multi-binary repo.
RUN test -s cmd/orders-api/default.pgo \
    && CGO_ENABLED=0 GOOS=linux go build -trimpath -ldflags="-s -w" -o /app/service ./cmd/orders-api

FROM gcr.io/distroless/static-debian13:nonroot
WORKDIR /app
USER nonroot:nonroot
COPY --from=builder /app/service /app/service
ENTRYPOINT ["/app/service"]
```

- If `default.pgo` is intentionally optional in a pipeline, drop `test -s` and pass `-pgo=auto` (falls back cleanly when absent) or `-pgo=off` when disabling PGO explicitly.

## 2. `.dockerignore` Hygiene

`COPY . .` pulls workspace secrets and scratch dumps into build context unless excluded. Ensure `.dockerignore` excludes sensitive/temporary files while keeping `default.pgo` included:

```dockerignore
.git
.env*
*.prof
*.pgo.tmp
!**/default.pgo
```

## 3. Multi-Pod Profile Merging (`go tool pprof -proto`)

Merge CPU profiles from multiple pods or peak-traffic windows before committing `default.pgo`:

```bash
go tool pprof -proto pod1.pprof pod2.pprof pod3.pprof > default.pgo.tmp
go tool pprof -top -nodecount=10 default.pgo.tmp
mv default.pgo.tmp cmd/orders-api/default.pgo
```

- **Equal duration requirement:** `-proto` sums raw samples directly. All input profiles MUST be captured over the same wall-clock duration (e.g., all `seconds=360`) so longer captures do not skew compiler decisions.
- Validate non-zero samples with `go tool pprof -top -nodecount=10` before replacing `default.pgo`; remove `.tmp` and abort if validation fails.

## 4. Continuous Profiling & Refresh Cadence

- In Kubernetes fleets running **Grafana Pyroscope** or **Parca**, export an aggregated, fleet-wide CPU profile over a representative peak window (e.g., last 7 days) in `pprof` format instead of curling a single pod, then validate and commit `default.pgo`.
- Refresh `default.pgo` after major traffic-shape changes, hot-path refactors, or Go major upgrades; stale profiles usually degrade gracefully toward no-op gains rather than breaking builds, but re-verify with `benchstat` or canary metrics.

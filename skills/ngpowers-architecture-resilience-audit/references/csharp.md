# C# / .NET Resilience Audit Reference (`csharp`)

Load this reference **only** when `*.csproj`, `*.slnx`, `*.sln`, or `*.cs` files are in the audit scope *(.NET 10 LTS / .NET 11 STS, C# 14–15)*.

## 1. Cancellation & HTTP Client Hygiene
- Propagate `CancellationToken ct` end-to-end (ASP.NET Core `HttpContext.RequestAborted`, EF Core, Dapper, gRPC).
- Require `IHttpClientFactory` or a single long-lived `SocketsHttpHandler` (`PooledConnectionLifetime`, `ConnectTimeout`) — flag per-request `new HttpClient()` (socket exhaustion / stale DNS).
- Flag sync-over-async calls (`.Result`, `.Wait()`, `.GetAwaiter().GetResult()`) causing thread-pool starvation under load.

## 2. Resilience Pipelines (Polly v8 / `Microsoft.Extensions.Resilience`)
- Verify `AddStandardResilienceHandler` or custom `ResiliencePipeline` defines:
  - `TotalRequestTimeout` and `AttemptTimeout` (bounded, hierarchical).
  - `Retry` with `UseJitter = true`, bounded `MaxRetryAttempts`, and filtering excluding 4xx / non-idempotent mutations.
  - `CircuitBreaker` with explicit `FailureRatio`, `MinimumThroughput`, and `BreakDuration`.
- Check ASP.NET Core `AddRateLimiter` / `ConcurrencyLimiter` on public or high fan-out endpoints.

## 3. Backpressure & Resource Pools
- Require bounded `Channel.CreateBounded<T>` with explicit `FullMode` (reject unbounded channels on ingress pipelines).
- Verify `SemaphoreSlim.Release()` runs inside `finally`, and DB/Redis pools define explicit max size and command timeouts.

## 4. Producer-Safe Graceful Shutdown
- Configure `HostOptions.ShutdownTimeout` (`< terminationGracePeriodSeconds`) and Kubernetes native `preStop: { sleep: { seconds: N } }` (distroless-safe):
  1. Mark readiness probe unhealthy and wait for EndpointSlice/LB drain.
  2. Kestrel stops accepting new connections and drains in-flight requests.
  3. `IHostedService.StopAsync(ct)` / `BackgroundService` drains broker consumers and Outbox workers within the shutdown budget.
  4. Flush broker producers and OpenTelemetry `TracerProvider` / `MeterProvider`.
  5. Dispose DB and cache pools **strictly last**.

## 5. Verification
- Run `ngpowers triage-csharp test` when verifying fixes or active test suites.

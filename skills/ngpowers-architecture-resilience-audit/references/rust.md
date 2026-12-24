# Rust Resilience Audit Reference (`rust`)

Load this reference **only** when `Cargo.toml` or `.rs` files are in the audit scope *(Edition 2024, Tokio / Axum 0.8+)*.

## 1. Timeouts & Cancellation Safety
- Require bounded timeouts on all outbound I/O (`reqwest` 0.13+ explicit `.timeout()` + `.connect_timeout()`, `tonic` gRPC timeouts, `tokio::time::timeout`, or `tower::timeout::TimeoutLayer`).
- Audit `tokio::select!` branches for **cancellation safety** — flag non-cancel-safe futures (e.g., partial buffered reads/writes or stateful transactions) dropped mid-`await`.

## 2. Executor & Lock Hygiene
- Flag blocking I/O or heavy CPU work executed directly on Tokio async worker threads (require `tokio::task::spawn_blocking` or `rayon`).
- Flag `std::sync::Mutex` / `parking_lot::Mutex` guards held across `.await` points (risks executor deadlock/starvation).

## 3. Backpressure, Load Shedding & Retries
- Check `tower` / `tower-http` middleware layers where applicable: `ConcurrencyLimitLayer`, `LoadShedLayer`, `RateLimitLayer`, and bounded `BufferLayer`.
- Require bounded `tokio::sync::mpsc::channel(N)` (reject unbounded channels on ingress/fan-out paths) and bounded `sqlx::pool::PoolOptions` (`max_connections`, `acquire_timeout`).
- Verify retries use exponential backoff + randomized jitter, bounded max attempts/deadline, and error filtering (do **not** retry non-idempotent mutations or 4xx responses).

## 4. Producer-Safe Graceful Shutdown
- Single `tokio::signal::ctrl_c()` / `SIGTERM` handler -> exact teardown sequence:
  1. Flip readiness probe to `503` + Kubernetes native `preStop: { sleep: { seconds: N } }` (distroless-safe).
  2. `axum::serve(...).with_graceful_shutdown(...)` to stop accepting new connections and finish in-flight requests.
  3. Trigger `tokio_util::sync::CancellationToken::cancel()` and await `TaskTracker::wait()` (with bounded timeout) to stop consumers, tickers, and Outbox workers.
  4. Flush broker producers and `tracing` / OpenTelemetry providers.
  5. Close DB/cache pools (`pool.close().await`) **strictly last**.

## 5. Verification
- Run `ngpowers triage-rust test` when verifying fixes or active test suites.

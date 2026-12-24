# Python Resilience Audit Reference (`python`)

Load this reference **only** when `pyproject.toml`, `requirements*.txt`, or `.py` files are in the audit scope *(Python 3.11+, prefer 3.12–3.15)*.

## 1. Timeouts, Cancellation & Event-Loop Safety
- Wrap async I/O with `asyncio.timeout(...)` (3.11+) or `asyncio.wait_for(...)`; flag swallowed `asyncio.CancelledError`.
- Require explicit timeouts on every HTTP client call (`httpx.Timeout(...)`, `aiohttp.ClientTimeout(...)`, `requests(..., timeout=(connect, read))`).
- Reuse shared `httpx.AsyncClient` / `aiohttp.ClientSession` via FastAPI/Starlette `lifespan` instead of creating per-request clients.
- Flag blocking calls inside `async def` (`time.sleep`, `requests.*`, synchronous DB drivers, heavy CPU) — require async drivers or `asyncio.to_thread`.

## 2. Server Limits, Backpressure & Connection Pools
- Verify ASGI/WSGI concurrency and shutdown bounds (`uvicorn --limit-concurrency --timeout-graceful-shutdown`, `gunicorn --graceful-timeout`).
- Check SQLAlchemy / `asyncpg` pool ceilings (`pool_size`, `max_overflow`, `pool_timeout`) and `httpx.Limits`.
- Require bounded `asyncio.Queue(maxsize=...)` and `asyncio.Semaphore` on fan-out and background pipelines.

## 3. Retries, Circuit Breakers & Idempotency
- Respect existing `pyproject.toml` dependencies (`tenacity`, `pybreaker`, `aiobreaker`); do **not** introduce duplicate libraries.
- With `tenacity`, verify `wait_random_exponential` + `stop_after_attempt` / `stop_after_delay` and retryable-exception filtering (exclude 4xx/validation errors).
- Require `Idempotency-Key` or deduplication guards on retried mutations and worker tasks (e.g., Celery `acks_late=True` only when tasks are idempotent; explicit max retries + DLQ).

## 4. Producer-Safe Graceful Shutdown
- Single signal handling via ASGI/worker lifecycle and FastAPI `lifespan` teardown:
  1. Mark readiness endpoint `503` + Kubernetes native `preStop: { sleep: { seconds: N } }` (distroless-safe).
  2. Drain HTTP ingress (`--timeout-graceful-shutdown` within `terminationGracePeriodSeconds`).
  3. Stop Celery/ARQ/background tasks (`task.cancel()`, `asyncio.gather(..., return_exceptions=True)` with timeout) and drain Outbox relays.
  4. Flush broker producers and OpenTelemetry `force_flush` / `shutdown`.
  5. Dispose DB/cache pools (`await engine.dispose()`, Redis client `aclose()`) **strictly last**.

## 5. Verification
- Run `ngpowers triage-python test` when verifying fixes or active test suites.

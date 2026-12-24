# Python Async, Typing & Architecture (`ngpowers-python`)

Deep-dive reference for modern Python 3.11+ services, CLI utilities, and libraries. Load when changing dependencies, typing/data models, `asyncio` code, HTTP clients, or FastAPI/web boundaries.

## 1. Python Versions, Packaging & Supply Chain

- **Supported versions:** Python `3.10` is EOL (`2026-10-31`). Target **`3.11+`** minimum (security-only until `2027-10`) and prefer **`3.12–3.15`** for greenfield services.
- **Lockfiles & tooling:**
  - Prefer **`uv`** with committed hash-locked `uv.lock` or PEP 751 **`pylock.toml`** (match existing `poetry.lock`, `pdm.lock`, or pinned `requirements*.txt` in brownfield repositories).
  - Run `uv audit` or `ngpowers triage-security pip-audit` after dependency changes.
- **Anti-slopsquatting (`MUST NOT`):** Verify every new package exists on the configured registry and matches the intended project before adding it. MUST NOT run unverified `pip install` of guessed package names or add `--extra-index-url` pointing to public indices alongside private packages.

## 2. Typing, Data Models & Numeric Safety

- **Annotations & generics:**
  - Include `from __future__ import annotations` where forward references or older runtimes matter.
  - Use built-in generics (`list[str]`, `dict[str, int]`, `X | Y`) instead of legacy `typing.List`/`Optional`.
  - On Python `3.12+`, prefer PEP 695 syntax (`def first[T](items: Sequence[T]) -> T`, `type UserId = str`).
- **Structural interfaces:** Use `typing.Protocol` for consumer-side ports/adapters and `TypedDict` for untyped JSON dicts; keep public signatures explicitly typed.
- **Value objects & boundary schemas:**
  - Use `@dataclass(frozen=True, slots=True)` for pure domain value objects.
  - Use Pydantic v2 at API/queue/MCP boundaries with `model_config = ConfigDict(extra="forbid")` to block mass-assignment fields (`PY-SEC-05`).
- **Numeric invariants:**
  - MUST use `decimal.Decimal` (from strings, never binary `float` literals) or integer minor units (`int`) for money, billing, quotas, and prices.
  - Guard streaming `float` calculations and divisions with `math.isfinite(value)` to block `NaN`/`Inf` propagation.
- **Type checkers:** Respect repository config (`[tool.ty]`, `[tool.pyrefly]`, `[tool.mypy]`, `[tool.pyright]`). Never add bare `# type: ignore` or `# noqa` — always specify the error code and a concise technical justification.

## 3. `asyncio` Concurrency & Web Frameworks

- **Protect the event loop (`MUST NOT`):** Never call `time.sleep()`, `requests.*`, synchronous DB/ORM queries, blocking file I/O on large payloads, or heavy CPU work inside `async def` handlers or coroutines. Use `asyncio.sleep()`, `httpx.AsyncClient`, async drivers, or `await asyncio.to_thread(...)`.
- **Structured concurrency & cancellation:**
  - Prefer `asyncio.TaskGroup` (`3.11+`) over untracked `asyncio.create_task()` fire-and-forget calls; always retain task references and handle shutdown cleanly.
  - MUST NOT catch and swallow `asyncio.CancelledError`, `KeyboardInterrupt`, or `SystemExit` (`except BaseException:` / bare `except:` forbidden). Re-raise cancellation after cleanup.
- **HTTP client lifecycle:**
  - Reuse a single `httpx.AsyncClient` initialized and closed in app `lifespan` (never create a new client per request).
  - Always pass explicit `timeout=...` (`connect`, `read`, `write`, `pool`) and set `allow_redirects=False` when calling untrusted URLs (`PY-SEC-08`).
- **FastAPI modern conventions:**
  - Use `Annotated[T, Depends(...)]` / `Annotated[T, Query(...)]` for dependency injection and parameters.
  - Use `lifespan` async context manager instead of deprecated `@app.on_event("startup"|"shutdown")`.
  - Set `root_path` at the server/CLI layer (`fastapi run --root-path`) rather than passing `root_path` into `FastAPI(root_path=...)`.
  - Keep route handlers thin: validate schema -> call service/usecase -> map domain errors to explicit HTTP status codes without leaking tracebacks.
- **Django / Flask notes:** Enforce `DEBUG = False` and explicit `ALLOWED_HOSTS` in production; keep ORM queries outside tight loops (avoid N+1 via `select_related` / `prefetch_related`).

## 4. Safe I/O, Subprocess & Runtime Logging

- **Text encoding & paths:** Use `pathlib.Path.read_text(encoding="utf-8")` / `open(..., encoding="utf-8")`. Confine user-supplied paths with `resolved = (base / name).resolve()` and verify `resolved.is_relative_to(base.resolve())` (`PY-SEC-06`).
- **Archive extraction (PEP 706):** Always pass `filter="data"` in `tarfile.extractall(..., filter="data")` and keep the Python runtime patched against symlink/hardlink traversal bugs.
- **Subprocess execution:** Always use argv lists with `shell=False` and place a `--` end-of-options separator before untrusted positional arguments (`PY-SEC-02`). Forbid `eval`, `exec`, `pickle.loads`, unsafe `yaml.load`, and `torch.load(..., weights_only=False)`.
- **Structured logging:** Use `logging` (JSON formatter) or `structlog` in services and libraries. MUST NOT leave `print()` debug statements in shared runtime code; redact secrets and tokens before logging.
- **Error chaining:** Catch specific exception classes and preserve context with `raise DomainError("...") from exc`.

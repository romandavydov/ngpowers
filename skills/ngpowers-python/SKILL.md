---
name: ngpowers-python
description: 'Python 3.11+ standard for APIs, CLI, and libs: Clean Architecture, uv, typing, ruff/ty, async safety, pytest pyramid. Triggers: python, pytest, fastapi, django, pyproject, питон.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Python Development (`ngpowers-python`)

Engineering standard for backend services (`FastAPI`, `Starlette`, `Django`, `Flask`), CLI utilities, and libraries in **Python 3.11+** (prefer `3.12–3.15`; `3.10` is EOL as of `2026-10-31`).

## Deep-Dive References (Progressive Disclosure)

Load via `read_file` only when the task matches:
- **Packaging (`uv`/`pylock.toml`), typing (PEP 695/Pydantic v2), `asyncio`, FastAPI `lifespan`, safe I/O:** [`references/async-typing-and-architecture.md`](./references/async-typing-and-architecture.md) — load when changing dependencies, async code, HTTP clients, or API schemas.
- **4-tier testing pyramid (`pytest 9`, `time-machine`, `Schemathesis v4`, `hypothesis`, mutation, traceability):** [`references/testing-pyramid.md`](./references/testing-pyramid.md) — load when writing, reviewing, or triaging tests.
- **Security invariants (`PY-SEC-01`..`PY-SEC-14`):** [`templates/security/python.md`](../../templates/security/python.md) — load when handling untrusted input, SQL, subprocesses, templates, archives, JWT/crypto, SSRF, MCP/RAG, or dependencies.

---

## 1. Stack Selection (Read-Before-Assume)

Inspect `pyproject.toml`, `uv.lock`, `pylock.toml`, `poetry.lock`, `requirements*.txt`, and existing test layout before adding dependencies:
- **Packaging & supply chain:** Prefer `uv` with hash-locked `uv.lock` or PEP 751 `pylock.toml` (match existing lockfile in brownfield repos). Verify real package names before installing (anti-slopsquatting; never guess package names or blindly add `--extra-index-url`).
- **Typing & data models:** `from __future__ import annotations`, built-in generics (`list[str]`, `X | Y`), PEP 695 (`3.12+`), `Protocol` / `TypedDict`, `@dataclass(frozen=True, slots=True)` for value objects, or Pydantic v2 (`ConfigDict(extra="forbid")`) when already in dependencies.
- **HTTP / Async:** Match repository framework (`FastAPI` / `Starlette` / `Django` / `Flask`; `httpx` / `aiohttp` / `requests` / stdlib `urllib`); set explicit `timeout=` on every external call and reuse async clients via `lifespan`.
- **Testing & linting:** `pytest` (prefer `pytest 9` conventions) or stdlib `unittest`; `ruff check` + `ruff format` (use legacy `flake8` only when configured); configured type checker (`ty` / `pyrefly` / `mypy` / `pyright`).

---

## 2. Clean Architecture, Async & Code Hygiene

- **Layering:** Separate `transport/api` (parsing, status mapping, thin handlers) -> `usecase/service` (business logic, transactions) -> `repository/adapter` (DB, HTTP clients) -> `domain` (pure models and domain errors).
- **File size limit:** Keep production modules `<= 400` lines (critical ceiling `> 600` LOC, aligned with `ngpowers-audit` *(when enabled)*); split oversized modules by domain responsibility.
- **Async & numeric invariants:**
  - MUST NOT run blocking I/O (`time.sleep`, `requests.*`, synchronous DB/file I/O, heavy CPU) inside `async def` — use `httpx.AsyncClient`, async drivers, or `asyncio.to_thread`.
  - MUST NOT swallow `asyncio.CancelledError`, `KeyboardInterrupt`, or `SystemExit`.
  - Use `decimal.Decimal` (or integer minor units) for money/billing/quotas; guard streaming `float`s with `math.isfinite()`.
- **Explicit errors & I/O safety:**
  - MUST NOT use bare `except:` or silent `except Exception: pass` — catch specific exceptions and preserve context (`raise ... from exc`).
  - Pass `encoding="utf-8"` on text I/O (`pathlib.Path.read_text(encoding="utf-8")`, `open(..., encoding="utf-8")`).
  - Confine user paths with `(base / name).resolve().is_relative_to(base.resolve())`, extract tarballs with `filter="data"` (PEP 706), and invoke `subprocess.run` with an explicit `argv` list, `shell=False`, and a `--` separator before untrusted args.
  - Use structured logging (`logging` JSON / `structlog`) instead of `print()` in runtime code.

---

## 3. Token-Efficient Verification Loop (Verify-Before-Claim)

Run checks inside the project environment via NGPowers wrappers:
1. **Large `.py` files (`> 300` lines):** Inspect via `ngpowers code-map <path>` *(alias: `repo-skeletonizer`)* before reading full source.
2. **Fast syntax gate:** `ngpowers fast-lint <file.py>` *(in-process `ast.parse`, zero `.pyc` side effects)*.
3. **Lint & format:** `ngpowers triage-python lint` and `ngpowers triage-python format` *(or `ruff check .` and `ruff format --check .`)*.
4. **Typecheck:** `ngpowers triage-python check` *(auto-selects configured `ty` / `pyrefly` / `mypy` / `pyright`)*.
5. **Tests & coverage:** `ngpowers triage-python test [--with-coverage]` *(writes `.ngpowers/cache/coverage/coverage.xml` when `coverage` is installed)* — or run `pytest --cov=<package> --cov-report=xml --cov-fail-under=80` / `python -m unittest discover -s tests`, then `ngpowers coverage --no-run` *(auto-detects `pytest` vs `unittest` on `--with-coverage`)*.
6. **Honesty & diff mutation:** `ngpowers test-honesty` and `ngpowers mutate --diff --min-score 75` *(auto-detects `pytest` from project config/markers, else `unittest`; override explicitly via `--runner pytest` / `--runner unittest` or `test_runner:` in `.ngpowers/mutation.yml`)*.
7. **Security SCA/SAST:** `ngpowers triage-security bandit`, `ngpowers triage-security pip-audit`, `ngpowers triage-security owasp-scan` *(or `uv audit`)*.

---

## 4. Preconditions, Fail-Closed Rules, Output Contract & Boundaries

- **Preconditions:** Confirm active interpreter/venv (`python --version`, `pyproject.toml` / `uv.lock` / `requirements*.txt`) and test runner (`pytest` vs `unittest`) before editing or running tests.
- **Fail-Closed:**
  - Missing virtual environment, failing imports, or missing test dependencies: **STOP** and report the exact blocker rather than fabricating mocks or skipping tests.
  - `triage-python` exit `1` (`tool_not_installed` / `failed`) or `triage-security` exit `2` (`scanner_missing`): report explicitly; never claim unexecuted checks passed.
  - Out-of-scope file edits or frozen contract conflicts: **STOP** and confirm scope before modifying undeclared files.
  - MUST NOT add `# type: ignore` or `# noqa` without a specific error code and technical justification.
- **Output Contract:** Report changed files, exact verification commands and exit status, coverage/mutation scores (when executed), and any unverified blocker.
- **Delegation Boundaries:**
  - `.ngpowers/mutation.yml`, baseline ratchets, and `SURVIVED` mutant triage -> `ngpowers-mutation-testing` *(when enabled)*.
  - Repo-wide read-only 7-pillar audit -> `ngpowers-audit` *(when enabled)*.
  - Full adversarial CISO / ASVS / STRIDE audit -> `ngpowers-security-ciso` *(when enabled)*.
  - SQL schema, indexes, `EXPLAIN`, and Zero-Downtime DDL -> `ngpowers-sql` / `ngpowers-db-migration-verifier` *(when enabled)*.
  - OpenAPI / Protobuf contract design & breaking checks -> `ngpowers-api-specs-builder` *(when enabled)*.
  - Phase 4 gates, walkthrough, and task archive -> `ngpowers-verify` *(when enabled)*.
  - Shared `.venv` setup across parallel Git worktrees -> `ngpowers-worktrees` *(when enabled)*.

---
name: ngpowers-python
description: 'Python 3.11+ development standard for services, CLI tools, and libraries (Clean Architecture, typing, pytest pyramid, diff mutation). Triggers: python, pytest, fastapi, pyproject.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Python Development (`ngpowers-python`)

Engineering standard for backend services (`FastAPI`, `Starlette`, `Django`, `Flask`), CLI utilities, and libraries in **Python 3.11+**.

## Core Resources

- **Testing Pyramid & Property/Mutation Strategy:** See [references/testing-pyramid.md](references/testing-pyramid.md).
- **Security Invariants:** MUST follow [Python security invariants](../../templates/security/python.md) (parameterized SQL, safe YAML/JSON parsing, subprocess `shell=False`, SSRF/path-traversal checks).

## 1. Stack Selection (Read-Before-Assume)

Inspect `pyproject.toml`, `requirements.txt`, and existing test layout before adding dependencies:
- **Typing & Data Models:** `typing` annotations on public APIs, `dataclasses` (`frozen=True` for value objects) or `pydantic` v2 when already in dependencies.
- **HTTP / Async:** match repository framework (`FastAPI` / `httpx` / `aiohttp` / stdlib `urllib`); use explicit timeouts on every external call.
- **Testing & Linting:** `pytest` or stdlib `unittest`, `ruff` / `flake8`, `mypy` / `pyright` when configured.

## 2. Clean Architecture & Code Hygiene

- Separate layers cleanly: `transport/api` (request parsing, status mapping) -> `usecase/service` (business logic, transactions) -> `repository/adapter` (DB, HTTP clients) -> `domain` (pure models and domain errors).
- **File size limit:** Keep production modules within **250–400 lines**; split large services by domain responsibility.
- **Explicit errors & I/O safety:**
  - MUST NOT use bare `except:` or silent `except Exception: pass` — catch specific exceptions and log or propagate with context (`raise ... from exc`).
  - Always pass `encoding="utf-8"` when opening text files (`open(..., encoding="utf-8")`) and avoid `shell=True` in `subprocess.run`.
  - Keep functions single-purpose with shallow nesting and early returns.

## 3. Verification, Coverage & Mutation

Run local verification inside the project environment:
- **Syntax & lint:** `python -m py_compile <files>` and `ruff check .` (or `flake8`).
- **Tests & coverage:** `pytest --cov=<package> --cov-fail-under=80` (or `python -m unittest discover tests/`).
- **Diff mutation & honesty:** `ngpowers mutate --diff --min-score 75` and `ngpowers test-honesty`.

## 4. Guardrails & Edge Cases

- Missing virtual environment, failing imports, or missing external test dependencies: stop and report the exact blocker rather than fabricating mocks or skipping tests.
- Out-of-scope file edits required by a shared schema or contract: stop and confirm scope with the orchestrator before modifying undeclared files.
- Never silence linter or type errors (`# type: ignore`, `# noqa`) without a specific error code and technical justification.

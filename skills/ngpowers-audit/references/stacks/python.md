# Python Stack Audit Card (`python`)

Apply when `python` is present in `detected_stacks`.

---

## 1. Pillar 1: Coverage (`>= 80%`), Determinism & Test Honesty

- **Coverage & Triage:** Run `ngpowers triage-python test --with-coverage`, `ngpowers triage-python lint`, and `ngpowers triage-python check` (inspect `coverage.xml` `line-rate >= 80.0%`).
- **Test Isolation & Honesty:**
  - Flag `time.sleep(...)` inside `test_*.py` / `*_test.py` (use mock clocks, events, or polling helpers with tight deadlines).
  - Flag empty tests, `assert True`, or `pytest.mark.skip` without tracked issue justification.
  - Verify fixtures clean up temp files/subprocesses (`tmp_path` / `TemporaryDirectory`), never mutating user `$HOME` or global configs.

---

## 2. Pillar 2 & 3: Architecture, Error Discipline & God-Files

- **Layering:** Separate CLI/API entrypoints (FastAPI/Flask/CLI) from domain services, repositories, and external adapters.
- **Error Handling:** Flag bare `except:` and silent `except Exception: pass` blocks that mask root failures or swallow `KeyboardInterrupt`/`SystemExit`.
- **Typing & Contracts:** Verify Pydantic/dataclass schemas at API/queue boundaries and `ty`/`pyrefly`/`mypy`/`pyright` cleanliness where configured.
- **Linter & Complexity:** Prefer `ruff check` (`v0.16+` enables 413 default rules; check `C901` for cyclomatic complexity when configured).
- **God-file ceiling:** `.py` prod files `<= 400` LOC optimal, `> 600` LOC critical; test files `<= 600` optimal, `> 900` critical. Split large scripts/services into focused modules.

---

## 3. Pillar 4–7: CISO Security, Async Hot-Paths & Hygiene (`templates/security/python.md`)

- **CISO:**
  - Flag `eval()`, `exec()`, `pickle.loads()` on untrusted data, `yaml.load()` without `SafeLoader`, `subprocess.*(..., shell=True)`, and SQL string formatting (`f"SELECT ... {x}"`).
  - Verify `ssl`/TLS certificate validation is never disabled, explicit timeouts are set on all `requests`/`httpx`/`aiohttp` calls, and zero hardcoded tokens exist.
  - Run `ngpowers triage-security bandit --dir "<target_path>"` and `ngpowers triage-security pip-audit --dir "<target_path>"` when installed.
- **Async & Performance (`asyncio`):**
  - Flag blocking `time.sleep()`, synchronous `requests.*`, or blocking file/DB calls inside `async def` coroutines (use `asyncio.sleep`, `httpx.AsyncClient`, or `asyncio.to_thread`).
  - Flag N+1 DB queries in loops and unbounded in-memory caches/queues.
- **Hygiene:** Verify pinned/locked dependencies (`pyproject.toml` / `uv.lock` / `pylock.toml` / `requirements*.txt` + `uv audit` / `pip-audit`), `.venv`/`__pycache__` excluded in `.gitignore`.

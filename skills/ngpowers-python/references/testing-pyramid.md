# Python Testing Pyramid (`ngpowers-python`)

Reference for structuring deterministic, high-signal tests in Python services, CLI tools, and libraries. Load when writing, reviewing, or triaging test suites.

---

## 1. 4-Tier Python Testing Strategy

### Tier 1: Pure Domain & Utility Unit Tests (`pytest` / `unittest`)
Test business rules, parsers, state machines, and validators without network, disk, or database I/O:
- Use `@pytest.mark.parametrize` (or `unittest` `subTest`) for Equivalence Partitioning, Boundary Value Analysis (`min - 1`, `min`, `max`, `max + 1`, `0`, `-1`, empty string, Unicode), and Decision Tables.
- **`pytest 9` compatibility:** Pass `indirect`, `ids`, and `scope` as keyword-only arguments to `parametrize`; use `tmp_path` (`pathlib.Path`, `py.path` is removed); native subtests are available without third-party plugins.
- Cover 100% of valid FSM transitions and key forbidden transitions.
- **Deterministic time:** Prefer an injected `Clock` callable or `time-machine` over raw `freezegun`. Raw `freezegun` freezes `time.monotonic()` and monkeypatches module references, which can break `asyncio.sleep()` and Pydantic v2 schema compilation unless carefully configured (e.g., `real_asyncio=True`).
- Use `tmp_path` / `tempfile.TemporaryDirectory` for filesystem tests; never leave scratch artifacts in the repository.

### Tier 2: In-Process ASGI/WSGI API & Contract Tests
Test HTTP handlers, dependency injection, serialization, and auth rules without binding live TCP ports:
- Use `httpx.AsyncClient(transport=ASGITransport(app=app))` / FastAPI `TestClient` (or Django/Flask test clients).
- Assert exact HTTP status codes (`200/201`, `400`, `401`, `403`, `404`, `409`, `422`), response schema fields, and `BOLA`/`IDOR` isolation across users/tenants.
- Test negative payloads and verify malformed input returns `400`/`422` rather than `500` with tracebacks.

### Tier 3: Real DB/Queue Integration & OpenAPI Schema Fuzzing
- Use `testcontainers` or per-test transactional rollbacks (`SQLAlchemy` / `psycopg`) to verify migrations, `UNIQUE` constraints, and concurrency/idempotency behavior.
- For OpenAPI/GraphQL services, run **Schemathesis** in integration/nightly runs to detect unhandled `500` responses, schema drift, and boundary violations.
- **Schemathesis v4 notes:** All data generation modes and checks run by default; `--request-timeout` and `--max-response-time` are measured in **seconds** (not milliseconds); legacy flags (`--validate-schema`, `--hypothesis-deadline`, `schemathesis auth|upload`) were removed.

### Tier 4: Property-Based & Diff Mutation Testing
- **Property-Based Testing (`hypothesis`):** Mandatory for codecs, financial/decimal rounding (`Decimal` vs `float`), normalization, and idempotent pipelines (round-trip `decode(encode(x)) == x`, monotonicity, no crashes on arbitrary text/bytes).
- **Diff Mutation Testing (`ngpowers mutate`):** Run `ngpowers mutate --diff --min-score 75` on changed core logic to expose weak assertions (`assert res is not None`) and missing boundary checks. `ngpowers mutate` defaults to `--runner auto` (detecting `pytest` from project config/markers, else `unittest`); override explicitly via `--runner pytest` / `--runner unittest` or `test_runner: pytest` in `.ngpowers/mutation.yml`.
- **Spec Traceability (`ngpowers traceability`):** Place `@pytest.mark.scenario("SCN-...")` or `# @scenario: SCN-...` and `# @rev: X.Y.Z` directly above `def test_...` (avoid stacking many unrelated decorators/comments between the tag and the test function) so `ngpowers traceability` links scenarios accurately.

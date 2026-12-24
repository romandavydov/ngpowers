# Security Invariants: Python / AI / MCP (Agent Rules 2026)

**Auto-Triage:** `ngpowers triage-python lint`, `ngpowers triage-python check`, `ngpowers triage-security bandit`, `ngpowers triage-security pip-audit`, `ngpowers triage-security owasp-scan`

| ID | Anti-Pattern / Sink (Flag in Diff) | Required Secure Pattern | Sev |
| :--- | :--- | :--- | :--- |
| `PY-SEC-01` | `pickle.loads/load`, `shelve`, `marshal`, unsafe `yaml.load`, `torch.load(weights_only=False)` (`CWE-502`) | JSON/Pydantic, `yaml.safe_load`, `safetensors`, or `torch.load(..., weights_only=True)` with hash verification | CRIT |
| `PY-SEC-02` | `subprocess(..., shell=True)`, `os.system`, `eval`, `exec` on external input (`CWE-78/94`) | Arg list with `shell=False` + `--` separator (anti-argument injection); forbid `eval`/`exec` | CRIT |
| `PY-SEC-03` | `jinja2.Template(user_str)` (SSTI) or `user_tpl.format(obj=...)` (`CWE-1336`) | Static FS templates with `autoescape=True` (or `SandboxedEnvironment`); forbid client `.format` | CRIT |
| `PY-SEC-04` | SQLAlchemy `text(f"...")`, Django `.raw(f"...")`, or raw `dict` in MongoDB `find` (`CWE-89/943`) | Bind parameters (`:param`); Pydantic primitive validation for NoSQL (forbid `$ne`/`$gt`/`$where`) | CRIT |
| `PY-SEC-05` | `User(**payload)` / `fields = "__all__"` (Mass Assignment) or missing BOLA (`A01:2025`) | Pydantic `ConfigDict(extra="forbid")` + `Depends(get_current_user)` + `owner_id`/`tenant_id` check | HIGH |
| `PY-SEC-06` | `os.path.join` on user input (resets on `/`), `tarfile.extractall()` without `filter=` (`CWE-22`) | `(base / name).resolve().is_relative_to(base)`, `tarfile.extractall(..., filter="data")` (PEP 706), `tempfile` | HIGH |
| `PY-SEC-07` | `xml.etree.ElementTree`/`minidom` on untrusted XML or `DEBUG = True` in Django (`A05/A02`) | Use `defusedxml`; enforce `DEBUG = False` and explicit `ALLOWED_HOSTS` in production | HIGH |
| `PY-SEC-08` | SSRF in `requests`/`httpx`/`aiohttp` or `verify=False` (`CWE-918/295`) | Forbid `verify=False`; `allow_redirects=False` + check `ipaddress.is_global` before connecting | HIGH |
| `PY-SEC-09` | `random` for tokens, `==` for signatures, `hashlib.md5/sha256` for passwords (`A04:2025`) | `secrets`, `hmac.compare_digest`, `argon2-cffi`/`pwdlib`, `cryptography.AESGCM` | HIGH |
| `PY-SEC-10` | `jwt.decode` with `verify_signature=False` or missing `algorithms=[...]` (`OWASP A07:2025`) | Explicit `algorithms=["EdDSA"]` / `["RS256"]` + validate `iss`, `aud`, `exp`, `nbf` | CRIT |
| `PY-SEC-11` | `requests.get(url)` without `timeout=`, sync I/O in FastAPI `async def`, `except: pass` (`A10:2025`) | Always set `timeout=`, use `httpx.AsyncClient`/`asyncio.to_thread`, `fail-closed` error handling | HIGH |
| `PY-SEC-12` | ReDoS regex or non-transactional `await get()` -> `await update()` (`CWE-362/1333`) | Cap input length before `re`, use `google-re2` for complex patterns; atomic `UPDATE ... WHERE` in DB | MED |
| `PY-SEC-13` | Unconstrained MCP tools or LLM-prompt post-filtering for RAG (`ASI01/02/06`) | Pydantic `extra="forbid"`, `is_relative_to` sandbox, pre-retrieval `tenant_id`/`acl` filter, HITL, `max_iterations` | HIGH |
| `PY-SEC-14` | `pip install --extra-index-url` (Dependency Confusion) or unpinned packages (`A03:2025`) | `uv.lock` / `pylock.toml` (PEP 751) / `--require-hashes`, scoped private proxy, anti-slopsquatting checks, `uv audit` / `pip-audit` / `bandit` | HIGH |

## PR / Verify Gate
- **BLOCKED if** `ngpowers triage-security bandit`, `pip-audit`, or `owasp-scan` reports CRITICAL/HIGH findings.
- **BLOCKED if** code introduces `pickle.load/loads`, `torch.load(..., weights_only=False)`, `shell=True`, `verify=False`, or `extractall()` without `filter=`.
- **BLOCKED if** `requests` calls lack `timeout=`, or an MCP/AI tool allows arbitrary SQL/shell/file access without sandboxing.

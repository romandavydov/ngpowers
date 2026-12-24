# Security Invariants: Go (Agent Rules 2026)

**Auto-Triage:** `ngpowers triage-security auto` (`gosec` G101–G7xx, `govulncheck`, `owasp-scan`), `ngpowers triage-go test -- -race -shuffle=on ./...`

| ID | Anti-Pattern / Sink (Flag in Diff) | Required Secure Pattern | Sev |
| :--- | :--- | :--- | :--- |
| `GO-SEC-01` | `uid, _ := strconv.Atoi(...)` followed by `== 0` check (`CWE-20`) | Check `err` on every parse; read subject strictly from auth context, never query params | HIGH |
| `GO-SEC-02` | `fmt.Sprintf`/`+` in SQL (`Query`/`Exec`) or LDAP filters (`CWE-89/90`) | Parameterized placeholders (`$1`/`?`), allow-list map for `ORDER BY`/tables, `ldap.EscapeFilter` + `SizeLimit` | CRIT |
| `GO-SEC-03` | `exec.Command("sh", "-c", ...)` or unvalidated CLI flags (`CWE-78`) | Direct binary exec without shell, regex allow-list, and `--` separator against argument injection | CRIT |
| `GO-SEC-04` | `filepath.Join`/`Clean` or `EvalSymlinks` without `os.Root` (`CWE-22/367`) | Use `os.OpenRoot` (`os.Root`, Go `1.25.12+/1.26.5+/1.27.2+` for 2026 CVEs); for archives enforce `writeLimiter` and reject symlinks | HIGH |
| `GO-SEC-05` | JSON decode into `map[string]any`, `encoding/gob`, or unbounded body (`CWE-502`) | `http.MaxBytesReader` + strict DTO + `dec.DisallowUnknownFields()` + `dec.More()` check | HIGH |
| `GO-SEC-06` | Read-modify-write / check-then-act race on `map` or `*Struct` over channel (`CWE-362`) | Protect critical sections with `sync.Mutex`, pass value copies, verify with `go test -race` | HIGH |
| `GO-SEC-07` | `http.DefaultClient` on user URL or string check for `127.0.0.1` (`CWE-918`) | Validate resolved IP inside `net.Dialer.Control` (block private/loopback/IMDS) + `CheckRedirect` | HIGH |
| `GO-SEC-08` | `jwt.Parse` without algorithm allow-list or split `GetSecret`/`DeleteSecret` (`A07`) | `jwt.WithValidMethods`, `WithIssuer`, `WithAudience`; atomic `GetAndDelete` for one-time secrets | CRIT |
| `GO-SEC-09` | `MD5`/`SHA1`/`math/rand` or secret comparison via `==`/`bytes.Equal` (`A04`) | `Argon2id` (legacy `bcrypt`: 72-byte limit), `crypto/rand`, `hmac.Equal` / `subtle.ConstantTimeCompare` | HIGH |
| `GO-SEC-10` | `http.ListenAndServe` without timeouts or unbounded `map[ip]` limiter (`CWE-400`) | Set `ReadHeaderTimeout`/`ReadTimeout`/`WriteTimeout` + bounded LRU/TTL in `RateLimiter` | MED |
| `GO-SEC-11` | `InsecureSkipVerify: true`, restricted `CurvePreferences`, or legacy `GODEBUG` (`tlsrsakex`/`tls3des`/`tls10server`/`x509negativeserial`) (`A02/A04`) | Forbid `InsecureSkipVerify` and removed Go 1.27 TLS/X.509 `GODEBUG` flags; `MinVersion: tls.VersionTLS13` with default `X25519MLKEM768` (FIPS 203) | HIGH |
| `GO-SEC-12` | `cgo`/`libxml2` external entities or unbounded `encoding/xml` (`CWE-611`) | Avoid cgo XML; enforce `http.MaxBytesReader` + token depth limit (`<= 32`) + reject `xml.Directive` | MED |
| `GO-SEC-13` | `context.Background()` in HTTP/DB calls or `_ = err` in auth checks (`A10:2025`) | Propagate `r.Context()` + `context.WithTimeout`; enforce `fail-closed` on error or panic | HIGH |
| `GO-SEC-14` | Ignoring dependency/stdlib CVEs, untrusted `#cgo`/`.syso`, or raw Go MCP tools (`A03/ASI02`) | Check reachability via `govulncheck ./...` + binary stdlib toolchain (`go version -m` / `govulncheck -mode=binary`, KEV/EPSS); audit untrusted `#cgo`/`.syso` directives; sandbox MCP with `os.Root` + strict `validator/v10` | HIGH |

## PR / Verify Gate
- **BLOCKED if** `ngpowers triage-security auto` (`gosec`/`govulncheck`/`owasp-scan`) reports CRITICAL/HIGH findings or `ngpowers validate-security-audit` fails.
- **BLOCKED if** concurrent structures/channels changed without passing `go test -race ./...`.
- **BLOCKED if** network/DB code adds `context.Background()`, `InsecureSkipVerify: true`, `_ = err` in auth paths, or unvalidated `filepath.Join`.

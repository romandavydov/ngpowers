# Security Invariants: C# / .NET (Agent Rules 2026)

**Auto-Triage:** `ngpowers triage-security dotnet-vuln`, `ngpowers triage-security owasp-scan`, `ngpowers triage-csharp lint`

| ID | Anti-Pattern / Sink (Flag in Diff) | Required Secure Pattern | Sev |
| :--- | :--- | :--- | :--- |
| `CS-SEC-01` | `BinaryFormatter`, `SoapFormatter`, `LosFormatter`, `TypeNameHandling.All/Auto/Objects` (`CWE-502`) | Strictly `System.Text.Json`, `MaxDepth`, `UnmappedMemberHandling.Disallow`, explicit `[JsonDerivedType]` | CRIT |
| `CS-SEC-02` | `FromSqlRaw($"...")` / `ExecuteSqlRaw($"...")` or string concat in Dapper (`CWE-89`) | Use `FromSql($"...")` / `FromSqlInterpolated` (`FormattableString`), Dapper `@Param`, `ORDER BY` allow-list | CRIT |
| `CS-SEC-03` | Missing `FallbackPolicy`, binding `[FromBody] Entity`, or missing BOLA check (`A01:2025`) | `FallbackPolicy = RequireAuthenticatedUser`, `sealed record` DTOs, resource auth via `IAuthorizationService` | HIGH |
| `CS-SEC-04` | `AddJwtBearer` without `ValidAlgorithms` / `ValidateIssuer` / `ValidateAudience` (`A07:2025`) | Set `ValidAlgorithms` (no `none` or mixed `HS`/`RS`), `ValidateLifetime`, `RequireSignedTokens`, `ClockSkew <= 60s` | CRIT |
| `CS-SEC-05` | `.SetIsOriginAllowed(_ => true).AllowCredentials()`, `Redirect(url)`, `@Html.Raw` (`A01/A05`) | Static `WithOrigins(...)`, `Url.IsLocalUrl()`, `IAntiforgery` for cookies, sanitize HTML before `MarkupString` | HIGH |
| `CS-SEC-06` | `DtdProcessing.Parse` or `new XmlUrlResolver()` in `XmlReader`/`XmlDocument` (`CWE-611`) | `DtdProcessing = DtdProcessing.Prohibit`, `XmlResolver = null`, enforce `MaxCharactersInDocument` | HIGH |
| `CS-SEC-07` | Backtracking `new Regex(...)` without `matchTimeout` on external input (`CWE-1333`) | Use `RegexOptions.NonBacktracking` or `[GeneratedRegex]` with explicit `matchTimeout` | MED |
| `CS-SEC-08` | `Path.Combine(baseDir, userPath)` (drops `baseDir` on leading `/` or `C:`) (`CWE-22`) | `Path.GetFullPath` + trailing separator on `baseFull` + `StartsWith(baseFull, cmp)` and `ZipArchiveEntry` check | HIGH |
| `CS-SEC-09` | `Process.Start("cmd/sh", ...)` or unescaped input in `DirectorySearcher` (`CWE-78/90`) | `UseShellExecute = false` + `ArgumentList.Add(...)` (reject leading `-`); RFC 4515 LDAP escaping | CRIT |
| `CS-SEC-10` | `DangerousAcceptAnyServerCertificateValidator` or `(_) => true` in TLS (`CWE-295`) | Forbid certificate validation bypass even in non-prod configs; trust specific dev CA instead | HIGH |
| `CS-SEC-11` | `System.Random`, `==`/`SequenceEqual` for tokens, `MD5`/`SHA256` for passwords (`A04:2025`) | `RandomNumberGenerator.GetBytes`, `FixedTimeEquals`, `ZeroMemory`, `Argon2id`/`PBKDF2-SHA512`, `AesGcm` | HIGH |
| `CS-SEC-12` | Secrets in `appsettings*.json` or local `IDataProtector` in K8s cluster (`NHI / A02`) | Managed Identity / OIDC / Vault + `user-secrets` locally; shared encrypted DataProtection key ring | HIGH |
| `CS-SEC-13` | Missing `<packageSourceMapping>` with private NuGet feed or lock file (`A03:2025`) | Configure `PackageSourceMapping` (anti-Dependency Confusion), `Directory.Packages.props`, `RestoreLockedMode=true` | HIGH |
| `CS-SEC-14` | `async void`, `UseDeveloperExceptionPage` in prod, empty `catch {}`, `double` for money (`A10`) | Return `Task`, `UseExceptionHandler`, pass `CancellationToken`, `AddRateLimiter`, `decimal` + `checked` | HIGH |

## PR / Verify Gate
- **BLOCKED if** `ngpowers triage-security dotnet-vuln` / `owasp-scan` or `ngpowers triage-csharp lint` reports CRITICAL/HIGH findings.
- **BLOCKED if** diff contains `BinaryFormatter`, `TypeNameHandling.All/Auto/Objects`, `FromSqlRaw($"...")`, `SetIsOriginAllowed(_ => true)`, or `async void`.
- **BLOCKED if** a new controller/Minimal API lacks `[Authorize]`/`FallbackPolicy` or binds an EF Entity directly in `[FromBody]`.

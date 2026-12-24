# C# / .NET Stack Audit Card (`csharp`)

Apply when `csharp` is present in `detected_stacks`.

---

## 1. Pillar 1: Test Coverage, Harness Isolation & Thread Safety

- **Isolated Test Harness:** `dotnet test` suites (and `VerifyHarness` *when present*) MUST execute in isolated temp directories — flag any test reading/writing `%USERPROFILE%\Documents`, `SpecialFolder.MyDocuments`, or OS `Registry`.
- **Coverage (`>= 80%`):** Run `ngpowers triage-csharp test --with-coverage` (writes XPlat Cobertura XML into `.ngpowers/cache/coverage/<guid>/coverage.cobertura.xml`, auto-discovered by `ngpowers audit`).
- **Concurrency & Determinism:** Flag shared mutable static/cache state without locks or `ConcurrentDictionary`, flaky `Thread.Sleep` waits, and empty smoke tests.
- **Triage:** Run `ngpowers triage-csharp test --with-coverage`, `ngpowers triage-csharp lint`, and `ngpowers triage-csharp build`.

---

## 2. Pillar 2 & 3: Architecture, Async Hygiene & God-Files

- **Separation of Concerns (.NET 8/9/10):** Keep thin ASP.NET Core controllers / Minimal API endpoints cleanly separated from `Application`/`Services/`, `Domain`/`Models/`, and `Infrastructure/` (partial classes only when structurally cohesive).
- **Async & Cancellation Hygiene:** Flag `async void` methods outside UI event handlers (`On*`), `.Result` / `.Wait()` / `.GetAwaiter().GetResult()` blocking over async tasks (deadlock/starvation risk), and missing `CancellationToken` propagation in request/DB/HTTP pipelines.
- **Analyzers & Complexity:** Check Roslyn Analyzers (`CA*` / `CA1502` cyclomatic complexity, nullable reference types enabled) where configured.
- **God-file ceiling:** `.cs` prod files `<= 350` LOC optimal, `> 550` LOC critical; test files `<= 600` optimal, `> 900` critical.
- **Conditional UI Separation** *(when desktop/UI rendering code exists)*: Background sync/HTTP/storage services MUST NOT depend on DirectX/UI thread primitives or indicator render loops.

---

## 3. Pillar 4–7: CISO Security, Hot-Path Performance & Hygiene (`templates/security/csharp.md`)

- **CISO:**
  - Flag interpolated raw SQL (`$"SELECT ... {x}"`), unsafe deserialization (`BinaryFormatter`, `TypeNameHandling.All`), disabled TLS certificate validation (`ServerCertificateCustomValidationCallback` returning `true`), and hardcoded credentials.
  - Run `ngpowers triage-security dotnet-vuln --dir "<target_path>"` (`dotnet list package --vulnerable --include-transitive --format json`).
- **Hot-Path Performance:**
  - Verify bounded `HttpClient` reuse (`IHttpClientFactory` or singleton `SocketsHttpHandler` with timeouts and connection lifetime).
  - For EF Core / data access: flag N+1 queries, missing `AsNoTracking()` on read-only hot queries, and unbounded `.ToListAsync()` without pagination.
  - *(Conditional — when desktop/UI rendering code exists)*: Audit hot `Render()` / frame loops for per-frame heap allocations (LINQ, new `Brush`/`Pen`/`TextFormat` per tick), unmanaged GDI/SharpDX resource leaks (missing `Dispose()`/`using`), and sync I/O on the render thread.
- **Hygiene:** Verify `bin/` and `obj/` excluded from Git, zero committed `*.dll`/`*.exe` artifacts, clean `.sln`/`.slnx`/`.csproj` package version consistency (central package management where configured).

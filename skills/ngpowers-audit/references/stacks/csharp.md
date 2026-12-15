# C# / .NET Stack Audit Card (`csharp`)

Apply when `csharp` is present in `detected_stacks`.

---

## 1. Pillar 1: Test Coverage, Harness Isolation & Thread Safety

- **Isolated Test Harness:** `dotnet test` / `VerifyHarness` suites MUST execute in isolated temp directories — flag any test reading/writing `%USERPROFILE%\Documents`, `SpecialFolder.MyDocuments`, or OS `Registry`.
- **Coverage (`>= 80%`):** Parse Coverlet / `cobertura.xml` reports when available.
- **Concurrency & Determinism:** Flag shared mutable static/cache state without locks or `ConcurrentDictionary`, flaky `Thread.Sleep` waits, and empty smoke tests.
- **Triage:** Run `ngpowers triage-csharp test` and `ngpowers triage-csharp build`.

---

## 2. Pillar 2 & 3: Architecture, Async Hygiene & God-Files

- **Separation of Concerns:** Keep thin entrypoints/indicators/controllers cleanly separated from `Services/`, `Models/`, and `Rendering/` (partial classes only when structurally cohesive).
- **No UI/Render Coupling in Services:** Background sync/HTTP/storage services MUST NOT depend on DirectX/UI thread primitives.
- **Async Hygiene:** Flag `async void` methods outside UI event handlers (`On*`), and `.Result` / `.Wait()` / `.GetAwaiter().GetResult()` blocking over async tasks (deadlock risk).
- **God-file ceiling:** `.cs` prod files optimal `< 350` LOC, critical ceiling `> 550` LOC.

---

## 3. Pillar 4–7: CISO Security, Hot-Path Render Performance & Hygiene (`templates/security/csharp.md`)

- **CISO:**
  - Flag interpolated raw SQL (`$"SELECT ... {x}"`), unsafe deserialization (`BinaryFormatter`, `TypeNameHandling.All`), disabled TLS certificate validation (`ServerCertificateCustomValidationCallback` returning `true`), and hardcoded credentials.
  - Run `ngpowers triage-security dotnet-vuln` (`dotnet list package --vulnerable`).
- **Hot-Path & Rendering Performance:**
  - Audit hot `Render()` / frame loops for per-frame heap allocations (LINQ allocations, new `Brush`/`Pen`/`TextFormat` objects per tick), unmanaged GDI/SharpDX resource leaks (missing `Dispose()` / `using`), and synchronous network/disk I/O on the render thread.
  - Verify bounded `HttpClient` reuse (`IHttpClientFactory` or singleton `SocketsHttpHandler` with timeouts).
- **Hygiene:** Verify `bin/` and `obj/` excluded from Git, zero committed `*.dll`/`*.exe` artifacts, clean `.sln`/`.csproj` package version consistency.

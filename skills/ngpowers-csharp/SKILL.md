---
name: ngpowers-csharp
description: 'C# / .NET standard (.NET 8/9/10, Clean Architecture, GC/memory control, Span/ArrayPool, concurrency, testing) for .cs/.csproj/.sln files. Triggers: csharp, dotnet.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# C# & .NET Development (`ngpowers-csharp`)

Engineering standard for server services (ASP.NET Core / Minimal API / gRPC / Worker Services), SDK libraries, high-performance clients (WPF / WinUI / Avalonia / DirectX), and plugins on **C# (.NET 8/9/10, C# 12–14)** in NGPowers. Synthesizes `dotnet/skills` (Microsoft), `Aaronontheweb/dotnet-skills`, `Jeffallan/claude-skills` (`csharp-developer`), `managedcode/dotnet-skills`, and `github/awesome-copilot` (`dotnet-best-practices`).

> [!IMPORTANT]
> Before adding packages or choosing frameworks, you MUST inspect existing `.csproj`, `Directory.Build.props`, and `Directory.Packages.props` and follow repository conventions.

## Deep-Dive References (Progressive Disclosure)

Load via `read_file` on demand:
- **Clean Architecture, God-class decomposition (`partial`, generic services), `.csproj` / `Directory.Build.props`, DLL design:** [`references/architecture-and-project-layout.md`](./references/architecture-and-project-layout.md)
- **Memory, Zero-Allocation (`Span<T>`, `ArrayPool<T>`), `readonly record struct`, concurrency (`Volatile`, `Channel<T>`, `ClientWebSocket`):** [`references/memory-gc-and-concurrency.md`](./references/memory-gc-and-concurrency.md)
- **Testing pyramid (`xUnit`, serialization round-trip) and numeric/domain invariants (`decimal`, `double.IsFinite`):** [`references/testing-and-domain-invariants.md`](./references/testing-and-domain-invariants.md)
- **C# / .NET Security (2026 standard: STJ, EF Core `FromSql`, AuthZ, ReDoS, NuGet Supply Chain):** [`templates/security/csharp.md`](../../templates/security/csharp.md)

---

## 1. Baseline Tech Profile (.NET 8/9/10)

For new or extended projects, enforce modern .NET defaults:
- **Language & Compiler:** `<LangVersion>latest</LangVersion>`, `<Nullable>enable</Nullable>`, `<Deterministic>true</Deterministic>`, Roslyn analyzers (`<AnalysisLevel>latest-recommended</AnalysisLevel>`).
- **Models & Immutability:** `readonly record struct` for small value types (< 32–48 bytes), `sealed record` for DTOs/events, `FrozenDictionary<K,V>` / `FrozenSet<T>` for static or rarely mutated lookups.
- **Networking & Transport:** `IHttpClientFactory` or a single long-lived `SocketsHttpHandler` (`PooledConnectionLifetime = TimeSpan.FromMinutes(5)`); `ClientWebSocket` or gRPC reading buffers via `ArrayPool<byte>.Shared`.
- **Serialization:** `System.Text.Json` (prefer Source Generation `[JsonSerializable]` or `Utf8JsonReader` for speed and predictable allocations); use `DataContractSerializer` / `XmlSerializer` only when mandated by an external contract or host.
- **Concurrency:** Bounded `System.Threading.Channels.Channel<T>`, `Interlocked` / `Volatile` for lock-free snapshot reads, C# 13 `System.Threading.Lock` (or private `object`) for short synchronous critical sections.
- **Testing:** `xUnit` (`[Fact]`, `[Theory]`), `NUnit`, or `MSTest` (`dotnet test`), or a standalone console runner when building via standalone Roslyn `csc.exe`.

---

## 2. Clean Architecture & Ban on Monolithic Files

Even for a single `.dll` library or compact service, code MUST enforce SRP / Clean Architecture layers:

1. **`Models/` / `Domain/` (Pure models & invariants):**
   - `readonly record struct`, `sealed record`, enums, dedup keys, math, business rules.
   - **HARD INVARIANT:** MUST NOT depend on `HttpClient`, `ClientWebSocket`, ORM/DB, filesystem, or UI frameworks (WPF/WinForms/DirectX).
2. **`Services/` / `Infrastructure/` (Transport, DB, sync, cache):**
   - Network clients, DB repositories, session management, caches, telemetry.
   - **No duplicated services:** When 2+ similar services handle different data streams, shared `HttpClient` + `ClientWebSocket` + backoff + auth-gate logic MUST be extracted into a reusable generic engine (`RealtimeStreamEngine<TSnapshot>` / `WebSocketSessionRunner`). Each domain adapter contains only parsing and aggregation (150–250 lines instead of 1200).
3. **`Application/` / `Presentation/` (Use cases & view prep):**
   - Use cases, command/query handlers, validators; for clients — pure coordinate projectors (`ViewportProjector`), layout engines (`LayoutEngine`), renderers.
4. **`Endpoints/` / `Controllers/` / `Adapters/` (Thin boundary):**
   - Minimal API endpoints, ASP.NET Core controllers, gRPC services, WPF `ViewModel`, or host plugin entry classes MUST act only as composition and delegation points.

### File Size Limits & Decomposition
- **Target file size:** **200–350 lines** (hard ceiling: **450 lines**). Files of 1000+ lines are **strictly forbidden**.
- **1 file = 1 public type:** Filename MUST match the type name (`TimeSyncEngine.cs` -> `TimeSyncEngine`).
- **`partial class` for wide host/UI serialization contracts:** When a host or designer (`DataContractSerializer`, `PropertyGrid`, WPF/WinForms) requires dozens of properties on a single class:
  1. Group repeated settings into nested objects or presets;
  2. Split vertically by concern:
     - `<Component>.cs` — lifecycle and state fields (< 200 lines);
     - `<Component>.Settings.cs` — serializable properties, `InitializeDefaults()`, `[OnDeserializing]`;
     - `<Component>.Rendering.cs` (or `<Component>.Handlers.cs`) — delegated business or render methods.
- **`sealed` by default (`CA1852`):** Mark non-inheritable classes `sealed`, and library internals `internal` (expose to tests via `[assembly: InternalsVisibleTo("...")]`).

---

## 3. Memory, GC & Hot-Path Performance

Minimize GC pauses (Gen0/Gen1/LOH) on hot paths (high-frequency HTTP/gRPC/WebSocket handlers, stream parsers, 60–144 FPS UI render loops):
- **No LINQ or closures on hot paths:** MUST NOT chain `.Where(...).Select(...).OrderBy(...).ToList()` in latency-critical loops. Use `for` / `foreach` over `ReadOnlySpan<T>` (`CollectionsMarshal.AsSpan(list)`).
- **Reuse buffers instead of per-request/frame `new`:**
  - Reuse working collections via `.Clear()` (preserving `Capacity`) or `ObjectPool<T>`.
  - Rent network/file read buffers via `ArrayPool<byte>.Shared.Rent(...)` in `try/finally` and assemble multi-frame payloads in a reusable `ArrayBufferWriter<byte>` (avoiding Large Object Heap allocations >= 85 KB).
- **Prevent hidden boxing & string churn:**
  - Value types (`readonly struct` / `readonly record struct`) MUST implement `IEquatable<T>`. MUST NOT pass structs via untyped `object` or interfaces without generic constraint `where T : struct`.
  - In UI/graphics code, cache brushes, fonts, and resources; recreate only when data version or settings change.

---

## 4. Thread Safety, Async/Await & Reliability

- **No thread blocking or Sync-over-Async:**
  - MUST NOT call `.Result`, `.Wait()`, or `.GetAwaiter().GetResult()` on a `Task` (causes server thread-pool starvation and UI `SynchronizationContext` deadlocks).
  - Synchronous UI/render hooks MUST NOT perform network or disk I/O — read an immutable in-memory snapshot in `O(1)`.
- **No `async void`:** Unhandled exceptions crash the process. All async methods MUST return `Task` / `ValueTask` and wrap background loops in `try / catch (OperationCanceledException) / catch (Exception)`.
- **Lock-Free Snapshot Reads (Copy-on-Write Snapshot Swap):**
  - Background worker builds a new immutable dictionary/list, publishes via `Volatile.Write(ref _snapshot, newSnapshot)`, and increments `Interlocked.Increment(ref _dataVersion)`. Readers call `Volatile.Read(ref _snapshot)` without locks.
- **`CancellationToken` propagation & resource disposal:**
  - Every `async` method MUST accept `CancellationToken ct = default` as the last parameter.
  - Every `SemaphoreSlim.WaitAsync(ct)` MUST call `Release()` inside `finally`. Classes owning `CancellationTokenSource`, sockets, `SemaphoreSlim`, or timers MUST implement `IDisposable` / `IAsyncDisposable`.
- **No empty `catch {}` or invalid numbers:**
  - MUST NOT silently swallow exceptions (`catch { }` forbidden — record diagnostic status or structured log).
  - Use `decimal` or integer minor units (`long`) for money, balances, and prices. Guard `double`/`float` outputs with `double.IsFinite(value)` before passing to external APIs or rendering (prevents `NaN`/`Infinity`).

---

## 5. Triage, Verification & Token Efficiency in NGPowers

Use NGPowers wrappers instead of raw MSBuild/Roslyn output to protect the context window:
- **Reading large `.cs` files (> 300 lines):** Run `ngpowers repo-skeletonizer <path>` first, then read target lines with `read_file`.
- **Fast syntax gate after edit:** `ngpowers fast-lint <path_to_file.cs>`
- **Build & typecheck (`dotnet build` / MSBuild):** `ngpowers triage-csharp check` *(or `build`)*
- **Strict analyzer lint (`-warnaserror`):** `ngpowers triage-csharp lint`
- **Test run (`dotnet test`):** `ngpowers triage-csharp test`
- **NuGet CVE audit:** `ngpowers triage-security dotnet-vuln`

**Analyzer warning suppression:**
- Global `#pragma warning disable` without matching `#pragma warning restore` and a justification comment is forbidden. Fix root causes of Roslyn warnings (`CS86xx`, `CAxxxx`).

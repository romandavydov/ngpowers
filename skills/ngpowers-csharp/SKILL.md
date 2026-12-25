---
name: ngpowers-csharp
description: 'C#/.NET standard (.NET 10 LTS/11, C# 14/15, Clean Architecture, Span/GC, concurrency, xUnit v3) for .cs/.csproj/.slnx. Triggers: csharp, dotnet, сишарп, дотнет.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# C# & .NET Development (`ngpowers-csharp`)

Engineering standard for server services (ASP.NET Core / Minimal API / gRPC / Worker Services), SDK libraries, high-performance clients (WPF / WinUI / Avalonia / DirectX), and plugins on **.NET 10 LTS** (supported to 2028-11-14) and **.NET 11 STS** (**C# 14–15**). `.NET 8` and `.NET 9` reached End of Support on 2026-11-10 — treat them strictly as legacy maintenance targets.

## Preconditions

Before adding packages, changing TFMs, or choosing test runners, you **MUST** inspect existing `.csproj`, `.slnx`/`.sln`, `Directory.Build.props`, `Directory.Packages.props`, and `global.json` and follow repository conventions.

## Deep-Dive References (Progressive Disclosure)

Load on demand when touching the matching concern:
- **Clean Architecture, `.csproj` / `Directory.Build.props` / `.slnx`, `NuGetAudit`, DI lifetimes, `partial` decomposition, DLL design:** [`references/architecture-and-project-layout.md`](./references/architecture-and-project-layout.md) *(when scaffolding projects, adding DI registrations, or splitting large classes)*
- **Memory, Zero-Allocation (`Span<T>`, `ArrayPool<T>`), bounded WS buffers, `readonly record struct`, concurrency (`Volatile`, `Channel<T>`, `Lock`):** [`references/memory-gc-and-concurrency.md`](./references/memory-gc-and-concurrency.md) *(when editing hot paths, caches, or async/socket loops)*
- **Testing pyramid (`xUnit v3`, MTP `global.json`, serialization round-trip) and numeric/domain invariants (`decimal`, `double.IsFinite`, `TimeProvider`):** [`references/testing-and-domain-invariants.md`](./references/testing-and-domain-invariants.md) *(when writing tests, math, parsing, or time logic)*
- **C# / .NET Security (STJ, EF Core `FromSql`, AuthZ, ReDoS, NuGet Supply Chain):** [`templates/security/csharp.md`](../../templates/security/csharp.md) *(when reviewing APIs, SQL, XML/JSON, crypto, or dependencies)*

---

## 1. Baseline Tech Profile (.NET 10 LTS / .NET 11 STS)

- **Compiler, Build & Solutions:** `<LangVersion>latest</LangVersion>`, `<Nullable>enable</Nullable>`, `<Deterministic>true</Deterministic>`, `<AnalysisLevel>latest-recommended</AnalysisLevel>`, `.slnx` XML solution format (default in `dotnet new sln`), Central Package Management (`Directory.Packages.props`), and `NuGetAudit` (`NuGetAuditMode=all` default on `.NET 10+`; elevate `NU1901–NU1904` via `WarningsAsErrors`).
- **Modern C# 14/15:** Use `extension(...)` blocks, `field` backing accessor, null-conditional assignment (`?.=`), `nameof(List<>)`, and implicit `Span<T>` conversions on `net10.0+`; on `net11.0` / C# 15 also leverage `union` types, closed hierarchies, collection expression `with(...)`, and extension indexers. Avoid `<LangVersion>preview</LangVersion>` in production.
- **Models & Immutability:** `readonly record struct` for small value types (`<= 24–32` bytes), `sealed record` for DTOs/events, `FrozenDictionary<K,V>` / `FrozenSet<T>` for static or rarely mutated lookups.
- **Networking & Serialization:** `IHttpClientFactory` or a single long-lived `SocketsHttpHandler` (`PooledConnectionLifetime = TimeSpan.FromMinutes(5)`); `ArrayPool<byte>.Shared` + bounded `ArrayBufferWriter<byte>`. Prefer `System.Text.Json` Source Generation (`[JsonSerializable]`) or `Utf8JsonReader`; use `DataContractSerializer` / `XmlSerializer` only when mandated by an external contract or host.
- **Concurrency:** Bounded `Channel<T>`, `Interlocked` / `Volatile` for lock-free snapshot reads, `System.Threading.Lock` (**requires .NET 9+ runtime** — guard with `#if NET9_0_OR_GREATER` or use `private readonly object` when maintaining legacy `net8.0`).
- **Testing & Assertions:** `xUnit v3`, `NUnit`, or `MSTest` on `Microsoft.Testing.Platform` (`global.json` `"test": { "runner": "Microsoft.Testing.Platform" }` on `.NET 10/11` SDKs), or a standalone console runner on SDK-less `csc.exe` hosts. **MUST NOT** add `FluentAssertions >= 8` to commercial repositories without explicit license confirmation — prefer `xUnit Assert`, `AwesomeAssertions`, or `Shouldly`.

---

## 2. Clean Architecture & File Size Limits

Enforce unidirectional layers even inside a single `.dll`:
1. **`Models/` / `Domain/`:** Pure types (`readonly record struct`, `sealed record`, enums, invariants). **MUST NOT** depend on `HttpClient`, `ClientWebSocket`, ORM/DB, filesystem, or UI frameworks.
2. **`Services/` / `Infrastructure/`:** Transport, DB, sync, cache. Extract shared HTTP/WS + backoff + auth-gate logic into a generic engine (`RealtimeStreamClient<TSnapshot>`) rather than duplicating across 2+ services.
3. **`Application/` / `Presentation/`:** Use cases, validators, pure projectors, layout engines, renderers.
4. **`Endpoints/` / `Controllers/` / `Adapters/`:** Thin composition and delegation boundaries.

- **File size:** Target **200–350 lines** (hard ceiling **450**). Files of 1000+ lines are forbidden.
- **1 file = 1 public type** matching filename. Split wide host/serialization contracts vertically via `partial class` (`<Component>.cs`, `<Component>.Settings.cs`, `<Component>.Presentation.cs`).
- **`sealed` & `internal` by default (`CA1852`):** Expose `public` only for contract entry points; expose internals to tests via `[assembly: InternalsVisibleTo("...")]`.

---

## 3. Memory, GC, Concurrency & Reliability Invariants

- **Hot-path allocations:** **MUST NOT** chain LINQ (`.Where().Select().OrderBy().ToList()`) or capturing closures in hot loops; iterate `ReadOnlySpan<T>` (`CollectionsMarshal.AsSpan(list)`). Reuse collections via `.Clear()` or `ObjectPool<T>`, and rent read buffers via `ArrayPool<byte>.Shared` in `try/finally` (`clearArray: true` when handling tokens/PII) with a hard max-message cap on `ArrayBufferWriter<byte>` (details in `references/memory-gc-and-concurrency.md`).
- **Boxing & strings:** Value types **MUST** implement `IEquatable<T>` and avoid untyped `object`/interface storage. Cache UI brushes/fonts. Pass `CultureInfo.InvariantCulture` to technical `TryParse`/`ToString` (`CA1305`).
- **No blocking / no `async void`:** **MUST NOT** call `.Result`, `.Wait()`, `.GetAwaiter().GetResult()`, or declare `async void`. Return `Task`/`ValueTask`, accept `CancellationToken ct = default` last, release `SemaphoreSlim` in `finally`, and dispose owned timers/sockets/`CancellationTokenSource`.
- **Snapshot isolation:** Publish immutable snapshots via `Volatile.Write` + `Interlocked.Increment`; read lock-free via `Volatile.Read`.
- **Errors & numerics:** **MUST NOT** use empty `catch {}`. Log failures with structured `ILogger`. Use `decimal` or integer minor units (`long`) for money (`checked`); guard `double`/`float` outputs with `double.IsFinite`.

---

## 4. Verification & NGPowers Triage

Prefer NGPowers wrappers over raw MSBuild/Roslyn logs to protect the context window:
- **Large `.cs` files (> 300 lines):** `ngpowers code-map` *(or alias `ngpowers repo-skeletonizer <path>`)* before targeted line reads.
- **Delimiter sanity check after edit (brace/quote balance only, NOT full Roslyn parse):** `ngpowers fast-lint <path_to_file.cs>`
- **Build & typecheck:** `ngpowers triage-csharp check` *(or `build`; uses `dotnet`, VS 2026/2022 `vswhere`/`MSBuild.exe`, or project script)*
- **Strict analyzer lint (`-warnaserror`):** `ngpowers triage-csharp lint`
- **Test run (auto-detects VSTest vs MTP `global.json`):** `ngpowers triage-csharp test`
- **Test honesty gate:** `ngpowers test-honesty`
- **Mutation testing (Stryker.NET):** `ngpowers mutate` *(profile-scoped: `ngpowers-mutation-testing`, when enabled)*
- **Polyglot C# static audit:** `ngpowers audit`
- **NuGet CVE audit:** `ngpowers triage-security dotnet-vuln` *(parses JSON advisories; fails on CVEs or restore errors)* + `NuGetAudit` (`NU1901–NU1904`).

**Suppressions:** Global `#pragma warning disable` without matching `#pragma warning restore` and justification is forbidden. `VSTHRD110` requires installing `Microsoft.VisualStudio.Threading.Analyzers` to take effect.

---

## 5. Failure Handling (Fail-Closed), Output Contract & Scope Boundaries

- **Fail-Closed:** If `triage-csharp` returns `tool_not_installed`, `triage-security dotnet-vuln` exits `2` (`scanner_missing`) or reports restore/audit errors, or `dotnet test` fails due to an MTP/VSTest runner mismatch, **MUST** stop and report the exact blocker and missing coverage — **NEVER** claim checks passed or fabricate stubs/mocks.
- **Output Contract:** Before concluding C# edits, report: target TFM and detected test runner mode (VSTest vs MTP), modified files, and exact exit status/summary for each executed check (`triage-csharp`, `test-honesty`, `dotnet-vuln`).
- **Scope Boundaries & Delegation:** This skill owns `.cs`/`.csproj`/`.slnx`/`.props` engineering standards only. Defer:
  - Phase 3 Git/worktree/checklist execution → `ngpowers-coder`
  - Full-repo 7-pillar read-only audit → `ngpowers-audit` *(when enabled)*
  - PR/diff adversarial review → `ngpowers-code-review` *(when enabled)*
  - Deep ASVS/STRIDE security audit → `ngpowers-security-ciso` *(when enabled)*
  - SQL queries, indexes, and EF Core Zero-Downtime DDL migrations → `ngpowers-sql` / `ngpowers-db-migration-verifier` *(when enabled)*
  - Stryker.NET diff-first runs and baseline ratchets → `ngpowers-mutation-testing` *(when enabled)*

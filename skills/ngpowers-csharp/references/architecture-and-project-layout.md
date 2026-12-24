# Clean Architecture, Class Decomposition & C# Project Layout

Reference for modular libraries, microservices, and desktop plugins/apps in C# (**.NET 10 LTS / .NET 11 STS**; `.NET 8` and `.NET 9` reached End of Support on 2026-11-10).

---

## 1. Unified Build Standards (`Directory.Build.props`, CPM, `NuGetAudit` & `.slnx`)

Place `Directory.Build.props` at the solution root so all projects inherit strict nullability, deterministic builds, Roslyn analyzers, and NuGet vulnerability auditing:

```xml
<Project>
  <PropertyGroup>
    <LangVersion>latest</LangVersion>
    <Nullable>enable</Nullable>
    <Deterministic>true</Deterministic>
    <AnalysisLevel>latest-recommended</AnalysisLevel>
    <EnforceCodeStyleInBuild>true</EnforceCodeStyleInBuild>
    <NuGetAudit>true</NuGetAudit>
    <NuGetAuditMode>all</NuGetAuditMode>
    <NuGetAuditLevel>moderate</NuGetAuditLevel>
    <WarningsAsErrors>$(WarningsAsErrors);nullable;CS4014;NU1901;NU1902;NU1903;NU1904</WarningsAsErrors>
  </PropertyGroup>
</Project>
```

- `NuGetAuditMode=all` is default on `net10.0+`; set it explicitly for multi-targeted repositories.
- `WarningsAsErrors` above treats nullable warnings, unawaited async (`CS4014`), and NuGet CVE advisories (`NU1901`–`NU1904`) as build errors.

> **Note on `VSTHRD110`:** Adding `VSTHRD110` to `<WarningsAsErrors>` is a **silent no-op** unless the `Microsoft.VisualStudio.Threading.Analyzers` NuGet package is installed (`PrivateAssets="all"`). When installed, add `VSTHRD110` to `WarningsAsErrors` (or set `dotnet_diagnostic.VSTHRD110.severity = error` in `.editorconfig`).

> **Auditing CVEs:** When `NU1901–NU1904` fires, trace the introducing direct dependency with `dotnet nuget why <PackageName>` and upgrade it. Suppress unpatchable advisories explicitly via `<NuGetAuditSuppress Include="https://github.com/advisories/GHSA-..." />` with an inline justification comment.

For multi-`.csproj` solutions:
- Use the XML-based **`.slnx`** solution format (default in `dotnet new sln` and Visual Studio 2026) for cleaner Git diffs without GUID churn.
- Manage NuGet versions centrally via `Directory.Packages.props` (`<ManagePackageVersionsCentrally>true</ManagePackageVersionsCentrally>`) to prevent transitive assembly version conflicts (`FileLoadException` at runtime).

### Rules for Plugins & Host Extensions
- Mark host-process/SDK `.dll` references with `<Private>false</Private>` (or `<ExcludeAssets>runtime</ExcludeAssets>`) so duplicate `HostSdk.*.dll` assemblies are never copied into the plugin output directory.
- Set `<ImplicitUsings>disable</ImplicitUsings>` in projects mixing UI namespaces (`System.Windows.Point` vs `System.Drawing.Point`) to prevent ambiguous type errors.

---

## 2. Layered Architecture Inside a Library or Service

Even when outputting a **single `.dll`**, internal folders and namespaces MUST enforce a unidirectional dependency graph (Clean Architecture):

```text
src/
├── Common/              # Stateless utilities, converters, pools, Span<T> extensions
├── Models/              # Pure domain types (readonly record struct, sealed record, enum)
├── Transport/           # Generic HTTP + WebSocket/gRPC + AuthGate + Backoff (written once!)
├── Services/            # Thin domain coordinators over Transport/ (120–220 lines each)
├── Application/         # Pure business logic, math, filtering, projections (unit-testable)
├── Presentation/        # Response formatters, ViewModels, or UI renderers
└── Endpoints/           # Thin entry adapters (Minimal API, Controllers, Host Plugins)
```

**Dependency direction:**
`Endpoints` -> `Presentation` -> `Application` -> `Services` -> `Transport` -> `Models` / `Common`.
`Models` and `Application` MUST NOT reference UI canvases, `HttpClient`, ORMs, or host base classes — keeping 90% of logic fast and unit-testable.

---

## 3. Eliminating 1000+ Line Files

### Pattern A: Vertical `partial class` Split for Wide Host/UI Contracts
When desktop hosts or `DataContractSerializer` + property grid reflection require dozens of serializable properties on a single entry class, MUST NOT dump properties, lifecycle, and business logic into one 1000+ line file.

Split the adapter into 3 focused files:

1. **`SampleModulePlugin.cs` (~150 lines — lifecycle core):**
   ```csharp
   namespace MyOrg.PluginHost.Modules;

   [DataContract(Name = "SampleModulePlugin")]
   public sealed partial class SampleModulePlugin : PluginBase
   {
       private long _lastProcessedVersion = -1;

       public SampleModulePlugin() => InitializeDefaults();

       [OnDeserializing]
       private void OnDeserializing(StreamingContext ctx) => InitializeDefaults();

       protected override void Execute() { /* delegate sync */ }
   }
   ```
2. **`SampleModulePlugin.Settings.cs` (~200 lines — serialization & config):**
   - Holds settings fields, `[DataMember]` properties, and `InitializeDefaults()`.
   - Groups repeated settings into a `StyleOptions` struct or config record to pass one compact object instead of dozens of parameters.
3. **`SampleModulePlugin.Presentation.cs` (~180 lines — rendering/handling delegation):**
   - Delegates work to pure classes in `Application/` and `Presentation/`.

### Pattern B: Generic Transport Instead of Duplicated `DataService`
When 2–3 client services consume different data streams (`OrdersStream`, `NotificationsStream`, `TelemetryStream`), MUST NOT copy-paste 1000 lines of `HttpClient` + `ClientWebSocket` + `SemaphoreSlim` + `ReconcileSeq` + `AuthPenaltyGate` into each `*DataService.cs`.

Extract a single generic engine `RealtimeStreamClient<TSnapshot>` and protocol interface:

```csharp
public interface IStreamProtocolAdapter<TSnapshot>
{
    string Scope { get; }
    Uri BuildBootstrapUri(string baseUrl, string? partitionKey);
    Uri BuildWebSocketUri(string baseUrl);
    TSnapshot EmptySnapshot { get; }
    TSnapshot MergeBootstrapPayload(TSnapshot current, ReadOnlySpan<byte> utf8Json, out long serverSeq);
    TSnapshot ApplyWebSocketFrame(TSnapshot current, ReadOnlySpan<byte> utf8Json, out FrameAction action);
}
```

Each domain adapter (`OrdersStreamAdapter`, `TelemetryStreamAdapter`) stays at **120–180 lines** of pure JSON-to-domain parsing, with reconnect and auth fixes maintained in one place.

---

## 4. Encapsulation, Serialization & Public Library API

- **`sealed` and `internal` by default:**
  - Expose `public` ONLY for explicit SDK/API contract entry points.
  - Mark internal services, models, and parsers `internal sealed` and expose them to tests via:
    ```csharp
    [assembly: System.Runtime.CompilerServices.InternalsVisibleTo("MyProject.Core.Tests")]
    ```
- **`DataContractSerializer` constructor bypass:**
  - `DataContractSerializer` allocates via `RuntimeHelpers.GetUninitializedObject` **without running constructors** — `bool` fields default to `false`, `int` to `0`, references to `null`.
  - MUST extract default assignments and collection initialization into an idempotent `InitializeDefaults()` method invoked from **both the constructor and `[OnDeserializing]`**.
- **`System.Text.Json` Source Generation or `Utf8JsonReader`:**
  - Avoid reflection-based deserialization of large `Dictionary<string, JsonElement>` payloads on hot paths. Use typed `sealed record` with `JsonSerializerContext` or streaming `Utf8JsonReader` over `ReadOnlySpan<byte>` (zero intermediate string allocations).

---

## 5. DI Lifetimes & ASP.NET Core Composition

- **Primary constructors for DI:** Use `public sealed class OrderHandler(IOrderRepository repo, ILogger<OrderHandler> logger)` to eliminate boilerplate fields while keeping dependencies explicit.
- **No captive dependencies:** **MUST NOT** inject `Scoped` services (e.g., EF Core `DbContext`) into `Singleton` services; create an explicit scope via `IServiceScopeFactory.CreateScope()`.
- **Fail-fast DI validation:** Keep `ValidateScopes` and `ValidateOnBuild` enabled in Development/CI host startup so miswired lifetimes fail immediately at boot instead of under production traffic.
- **Options refresh semantics:** Prefer `IOptions<T>` for immutable startup settings, `IOptionsSnapshot<T>` for per-request reload in `Scoped` services, and `IOptionsMonitor<T>` for live reload inside `Singleton` workers.

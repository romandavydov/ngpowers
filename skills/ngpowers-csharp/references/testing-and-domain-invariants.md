# Testing Pyramid & Numeric/Domain Invariants in C#

Reference for structuring tests for C# libraries, services, and desktop apps, plus financial/numeric and time precision rules.

---

## 1. 4-Tier C# Testing Strategy

### Tier 1: Pure Core Unit Tests (`Models/`, `Application/`, `Common/`)
Because business rules, filtering, search algorithms, ID normalization, and `Utf8JsonReader` parsing are isolated from UI frameworks, DBs, and `HttpClient`, cover them with fast deterministic unit tests:
- Standard `.NET 10/11 SDK` projects: `tests/<Name>.Tests.csproj` using **`xUnit v3`** (`[Fact]`, `[Theory]`, `[InlineData]`), `NUnit`, or `MSTest` on **`Microsoft.Testing.Platform` (MTP)**.
  - Configure MTP explicitly in `global.json` so `dotnet test` uses the native executable runner (`OutputType=Exe`) instead of failing with a VSTest mismatch error on `.NET 10+` SDKs:
    ```json
    {
      "test": {
        "runner": "Microsoft.Testing.Platform"
      }
    }
    ```
  - Pass MTP-native arguments after `--` (e.g., `dotnet test -- --report-trx --list-tests`). `ngpowers triage-csharp test` detects `global.json` MTP mode automatically.
- **Assertion library license hygiene:** `FluentAssertions >= 8` requires a paid commercial license. **MUST NOT** introduce `FluentAssertions v8+` in commercial repositories without license confirmation — prefer built-in `xUnit Assert`, `AwesomeAssertions` (drop-in OSS fork), or `Shouldly` (BSD-3), or explicitly pin `[7.0.0]` on legacy commercial suites.
- Standalone Roslyn `csc.exe` projects (no `.NET SDK` installed): modular console test runner under `tests/`, split by domain (`tests/TimeSyncTests.cs`, `tests/NormalizationTests.cs`, `tests/SerializationTests.cs`).

### Tier 2: Serialization Contract Tests (`System.Text.Json` / `DataContractSerializer` Round-Trip)
Missing serialization attributes or uninitialized fields when loading older schema versions cause runtime `NullReferenceException` or silent zero/false defaults. Core DTOs and config classes MUST pass automated round-trip tests that assert actual initialized defaults (never just `Assert.NotNull`):

```csharp
// @scenario: SCN-CFG-SERIALIZE-001
[Fact]
public void VerifyDataContractRoundTrip_PreservesDefaultsOnLegacyXml()
{
    var original = new ModuleSettings();
    var serializer = new DataContractSerializer(typeof(ModuleSettings));
    using var ms = new MemoryStream();
    serializer.WriteObject(ms, original);

    // Verify deserialization of minimal legacy XML missing newer fields
    string minimalXml = "<ModuleSettings xmlns=\"http://schemas.datacontract.org/2004/07/MyApp.Config\" />";
    using var minimalStream = new MemoryStream(Encoding.UTF8.GetBytes(minimalXml));
    var restored = (ModuleSettings)serializer.ReadObject(minimalStream)!;

    // Assert real default invariants populated by InitializeDefaults() / [OnDeserializing]
    Assert.True(restored.EnableRetries);
    Assert.Equal(original.TimeoutSeconds, restored.TimeoutSeconds);
    Assert.False(string.IsNullOrWhiteSpace(restored.EndpointName));
}
```

### Tier 3: Network & Contract Tests Without Real Sockets
Test HTTP clients via a custom `HttpMessageHandler` (`StubHttpMessageHandler`) or `WebApplicationFactory<Program>` (ASP.NET Core), verifying:
- Immediate reconnect stop and cache purge on `401` / `403`;
- Idempotency, event deduplication, and concurrent request safety (`Parallel.ForEachAsync` / `Task.WhenAll`).

### Tier 4: NGPowers Spec Traceability (`@scenario`), Honesty & Mutation Testing
Link tests to `service_spec.md` / `*.spec.md` scenarios via comment annotations above `[Fact]` or the test method:
```csharp
// @scenario: SCN-ORDER-IDEMPOTENCY-01
// @rev: 1.0.0
[Fact]
public void ProcessEvent_DeduplicatesRepeatedSequenceId()
{
    // Arrange -> Act -> Assert
}
```
Verify suite strength with `ngpowers test-honesty` (catches skipped tests without `@allow-skip`, swallowed asserts, and tautologies) and `ngpowers mutate` (runs `dotnet stryker`; profile-scoped `ngpowers-mutation-testing`, when enabled).

---

## 2. Financial Math, Floating-Point & Time Invariants

### Money vs Analytics/Graphics (`decimal` vs `double`)
- **Monetary amounts, balances, rates, taxes, fees:** MUST use **`decimal`** or integer minor units (`long`, e.g., cents) with `checked` arithmetic. Binary `double` introduces rounding drift (`0.1 + 0.2 = 0.30000000000000004`).
- **Streaming statistics & graphics coordinates (`double`):**
  - Guard all computed `double`/`float` values with `double.IsFinite` before passing to UI canvases, JSON responses, or DBs:
    ```csharp
    if (!double.IsFinite(x) || !double.IsFinite(y))
    {
        continue; // Block NaN or Infinity propagation
    }
    ```
  - Guard every division against near-zero denominators: `if (Math.Abs(denom) <= 1e-12 || !double.IsFinite(denom)) return 0.0;`.

### Culture-Invariant Parsing & Formatting (`CA1305`)
On `ru-RU` or `de-DE` locales, the default decimal separator is a comma (`,`).
- Calling `double.Parse("0.0425")` or `$"{price}"` without an explicit culture throws `FormatException` or emits invalid JSON/query values (`"0,0425"`).
- MUST pass `CultureInfo.InvariantCulture` to `TryParse`, `ToString`, and technical number formatting:
  ```csharp
  double.TryParse(raw, NumberStyles.Float, CultureInfo.InvariantCulture, out double value);
  string formatted = value.ToString("G8", CultureInfo.InvariantCulture);
  ```

### UTC & Deterministic Time (`DateTimeOffset` / `TimeProvider`)
- Store all timestamps in **UTC** (`DateTimeOffset` or Unix milliseconds `long`). `DateTime` with `DateTimeKind.Unspecified` is **forbidden**.
- Inject `TimeProvider` (`TimeProvider.System` in production; `FakeTimeProvider` from the **`Microsoft.Extensions.TimeProvider.Testing`** NuGet package in unit tests) instead of calling `DateTime.UtcNow` directly so timeouts and TTLs stay deterministic.

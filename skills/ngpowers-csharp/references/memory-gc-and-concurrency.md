# Memory, Zero-Allocation (GC Control) & Concurrency in C#

Reference for allocation control, preventing GC pauses (Gen0/Gen1/LOH), and safe multithreading in low-latency C# services and clients.

---

## 1. Zero-Allocation on Hot Paths (Network Loops, Parsers, UI Render)

In high-frequency handlers and `60–144 FPS` render loops, even 50 KB of per-iteration garbage generates tens of MB/s of GC pressure.

### Allocation Replacement Matrix

| Anti-Pattern (GC Pressure) | Preferred Pattern (.NET 8/9/10) |
| :--- | :--- |
| `items.Where(x => ...).OrderBy(...).ToList()` in hot loop | `foreach` over `CollectionsMarshal.AsSpan(list)` writing into a reusable `List<T>` (`_buffer.Clear()`) |
| `new byte[8192]` + `new MemoryStream()` per WS/TCP frame | `ArrayPool<byte>.Shared.Rent(16384)` in `try/finally` + reusable `ArrayBufferWriter<byte>` |
| `Encoding.UTF8.GetString(bytes)` -> `JsonDocument.Parse(str)` | Direct `Utf8JsonReader` / `JsonDocument.Parse(ReadOnlyMemory<byte>)` with zero intermediate `string` |
| String interpolation `$"ID {val:F4}"` across thousands of items | Format only visible items, or use `Span<char>` + `TryFormat` |
| Creating UI resources (brushes, fonts, styles) per frame | Cache in a palette struct; recreate only when theme/settings change |
| `Dictionary<string, Config>` for immutable registry | `FrozenDictionary<string, Config>` (30–50% faster lookup, zero post-startup allocations) |

### LOH-Safe Multi-Frame `ClientWebSocket` Reading
Growing a `MemoryStream` past 85 KB allocates directly on the **Large Object Heap (LOH)**, collected only during expensive Gen2 GC. Pool chunks and reuse the buffer writer:

```csharp
byte[] rentChunk = ArrayPool<byte>.Shared.Rent(16 * 1024);
var payloadBuffer = new ArrayBufferWriter<byte>(initialCapacity: 64 * 1024);
try
{
    while (!ct.IsCancellationRequested && ws.State == WebSocketState.Open)
    {
        payloadBuffer.Clear();
        ValueWebSocketReceiveResult result;
        do
        {
            Memory<byte> dest = rentChunk.AsMemory();
            result = await ws.ReceiveAsync(dest, ct).ConfigureAwait(false);
            if (result.MessageType == WebSocketMessageType.Close)
            {
                return;
            }
            payloadBuffer.Write(rentChunk.AsSpan(0, result.Count));
        }
        while (!result.EndOfMessage);

        if (result.MessageType == WebSocketMessageType.Text && payloadBuffer.WrittenCount > 0)
        {
            ProcessUtf8JsonFrame(payloadBuffer.WrittenSpan);
        }
    }
}
finally
{
    ArrayPool<byte>.Shared.Return(rentChunk);
}
```

### `Span<T>` and `stackalloc` Rules
- `stackalloc` allocates on the thread stack (freed on method return). MUST NOT call `stackalloc` inside loops (`CA2014` — `StackOverflowException` is uncatchable) and MUST cap stack size to `<= 1024` bytes:
  ```csharp
  Span<char> labelBuf = maxLen <= 128 ? stackalloc char[128] : new char[maxLen];
  ```

---

## 2. Value Types (`readonly record struct`) & Anti-Boxing

- Use **`readonly record struct`** (ideally <= 24–32 bytes) for coordinates, composite dedup keys (`EventDedupKey`), event metadata, and compact DTOs:
  ```csharp
  public readonly record struct EventDedupKey(
      long TimestampMs,
      long SequenceId,
      int PartitionId,
      byte Kind);
  ```
- `readonly record struct` generates boxing-free `IEquatable<T>.Equals` and `GetHashCode()`, making `HashSet<EventDedupKey>` and `Dictionary<EventDedupKey, ...>` faster and smaller than reference-type keys.
- **Prevent hidden boxing:**
  - MUST NOT store a `struct` behind an untyped interface reference (`IRenderable item = myStruct;` allocates on the heap).
  - Avoid `Enum.ToString()` on hot paths; use a `switch` expression (`kind switch { EventKind.Created => "Created", ... }`) for `O(1)` interned string literals.

---

## 3. Concurrency: Lock-Free Reads & Safe Background Async

### Copy-on-Write Snapshot Swap (Lock-Free Reader / Background Writer)
Readers (HTTP cache handlers or UI render threads) MUST NOT block on `lock` while a background worker parses JSON or updates state:

1. Background thread builds a **new** immutable dictionary/array under `lock (_mergeGate)`.
2. Publishes the immutable graph atomically with a memory barrier:
   ```csharp
   Volatile.Write(ref _publishedSnapshot, nextSnapshot);
   Interlocked.Increment(ref _dataVersion);
   ```
3. Readers fetch the reference lock-free:
   ```csharp
   var snapshot = Volatile.Read(ref _publishedSnapshot);
   ```

### Hard Synchronization & `Task` Rules
1. **No Sync-over-Async:** `.Result`, `.Wait()`, and `.GetAwaiter().GetResult()` are **forbidden**. Synchronous hooks MUST read the current in-memory cache and signal background work non-blockingly (`ChannelWriter.TryWrite` or `Interlocked.CompareExchange(ref _syncRunning, 1, 0) == 0`).
2. **No `async void`:** Launch background loops via a guarded `Task` method (`private async Task RunLoopSafeAsync(long generation, CancellationToken ct)`):
   ```csharp
   _ = RunLoopSafeAsync(sessionGen, cts.Token);

   private async Task RunLoopSafeAsync(long gen, CancellationToken ct)
   {
       try
       {
           await RunLoopCoreAsync(gen, ct).ConfigureAwait(false);
       }
       catch (OperationCanceledException) when (ct.IsCancellationRequested)
       {
           // Normal shutdown
       }
       catch (Exception ex)
       {
           _lastStatus = $"[!] Background worker error: {ex.GetType().Name}";
       }
   }
   ```
3. **`ConfigureAwait(false)` in libraries and services:** Append `.ConfigureAwait(false)` on all `await` calls inside transport/library layers so continuations do not marshal back to a UI `SynchronizationContext`.
4. **Shared `HttpClient` & thread-safe `ClientWebSocket.SendAsync`:**
   - Use `IHttpClientFactory` or a `static` `HttpClient` backed by `SocketsHttpHandler { PooledConnectionLifetime = TimeSpan.FromMinutes(5) }`.
   - `ClientWebSocket.SendAsync` is **not** thread-safe for concurrent sends (`InvalidOperationException: There is already one outstanding 'SendAsync' call`) — MUST serialize sends with `SemaphoreSlim(1, 1)` inside `try/finally`.

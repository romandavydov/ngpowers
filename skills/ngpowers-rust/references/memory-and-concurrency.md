# Memory Management, Ownership & Concurrency (`tokio` / `parking_lot` / `rayon`)

Reference for [`ngpowers-rust`](../SKILL.md). Covers allocation control, struct alignment, safe `tokio` usage, and `unsafe` hygiene.

---

## 1. Ownership Selection Matrix (Zero-Crutch Ownership)

| Scenario | Anti-Pattern (Extra Allocations) | Idiomatic Rust | Why |
| :--- | :--- | :--- | :--- |
| Reading string / slice parameter | `fn parse(s: &String, v: &Vec<u8>)` | `fn parse(s: &str, v: &[u8])` | Deref coercion accepts `String`, `&str`, `Box<str>`, arrays, and slices without cloning. |
| Rarely mutated string (e.g., key normalization) | Always `to_uppercase()` / `String::from` | `std::borrow::Cow` (borrowed `&str` / owned `String`) | Zero allocations in 99% of calls when already normalized. |
| Immutable ID stored in thousands of structs (`TenantId`, `Topic`) | `String` (24B + heap/copy) or `Arc<String>` (double indirection) | `Arc<str>` or `Box<str>` (or stack-allocated `CompactString` / `[u8; 16]`) | `Arc<str>` stores length and data inline in one heap block; clone is 1 atomic increment. |
| Immutable buffer after build | `Vec<EventRecord>` (retains excess `capacity`) | `Box<[EventRecord]>` / `Arc<[EventRecord]>` (`vec.into_boxed_slice()`) | Releases trailing capacity and saves 8 bytes per slice. |
| Hot-path local buffer (<= 8–16 items) | `Vec::new()` per call | `SmallVec<[Entry; 8]>` or stack array | Stays on stack, bypassing the global allocator. |
| Extracting value from `&mut Option<T>` / `&mut Vec<T>` | `let x = self.buf.clone(); self.buf.clear();` | `std::mem::take(&mut self.buf)` or `std::mem::replace` | Moves ownership in `O(1)` without copying elements. |

---

## 2. Binary Memory Density (`#[repr(C)]`), RingBuffers & K8s RAM Limits

In high-throughput real-time systems, heap overhead and allocator fragmentation easily trigger `OOMKilled`.

### Field Packing & Zero Hidden Padding
Default Rust `struct` layout can reorder fields, but for mmap/ZSTD binary serialization use `#[repr(C)]`, order fields descending (`8B -> 4B -> 2B -> 1B`), and enforce layout at compile time:

```rust
#[repr(C)]
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct TelemetrySlot {
    pub timestamp_ms: i64,     // 8 bytes (offset 0)
    pub metric_value: f64,     // 8 bytes (offset 8)
    pub secondary_val: f64,    // 8 bytes (offset 16)
    pub sample_count: u32,     // 4 bytes (offset 24)
    pub flags: u16,            // 2 bytes (offset 28)
    pub source_id: u8,         // 1 byte  (offset 30)
    pub kind: u8,              // 1 byte  (offset 31)
}

// Compile-time size & alignment gate: fails build immediately if padding sneaks in
const _: () = {
    assert!(std::mem::size_of::<TelemetrySlot>() == 32);
    assert!(std::mem::align_of::<TelemetrySlot>() == 8);
};
```

### Hot RAM RingBuffers + Cold ZSTD & Heap Fragmentation
- **Fixed upper RAM bound:** Store the hot window in preallocated fixed-capacity ring buffers (`RingBuffer<T, N>` / single `Arena`), overwriting old slots with zero `push`/`remove(0)` reallocations.
- **Linux container RSS control:** Default `glibc malloc` retains freed pages after ZSTD/JSON decompression spikes. Prefer `tikv-jemallocator` or `mimalloc` as the global allocator. If using `libc::malloc_trim(0)` as a fallback in a maintenance worker after flushing cold chunks, guard it strictly by target and document safety:
  ```rust
  #[cfg(all(target_os = "linux", target_env = "gnu"))]
  // SAFETY: glibc malloc_trim(0) is thread-safe and accepts 0 pad bytes.
  unsafe {
      libc::malloc_trim(0);
  }
  ```

---

## 3. Async (`tokio`), Synchronization & CPU Isolation

### Rule 1: MUST NOT Hold `parking_lot` Locks Across `.await`
Holding a synchronous mutex/RwLock across `.await` stalls the `tokio` worker thread and risks runtime-wide deadlock.

```rust
// BAD: Guard `cache` lives across `.await` -> potential runtime deadlock!
// let guard = state.snapshot.read();
// ws_sender.send(guard.payload.clone()).await?;

// GOOD: Tight synchronous scope drops Guard BEFORE `.await`
let payload = {
    let guard = state.snapshot.read();
    Arc::clone(&guard.payload) // O(1) pointer clone
};
ws_sender.send(payload).await?;
```

Primitive selection:
- **`parking_lot::RwLock<T>` / `Mutex<T>`:** Default for in-memory state (map lookup/update, ring buffer read) when the critical section runs in microseconds and contains **no** `.await`.
- **`tokio::sync::RwLock<T>` / `Mutex<T>`:** Only when async I/O MUST execute inside the critical section.
- **`AtomicU64` / `AtomicBool` (`Ordering::Relaxed` / `Acquire` / `Release`):** Sequence counters, heartbeats, shutdown flags.
- **`dashmap` / sharded RwLock array:** High write contention across distinct keys.

### Rule 2: Separate Async I/O (`tokio`) from CPU Work (`rayon` / `spawn_blocking`)
`tokio` workers multiplex I/O. Any task running > **100–200 us** without `.await` delays sockets and timers:
- Large ZSTD compression/decompression, blocking file I/O -> `tokio::task::spawn_blocking`.
- Parallel batch compute -> dedicated `rayon::ThreadPool` bridged to `tokio` via `tokio::sync::oneshot`.

```rust
pub async fn run_heavy_compression(raw_bytes: Vec<u8>) -> std::io::Result<Vec<u8>> {
    tokio::task::spawn_blocking(move || zstd::encode_all(raw_bytes.as_slice(), 3))
        .await
        .map_err(std::io::Error::other)?
}
```

### Rule 3: Bounded Channels & Graceful Shutdown
- MUST bound channels: `let (tx, rx) = tokio::sync::mpsc::channel::<DomainEvent>(4_096);`.
- Producers use `tx.try_send(ev)` with drop/overload metrics, or `tx.send(ev).await` with a timeout.
- `tokio::sync::broadcast` consumers MUST handle `Err(BroadcastStreamRecvError::Lagged(skipped))` (log + send full resync snapshot).
- Coordinate background tasks with `tokio_util::sync::CancellationToken` and `tokio::task::JoinSet` instead of orphaned infinite `tokio::spawn` loops.

---

## 4. `unsafe` Safety Checklist

1. Can safe abstractions (`bytemuck::Pod`, `zerocopy`, bounds-checked slices) solve it? If yes, `unsafe` is **forbidden**.
2. Every `unsafe { ... }` block and `unsafe fn` MUST include a `// SAFETY:` comment proving invariants (pointer validity, alignment, no mutable aliasing, lifetime, thread safety).
3. Custom ring buffers, arenas, and FFI wrappers MUST be verified under `cargo +nightly miri test` to catch UB and Stacked/Tree Borrows violations.

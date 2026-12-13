---
name: ngpowers-rust
description: 'Rust development standard for high-performance services, crates, CLI, and real-time systems (Cargo Workspace, Ownership, Tokio/Axum, Testing). Triggers: rust, cargo.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Rust Development (`ngpowers-rust`)

Engineering standard for applications, domain crates, and low-latency **Rust** services in NGPowers. Synthesizes *Rust API Guidelines*, *Microsoft Pragmatic Rust*, *Apollo Rust Handbook*, and real-time systems practices.

## Deep-Dive References (Progressive Disclosure)

Load via `read_file` on demand:
- **Workspace architecture, `Cargo.toml` lints, `axum` routers, Type-State:** [`references/architecture-and-workspace.md`](./references/architecture-and-workspace.md)
- **Memory (`#[repr(C)]`, RingBuffer/Arena), Ownership, concurrency (`tokio`/`parking_lot`/`rayon`/`unsafe`):** [`references/memory-and-concurrency.md`](./references/memory-and-concurrency.md)
- **Testing pyramid (`#[cfg(test)]`, `oneshot`, `proptest`) and numeric/domain invariants:** [`references/testing-and-fintech-invariants.md`](./references/testing-and-fintech-invariants.md)
- **Rust Security (2026 standard: `unsafe`/FFI, integer overflow, async DoS, Cargo Supply Chain):** [`templates/security/rust.md`](../../templates/security/rust.md)

---

## 1. Default Technology Stack

Before adding dependencies, MUST inspect root `Cargo.toml` (`[workspace.dependencies]`). For greenfield projects, default to:
- **Async runtime & networking:** `tokio`, `axum`, `tower` / `tower-http`, `tokio-tungstenite`, `reqwest` (strictly `rustls-tls`, no OpenSSL).
- **CPU parallelism & sync:** `rayon` (heavy batch compute), `parking_lot` (fast short-lived synchronous locks).
- **Errors:** `thiserror` (domain/library crates), `anyhow` (binary entrypoints and top-level workers only).
- **Serialization & compression:** `serde`, `serde_json`, `zstd` / `flate2`.
- **Observability:** `tracing` + `tracing-subscriber` (`json` / `env-filter`), isolated Prometheus exporter without high-cardinality labels (`user_id=`, `request_id=`).
- **Exact math:** `rust_decimal` or integer minor units (`i64`/`u64`) for financial accounting; guarded `f64` (`is_finite()`) for streaming telemetry/statistics.

---

## 2. Clean Architecture & Domain Boundaries

Organize multi-module projects as a **Cargo Workspace (`resolver = "2"`)** with a strict DAG of dependencies:

1. **`crates/<domain>-core` (Pure Domain Core):**
   - Entities, `Newtype` wrappers, pure logic, business rules, domain errors, and port traits.
   - **HARD INVARIANT:** `*-core` MUST NOT depend on `tokio`, `axum`, `reqwest`, `sqlx`, or the filesystem. Pure deterministic functions compile fast and test in isolation.
2. **`crates/<domain>-storage` & `crates/<domain>-adapters` (Infrastructure Adapters):**
   - Implement storage traits (DB, caches, WAL, ZSTD archives, RingBuffers) and external clients (HTTP/gRPC/WebSocket).
3. **`crates/<domain>-app` / `<domain>-services` (Application / Use Cases):**
   - Orchestrate workflows and FSMs. Accept narrow traits (ISP): static dispatch `<S: EventStore>` / `impl Trait` on hot paths, or `Arc<dyn EventStore + Send + Sync>` at composition boundaries.
4. **`crates/<app>-server` / `<app>-cli` (Transport & Composition):**
   - Wire DI graph (`main.rs`), mount `axum` routers, spawn background tasks. MUST NOT contain domain formulas.

**Make Illegal States Unrepresentable:**
- Wrap primitives (`String`, `f64`, `u64`) in `#[repr(transparent)]` **Newtypes** (`TenantId`, `EntityId`, `AmountCents`) validated in `try_new`.
- Encode lifecycle states (`Draft -> Active -> Completed`) via closed `enum`s or **Type-State** so invalid transitions fail to compile.

---

## 3. Project, Module & File Layout

- **File size limit:** Keep production code within **300–400 lines** (excluding `#[cfg(test)]`). Decompose by subdomain if exceeded. Monolithic 1000+ line `lib.rs` files are **strictly forbidden**.
- **Modern module hierarchy (no `mod.rs`):** Use Rust 2018/2024 style: `src/telemetry.rs` + submodules `src/telemetry/ring.rs`, `src/telemetry/metrics.rs`. Avoid `mod.rs`.
- **Clean `lib.rs` facade & no `pub use *`:** `lib.rs` MUST contain only `//!` crate docs, module declarations, and **explicit** re-exports (`pub use telemetry::{TelemetrySnapshot, MetricsAggregator};`). Wildcard `pub use module::*;` is forbidden.
- **Vertical HTTP/WS slicing (`axum`):** Group endpoints by feature (`src/api/<feature>/{routes,handlers,dto}.rs`, `src/state.rs`, `src/error.rs`). Compose with `Router::new().nest(...)`; keep handlers thin (validate -> call service -> map DTO).
- **Workspace lints:** Configure `[workspace.lints.rust]` and `[workspace.lints.clippy]` in root `Cargo.toml` and inherit via `lints.workspace = true` in every crate.

---

## 4. Memory, Ownership & Concurrency

### Ownership & Allocation Discipline
- **No crutch `.clone()`:** MUST NOT add `.clone()` merely to silence borrow checker errors (`E0382`/`E0502`). Revisit lifetimes, borrow ordering, or pass by reference first.
- **Function signatures:** Accept `&str` over `&String`, `&[T]` over `&Vec<T>`, `impl AsRef<Path>` over `&PathBuf`. Use `Cow<'_, str>` for conditional string mutation.
- **Compact RAM layout:**
  - Use `Arc<str>` and `Arc<[T]>` / `Box<[T]>` for immutable shared IDs and snapshots instead of `Arc<String>` or over-allocated `Vec<T>`.
  - Preallocate when size is known (`Vec::with_capacity(n)`), reuse buffers in loops (`buf.clear()`), use `SmallVec` on hot paths.
  - For binary time-series/buffer structs, use `#[repr(C)]`, order fields descending `8B` -> `1B` (zero hidden padding), and enforce size at compile time:
    ```rust
    const _: () = assert!(std::mem::size_of::<EventSlot>() == 64);
    ```

### `tokio`, Locking & `unsafe` Rules
- **No sync locks across `.await`:** `parking_lot::{Mutex, RwLock}` are allowed only for short O(1) in-memory ops. Drop the guard before `.await` in an explicit scope `{ let data = state.cache.read().get(&k).cloned(); }`.
- **Protect async workers:** MUST NOT run `std::thread::sleep`, blocking file I/O, or heavy CPU work (> 100 us: ZSTD, crypto, large array crunching) inside `async fn` — offload to `tokio::task::spawn_blocking` or `rayon`.
- **Bounded channels & backpressure:** `tokio::sync::mpsc::unbounded_channel` is forbidden for external feeds (OOM risk under bursts). Use `mpsc::channel(cap)` with explicit overflow handling and handle `RecvError::Lagged` in `broadcast`.
- **Strict `unsafe` policy:** Disallow by default (`unsafe_code = "warn"` / `"forbid"`). When justified by benchmarks or FFI, every `unsafe` block MUST carry a `// SAFETY: ...` invariant proof.

---

## 5. Error Handling & Numeric Safety

- **No production panics:** `.unwrap()`, `.expect()`, `panic!()`, `todo!()`, `unimplemented!()`, `dbg!()`, and unchecked `slice[idx]` are forbidden outside tests. Use `?`, `.get(idx)`, `let Some(x) = ... else { return ... }`. Only exception for `.expect("...")`: proven static startup invariant.
- **Typed errors:** Define domain `enum`s with `thiserror::Error` preserving error chains (`#[source]` / `#[from]`). At HTTP boundaries, map domain errors via `axum::response::IntoResponse` without leaking internal stack traces.
- **Numeric hygiene:**
  - Compute money, balances, quotas, and billing in `Decimal` or integer minor units (`i64`) with `checked_add` / `checked_mul` / `saturating_sub`.
  - Filter streaming `f64` inputs and divisions with `val.is_finite()` to block `NaN` / `Inf` contamination.

---

## 6. Testing, Linting & Triage in NGPowers

Every new module MUST include tests:
1. **Unit tests (`#[cfg(test)] mod tests`):** Bottom of file for fast pure-function and edge-case checks (empty input, `NaN`, buffer bounds). Scope `#[allow(clippy::unwrap_used, clippy::expect_used)]` **strictly** to `mod tests`.
2. **Integration tests (`crates/<name>/tests/*.rs`):** Test public contracts; verify `axum` routers in-memory via `tower::ServiceExt::oneshot` without binding TCP ports.
3. **Property tests (`proptest`):** Verify codecs, ring buffers, parsers, and FSMs.

### Token-Efficient Verification (`triage-rust`)
Run checks through NGPowers triage to prevent raw `cargo` log bloat:
- **Fast typecheck:** `ngpowers triage-rust check` *(replaces `cargo check`)*
- **Strict Clippy:** `ngpowers triage-rust lint` *(runs `cargo clippy --workspace --all-targets -- -D warnings`)*
- **Tests:** `ngpowers triage-rust test` *(or `ngpowers triage-rust test -- -p <crate-name>`)*
- **Build:** `ngpowers triage-rust build`
- **Dependency CVE audit:** `ngpowers triage-security cargo-audit` *(or `cargo-deny`)*
- **Large `.rs` files (> 300 lines):** Run `ngpowers repo-skeletonizer <path>` first, then targeted `read_file`.

**Lint suppression:**
- MUST NOT use blanket `#[allow(clippy::all)]` or bare `#[allow(...)]`.
- In rare justified cases, use `#[expect(clippy::<lint_name>, reason = "Clear architectural justification")]`.
